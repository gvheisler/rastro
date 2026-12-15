import os
import uuid

import psycopg
import pytest
from psycopg import sql
from pydantic import ValidationError

from rastro.config import get_settings
from rastro.db import apply_sql, connect_readonly
from rastro.ingest.federal import load_raw
from rastro.ingest.transferegov import TransferegovClient, load_raw_transferegov
from rastro.mart import build_mart
from rastro.store.schema import init_app
from support import API_BASE, FIXTURES, fake_transferegov, fixture_transferegov


@pytest.fixture
def db():
    """A connection to an empty, throwaway database on the configured Postgres server."""
    try:
        settings = get_settings()
        admin = psycopg.connect(settings.dsn, autocommit=True)
    except (ValidationError, psycopg.OperationalError):
        if os.environ.get("CI"):
            raise
        pytest.skip("Postgres unavailable; run `make up`")

    name = f"rastro_test_{uuid.uuid4().hex[:8]}"
    admin.execute(sql.SQL("create database {}").format(sql.Identifier(name)))
    conn = psycopg.connect(settings.model_copy(update={"postgres_db": name}).dsn)
    try:
        yield conn
    finally:
        conn.close()
        admin.execute(sql.SQL("drop database {} with (force)").format(sql.Identifier(name)))
        admin.close()


@pytest.fixture
def transferegov_client():
    return TransferegovClient(API_BASE, transport=fake_transferegov(fixture_transferegov()))


@pytest.fixture
def staging_db(db, transferegov_client):
    apply_sql(db, "01_raw.sql")
    load_raw(db, FIXTURES)
    load_raw_transferegov(db, transferegov_client)
    apply_sql(db, "02_staging.sql")
    return db


@pytest.fixture
def mart_db(staging_db):
    apply_sql(staging_db, "03_mart.sql")
    return staging_db


@pytest.fixture
def readonly(staging_db, monkeypatch):
    """A read-only connection to a freshly built mart."""
    build_mart(staging_db)
    staging_db.commit()
    monkeypatch.setenv("POSTGRES_DB", staging_db.info.dbname)
    with connect_readonly() as conn:
        yield conn


AMBIENT_PREFIXES = ("LLM_", "RASTRO_", "APP_DB_", "OLLAMA_")
# Settings fields that .env could set; blank values count as unset and win over the file.
NEUTRAL_SETTINGS = {
    "RASTRO_DEFAULT_MODEL": "",
    "RASTRO_CLI_MODEL": "",
    "RASTRO_USER_MODELS": "",
    "RASTRO_ADMIN_PASSWORD_HASH": "",
    "RASTRO_GUEST_PASSWORD_HASH": "",
    "RASTRO_AUTH_DISABLED": "false",
    "RASTRO_JSONL_LOG": "false",
    "APP_DB_PASSWORD": "",
}


@pytest.fixture(autouse=True)
def _no_ambient_llm_settings(monkeypatch, tmp_path):
    """Tests must not depend on the model, key or app variables of whoever runs them."""
    for name in list(os.environ):
        if name.startswith(AMBIENT_PREFIXES) or name.endswith("_API_KEY"):
            monkeypatch.delenv(name)
    for name, value in NEUTRAL_SETTINGS.items():
        monkeypatch.setenv(name, value)
    # Provider keys and OLLAMA_BASE_URL are looked up outside the Settings fields.
    monkeypatch.setattr("rastro.config.ENV_FILE", tmp_path / "no.env")


@pytest.fixture
def app_db(staging_db, monkeypatch):
    """A database with the mart and the app schema, and its own app role.

    Roles belong to the whole server, so tests never touch the development app role.
    """
    monkeypatch.setenv("APP_DB_USER", "rastro_app_test")
    monkeypatch.setenv("APP_DB_PASSWORD", "app_test")
    monkeypatch.setenv("POSTGRES_DB", staging_db.info.dbname)
    build_mart(staging_db)
    init_app(staging_db)
    staging_db.commit()
    return staging_db
