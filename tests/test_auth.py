import logging
from concurrent.futures import ThreadPoolExecutor

import pytest

from rastro import auth
from rastro.auth import Account, Authenticator, LoginResult, hash_password, verify_password
from rastro.config import get_settings
from rastro.store.sessions import SessionStore

DEFAULT_N = auth.SCRYPT_N
IP = "10.0.0.1"
ADMIN, GUEST = "senha-do-admin", "senha do convidado ç"


@pytest.fixture(autouse=True)
def _cheap_scrypt(monkeypatch):
    monkeypatch.setattr(auth, "SCRYPT_N", 2**4)


@pytest.fixture
def settings(app_db):
    app_db.autocommit = True
    return get_settings().model_copy(
        update={
            "rastro_admin_user": "Admin",
            "rastro_admin_password_hash": hash_password(ADMIN),
            "rastro_guest_password_hash": hash_password(GUEST),
            "rastro_max_login_attempts": 3,
        }
    )


@pytest.fixture
def store(settings):
    return SessionStore(settings.app_dsn)


@pytest.fixture
def authenticator(settings, store):
    return Authenticator(settings, store)


def events(app_db) -> list[tuple]:
    return app_db.execute("select event, username, ip from app.access_log order by id").fetchall()


def test_default_cost_is_the_owasp_one_and_works(monkeypatch):
    monkeypatch.setattr(auth, "SCRYPT_N", DEFAULT_N)
    stored = hash_password("correta")
    assert stored.startswith("scrypt:131072:8:1:") and "$" not in stored
    assert verify_password("correta", stored)
    assert not verify_password("errada", stored)


def test_hashes_are_salted_and_carry_their_own_cost(monkeypatch):
    first, second = hash_password("abc"), hash_password("abc")
    assert first != second
    monkeypatch.setattr(auth, "SCRYPT_N", 2**5)
    assert verify_password("abc", first) and verify_password("abc", f" {second}\n")


@pytest.mark.parametrize(
    "stored",
    [
        "",
        "abc",
        "abc:def",
        "bcrypt:16:8:1:{salt}:{hash}",
        "scrypt:16:8:1:{salt}",
        "scrypt:16:8:1:{salt}:",
        "scrypt:16:8:1::{hash}",
        "scrypt:16:8:1:zz:{hash}",
        "scrypt:17:8:1:{salt}:{hash}",
        "scrypt:0:8:1:{salt}:{hash}",
        "scrypt:-16:8:1:{salt}:{hash}",
        "scrypt:16:0:1:{salt}:{hash}",
        "scrypt:16:8:0:{salt}:{hash}",
        "scrypt:1073741824:8:1:{salt}:{hash}",
        "scrypt:16:8:99999999:{salt}:{hash}",
        "scrypt:x:8:1:{salt}:{hash}",
    ],
)
def test_malformed_hashes_never_match(stored):
    *_, salt, digest = hash_password("abc").split(":")
    assert verify_password("abc", stored.format(salt=salt, hash=digest)) is False


def test_password_length_is_bounded():
    longest = "a" * auth.MAX_PASSWORD_CHARS
    assert verify_password(longest, hash_password(longest))
    assert not verify_password(longest + "a", hash_password(longest))
    for password in ("", longest + "a"):
        with pytest.raises(ValueError):
            hash_password(password)


def test_login_opens_a_session(app_db, authenticator):
    result = authenticator.login("  ADMIN ", ADMIN, IP, "Firefox")
    assert result.status == "ok"
    assert result.account == Account("Admin", "admin")
    query = "select id::text, username, role, ip, user_agent from app.sessions"
    assert app_db.execute(query).fetchall() == [
        (result.session_id, "Admin", "admin", IP, "Firefox")
    ]
    guest = authenticator.login("convidado", GUEST, IP, None)
    assert guest.account == Account("convidado", "guest")


def test_wrong_passwords_and_unknown_users_look_the_same(app_db, authenticator):
    attempts = (
        ("admin", GUEST),
        ("convidado", ADMIN),
        ("root", ADMIN),
        ("", ""),
        ("a\x00\ud800", "x"),
    )
    for username, password in attempts:
        assert authenticator.login(username, password, IP, None) == LoginResult("invalid")
    assert [event for event, *_ in events(app_db)] == ["login_fail"] * 5
    assert app_db.execute("select count(*) from app.sessions").fetchone() == (0,)


def test_unknown_users_cost_one_hash_like_known_ones(authenticator, monkeypatch):
    costs = []
    real = auth._scrypt

    def counted(password, salt, n, r, p, length):
        costs.append((n, r, p, length))
        return real(password, salt, n, r, p, length)

    monkeypatch.setattr(auth, "_scrypt", counted)
    authenticator.login("admin", "errada", IP, None)
    authenticator.login("ninguem", "errada", IP, None)
    assert len(costs) == 2 and costs[0] == costs[1]


