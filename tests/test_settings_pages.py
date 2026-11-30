"""The settings pages added in 0.5.0, restarting the engine and installing updates."""

from __future__ import annotations

from tests.conftest import page_csrf


def people_form(client, **overrides):
    data = {
        "csrf_token": page_csrf(client, "/settings/people"),
        "household": "the Example household",
        "home_name": "Home",
        "internal_requires_directory": "on",
        "greeting": "Hi there, you've reached {household}. How can I help you today?",
        "after_hours_greeting": "Hi there, it's after hours, so I can take a message.",
        "recording_notice": "Calls may be recorded.",
        "ext_0": "101",
        "name_0": "the kitchen",
        "ext_1": "103",
        "name_1": "Alex",
        "operator_ext": "",
        "word_0": "Example",
        "sounds_0": "ɪɡzˈæmpəl",
    }
    data.update(overrides)
    return client.post("/settings/people", data=data, follow_redirects=False)


def test_settings_tabs_on_every_page(authed):
    for path in ("/settings", "/settings/people", "/settings/homes", "/settings/ai"):
        text = authed.get(path).text
        assert 'href="/settings/people"' in text and 'href="/settings/ai"' in text, path
        assert 'aria-current="page"' in text, path


def test_people_saved(authed, mock_engine):
    resp = people_form(authed, ext_2="110", name_2="the garage", operator_ext="103")
    assert resp.status_code == 303 and resp.headers["location"] == "/settings/people?ok=saved"
    s = mock_engine.state.mock.settings
    assert s["directory"] == {"101": "the kitchen", "103": "Alex", "110": "the garage"}
    assert s["operator_ext"] == "103"
    assert s["after_hours_greeting"] == "Hi there, it's after hours, so I can take a message."


def test_people_remove_row(authed, mock_engine):
    resp = people_form(authed, remove_ext_1="on")
    assert resp.status_code == 303
    assert mock_engine.state.mock.settings["directory"] == {"101": "the kitchen"}


def test_people_errors_do_not_reach_engine(authed, mock_engine):
    before = dict(mock_engine.state.mock.settings)
    cases = [
        ({"ext_2": "1", "name_2": "Bad"}, "must be 2 to 6 digits"),
        ({"ext_2": "101", "name_2": "Again"}, "listed twice"),
        ({"operator_ext": "999"}, "Pick an extension"),
        ({"household": ""}, "can&#39;t be empty"),
        ({"greeting": "x" * 301}, "under 300 characters"),
        ({"word_1": "two words", "sounds_1": "tu"}, "needs a single word"),
    ]
    for overrides, message in cases:
        resp = people_form(authed, **overrides)
        assert resp.status_code == 400, overrides
        assert message in resp.text, (overrides, message)
    assert mock_engine.state.mock.settings == before


