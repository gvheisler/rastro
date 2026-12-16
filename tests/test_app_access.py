"""The app as a visitor on the public link meets it: login, notice, roles and limits."""

import re
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from rastro.app import access, services
from rastro.auth import hash_password
from support import ScriptedLLM, say, sql

APP = Path(__file__).parents[1] / "src" / "rastro" / "app" / "streamlit_app.py"
MODELS = """
[providers.local]
kind = "openai"
base_url = "http://localhost:1/v1"
[providers.paid]
kind = "openai"
base_url = "http://localhost:2/v1"
api_key_env = "PAID_API_KEY"

[[models]]
id = "free"
provider = "local"
model = "free-model"
label = "Modelo livre"
price_in = 0
price_out = 0
public = true

[[models]]
id = "cheap"
provider = "paid"
model = "cheap-model"
label = "Modelo barato"
price_in = 1000.0
price_out = 1000.0
public = true

[[models]]
id = "strong"
provider = "paid"
model = "strong-model"
label = "Modelo forte"
price_in = 5000.0
price_out = 5000.0
"""
COUNT = "select count(distinct codigo_emenda) as n from emendas"
SECRET = "sk-proj-abcdefghijklmnopqrstuvwxyz123456"


@pytest.fixture
def site(app_db, monkeypatch, tmp_path):
    """The app with both accounts, a metrics store and scripted models."""
    path = tmp_path / "models.toml"
    path.write_text(MODELS, encoding="utf-8")
    monkeypatch.setenv("RASTRO_MODELS_FILE", str(path))
    monkeypatch.setenv("PAID_API_KEY", SECRET)
    monkeypatch.setenv("RASTRO_ADMIN_PASSWORD_HASH", hash_password("senha-admin"))
    monkeypatch.setenv("RASTRO_GUEST_PASSWORD_HASH", hash_password("senha-guest"))
    used = []

    def llm_for(spec):
        llm = ScriptedLLM(*site.completions)
        llm.model, llm.spec = spec.model, spec
        site.completions = []
        used.append(spec.id)
        return llm

    class Site:
        completions: list = []
        used_models = used
        db = app_db

        def open(self) -> AppTest:
            return AppTest.from_file(str(APP), default_timeout=30).run()

        def login(self, username, password, consent: bool | None = True) -> AppTest:
            at = enter(self.open(), username, password)
            if consent is not None:
                button(at, "Concordo" if consent else "Usar sem salvar").click().run()
            return at

        def guest(self, consent: bool | None = True) -> AppTest:
            return self.login("convidado", "senha-guest", consent)

        def admin(self) -> AppTest:
            return self.login("admin", "senha-admin")

        def rows(self, query):
            rows = app_db.execute(query).fetchall()
            app_db.rollback()
            return rows

    site = Site()
    monkeypatch.setattr(services, "llm_for", llm_for)
    monkeypatch.setattr(access, "visitor", lambda: ("203.0.113.7", "pytest"))
    st.cache_resource.clear()
    yield site
    st.cache_resource.clear()


def enter(at: AppTest, username: str, password: str) -> AppTest:
    at.text_input[0].set_value(username)
    at.text_input[1].set_value(password)
    return at.button[0].click().run()


def button(at: AppTest, label: str):
    return next(b for b in at.button if b.label.startswith(label))


def ask(at: AppTest, question: str) -> AppTest:
    return at.chat_input[0].set_value(question).run()


def everything(at: AppTest) -> str:
    return str(at)


def test_a_visitor_sees_only_the_login(site):
    at = site.open()
    assert not at.exception
    assert len(at.chat_input) == 0 and len(at.sidebar.selectbox) == 0
    assert [t.label for t in at.text_input] == ["Usuário", "Senha"]


def test_the_app_stays_closed_when_no_account_is_configured(site, monkeypatch):
    monkeypatch.setenv("RASTRO_ADMIN_PASSWORD_HASH", "")
    monkeypatch.setenv("RASTRO_GUEST_PASSWORD_HASH", "")
    at = site.open()
    assert "não foi configurado" in at.error[0].value
    assert len(at.text_input) == 0 and len(at.chat_input) == 0


