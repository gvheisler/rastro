"""What every chat session shares in the server process: settings, catalog and stores.

Nothing here goes to the browser. API keys are read by the catalog when it builds a client
and never reach st.session_state.
"""

from dataclasses import dataclass
from datetime import datetime

import streamlit as st

from rastro.agent.record import build_recorder
from rastro.agent.run import Agent
from rastro.auth import Authenticator
from rastro.config import Settings, get_settings
from rastro.db import connect_readonly
from rastro.llm import LLMClient, ModelCatalog, ModelSpec
from rastro.rag import load_library
from rastro.store.queries import Metrics
from rastro.store.sessions import SessionStore


@st.cache_resource
def settings() -> Settings:
    return get_settings()


@st.cache_resource
def catalog() -> ModelCatalog:
    return ModelCatalog.load(settings())


@st.cache_resource
def store() -> SessionStore | None:
    """Sessions and limits; None when the app role is not configured (APP_DB_PASSWORD)."""
    dsn = settings().app_dsn
    return SessionStore(dsn) if dsn else None


@st.cache_resource
def metrics() -> Metrics | None:
    dsn = settings().app_dsn
    return Metrics(dsn) if dsn else None


@st.cache_resource
def authenticator() -> Authenticator | None:
    """The login; None when it cannot work here: no account, or nowhere to count failures."""
    sessions = store()
    if sessions is None:
        return None
    login = Authenticator(settings(), sessions)
    return login if login.enabled else None


@dataclass(frozen=True)
class Coverage:
    ano_inicio: int
    ano_fim: int
    carregado_em: datetime


@st.cache_resource(ttl=3600)
def coverage() -> Coverage:
    """The years and the load date of the whole mart."""
    with connect_readonly() as conn:
        row = conn.execute(
            "select min(ano_inicio), max(ano_fim), max(carregado_em) from mart.fontes"
        ).fetchone()
    return Coverage(*row)


def llm_for(spec: ModelSpec) -> LLMClient:
    return catalog().build(spec)


def new_agent(llm: LLMClient) -> Agent:
    """One agent per chat session, with its own read-only connection."""
    return Agent(
        llm,
        connect_readonly(),
        max_steps=settings().agent_max_steps,
        recorder=build_recorder(settings()),
        library=load_library(),
    )
