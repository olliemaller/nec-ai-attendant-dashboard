"""Dashboard 0.11: what engine 0.12.1 can do. Phone approval, lockouts, each person's last checks, the clone
defences, the security log, verified_by on calls, the version panel, and sessions that survive restarts."""

from __future__ import annotations

import os
import stat

import pytest
from fastapi.responses import JSONResponse

from dashboard import model
from dashboard.config import load_settings
from dashboard.mock_engine import create_mock_app
from dashboard.security import SESSION_COOKIE, SessionManager, hash_password
from tests.conftest import TOKEN, login, page_csrf


def post(client, path, **data):
    data["csrf_token"] = page_csrf(client, "/voice")
    return client.post(path, data=data, follow_redirects=False)


def rows(page):
    """The Voice ID page's people, in order: Alex, Sam, Jordan."""
    return page.split('class="list__row voice-person"')[1:]


def test_voice_page_shows_phones_locks_and_last_checks(authed):
    page = authed.get("/voice").text
    alex, sam, jordan = rows(page)
    assert 'Approve on: <span class="mono">mobile_app_alexs_phone</span>' in alex
    assert "No phone set for approval" in sam and "Voice locked" in sam and 'action="/voice/unlock"' in sam
    assert "Voice locked" not in alex and 'action="/voice/unlock"' not in alex
    assert "Send test approval" in alex and "Send test approval" not in sam  # no phone: nothing to test
    assert "mobile_app_sams_phone" in sam  # offered in the phone picker
    # The last checks: round, score against the pass mark, and how the call was verified.
    assert "Last 5 checks" in alex and "round 2" in alex and "0.71</td>" not in alex
    assert "0.71 / 0.70" in alex and "Voice + PIN + phone" in alex
    assert "Last 1 check<" in sam and "check</summary>" not in jordan and "checks</summary>" not in jordan
    # 0.11.2: from a mobile you go straight to set-up within the set-up wait.
    assert "call the house from your mobile within 3 minutes; you'll go straight to set-up" in page
    # The clone defences, each with what it costs.
    assert "2 rounds: harder for a cloned voice, a little slower for you" in page
    assert 'name="two_factor_who_is_home" value="on" checked' in page
    assert "Phone approval required" in page and 'name="approval_timeout"' in page
    assert "need engine 0.12.1" not in page


def test_unlock(authed, mock_engine):
    state = mock_engine.state.mock
    resp = post(authed, "/voice/unlock", person="Sam")
    assert resp.status_code == 303 and resp.headers["location"] == "/voice?ok=unlocked"
    assert not state.locks.get("Sam") and state.security[-1]["kind"] == "unlocked"
    assert post(authed, "/voice/unlock", person="Nobody").status_code == 404
    assert authed.post("/voice/unlock", data={"person": "Sam"}, follow_redirects=False).status_code == 403


def test_approval_phone_picker(authed, mock_engine):
    state = mock_engine.state.mock
    resp = post(authed, "/voice/approval", person="Sam", service="mobile_app_sams_phone")
    assert resp.status_code == 303 and resp.headers["location"] == "/voice?ok=approval-saved"
    assert state.settings["approval_notify"] == {
        "Alex": "mobile_app_alexs_phone",
        "Sam": "mobile_app_sams_phone",
    }
    assert state.security[-1]["kind"] == "settings_changed"  # changing who approves is a security event
    resp = post(authed, "/voice/approval", person="Sam", service="notify.someone_elses_phone")
    assert resp.status_code == 400 and "Pick a phone from the list" in resp.text
    resp = post(authed, "/voice/approval", person="Alex", service="")
    assert resp.status_code == 303 and state.settings["approval_notify"] == {"Sam": "mobile_app_sams_phone"}


def alerts_card(client):
    return client.get("/voice").text.split('id="alerts"')[1].split("</section>")[0]


def test_message_alerts(authed, mock_engine):
    s = mock_engine.state.mock.settings
    card = alerts_card(authed)
    assert '<option value="">Off</option>' in card and '<option value="Alex">Alex</option>' in card
    assert "Sam" not in card and " selected" not in card and " disabled" not in card  # Sam has no phone
    resp = post(authed, "/voice/alerts", message_alerts="Alex")
    assert resp.status_code == 303 and resp.headers["location"] == "/voice?ok=saved#alerts"
    assert s["message_alerts"] == "Alex" and '<option value="Alex" selected>' in alerts_card(authed)
    assert post(authed, "/voice/alerts", message_alerts="").status_code == 303 and s["message_alerts"] == ""
    assert authed.post("/voice/alerts", data={"message_alerts": "Alex"}).status_code == 403