def test_a_wrong_password_does_not_enter_and_is_logged(site):
    at = enter(site.open(), "convidado", "errada")
    assert "incorretos" in at.error[0].value
    assert len(at.chat_input) == 0
    assert site.rows("select event, username from app.access_log") == [("login_fail", "convidado")]


def test_the_notice_comes_before_the_chat(site):
    at = site.guest(consent=None)
    assert len(at.chat_input) == 0
    assert "endereço IP" in " ".join(m.value for m in at.markdown)
    button(at, "Concordo").click().run()
    assert len(at.chat_input) == 1


def test_texts_are_stored_with_consent(site):
    at = site.guest()
    site.completions = [sql(COUNT), say("São muitas.")]
    ask(at, "Quantas emendas existem?")
    assert not at.exception
    row = site.rows("select username, question, answer, model_id, consent from app.questions")
    assert row == [("convidado", "Quantas emendas existem?", "São muitas.", "free", True)]


def test_only_numbers_are_stored_without_consent(site):
    at = site.guest(consent=False)
    site.completions = [sql(COUNT), say("São muitas.")]
    ask(at, "Quantas emendas existem?")
    row = site.rows("select question, answer, sql, status, consent from app.questions")
    assert row == [(None, None, None, "answered", False)]


def test_consent_can_be_withdrawn_in_the_sidebar(site):
    at = site.guest()
    at.sidebar.toggle[0].set_value(False).run()
    site.completions = [sql(COUNT), say("ok")]
    ask(at, "Quantas emendas existem?")
    assert site.rows("select question from app.questions") == [(None,)]


def test_a_guest_picks_among_public_models_and_the_choice_answers(site):
    at = site.guest()
    assert at.sidebar.selectbox[0].options == ["Modelo livre", "Modelo barato"]
    at.sidebar.selectbox[0].select_index(1).run()
    site.completions = [sql(COUNT), say("ok")]
    ask(at, "Quantas emendas existem?")
    assert site.used_models == ["cheap"]
    assert "cheap-model" in " ".join(c.value for c in at.caption)


def test_the_admin_sees_every_model(site):
    assert len(site.admin().sidebar.selectbox[0].options) == 3


def test_the_daily_question_limit_holds_across_logins(site, monkeypatch):
    monkeypatch.setenv("RASTRO_USER_DAILY_QUESTIONS", "1")
    at = site.guest()
    site.completions = [sql(COUNT), say("ok")]
    ask(at, "Quantas emendas existem?")
    again = site.guest()
    ask(again, "Quantos convênios existem?")
    assert "limite de perguntas" in again.warning[0].value
    assert len(site.used_models) == 1


def test_the_daily_budget_stops_paid_models_only(site, monkeypatch):
    monkeypatch.setenv("RASTRO_DAILY_BUDGET_USD", "0")
    at = site.guest()
    at.sidebar.selectbox[0].select_index(1).run()
    ask(at, "Quantas emendas existem?")
    assert "limite de gasto" in at.warning[0].value
    at.sidebar.selectbox[0].select_index(0).run()
    site.completions = [sql(COUNT), say("ok")]
    ask(at, "Quantas emendas existem?")
    assert site.used_models == ["free"]


def test_a_guest_gets_a_generic_error_and_the_admin_a_redacted_one(site):
    from rastro.llm import LLMError

    failure = f"Model server returned 401: bad key {SECRET}"
    at = site.guest()
    site.completions = [LLMError(failure)]
    ask(at, "Quantas emendas existem?")
    assert "401" not in at.error[0].value
    assert SECRET not in everything(at)

    at = site.admin()
    site.completions = [LLMError(failure)]
    ask(at, "Quantas emendas existem?")
    assert "401" not in at.error[0].value
    details = next(e for e in at.expander if e.label == "Detalhes técnicos")
    assert "401" in details.code[0].value
    assert SECRET not in everything(at)


def test_logging_out_forgets_the_conversation(site):
    at = site.guest()
    site.completions = [sql(COUNT), say("Resposta anterior.")]
    ask(at, "Quantas emendas existem?")
    button(at, "Sair").click().run()
    assert len(at.chat_input) == 0
    assert "Resposta anterior." not in everything(at)
    events = [row[0] for row in site.rows("select event from app.access_log order by id")]
    assert events == ["login_ok", "consent_yes", "logout"]


