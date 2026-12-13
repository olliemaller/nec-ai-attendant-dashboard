"""Sign-in, sessions, rate limiting and security headers."""

from __future__ import annotations

import subprocess
import sys

from dashboard.security import SESSION_COOKIE, LoginRateLimiter, hash_password, verify_password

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
    from dashboard.security import SessionManager

    path = tmp_path / "revoked-sessions.json"
    first = SessionManager("k" * 40, 3600, "$argon2id$x", revoked_file=path)
    cookie, session = first.issue("admin")
    first.revoke(session)
    again = SessionManager("k" * 40, 3600, "$argon2id$x", revoked_file=path)  # the dashboard restarted
    assert again.load(cookie) is None
    other, _ = again.issue("admin")
    assert again.load(other) is not None