def test_message_alerts_shows_the_engines_refusal(authed, mock_engine):
    resp = post(authed, "/voice/alerts", message_alerts="Sam")
    assert resp.status_code == 400 and "must be someone with a phone in approval_notify" in resp.text
    assert mock_engine.state.mock.settings["message_alerts"] == ""


def test_message_alerts_when_the_saved_person_has_no_phone(authed, mock_engine):
    s = mock_engine.state.mock.settings
    s["message_alerts"] = "Sam"
    card = alerts_card(authed)
    assert '<option value="Sam" selected>Sam (no phone now)</option>' in card
    assert card.count(" selected") == 1 and " disabled" not in card
    s["approval_notify"] = {}
    card = alerts_card(authed)
    assert "Sam (no phone now)" in card and " disabled" not in card  # it can still be turned off
    assert (
        post(authed, "/voice/alerts").status_code == 303 and s["message_alerts"] == "Sam"
    )  # no field isn't Off
    assert post(authed, "/voice/alerts", message_alerts="").status_code == 303 and s["message_alerts"] == ""
    card = alerts_card(authed)
    assert card.count(" disabled") == 2 and "add one under Phone approval first" in card


def test_message_alerts_hidden_without_the_setting(authed, mock_engine):
    del mock_engine.state.mock.settings["message_alerts"]
    page = authed.get("/voice").text
    assert 'action="/voice/approval"' in page and "message_alerts" not in page and 'id="alerts"' not in page


@pytest.mark.parametrize(
    "result, notice",
    [
        ("approved", "approval-approved"),
        ("denied", "approval-denied"),
        ("timeout", "approval-timeout"),
        ("x", "approval-error"),
    ],
)
def test_test_approval(authed, mock_engine, result, notice):
    mock_engine.state.mock.approval_result = result
    resp = post(authed, "/voice/approval-test", person="Alex")
    assert resp.status_code == 303 and resp.headers["location"] == f"/voice?ok={notice}"
    assert "Nothing was unlocked" in authed.get("/voice?ok=approval-approved").text
    # 0.11.1: no answer or an error isn't shown as a success.
    warn = 'class="notice notice--warn"' in authed.get(resp.headers["location"]).text
    assert warn == (notice in ("approval-timeout", "approval-error"))


def test_test_approval_without_a_phone(authed):
    resp = post(authed, "/voice/approval-test", person="Sam")
    assert resp.status_code == 400 and "no phone set" in resp.text


def test_clone_defence_settings(authed, mock_engine):
    s = mock_engine.state.mock.settings
    data = {
        "voice_threshold": "0.5",
        "voice_max_fails": "3",
        "voice_enrol_minutes": "3",
        "voice_enrol_dial": "900",
        "voice_challenge_rounds": "3",
        "voice_answer_start_within": "1.5",
        "approval_timeout": "60",
        "two_factor_shown": "1",
        "two_factor_house": "on",
        "approval_required_shown": "1",
        "approval_required": "on",
    }
    resp = post(authed, "/voice/settings", **data)
    assert resp.status_code == 303
    assert (s["voice_challenge_rounds"], s["voice_answer_start_within"], s["approval_timeout"]) == (
        3,
        1.5,
        60,
    )
    assert s["voice_two_factor"] == ["house"] and s["approval_required"] is True
    resp = post(authed, "/voice/settings", **{**data, "voice_challenge_rounds": "5", "approval_timeout": "5"})
    assert resp.status_code == 400 and "Rounds must be between 1 and 3" in resp.text
    assert "The approval wait must be between 15 and 120" in resp.text and s["voice_challenge_rounds"] == 3


def test_security_log(authed, mock_engine):
    def table(url):
        return authed.get(url).text.split('id="security-rows"')[1].split("</tbody>")[0]

    page = authed.get("/security").text
    assert 'href="/security"' in page and "Security log" in page and 'src="/static/security.js' in page
    events = table("/security")
    assert "Locked out" in events and "Security settings changed" in events and "***313" in events
    assert "turn on the porch light" in events
    only = table("/security?kind=lockout&person=Sam")
    assert "Locked out" in only and "porch light" not in only
    assert authed.get("/security?kind=<script>").status_code == 200  # an unknown kind is ignored
    state = mock_engine.state.mock
    for _ in range(60):
        state.security_event("pin_failed", "Alex", "house")
    first = authed.get("/security").text
    assert table("/security").count("Wrong PIN") == 50 and "Older events" in first
    older = first.split('href="/security?')[-1].split('"')[0].replace("&amp;", "&")
    assert table("/security?" + older).count("Wrong PIN") == 10
    assert "Newest" in authed.get("/security?" + older).text


