"""The app's two accounts: password hashing, login and lockout.

Every doubt is resolved against the visitor: if the store that counts failed attempts cannot
be read or written, nobody gets in.
"""

import hashlib
import hmac
import logging
import os
import secrets
import threading
from dataclasses import dataclass
from typing import Literal

from rastro.config import Settings
from rastro.store.db import USERNAME_CHARS, clean
from rastro.store.sessions import SessionStore

log = logging.getLogger(__name__)

Role = Literal["admin", "guest"]
LoginStatus = Literal["ok", "invalid", "locked", "unavailable"]

# OWASP's first choice for scrypt: 128 MiB and a few tenths of a second per attempt.
SCRYPT_N = 2**17
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
HASH_BYTES = 32
MAX_PASSWORD_CHARS = 256
# Bounds on what a stored hash may ask for, so a typo in .env cannot exhaust the server.
MAX_MEMORY_BYTES = 256 * 1024 * 1024
MAX_P = 16

# One login at a time in the whole process: parallel guesses cannot slip in between the
# count of failures and the next one, and a flood cannot hold 128 MiB per request.
_LOGIN_LOCK = threading.Lock()
LOGIN_WAIT_S = 20
# Failures allowed from one address, as a multiple of the limit per username.
ADDRESS_FACTOR = 3


@dataclass(frozen=True)
class Account:
    username: str
    role: Role


@dataclass(frozen=True)
class LoginResult:
    status: LoginStatus
    account: Account | None = None
    session_id: str | None = None
    # For the browser to keep, so a reload finds the session again. Never stored as is.
    token: str | None = None


@dataclass(frozen=True)
class Resumed:
    account: Account
    session_id: str
    ip: str | None
    consent: bool | None


def hash_password(password: str) -> str:
    """`scrypt:n:r:p:salt:hash`, without the "$" that Docker Compose env files expand."""
    if not password:
        raise ValueError("the password is empty")
    if len(password) > MAX_PASSWORD_CHARS:
        raise ValueError(f"the password is longer than {MAX_PASSWORD_CHARS} characters")
    salt = os.urandom(SALT_BYTES)
    digest = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P, HASH_BYTES)
    return _format(salt, digest)


def verify_password(password: str, stored: str) -> bool:
    """Whether the password matches; False too for a malformed hash."""
    parsed = _parse(stored)
    if parsed is None or not password or len(password) > MAX_PASSWORD_CHARS:
        return False
    n, r, p, salt, expected = parsed
    try:
        digest = _scrypt(password, salt, n, r, p, len(expected))
    except ValueError:
        return False
    return hmac.compare_digest(digest, expected)


class Authenticator:
    """Checks logins against the accounts in the settings; one without a hash is off."""

    def __init__(self, settings: Settings, store: SessionStore) -> None:
        self._store = store
        self._max_attempts = settings.rastro_max_login_attempts
        self._lockout_min = settings.rastro_lockout_min
        self._accounts: dict[str, tuple[Account, str]] = {}
        self._add("admin", settings.rastro_admin_user, settings.rastro_admin_password_hash)
        self._add("guest", settings.rastro_guest_user, settings.rastro_guest_password_hash)
        # Checked for unknown usernames, so they take as long as a wrong password.
        self._decoy = _format(os.urandom(SALT_BYTES), os.urandom(HASH_BYTES))

    def _add(self, role: Role, username: str, stored: str | None) -> None:
        if not stored:
            return
        account = Account(username.strip(), role)
        key = _key(username)
        if not key:
            raise ValueError(f"the {role} account has a password but no username")
        if key in self._accounts:
            raise ValueError(
                "the admin and guest accounts have the same username: change "
                "RASTRO_ADMIN_USER or RASTRO_GUEST_USER"
            )
        if _parse(stored) is None:
            log.warning("the %s password hash is malformed; that login will always fail", role)
        self._accounts[key] = (account, stored)

    @property
    def enabled(self) -> bool:
        """Whether anyone can log in at all."""
        return bool(self._accounts)

    def login(
        self, username: str, password: str, ip: str | None, user_agent: str | None
    ) -> LoginResult:
        """Check one attempt and, when it is right, open its session."""
        if not _LOGIN_LOCK.acquire(timeout=LOGIN_WAIT_S):
            log.warning("login refused: too many attempts waiting")
            return LoginResult("unavailable")
        try:
            return self._login(username, password, ip, user_agent)
        except Exception as error:
            # Only the type: a connection error's message can quote the DSN.
            log.error("login unavailable: %s", type(error).__name__)
            return LoginResult("unavailable")
        finally:
            _LOGIN_LOCK.release()

    def _login(
        self, username: str, password: str, ip: str | None, user_agent: str | None
    ) -> LoginResult:
        key = _key(username)
        account, stored = self._accounts.get(key, (None, self._decoy))
        # Attempts are counted under one spelling, or "Admin" and "admin" would add up apart.
        name = account.username if account else key
        # The second limit stops a flood of made-up usernames, each of which would cost a hash.
        if (
            self._store.recent_failures(name, ip, self._lockout_min) >= self._max_attempts
            or self._store.address_failures(ip, self._lockout_min)
            >= self._max_attempts * ADDRESS_FACTOR
        ):
            self._store.log_event("locked", username=name, ip=ip, user_agent=user_agent)
            return LoginResult("locked")
        if not verify_password(password, stored) or account is None:
            self._store.log_event("login_fail", username=name, ip=ip, user_agent=user_agent)
            return LoginResult("invalid")
        token = secrets.token_urlsafe(32)
        session_id = self._store.start(
            account.username, account.role, ip, user_agent, _token_hash(token, stored)
        )
        return LoginResult("ok", account, session_id, token)

    def resume(self, token: str, idle_minutes: int) -> Resumed | None:
        """The open session this token belongs to, or None. The hash is keyed by the
        account's password hash, so changing the password forgets every remembered login."""
        if not token:
            return None
        try:
            for account, stored in self._accounts.values():
                digest = _token_hash(token, stored)
                found = self._store.resume(digest, account.username, idle_minutes)
                if found:
                    return Resumed(account, *found)
        except Exception as error:
            log.warning("could not resume a session: %s", type(error).__name__)
        return None


def _key(username: str) -> str:
    return (clean(username, USERNAME_CHARS * 4) or "").strip().casefold()


def _token_hash(token: str, stored: str) -> str:
    return hmac.new(
        stored.strip().encode(), token.encode("utf-8", "surrogatepass"), hashlib.sha256
    ).hexdigest()


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int, length: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8", "surrogatepass"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=length,
        # OpenSSL needs a little more than the 128 * n * r bytes of the algorithm itself.
        maxmem=128 * r * (n + p + 2),
    )


def _format(salt: bytes, digest: bytes) -> str:
    return f"scrypt:{SCRYPT_N}:{SCRYPT_R}:{SCRYPT_P}:{salt.hex()}:{digest.hex()}"


def _parse(stored: str) -> tuple[int, int, int, bytes, bytes] | None:
    try:
        scheme, n_text, r_text, p_text, salt_hex, hash_hex = stored.strip().split(":")
        n, r, p = int(n_text), int(r_text), int(p_text)
        salt, digest = bytes.fromhex(salt_hex), bytes.fromhex(hash_hex)
    except ValueError:
        return None
    valid = (
        scheme == "scrypt"
        and n > 1
        and n & (n - 1) == 0
        and r > 0
        and 128 * n * r <= MAX_MEMORY_BYTES
        and 0 < p <= MAX_P
        and len(salt) >= 8
        and len(digest) >= 16
    )
    return (n, r, p, salt, digest) if valid else None
