import psycopg
import pytest

from rastro.config import get_settings
from rastro.db import connect_readonly
from rastro.store.schema import apply_grants, init_app


@pytest.fixture
def app_conn(app_db):
    with psycopg.connect(get_settings().app_dsn) as conn:
        yield conn


INSERT = (
    "insert into app.questions (source, model, status, latency_s, steps, llm_calls, "
    "input_tokens, output_tokens, question_chars, consent, question) "
    "values ('ui', 'm', 'answered', 1, 1, 1, 1, 1, 5, %s, %s) returning id"
)


def test_app_role_writes_the_app_schema_and_nothing_else(app_conn):
    assert app_conn.execute(INSERT, (True, "oi")).fetchone()[0] == 1
    app_conn.commit()
    for query in (
        "select 1 from mart.emendas",
        "delete from app.questions",
        "drop table questions",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app_conn.execute(query)
        app_conn.rollback()


def test_the_database_refuses_texts_without_consent(app_conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        app_conn.execute(INSERT, (False, "oi"))


@pytest.mark.parametrize("table", ["sessions", "access_log", "questions", "llm_calls", "feedback"])
def test_the_model_role_cannot_read_the_app_schema(app_db, table):
    with connect_readonly() as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(f"select 1 from app.{table}")


def test_init_app_keeps_what_is_stored_and_grants_can_be_reapplied(app_db, app_conn):
    app_conn.execute(INSERT, (True, "oi"))
    app_conn.commit()
    init_app(app_db)
    apply_grants(app_db)
    app_db.commit()
    assert app_conn.execute("select count(*) from app.questions").fetchone()[0] == 1
