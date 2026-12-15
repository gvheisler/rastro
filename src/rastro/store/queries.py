"""Read-only aggregates over the app schema, for the admin dashboard."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, get_args

from psycopg import Cursor
from psycopg.rows import dict_row

from rastro.agent.record import Source
from rastro.store.db import TIMEZONE, TODAY, transaction

SOURCES: tuple[str, ...] = get_args(Source)

# The last N local days, today included.
_SINCE = f"({TODAY} - make_interval(days => %(days)s - 1))"
_QUESTIONS = f"""
    select q.*, f.rating, coalesce(q.model_id, q.model) as model_key
    from app.questions q
    left join app.feedback f on f.question_id = q.id
    where q.asked_at >= {_SINCE}
      and (%(source)s::text is null or q.source = %(source)s::text)
"""


@dataclass(frozen=True)
class Totals:
    """Use of the app in a period. Latencies in seconds, costs in USD."""

    questions: int = 0
    sessions: int = 0
    distinct_ips: int = 0
    # Sum of the known costs; `unpriced` questions have none.
    cost_usd: float = 0.0
    unpriced: int = 0
    cost_today: float = 0.0
    questions_today: int = 0
    latency_p50: float = 0.0
    latency_p95: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    thumbs_up: int = 0
    thumbs_down: int = 0


class Metrics:
    """Every method covers the last `days` days (today is day 1, days turn over at midnight
    in São Paulo) and, where it applies, one source: "ui", "cli" or "bench"."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def totals(self, days: int, source: str | None = None) -> Totals:
        """Sessions and addresses exist only in the app, so they are 0 for other sources."""
        (row,) = self._rows(
            f"""
            with q as ({_QUESTIONS}),
            s as (
                select ip from app.sessions
                where started_at >= {_SINCE} and coalesce(%(source)s::text, 'ui') = 'ui'
            )
            select
                count(*) as questions,
                (select count(*) from s) as sessions,
                (select count(distinct ip) from s) as distinct_ips,
                coalesce(sum(cost_usd), 0) as cost_usd,
                count(*) filter (where cost_usd is null) as unpriced,
                coalesce(sum(cost_usd) filter (where asked_at >= {TODAY}), 0) as cost_today,
                count(*) filter (where asked_at >= {TODAY}) as questions_today,
                coalesce(percentile_cont(0.5) within group (order by latency_s), 0)
                    as latency_p50,
                coalesce(percentile_cont(0.95) within group (order by latency_s), 0)
                    as latency_p95,
                coalesce(sum(input_tokens), 0) as input_tokens,
                coalesce(sum(output_tokens), 0) as output_tokens,
                count(*) filter (where rating = 1) as thumbs_up,
                count(*) filter (where rating = 0) as thumbs_down
            from q
            """,
            _params(days, source),
        )
        return Totals(**row)

    def by_model(self, days: int, source: str | None = None) -> list[dict[str, Any]]:
        """One row per model, most used first. Costs are None when no answer had a price;
        avg_cost is over the priced answers only."""
        return self._rows(
            f"""
            with q as ({_QUESTIONS})
            select
                model_key as model_id,
                provider,
                count(*) as questions,
                count(*) filter (where status = 'answered') as answered,
                count(*) filter (where status = 'no_results') as no_results,
                count(*) filter (where status = 'clarification') as clarification,
                count(*) filter (where status = 'refused') as refused,
                count(*) filter (where status = 'failed') as failed,
                percentile_cont(0.5) within group (order by latency_s) as latency_p50,
                percentile_cont(0.95) within group (order by latency_s) as latency_p95,
                avg(input_tokens) as avg_input_tokens,
                avg(output_tokens) as avg_output_tokens,
                sum(cost_usd) as total_cost,
                avg(cost_usd) as avg_cost,
                sum(sql_errors) as sql_errors,
                sum(guard_blocks) as guard_blocks,
                sum(filter_blocks) as filter_blocks,
                count(*) filter (where rating = 1) as thumbs_up,
                count(*) filter (where rating = 0) as thumbs_down
            from q
            group by model_key, provider
            order by questions desc, model_key, provider
            """,
            _params(days, source),
        )

    def daily(self, days: int, source: str | None = None) -> list[dict[str, Any]]:
        """One row per day, oldest first, with zeros for days without questions."""
        return self._rows(
            f"""
            with q as ({_QUESTIONS}),
            today as (select (now() at time zone '{TIMEZONE}')::date as day),
            days as (select today.day - n as day from today, generate_series(0, %(days)s - 1) n)
            select
                days.day,
                count(q.id) as questions,
                coalesce(sum(q.cost_usd), 0) as cost_usd,
                coalesce(sum(q.input_tokens + q.output_tokens), 0) as tokens
            from days
            left join q on (q.asked_at at time zone '{TIMEZONE}')::date = days.day
            group by days.day
            order by days.day
            """,
            _params(days, source),
        )

    def recent_questions(
        self, days: int, source: str | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        """Newest first. The texts are None for questions asked without consent."""
        return self._rows(
            f"""
            with q as ({_QUESTIONS})
            select asked_at, username, source, run_tag, model_key as model_id, status, latency_s,
                steps, llm_calls, input_tokens, output_tokens, cost_usd, sql_errors, guard_blocks,
                rating, consent, question, answer, sql, error
            from q
            order by asked_at desc, id desc
            limit %(limit)s
            """,
            _params(days, source, limit),
        )

    def recent_sessions(self, days: int, limit: int = 500) -> list[dict[str, Any]]:
        """Newest first, with what each session asked and spent."""
        return self._rows(
            f"""
            select s.started_at, s.last_seen_at, s.ended_at, s.username, s.role, s.ip,
                s.user_agent, s.consent, count(q.id) as questions,
                coalesce(sum(q.cost_usd), 0) as cost_usd
            from app.sessions s
            left join app.questions q on q.session_id = s.id
            where s.started_at >= {_SINCE}
            group by s.id
            order by s.started_at desc, s.id
            limit %(limit)s
            """,
            _params(days, limit=limit),
        )

    def recent_events(self, days: int, limit: int = 500) -> list[dict[str, Any]]:
        """The access log, newest first."""
        return self._rows(
            f"""
            select at, event, username, ip, user_agent
            from app.access_log
            where at >= {_SINCE}
            order by at desc, id desc
            limit %(limit)s
            """,
            _params(days, limit=limit),
        )

    def _rows(self, query: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            rows = cur.execute(query, params).fetchall()
        return [{name: _plain(value) for name, value in row.items()} for row in rows]

    @contextmanager
    def _cursor(self) -> Iterator[Cursor[dict[str, Any]]]:
        with transaction(self._dsn) as conn:
            conn.read_only = True
            with conn.cursor(row_factory=dict_row) as cur:
                yield cur


def _params(days: int, source: str | None = None, limit: int | None = None) -> dict[str, Any]:
    if source is not None and source not in SOURCES:
        raise ValueError(f"unknown source {source!r}; use one of {', '.join(SOURCES)}")
    if days < 1:
        raise ValueError("days must be at least 1")
    return {"days": days, "source": source, "limit": limit}


def _plain(value: Any) -> Any:
    return float(value) if isinstance(value, Decimal) else value
