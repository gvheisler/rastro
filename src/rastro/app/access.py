"""Who may use the app: login, idle timeout, the consent notice and the usage limits."""

import logging
import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import streamlit as st

from rastro.app import brand, services
from rastro.llm import ModelSpec
from rastro.llm.catalog import Role

log = logging.getLogger(__name__)
TOUCH_EVERY_S = 60
COOKIE = "rastro_session"
# Set aside from the daily budget for each paid question still being answered.
RESERVED_USD = 0.05

LOGIN_ERROR = {
    "invalid": "Usuário ou senha incorretos.",
    "locked": "Muitas tentativas. Espere alguns minutos e tente de novo.",
    "unavailable": "O login está fora do ar. Tente de novo em instantes.",
}
CONSENT_TEXT = """
Este é um projeto de portfólio em teste. Para acompanhar o uso, o sistema registra, de todos:

- data e hora de acesso, endereço IP e navegador;
- números de cada pergunta: modelo usado, tempo, tokens, custo e se deu certo.

**Com a sua autorização**, também ficam salvos o texto das suas perguntas, as respostas e o SQL
gerado. Eles servem para encontrar erros e melhorar o agente. Só o administrador tem acesso.

Salvando ou não, a pergunta é enviada ao provedor do modelo escolhido (OpenAI, Anthropic,
OpenRouter ou outro) para ser respondida. Não escreva dados pessoais.
"""


@dataclass
class User:
    username: str
    role: Role
    session_id: str | None = None
    ip: str | None = None
    # None until the consent notice is answered.
    consent: bool | None = None
    last_active: float = 0.0
    last_touch: float = 0.0

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def require_user() -> User:
    """The logged-in user; otherwise draws the login or the notice and stops the page."""
    user = current_user()
    if user is None:
        render_login()
        st.stop()
    if token := st.session_state.pop("new_token", None):
        remember(token)
    if user.consent is None:
        render_consent(user)
        st.stop()
    return user


def current_user() -> User | None:
    user: User | None = st.session_state.get("user")
    settings = services.settings()
    # Behind a proxy the app is on the internet: never open it there, whatever .env says.
    if user is None and settings.rastro_auth_disabled and not settings.rastro_trust_proxy:
        user = User("local", "admin", consent=True)
        st.session_state.user = user
    # Once per page load: a reload is a new Streamlit session, and only the cookie is left.
    if user is None and not st.session_state.get("resume_tried"):
        st.session_state.resume_tried = True
        user = _resume()
    if user is None:
        return None
    now = time.time()
    idle_limit = settings.rastro_session_idle_min * 60
    if user.session_id and now - user.last_active > idle_limit:
        _quietly("expire", user.session_id, settings.rastro_session_idle_min)
        _forget()
        st.session_state.login_notice = "Sua sessão expirou. Entre de novo."
        return None
    user.last_active = now
    if user.session_id and now - user.last_touch > TOUCH_EVERY_S:
        user.last_touch = now
        # None means the store could not be reached, which ends nothing.
        if _quietly("touch", user.session_id) is False:
            _forget()
            st.session_state.login_notice = "Sua sessão foi encerrada. Entre de novo."
            return None
    return user


def _resume() -> User | None:
    token, login = remembered_token(), services.authenticator()
    if not token or login is None:
        return None
    found = login.resume(token, services.settings().rastro_session_idle_min)
    if found is None:
        return None
    now = time.time()
    # The address of the login, which is the one the daily quota of this session counts.
    user = User(
        found.account.username,
        found.account.role,
        found.session_id,
        found.ip,
        consent=found.consent,
        last_active=now,
        last_touch=now,
    )
    st.session_state.user = user
    return user


def remembered_token() -> str | None:
    return st.context.cookies.get(COOKIE)


def remember(token: str) -> None:
    """Keep the token in a cookie that lasts while the browser is open. Streamlit cannot
    send Set-Cookie, so the page sets it, and it cannot be HttpOnly."""
    st.html(
        "<script>"
        f'document.cookie = "{COOKIE}={token}; Path=/; SameSite=Strict"'
        ' + (location.protocol === "https:" ? "; Secure" : "");'
        "</script>",
        unsafe_allow_javascript=True,
    )


def leave() -> None:
    """Log out: end the session and forget everything it had, conversation included."""
    user: User | None = st.session_state.get("user")
    if user and user.session_id:
        _quietly("end", user.session_id)
    _forget()


def _forget() -> None:
    st.session_state.clear()
    # Otherwise the cookie this page was loaded with could bring the session straight back.
    st.session_state.resume_tried = True


def render_login() -> None:
    login = services.authenticator()
    with st.container(key="access"):
        st.title("Rastro", anchor=False)
        if login is None:
            brand.notice(
                "error",
                "O acesso ainda não foi configurado neste servidor. Defina APP_DB_PASSWORD e a "
                "senha de pelo menos uma conta (ver .env.example).",
            )
            return
        st.caption("Perguntas em português sobre emendas parlamentares para Santa Catarina.")
        notice = st.session_state.pop("login_notice", None)
        if notice:
            brand.notice("info", notice)
        with st.form("login"):
            username = st.text_input("Usuário", max_chars=64, autocomplete="username")
            password = st.text_input(
                "Senha", type="password", max_chars=256, autocomplete="current-password"
            )
            sent = st.form_submit_button("Entrar", type="primary", width="stretch")
        if not sent:
            return
        ip, agent = visitor()
        result = login.login(username, password, ip, agent)
        if result.status != "ok" or result.account is None:
            brand.notice("error", LOGIN_ERROR.get(result.status, LOGIN_ERROR["unavailable"]))
            return
    now = time.time()
    st.session_state.new_token = result.token
    st.session_state.user = User(
        result.account.username,
        result.account.role,
        result.session_id,
        ip,
        last_active=now,
        last_touch=now,
    )
    st.rerun()


