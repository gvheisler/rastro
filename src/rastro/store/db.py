"""Connections and value cleaning shared by the stores."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg

# Days, quotas and the budget turn over at midnight here, whatever the server's zone.
TIMEZONE = "America/Sao_Paulo"
TODAY = f"date_trunc('day', now(), '{TIMEZONE}')"
USERNAME_CHARS = 64
IP_CHARS = 64
USER_AGENT_CHARS = 300


@contextmanager
def transaction(dsn: str) -> Iterator[psycopg.Connection[Any]]:
    """One short-lived connection, committed on success and rolled back on error.

    Nothing is shared between threads, and a restarted database is simply reconnected to.
    """
    with psycopg.connect(
        dsn,
        connect_timeout=3,
        application_name="rastro-app",
        options=f"-c statement_timeout=10s -c timezone={TIMEZONE}",
    ) as conn:
        yield conn


def clean(text: str | None, limit: int | None = None) -> str | None:
    """Text Postgres accepts (no NUL, no lone surrogates), cut to `limit` characters.

    Without this a crafted value would make the insert fail, and the event go unrecorded.
    """
    if text is None:
        return None
    return text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")[:limit]
