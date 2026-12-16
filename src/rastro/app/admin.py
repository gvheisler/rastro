"""Admin pages: how each model performs and costs, and who used the app."""

import logging
from csv import QUOTE_ALL
from typing import Any

import pandas as pd
import streamlit as st

from rastro.app import brand, services
from rastro.app.access import User, render_account
from rastro.store.queries import Metrics, Totals

log = logging.getLogger(__name__)
PERIODS = {"Hoje": 1, "7 dias": 7, "30 dias": 30, "1 ano": 365}
SOURCES = {"Todas": None, "Chat": "ui", "Terminal": "cli", "Bench": "bench"}
TIMEZONE = "America/Sao_Paulo"

MODEL_COLUMNS: dict[str, Any] = {
    "model_id": "Modelo",
    "provider": "Provedor",
    "questions": st.column_config.NumberColumn("Perguntas", format="%d"),
    "answered_rate": st.column_config.NumberColumn(
        "Respondidas", format="percent", help="Com resultado. Não mede se a resposta está certa."
    ),
    "failed": st.column_config.NumberColumn("Falhas", format="%d"),
    "latency_p50": st.column_config.NumberColumn("Tempo p50 (s)", format="%.1f"),
    "latency_p95": st.column_config.NumberColumn("Tempo p95 (s)", format="%.1f"),
    "avg_input_tokens": st.column_config.NumberColumn("Tokens entrada", format="%.0f"),
    "avg_output_tokens": st.column_config.NumberColumn("Tokens saída", format="%.0f"),
    "avg_cost": st.column_config.NumberColumn("US$ por pergunta", format="%.5f"),
    "total_cost": st.column_config.NumberColumn("US$ total", format="%.4f"),
    "sql_errors": st.column_config.NumberColumn("Erros de SQL", format="%d"),
    "guard_blocks": st.column_config.NumberColumn("SQL barrado", format="%d"),
    "thumbs_up": st.column_config.NumberColumn("Positivas", format="%d"),
    "thumbs_down": st.column_config.NumberColumn("Negativas", format="%d"),
}
QUESTION_COLUMNS: dict[str, Any] = {
    "asked_at": st.column_config.DatetimeColumn("Quando", format="DD/MM/YY HH:mm"),
    "username": "Usuário",
    "source": "Origem",
    "run_tag": "Rodada",
    "model_id": "Modelo",
    "status": "Status",
    "question": st.column_config.TextColumn("Pergunta", width="large"),
    "answer": st.column_config.TextColumn("Resposta", width="large"),
    "sql": st.column_config.TextColumn("SQL", width="medium"),
    "latency_s": st.column_config.NumberColumn("Tempo (s)", format="%.1f"),
    "cost_usd": st.column_config.NumberColumn("US$", format="%.5f"),
    "input_tokens": st.column_config.NumberColumn("Tokens entrada", format="%d"),
    "output_tokens": st.column_config.NumberColumn("Tokens saída", format="%d"),
    "llm_calls": st.column_config.NumberColumn("Chamadas", format="%d"),
    "rating": st.column_config.NumberColumn("Avaliação", help="1 positiva, 0 negativa"),
    "consent": st.column_config.CheckboxColumn("Texto salvo"),
    "error": "Erro",
}
SESSION_COLUMNS: dict[str, Any] = {
    "started_at": st.column_config.DatetimeColumn("Entrada", format="DD/MM/YY HH:mm"),
    "last_seen_at": st.column_config.DatetimeColumn("Última atividade", format="DD/MM/YY HH:mm"),
    "username": "Usuário",
    "ip": "IP",
    "questions": st.column_config.NumberColumn("Perguntas", format="%d"),
    "cost_usd": st.column_config.NumberColumn("US$", format="%.4f"),
    "consent": st.column_config.CheckboxColumn("Texto salvo"),
    "user_agent": st.column_config.TextColumn("Navegador", width="large"),
}
EVENT_COLUMNS: dict[str, Any] = {
    "at": st.column_config.DatetimeColumn("Quando", format="DD/MM/YY HH:mm:ss"),
    "event": "Evento",
    "username": "Usuário",
    "ip": "IP",
    "user_agent": st.column_config.TextColumn("Navegador", width="large"),
}
STATUSES = {
    "answered": "Respondida",
    "no_results": "Sem resultado",
    "clarification": "Pediu detalhe",
    "refused": "Recusada",
    "failed": "Falhou",
}
EVENTS = {
    "login_ok": "Entrou",
    "login_fail": "Senha errada",
    "locked": "Bloqueado",
    "logout": "Saiu",
    "timeout": "Sessão expirada",
    "consent_yes": "Aceitou salvar",
    "consent_no": "Não quis salvar",
}


