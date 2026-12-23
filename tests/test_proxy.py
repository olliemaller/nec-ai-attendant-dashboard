"""The dashboard proxies the engine API, keeps the token server-side and handles failures."""

from __future__ import annotations

import io
import wave

import httpx

from dashboard.engine import EngineClient

from .conftest import TOKEN, login, page_csrf


def test_token_is_never_sent_to_the_browser(authed, mock_engine):
    call_id = mock_engine.state.mock.calls[0]["id"]
    for path in (
        "/live",
        "/calls",
        f"/calls/{call_id}",
        "/messages",
        "/lists",
        "/settings",
        "/stats",
        "/health",
    ):
        resp = authed.get(path)
        assert resp.status_code == 200, path
        assert TOKEN not in resp.text, path
        assert all(TOKEN not in v for v in resp.headers.values()), path


def test_engine_requests_carry_bearer_token(mock_engine):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json={"version": "x", "models": {}})

    import asyncio

    async def go():
        client = EngineClient("http://engine.test", TOKEN, transport=httpx.MockTransport(handler))
        await client.status()
        await client.aclose()

    asyncio.run(go())
    assert seen == [f"Bearer {TOKEN}"]


def test_wrong_engine_token_shows_friendly_error(make_client):
    client = make_client(engine_token="wrong-token")
    login(client)
    resp = client.get("/calls")
    assert resp.status_code == 502
    assert "rejected the API token" in resp.text


