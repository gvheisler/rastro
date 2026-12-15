"""What every chat session shares in the server process: settings, catalog and stores.

Nothing here goes to the browser. API keys are read by the catalog when it builds a client
and never reach st.session_state.
"""

import streamlit as st

from rastro.agent.record import build_recorder
from rastro.agent.run import Agent
from rastro.auth import Authenticator
from rastro.config import Settings, get_settings
from rastro.db import connect_readonly
from rastro.llm import LLMClient, ModelCatalog, ModelSpec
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


def llm_for(spec: ModelSpec) -> LLMClient:
    return catalog().build(spec)


def new_agent(llm: LLMClient) -> Agent:
    """One agent per chat session, with its own read-only connection."""
    return Agent(
        llm,
        connect_readonly(),
        max_steps=settings().agent_max_steps,
        recorder=build_recorder(settings()),
    )