def test_verified_by_on_calls(authed, mock_engine):
    call = next(c for c in mock_engine.state.mock.calls if c.get("verified_by"))
    assert "Voice + PIN + phone" in authed.get(f"/calls/{call['id']}").text
    assert "Voice + PIN + phone" in authed.get("/calls?q=" + call["caller"]).text


def test_versions_on_health(authed):
    page = authed.get("/health").text
    assert "<dt>Engine</dt><dd>0.12.1-mock</dd>" in page and "<dt>Dashboard</dt>" in page
    assert "made for engine 0.12.1" not in page


def old_engine():
    """An engine from before 0.12.1: no security log, no approval phones, the older voice summary."""
    engine = create_mock_app(token=TOKEN, seed=7, sim_interval=0)
    gone = ("/api/v1/security", "/api/v1/approval", "/lockout")
    engine.router.routes = [
        r for r in engine.router.routes if not any(g in getattr(r, "path", "") for g in gone)
    ]
    state = engine.state.mock
    for key in (
        "voice_two_factor",
        "voice_challenge_rounds",
        "voice_answer_start_within",
        "approval_notify",
        "approval_required",
        "approval_timeout",
        "message_alerts",
    ):
        del state.settings[key]
    real = next(r for r in engine.router.routes if getattr(r, "path", "") == "/api/v1/voice")
    engine.router.routes.remove(real)

    @engine.get("/api/v1/voice")
    async def voice():
        got = await real.endpoint()
        for p in got["people"]:
            for key in ("locks", "approve_on", "recent_checks"):
                p.pop(key)
        for key in ("two_factor", "rounds", "answer_start_within", "max_fails", "enrol_minutes"):
            got.pop(key, None)
        return got

    @engine.get("/api/v1/security")
    async def nope():
        return JSONResponse({"error": "not found"}, status_code=404)

    return engine