def test_lockout_is_per_username_and_address_and_expires(app_db, authenticator):
    for username in ("admin", "Admin ", "ADMIN"):
        assert authenticator.login(username, "errada", IP, None).status == "invalid"
    assert authenticator.login("admin", ADMIN, IP, None) == LoginResult("locked")
    assert authenticator.login("admin", "errada", IP, None).status == "locked"
    assert [event for event, *_ in events(app_db)] == ["login_fail"] * 3 + ["locked"] * 2
    assert authenticator.login("convidado", GUEST, IP, None).status == "ok"
    assert authenticator.login("admin", ADMIN, "10.0.0.2", None).status == "ok"

    app_db.execute(
        "update app.access_log set at = at - interval '15 minutes' where event = 'login_fail'"
    )
    assert authenticator.login("admin", ADMIN, IP, None).status == "ok"


def test_unknown_users_are_locked_too(authenticator):
    statuses = [authenticator.login("root", "x", IP, None).status for _ in range(4)]
    assert statuses == ["invalid"] * 3 + ["locked"]


def test_a_login_resets_the_count(authenticator):
    for _ in range(2):
        for _ in range(2):
            assert authenticator.login("admin", "errada", IP, None).status == "invalid"
        assert authenticator.login("admin", ADMIN, IP, None).status == "ok"


def test_parallel_guesses_do_not_beat_the_lockout(authenticator):
    with ThreadPoolExecutor(10) as pool:
        results = list(
            pool.map(lambda _: authenticator.login("admin", "errada", IP, None).status, range(10))
        )
    assert sorted(results) == ["invalid"] * 3 + ["locked"] * 7


def test_nobody_gets_in_when_the_store_is_down(settings, caplog):
    down = settings.model_copy(update={"postgres_port": 1})
    with caplog.at_level(logging.DEBUG):
        result = Authenticator(settings, SessionStore(down.app_dsn)).login("admin", ADMIN, IP, None)
    assert result == LoginResult("unavailable")
    assert ADMIN not in caplog.text and "app_test" not in caplog.text


@pytest.mark.parametrize(
    ("broken", "password"), [("log_event", "errada"), ("start", ADMIN), ("recent_failures", ADMIN)]
)
def test_an_attempt_that_cannot_be_recorded_is_unavailable(
    authenticator, store, monkeypatch, broken, password
):
    def fail(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(store, broken, fail)
    assert authenticator.login("admin", password, IP, None) == LoginResult("unavailable")


def test_the_attempted_password_is_never_stored(app_db, authenticator, caplog):
    with caplog.at_level(logging.DEBUG):
        authenticator.login("admin", "segredo-digitado", IP, "Firefox")
    stored = app_db.execute("select l::text from app.access_log l").fetchall()
    assert "segredo-digitado" not in str(stored) + caplog.text


def test_an_account_without_a_hash_does_not_exist(settings, store):
    only_guest = settings.model_copy(update={"rastro_admin_password_hash": None})
    authenticator = Authenticator(only_guest, store)
    assert authenticator.enabled
    for password in (ADMIN, ""):
        assert authenticator.login("admin", password, IP, None).status == "invalid"
    nobody = only_guest.model_copy(update={"rastro_guest_password_hash": None})
    assert not Authenticator(nobody, store).enabled


def test_a_malformed_hash_is_reported_without_showing_it(settings, store, caplog):
    plain = settings.model_copy(update={"rastro_admin_password_hash": "senha-em-claro"})
    authenticator = Authenticator(plain, store)
    assert "admin password hash is malformed" in caplog.text
    assert "senha-em-claro" not in caplog.text
    assert authenticator.login("admin", "senha-em-claro", IP, None).status == "invalid"


def test_accounts_need_distinct_names(settings, store):
    same = settings.model_copy(update={"rastro_guest_user": " ADMIN"})
    with pytest.raises(ValueError, match="same username"):
        Authenticator(same, store)
    off = same.model_copy(update={"rastro_guest_password_hash": None})
    assert Authenticator(off, store).enabled
    with pytest.raises(ValueError, match="no username"):
        Authenticator(settings.model_copy(update={"rastro_admin_user": " "}), store)


def test_a_flood_of_made_up_usernames_locks_the_address():
    class Store:
        def recent_failures(self, name, ip, minutes):
            return 0

        def address_failures(self, ip, minutes):
            return 1000

        def log_event(self, *args, **kwargs):
            pass

    login = Authenticator(get_settings(), Store())
    assert login.login("anyone", "secret", "10.0.0.1", None).status == "locked"


def test_a_login_can_be_resumed_with_its_token(authenticator):
    result = authenticator.login("admin", ADMIN, IP, None)
    resumed = authenticator.resume(result.token, 60)
    assert resumed.account == result.account
    assert resumed.session_id == result.session_id
    assert authenticator.resume(result.token + "x", 60) is None
    assert authenticator.resume("", 60) is None


def test_the_database_does_not_hold_the_token(authenticator, app_db):
    token = authenticator.login("admin", ADMIN, IP, None).token
    stored = app_db.execute("select token_hash from app.sessions").fetchone()[0]
    assert stored and token not in stored


def test_a_new_password_forgets_the_remembered_logins(settings, store, authenticator):
    token = authenticator.login("admin", ADMIN, IP, None).token
    changed = settings.model_copy(
        update={"rastro_admin_password_hash": hash_password("outra-senha-longa")}
    )
    assert Authenticator(changed, store).resume(token, 60) is None