def test_an_idle_session_expires(site, monkeypatch):
    at = site.guest()
    user = at.session_state.user
    user.last_active -= 3 * 60 * 60
    at.run()
    assert len(at.chat_input) == 0
    assert "expirou" in at.info[0].value


def log_in_and_keep_cookie(site, monkeypatch) -> AppTest:
    """Log in as the guest, answer the notice, and make reloads send the cookie the page set."""
    at = site.guest(consent=None)
    script = next(e.proto.body for e in at.get("html") if "document.cookie" in e.proto.body)
    token = re.search(r"rastro_session=([\w-]+)", script).group(1)
    button(at, "Concordo").click().run()
    monkeypatch.setattr(access, "remembered_token", lambda: token)
    return at


def test_reloading_the_page_keeps_the_login_and_the_consent(site, monkeypatch):
    log_in_and_keep_cookie(site, monkeypatch)
    reloaded = site.open()
    assert not reloaded.exception
    assert len(reloaded.chat_input) == 1
    assert reloaded.session_state.user.username == "convidado"
    assert reloaded.session_state.user.consent is True


def test_logging_out_is_remembered_after_a_reload(site, monkeypatch):
    at = log_in_and_keep_cookie(site, monkeypatch)
    button(at, "Sair").click().run()
    assert len(at.chat_input) == 0
    assert len(site.open().chat_input) == 0


def test_logging_out_in_one_tab_closes_the_others(site, monkeypatch):
    first = log_in_and_keep_cookie(site, monkeypatch)
    second = site.open()
    button(first, "Sair").click().run()
    second.session_state.user.last_touch -= 2 * access.TOUCH_EVERY_S
    second.run()
    assert len(second.chat_input) == 0
    assert "encerrada" in second.info[0].value


def test_an_idle_tab_does_not_end_the_session_another_tab_is_using(site, monkeypatch):
    first = log_in_and_keep_cookie(site, monkeypatch)
    site.open()
    first.session_state.user.last_active -= 3 * 60 * 60
    first.run()
    assert len(first.chat_input) == 0
    assert len(site.open().chat_input) == 1


def admin_page(name: str, role: str) -> None:
    import rastro.app.admin as admin
    from rastro.app.access import User

    getattr(admin, name)(User("alguem", role, consent=True))


@pytest.mark.parametrize("name", ["render_metrics", "render_access"])
def test_admin_pages_refuse_a_guest(site, name):
    at = AppTest.from_function(admin_page, args=(name, "guest"), default_timeout=30).run()
    assert not at.exception
    assert len(at.title) == 0 and len(at.dataframe) == 0


def test_the_dashboard_shows_what_was_asked(site):
    at = site.guest()
    site.completions = [sql(COUNT), say("São muitas.")]
    ask(at, "Quantas emendas existem?")

    page = AppTest.from_function(
        admin_page, args=("render_metrics", "admin"), default_timeout=30
    ).run()
    assert not page.exception
    assert page.metric[0].value == "1"
    assert "free" in page.dataframe[0].value["model_id"].tolist()

    page = AppTest.from_function(
        admin_page, args=("render_access", "admin"), default_timeout=30
    ).run()
    assert not page.exception
    assert page.dataframe[0].value["username"].tolist() == ["convidado"]


def test_the_dashboard_opens_empty(site):
    for name in ("render_metrics", "render_access"):
        page = AppTest.from_function(admin_page, args=(name, "admin"), default_timeout=30).run()
        assert not page.exception


def test_exported_cells_are_not_run_as_formulas():
    import pandas as pd

    from rastro.app.admin import csv

    text = csv(pd.DataFrame({"question": ["=HYPERLINK(1)", "x;=1+1;y"]})).decode("utf-8-sig")
    assert "'=HYPERLINK(1)" in text
    assert '"x;=1+1;y"' in text


class FakeContext:
    ip_address = "172.18.0.3"

    def __init__(self, *forwarded):
        self.headers = self
        self._forwarded = list(forwarded)

    def get_all(self, name):
        return self._forwarded if name == "X-Forwarded-For" else []