def test_an_older_engine_gets_a_short_note(make_client):
    engine = old_engine()
    engine.state.mock.version = "0.12.0"
    client = make_client(engine)
    assert login(client).status_code == 303
    voice = client.get("/voice")
    assert voice.status_code == 200 and "need engine 0.12.1 or later" in voice.text
    assert 'action="/voice/approval"' not in voice.text and "Rounds of words" not in voice.text
    assert "Unlock" not in voice.text
    assert "Locked for now" in voice.text  # the older single lock badge
    log = client.get("/security")
    assert log.status_code == 200 and "Update the engine to 0.12.1 or later" in log.text
    assert 'id="security-conn"' not in log.text  # no live feed, so no "Connecting…" that never connects
    assert "Wait for a phone approval" not in voice.text and 'name="approval_required"' not in voice.text
    resp = client.post(
        "/voice/settings",
        data={
            "csrf_token": page_csrf(client, "/voice"),
            "voice_threshold": "0.5",
            "voice_max_fails": "3",
            "voice_enrol_minutes": "3",
            "voice_enrol_dial": "900",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303  # no new keys are sent to an engine that would refuse them


def test_model_masks_and_checks():
    e = model.security_event({"kind": "pin_failed", "caller": "0400000000", "person": "Sam", "id": "7"})
    assert e["caller"] == "***000" and e["label"] == "Wrong PIN" and e["id"] == 7
    assert model.security_event({"kind": ""}) is None and model.security_events("x") == []
    assert [model.verified_by(v) for v in ("voice+pin+app", "pin", "app", "<b>", None)] == [
        "voice+pin+app",
        "pin",
        "",
        "",
        "",
    ]
    assert model.notify_service("notify.mobile_app_sams_phone") == "mobile_app_sams_phone"
    assert model.notify_service("Bad Name") == ""


# ---- sessions survive restarts ------------------------------------------------------------
def test_a_saved_secret_key_survives_a_restart(tmp_path):
    cfg = tmp_path / "dashboard.toml"
    cfg.write_text(
        f'[server]\ndata_dir = "{tmp_path}"\n[auth]\npassword_hash = "{hash_password("x" * 12)}"\n'
    )
    first, second = load_settings(cfg, env={}), load_settings(cfg, env={})
    assert first.secret_key == second.secret_key and len(first.secret_key) >= 32
    assert not first.secret_key_generated
    assert stat.S_IMODE(os.stat(tmp_path / "session.key").st_mode) == 0o600
    cookie, _ = SessionManager(first.secret_key, 3600, "h").issue("admin")
    assert SessionManager(second.secret_key, 3600, "h").load(cookie) is not None  # the "restarted" dashboard


def test_an_active_session_is_renewed():
    now = [1000.0]
    sessions = SessionManager("k" * 40, 3600, "h", clock=lambda: now[0])
    _cookie, session = sessions.issue("admin")
    assert not sessions.needs_renewal(session)
    now[0] += 2000  # past half of its hour
    assert sessions.needs_renewal(session)
    renewed = sessions.load(sessions.renew(session))
    assert renewed.sid == session.sid and renewed.csrf == session.csrf  # open pages keep working


def test_the_dashboard_renews_the_cookie_past_half_its_life(make_client, monkeypatch):
    client = make_client(session_hours=1)
    assert login(client).status_code == 303
    first = client.cookies.get(SESSION_COOKIE)
    assert "set-cookie" not in client.get("/live").headers  # young sessions are left alone
    import time

    sessions = client.app.state.sessions
    monkeypatch.setattr(sessions, "_clock", lambda: time.time() + 2400)  # 40 minutes into the hour
    resp = client.get("/live", follow_redirects=False)
    assert resp.status_code == 200 and SESSION_COOKIE in resp.headers.get("set-cookie", "")
    assert client.get("/live", follow_redirects=False).status_code == 200 and first


def test_an_engine_restart_never_signs_you_out(make_client):
    engine = create_mock_app(token=TOKEN, seed=7, sim_interval=0)
    client = make_client(engine)
    assert login(client).status_code == 303
    down = make_client(create_mock_app(token="a different token", seed=7, sim_interval=0))
    down.cookies.set(SESSION_COOKIE, client.cookies.get(SESSION_COOKIE))
    # The engine refusing the token (or being down) is an engine problem, not a sign-out.
    resp = down.get("/health", follow_redirects=False)
    assert resp.status_code == 200 and "Unreachable" in resp.text
    assert down.get("/api/status").status_code == 502  # the pill says offline; the page doesn't go to /login


def test_sweep_0_11_1_layout(authed):
    """0.11.1 visual sweep: the security log lines up with the call list, and the voice forms fit."""
    page = authed.get("/security").text
    assert 'class="filters filters--short card"' in page and 'class="filters__actions"' in page
    assert 'class="table table--events"' in page and '<td data-label="When" class="nowrap">' in page
    voice = authed.get("/voice").text
    assert 'class="contact-add contact-add--one"' in voice  # the phone picker's Save stays button-sized
    css = authed.get("/static/app.css").text
    assert "input:not([type])" in css  # inputs without a type are text fields and get the same look
    assert ".card--flush > .list__empty" in css and ".voice-pin { flex-basis: 100%; min-width: 0; }" in css


def test_security_detail_in_words(authed, mock_engine):
    """0.11.1: the detail doesn't repeat the badge in code form; setting names use the page's labels."""
    assert (
        model.security_detail("unlocked", "unlocked") == ""
        and model.security_detail("voice_failed", "verify") == ""
    )
    assert model.security_detail("unlocked", "voice, pin") == "Voice, PIN"
    assert model.security_detail("settings_changed", "approval_notify,voice_two_factor") == (
        "Approval phone, Needs voice AND PIN"
    )
    assert model.security_detail("house_control", "turn on the porch light") == "turn on the porch light"
    state = mock_engine.state.mock
    state.security_event("pin_fallback", "Sam", "pin_fallback")
    rows = authed.get("/security").text.split('id="security-rows"')[1].split(">", 1)[1].split("</tbody>")[0]
    assert "pin_fallback" not in rows and "approval_notify" not in rows and "verify" not in rows
    assert "Approval phone" in rows and "turn on the porch light" in rows


def test_recent_checks_fit_their_card(authed):
    """0.11.1: Recent checks has three columns so it fits its half-width card."""
    card = authed.get("/voice").text.split('id="checks-title"')[1].split("</section>")[0]
    assert card.count('<th scope="col"') == 3 and 'Voice · <span class="mono">0.33</span>' in card


def test_live_security_rows_match_the_page(authed):
    """0.11.1: a live row shows its time like the page (dashboard timezone), with no dash before the badge."""
    page = authed.get("/security").text
    assert 'data-tz="Australia/Melbourne"' in page
    js = authed.get("/static/security.js").text
    assert "toLocaleString" not in js and "rows.dataset.tz" in js and 'hourCycle: "h23"' in js
    assert 'what.textContent = ""' in js
