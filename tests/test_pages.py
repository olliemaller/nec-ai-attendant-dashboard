"""Every page renders against the mock engine with the expected content."""

from __future__ import annotations

import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dashboard.mock_engine import create_mock_app
from dashboard.mock_engine.data import TZ


def test_live(authed):
    resp = authed.get("/live")
    assert resp.status_code == 200
    assert "Recent calls" in resp.text
    assert "Answering outside line" in resp.text
    assert 'src="/static/live.js' in resp.text
    assert 'aria-current="page"' in resp.text


def test_live_shows_call_in_progress(authed, mock_engine):
    state = mock_engine.state.mock
    started = datetime.now(TZ).isoformat(timespec="seconds")
    call = dict(
        state.calls[0],
        id="1764999999.9",
        started_at=started,
        ended_at=None,
        outcome=None,
        status="live",
        caller_name="Riley",
    )
    state.calls.insert(0, call)
    resp = authed.get("/live")
    assert "In progress" in resp.text
    assert 'data-call-id="1764999999.9"' in resp.text
    assert "Riley" in resp.text


def test_calls_list_and_filters(authed):
    resp = authed.get("/calls")
    assert resp.status_code == 200
    assert resp.text.count('class="row-link"') == 50  # one page
    assert "Older calls" in resp.text
    transfers = authed.get("/calls?outcome=transfer")
    assert "Message taken</span>" not in transfers.text
    assert "Transferred" in transfers.text
    internal = authed.get("/calls?mode=internal")
    assert "Outside line</td>" not in internal.text
    by_number = authed.get("/calls?q=0491 570 157")
    assert "Taylor" in by_number.text
    assert "Casey" not in by_number.text
    by_name = authed.get("/calls?q=casey")
    assert "0491 570 110" in by_name.text
    long_calls = authed.get("/calls?min_s=120")
    assert "No calls match these filters." in long_calls.text


def test_calls_pagination(authed, mock_engine):
    first = authed.get("/calls")
    older = re.search(r'href="(/calls\?before=[\d.]+)"', first.text).group(1)
    second = authed.get(older)
    assert second.status_code == 200
    assert "Newest" in second.text
    assert authed.get("/calls?before=../../x").status_code == 200  # ignored, not passed on


def test_call_detail(authed, mock_engine):
    call = next(c for c in mock_engine.state.mock.calls if c["outcome"] == "message" and c["recording"])
    resp = authed.get(f"/calls/{call['id']}")
    assert resp.status_code == 200
    text = resp.text
    assert "Transcript" in text
    assert 'class="chip"' in text and "take_message" in text  # tool chip
    assert "Answered in" in text and "Heard in" in text and "Whole reply" in text
    assert f'src="/calls/{call["id"]}/recording"' in text
    assert "Download WAV" in text
    assert "Message taken" in text
    assert "turn--caller" in text and "turn--attendant" in text


def test_call_detail_without_recording(authed, mock_engine):
    call = next(c for c in mock_engine.state.mock.calls if not c["recording"])
    resp = authed.get(f"/calls/{call['id']}")
    assert "This call was not recorded." in resp.text
    assert "<audio" not in resp.text


def test_messages(authed, mock_engine):
    resp = authed.get("/messages")
    assert resp.status_code == 200
    new = [m for m in mock_engine.state.mock.messages if m["status"] == "new"]
    assert resp.text.count('class="card message message--new"') == len(new)
    assert 'href="tel:' in resp.text
    assert "Mark done" in resp.text
    done = authed.get("/messages?status=done")
    assert "Mark as new" in done.text
    assert authed.get("/messages?status=bogus").status_code == 200


def test_mock_messages_do_not_pile_up():
    app = create_mock_app(sim_interval=0.001, turn_delay=0)
    with TestClient(app):
        deadline = time.monotonic() + 20
        while len(app.state.mock.messages) < 110 and time.monotonic() < deadline:
            time.sleep(0.05)
    stored = app.state.mock.messages
    assert len(stored) >= 110 and sum(1 for m in stored if m["status"] == "new") == 6


def test_lists(authed):
    resp = authed.get("/lists")
    assert resp.status_code == 200
    assert "Always put through" in resp.text and "Blocked" in resp.text
    assert "0491 570 313" in resp.text
    assert "Edit as text" in resp.text


