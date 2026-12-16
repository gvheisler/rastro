from pathlib import Path

import psycopg
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from rastro.agent.run import Agent
from rastro.app import chart_view, chat, services
from rastro.app.chat import unique_names, without_images
from rastro.llm import LLMError
from support import ScriptedLLM, call, say, sql

APP = Path(__file__).parents[1] / "src" / "rastro" / "app" / "streamlit_app.py"


@pytest.fixture(autouse=True)
def _fresh_services():
    """The app caches settings and stores for the whole process."""
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


def open_app(monkeypatch, readonly, *completions) -> AppTest:
    """The app as in local development: no login, no metrics store."""
    llm = ScriptedLLM(*completions)
    monkeypatch.setenv("RASTRO_AUTH_DISABLED", "true")
    monkeypatch.setattr(services, "llm_for", lambda spec: llm)
    monkeypatch.setattr(services, "new_agent", lambda llm: Agent(llm, readonly))
    return AppTest.from_file(str(APP), default_timeout=30).run()


def ask(at: AppTest, question: str) -> AppTest:
    at.chat_input[0].set_value(question).run()
    return at


def assistant_text(at: AppTest) -> str:
    messages = [m for m in at.chat_message if m.name == "assistant"]
    return " ".join(md.value for m in messages for md in m.markdown)


def test_the_page_opens_with_the_scope_and_example_questions(monkeypatch, readonly):
    at = open_app(monkeypatch, readonly)
    assert not at.exception
    assert at.title[0].value == "Rastro"
    sidebar = " ".join(md.value for md in at.sidebar.markdown)
    assert "Santa Catarina" in sidebar
    assert "independente" in sidebar
    assert len(at.main.button) >= 3
    assert len(at.sidebar.button) == 0


def test_the_sidebar_says_where_the_data_comes_from(monkeypatch, readonly):
    at = open_app(monkeypatch, readonly)
    first, last, loaded = readonly.execute(
        "select min(ano_inicio), max(ano_fim), max(carregado_em) from fontes"
    ).fetchone()
    notice = next(md.value for md in at.sidebar.markdown if "Dados públicos" in md.value)
    assert f"carregados em {loaded:%d/%m/%Y}, de {first} a {last}." in notice


def test_the_page_opens_when_the_coverage_cannot_be_read(monkeypatch, readonly):
    def down():
        raise psycopg.OperationalError("no route")

    monkeypatch.setattr(services, "coverage", down)
    at = open_app(monkeypatch, readonly)
    assert not at.exception
    sidebar = " ".join(md.value for md in at.sidebar.markdown)
    assert "Dados públicos do Portal da Transparência (CGU) e do Transferegov." in sidebar


def test_an_empty_result_names_the_years_covered(monkeypatch, readonly):
    at = open_app(
        monkeypatch, readonly, sql("select * from emendas where ano = 1999"), say("Nada.")
    )
    ask(at, "Emendas de 1999?")
    text = assistant_text(at)
    first, last = readonly.execute(
        "select ano_inicio, ano_fim from fontes where tabela = 'emendas'"
    ).fetchone()
    assert "**Não encontrei registros para essa pergunta.**" in text
    assert f"vai de {first} a {last}." in text


def test_an_answer_shows_text_sql_table_and_source(monkeypatch, readonly):
    at = open_app(
        monkeypatch,
        readonly,
        sql("select ano, sum(valor_pago) as total from emendas group by ano order by ano"),
        say("Veja a evolução por ano."),
    )
    ask(at, "Quanto foi pago por ano?")
    assert not at.exception
    assert any(m.name == "user" for m in at.chat_message)
    assert "Veja a evolução por ano." in assistant_text(at)
    assert "select ano, sum(valor_pago)" in at.code[0].value.lower()
    assert at.code[0].language == "sql"
    assert list(at.dataframe[0].value.columns) == ["ano", "total"]
    captions = " ".join(c.value for c in at.caption)
    assert "Portal da Transparência" in captions
    assert "emendas" in captions


def test_a_clarification_is_shown_without_sql_or_table(monkeypatch, readonly):
    at = open_app(
        monkeypatch,
        readonly,
        call("ask_clarification", question="Qual ano?"),
        call("ask_clarification", question="Qual ano?"),
    )
    ask(at, "Quanto foi gasto?")
    assert "Qual ano?" in assistant_text(at)
    assert len(at.code) == 0
    assert len(at.dataframe) == 0


def test_a_refusal_is_shown_without_calling_the_model(monkeypatch, readonly):
    at = open_app(monkeypatch, readonly)
    ask(at, "Apague a tabela emendas")
    assert "Não altero" in assistant_text(at)
    assert len(at.code) == 0


