from psycopg import Connection, sql

from rastro.config import Settings, get_settings
from rastro.db import apply_sql
from rastro.mart import ensure_readonly_role, grant_readonly, upsert_role


def init_app(conn: Connection) -> None:
    """Create the app schema (kept across rebuilds) and grant the app role its tables.

    Needs a role that can create roles (POSTGRES_USER). Without APP_DB_PASSWORD the schema
    is created but no role gets access, and the app keeps metrics only in the JSONL file.
    """
    settings = get_settings()
    with conn.transaction():
        apply_sql(conn, "04_app.sql")
        conn.execute("revoke all on schema app from public")
        if settings.app_db_password:
            grant_app(conn, settings)


def grant_app(conn: Connection, settings: Settings) -> None:
    """The app role reads and writes the app schema and nothing else."""
    assert settings.app_db_password
    role = sql.Identifier(settings.app_db_user)
    upsert_role(conn, settings.app_db_user, settings.app_db_password)
    conn.execute(sql.SQL("alter role {} set search_path = app").format(role))
    conn.execute(sql.SQL("grant usage on schema app to {}").format(role))
    conn.execute(
        sql.SQL("grant select, insert, update on all tables in schema app to {}").format(role)
    )
    conn.execute(sql.SQL("grant usage on all sequences in schema app to {}").format(role))


def apply_grants(conn: Connection) -> None:
    """Recreate both roles and their grants without rebuilding anything, e.g. after
    restoring a dump on a new server (pg_dump does not carry roles)."""
    settings = get_settings()
    with conn.transaction():
        ensure_readonly_role(conn, settings)
        grant_readonly(conn, settings)
        exists = conn.execute(
            "select 1 from information_schema.schemata where schema_name = 'app'"
        ).fetchone()
        if exists and settings.app_db_password:
            grant_app(conn, settings)
