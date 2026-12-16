"""The chat page: model picker, conversation, live steps and the answers."""

import logging
import re
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pandas as pd
import psycopg
import streamlit as st
from pandas.io.formats.style import Styler
from streamlit.delta_generator import DeltaGenerator

from rastro.agent.charts import ChartSpec, infer_chart
from rastro.agent.followup import chart_for
from rastro.agent.record import AskContext
from rastro.agent.run import FAILED_TEXT, Answer, Step, StepKind
from rastro.agent.tools import QueryResult
from rastro.app import brand, services
from rastro.app.access import User, admission, is_free, render_account
from rastro.app.chart_view import draw_chart, render_chart, render_notes
from rastro.llm import LLMError, ModelSpec
from rastro.redact import redact

log = logging.getLogger(__name__)

EXAMPLES = [
    "Quanto foi pago em emendas para Santa Catarina em cada ano?",
    "Quais municípios tiveram mais valor pago em emendas em 2024?",
    "Quanto Joinville recebeu em transferências especiais em 2025?",
    "Qual a diferença entre o valor empenhado e o pago em 2023?",
    "O que é uma emenda pix, e quais são as regras dela?",
]
UNAVAILABLE = "Não consegui responder agora.\n\nTente de novo ou escolha outro modelo."
DB_TIMEOUT_TEXT = (
    "Não consegui consultar os dados agora.\n\n"
    "O banco de dados não respondeu a tempo, então nenhum número foi calculado. Tente de novo em "
    "alguns instantes. Se o erro voltar, a pergunta pode estar pedindo dados demais de uma vez: "
    "experimente limitar a um ano ou a um município."
)
DB_DOWN_TEXT = (
    "Não consegui me conectar ao banco de dados.\n\n"
    "Nada foi consultado. Tente de novo em alguns minutos."
)
TABLE_LABEL = {
    "convenios": "convênios",
    "pagamentos_favorecidos": "pagamentos a favorecidos",
    "transferencias_especiais": "transferências especiais",
    "transferencias_especiais_empenhos": "empenhos de transferências especiais",
    "valores_por_municipio": "valores por município",
}

STEP_TEXT: dict[StepKind, tuple[str, str]] = {
    "understand": ("psychology", "Entendendo a pergunta e os dados"),
    "lookup": ("search", "Conferindo como o nome aparece nos dados"),
    "plan": ("edit_note", "Montando a consulta"),
    "query": ("database", "Consultando o banco de dados"),
    "blocked": ("shield", "Consulta barrada pela verificação de segurança, ajustando"),
    "unrequested_filter": (
        "filter_alt_off",
        "A consulta tem um filtro que a pergunta não pediu, ajustando",
    ),
    "wrong_table": ("table_view", "Trocando para a tabela que tem os valores por município"),
    "unlabelled": ("label", "Pedindo um rótulo para cada total, para não trocar os valores"),
    "row_count": ("pin", "Ajustando a conta para emendas, não linhas"),
    "spelling": ("spellcheck", "Corrigindo a grafia do município"),
    "sql_error": ("build", "A consulta deu erro, corrigindo"),
    "answer": ("article", "Lendo o resultado e escrevendo a resposta"),
    "verify": ("fact_check", "Conferindo os números do texto"),
    "law": ("gavel", "Procurando na legislação"),
}
FINAL_LABEL = {
    "answered": "Concluído em {seconds} · {steps}",
    "no_results": "Concluído em {seconds} · {steps}",
    "clarification": "Falta um detalhe na pergunta",
    "refused": "Pedido recusado",
    "failed": "Não foi possível concluir",
}


