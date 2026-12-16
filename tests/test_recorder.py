from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from psycopg.rows import dict_row

from rastro.agent.record import AskContext, build_recorder
from rastro.agent.run import Agent, Answer
from rastro.config import get_settings
from rastro.llm import LLMCall, LLMError
from rastro.store.recorder import PostgresRecorder
from rastro.store.sessions import SessionStore
from support import ScriptedLLM

QUESTION = "Quanto o município de Lages recebeu?"


@pytest.fixture
def recorder(app_db):
    return PostgresRecorder(get_settings().app_dsn)


def answer(**changes) -> Answer:
    fields = {
        "question": QUESTION,
        "status": "answered",
        "text": "Recebeu R$ 10,00.",
        "sql": "select 10",
        "rows": ((10,),),
        "model": "qwen",
        "model_id": "qwen3-8b",
        "provider": "ollama",
        "steps": 2,
        "latency_s": 3.21,
        "input_tokens": 300,
        "output_tokens": 30,
        "cached_input_tokens": 100,
        "cost_usd": 0.0123,
        "calls": (
            LLMCall(1.5, 100, 10, 0, 0.004, 1),
            LLMCall(1.7, 200, 20, 100, 0.0083, 0),
        ),
    }
    return Answer(**(fields | changes))


def rows(app_db, table, order="1"):
    app_db.rollback()
    with app_db.cursor(row_factory=dict_row) as cur:
        return cur.execute(f"select * from app.{table} order by {order}").fetchall()


def test_stores_the_answer_and_one_row_per_call(app_db, recorder):
    session = SessionStore(get_settings().app_dsn).start("ana", "guest", "10.0.0.1", "Firefox")
    context = AskContext("ui", "ana", "guest", session, consent=True, run_tag="t1")
    question_id = recorder.record(answer(), context)

    (row,) = rows(app_db, "questions")
    assert row["id"] == question_id
    assert str(row["session_id"]) == session
    assert (row["username"], row["source"], row["run_tag"]) == ("ana", "ui", "t1")
    assert (row["model_id"], row["provider"], row["model"]) == ("qwen3-8b", "ollama", "qwen")
    assert (row["question"], row["answer"], row["sql"]) == (
        QUESTION,
        "Recebeu R$ 10,00.",
        "select 10",
    )
    assert float(row["cost_usd"]) == 0.0123 and float(row["latency_s"]) == 3.21
    assert (row["input_tokens"], row["output_tokens"], row["cached_tokens"]) == (300, 30, 100)
    assert (row["llm_calls"], row["result_rows"], row["steps"]) == (2, 1, 2)

    calls = rows(app_db, "llm_calls", "n")
    assert [(c["question_id"], c["n"], c["input_tokens"], c["tool_calls"]) for c in calls] == [
        (question_id, 1, 100, 1),
        (question_id, 2, 200, 0),
    ]


def test_without_consent_only_numbers_are_kept(app_db, recorder):
    recorder.record(answer(), AskContext("ui", consent=False))
    (row,) = rows(app_db, "questions")
    assert row["question"] is row["answer"] is row["sql"] is None
    assert row["consent"] is False and row["session_id"] is None
    assert row["question_chars"] == len(QUESTION)
    assert row["input_tokens"] == 300


def test_a_model_outside_the_catalog_has_no_id_and_no_cost(app_db, recorder):
    recorder.record(answer(model_id="", provider="", cost_usd=None, calls=()), AskContext())
    (row,) = rows(app_db, "questions")
    assert row["model_id"] is row["provider"] is row["cost_usd"] is None
    assert rows(app_db, "llm_calls") == []


@pytest.mark.parametrize(
    ("error", "kept"),
    [
        (f'Model server returned 400: {{"input": "{QUESTION}"}}', "Model server returned 400"),
        (f"Claude API returned 529: {QUESTION}", "Claude API returned 529"),
        (f"Model server sent an unexpected reply: {QUESTION}", None),
        (f"Could not reach the model server at http://x: {QUESTION}", None),
        ("Agent stopped: step_limit", "Agent stopped: step_limit"),
        (f"{QUESTION}: not understood", "error"),
        (QUESTION, "error"),
    ],
)
def test_without_consent_an_error_never_holds_the_question(app_db, recorder, error, kept):
    failed = answer(status="failed", error=error, calls=(LLMCall(1.0, error=error),))
    recorder.record(failed, AskContext("ui", consent=False))
    for table in ("questions", "llm_calls"):
        (row,) = rows(app_db, table)
        assert row["error"] and "Lages" not in row["error"]
        assert QUESTION not in str(row)
        if kept:
            assert row["error"] == kept


def test_with_consent_errors_are_redacted_and_cut(app_db, recorder):
    error = "Model server returned 401: bad key sk-proj-abcdef123456 " + "x" * 500
    recorder.record(answer(error=error, calls=(LLMCall(1.0, error=error),)), AskContext("ui"))
    for table in ("questions", "llm_calls"):
        (row,) = rows(app_db, table)
        assert "abcdef" not in row["error"] and "[oculto]" in row["error"]
        assert len(row["error"]) == 300


def test_texts_postgres_rejects_are_still_recorded(app_db, recorder):
    recorder.record(answer(question="a\x00b\ud800", text="c\x00"), AskContext("ui"))
    (row,) = rows(app_db, "questions")
    assert (row["question"], row["answer"]) == ("ab?", "c")


def test_a_failed_call_leaves_nothing_behind(app_db, recorder):
    broken = answer(calls=(LLMCall(1.0), LLMCall(None)))
    with pytest.raises(psycopg.Error):
        recorder.record(broken, AskContext())
    assert rows(app_db, "questions") == []


def test_an_unreachable_database_raises(app_db):
    dsn = get_settings().model_copy(update={"postgres_port": 1}).app_dsn
    with pytest.raises(psycopg.OperationalError):
        PostgresRecorder(dsn).record(answer(), AskContext())


def test_many_threads_can_record_at_once(app_db, recorder):
    with ThreadPoolExecutor(8) as pool:
        ids = list(pool.map(lambda _: recorder.record(answer(), AskContext()), range(24)))
    assert len(set(ids)) == 24


def test_the_agent_gives_the_answer_its_row_id(app_db):
    conn = psycopg.connect(get_settings().readonly_dsn)
    with conn:
        agent = Agent(
            ScriptedLLM(LLMError(f"Model server returned 500: {QUESTION}")),
            conn,
            recorder=build_recorder(get_settings()),
        )
        result = agent.ask(QUESTION, context=AskContext("ui", consent=False))
    (row,) = rows(app_db, "questions")
    assert (result.record_id, row["status"]) == (row["id"], "failed")
    assert row["error"] == "Model server returned 500"
