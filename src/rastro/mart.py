from psycopg import Connection, sql

from rastro.config import Settings, get_settings
from rastro.db import apply_sql


def build_mart(conn: Connection) -> None:
    """Rebuild the mart schema and make sure the read-only role can query it."""
    settings = get_settings()
    with conn.transaction():
        ensure_readonly_role(conn, settings)
        apply_sql(conn, "03_mart.sql")
        grant_readonly(conn, settings)


def ensure_readonly_role(conn: Connection, settings: Settings) -> None:
    """Create or update the role the model's SQL runs as."""
    role = sql.Identifier(settings.readonly_user)
    upsert_role(conn, settings.readonly_user, settings.readonly_password)
    conn.execute(
        sql.SQL("alter role {} set statement_timeout = {}").format(
            role, sql.Literal(settings.sql_statement_timeout)
        )
    )
    conn.execute(sql.SQL("alter role {} set search_path = mart, public").format(role))
    conn.execute(sql.SQL("alter role {} set default_transaction_read_only = on").format(role))


def grant_readonly(conn: Connection, settings: Settings) -> None:
    role = sql.Identifier(settings.readonly_user)
    conn.execute(sql.SQL("grant usage on schema mart to {}").format(role))
    conn.execute(sql.SQL("grant select on all tables in schema mart to {}").format(role))


def upsert_role(conn: Connection, name: str, password: str) -> None:
    exists = conn.execute("select 1 from pg_roles where rolname = %s", (name,)).fetchone()
    verb = "alter" if exists else "create"
    conn.execute(
        sql.SQL("{} role {} login password {}").format(
            sql.SQL(verb), sql.Identifier(name), sql.Literal(password)
        )
    )
