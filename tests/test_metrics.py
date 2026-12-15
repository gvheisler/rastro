from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from rastro.agent.record import AskContext
from rastro.agent.run import Answer
from rastro.config import get_settings
from rastro.llm import LLMCall
from rastro.store.queries import Metrics, Totals
from rastro.store.recorder import PostgresRecorder
from rastro.store.sessions import SessionStore

LOCAL = ZoneInfo("America/Sao_Paulo")
TODAY = datetime.now(LOCAL).date()


@pytest.fixture
def metrics(app_db):
    return Metrics(get_settings().app_dsn)


@pytest.fixture
def usage(app_db):
    """Two sessions asking over three days, plus a benchmark run without a known price."""
    app_db.autocommit = True
    dsn = get_settings().app_dsn
    sessions, recorder = SessionStore(dsn), PostgresRecorder(dsn)
    ana = sessions.start("ana", "guest", "10.0.0.1", "Firefox")
    adm = sessions.start("adm", "admin", "10.0.0.2", None)
    sessions.start("ana", "guest", "10.0.0.1", "Firefox")
    sessions.set_consent(ana, True)

    def ask(days_ago, context, status="answered", rating=None, **fields):
        base = {"model": "gpt", "model_id": "gpt-mini", "provider": "openai"}
        answer = Answer("Quanto?", status, "10", sql="select 10", **(base | fields))
        question_id = recorder.record(answer, context)
        asked_at = datetime.combine(TODAY - timedelta(days=days_ago), time(0, 0, 1), LOCAL)
        app_db.execute(
            "update app.questions set asked_at = %s where id = %s", (asked_at, question_id)
        )
        if rating is not None:
            sessions.add_feedback(question_id, rating)

    ui = AskContext("ui", "ana", session_id=ana)
    quiet = AskContext("ui", "adm", session_id=adm, consent=False)
    bench = AskContext("bench", run_tag="r1")
    calls = (LLMCall(1.0, 100, 10),)
    tokens = {"input_tokens": 100, "output_tokens": 10}
    ask(0, ui, latency_s=1, cost_usd=0.1, rating=1, calls=calls, steps=2, **tokens)
    ask(0, ui, "no_results", latency_s=2, cost_usd=0.2, rating=0, sql_errors=2, **tokens)
    ask(2, quiet, "failed", latency_s=3, cost_usd=0.3, guard_blocks=1, filter_blocks=3, **tokens)
    local = {"model": "qwen", "model_id": "", "provider": ""}
    ask(2, bench, latency_s=10, cost_usd=None, input_tokens=1000, output_tokens=0, **local)
    ask(9, ui, latency_s=50, cost_usd=9, **tokens)


def test_an_empty_database_gives_zeros(metrics):
    assert metrics.totals(7) == Totals()
    assert metrics.by_model(7) == []
    assert metrics.recent_questions(7) == []
    assert metrics.recent_sessions(7) == []
    assert metrics.recent_events(7) == []
    assert metrics.daily(2) == [
        {"day": TODAY - timedelta(days=1), "questions": 0, "cost_usd": 0, "tokens": 0},
        {"day": TODAY, "questions": 0, "cost_usd": 0, "tokens": 0},
    ]


def test_totals(metrics, usage):
    totals = metrics.totals(7)
    assert totals == Totals(
        questions=4,
        sessions=3,
        distinct_ips=2,
        cost_usd=pytest.approx(0.6),
        unpriced=1,
        cost_today=pytest.approx(0.3),
        questions_today=2,
        latency_p50=2.5,
        latency_p95=pytest.approx(8.95),
        input_tokens=1300,
        output_tokens=30,
        thumbs_up=1,
        thumbs_down=1,
    )
    assert {type(value) for value in vars(totals).values()} == {int, float}


def test_the_window_counts_days_from_today(metrics, usage):
    assert [metrics.totals(days).questions for days in (1, 2, 3, 9, 10)] == [2, 2, 4, 4, 5]