def render(user: User) -> None:
    if "answers" not in st.session_state:
        st.session_state.answers = []
    answers: list[Answer] = st.session_state.answers

    question = st.chat_input(
        "Pergunte sobre as emendas",
        max_chars=services.settings().rastro_max_question_chars,
        # A second message would cancel the answer in progress, already paid for.
        submit_mode="disable",
    )
    question = question or st.session_state.pop("pending", None)
    question = question.strip() if question else None

    # Before the conversation: a new question is answered with the model picked here.
    spec = render_sidebar(user, has_conversation=bool(answers or question))
    render_masthead(compact=bool(answers or question))
    if spec is None:
        brand.notice("error", "Nenhum modelo está disponível neste servidor.")
        return
    if not answers and not question:
        render_examples()
    for number, answer in enumerate(answers):
        with st.chat_message("user"):
            st.markdown(answer.question)
        with assistant_message():
            render_answer(answer, number, user)
    if question:
        ask(question, user, spec)


def assistant_message() -> DeltaGenerator:
    return st.chat_message("assistant", avatar=brand.logo("png/avatar-{}-128.png"))


def choose(question: str) -> None:
    st.session_state.pending = question


def reset() -> None:
    st.session_state.answers = []


def render_masthead(*, compact: bool) -> None:
    with st.container(key="masthead-compact" if compact else "masthead"):
        st.title("Rastro", anchor=False)
        if compact:
            st.caption("Pergunte para onde foi o dinheiro das emendas.")
            return
        st.subheader("Siga o rastro das emendas", anchor=False)
        st.caption(
            "Pergunte em português para onde foi o dinheiro das emendas parlamentares federais "
            "destinadas a Santa Catarina. Eu consulto os dados públicos e respondo com a tabela, a "
            "fonte e a consulta que usei, para você conferir cada número."
        )


def render_examples() -> None:
    with st.container(key="examples"):
        st.caption("Perguntas para começar")
        for number, example in enumerate(EXAMPLES):
            st.button(
                example,
                key=f"example{number}",
                on_click=choose,
                args=(example,),
                type="tertiary",
                width="stretch",
            )


def render_sidebar(user: User, *, has_conversation: bool) -> ModelSpec | None:
    with st.sidebar:
        if has_conversation:
            st.button("Nova conversa", icon=":material/add:", on_click=reset, type="tertiary")
        spec = pick_model(user)
        st.markdown("### Como funciona")
        st.markdown(
            "Sua pergunta vira uma consulta SQL somente leitura sobre dados públicos de emendas "
            "parlamentares federais com destino a Santa Catarina e das transferências especiais "
            "do Transferegov. A resposta mostra a tabela com o resultado, a fonte e o SQL "
            "executado. Perguntas sobre regras e termos são respondidas com trechos da "
            "Constituição e das leis, citados artigo por artigo."
        )
        st.markdown("### De onde vêm os dados")
        st.markdown(data_notice())
        if user.session_id:
            render_account(user)
    return spec


def data_notice() -> str:
    """Where the numbers come from. Without the database the dates are left out."""
    loaded = years = ""
    try:
        data = services.coverage()
    except psycopg.Error:
        log.warning("could not read the coverage", exc_info=True)
    else:
        loaded = (
            f", carregados em {data.carregado_em:%d/%m/%Y}, de {data.ano_inicio} a {data.ano_fim}"
        )
        if data.ano_fim >= data.carregado_em.year:
            years = (
                f" {data.ano_fim} ainda está em andamento, então os valores desse ano podem mudar."
            )
    return (
        f"Dados públicos do Portal da Transparência (CGU) e do Transferegov{loaded}.{years} Os "
        "números mostram o que foi registrado e não indicam irregularidade de ninguém. Antes de "
        "publicar um valor, confira na fonte oficial.\n\n"
        "O Rastro é um projeto independente, sem vínculo com o TCE/SC, a ALESC, a CGU ou outro "
        "órgão público."
    )


def pick_model(user: User) -> ModelSpec | None:
    """The model for the next question, among those this user may use."""
    catalog = services.catalog()
    offered = {spec.id: spec for spec in catalog.for_role(user.role)}
    default = catalog.default(user.role, preferred=st.session_state.get("chosen_model"))
    if default is None:
        return None
    if st.session_state.get("model_id") not in offered:
        st.session_state.model_id = default.id
    chosen = st.selectbox(
        "Modelo",
        list(offered),
        key="model_id",
        format_func=lambda model_id: offered[model_id].name,
        help="Vale para a próxima pergunta. A conversa continua a mesma.",
    )
    # Kept apart from the widget, whose state is dropped when another page is opened.
    st.session_state.chosen_model = chosen
    spec = offered[chosen]
    st.caption(spec.price_text() + (" (entrada / saída)" if not is_free(spec) else ""))
    return spec


