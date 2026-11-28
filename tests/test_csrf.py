"""CSRF protection on every state-changing request."""

from __future__ import annotations

import pytest

from .conftest import login, page_csrf

POSTS = [
    (
        "/settings",
        {
            "voice": "en_GB-alba-medium",
            "barge_rms": "900",
            "barge_echo_factor": "2.5",
            "max_call_seconds": "300",
        },
    ),
    ("/messages/501", {"status": "done"}),
    ("/lists/allow", {"action": "add", "number": "0491570110"}),
    ("/logout", {}),
    ("/theme", {"theme": "dark"}),
]


@pytest.mark.parametrize(("path", "data"), POSTS)
def test_post_without_token_is_blocked(authed, path, data):
    resp = authed.post(path, data=data, follow_redirects=False)
    assert resp.status_code == 403
    assert "Request blocked" in resp.text


@pytest.mark.parametrize(("path", "data"), POSTS)
def test_post_with_wrong_token_is_blocked(authed, path, data):
    resp = authed.post(path, data={**data, "csrf_token": "forged"}, follow_redirects=False)
    assert resp.status_code == 403


def test_cross_origin_post_is_blocked_even_with_token(authed, mock_engine):
    token = page_csrf(authed)
    resp = authed.post(
        "/lists/block",
        data={"csrf_token": token, "action": "add", "number": "0491570737"},
        headers={"Origin": "http://evil.example"},
        follow_redirects=False,
    )
    assert resp.status_code == 403
    assert "0491570737" not in mock_engine.state.mock.block


def test_header_token_is_accepted(authed, mock_engine):
    token = page_csrf(authed)
    resp = authed.post(
        "/lists/block",
        data={"action": "add", "number": "0491570737"},
        headers={"X-CSRF-Token": token, "Origin": "http://testserver"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert "0491570737" in mock_engine.state.mock.block


def test_token_from_another_session_is_rejected(make_client):
    a = make_client()
    b = make_client()
    login(a)
    login(b)
    token_a = page_csrf(a)
    resp = b.post("/messages/501", data={"csrf_token": token_a, "status": "done"}, follow_redirects=False)
    assert resp.status_code == 403


def test_login_form_needs_its_own_token(client):
    client.get("/login")
    resp = client.post("/login", data={"username": "admin", "password": "x", "csrf_token": "bad"})
    assert resp.status_code == 403
    assert "expired" in resp.text


def test_post_without_session_redirects_to_login(client):
    resp = client.post("/settings", data={"csrf_token": "x"}, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"].startswith("/login")