def test_settings(authed):
    resp = authed.get("/settings")
    assert resp.status_code == 200
    assert 'id="answering_outside"' in resp.text and "checked" in resp.text
    assert 'value="bf_emma"' in resp.text
    assert 'id="after_hours_start"' in resp.text and 'value="22:00"' in resp.text
    assert 'value="900"' in resp.text
    assert "calls may be recorded" in resp.text


def test_stats(authed):
    resp = authed.get("/stats")
    assert resp.status_code == 200
    assert resp.text.count('<svg class="chart"') == 3
    assert "Calls per day" in resp.text
    assert "Show the numbers as a table" in resp.text
    week = authed.get("/stats?days=7")
    assert week.text.count('<tr><th scope="row">') == 7
    assert authed.get("/stats?days=abc").status_code == 200


def test_health(authed):
    resp = authed.get("/health")
    assert resp.status_code == 200
    assert "Reachable" in resp.text
    assert "faster-whisper" in resp.text and "qwen2.5" in resp.text and "kokoro" in resp.text


def test_health_call_path(authed, mock_engine):
    page = authed.get("/health").text
    assert "Outside calls are being answered" in page and "All working" in page
    names = ("Phone line", "AVA", "Speech", "Language model", "Attendant", "Home Assistant")
    where = [page.index(f"<strong>{n}</strong>") for n in names]
    assert where == sorted(where)
    mock_engine.state.mock.down["speech"] = "2026-12-25T16:12:00+11:00"
    page = authed.get("/health").text
    assert "Outside calls ring the house phones" in page and "1 part down" in page
    assert "Not answering since" in page


def test_health_titles():
    from dashboard import model

    on = {"answering_outside": True, "skills": {"port": 8097}}

    def path(status, **ok):
        parts = [{"key": k, "ok": v, "ms": 5 if v else None, "since": None} for k, v in ok.items()]
        return model.health({"parts": parts}, status, 4.0)

    def title(status, **ok):
        return path(status, **ok)["title"]

    up = {"line": True, "ava": True, "speech": True, "llm": True, "home_assistant": True}
    assert title(on, **up) == "Outside calls are being answered"
    assert title(on, **{**up, "home_assistant": False}) == "Outside calls are being answered"
    assert title(on, **{**up, "llm": False}) == "Outside calls ring the house phones"
    assert title(on, **{**up, "line": False, "llm": False}) == "Outside calls can't reach the attendant"
    off = {**on, "answering_outside": False}
    assert title(off, **up) == "Answering is off: outside calls ring the house phones"
    # Never promise what wasn't checked.
    assert title(on, home_assistant=True) == "What a call depends on"
    assert title(on, **{k: v for k, v in up.items() if k != "line"}) == "What a call depends on"
    # The API answers but AVA can't ask the attendant anything.
    skills_off = path({**on, "skills": None}, **up)
    assert (skills_off["title"], skills_off["down"]) == ("Outside calls ring the house phones", 1)
    # A malformed answer never breaks the page.
    odd = model.health({"parts": ["x", {"key": 5}, {"key": "ava", "ok": "yes", "since": "<b>"}]}, on, 4.0)
    assert [(p["key"], p["ok"], p["since"]) for p in odd["parts"]] == [
        ("ava", False, None),
        ("attendant", True, None),
    ]


@pytest.mark.parametrize(("status", "shown"), [(404, False), (500, True)])
def test_health_when_the_check_fails(authed, monkeypatch, status, shown):
    """An older engine (404) looks as before; any other failure says so."""
    from dashboard.engine import EngineClient, EngineError

    async def fail(self):
        raise EngineError("no", status)

    monkeypatch.setattr(EngineClient, "health", fail)
    page = authed.get("/health").text
    assert ("couldn't be checked" in page.replace("&#39;", "'")) is shown
    assert "All working" not in page and "Reachable" in page


def test_always_dark(authed):
    """One dark look: no theme switch, no light/system choice, and the old /theme route is gone."""
    page = authed.get("/live").text
    assert '<meta name="color-scheme" content="dark">' in page
    assert "data-theme" not in page and "/theme" not in page.replace("theme.css", "")
    assert authed.post("/theme", data={"theme": "light"}).status_code in (404, 405)
    css = authed.get("/static/theme.css").text
    assert "color-scheme: dark" in css and "prefers-reduced-motion" in css