def render_metrics(user: User) -> None:
    store = open_page(user, "Métricas")
    with st.container(horizontal=True, vertical_alignment="bottom"):
        period = st.segmented_control("Período", list(PERIODS), default="7 dias", required=True)
        source = st.selectbox("Origem", list(SOURCES), width=160)
    days, origin = PERIODS[period or "7 dias"], SOURCES[source]

    totals = store.totals(days, origin)
    render_totals(totals)
    if not totals.questions:
        brand.notice("info", "Nenhuma pergunta nesse período.")
        return

    models = pd.DataFrame(store.by_model(days, origin))
    models["answered_rate"] = models["answered"] / models["questions"]
    st.subheader("Por modelo", anchor=False)
    show_table(models, MODEL_COLUMNS, "rastro-modelos.csv")
    left, right = st.columns(2)
    with left:
        bars(models, "avg_cost", "Custo médio por pergunta (US$)")
    with right:
        bars(models, "latency_p50", "Tempo mediano de resposta (s)")

    if days > 1:
        st.subheader("Por dia", anchor=False)
        daily = pd.DataFrame(store.daily(days, origin))
        daily["day"] = pd.to_datetime(daily["day"]).dt.strftime("%d/%m/%y")
        left, right = st.columns(2)
        with left:
            columns_chart(daily, "questions", "Perguntas")
        with right:
            columns_chart(daily, "cost_usd", "Custo (US$)")

    st.subheader("Perguntas", anchor=False)
    questions = local_times(pd.DataFrame(store.recent_questions(days, origin)), "asked_at")
    questions["status"] = questions["status"].map(STATUSES).fillna(questions["status"])
    statuses = st.multiselect("Status", sorted(questions["status"].unique()), placeholder="Todos")
    if statuses:
        questions = questions[questions["status"].isin(statuses)]
    show_table(questions, QUESTION_COLUMNS, "rastro-perguntas.csv")


def render_access(user: User) -> None:
    store = open_page(user, "Acessos")
    period = st.segmented_control("Período", list(PERIODS), default="7 dias", required=True)
    days = PERIODS[period or "7 dias"]
    sessions = pd.DataFrame(store.recent_sessions(days))
    events = pd.DataFrame(store.recent_events(days))
    if events.empty:
        brand.notice("info", "Nenhum acesso nesse período.")
        return
    if not sessions.empty:
        st.subheader("Sessões", anchor=False)
        show_table(
            local_times(sessions, "started_at", "last_seen_at"),
            SESSION_COLUMNS,
            "rastro-sessoes.csv",
        )
    st.subheader("Eventos", anchor=False)
    events["event"] = events["event"].map(EVENTS).fillna(events["event"])
    show_table(local_times(events, "at"), EVENT_COLUMNS, "rastro-eventos.csv")


def open_page(user: User, title: str) -> Metrics:
    """The page frame. The role is checked here too, not only in the menu."""
    if not user.is_admin:
        st.stop()
    with st.container(key="admin"):
        st.title(title, anchor=False)
    if user.session_id:
        with st.sidebar:
            render_account(user)
    store = services.metrics()
    if store is None:
        brand.notice(
            "info", "Defina APP_DB_PASSWORD e rode `rastro init-app` para guardar métricas."
        )
        st.stop()
    return store


def render_totals(totals: Totals) -> None:
    budget = services.settings().rastro_daily_budget_usd
    with st.container(horizontal=True):
        st.metric("Perguntas", totals.questions)
        st.metric("Sessões", totals.sessions, help=f"{totals.distinct_ips} endereços IP diferentes")
        st.metric(
            "Custo no período",
            usd(totals.cost_usd),
            help=f"{totals.unpriced} perguntas em modelos sem preço no catálogo",
        )
        st.metric("Custo hoje", usd(totals.cost_today), help=f"Limite: {usd(budget)}")
        st.metric("Tempo p50", seconds(totals.latency_p50))
        st.metric("Tempo p95", seconds(totals.latency_p95))


def usd(value: float) -> str:
    """Cents matter here: most questions cost a fraction of one."""
    digits = 2 if value >= 1 or value == 0 else 4
    return f"US$ {value:.{digits}f}".replace(".", ",")


def seconds(value: float | None) -> str:
    return "–" if value is None else f"{value:.1f} s".replace(".", ",")


def bars(models: pd.DataFrame, column: str, title: str) -> None:
    st.caption(title)
    frame = models.dropna(subset=[column])
    if not frame[column].any():
        st.caption("Sem valores no período.")
        return
    st.bar_chart(
        frame,
        x="model_id",
        y=column,
        horizontal=True,
        sort=f"-{column}",
        x_label="",
        y_label="",
        height=60 + 36 * len(frame),
    )


def columns_chart(daily: pd.DataFrame, column: str, title: str) -> None:
    st.caption(title)
    if not daily[column].any():
        st.caption("Sem valores no período.")
        return
    st.bar_chart(daily, x="day", y=column, x_label="", y_label="", sort=False, height=220)


def local_times(frame: pd.DataFrame, *columns: str) -> pd.DataFrame:
    for column in columns:
        if column in frame:
            times = pd.to_datetime(frame[column], utc=True).dt.tz_convert(TIMEZONE)
            frame[column] = times.dt.tz_localize(None)
    return frame


def show_table(frame: pd.DataFrame, columns: dict[str, Any], filename: str) -> None:
    texts = [c for c in frame if pd.api.types.is_string_dtype(frame[c])]
    st.dataframe(
        frame.fillna(dict.fromkeys(texts, "")),
        hide_index=True,
        column_config=columns,
        column_order=[*columns],
        width="stretch",
    )
    st.download_button(
        "Baixar CSV",
        csv(frame),
        file_name=filename,
        mime="text/csv",
        icon=":material/download:",
        key=f"download-{filename}",
    )


def csv(frame: pd.DataFrame) -> bytes:
    """For Excel in Portuguese: BOM, semicolons, decimal commas, every cell quoted.

    Cells that a spreadsheet would run as a formula get an apostrophe:
    questions and browser names are written by visitors."""

    def safe(value: Any) -> Any:
        if isinstance(value, str) and value.lstrip()[:1] in ("=", "+", "-", "@"):
            return "'" + value
        return value

    text = frame.map(safe).to_csv(index=False, sep=";", decimal=",", quoting=QUOTE_ALL)
    return text.encode("utf-8-sig")