class LiveTrace:
    """Shows what the agent is doing while it works, one line per step."""

    def __init__(self) -> None:
        self._steps: list[Step] = []
        self._status: Any = None
        self._log: Any = None

    def show(self, step: Step) -> None:
        self._steps.append(step)
        if self._status is None:
            self._status = st.status(step_label(step), expanded=True)
            self._log = self._status.empty()
        self._status.update(label=step_label(step) + "…", expanded=True)
        self._log.markdown(trace_markdown(self._steps, running=True))

    def finish(self, answer: Answer) -> None:
        if self._status is None:
            return
        self._status.update(
            label=final_label(answer),
            state="error" if answer.error else "complete",
            expanded=False,
        )
        self._log.markdown(trace_markdown(self._steps, running=False))


def step_label(step: Step) -> str:
    return STEP_TEXT[step.kind][1]


def final_label(answer: Answer) -> str:
    count = len(answer.trace)
    return FINAL_LABEL[answer.status].format(
        seconds=seconds_text(answer.latency_s),
        steps=f"{count} {'etapa' if count == 1 else 'etapas'}",
    )


def seconds_text(seconds: float) -> str:
    return f"{seconds:.1f} s".replace(".", ",")


def trace_markdown(steps: list[Step], *, running: bool) -> str:
    lines = []
    for index, step in enumerate(steps):
        icon, label = STEP_TEXT[step.kind]
        current = running and index == len(steps) - 1
        color = "primary" if current else "gray"
        text = f"**{label}**" if current else label
        if step.kind == "lookup" and step.detail:
            text += f": *{step.detail}*"
        if step.kind == "law" and step.rows is not None:
            text += f" ({step.rows} {'trecho' if step.rows == 1 else 'trechos'})"
        if step.kind == "answer" and step.rows is not None:
            text += f" ({step.rows} {'linha' if step.rows == 1 else 'linhas'})"
        if step.seconds >= 0.1:
            text += f" `{seconds_text(step.seconds)}`"
        lines.append(f":{color}[:material/{icon}:] {text}")
        if step.kind == "query" and step.detail:
            lines.append(f"```sql\n{step.detail}\n```")
    return "\n\n".join(lines)


def ask(question: str, user: User, spec: ModelSpec) -> None:
    with st.chat_message("user"):
        st.markdown(question)
    with assistant_message(), admission(user, spec, question) as blocked:
        if blocked:
            brand.notice("warning", blocked)
            return
        live = LiveTrace()
        turns = services.settings().agent_context_turns
        history = [a for a in st.session_state.answers if a.status == "answered"]
        context = AskContext(
            source="ui",
            username=user.username,
            role=user.role,
            session_id=user.session_id,
            consent=bool(user.consent),
        )
        try:
            llm = services.llm_for(spec)
            if "agent" not in st.session_state:
                st.session_state.agent = services.new_agent(llm)
            answer = st.session_state.agent.ask(
                question,
                history[-turns:] if turns > 0 else [],
                on_step=live.show,
                llm=llm,
                context=context,
            )
        except (psycopg.Error, LLMError) as error:
            log.warning("could not answer", exc_info=True)
            # A dropped connection does not come back: the next question opens another.
            st.session_state.pop("agent", None)
            render_error(failure_text(error), str(error), user)
            return
        live.finish(answer)
        render_body(answer, len(st.session_state.answers), user)
    st.session_state.answers.append(answer)


def failure_text(error: Exception) -> str:
    match error:
        case psycopg.errors.QueryCanceled():
            return DB_TIMEOUT_TEXT
        case psycopg.OperationalError():
            return DB_DOWN_TEXT
        case psycopg.Error():
            return FAILED_TEXT
    return UNAVAILABLE


