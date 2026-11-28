"""The /ws/events proxy streams engine events to signed-in browsers only."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from dashboard.app import create_app

from .conftest import login, make_settings


def test_ws_rejects_signed_out(live_engine):
    url, _app = live_engine
    with TestClient(create_app(make_settings(engine_url=url))) as client:
        with pytest.raises(WebSocketDisconnect) as exc, client.websocket_connect("/ws/events") as ws:
            ws.receive_text()
        assert exc.value.code == 4401


def test_ws_rejects_cross_origin(live_engine):
    url, _app = live_engine
    with TestClient(create_app(make_settings(engine_url=url))) as client:
        login(client)
        headers = {"Origin": "http://evil.example"}
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect("/ws/events", headers=headers) as ws,
        ):
            ws.receive_text()


def test_ws_streams_simulated_call(live_engine):
    url, _app = live_engine
    with TestClient(create_app(make_settings(engine_url=url))) as client:
        assert login(client).status_code == 303
        with client.websocket_connect("/ws/events") as ws:
            assert ws.receive_json()["type"] == "connected"
            # We may join mid-call: wait for the next call to start, then follow it to the end.
            event = ws.receive_json()
            while event["type"] != "call_started":
                event = ws.receive_json()
            call_id = event["data"]["id"]
            seen = []
            while True:
                event = ws.receive_json()
                seen.append(event["type"])
                if event["type"] == "turn":
                    assert event["data"]["call_id"] == call_id
                    assert "role" in event["data"] and "t_ms" in event["data"]
                if event["type"] == "call_ended":
                    assert event["data"]["id"] == call_id
                    assert event["data"]["outcome"]
                    break
            assert "turn" in seen
        # The engine saw the bearer token; plain HTTP pages also work against it.
        assert client.get("/calls").status_code == 200


def test_ws_reports_engine_unreachable():
    settings = make_settings(engine_url="http://127.0.0.1:9", engine_timeout_s=1)
    app = create_app(settings, transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    with TestClient(app) as client:
        login(client)
        with client.websocket_connect("/ws/events") as ws:
            event = ws.receive_json()
            assert event["type"] == "error"
