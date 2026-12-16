"""Every answer's metrics in app.questions and app.llm_calls; texts only with consent."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from rastro.redact import redact
from rastro.store.db import USERNAME_CHARS, clean, transaction

if TYPE_CHECKING:
    from rastro.agent.record import AskContext
    from rastro.agent.run import Answer

ERROR_CHARS = 300
# The fixed opening of the model clients' errors. What follows it may quote the request,
# and so the question; anything not listed here is reduced to UNKNOWN_ERROR.
_ERROR_KIND = re.compile(
    r"(?:Claude API|Model server) returned \d{3}\b"
    r"|Could not reach the (?:Claude API|model server)\b"
    r"|Model server sent an unexpected reply\b"
    r"|Claude API\b"
    r"|Agent stopped: [a-z_]+"
)
UNKNOWN_ERROR = "error"

_INSERT_QUESTION = """
    insert into app.questions (
        session_id, username, source, run_tag, model_id, provider, model, status, latency_s,
        steps, llm_calls, input_tokens, output_tokens, cached_tokens, cost_usd, sql_errors,
        guard_blocks, filter_blocks, result_rows, truncated, error, question_chars, consent,
        question, answer, sql
    ) values (
        %(session_id)s, %(username)s, %(source)s, %(run_tag)s, %(model_id)s, %(provider)s,
        %(model)s, %(status)s, %(latency_s)s, %(steps)s, %(llm_calls)s, %(input_tokens)s,
        %(output_tokens)s, %(cached_tokens)s, %(cost_usd)s, %(sql_errors)s, %(guard_blocks)s,
        %(filter_blocks)s, %(result_rows)s, %(truncated)s, %(error)s, %(question_chars)s,
        %(consent)s, %(question)s, %(answer)s, %(sql)s
    ) returning id
"""
_INSERT_CALL = """
    insert into app.llm_calls (
        question_id, n, latency_s, input_tokens, output_tokens, cached_tokens, cost_usd,
        tool_calls, error
    ) values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
"""


class PostgresRecorder:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def record(self, answer: Answer, context: AskContext) -> int | None:
        """Store one answer and its model calls; return the question id."""
        consent = context.consent
        row = {
            "session_id": context.session_id,
            "username": clean(context.username, USERNAME_CHARS),
            "source": context.source,
            "run_tag": clean(context.run_tag),
            "model_id": answer.model_id or None,
            "provider": answer.provider or None,
            "model": answer.model,
            "status": answer.status,
            "latency_s": answer.latency_s,
            "steps": answer.steps,
            "llm_calls": len(answer.calls),
            "input_tokens": answer.input_tokens,
            "output_tokens": answer.output_tokens,
            "cached_tokens": answer.cached_input_tokens,
            "cost_usd": answer.cost_usd,
            "sql_errors": answer.sql_errors,
            "guard_blocks": answer.guard_blocks,
            "filter_blocks": answer.filter_blocks,
            "result_rows": len(answer.rows),
            "truncated": answer.truncated,
            "error": stored_error(answer.error, consent),
            "question_chars": len(answer.question),
            "consent": consent,
            "question": clean(answer.question) if consent else None,
            "answer": clean(answer.text) if consent else None,
            "sql": clean(answer.sql) if consent else None,
        }
        with transaction(self._dsn) as conn, conn.cursor() as cur:
            inserted = cur.execute(_INSERT_QUESTION, row).fetchone()
            assert inserted is not None
            question_id: int = inserted[0]
            cur.executemany(
                _INSERT_CALL,
                [
                    (
                        question_id,
                        n,
                        call.latency_s,
                        call.input_tokens,
                        call.output_tokens,
                        call.cached_input_tokens,
                        call.cost_usd,
                        call.tool_calls,
                        stored_error(call.error, consent),
                    )
                    for n, call in enumerate(answer.calls, start=1)
                ],
            )
        return question_id


def stored_error(error: str | None, consent: bool) -> str | None:
    """The error without credentials and, without consent, reduced to its kind."""
    if error is None:
        return None
    if not consent:
        kind = _ERROR_KIND.match(error)
        return kind.group() if kind else UNKNOWN_ERROR
    return clean(redact(error), ERROR_CHARS)
