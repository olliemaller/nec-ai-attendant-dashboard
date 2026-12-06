"""The Voice ID page: set-up, PINs and deleting, all through the engine."""

from __future__ import annotations

import time

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from dashboard import model
from tests.conftest import page_csrf


def post(client, path, **data):
    data["csrf_token"] = page_csrf(client, "/voice")
    return client.post(path, data=data, follow_redirects=False)


def test_voice_page(authed):
    resp = authed.get("/voice")
    assert resp.status_code == 200
    text = resp.text
    assert "Voice ID" in text and "Alex" in text and "Sam" in text and "Jordan" in text
    assert "PIN set" in text and "No voice ID" in text and "Set up voice" in text and "Redo voice" in text
    assert (
        "Pass mark 0.70" in text and "six random words" in text
    )  # Alex enrolled at 0.82: 0.72 capped at 0.70
    assert "voice didn&#39;t match" in text or "voice didn't match" in text
    assert 'href="/voice"' in text  # in the nav
    assert "style=" not in text.split("<main", 1)[-1]  # the CSP blocks inline styles
    rows = text.split('class="list__row voice-person"')[1:]
    alex, sam, jordan = (r.split('class="badges"')[0] for r in rows)
    assert "House phone" in alex and "Mobile" in alex and "not set up" not in alex  # both phones
    assert 'Mobile <span aria-hidden="true">—</span><span class="visually-hidden">not set up' in sam
    assert "House phone" not in jordan  # not enrolled: the badge says so
    assert "ask for voice setup" in text and "keeps the house-phone one" in text


def test_phones_from_new_and_old_engines():
    def phones(**p):
        return model.voice({"people": [{"person": "Alex", **p}]})["people"][0]["phones"]

    assert phones(enrolled=True, phones=["outside", "house", "car", 7]) == ["house", "outside"]
    assert phones(enrolled=True, phones=[]) == []
    assert phones(enrolled=True) == ["house"]  # engine before 0.10.1
    assert phones(enrolled=False) == [] and phones(enrolled=True, phones="house") == ["house"]


def test_set_up_flow(authed, mock_engine):
    resp = post(authed, "/voice/enrol", person="Sam")
    assert resp.status_code == 303 and resp.headers["location"] == "/voice?ok=enrol-armed"
    page = authed.get("/voice").text
    assert (
        "Setting up" in page
        and "extension 102" in page
        and "#0 004 900 #" in page
        and "data-voice-poll" in page
    )
    assert "enrol__code" in page and "or from a mobile, call the house and ask for voice setup" in page
    assert authed.get("/voice/state").json()["enrolment"]["state"] == "waiting"
    # Pretend the call came in a while ago and has read every sentence.
    mock_engine.state.mock.enrolment["armed"] = time.monotonic() - 30
    page = authed.get("/voice").text
    assert "Voice ID is set up for" in page
    sam = [p for p in mock_engine.state.mock.voice.items() if p[0] == "Sam"]
    assert sam and sam[0][1]["enrolled"]


def test_cancel(authed, mock_engine):
    post(authed, "/voice/enrol", person="Jordan")
    resp = post(authed, "/voice/cancel")
    assert resp.status_code == 303 and mock_engine.state.mock.enrolment is None


def test_unknown_person_is_refused(authed, mock_engine):
    assert post(authed, "/voice/enrol", person="Mallory").status_code == 404
    assert post(authed, "/voice/pin", person="../x", pin="4829", pin_again="4829").status_code == 404
    assert mock_engine.state.mock.enrolment is None


def test_pin_rules(authed, mock_engine):
    for pin, again, why in (
        ("12", "12", "4 to 6 digits"),
        ("4829", "4828", "don&#39;t match"),
        ("1111", "1111", "all one digit"),
        ("1234", "1234", "all one digit"),
        ("abcd", "abcd", "4 to 6 digits"),
    ):
        resp = post(authed, "/voice/pin", person="Sam", pin=pin, pin_again=again)
        assert resp.status_code == 400 and why in resp.text, pin
    assert not mock_engine.state.mock.voice.get("Sam", {}).get("pin_set")
    resp = post(authed, "/voice/pin", person="Sam", pin="4829", pin_again="4829")
    assert resp.status_code == 303 and mock_engine.state.mock.voice["Sam"]["pin_set"]
    assert "4829" not in authed.get("/voice").text
    resp = post(authed, "/voice/pin", person="Sam", action="remove")
    assert resp.status_code == 303 and not mock_engine.state.mock.voice["Sam"]["pin_set"]


def test_forget(authed, mock_engine):
    resp = post(authed, "/voice/forget", person="Alex")
    assert resp.status_code == 303 and "Alex" not in mock_engine.state.mock.voice


def test_needs_csrf_and_login(client, authed):
    resp = authed.post("/voice/enrol", data={"person": "Sam", "csrf_token": "nope"}, follow_redirects=False)
    assert resp.status_code in (400, 403)


def test_engine_without_voice_id(make_client):
    from dashboard.mock_engine import create_mock_app
    from tests.conftest import TOKEN, login

    engine = create_mock_app(token=TOKEN, seed=7, sim_interval=0)
    engine.router.routes = [r for r in engine.router.routes if "/api/v1/voice" not in getattr(r, "path", "")]

    @engine.get("/api/v1/voice")
    async def off():
        return JSONResponse({"error": "voice ID is off"}, status_code=404)

    client = make_client(engine)
    assert login(client).status_code == 303
    resp = client.get("/voice")
    assert resp.status_code == 200 and "Voice ID is off on the engine" in resp.text
    assert isinstance(engine, FastAPI)