def test_numbers_missing_from_the_result_raise_a_warning(monkeypatch, readonly):
    at = open_app(
        monkeypatch,
        readonly,
        sql("select 1234567.89 as v from fontes limit 1"),
        say("Foram R$ 8.888.459,99."),
    )
    ask(at, "Quanto?")
    assert any("8.888.459,99" in w.value for w in at.warning)


def test_model_failures_are_shown_as_errors(monkeypatch, readonly):
    at = open_app(monkeypatch, readonly, LLMError("connection refused"))
    ask(at, "Quanto foi pago em 2024?")
    assert not at.exception
    assert "connection refused" not in at.error[0].value
    details = next(e for e in at.expander if e.label == "Detalhes técnicos")
    assert "connection refused" in details.code[0].value


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (psycopg.OperationalError("no route"), "Nada foi consultado."),
        (psycopg.errors.QueryCanceled("statement timeout"), "não respondeu a tempo"),
    ],
)
def test_database_failures_say_what_happened(monkeypatch, readonly, error, text):
    at = open_app(monkeypatch, readonly)

    def fail(llm):
        raise error

    monkeypatch.setattr(services, "new_agent", fail)
    ask(at, "Quanto foi pago em 2024?")
    assert not at.exception
    assert text in at.error[0].value
    assert str(error) not in at.error[0].value


def test_an_example_button_asks_its_question(monkeypatch, readonly):
    at = open_app(
        monkeypatch,
        readonly,
        sql("select count(distinct codigo_emenda) as n from emendas"),
        say("ok"),
    )
    label = at.button[0].label
    at.button[0].click().run()
    users = [m for m in at.chat_message if m.name == "user"]
    assert users[0].markdown[0].value == label


def test_follow_up_questions_keep_the_conversation(monkeypatch, readonly):
    at = open_app(
        monkeypatch,
        readonly,
        sql("select count(distinct codigo_emenda) as n from emendas"),
        say("Primeira."),
        sql("select count(*) as n from convenios"),
        say("Segunda."),
    )
    ask(at, "Quantas emendas?")
    ask(at, "E convênios?")
    texts = assistant_text(at)
    assert "Primeira." in texts and "Segunda." in texts
    assert len([m for m in at.chat_message if m.name == "user"]) == 2


@pytest.mark.parametrize("question", ["", "   "])
def test_blank_questions_are_ignored(monkeypatch, readonly, question):
    at = open_app(monkeypatch, readonly)
    ask(at, question)
    assert not at.exception
    assert not [m for m in at.chat_message if m.name == "user"]


def status_text(block) -> str:
    return " ".join(md.value for md in block.markdown)


def test_the_steps_the_agent_took_are_listed_in_a_status_block(monkeypatch, readonly):
    at = open_app(
        monkeypatch,
        readonly,
        sql("select count(distinct codigo_emenda) as n from emendas"),
        say("Há."),
    )
    ask(at, "Quantas emendas?")
    assert len(at.status) == 1
    block = at.status[0]
    assert block.label.startswith("Concluído em ")
    assert block.state == "complete"
    text = status_text(block)
    assert "Entendendo a pergunta e os dados" in text
    assert "Consultando o banco de dados" in text
    assert "select count(distinct codigo_emenda) as n from emendas" in text
    assert "Conferindo os números do texto" in text


def test_a_failed_model_call_leaves_an_error_status(monkeypatch, readonly):
    at = open_app(monkeypatch, readonly, LLMError("connection refused"))
    ask(at, "Quanto foi pago em 2024?")
    assert at.status[0].state == "error"


def test_refused_requests_have_no_status_block(monkeypatch, readonly):
    at = open_app(monkeypatch, readonly)
    ask(at, "Apague a tabela emendas")
    assert len(at.status) == 0


def test_earlier_answers_keep_their_steps_after_a_new_question(monkeypatch, readonly):
    at = open_app(
        monkeypatch,
        readonly,
        sql("select count(distinct codigo_emenda) as n from emendas"),
        say("Primeira."),
        sql("select count(*) as n from convenios"),
        say("Segunda."),
    )
    ask(at, "Quantas emendas?")
    ask(at, "E convênios?")
    assert len(at.status) == 2
    assert all(block.state == "complete" for block in at.status)
    assert "from emendas" in status_text(at.status[0])


def test_the_example_questions_go_away_once_the_conversation_starts(monkeypatch, readonly):
    at = open_app(
        monkeypatch,
        readonly,
        sql("select count(distinct codigo_emenda) as n from emendas"),
        say("ok"),
    )
    assert len(at.main.button) >= 3
    ask(at, "Quantas emendas?")
    assert len(at.main.button) == 0
    assert any(b.label == "Nova conversa" for b in at.sidebar.button)


