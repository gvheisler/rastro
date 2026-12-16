from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg
import pytest

from rastro.agent.record import AskContext
from rastro.agent.run import Answer
from rastro.config import get_settings
from rastro.store.recorder import PostgresRecorder
from rastro.store.sessions import SessionStore
from support import scalar

IP = "10.0.0.1"


@pytest.fixture
def store(app_db):
    app_db.autocommit = True
    return SessionStore(get_settings().app_dsn)


def ask(session_id=None, username="ana", source="ui", cost=0.5, consent=True) -> int:
    recorder = PostgresRecorder(get_settings().app_dsn)
    answer = Answer("Quanto?", "answered", "10", model="m", cost_usd=cost)
    context = AskContext(source, username, session_id=session_id, consent=consent)
    question_id = recorder.record(answer, context)
    assert question_id is not None
    return question_id


def events(app_db) -> list[str]:
    return [e for (e,) in app_db.execute("select event from app.access_log order by id")]


def local_midnight() -> datetime:
    now = datetime.now(ZoneInfo("America/Sao_Paulo"))
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def test_a_session_from_login_to_logout(app_db, store):
    session_id = store.start("ana", "guest", IP, "Firefox")
    query = "select username, role, ip, user_agent, consent, ended_at from app.sessions"
    assert app_db.execute(query).fetchone() == ("ana", "guest", IP, "Firefox", None, None)

    started = scalar(app_db, "select last_seen_at from app.sessions")
    store.touch(session_id)
    assert scalar(app_db, "select last_seen_at from app.sessions") > started

    store.set_consent(session_id, False)
    store.set_consent(session_id, True)
    assert scalar(app_db, "select consent and consent_at is not null from app.sessions")

    store.end(session_id)
    ended = scalar(app_db, "select ended_at from app.sessions")
    store.end(session_id)
    store.end(session_id, "timeout")
    assert ended is not None
    assert scalar(app_db, "select ended_at from app.sessions") == ended
    assert events(app_db) == ["login_ok", "consent_no", "consent_yes", "logout"]
    query = "select distinct session_id::text, username, ip, user_agent from app.access_log"
    assert app_db.execute(query).fetchall() == [(session_id, "ana", IP, "Firefox")]


def test_a_session_can_time_out_but_not_end_by_another_event(app_db, store):
    session_id = store.start("ana", "guest", None, None)
    with pytest.raises(ValueError):
        store.end(session_id, "login_ok")
    store.end(session_id, "timeout")
    assert events(app_db) == ["login_ok", "timeout"]


def test_attacker_controlled_values_are_cut_and_cleaned(app_db, store):
    store.log_event("login_fail", username="u\x00" * 5000, ip="9" * 5000, user_agent="a" * 5000)
    store.log_event("login_fail", username="'; drop table app.sessions; --\ud800")
    query = "select length(username), length(ip), length(user_agent) from app.access_log"
    assert app_db.execute(query).fetchone() == (64, 64, 300)
    assert store.recent_failures("u\x00" * 5000, "9" * 5000, 15) == 1
    with pytest.raises(psycopg.errors.CheckViolation):
        store.log_event("made_up")


def test_failures_are_counted_per_username_and_address(store):
    for username, ip in (("ana", IP), ("ana", IP), ("ana", "10.0.0.2"), ("bia", IP), ("ana", None)):
        store.log_event("login_fail", username=username, ip=ip)
    store.log_event("locked", username="ana", ip=IP)
    assert store.recent_failures("ana", IP, 15) == 2
    assert store.recent_failures("ana", None, 15) == 1
    assert store.recent_failures("caio", IP, 15) == 0


def test_failures_expire_and_a_login_clears_them(app_db, store):
    store.log_event("login_fail", username="ana", ip=IP)
    app_db.execute("update app.access_log set at = now() - interval '16 minutes'")
    store.log_event("login_fail", username="ana", ip=IP)
    assert store.recent_failures("ana", IP, 15) == 1
    assert store.recent_failures("ana", IP, 20) == 2
    store.start("ana", "guest", "10.0.0.2", None)
    assert store.recent_failures("ana", IP, 15) == 1
    store.start("ana", "guest", IP, None)
    assert store.recent_failures("ana", IP, 15) == 0
    store.log_event("login_fail", username="ana", ip=IP)
    assert store.recent_failures("ana", IP, 15) == 1


def test_the_quota_survives_a_new_login_and_is_per_address(store):
    first, second = (store.start("ana", "guest", IP, None) for _ in range(2))
    other = store.start("ana", "guest", "10.0.0.2", None)
    unknown = store.start("ana", "guest", None, None)
    for session_id in (first, first, second, other, unknown):
        ask(session_id)
    ask(first, source="bench")
    ask(None)
    assert store.questions_today("ana", IP) == 3
    assert store.questions_today("ana", "10.0.0.2") == 1
    assert store.questions_today("ana", None) == 1
    assert store.questions_today("bia", IP) == 0


def test_the_budget_sums_every_source_and_skips_unknown_prices(store):
    assert store.spent_today() == 0.0
    for source, cost in (("ui", 0.5), ("cli", 0.25), ("bench", 0.125), ("ui", None)):
        ask(source=source, cost=cost)
    assert store.spent_today() == 0.875


def test_the_day_starts_at_midnight_in_sao_paulo(app_db, store):
    session_id = store.start("ana", "guest", IP, None)
    midnight = local_midnight()
    for asked_at in (midnight - timedelta(seconds=1), midnight):
        question_id = ask(session_id)
        app_db.execute(
            "update app.questions set asked_at = %s where id = %s", (asked_at, question_id)
        )
    assert store.questions_today("ana", IP) == 1
    assert store.spent_today() == 0.5


def test_feedback_is_replaced_and_its_comment_needs_consent(app_db, store):
    kept, anonymous = ask(), ask(consent=False)
    store.add_feedback(kept, 1)
    store.add_feedback(kept, 0, "valor errado")
    store.add_feedback(anonymous, 1, "perguntei sobre Lages")
    query = "select question_id, rating, comment from app.feedback order by 1"
    assert app_db.execute(query).fetchall() == [(kept, 0, "valor errado"), (anonymous, 1, None)]
    with pytest.raises(psycopg.errors.CheckViolation):
        store.add_feedback(kept, 5)


def test_a_remembered_session_is_found_by_its_token(app_db, store):
    session_id = store.start("ana", "guest", IP, None, token_hash="abc")
    store.set_consent(session_id, False)
    assert store.resume("abc", "ana", 60) == (session_id, IP, False)
    assert store.resume("abc", "bia", 60) is None
    assert store.resume("other", "ana", 60) is None


def test_an_ended_or_idle_session_is_not_resumed(app_db, store):
    ended = store.start("ana", "guest", IP, None, token_hash="ended")
    store.end(ended)
    assert store.resume("ended", "ana", 60) is None
    store.start("ana", "guest", IP, None, token_hash="idle")
    app_db.execute("update app.sessions set last_seen_at = now() - interval '61 minutes'")
    assert store.resume("idle", "ana", 60) is None


def test_touching_an_ended_session_says_so(app_db, store):
    session_id = store.start("ana", "guest", IP, None)
    assert store.touch(session_id) is True
    store.end(session_id)
    assert store.touch(session_id) is False


def test_only_an_idle_session_expires(app_db, store):
    session_id = store.start("ana", "guest", IP, None)
    store.expire(session_id, 60)
    assert store.touch(session_id) is True
    app_db.execute("update app.sessions set last_seen_at = now() - interval '61 minutes'")
    store.expire(session_id, 60)
    assert store.touch(session_id) is False
