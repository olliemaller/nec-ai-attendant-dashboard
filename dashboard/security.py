"""Password hashing, signed session cookies, CSRF tokens and login rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from itsdangerous import BadSignature, SignatureExpired, TimestampSigner

SESSION_COOKIE = "nad_session"
log = logging.getLogger("dashboard.security")
LOGIN_CSRF_COOKIE = "nad_login_csrf"

_hasher = PasswordHasher()
# A real hash to verify against when the username is wrong, so timing does not reveal it.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError, UnicodeEncodeError):
        return False


def check_login(settings, username: str, password: str) -> bool:
    """Constant-ish time check of both username and password."""
    user_ok = hmac.compare_digest(username.encode(errors="surrogatepass"), settings.username.encode())
    pw_ok = verify_password(settings.password_hash if user_ok else _DUMMY_HASH, password)
    return user_ok and pw_ok


@dataclass
class Session:
    username: str
    csrf: str
    issued_at: float
    sid: str = ""


class SessionManager:
    """Stateless sessions in an HMAC-signed, time-limited cookie.

    The cookie carries a fingerprint of the password hash, so changing the admin
    password signs every existing session out. Signing out records the session's id in a
    small deny list, so every copy of the cookie stops working too, renewed ones included.
    With ``revoked_file`` the list is kept on disk and survives a restart.
    """

    MAX_REVOKED = 10_000

    def __init__(
        self,
        secret_key: str,
        max_age_s: float,
        password_hash: str,
        clock=time.time,
        salt: str = "nad-session",
        revoked_file: Path | None = None,
    ):
        self.max_age_s = max_age_s
        self._clock = clock
        self._revoked_file = revoked_file
        self._revoked: dict[str, float] = {}
        if revoked_file is not None:
            try:
                saved = json.loads(revoked_file.read_text(encoding="utf-8"))
                self._revoked = {str(k): float(v) for k, v in saved.items()}
            except (OSError, ValueError, TypeError, AttributeError):
                pass  # none saved yet, or unreadable: start empty
        # A different salt makes tokens that can't be swapped for cookies (the native app's tokens).
        self._signer = TimestampSigner(secret_key, salt=salt)
        self._login_signer = TimestampSigner(secret_key, salt="nad-login-csrf")
        self._pw_fp = hashlib.sha256(password_hash.encode()).hexdigest()[:16]

    def issue(self, username: str) -> tuple[str, Session]:
        session = Session(
            username=username,
            csrf=secrets.token_urlsafe(32),
            issued_at=self._clock(),
            sid=secrets.token_urlsafe(12),
        )
        payload = json.dumps(
            {"u": username, "c": session.csrf, "p": self._pw_fp, "s": session.sid}, separators=(",", ":")
        )
        return self._signer.sign(payload.encode()).decode(), session

    def renew(self, session: Session) -> str:
        """The same session (same id and CSRF token, so open pages keep working) with a fresh time stamp."""
        payload = json.dumps(
            {"u": session.username, "c": session.csrf, "p": self._pw_fp, "s": session.sid},
            separators=(",", ":"),
        )
        return self._signer.sign(payload.encode()).decode()

    def needs_renewal(self, session: Session) -> bool:
        """Past half its life: an active session is renewed, so only a dashboard left unused expires."""
        return self._clock() - session.issued_at > self.max_age_s / 2

    def load(self, cookie: str | None) -> Session | None:
        if not cookie:
            return None
        try:
            raw, ts = self._signer.unsign(cookie, max_age=self.max_age_s, return_timestamp=True)
            data = json.loads(raw)
        except (BadSignature, SignatureExpired, ValueError):
            return None
        if not isinstance(data, dict) or data.get("p") != self._pw_fp:
            return None
        if not isinstance(data.get("u"), str) or not isinstance(data.get("c"), str):
            return None
        sid = data.get("s")
        if not isinstance(sid, str) or not sid or sid in self._revoked:
            return None
        return Session(username=data["u"], csrf=data["c"], issued_at=ts.timestamp(), sid=sid)

    def revoke(self, session: Session) -> None:
        if session.sid not in self._revoked and len(self._revoked) >= self.MAX_REVOKED:
            self._revoked.pop(next(iter(self._revoked)))
        # Never dropped by age: a renewed cookie, or a longer session_hours, would outlive the entry.
        # The time is only for 0.11.3 and earlier, which drop entries once it has passed.
        self._revoked[session.sid] = self._clock() + self.max_age_s
        if self._revoked_file is not None:
            try:
                tmp = self._revoked_file.with_suffix(".tmp")
                tmp.write_text(json.dumps(self._revoked), encoding="utf-8")
                tmp.replace(self._revoked_file)
            except OSError as exc:  # still revoked in memory until the next restart
                log.warning("couldn't save signed-out sessions to %s: %s", self._revoked_file, exc)

    # Login-form CSRF (double submit with a signed cookie, before there is a session).
    def issue_login_token(self) -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        return self._login_signer.sign(token.encode()).decode(), token

    def check_login_token(self, cookie: str | None, submitted: str | None) -> bool:
        if not cookie or not submitted:
            return False
        try:
            token = self._login_signer.unsign(cookie, max_age=3600).decode()
        except (BadSignature, SignatureExpired):
            return False
        return hmac.compare_digest(token, submitted)


def csrf_matches(session: Session | None, submitted: str | None) -> bool:
    if session is None or not submitted:
        return False
    return hmac.compare_digest(session.csrf, submitted)


class LoginRateLimiter:
    """Sliding-window limit on failed logins, per client address and overall.

    The overall limit doesn't hold back an address that has signed in since the dashboard started, so
    guessing from many addresses can't lock the owner out there. Such an address keeps its own limit.
    """

    def __init__(self, per_client: int, window_s: int, overall: int, clock=time.monotonic):
        self.per_client = per_client
        self.window_s = window_s
        self.overall = overall
        self._clock = clock
        self._failures: dict[str, deque[float]] = {}
        self._all: deque[float] = deque()
        self._known: set[str] = set()  # addresses that have signed in

    def _prune(self, q: deque[float], now: float) -> None:
        while q and now - q[0] > self.window_s:
            q.popleft()

    def retry_after(self, client: str) -> int:
        """Seconds until ``client`` may try again, or 0 if allowed now."""
        now = self._clock()
        self._prune(self._all, now)
        q = self._failures.get(client)
        waits = []
        if q is not None:
            self._prune(q, now)
            if len(q) >= self.per_client:
                waits.append(self.window_s - (now - q[0]))
            if not q:
                self._failures.pop(client, None)
        if len(self._all) >= self.overall and client not in self._known:
            waits.append(self.window_s - (now - self._all[0]))
        return max(1, int(max(waits)) + 1) if waits else 0

    def record_failure(self, client: str) -> None:
        """Call before checking the password, so guesses sent at once can't all pass ``retry_after``."""
        now = self._clock()
        self._failures.setdefault(client, deque()).append(now)
        self._all.append(now)
        if len(self._failures) > 10_000:  # bound memory under a spray of addresses
            oldest = next(iter(self._failures))
            self._failures.pop(oldest, None)

    def record_success(self, client: str) -> None:
        q = self._failures.pop(client, None)
        if q and q[-1] in self._all:  # this sign-in, counted before its password was checked
            self._all.remove(q[-1])
        self._known.add(client)