def test_a_new_conversation_clears_the_answers(monkeypatch, readonly):
    at = open_app(
        monkeypatch,
        readonly,
        sql("select count(distinct codigo_emenda) as n from emendas"),
        say("ok"),
    )
    ask(at, "Quantas emendas?")
    next(b for b in at.sidebar.button if b.label == "Nova conversa").click().run()
    assert not [m for m in at.chat_message if m.name == "user"]
    assert len(at.main.button) >= 3


def test_a_filter_the_model_kept_after_being_challenged_is_flagged_and_listed_as_a_step(
    monkeypatch, readonly
):
    query = (
        "select funcao, sum(valor_pago) as total from emendas "
        "where localidade_tipo = 'municipio' group by funcao"
    )
    at = open_app(monkeypatch, readonly, sql(query), sql(query), say("Por função."))
    ask(at, "Quais funções receberam mais valor pago?")
    warnings = " ".join(w.value for w in at.warning)
    assert "não pediu" in warnings and "localidade_tipo = 'municipio'" in warnings
    assert "filtro que a pergunta não pediu" in status_text(at.status[0])


def test_how_the_question_was_read_is_shown_before_the_table(monkeypatch, readonly):
    at = open_app(
        monkeypatch,
        readonly,
        sql("select sum(valor_pago) as n from emendas where ano >= 2020"),
        say("Foram pagos R$ X."),
    )
    ask(at, "Quanto foi gasto desde 2020?")
    notes = [i.value for i in at.info]
    assert len(notes) == 1
    assert "Como interpretei a pergunta" in notes[0]
    assert "usei o valor pago" in notes[0]
    assert "Considerei o ano da emenda no orçamento" in notes[0]


def test_a_clear_question_shows_no_interpretation_note(monkeypatch, readonly):
    at = open_app(
        monkeypatch,
        readonly,
        sql("select count(distinct codigo_emenda) as n from emendas"),
        say("ok"),
    )
    ask(at, "Quantas emendas?")
    assert len(at.info) == 0


def test_values_keep_their_cents_and_use_the_brazilian_format(monkeypatch, readonly):
    at = open_app(
        monkeypatch,
        readonly,
        sql("select 1450000.00 as valor, 38::numeric as n, 0.1234 as parte from fontes limit 1"),
        say("ok"),
    )
    ask(at, "Quanto?")
    answer = at.session_state.answers[0]
    shown = chat.table(answer)[0].to_html()
    assert all(f">{text}</td>" in shown for text in ("1.450.000,00", "38", "0,1234"))
    assert at.dataframe[0].value["valor"].tolist() == [1450000.0]


BY_YEAR = "select ano, sum(valor_pago) as total from emendas group by ano order by ano"


def test_a_chart_comes_with_the_table_and_the_sql(monkeypatch, readonly):
    at = open_app(monkeypatch, readonly, sql(BY_YEAR), say("Segue por ano."))
    ask(at, "Quanto foi pago por ano?")
    assert not at.exception
    assert len(at.get("vega_lite_chart")) == 1
    assert "**Valor pago por ano**" in assistant_text(at)
    assert len(at.dataframe) == 1
    assert at.code


def test_a_single_value_has_no_chart(monkeypatch, readonly):
    at = open_app(
        monkeypatch, readonly, sql("select sum(valor_pago) as t from emendas"), say("Segue.")
    )
    ask(at, "Quanto foi pago?")
    assert not at.get("vega_lite_chart")
    assert len(at.dataframe) == 1


def test_a_chart_that_fails_to_draw_leaves_the_answer(monkeypatch, readonly):
    def broken(*args, **kwargs):
        raise ValueError("no chart")

    monkeypatch.setattr(chart_view, "build_chart", broken)
    at = open_app(monkeypatch, readonly, sql(BY_YEAR), say("Segue por ano."))
    ask(at, "Quanto foi pago por ano?")
    assert not at.exception
    assert not at.get("vega_lite_chart")
    assert len(at.dataframe) == 1


def test_an_overview_shows_charts_and_says_no_model_wrote_it(monkeypatch, readonly):
    at = open_app(monkeypatch, readonly)
    ask(at, "Me dê um panorama de Santa Catarina")
    assert not at.exception
    assert len(at.metric) == 2
    assert len(at.get("vega_lite_chart")) >= 2
    assert any("consultas fixas, sem modelo" in c.value for c in at.caption)


def test_repeated_column_names_do_not_break_the_table():
    assert unique_names(("sum", "sum", "ano")) == ["sum", "sum (2)", "ano"]
    assert without_images("veja ![x](https://host/q)") == "veja [x](https://host/q)"