def render_error(text: str, detail: str | None, user: User) -> None:
    """Technical details only for the admin, and never with anything that looks like a key."""
    brand.notice("error", with_title(text))
    if user.is_admin and detail:
        with st.expander("Detalhes técnicos"):
            st.code(redact(detail), language=None)


def without_images(text: str) -> str:
    """Model text must not make the browser fetch an address: images become plain links."""
    return re.sub(r"!+\[", "[", text)


def with_title(text: str) -> str:
    """The first paragraph of the agent's fixed messages is a title."""
    title, _, body = text.partition("\n\n")
    return f"**{title}**\n\n{body}"


def render_answer(answer: Answer, number: int, user: User) -> None:
    if answer.trace:
        with st.status(
            final_label(answer), state="error" if answer.error else "complete", expanded=False
        ):
            st.markdown(trace_markdown(list(answer.trace), running=False))
    render_body(answer, number, user)


def render_feedback(answer: Answer) -> None:
    if answer.record_id is None or services.store() is None:
        return
    key = f"feedback{answer.record_id}"
    st.feedback("thumbs", key=key, on_change=save_feedback, args=(answer.record_id, key))


def save_feedback(record_id: int, key: str) -> None:
    rating, sessions = st.session_state.get(key), services.store()
    if rating is None or sessions is None:
        return
    try:
        sessions.add_feedback(record_id, rating)
    except Exception:
        log.warning("could not store the feedback", exc_info=True)


def render_body(answer: Answer, number: int, user: User) -> None:
    if answer.status == "failed":
        text = UNAVAILABLE if answer.error and not user.is_admin else answer.text
        render_error(text, answer.error, user)
        return
    text = with_title(answer.text) if answer.status == "no_results" else answer.text
    st.markdown(without_images(text))
    if answer.unverified_numbers:
        brand.notice(
            "warning",
            "**Estes valores do texto não aparecem no resultado da consulta.** Confira na tabela: "
            + ", ".join(answer.unverified_numbers)
            + ".",
        )
    if answer.unverified_citations:
        brand.notice(
            "warning",
            "**Estes artigos citados não estão nos trechos consultados.** Confira na norma: "
            + ", ".join(f"art. {a}" for a in answer.unverified_citations)
            + ".",
        )
    if answer.unrequested_filters:
        brand.notice(
            "warning",
            "**Filtro que você não pediu.** A consulta considerou só "
            + ", ".join(f"`{condition}`" for condition in answer.unrequested_filters)
            + ", então o total pode estar incompleto.",
        )
    if answer.assumptions:
        brand.notice(
            "info",
            "**Como interpretei a pergunta**\n\n" + "\n".join(f"- {a}" for a in answer.assumptions),
        )
    if not answer.sql:
        render_passages(answer)
        render_feedback(answer)
        return

    if answer.panorama:
        render_panorama(answer, number)
        render_feedback(answer)
        return
    chart = chart_for(answer)
    if isinstance(chart, ChartSpec):
        render_chart(chart, f"chart{number}", source_names(answer))
    show_table(answer)
    render_meta(answer, number)
    with st.expander("SQL executado"):
        st.code(answer.sql, language="sql")
    render_passages(answer)
    render_feedback(answer)


def render_passages(answer: Answer) -> None:
    """The retrieved text of the norms, verbatim, so every citation can be checked."""
    if not answer.passages:
        return
    with st.expander(f"Trechos das normas consultados ({len(answer.passages)})"):
        for passage in answer.passages:
            st.markdown(f"**[{passage.label}]({passage.url})**")
            st.text(passage.text, width="stretch")
    if not answer.sql:
        st.caption(
            f"Modelo: {answer.model}, {seconds_text(answer.latency_s)}{cost_text(answer)}. "
            "Texto oficial das normas, que pode ter mudado depois da coleta. Não é parecer "
            "jurídico."
        )