def test_ai_saved_and_restart_banner(authed, mock_engine):
    data = {
        "csrf_token": page_csrf(authed, "/settings/ai"),
        "llm_url": "http://127.0.0.1:8082/v1",
        "llm_model": "qwen3-30b-a3b",
        "llm_slot": "1",
        "whisper_model": "medium.en",
        "tts_speed": "1.05",
        "retention_days": "180",
    }
    resp = authed.post("/settings/ai", data=data, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/settings/ai?ok=saved"
    s = mock_engine.state.mock.settings
    assert (s["llm_url"], s["llm_slot"], s["whisper_model"], s["tts_speed"], s["retention_days"]) == (
        "http://127.0.0.1:8082/v1",
        1,
        "medium.en",
        1.05,
        180,
    )
    page = authed.get("/settings/ai").text
    assert "restart-banner" in page and 'action="/engine/restart"' in page


def test_ai_errors(authed, mock_engine):
    before = dict(mock_engine.state.mock.settings)
    data = {
        "csrf_token": page_csrf(authed, "/settings/ai"),
        "llm_url": "ftp://nope",
        "llm_model": "m",
        "llm_slot": "99",
        "whisper_model": "tiny",
        "tts_speed": "fast",
        "retention_days": "1",
    }
    resp = authed.post("/settings/ai", data=data, follow_redirects=False)
    assert resp.status_code == 400
    for message in ("Enter an address", "between -1 and 15", "Pick a speech-to-text", "Speaking speed"):
        assert message in resp.text
    assert mock_engine.state.mock.settings == before


def home_form(client, **overrides):
    data = {
        "csrf_token": page_csrf(client, "/settings/homes"),
        "action": "add",
        "key": "farm",
        "name": "the farm",
        "ha_url": "http://100.64.0.3",
        "agent_id": "",
        "announce_script": "script.phone_attendant_announce",
        "stage_message": "on",
    }
    data.update(overrides)
    return client.post("/settings/homes", data=data, follow_redirects=False)


def test_homes_add_edit_remove(authed, mock_engine):
    resp = home_form(authed)
    assert resp.status_code == 303 and resp.headers["location"] == "/settings/homes?ok=home-saved"
    homes = {h["key"]: h for h in mock_engine.state.mock.settings["other_homes"]}
    assert homes["farm"]["agent_id"] == "conversation.home_assistant"
    assert homes["farm"]["announce_stages"] == ["message"]
    assert "beach_house" in homes  # the other home is kept

    resp = home_form(authed, action="edit", name="the old farm", announce_script="")
    assert resp.status_code == 303
    farm = next(h for h in mock_engine.state.mock.settings["other_homes"] if h["key"] == "farm")
    assert farm["name"] == "the old farm" and "announce_script" not in farm

    resp = home_form(authed, action="remove")
    assert resp.status_code == 303 and resp.headers["location"] == "/settings/homes?ok=home-removed"
    assert [h["key"] for h in mock_engine.state.mock.settings["other_homes"]] == ["beach_house"]


def test_homes_errors(authed, mock_engine):
    before = list(mock_engine.state.mock.settings["other_homes"])
    for overrides, message in (
        ({"key": "Farm House"}, "lower-case letters"),
        ({"key": "beach_house"}, "already a home"),
        ({"name": ""}, "Give the home a name"),
        ({"ha_url": "farm"}, "Home Assistant address"),
        ({"announce_script": "automation.x"}, "A script such as"),
    ):
        resp = home_form(authed, **overrides)
        assert resp.status_code == 400 and message in resp.text, (overrides, message)
    assert mock_engine.state.mock.settings["other_homes"] == before


def test_home_token_set_and_removed(authed, mock_engine):
    token = page_csrf(authed, "/settings/homes")
    resp = authed.post(
        "/settings/homes/token",
        data={"csrf_token": token, "key": "beach_house", "token": "abc.DEF-123_" * 4},
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"] == "/settings/homes?ok=token-saved"
    assert "beach_house" in mock_engine.state.mock.home_tokens
    page = authed.get("/settings/homes").text
    assert "abc.DEF-123_" not in page  # a saved token is never shown again

    resp = authed.post(
        "/settings/homes/token",
        data={"csrf_token": token, "key": "beach_house", "action": "remove"},
        follow_redirects=False,
    )
    assert resp.status_code == 303 and "beach_house" not in mock_engine.state.mock.home_tokens


def test_home_token_refused(authed, mock_engine):
    resp = authed.post(
        "/settings/homes/token",
        data={"csrf_token": page_csrf(authed, "/settings/homes"), "key": "beach_house", "token": "short"},
        follow_redirects=False,
    )
    assert resp.status_code == 400 and "long-lived token" in resp.text
    assert not mock_engine.state.mock.home_tokens


def test_voice_security_settings(authed, mock_engine):
    data = {
        "csrf_token": page_csrf(authed, "/voice"),
        "voice_threshold": "0.6",
        "voice_max_fails": "2",
        "voice_enrol_minutes": "5",
        "voice_enrol_dial": "#0 004 900 #",
    }
    resp = authed.post("/voice/settings", data=data, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/voice?ok=saved#security"
    s = mock_engine.state.mock.settings
    assert (s["voice_threshold"], s["voice_max_fails"], s["voice_enrol_dial"]) == (0.6, 2, "#0 004 900 #")

    data.update(voice_threshold="2", voice_enrol_dial="nine hundred")
    data["csrf_token"] = page_csrf(authed, "/voice")
    resp = authed.post("/voice/settings", data=data, follow_redirects=False)
    assert resp.status_code == 400 and "match level" in resp.text and "digits, * and #" in resp.text
    assert mock_engine.state.mock.settings["voice_threshold"] == 0.6


def test_restart(authed):
    resp = authed.post(
        "/engine/restart",
        data={"csrf_token": page_csrf(authed, "/health"), "back": "/settings/ai"},
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"].startswith("/settings/ai?ok=restarting")


def test_restart_back_must_be_local(authed):
    resp = authed.post(
        "/engine/restart",
        data={"csrf_token": page_csrf(authed, "/health"), "back": "https://evil.example/"},
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"].startswith("/health")


def test_install_needs_an_offered_update(authed, mock_engine):
    token = page_csrf(authed, "/health")
    resp = authed.post(
        "/updates/install",
        data={"csrf_token": token, "component": "engine", "version": "0.2.0"},
        follow_redirects=False,
    )
    assert resp.status_code == 303 and "update_error" in resp.headers["location"]
    assert mock_engine.state.mock.install["state"] == "idle"


def test_install_flow(authed, mock_engine):
    token = page_csrf(authed, "/health")
    authed.post("/updates/check", data={"csrf_token": token}, follow_redirects=False)
    page = authed.get("/health").text
    assert 'action="/updates/install"' in page and "install.js" in page
    resp = authed.post(
        "/updates/install",
        data={"csrf_token": token, "component": "engine", "version": "0.2.0"},
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"] == "/health?ok=install-started#install"
    assert mock_engine.state.mock.install["state"] in ("queued", "running")
    status = authed.get("/updates/install-status").json()
    assert status["state"] in ("queued", "running") and status["component"] == "engine"

    resp = authed.post(
        "/updates/install",
        data={"csrf_token": token, "component": "engine", "version": "0.2.0"},
        follow_redirects=False,
    )
    assert resp.status_code == 303 and "already" in resp.headers["location"]


def test_install_status_needs_login(client):
    assert client.get("/updates/install-status", follow_redirects=False).status_code in (303, 401)
