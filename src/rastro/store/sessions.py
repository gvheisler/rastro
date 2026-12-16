"""Login sessions, the access log, and the counts behind the lockout, quota and budget."""

from typing import Any
from uuid import uuid4

from psycopg import Connection

from rastro.store.db import (
    IP_CHARS,
    TODAY,
    USER_AGENT_CHARS,
    USERNAME_CHARS,
    clean,
    transaction,
)

COMMENT_CHARS = 1000
END_EVENTS = ("logout", "timeout")


class SessionStore:
    """Thread safe: every operation opens its own connection."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def start(
        self,
        username: str,
        role: str,
        ip: str | None,
        user_agent: str | None,
        token_hash: str | None = None,
    ) -> str:
        """Open a session, log the login, and return the session id."""
        session_id = str(uuid4())
        with transaction(self._dsn) as conn:
            conn.execute(
                "insert into app.sessions (id, username, role, ip, user_agent, token_hash) "
                "values (%s, %s, %s, %s, %s, %s)",
                (
                    session_id,
                    clean(username, USERNAME_CHARS),
                    role,
                    clean(ip, IP_CHARS),
                    clean(user_agent, USER_AGENT_CHARS),
                    token_hash,
                ),
            )
            _log(conn, "login_ok", username, session_id, ip, user_agent)
        return session_id

    def resume(
        self, token_hash: str, username: str, idle_minutes: int
    ) -> tuple[str, str | None, bool | None] | None:
        """The id, address and consent of this username's session with this token, when it is
        neither ended nor idle for too long. Finding it counts as activity."""
        with transaction(self._dsn) as conn:
            return conn.execute(
                """
                update app.sessions set last_seen_at = now()
                where token_hash = %s and username = %s and ended_at is null
                  and last_seen_at > now() - make_interval(mins => %s)
                returning id::text, ip, consent
                """,
                (token_hash, clean(username, USERNAME_CHARS), idle_minutes),
            ).fetchone()

    def touch(self, session_id: str) -> bool:
        """Note activity; False when the session has already ended."""
        with transaction(self._dsn) as conn:
            updated = conn.execute(
                "update app.sessions set last_seen_at = now() where id = %s and ended_at is null",
                (session_id,),
            )
            return updated.rowcount == 1

    def set_consent(self, session_id: str, consent: bool) -> None:
        """Keep the user's reply to the consent notice, and log it."""
        with transaction(self._dsn) as conn:
            updated = conn.execute(
                "update app.sessions set consent = %s, consent_at = now() where id = %s "
                "returning username, ip, user_agent",
                (consent, session_id),
            ).fetchone()
            if updated:
                username, ip, user_agent = updated
                event = "consent_yes" if consent else "consent_no"
                _log(conn, event, username, session_id, ip, user_agent)

    def expire(self, session_id: str, idle_minutes: int) -> None:
        """End by "timeout" a session idle for that long. One still in use, in another tab of
        the same browser, is left open."""
        with transaction(self._dsn) as conn:
            ended = conn.execute(
                """
                update app.sessions set ended_at = now()
                where id = %s and ended_at is null
                  and last_seen_at <= now() - make_interval(mins => %s)
                returning username, ip, user_agent
                """,
                (session_id, idle_minutes),
            ).fetchone()
            if ended:
                username, ip, user_agent = ended
                _log(conn, "timeout", username, session_id, ip, user_agent)

    def end(self, session_id: str, event: str = "logout") -> None:
        """Close a session by "logout" or "timeout"; closing it again does nothing."""
        if event not in END_EVENTS:
            raise ValueError(f"a session ends by {' or '.join(END_EVENTS)}, not {event!r}")
        with transaction(self._dsn) as conn:
            ended = conn.execute(
                "update app.sessions set ended_at = now() where id = %s and ended_at is null "
                "returning username, ip, user_agent",
                (session_id,),
            ).fetchone()
            if ended:
                username, ip, user_agent = ended
                _log(conn, event, username, session_id, ip, user_agent)

    def log_event(
        self,
        event: str,
        *,
        username: str | None = None,
        session_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        with transaction(self._dsn) as conn:
            _log(conn, event, username, session_id, ip, user_agent)

    def recent_failures(self, username: str, ip: str | None, minutes: int) -> int:
        """Failed logins of this username and address in the last `minutes`, not counting
        those before their last successful one."""
        return self._value(
            """
            with attempts as (
                select id, at, event from app.access_log
                where event in ('login_ok', 'login_fail')
                  and username = %(username)s and ip is not distinct from %(ip)s::text
            )
            select count(*) from attempts
            where event = 'login_fail'
              and at > now() - make_interval(mins => %(minutes)s)
              and id > coalesce((select max(id) from attempts where event = 'login_ok'), 0)
            """,
            {
                "username": clean(username, USERNAME_CHARS),
                "ip": clean(ip, IP_CHARS),
                "minutes": minutes,
            },
        )

    def address_failures(self, ip: str | None, minutes: int) -> int:
        """Failed logins from this address under any username in the last `minutes`."""
        return self._value(
            """
            select count(*) from app.access_log
            where event = 'login_fail' and ip is not distinct from %(ip)s::text
              and at > now() - make_interval(mins => %(minutes)s)
            """,
            {"ip": clean(ip, IP_CHARS), "minutes": minutes},
        )

    def questions_today(self, username: str, ip: str | None) -> int:
        """Questions asked in the app today by this username from this address, over all its
        sessions: the guest login is shared, and logging in again must not renew the quota."""
        return self._value(
            f"""
            select count(*) from app.questions q
            join app.sessions s on s.id = q.session_id
            where q.source = 'ui' and q.username = %(username)s
              and s.ip is not distinct from %(ip)s::text
              and q.asked_at >= {TODAY}
            """,
            {"username": clean(username, USERNAME_CHARS), "ip": clean(ip, IP_CHARS)},
        )

    def spent_today(self) -> float:
        """Known cost of today's questions in USD, from every source."""
        return self._value(
            "select coalesce(sum(cost_usd), 0)::float8 from app.questions "
            f"where asked_at >= {TODAY}"
        )

    def add_feedback(self, question_id: int, rating: int, comment: str | None = None) -> None:
        """Set the rating of an answer (1 up, 0 down), replacing an earlier one.

        The comment is free text, so like the question it is kept only with consent.
        """
        with transaction(self._dsn) as conn:
            conn.execute(
                """
                insert into app.feedback (question_id, rating, comment)
                select id, %(rating)s, case when consent then %(comment)s::text end
                from app.questions where id = %(question_id)s
                on conflict (question_id) do update
                set rating = excluded.rating, comment = excluded.comment, at = now()
                """,
                {
                    "question_id": question_id,
                    "rating": rating,
                    "comment": clean(comment, COMMENT_CHARS),
                },
            )

    def _value(self, query: str, params: dict[str, Any] | None = None) -> Any:
        with transaction(self._dsn) as conn:
            row = conn.execute(query, params).fetchone()
        assert row is not None
        return row[0]


def _log(
    conn: Connection[Any],
    event: str,
    username: str | None,
    session_id: str | None,
    ip: str | None,
    user_agent: str | None,
) -> None:
    conn.execute(
        "insert into app.access_log (event, username, session_id, ip, user_agent) "
        "values (%s, %s, %s, %s, %s)",
        (
            event,
            clean(username, USERNAME_CHARS),
            session_id,
            clean(ip, IP_CHARS),
            clean(user_agent, USER_AGENT_CHARS),
        ),
    )
