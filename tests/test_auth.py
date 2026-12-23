"""Sign-in, sessions, rate limiting and security headers."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from dashboard.security import (
    SESSION_COOKIE,
    LoginRateLimiter,
    SessionManager,
    hash_password,
    verify_password,
)

from .conftest import PASSWORD, csrf_from, login


def test_pages_redirect_to_login_when_signed_out(client):
    for path in (
        "/",
        "/live",
        "/calls",
        "/calls/1001",
        "/messages",
        "/lists",
        "/settings",
        "/stats",
        "/health",
    ):
        resp = client.get(path, follow_redirects=False)
        assert resp.status_code == 303, path
        assert resp.headers["location"].startswith("/login?next="), path


def test_status_json_requires_session(client):
    assert client.get("/api/status").status_code == 401


def test_healthz_is_public_and_reveals_nothing(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}


def test_login_success_sets_hardened_cookie(client):
    resp = login(client)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/live"
    cookie = resp.headers["set-cookie"]
    assert SESSION_COOKIE in cookie
    assert "HttpOnly" in cookie
    # Lax, so links from notifications open signed in; POSTs still need a CSRF token.
    assert "samesite=lax" in cookie.lower()
    assert client.get("/live").status_code == 200


def test_login_wrong_password(client):
    resp = login(client, password="nope")
    assert resp.status_code == 401
    assert "Incorrect username or password" in resp.text
    assert SESSION_COOKIE not in client.cookies


def test_login_wrong_username(client):
    resp = login(client, username="root")
    assert resp.status_code == 401


def test_login_next_is_kept_but_never_offsite(client):
    assert login(client, next_url="/stats?days=7").headers["location"] == "/stats?days=7"
    client.cookies.clear()
    assert login(client, next_url="//evil.example/x").headers["location"] == "/live"
    client.cookies.clear()
    assert login(client, next_url="https://evil.example/").headers["location"] == "/live"


def test_login_rate_limited_after_repeated_failures(client):
    for _ in range(5):
        assert login(client, password="wrong").status_code == 401
    blocked = login(client)  # even the right password is refused while blocked
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0
    assert "Too many failed sign-ins" in blocked.text


def test_rate_limiter_window_expires():
    now = [1000.0]
    limiter = LoginRateLimiter(per_client=3, window_s=60, overall=100, clock=lambda: now[0])
    for _ in range(3):
        limiter.record_failure("10.0.0.5")
    assert limiter.retry_after("10.0.0.5") > 0
    assert limiter.retry_after("10.0.0.6") == 0
    now[0] += 61
    assert limiter.retry_after("10.0.0.5") == 0


def test_rate_limiter_overall_cap():
    limiter = LoginRateLimiter(per_client=100, window_s=60, overall=3, clock=lambda: 5.0)
    for i in range(3):
        limiter.record_failure(f"10.0.0.{i}")
    assert limiter.retry_after("10.0.0.99") > 0


def test_guessing_from_many_addresses_does_not_lock_the_owner_out(make_client):
    """As served: behind a proxy on this machine, which names the browser in X-Forwarded-For."""
    app = ProxyHeadersMiddleware(make_client(login_global_attempts=6).app, trusted_hosts="127.0.0.1")

    def sign_in(address, password, peer="127.0.0.1"):
        return (
            TestClient(app, client=(peer, 50000))
            .post(
                "/api/app/sign-in",
                json={"username": "admin", "password": password},
                headers={"X-Forwarded-For": address},
            )
            .status_code
        )

    owner = "192.0.2.10"
    assert sign_in(owner, PASSWORD) == 200
    for i in range(6):
        assert sign_in(f"198.51.100.{i}", "wrong") == 401
    assert sign_in("203.0.113.1", PASSWORD) == 429  # guessing is still limited overall
    assert sign_in(owner, PASSWORD) == 200
    assert sign_in(owner, PASSWORD, peer="198.51.100.200") == 429  # only the proxy may name an address
    for _ in range(5):
        assert sign_in(owner, "wrong") == 401
    assert sign_in(owner, PASSWORD) == 429  # and the owner's address has its own limit


@pytest.mark.parametrize("path", ["/login", "/api/app/sign-in"])
def test_guesses_sent_at_once_are_limited_too(client, path):
    token = csrf_from(client.get("/login").text)
    guess = {"username": "admin", "password": "wrong", "csrf_token": token}

    async def burst():
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", cookies=dict(client.cookies)
        ) as c:
            body = {"data": guess} if path == "/login" else {"json": guess}
            return [r.status_code for r in await asyncio.gather(*(c.post(path, **body) for _ in range(12)))]

    codes = asyncio.run(burst())
    assert (codes.count(401), codes.count(429)) == (5, 7)


@pytest.mark.parametrize("field", ["username", "password"])
def test_malformed_unicode_is_a_failed_sign_in(client, field):
    body = json.dumps({"username": "admin", "password": PASSWORD, field: "\ud800"})
    assert client.post("/api/app/sign-in", content=body).status_code == 401


def test_signing_out_twice_keeps_the_other_sign_outs(monkeypatch):
    monkeypatch.setattr(SessionManager, "MAX_REVOKED", 2)
    sessions = SessionManager("k" * 40, 3600, "$argon2id$x")
    (first, a), (_, b) = sessions.issue("admin"), sessions.issue("admin")
    for session in (a, b, b):
        sessions.revoke(session)
    assert sessions.load(first) is None


def test_signing_in_does_not_use_up_the_overall_limit():
    limiter = LoginRateLimiter(per_client=3, window_s=60, overall=2, clock=lambda: 5.0)
    for _ in range(5):
        limiter.record_failure("192.0.2.10")  # counted before the password is checked
        limiter.record_success("192.0.2.10")
    assert limiter.retry_after("192.0.2.11") == 0


def test_success_clears_client_failures(client):
    for _ in range(4):
        login(client, password="wrong")
    assert login(client).status_code == 303
    client.cookies.clear()
    for _ in range(4):
        assert login(client, password="wrong").status_code == 401


def test_tampered_session_cookie_is_rejected(authed):
    value = authed.cookies.get(SESSION_COOKIE)
    authed.cookies.set(SESSION_COOKIE, value[:-2] + ("AA" if not value.endswith("AA") else "BB"))
    assert authed.get("/live", follow_redirects=False).status_code == 303


def test_password_change_signs_sessions_out(make_client):
    first = make_client()
    assert login(first).status_code == 303
    cookie = first.cookies.get(SESSION_COOKIE)
    second = make_client(password_hash=hash_password("a different password"))
    second.cookies.set(SESSION_COOKIE, cookie)
    assert second.get("/live", follow_redirects=False).status_code == 303


def test_logout_requires_csrf_and_clears_session(authed):
    assert authed.post("/logout", data={}).status_code == 403
    token = csrf_from(authed.get("/live").text)
    resp = authed.post("/logout", data={"csrf_token": token}, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login?ok=logged-out"
    assert authed.get("/live", follow_redirects=False).status_code == 303


def test_security_headers(authed):
    resp = authed.get("/live")
    csp = resp.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["cache-control"] == "no-store"


def test_password_hashing_roundtrip():
    h = hash_password("example password")
    assert h.startswith("$argon2id$")
    assert verify_password(h, "example password")
    assert not verify_password(h, "other")
    assert not verify_password("not-a-hash", "x")


def test_hash_password_cli():
    out = subprocess.run(
        [sys.executable, "-m", "dashboard", "hash-password"],
        input=PASSWORD + "\n",
        capture_output=True,
        text=True,
        check=True,
    )
    assert verify_password(out.stdout.strip(), PASSWORD)


def test_hash_password_cli_rejects_short_password():
    out = subprocess.run(
        [sys.executable, "-m", "dashboard", "hash-password"],
        input="short\n",
        capture_output=True,
        text=True,
    )
    assert out.returncode == 1


def test_sign_in_page_shows_the_version_for_the_updater(client):
    # The engine's updater confirms a dashboard install by finding this version on /login, signed out.
    from dashboard import __version__

    resp = client.get("/login")
    assert resp.status_code == 200 and __version__ in resp.text


def test_sign_out_survives_a_restart(tmp_path):
    path = tmp_path / "revoked-sessions.json"
    first = SessionManager("k" * 40, 3600, "$argon2id$x", revoked_file=path)
    cookie, session = first.issue("admin")
    first.revoke(session)
    again = SessionManager("k" * 40, 3600, "$argon2id$x", revoked_file=path)  # the dashboard restarted
    assert again.load(cookie) is None
    other, _ = again.issue("admin")
    assert again.load(other) is not None


@pytest.mark.parametrize("hours_after_restart", [12, 48])
def test_signed_out_session_stays_out_for_a_renewed_cookie(tmp_path, monkeypatch, hours_after_restart):
    """Sign out with the first cookie while a renewed one exists: neither may ever work again."""
    now = [1_800_000_000.0]
    monkeypatch.setattr(time, "time", lambda: now[0])

    def manager(hours=12):
        path = tmp_path / "revoked-sessions.json"
        return SessionManager("k" * 40, hours * 3600, "$argon2id$x", clock=lambda: now[0], revoked_file=path)

    first = manager()
    cookie, session = first.issue("admin")
    now[0] += 11 * 3600
    renewed = first.renew(session)
    first.revoke(session)
    now[0] += 2 * 3600  # the first cookie has expired, the renewed one has not
    other, other_session = first.issue("admin")
    first.revoke(other_session)
    now[0] += 12 * 3600  # the saved times have passed as well
    again = manager(hours_after_restart)  # restarted, perhaps with longer sessions
    for manager_ in (first, again):
        for old in (cookie, renewed, other):
            assert manager_.load(old) is None
    assert again.load(again.issue("admin")[0]) is not None
