"""The Test call page: a scripted caller run through the engine, nothing done for real (fictional data)."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from tests.conftest import page_csrf


def run(client, **data):
    data["csrf_token"] = page_csrf(client, "/test-call")
    return client.post("/test-call", data=data, follow_redirects=False)


def test_test_call_page(authed):
    resp = authed.get("/test-call")
    assert resp.status_code == 200
    text = resp.text
    assert 'href="/test-call"' in text and "Ask for someone" in text and "Run test call" in text
    assert "nothing happens for real" in text
    assert "style=" not in text.split("<main", 1)[-1]


def test_run_a_script(authed, mock_engine):
    resp = run(authed, script="transfer", person="Alex", caller="outside")
    assert resp.status_code == 200
    assert "Would have put Sam Lee through to Alex." in resp.text
    assert "fast: asked name" in resp.text and "0.6 s" in resp.text
    sent = mock_engine.state.mock.test_calls[-1]
    assert sent == {"caller": "outside", "person": "Alex", "script": "transfer"}


def test_own_lines_and_a_house_phone(authed, mock_engine):
    resp = run(
        authed, lines="Is Alex there?\n\n  It's Sam.  ", caller="internal", extension="103", after_hours="1"
    )
    assert resp.status_code == 200
    sent = mock_engine.state.mock.test_calls[-1]
    assert sent["lines"] == ["Is Alex there?", "It's Sam."] and sent["caller"] == "internal"
    assert sent["extension"] == "103" and sent["after_hours"] is True and "script" not in sent


def test_busy_engine_and_bad_input_show_on_the_page(authed, mock_engine):
    mock_engine.state.mock.test_busy = True
    busy = run(authed, script="transfer")
    assert busy.status_code == 409 and "a call is in progress" in busy.text
    mock_engine.state.mock.test_busy = False
    bad = run(authed, script="nope")
    assert bad.status_code == 400 and "1 to 8 caller lines" in bad.text


def test_needs_csrf(authed):
    assert authed.post("/test-call", data={"script": "transfer"}, follow_redirects=False).status_code in (
        400,
        403,
    )


def test_older_engine_says_update(make_client):
    old = FastAPI()

    @old.get("/api/v1/test-call/scripts")
    async def gone():
        return JSONResponse({"error": "not found"}, status_code=404)

    from tests.conftest import login

    client = make_client(engine_app=old)
    assert login(client).status_code == 303
    resp = client.get("/test-call")
    assert resp.status_code == 200 and "run test calls yet" in resp.text