def render_consent(user: User) -> None:
    with st.container(key="access"):
        st.title("Antes de começar", anchor=False)
        st.markdown(CONSENT_TEXT)
        if st.button("Concordo em salvar minhas perguntas", type="primary", width="stretch"):
            _answer_consent(user, True)
        if st.button("Usar sem salvar", width="stretch"):
            _answer_consent(user, False)


def _answer_consent(user: User, consent: bool) -> None:
    if set_consent(user, consent):
        st.rerun()
    brand.notice("error", "Não consegui registrar sua escolha. Tente de novo em instantes.")


def set_consent(user: User, consent: bool) -> bool:
    """Store the choice first: without a record of the "yes", texts are not kept."""
    sessions = services.store()
    if user.session_id and sessions:
        try:
            sessions.set_consent(user.session_id, consent)
        except Exception:
            log.warning("could not store the consent", exc_info=True)
            if consent:
                return False
    user.consent = consent
    return True


def render_account(user: User) -> None:
    st.markdown("### Sua sessão")
    # The state is dropped when another page opens, so it is seeded from the real choice.
    st.session_state.setdefault("keep_texts", bool(user.consent))
    st.toggle(
        "Salvar o texto das minhas perguntas",
        key="keep_texts",
        on_change=_change_consent,
        args=(user,),
    )
    if st.session_state.pop("consent_failed", False):
        brand.notice("error", "Não consegui registrar sua escolha.")
    st.button(f"Sair ({user.username})", icon=":material/logout:", on_click=leave, width="stretch")


def _change_consent(user: User) -> None:
    if not set_consent(user, st.session_state.keep_texts):
        st.session_state.keep_texts = bool(user.consent)
        st.session_state.consent_failed = True


def visitor() -> tuple[str | None, str | None]:
    """The visitor's address and browser, for the access log and the lockout."""
    return client_ip(), st.context.headers.get("User-Agent")


def client_ip() -> str | None:
    """The browser's address. Behind our proxy it is the last X-Forwarded-For entry, the one
    the proxy itself wrote; the earlier ones are whatever the client sent."""
    if services.settings().rastro_trust_proxy:
        forwarded = ",".join(st.context.headers.get_all("X-Forwarded-For"))
        if last := forwarded.rsplit(",", 1)[-1].strip():
            return last
    return st.context.ip_address


class InFlight:
    """Questions being answered now. They are only stored at the end, so without this many
    sent together would all pass the same limit check."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.by_visitor: Counter[tuple[str, str | None]] = Counter()
        self.paid = 0


in_flight = InFlight()


@contextmanager
def admission(user: User, spec: ModelSpec, question: str) -> Iterator[str | None]:
    """Yield why this question cannot be asked now, or None while holding a place for it."""
    visitor, paid = (user.username, user.ip), int(not is_free(spec))
    with in_flight.lock:
        reason = _limit_reached(user, spec, question)
        if reason is None:
            in_flight.by_visitor[visitor] += 1
            in_flight.paid += paid
    try:
        yield reason
    finally:
        if reason is None:
            with in_flight.lock:
                in_flight.by_visitor[visitor] -= 1
                in_flight.paid -= paid


def _limit_reached(user: User, spec: ModelSpec, question: str) -> str | None:
    """Fails closed for logged-in users: no limit is assumed when it cannot be checked."""
    settings = services.settings()
    if len(question) > settings.rastro_max_question_chars:
        return f"A pergunta passa de {settings.rastro_max_question_chars} caracteres."
    sessions = services.store()
    if user.session_id is None or sessions is None:
        return None
    try:
        if not user.is_admin:
            if in_flight.by_visitor.total() >= settings.rastro_max_concurrent:
                return "Há muitas perguntas em andamento. Tente de novo em alguns segundos."
            asked = sessions.questions_today(user.username, user.ip)
            asked += in_flight.by_visitor[user.username, user.ip]
            if asked >= settings.rastro_user_daily_questions:
                return "Você chegou ao limite de perguntas de hoje. Volte amanhã."
        if not is_free(spec):
            spent = sessions.spent_today() + in_flight.paid * RESERVED_USD
            if spent >= settings.rastro_daily_budget_usd:
                return "O limite de gasto do dia com modelos pagos foi atingido. Volte amanhã."
    except Exception:
        log.warning("could not check the limits", exc_info=True)
        return "Não consegui verificar o limite de uso. Tente de novo em instantes."
    return None


def is_free(spec: ModelSpec) -> bool:
    return spec.price_in == 0 and spec.price_out == 0


def _quietly(method: str, *args: object) -> object:
    """The result of a store call, or None when it could not be made."""
    sessions = services.store()
    if sessions is None:
        return None
    try:
        return getattr(sessions, method)(*args)
    except Exception:
        log.warning("session store: %s failed", method, exc_info=True)
        return None