def test_totals_of_one_source(metrics, usage):
    bench = metrics.totals(7, "bench")
    assert (bench.questions, bench.unpriced, bench.cost_usd) == (1, 1, 0.0)
    assert (bench.sessions, bench.distinct_ips, bench.cost_today) == (0, 0, 0.0)
    assert metrics.totals(7, "ui").questions == 3
    assert metrics.totals(7, "ui").sessions == 3


def test_by_model(metrics, usage):
    paid, local = metrics.by_model(7)
    assert paid == {
        "model_id": "gpt-mini",
        "provider": "openai",
        "questions": 3,
        "answered": 1,
        "no_results": 1,
        "clarification": 0,
        "refused": 0,
        "failed": 1,
        "latency_p50": 2.0,
        "latency_p95": pytest.approx(2.9),
        "avg_input_tokens": 100.0,
        "avg_output_tokens": 10.0,
        "total_cost": pytest.approx(0.6),
        "avg_cost": pytest.approx(0.2),
        "sql_errors": 2,
        "guard_blocks": 1,
        "filter_blocks": 3,
        "thumbs_up": 1,
        "thumbs_down": 1,
    }
    assert (local["model_id"], local["provider"], local["questions"]) == ("qwen", None, 1)
    assert local["total_cost"] is local["avg_cost"] is None
    assert {type(v) for v in paid.values()} == {str, int, float}
    assert [row["model_id"] for row in metrics.by_model(7, "bench")] == ["qwen"]


def test_daily(metrics, usage):
    rows = metrics.daily(3)
    assert [row["day"] for row in rows] == [TODAY - timedelta(days=n) for n in (2, 1, 0)]
    assert [row["questions"] for row in rows] == [2, 0, 2]
    assert [row["tokens"] for row in rows] == [1110, 0, 220]
    assert [row["cost_usd"] for row in rows] == pytest.approx([0.3, 0, 0.3])
    assert [row["questions"] for row in metrics.daily(3, "ui")] == [1, 0, 2]


def test_recent_questions(metrics, usage):
    rows = metrics.recent_questions(7)
    assert " ".join(rows[0]) == (
        "asked_at username source run_tag model_id status latency_s steps llm_calls "
        "input_tokens output_tokens cost_usd sql_errors guard_blocks rating consent "
        "question answer sql error"
    )
    assert [row["status"] for row in rows] == ["no_results", "answered", "answered", "failed"]
    assert [row["rating"] for row in rows] == [0, 1, None, None]
    assert rows[1]["cost_usd"] == 0.1 and rows[1]["llm_calls"] == 1
    assert (rows[2]["run_tag"], rows[2]["model_id"], rows[2]["cost_usd"]) == ("r1", "qwen", None)
    assert rows[3]["consent"] is False
    assert rows[3]["question"] is rows[3]["answer"] is rows[3]["sql"] is None
    assert len(metrics.recent_questions(7, limit=2)) == 2
    assert len(metrics.recent_questions(7, "ui")) == 3


def test_recent_sessions_and_events(metrics, usage):
    rows = metrics.recent_sessions(7)
    assert " ".join(rows[0]) == (
        "started_at last_seen_at ended_at username role ip user_agent consent questions cost_usd"
    )
    assert [row["username"] for row in rows] == ["ana", "adm", "ana"]
    assert [row["questions"] for row in rows] == [0, 1, 3]
    assert [row["cost_usd"] for row in rows] == pytest.approx([0, 0.3, 9.3])
    assert len(metrics.recent_sessions(7, limit=1)) == 1

    events = metrics.recent_events(7)
    assert list(events[0]) == ["at", "event", "username", "ip", "user_agent"]
    assert [row["event"] for row in events] == ["consent_yes"] + ["login_ok"] * 3
    assert len(metrics.recent_events(7, limit=2)) == 2


def test_bad_arguments_are_refused(metrics):
    with pytest.raises(ValueError, match="unknown source"):
        metrics.totals(7, "ui' or true --")
    with pytest.raises(ValueError, match="days"):
        metrics.daily(0)