def render_panorama(answer: Answer, number: int) -> None:
    """Totals and one chart per fixed query; the tables and the SQL of each go together below."""
    view = answer.panorama
    sources = {source.tabela: source for source in answer.sources}
    with st.container(horizontal=True, key=f"figures{number}"):
        for figure in view.figures:
            st.metric(figure.label, figure.value, help=figure.help)
    panels = [panel for panel in view.panels if panel.kind == "chart"]
    narrow = [panel for panel in panels if not panel.wide]
    slots = None
    notes = list(view.notes)
    for index, panel in enumerate(panels):
        if not panel.wide and slots is None:
            slots = iter(st.columns(len(narrow), gap="medium"))
        source = sources[panel.result.tables[0]]
        chart = infer_chart(
            panel.result.columns,
            panel.result.rows,
            panel.result.sql,
            partial_year=source.carregado_em.year,
            fixed_colors=True,
        )
        if not isinstance(chart, ChartSpec):
            continue
        with st.container() if panel.wide else next(slots):
            draw_chart(
                replace(chart, title=panel.title),
                f"panel{number}-{index}",
                source.fonte.split(" (")[0],
                narrow=not panel.wide,
            )
        # The titles already say what each fixed query selects.
        notes += [n for n in chart.notes if "outros filtros" not in n and " maiores " not in n]
    render_notes(notes)
    with st.expander("Tabelas e SQL de cada quadro"):
        for panel in view.panels:
            st.markdown(f"**{panel.title}**")
            show_table(panel.result)
            st.code(panel.result.sql, language="sql")
    render_meta(answer, number)


def render_meta(answer: Answer, number: int) -> None:
    with st.container(key=f"meta{number}"):
        for line in caption_lines(answer):
            st.caption(line)


def source_names(answer: Answer) -> str:
    return "; ".join(dict.fromkeys(source.fonte.split(" (")[0] for source in answer.sources))


def show_table(result: Answer | QueryResult) -> None:
    frame, config = table(result)
    st.dataframe(frame, hide_index=True, column_config=config)


def table(result: Answer | QueryResult) -> tuple[Styler, dict[str, Any]]:
    frame = pd.DataFrame(result.rows, columns=unique_names(result.columns))
    config, decimals = {}, {}
    for name in frame.columns:
        values = frame[name].dropna()
        if values.empty:
            continue
        if isinstance(values.iloc[0], Decimal):
            decimals[name] = decimal_places(values)
            frame[name] = frame[name].astype(float)
            config[name] = st.column_config.NumberColumn(alignment="right")
        elif isinstance(values.iloc[0], int):
            config[name] = st.column_config.NumberColumn(format="%d", alignment="right")
    styler = frame.style
    for name, places in decimals.items():
        styler = styler.format(
            precision=places, decimal=",", thousands=".", na_rep="", subset=[name]
        )
    return styler, config


def unique_names(columns: tuple[str, ...]) -> list[str]:
    """Two totals without an alias are both "sum", and the table refuses repeated names."""
    names: list[str] = []
    for position, name in enumerate(columns, start=1):
        names.append(f"{name} ({position})" if name in names else name)
    return names


def decimal_places(values: pd.Series) -> int:
    """Cents for money; none for sums of whole numbers; more for shares, which are below 1."""
    if all(value.as_tuple().exponent >= 0 for value in values):
        return 0
    return 2 if any(abs(value) >= 1 for value in values) else 4


def caption_lines(answer: Answer) -> list[str]:
    lines = [
        f"Fonte: {source.fonte}, {TABLE_LABEL.get(source.tabela, source.tabela)} de "
        f"{source.ano_inicio} a {source.ano_fim}, carregado em {source.carregado_em:%d/%m/%Y}."
        for source in answer.sources
    ]
    if answer.truncated:
        lines.append("Resultado limitado às primeiras 200 linhas.")
    author = (
        "Montado por consultas fixas, sem modelo"
        if answer.by_code
        else f"Modelo: {answer.model}, {seconds_text(answer.latency_s)}{cost_text(answer)}"
    )
    lines.append(f"Tabelas consultadas: {', '.join(answer.tables)}. {author}.")
    return lines


def cost_text(answer: Answer) -> str:
    if not answer.cost_usd:
        return ""
    return f", cerca de US$ {answer.cost_usd:.4f}".replace(".", ",")
