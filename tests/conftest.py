"""Shared fixtures: a mock engine served in-process and a dashboard wired to it."""

from __future__ import annotations

import re
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from dashboard.app import create_app
from dashboard.config import Settings
from dashboard.mock_engine import create_mock_app
from dashboard.security import hash_password

PASSWORD = "correct horse battery staple"
TOKEN = "test-engine-token"
_HASH = hash_password(PASSWORD)


def make_settings(**overrides) -> Settings:
    base = dict(
        bind="127.0.0.1",
        port=8098,
        secret_key="x" * 48,
        engine_url="http://engine.test",
        engine_token=TOKEN,
        username="admin",
        password_hash=_HASH,
        timezone="Australia/Melbourne",
    )
    base.update(overrides)
    settings = Settings(**base)
    settings.validate()
    return settings


@pytest.fixture
def mock_engine():
    return create_mock_app(token=TOKEN, seed=7, sim_interval=0)


@pytest.fixture
def make_client(mock_engine):
    clients = []

    def factory(engine_app=None, **overrides):
        app = create_app(
            make_settings(**overrides),
            transport=httpx.ASGITransport(app=engine_app or mock_engine),
        )
        client = TestClient(app, base_url="http://testserver")
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def client(make_client):
    return make_client()


def csrf_from(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "no CSRF token in page"
    return match.group(1)


def login(client: TestClient, password: str = PASSWORD, username: str = "admin", next_url="/live"):
    page = client.get("/login")
    token = csrf_from(page.text)
    return client.post(
        "/login",
        data={"csrf_token": token, "username": username, "password": password, "next": next_url},
        follow_redirects=False,
    )


@pytest.fixture
def authed(client):
    resp = login(client)
    assert resp.status_code == 303
    return client


def page_csrf(client: TestClient, path: str = "/settings") -> str:
    return csrf_from(client.get(path).text)


@pytest.fixture
def live_engine():
    """A mock engine on a real port (needed for the WebSocket proxy)."""
    app = create_mock_app(token=TOKEN, seed=7, sim_interval=0.2, turn_delay=0.05)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "mock engine did not start"
    yield f"http://127.0.0.1:{port}", app
    server.should_exit = True
    thread.join(timeout=5)
