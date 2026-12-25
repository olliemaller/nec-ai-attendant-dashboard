"""Regression tests for the problems found in the 0.2.0 break-it sweep, and the features it added."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from dashboard import __version__, model
from dashboard.app import create_app, parse_settings_form, safe_path
from dashboard.contacts import Contacts, clean_name, number_key
from dashboard.mock_engine.data import TZ
from dashboard.security import SESSION_COOKIE

from .conftest import TOKEN, csrf_from, login, make_settings, page_csrf

XSS = '<img src=x onerror="window.__xss=1">'


# --- helpers ---------------------------------------------------------------------------
def engine_app(routes: dict, seen: list | None = None):
    """A tiny fake engine: {(method, path): response or callable(request)}; 404 otherwise."""

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append((request.method, request.url.path))
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"error": "unauthorised"})
        key = (request.method, request.url.path)
        if key not in routes:
            return httpx.Response(404, json={"error": "no such thing"})
        value = routes[key]
        if callable(value):
            return value(request)
        if isinstance(value, httpx.Response):
            return value
        return httpx.Response(200, json=value)

    return httpx.MockTransport(handler)


def client_for(transport, **overrides) -> TestClient:
    client = TestClient(create_app(make_settings(**overrides), transport=transport))
    client.__enter__()
    assert login(client).status_code == 303
    return client


def recent_call(**fields) -> dict:
    now = datetime.now(TZ)
    base = {
        "id": "1764999000.5",
        "started_at": (now - timedelta(minutes=3)).isoformat(timespec="seconds"),
        "ended_at": (now - timedelta(minutes=2)).isoformat(timespec="seconds"),
        "caller": "0491570110",
        "caller_name": "Casey",
        "mode": "outside",
        "outcome": "transfer",
        "status": "done",
        "target": "Sam",
        "target_name": "Sam",
        "extension": "202",
        "duration_s": 61,
        "first_words_ms_avg": 900,
        "recording": False,
        "flags": [],
    }
    base.update(fields)
    return base


# --- Live: recent calls and last call refresh ------------------------------------------
def test_live_api_shows_a_call_that_just_ended(authed, mock_engine):
    state = mock_engine.state.mock
    before = authed.get("/api/live").json()
    new = recent_call(id="1764999100.1", caller_name="Jordan Newcaller")
    state.calls.insert(0, new)
    data = authed.get("/api/live", headers={"X-Requested-With": "fetch"}).json()
    assert data["ok"] is True
    assert "Jordan Newcaller" in data["recent_html"]
    assert "Jordan Newcaller" not in before["recent_html"]
    assert data["last_call"] != "—"
    assert data["new_messages"] == sum(1 for m in state.messages if m["status"] == "new")


def test_live_page_says_no_calls_yet_and_api_live_is_private():
    empty = engine_app(
        {
            ("GET", "/api/status"): {
                "version": "1",
                "active_calls": 0,
                "answering_outside": True,
                "models": {},
            },
            ("GET", "/api/calls"): [],
            ("GET", "/api/messages"): [],
        }
    )
    client = client_for(empty)
    assert "No calls yet" in client.get("/live").text
    calls = client.get("/calls").text
    assert "No calls yet" in calls and "Showing 0 of the 0" not in calls
    client.cookies.clear()
    assert client.get("/api/live").status_code == 401


def test_recent_calls_html_is_escaped(make_client):
    engine = engine_app(
        {
            ("GET", "/api/status"): {"version": "1", "models": {}},
            ("GET", "/api/calls"): [recent_call(caller_name=XSS)],
            ("GET", "/api/messages"): [],
        }
    )
    client = client_for(engine)
    html = client.get("/api/live").json()["recent_html"]
    assert "<img" not in html and "&lt;img" in html


def test_stale_live_call_is_unfinished_not_in_progress(make_client):
    old = (datetime.now(TZ) - timedelta(hours=5)).isoformat(timespec="seconds")
    stale = recent_call(started_at=old, ended_at=None, outcome=None, status="live")
    engine = engine_app(
        {
            ("GET", "/api/status"): {"version": "1", "models": {}},
            ("GET", "/api/calls"): [stale],
            ("GET", "/api/calls/1764999000.5"): {**stale, "turns": []},
            ("GET", "/api/messages"): [],
        }
    )
    client = client_for(engine)
    live = client.get("/live").text
    assert 'data-call-id=""' in live  # not shown as the call in progress
    assert "Unfinished" in live
    assert "Unfinished" in client.get("/calls/1764999000.5").text


def test_answering_toggle(authed, mock_engine):
    token = page_csrf(authed, "/live")
    resp = authed.post(
        "/answering", data={"csrf_token": token, "value": "off", "back": "/live"}, follow_redirects=False
    )
    assert resp.status_code == 303 and resp.headers["location"] == "/live?ok=answering-off"
    assert mock_engine.state.mock.settings["answering_outside"] is False
    assert authed.post("/answering", data={"value": "on"}).status_code == 403


# --- Settings ----------------------------------------------------------------------------
def test_piper_voice_names_are_refused_before_the_engine(authed, mock_engine):
    before = dict(mock_engine.state.mock.settings)
    token = page_csrf(authed)
    form = {
        "csrf_token": token,
        "voice": "en_GB-alba-medium",
        "barge_rms": "900",
        "barge_echo_factor": "2.5",
        "max_call_seconds": "300",
        "after_hours_start": "22:00",
        "after_hours_end": "07:00",
    }
    resp = authed.post("/settings", data=form)
    assert resp.status_code == 400
    assert "such as af_heart" in resp.text
    assert mock_engine.state.mock.settings == before


def test_engine_refusal_is_shown_on_the_form_not_as_an_outage(make_client):
    settings = {
        "answering_outside": True,
        "voice": "af_heart",
        "barge_rms": 900,
        "barge_echo_factor": 2.5,
        "max_call_seconds": 300,
        "record_calls": True,
    }
    engine = engine_app(
        {
            ("GET", "/api/settings"): settings,
            ("PUT", "/api/settings"): httpx.Response(
                400, json={"error": "voice must be a voice name such as af_heart"}
            ),
        }
    )
    client = client_for(engine)
    token = page_csrf(client)
    resp = client.post(
        "/settings",
        data={
            "csrf_token": token,
            "voice": "zz_nothere",
            "barge_rms": "900",
            "barge_echo_factor": "2.5",
            "max_call_seconds": "300",
            "answering_outside": "on",
            "record_calls": "on",
        },
    )
    assert resp.status_code == 400
    # A refused voice is shown on the voice field (the engine's message lists the voices it has).
    assert "voice must be a voice name such as af_heart" in resp.text
    assert 'id="voice-error"' in resp.text
    assert "Engine unavailable" not in resp.text


def test_after_hours_settings_validated_and_saved(authed, mock_engine):
    token = page_csrf(authed)
    base = {
        "csrf_token": token,
        "voice": "bf_emma",
        "barge_rms": "900",
        "barge_echo_factor": "2.5",
        "max_call_seconds": "300",
        "after_hours_enabled": "on",
    }
    bad = authed.post("/settings", data={**base, "after_hours_start": "25:00", "after_hours_end": "7am"})
    assert bad.status_code == 400
    assert "Start must be a time such as 22:00." in bad.text and "End must be a time" in bad.text
    same = authed.post("/settings", data={**base, "after_hours_start": "22:00", "after_hours_end": "22:00"})
    assert "must differ" in same.text
    ok = authed.post(
        "/settings",
        data={**base, "after_hours_start": "21:00", "after_hours_end": "06:30"},
        follow_redirects=False,
    )
    assert ok.status_code == 303
    s = mock_engine.state.mock.settings
    assert (s["after_hours_enabled"], s["after_hours_start"], s["after_hours_end"]) == (
        True,
        "21:00",
        "06:30",
    )


def test_away_weekend_hours_and_blocked_summary(authed, mock_engine):
    settings = mock_engine.state.mock.settings
    page = authed.get("/settings").text
    assert (
        'name="away"' in page
        and 'name="after_hours_weekend_start" type="time" step="60" value="23:00"' in page
    )
    assert "nobody is chosen for message alerts" in page  # the summary goes to that phone
    base = {
        "csrf_token": page_csrf(authed),
        "voice": "bf_emma",
        "barge_rms": "900",
        "barge_echo_factor": "2.5",
        "max_call_seconds": "300",
        "after_hours_enabled": "on",
        "after_hours_start": "22:00",
        "after_hours_end": "07:00",
    }

    def post(**more):
        return authed.post("/settings", data={**base, **more}, follow_redirects=False)

    def saved():
        keys = ("away", "after_hours_weekend_start", "after_hours_weekend_end", "blocked_summary")
        return tuple(settings[k] for k in keys)

    # A page from before the update doesn't have the fields: that isn't "clear them", or "we're back".
    settings["away"] = True
    assert post().status_code == 303
    assert saved() == (True, "23:00", "09:00", "")
    times = {
        "after_hours_weekend_start": "23:30",
        "after_hours_weekend_end": "08:30",
        "blocked_summary": "18:00",
    }
    assert post(away_shown="1", away="on", **times).status_code == 303
    assert saved() == (True, "23:30", "08:30", "18:00")
    empty = dict.fromkeys(times, "")
    assert post(away_shown="1", **empty).status_code == 303
    assert saved() == (False, "", "", "")
    bad = post(**{**times, "after_hours_weekend_end": "9am", "blocked_summary": "25:00"})
    assert bad.status_code == 400 and 'id="after_hours_weekend_end-error"' in bad.text
    assert 'id="blocked_summary-error"' in bad.text
    assert saved() == (False, "", "", "")
    # The engine takes the same time in both as no quiet hours at weekends.
    assert post(after_hours_weekend_start="00:00", after_hours_weekend_end="00:00").status_code == 303
    assert saved() == (False, "00:00", "00:00", "")
    settings["message_alerts"] = "Alex"
    assert "nobody is chosen for message alerts" not in authed.get("/settings").text


def test_do_not_disturb_is_a_switch_for_each_person(authed, mock_engine):
    settings = mock_engine.state.mock.settings
    page = authed.get("/settings").text
    assert 'name="dnd:Alex" aria-describedby="dnd-help">' in page and "dnd:the kitchen" not in page
    base = {
        "csrf_token": page_csrf(authed),
        "voice": "bf_emma",
        "barge_rms": "900",
        "barge_echo_factor": "2.5",
        "max_call_seconds": "300",
        "after_hours_start": "22:00",
        "after_hours_end": "07:00",
    }

    def post(**more):
        assert authed.post("/settings", data={**base, **more}, follow_redirects=False).status_code == 303
        return settings["do_not_disturb"]

    assert post(do_not_disturb_shown="1", **{"dnd:Alex": "on", "dnd:Sam": "on"}) == ["Alex", "Sam"]
    assert 'name="dnd:Alex" aria-describedby="dnd-help" checked>' in authed.get("/settings").text
    settings["do_not_disturb"] = ["alex", "Sam"]  # typed in the config file
    assert 'name="dnd:Alex" aria-describedby="dnd-help" checked>' in authed.get("/settings").text
    assert post() == ["alex", "Sam"]  # a page from before the update doesn't have the switches
    assert post(do_not_disturb_shown="1") == []


def test_calls_are_found_by_what_was_said(authed, mock_engine):
    calls = mock_engine.state.mock.calls
    calls[3]["turns"].append({**calls[3]["turns"][0], "role": "caller", "text": "About the Zeppelin"})
    page = authed.get("/calls?q=zeppelin").text
    assert "1 match" in page and f"/calls/{calls[3]['id']}" in page
    assert "No matches" in authed.get("/calls?q=zeppelins").text


def test_older_engine_never_gets_unknown_settings():
    current = {
        "answering_outside": True,
        "voice": "af_heart",
        "barge_rms": 900,
        "barge_echo_factor": 2.5,
        "max_call_seconds": 300,
        "record_calls": True,
    }
    changes, errors = parse_settings_form(
        {
            "voice": "af_heart",
            "barge_rms": "900",
            "barge_echo_factor": "2.5",
            "max_call_seconds": "300",
            "after_hours_enabled": "on",
            "after_hours_start": "22:00",
        },
        current,
    )
    assert not errors
    assert set(changes) <= set(current)


@pytest.mark.parametrize("value", ["nan", "inf", "-1", "1e9", "", "12abc", "3600.5"])
def test_settings_numbers_reject_junk(value):
    _changes, errors = parse_settings_form(
        {"voice": "af_heart", "barge_rms": "900", "barge_echo_factor": "2.5", "max_call_seconds": value}
    )
    assert "max_call_seconds" in errors


def test_settings_page_hides_after_hours_for_an_older_engine():
    engine = engine_app({("GET", "/api/settings"): {"voice": "af_heart", "answering_outside": True}})
    client = client_for(engine)
    page = client.get("/settings").text
    for name in ("after_hours_start", "after_hours_weekend_start", 'name="away"', "blocked_summary"):
        assert name not in page


# --- Sessions and redirects --------------------------------------------------------------
def test_signing_out_revokes_a_copied_cookie(make_client):
    a = make_client()
    login(a)
    stolen = a.cookies.get(SESSION_COOKIE)
    token = csrf_from(a.get("/live").text)
    a.post("/logout", data={"csrf_token": token})
    thief = TestClient(a.app)
    thief.cookies.set(SESSION_COOKIE, stolen)
    assert thief.get("/live", follow_redirects=False).status_code == 303
    assert login(a).status_code == 303  # a fresh sign-in works again
    assert a.get("/live").status_code == 200


@pytest.mark.parametrize(
    "back",
    [
        "//evil.example",
        "/\\evil.example",
        "/\t/evil.example",
        "https://evil.example",
        "/\n/x",
        "javascript:alert(1)",
    ],
)
def test_back_links_never_leave_the_site(authed, mock_engine, back):
    msg = next(m for m in mock_engine.state.mock.messages if m["status"] == "new")
    token = page_csrf(authed, "/messages")
    resp = authed.post(
        f"/messages/{msg['id']}",
        data={"csrf_token": token, "status": "done", "back": back},
        follow_redirects=False,
    )
    assert resp.headers["location"] == "/messages?ok=marked"
    assert safe_path(back) == "/live"


def test_head_requests_for_monitors(client):
    assert client.head("/healthz").status_code == 200
    assert client.head("/login").status_code == 200


def test_ids_are_checked_before_reaching_the_engine(authed):
    assert authed.get("/calls/a..b").status_code == 404
    assert authed.get("/calls/.hidden").status_code == 404
    assert authed.get("/calls/..%2F..%2Fapi%2Fstatus/recording").status_code == 404
    token = page_csrf(authed, "/messages")
    assert authed.post("/messages/abc", data={"csrf_token": token, "status": "done"}).status_code == 404


# --- Calls: search across pages, filters and pagination ----------------------------------
def test_search_finds_calls_beyond_the_first_page(authed, mock_engine):
    calls = mock_engine.state.mock.calls
    # More calls than one engine batch (500), with the one we want well past it.
    template = calls[-1]
    for i in range(1200 - len(calls)):
        calls.append({**template, "id": f"1700000000.{i}", "caller_name": "Filler", "caller": "0491570001"})
    old = calls[900]
    old.update(caller_name="Avery Faraway", caller="0491570999")
    resp = authed.get("/calls?q=faraway")
    assert "Avery Faraway" in resp.text
    assert re.search(r"1 match\s+in 1,200 calls searched", resp.text)
    by_digits = authed.get("/calls?q=%2B61 491 570 999")
    assert "Avery Faraway" in by_digits.text


def test_filtered_pagination_continues_where_it_stopped(authed):
    first = authed.get("/calls?outcome=transfer")
    assert first.text.count('class="row-link"') == 50
    older = re.search(r'href="(/calls\?[^"]*before=[^"]+)"', first.text).group(1).replace("&amp;", "&")
    assert "outcome=transfer" in older
    second = authed.get(older)
    ids_1 = set(re.findall(r'href="/calls/([\d.]+)"', first.text))
    ids_2 = set(re.findall(r'href="/calls/([\d.]+)"', second.text))
    assert ids_2 and not ids_1 & ids_2
    assert "Message taken</span>" not in second.text


def test_date_filter(authed, mock_engine):
    call = mock_engine.state.mock.calls[100]
    day = call["started_at"][:10]
    resp = authed.get(f"/calls?day={day}")
    assert resp.status_code == 200
    days = {
        m
        for m in re.findall(
            r'data-label="When"><a class="row-link" href="[^"]+">(\w{3} \d+ \w{3})', resp.text
        )
    }
    assert len(days) == 1
    assert authed.get("/calls?day=not-a-date").status_code == 200


def test_unfinished_outcome_filter_and_garbage_params(authed):
    assert authed.get("/calls?outcome=unfinished").status_code == 200
    assert authed.get("/calls?min_s=-5&mode=<x>&outcome=%00").status_code == 200
    assert authed.get("/calls?min_s=99999999999999999999").status_code == 200


# --- Engine trouble ------------------------------------------------------------------------
@pytest.mark.parametrize(
    "garbage",
    [{"not": "a list"}, "text", 42, [1, "two", None, {"no": "id"}]],
)
def test_garbage_from_the_engine_never_crashes_a_page(garbage):
    engine = engine_app(
        {
            ("GET", "/api/status"): ["not", "a", "dict"],
            ("GET", "/api/calls"): garbage,
            ("GET", "/api/messages"): garbage,
            ("GET", "/api/lists/allow"): garbage,
            ("GET", "/api/lists/block"): garbage,
            ("GET", "/api/stats"): garbage,
            ("GET", "/api/settings"): garbage,
        }
    )
    client = client_for(engine)
    for path in ("/live", "/calls", "/messages", "/lists", "/stats", "/settings", "/health", "/api/live"):
        resp = client.get(path)
        assert resp.status_code in (200, 502), (path, resp.status_code)
    assert client.get("/api/status").status_code == 502


def test_odd_call_records_render():
    weird = recent_call(
        duration_s="NaN",
        first_words_ms_avg="fast",
        mode="satellite",
        outcome="exploded",
        flags="x",
        started_at="yesterday",
    )
    weird["turns"] = [
        {"role": "hacker", "text": XSS, "t_ms": "soon"},
        {"role": "tool", "tool": "transfer_call", "args": '{"extension": "202"}', "result": "ok"},
        "not a turn",
    ]
    engine = engine_app(
        {
            ("GET", "/api/calls/1764999000.5"): weird,
            ("GET", "/api/messages"): [],
            ("GET", "/api/lists/allow"): [],
            ("GET", "/api/lists/block"): [],
        }
    )
    client = client_for(engine)
    resp = client.get("/calls/1764999000.5")
    assert resp.status_code == 200
    assert "<img src=x" not in resp.text and "&lt;img" in resp.text
    assert "extension: 202" in resp.text


def test_slow_engine_fails_fast(make_client):
    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    client = client_for(httpx.MockTransport(slow))
    resp = client.get("/calls")
    assert resp.status_code == 502 and "did not respond in time" in resp.text


def test_engine_401_on_json_endpoints(make_client):
    client = make_client(engine_token="wrong")
    login(client)
    resp = client.get("/api/live", headers={"X-Requested-With": "fetch"})
    assert resp.status_code == 200 and resp.json()["ok"] is False


# --- Recordings and export -------------------------------------------------------------------
def test_engine_ranges_are_passed_through_and_streamed():
    wav = bytes(range(256)) * 40
    seen_ranges = []

    def recording(request):
        rng = request.headers.get("range")
        seen_ranges.append(rng)
        if rng == "bytes=100-199":
            return httpx.Response(
                206,
                content=wav[100:200],
                headers={"Content-Range": f"bytes 100-199/{len(wav)}", "Content-Type": "audio/wav"},
            )
        return httpx.Response(200, content=wav, headers={"Content-Type": "audio/wav"})

    client = client_for(engine_app({("GET", "/api/calls/1764999000.5/recording"): recording}))
    part = client.get("/calls/1764999000.5/recording", headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.content == wav[100:200]
    assert part.headers["content-range"] == f"bytes 100-199/{len(wav)}"
    whole = client.get("/calls/1764999000.5/recording?download=1")
    assert whole.content == wav and "attachment" in whole.headers["content-disposition"]
    junk = client.get("/calls/1764999000.5/recording", headers={"Range": "bytes=0-1, 5-6\r\nX: y"})
    assert junk.status_code == 200
    assert seen_ranges == ["bytes=100-199", None, None]


def test_transcript_export(authed, mock_engine):
    call = next(c for c in mock_engine.state.mock.calls if c["outcome"] == "transfer")
    call["turns"][1]["text"] = XSS
    resp = authed.get(f"/calls/{call['id']}/transcript.txt")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    assert resp.headers["content-disposition"] == f'attachment; filename="call-{call["id"]}.txt"'
    assert resp.headers["x-content-type-options"] == "nosniff"
    body = resp.text
    assert body.startswith(f"Call {call['id']}")
    assert "Attendant: " in body and "Tool transfer_call(" in body and "Transferred" in body
    assert XSS in body  # plain text, never rendered
    assert 'href="/calls/' + call["id"] + '/transcript.txt"' in authed.get(f"/calls/{call['id']}").text


# --- Contacts ----------------------------------------------------------------------------------
def test_contacts_name_callers_and_beat_the_name_they_gave(make_client, mock_engine, tmp_path):
    client = make_client(data_dir=str(tmp_path))
    login(client)
    call = mock_engine.state.mock.calls[0]
    call["caller"] = "0491570444"
    call["caller_name"] = "Your Bank"
    token = page_csrf(client, "/lists")
    resp = client.post(
        "/contacts",
        data={"csrf_token": token, "action": "save", "name": "Nan ‮evil", "number": "+61 491 570 444"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert (tmp_path / "contacts.json").is_file()
    page = client.get("/calls").text
    assert "Nan evil" in page and "‮" not in page
    detail = client.get(f"/calls/{call['id']}").text
    assert "Nan evil" in detail and "Said they were" in detail
    assert "Nan evil" in client.get("/calls?q=nan").text
    lists = client.get("/lists").text
    assert "Nan evil" in lists
    client.post("/contacts", data={"csrf_token": token, "action": "remove", "number": "0491570444"})
    assert "Nan evil" not in client.get("/calls").text


def until(check):
    deadline = time.monotonic() + 5
    while not check():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.01)


def test_contacts_are_sent_to_the_engine_at_start_and_after_a_change(make_client, mock_engine, tmp_path):
    state = mock_engine.state.mock
    Contacts(tmp_path).set("0491570444", "Nan")
    client = make_client(data_dir=str(tmp_path))
    until(lambda: getattr(state, "contacts", None) == [{"number": "0491570444", "name": "Nan"}])
    login(client)
    token = page_csrf(client, "/lists")
    client.post(
        "/lists/allow", data={"csrf_token": token, "action": "add", "number": "0491570445", "name": "Sam"}
    )
    until(lambda: {c["name"] for c in state.contacts} == {"Nan", "Sam"})
    client.post("/contacts", data={"csrf_token": token, "action": "remove", "number": "0491570444"})
    until(lambda: [c["name"] for c in state.contacts] == ["Sam"])


@pytest.mark.parametrize("failure", [503, 404])
def test_contacts_are_sent_again_when_the_engine_was_down_or_old(make_client, tmp_path, monkeypatch, failure):
    monkeypatch.setattr("dashboard.app.CONTACTS_RETRY", 0.01)
    monkeypatch.setattr("dashboard.app.CONTACTS_RETRY_LONG", 0.01)
    answers, got = [failure, failure, 200], []

    async def engine(scope, receive, send):
        body = (await receive()).get("body", b"")
        if scope["path"] != "/api/contacts":
            status, reply = 200, b"[]"
        else:
            status, reply = (answers.pop(0) if answers else 200), b"[]"
            got.append((status, json.loads(body)))
        headers = [(b"content-type", b"application/json")]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": reply})

    Contacts(tmp_path).set("0491570444", "Nan")
    make_client(engine_app=engine, data_dir=str(tmp_path))
    until(lambda: got and got[-1][0] == 200)
    assert [status for status, _ in got] == [failure, failure, 200] and got[-1][1][0]["name"] == "Nan"


@pytest.mark.parametrize("content", [None, "{broken", "{}"])
def test_a_lost_or_unreadable_contacts_file_never_wipes_the_engines_names(
    make_client, mock_engine, tmp_path, content
):
    if content is not None:
        (tmp_path / "contacts.json").write_text(content)
    client = make_client(data_dir=str(tmp_path))
    login(client)
    token = page_csrf(client, "/lists")
    time.sleep(0.1)
    assert not hasattr(mock_engine.state.mock, "contacts")
    row = {"csrf_token": token, "action": "save", "name": "Nan", "number": "0491570144"}
    client.post("/contacts", data=row)
    if content is not None:  # it may only have a typo: saving would lose everybody else in it
        time.sleep(0.1)
        assert (tmp_path / "contacts.json").read_text() == content
        assert not hasattr(mock_engine.state.mock, "contacts")
        block = {"csrf_token": token, "action": "add", "number": "0491570146", "name": "Pest"}
        assert "can&#39;t be read" in client.post("/lists/block", data=block).text
        assert "0491570146" in mock_engine.state.mock.block  # blocked all the same
        (tmp_path / "contacts.json").write_text('[{"number": "0491570145", "name": "Pop"}]')
        client.post("/contacts", data=row)
    until(lambda: getattr(mock_engine.state.mock, "contacts", None))
    assert len(mock_engine.state.mock.contacts) == (1 if content is None else 2)


def test_one_failure_never_stops_the_contacts_for_good(make_client, mock_engine, tmp_path, monkeypatch):
    monkeypatch.setattr("dashboard.app.CONTACTS_RETRY", 0.01)
    good, calls = Contacts.all, []

    def all_but_the_first(self):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("disk")
        return good(self)

    Contacts(tmp_path).set("0491570444", "Nan")
    monkeypatch.setattr(Contacts, "all", all_but_the_first)
    make_client(data_dir=str(tmp_path))
    until(lambda: getattr(mock_engine.state.mock, "contacts", None))
    assert clean_name("\ud800x") == "x"


def test_contacts_need_csrf_and_valid_input(make_client, tmp_path):
    client = make_client(data_dir=str(tmp_path))
    login(client)
    assert (
        client.post("/contacts", data={"action": "save", "name": "A", "number": "0491570001"}).status_code
        == 403
    )
    token = page_csrf(client, "/lists")
    bad = client.post(
        "/contacts", data={"csrf_token": token, "action": "save", "name": "  ", "number": "0491570001"}
    )
    assert bad.status_code == 400 and "Enter a name." in bad.text
    bad = client.post(
        "/contacts", data={"csrf_token": token, "action": "save", "name": "A", "number": "call me"}
    )
    assert bad.status_code == 400 and "Enter a phone number" in bad.text


def test_contacts_are_read_only_without_a_data_folder(authed):
    page = authed.get("/lists").text
    assert "Contacts are read-only" in page
    token = page_csrf(authed, "/lists")
    resp = authed.post(
        "/contacts", data={"csrf_token": token, "action": "save", "name": "A", "number": "0491570001"}
    )
    assert resp.status_code == 400 and "no writable data folder" in resp.text


def test_contact_store_survives_a_corrupt_file(tmp_path):
    (tmp_path / "contacts.json").write_text("{not json")
    book = Contacts(tmp_path)
    assert book.all() == [] and book.error
    assert "can't be read" in book.set("0491570002", "Sam") and "can't be read" in book.remove("0491570002")
    assert (tmp_path / "contacts.json").read_text() == "{not json"
    (tmp_path / "contacts.json").rename(tmp_path / "old.json")
    assert book.set("0491570002", "Sam") is None and not book.error
    assert Contacts(tmp_path).name_for("+61491570002") == "Sam"


def test_number_matching_and_name_cleaning():
    assert number_key("+61 491 570 110") == number_key("0491570110") == "0491570110"
    assert clean_name("‮Alex\u0000 \n Sam") == "Alex Sam"
    assert clean_name("​") is None
    assert clean_name("x" * 500) == "x" * 60


def test_add_from_call_page_to_block_list(authed, mock_engine):
    call = next(
        c for c in mock_engine.state.mock.calls if c["mode"] == "outside" and c["caller"] != "0491570313"
    )
    page = authed.get(f"/calls/{call['id']}").text
    assert "Block this number" in page
    token = csrf_from(page)
    resp = authed.post(
        "/lists/block",
        data={"csrf_token": token, "action": "add", "number": call["caller"], "back": f"/calls/{call['id']}"},
        follow_redirects=False,
    )
    assert resp.headers["location"] == f"/calls/{call['id']}?ok=list-saved"
    assert call["caller"] in mock_engine.state.mock.block


# --- Messages ----------------------------------------------------------------------------------
def test_mark_all_done(authed, mock_engine):
    page = authed.get("/messages").text
    data = {
        "csrf_token": csrf_from(page),
        "ids": re.search(r'name="ids" value="([^"]*)"', page).group(1),
    }
    stored = mock_engine.state.mock.messages
    assert any(m["status"] == "new" for m in stored)
    late = {**stored[0], "id": mock_engine.state.mock.next_message_id(), "status": "new"}
    stored.insert(0, late)  # taken while the page was open
    resp = authed.post("/messages/done-all", data=data, follow_redirects=False)
    assert resp.headers["location"] == "/messages?ok=all-done"
    assert [m["id"] for m in stored if m["status"] == "new"] == [late["id"]]
    assert authed.post("/messages/done-all", data={}).status_code == 403
    # A page from before the update sends no ids: nothing is marked, and the notice says so.
    stale = authed.post("/messages/done-all", data={"csrf_token": data["csrf_token"]})
    assert "Nothing was marked" in stale.text and "Messages marked done." not in stale.text
    assert late["status"] == "new"
    # The Done tab shows no new messages, so it has nothing to mark.
    assert "Mark all done" not in authed.get("/messages?status=done").text
    assert "Mark all done" in authed.get("/messages?status=all").text


def test_callback_numbers_only_become_tel_links_when_dialable(authed, mock_engine):
    msgs = mock_engine.state.mock.messages
    msgs[0].update(status="new", callback_number='"><svg onload=alert(1)>', message=XSS)
    msgs[1].update(status="new", callback_number="+61 491 570 555")
    page = authed.get("/messages").text
    assert 'href="tel:+61491570555"' in page
    assert "<svg onload" not in page and "&lt;img" in page
    assert "tel:&#34;" not in page and 'tel:"' not in page


def test_status_json_carries_the_new_message_count(authed, mock_engine):
    data = authed.get("/api/status").json()
    assert data["new_messages"] == sum(1 for m in mock_engine.state.mock.messages if m["status"] == "new")


# --- Stats and health ------------------------------------------------------------------------
def test_stats_breakdowns(authed):
    page = authed.get("/stats").text
    assert "How calls ended" in page and "Most frequent outside callers" in page
    assert "Calls by time of day" in page and "Busiest:" in page


def test_health_shows_optional_disk_and_hides_what_is_missing(authed, make_client):
    page = authed.get("/health").text
    assert "Recordings storage" in page and "GB" in page
    bare = client_for(engine_app({("GET", "/api/status"): {"version": "1", "models": {}}}))
    assert "doesn't report disk space" in bare.get("/health").text


# --- Updates: only on request ----------------------------------------------------------------
def test_update_check_happens_only_when_asked(authed, mock_engine):
    page = authed.get("/health").text
    assert "Check for updates" in page and "Not checked yet" in page
    assert mock_engine.state.mock.updates["checked_at"] is None  # loading the page checked nothing
    token = csrf_from(page)
    resp = authed.post("/updates/check", data={"csrf_token": token}, follow_redirects=False)
    assert resp.headers["location"] == "/health?ok=checked#updates"
    page = authed.get("/health").text
    assert "Last checked:" in page and "Update available" in page and "Up to date" in page
    assert "An update is available." in page and "Speech-to-text model" in page
    assert "3f1c9a2b7d4e" in page and "3f1c9a2b7d4e5" not in page  # model hashes shortened
    # The dashboard told the engine its own version.
    assert mock_engine.state.mock.updates["components"][1]["installed"] == __version__
    link = 'href="https://github.com/olliemaller/nec-ai-attendant/releases"'
    assert f'{link} target="_blank" rel="noopener noreferrer"' in page
    assert authed.post("/updates/check", data={}).status_code == 403


def test_update_check_on_an_engine_without_it():
    seen = []
    engine = engine_app({("GET", "/api/status"): {"version": "1", "models": {}}}, seen)
    client = client_for(engine)
    page = client.get("/health").text
    assert "Not supported by this engine version, or update checks are turned off" in page
    assert "Check for updates</button>" not in page
    token = csrf_from(page)
    resp = client.post("/updates/check", data={"csrf_token": token})
    assert "Not supported by this engine version" in resp.text
    assert not any(m == "POST" for m, _ in seen[: seen.index(("POST", "/api/v1/updates/check"))])


def test_update_results_match_the_engine_contract():
    result = model.updates(
        {
            "checked_at": "2026-11-29T10:00:00+11:00",
            "ok": False,
            "any_newer": False,
            "components": [
                {
                    "name": "whisper",
                    "kind": "model",
                    "installed": None,
                    "latest": None,
                    "newer": False,
                    "url": "https://huggingface.co/x",
                    "error": "timed out",
                }
            ],
        }
    )
    c = result["components"][0]
    assert result["ok"] is False and c["error"] == "timed out" and c["update_available"] is False
    assert (
        model.updates({"checked_at": None, "ok": None, "any_newer": False, "components": []})["checked_at"]
        is None
    )


def test_update_results_only_link_https():
    result = model.updates(
        [
            {"name": "x", "current": "1", "latest": "2", "url": "javascript:alert(1)"},
            {"name": "y", "current": "1", "latest": "1", "url": "http://plain.example/"},
            {"name": "z", "current": "1", "latest": "3", "release_url": "https://example.org/r"},
        ]
    )
    assert [c["url"] for c in result["components"]] == ["", "", "https://example.org/r"]
    assert [c["update_available"] for c in result["components"]] == [True, False, True]


# --- Everything local -------------------------------------------------------------------------
ASSET_ATTRS = re.compile(
    r'<(?:script|link|img|audio|source|video|iframe|use|image|embed|object)\b[^>]*?\b(?:src|href)="([^"]*)"',
    re.I,
)


def test_pages_only_load_same_origin_assets(authed, mock_engine):
    authed.post("/updates/check", data={"csrf_token": page_csrf(authed, "/health")})
    call_id = next(c["id"] for c in mock_engine.state.mock.calls if c["recording"])
    pages = [
        "/live",
        "/calls",
        f"/calls/{call_id}",
        "/messages?status=all",
        "/lists",
        "/settings",
        "/stats",
        "/health",
    ]
    for path in pages:
        resp = authed.get(path)
        csp = resp.headers["content-security-policy"]
        assert "default-src 'self'" in csp and "connect-src 'self'" in csp
        for url in ASSET_ATTRS.findall(resp.text):
            assert url.startswith("/") and not url.startswith("//"), (path, url)
        assert "fonts.googleapis" not in resp.text and "cdn" not in resp.text.lower()
    authed.cookies.clear()
    login_page = authed.get("/login").text
    assert all(u.startswith("/") for u in ASSET_ATTRS.findall(login_page))


def test_stylesheet_and_scripts_reference_nothing_external(client):
    for path in (
        "/static/app.css",
        "/static/theme.css",
        "/static/app.js",
        "/static/live.js",
        "/static/icons.svg",
        "/static/favicon.svg",
    ):
        body = client.get(path).text
        assert not re.search(r"https?://(?!www\.w3\.org/2000/svg)", body), path
        assert "@import" not in body and "url(" not in body.replace("url(#", ""), path


def test_model_strips_bidi_and_control_characters():
    assert model.text("a‮b⁦c\u0007d\nkeep") == "abcd\nkeep"
    assert model.call({"id": "1", "caller_name": "‮evil"})["caller_name"] == "evil"


def test_newer_engine_settings_when_present():
    current = {
        "voice": "af_heart",
        "barge_rms": 900,
        "barge_echo_factor": 2.5,
        "max_call_seconds": 300,
        "background_ratio": 0.4,
        "ask_name_prompt": "May I ask who's calling?",
    }
    form = {
        "voice": "af_heart",
        "barge_rms": "900",
        "barge_echo_factor": "2.5",
        "max_call_seconds": "300",
        "background_ratio": "0.6",
        "ask_name_prompt": "  Who is   calling? ",
    }
    changes, errors = parse_settings_form(form, current)
    assert (
        not errors and changes["background_ratio"] == 0.6 and changes["ask_name_prompt"] == "Who is calling?"
    )
    _c, errors = parse_settings_form({**form, "background_ratio": "1.5"}, current)
    assert "background_ratio" in errors
    engine = engine_app({("GET", "/api/settings"): current})
    page = client_for(engine).get("/settings").text
    assert 'id="background_ratio"' in page and "May I ask who&#39;s calling?" in page


def test_installed_newer_than_the_release_reads_clearly():
    updates = {
        "checked_at": "2026-11-30T12:19:00+11:00",
        "ok": True,
        "any_newer": False,
        "components": [
            {
                "name": "engine",
                "kind": "app",
                "source": "github:olliemaller/nec-ai-attendant",
                "installed": "0.2.0",
                "latest": "0.1.0",
                "newer": False,
                "url": "https://github.com/olliemaller/nec-ai-attendant/releases",
                "error": None,
            },
        ],
    }
    client = client_for(
        engine_app(
            {("GET", "/api/status"): {"version": "0.2.0", "models": {}}, ("GET", "/api/v1/updates"): updates}
        )
    )
    page = client.get("/health").text
    assert "0.2.0 · latest release 0.1.0" in page and "Newer than the release" in page
    assert "0.2.0 → 0.1.0" not in page