@pytest.mark.parametrize(
    ("trust", "forwarded", "expected"),
    [
        ("true", ["1.1.1.1, 198.51.100.4"], "198.51.100.4"),
        ("true", ["1.1.1.1", "198.51.100.4"], "198.51.100.4"),
        ("true", [], "172.18.0.3"),
        ("false", ["198.51.100.4"], "172.18.0.3"),
    ],
)
def test_only_the_proxy_entry_of_forwarded_for_is_believed(monkeypatch, trust, forwarded, expected):
    monkeypatch.setenv("POSTGRES_PASSWORD", "x")
    monkeypatch.setenv("READONLY_PASSWORD", "y")
    monkeypatch.setenv("RASTRO_TRUST_PROXY", trust)
    st.cache_resource.clear()
    monkeypatch.setattr(st, "context", FakeContext(*forwarded))
    assert access.client_ip() == expected
    st.cache_resource.clear()


def test_questions_in_progress_count_towards_the_limits(site, monkeypatch):
    from rastro.llm import ModelSpec

    monkeypatch.setenv("RASTRO_USER_DAILY_QUESTIONS", "2")
    monkeypatch.setenv("RASTRO_MAX_CONCURRENT", "3")
    monkeypatch.setenv("RASTRO_DAILY_BUDGET_USD", "0.05")
    paid = ModelSpec("p", "paid", "p", price_in=1.0, price_out=1.0)
    free = ModelSpec("f", "local", "f", price_in=0, price_out=0)

    def guest(ip):
        return access.User("convidado", "guest", session_id="s", ip=ip)

    with access.admission(guest("1"), paid, "a") as first:
        assert first is None
        with access.admission(guest("2"), paid, "b") as over_budget:
            assert "limite de gasto" in over_budget
        with access.admission(guest("1"), free, "b") as second:
            assert second is None
            with access.admission(guest("1"), free, "c") as over_quota:
                assert "limite de perguntas" in over_quota
            with (
                access.admission(guest("3"), free, "d"),
                access.admission(guest("4"), free, "e") as crowded,
            ):
                assert "em andamento" in crowded

    with pytest.raises(KeyboardInterrupt), access.admission(guest("1"), paid, "a"):
        raise KeyboardInterrupt
    with access.admission(guest("1"), paid, "a") as freed:
        assert freed is None


def test_turning_consent_on_and_right_off_is_respected(site):
    at = site.guest(consent=False)
    at.sidebar.toggle[0].set_value(True).run()
    at.sidebar.toggle[0].set_value(False).run()
    assert at.sidebar.toggle[0].value is False
    site.completions = [sql(COUNT), say("ok")]
    ask(at, "Quantas emendas existem?")
    assert site.rows("select question from app.questions") == [(None,)]


def test_the_model_can_be_changed_twice_in_a_row(site):
    at = site.admin()
    for index in (1, 2, 1):
        at.sidebar.selectbox[0].select_index(index).run()
    site.completions = [sql(COUNT), say("ok")]
    ask(at, "Quantas emendas existem?")
    assert site.used_models == ["cheap"]


def test_the_login_cannot_be_turned_off_behind_a_proxy(site, monkeypatch):
    monkeypatch.setenv("RASTRO_AUTH_DISABLED", "true")
    monkeypatch.setenv("RASTRO_TRUST_PROXY", "true")
    at = site.open()
    assert len(at.chat_input) == 0 and len(at.text_input) == 2


def test_filtering_questions_by_status_keeps_the_page_up(site):
    from rastro.llm import LLMError

    at = site.guest()
    site.completions = [sql(COUNT), say("ok")]
    ask(at, "Quantas emendas existem?")
    site.completions = [LLMError("Model server returned 500: x")]
    ask(at, "Quantos convênios existem?")
    page = AppTest.from_function(
        admin_page, args=("render_metrics", "admin"), default_timeout=30
    ).run()
    for status in ("Respondida", "Falhou"):
        page.multiselect[0].set_value([status]).run()
        assert not page.exception
        assert len(page.dataframe[1].value) == 1