def test_theme_contrast():
    """Every text and status pair in theme.css meets WCAG AA, like the brand tokens do."""
    import importlib.util

    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("cc", root / "brand" / "check_contrast.py")
    cc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cc)
    colours = cc.block((root / "dashboard" / "static" / "theme.css").read_text(), ":root {")
    low = [
        (fg, bg, round(cc.ratio(colours[fg], colours[bg]), 2))
        for fg, bg, need in cc.PAIRS
        if cc.ratio(colours[fg], colours[bg]) < need
    ]
    assert not low, low


def test_static_assets(client):
    for path in (
        "/static/app.css",
        "/static/theme.css",
        "/static/app.js",
        "/static/live.js",
        "/static/icons.svg",
        "/static/favicon.svg",
        "/static/favicon-32.png",
        "/static/apple-touch-icon.png",
        "/static/oliver-tokens.css",
        "/static/fonts/inter.woff2",
    ):
        assert client.get(path).status_code == 200, path


def test_brand_tokens_match_the_served_copy():
    """The dashboard serves a copy of brand/oliver-tokens.css; the two must not drift."""
    root = Path(__file__).resolve().parent.parent
    assert (root / "brand" / "oliver-tokens.css").read_bytes() == (
        root / "dashboard" / "static" / "oliver-tokens.css"
    ).read_bytes()
    assert (root / "brand" / "fonts" / "inter.woff2").read_bytes() == (
        root / "dashboard" / "static" / "fonts" / "inter.woff2"
    ).read_bytes()


def test_brand_contrast():
    root = Path(__file__).resolve().parent.parent
    result = subprocess.run(
        [sys.executable, str(root / "brand" / "check_contrast.py")], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout


def test_pages_load_the_brand_tokens_first(authed):
    text = authed.get("/live").text
    assert text.index("/static/oliver-tokens.css") < text.index("/static/app.css")


def test_login_page(client):
    resp = client.get("/login")
    assert resp.status_code == 200
    assert 'autocomplete="current-password"' in resp.text
    assert "Sign out" not in resp.text


def _current(html: str) -> dict[str, str]:
    """aria-current per main navigation link, by href."""
    nav = html.split('<nav class="nav" aria-label="Main">')[1].split("</nav>")[0]
    return dict(re.findall(r'<a href="([^"]+)" class="nav__link[^"]*" aria-current="(\w+)"', nav))


def test_navigation_marks_the_current_section(authed):
    from dashboard.app import SECTIONS, TAB_COUNT

    for i, (href, _label, _icon) in enumerate(SECTIONS):
        resp = authed.get(href)
        assert resp.status_code == 200, href
        expected = {href: "page"}
        if i >= TAB_COUNT:
            expected["/more"] = "true"  # the phone tab bar lights up More for these
        assert _current(resp.text) == expected, href
    # A page below a section still belongs to it.
    assert _current(authed.get("/settings/people").text) == {"/settings": "page", "/more": "true"}


def test_more_tab(authed):
    from dashboard.app import SECTIONS, TAB_COUNT

    resp = authed.get("/more")
    assert resp.status_code == 200
    assert _current(resp.text) == {"/more": "page"}
    body = resp.text.split('<main id="main"')[1]
    for href, label, _icon in SECTIONS[TAB_COUNT:]:
        assert f'href="{href}"' in body and label in body
    assert 'action="/logout"' in body


def test_more_needs_sign_in(client):
    assert client.get("/more", follow_redirects=False).status_code == 303


def test_static_caching(authed):
    html = authed.get("/live").text
    css = re.search(r'href="(/static/app\.css\?v=\w+)"', html).group(1)
    assert "immutable" in authed.get(css).headers["cache-control"]
    # Without the current version (an old page, or the font the stylesheet loads): a day, then ask again.
    assert authed.get("/static/app.css").headers["cache-control"] == "public, max-age=86400"
    assert authed.get("/static/app.css?v=old").headers["cache-control"] == "public, max-age=86400"
    assert authed.get("/live").headers["cache-control"] == "no-store"
