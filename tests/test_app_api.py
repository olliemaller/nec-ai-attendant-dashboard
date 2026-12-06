"""The native app's JSON API under /api/app/: bearer tokens, reads and the few writes."""

from __future__ import annotations

import pytest

from .conftest import PASSWORD, login


def sign_in(client, password: str = PASSWORD, username: str = "admin"):
    return client.post("/api/app/sign-in", json={"username": username, "password": password})


@pytest.fixture
def bearer(client):
    resp = sign_in(client)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] and body["expires_in"] == 30 * 86400
    return {"Authorization": f"Bearer {body['token']}"}


def test_sign_in_wrong_password_and_rate_limit(client):
    assert sign_in(client, password="nope").status_code == 401
    assert sign_in(client, username="root").status_code == 401
    for _ in range(3):
        sign_in(client, password="nope")
    blocked = sign_in(client)  # the web's limiter: even the right password waits
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0


def test_every_route_needs_a_bearer_token(client):
    login(client)  # a browser session cookie is not enough
    for path in (
        "/api/app/status",
        "/api/app/live",
        "/api/app/calls",
        "/api/app/calls/1001",
        "/api/app/calls/1001/recording",
        "/api/app/messages",
        "/api/app/contacts",
        "/api/app/voice",
    ):
        assert client.get(path).status_code == 401, path
        assert client.get(path, headers={"Authorization": "Bearer junk"}).status_code == 401, path
    assert client.post("/api/app/messages/1", json={"status": "done"}).status_code == 401
    assert (
        client.post("/api/app/lists/block", json={"action": "add", "number": "0491570199"}).status_code == 401
    )


def test_token_is_not_a_cookie_and_cookie_is_not_a_token(client, bearer):
    token = bearer["Authorization"].split()[1]
    client.cookies.set("nad_session", token)
    assert client.get("/live", follow_redirects=False).status_code == 303
    cookie = login(client).cookies.get("nad_session") or client.cookies.get("nad_session")
    assert client.get("/api/app/status", headers={"Authorization": f"Bearer {cookie}"}).status_code == 401


def test_sign_out_revokes_the_token(client, bearer):
    assert client.get("/api/app/status", headers=bearer).status_code == 200
    assert client.post("/api/app/sign-out", headers=bearer).json() == {"ok": True}
    assert client.get("/api/app/status", headers=bearer).status_code == 401


def test_password_change_signs_the_app_out(make_client):
    from dashboard.security import hash_password

    first = make_client()
    token = sign_in(first).json()["token"]
    other = make_client(password_hash=hash_password("a different password"))
    assert other.get("/api/app/status", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_status_and_live(client, bearer):
    status = client.get("/api/app/status", headers=bearer).json()
    assert status["ok"] and status["status"]["version"] == "0.12.1-mock"
    assert isinstance(status["new_messages"], int) and status["api_ms"] >= 0
    live = client.get("/api/app/live", headers=bearer).json()
    assert live["ok"] and isinstance(live["recent"], list)
    assert all(not c["in_progress"] for c in live["recent"])


def test_calls_page_detail_and_recording(client, bearer, mock_engine):
    first = client.get("/api/app/calls?limit=5", headers=bearer).json()
    assert len(first["calls"]) == 5 and first["before"] == first["calls"][-1]["id"]
    older = client.get(f"/api/app/calls?limit=5&before={first['before']}", headers=bearer).json()
    assert older["calls"][0]["id"] != first["calls"][0]["id"]
    assert client.get("/api/app/calls?before=../x", headers=bearer).status_code == 404

    call_id = next(c["id"] for c in mock_engine.state.mock.calls if c["recording"] and c["ended_at"])
    detail = client.get(f"/api/app/calls/{call_id}", headers=bearer).json()
    assert detail["call"]["turns"] and detail["recording_url"].endswith("/recording")
    audio = client.get(detail["recording_url"], headers=bearer)
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/wav"
    assert audio.content[:4] == b"RIFF"
    part = client.get(detail["recording_url"], headers={**bearer, "Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100
    assert client.get("/api/app/calls/nope-not-here", headers=bearer).status_code == 404


def test_messages_and_mark_done(client, bearer):
    data = client.get("/api/app/messages", headers=bearer).json()
    assert data["counts"]["all"] == len(data["messages"])
    fresh = next(m for m in data["messages"] if m["status"] == "new")
    resp = client.post(f"/api/app/messages/{fresh['id']}", headers=bearer, json={"status": "done"})
    assert resp.json()["ok"] and resp.json()["new_messages"] == data["counts"]["new"] - 1
    assert (
        client.post(f"/api/app/messages/{fresh['id']}", headers=bearer, json={"status": "x"}).status_code
        == 400
    )
    assert client.post("/api/app/messages/abc", headers=bearer, json={"status": "done"}).status_code == 404
    assert client.get("/api/app/messages?status=bogus", headers=bearer).status_code == 400


def test_contacts_and_lists(make_client, tmp_path):
    client = make_client(data_dir=str(tmp_path))
    bearer = {"Authorization": f"Bearer {sign_in(client).json()['token']}"}
    saved = client.post(
        "/api/app/contacts",
        headers=bearer,
        json={"action": "save", "number": "0491 570 156", "name": "Alex Taylor"},
    )
    assert saved.json() == {"ok": True}
    added = client.post(
        "/api/app/lists/allow", headers=bearer, json={"action": "add", "number": "0491570156"}
    )
    assert added.json() == {"ok": True}
    data = client.get("/api/app/contacts", headers=bearer).json()
    alex = next(c for c in data["contacts"] if c["name"] == "Alex Taylor")
    assert alex["allow"] and not alex["block"] and data["writable"]
    assert any(r["name"] == "Alex Taylor" for r in data["allow"])

    assert client.post(
        "/api/app/lists/allow", headers=bearer, json={"action": "remove", "number": "0491570156"}
    ).json()["ok"]
    assert client.post(
        "/api/app/contacts", headers=bearer, json={"action": "remove", "number": "0491570156"}
    ).json()["ok"]
    data = client.get("/api/app/contacts", headers=bearer).json()
    assert not any(c["name"] == "Alex Taylor" for c in data["contacts"])

    bad = client.post("/api/app/lists/block", headers=bearer, json={"action": "add", "number": "12"})
    assert bad.status_code == 400 and "3 to 15 digits" in bad.json()["error"]
    assert client.post("/api/app/lists/block", headers=bearer, json={"action": "replace"}).status_code == 400
    assert client.post("/api/app/lists/nope", headers=bearer, json={"action": "add"}).status_code == 404
    assert (
        client.post(
            "/api/app/contacts", headers=bearer, json={"action": "save", "number": "0491570157"}
        ).status_code
        == 400
    )


def test_voice_is_read_only_state(client, bearer):
    data = client.get("/api/app/voice", headers=bearer).json()
    assert data["enabled"] and data["people"]
    assert {"person", "enrolled", "pin_set", "locked"} <= set(data["people"][0])