def test_engine_down_shows_friendly_error(make_client):
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    from fastapi.testclient import TestClient

    from dashboard.app import create_app

    from .conftest import make_settings

    app = create_app(make_settings(), transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        login(client)
        resp = client.get("/calls")
        assert resp.status_code == 502
        assert "Engine unavailable" in resp.text
        health = client.get("/health")
        assert health.status_code == 200
        assert "Unreachable" in health.text
        live = client.get("/live")
        assert live.status_code == 200
        assert client.get("/api/status").status_code == 502


def test_status_json(authed):
    data = authed.get("/api/status").json()
    assert data["ok"] is True
    assert data["version"] == "0.12.1-mock"
    assert set(data["models"]) == {"stt", "tts", "llm"}


def test_health_shows_skills_for_ava(authed):
    page = authed.get("/health").text
    assert "Skills for AVA" in page and "port 8097" in page and "Voice ID and PIN ready" in page


def test_unknown_call_is_404(authed):
    assert authed.get("/calls/999999").status_code == 404
    assert authed.get("/calls/bad%20id!").status_code == 404


def _recorded_call_id(mock_engine) -> int:
    return next(c["id"] for c in mock_engine.state.mock.calls if c["recording"])


def test_recording_is_proxied_as_wav(authed, mock_engine):
    call_id = _recorded_call_id(mock_engine)
    resp = authed.get(f"/calls/{call_id}/recording")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "audio/wav"
    assert resp.headers["accept-ranges"] == "bytes"
    with wave.open(io.BytesIO(resp.content)) as w:
        assert w.getframerate() == 8000
        assert w.getnchannels() == 1
        assert w.getnframes() > 8000


def test_recording_range_and_download(authed, mock_engine):
    call_id = _recorded_call_id(mock_engine)
    full = authed.get(f"/calls/{call_id}/recording").content
    part = authed.get(f"/calls/{call_id}/recording", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206
    assert part.content == full[:100]
    assert part.headers["content-range"] == f"bytes 0-99/{len(full)}"
    first = authed.get(f"/calls/{call_id}/recording", headers={"Range": "bytes=0-0"})
    assert first.headers["content-range"] == f"bytes 0-0/{len(full)}"  # how the waveform learns the size
    tail = authed.get(f"/calls/{call_id}/recording", headers={"Range": "bytes=-10"})
    assert tail.content == full[-10:]
    bad = authed.get(f"/calls/{call_id}/recording", headers={"Range": f"bytes={len(full) + 5}-"})
    assert bad.status_code == 416
    dl = authed.get(f"/calls/{call_id}/recording?download=1")
    assert dl.headers["content-disposition"] == f'attachment; filename="call-{call_id}.wav"'


def test_missing_recording_is_404(authed, mock_engine):
    call_id = next(c["id"] for c in mock_engine.state.mock.calls if not c["recording"])
    assert authed.get(f"/calls/{call_id}/recording").status_code == 404


def test_recording_requires_session(client, mock_engine):
    call_id = _recorded_call_id(mock_engine)
    assert client.get(f"/calls/{call_id}/recording", follow_redirects=False).status_code == 303


def test_mark_message_done_and_new(authed, mock_engine):
    msg = next(m for m in mock_engine.state.mock.messages if m["status"] == "new")
    token = page_csrf(authed, "/messages")
    resp = authed.post(
        f"/messages/{msg['id']}", data={"csrf_token": token, "status": "done"}, follow_redirects=False
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/messages?ok=marked"
    assert msg["status"] == "done"
    authed.post(
        f"/messages/{msg['id']}", data={"csrf_token": token, "status": "new", "back": "//evil.example"}
    )
    assert msg["status"] == "new"


def test_message_status_validated(authed):
    token = page_csrf(authed, "/messages")
    assert authed.post("/messages/501", data={"csrf_token": token, "status": "deleted"}).status_code == 400


def test_settings_saved_to_engine(authed, mock_engine):
    token = page_csrf(authed)
    resp = authed.post(
        "/settings",
        data={
            "csrf_token": token,
            "voice": "bm_george",
            "barge_rms": "1200",
            "barge_echo_factor": "3.5",
            "max_call_seconds": "240",
            "record_calls": "on",
            "after_hours_start": "21:30",
            "after_hours_end": "06:45",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    s = mock_engine.state.mock.settings
    assert {
        k: s[k]
        for k in (
            "answering_outside",
            "voice",
            "barge_rms",
            "barge_echo_factor",
            "max_call_seconds",
            "record_calls",
            "after_hours_enabled",
            "after_hours_start",
            "after_hours_end",
        )
    } == {
        "answering_outside": False,  # unchecked box
        "voice": "bm_george",
        "barge_rms": 1200,
        "barge_echo_factor": 3.5,
        "max_call_seconds": 240,
        "record_calls": True,
        "after_hours_enabled": False,  # unchecked box
        "after_hours_start": "21:30",
        "after_hours_end": "06:45",
    }
    assert "Settings saved." in authed.get(resp.headers["location"]).text


def test_settings_validation_errors_do_not_reach_engine(authed, mock_engine):
    before = dict(mock_engine.state.mock.settings)
    token = page_csrf(authed)
    resp = authed.post(
        "/settings",
        data={
            "csrf_token": token,
            "voice": "<script>",
            "barge_rms": "lots",
            "barge_echo_factor": "99",
            "max_call_seconds": "5",
        },
    )
    assert resp.status_code == 400
    assert "Please fix the highlighted fields." in resp.text
    assert "Barge-in level must be a number." in resp.text
    assert "between 0 and 10" in resp.text
    assert "between 30 and 3600" in resp.text
    assert "<script>" not in resp.text  # escaped on re-display
    assert mock_engine.state.mock.settings == before


def test_list_add_remove_replace(authed, mock_engine):
    state = mock_engine.state.mock
    token = page_csrf(authed, "/lists")
    authed.post("/lists/allow", data={"csrf_token": token, "action": "add", "number": "0491 570 110"})
    assert "0491570110" in state.allow
    authed.post("/lists/allow", data={"csrf_token": token, "action": "add", "number": "+61 491 570 006"})
    assert "0491570006" in state.allow
    authed.post("/lists/allow", data={"csrf_token": token, "action": "remove", "number": "0491570110"})
    assert "0491570110" not in state.allow
    resp = authed.post(
        "/lists/block",
        data={
            "csrf_token": token,
            "action": "replace",
            "numbers": "0491570737\n\n0491 570 158\n0491570737\n",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert state.block == ["0491570737", "0491570158"]


def test_list_rejects_bad_numbers(authed, mock_engine):
    before = list(mock_engine.state.mock.block)
    token = page_csrf(authed, "/lists")
    resp = authed.post("/lists/block", data={"csrf_token": token, "action": "add", "number": "call me maybe"})
    assert resp.status_code == 400
    assert "Enter a phone number" in resp.text
    resp = authed.post(
        "/lists/block", data={"csrf_token": token, "action": "replace", "numbers": "0491570110\nabc"}
    )
    assert resp.status_code == 400
    assert "Not valid phone numbers: abc" in resp.text
    assert mock_engine.state.mock.block == before
    assert (
        authed.post("/lists/other", data={"csrf_token": token, "action": "add", "number": "1"}).status_code
        == 404
    )
