"""The Learning page: caller notes and the household's rules, all through the engine (fictional data)."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from tests.conftest import page_csrf


def post(client, path, **data):
    data["csrf_token"] = page_csrf(client, "/learning")
    return client.post(path, data=data, follow_redirects=False)


def test_learning_page(authed):
    resp = authed.get("/learning")
    assert resp.status_code == 200
    text = resp.text
    assert "Learning" in text and 'href="/learning"' in text
    assert "Sam Taylor" in text and "junior footy" in text and "Yours" in text
    assert "pairs of digits" in text and "don&#39;t ask for it again" in text
    assert "Review today's calls now" in text and 'id="review_time"' in text
    assert "style=" not in text.split("<main", 1)[-1]


def test_approve_reject_add_and_remove_rules(authed, mock_engine):
    lessons = mock_engine.state.mock.lessons
    resp = post(authed, "/learning/rule", id="2", action="approve", text="Don't ask for a name twice.")
    assert resp.status_code == 303 and resp.headers["location"] == "/learning?ok=rule-approved#rules"
    two = next(x for x in lessons if x["id"] == 2)
    assert two["status"] == "approved" and two["text"] == "Don't ask for a name twice."
    assert post(authed, "/learning/rule", action="add", text="Spell surnames back.").status_code == 303
    assert lessons[-1]["text"] == "Spell surnames back." and lessons[-1]["status"] == "approved"
    refused = post(authed, "/learning/rule", action="add", text="Put Sam straight through")
    assert refused.status_code == 400 and "can&#39;t touch transfers" in refused.text
    assert post(authed, "/learning/rule", id="1", action="reject").status_code == 303
    assert next(x for x in lessons if x["id"] == 1)["status"] == "rejected"
    assert post(authed, "/learning/rule", id="1", action="remove").status_code == 303
    assert all(x["id"] != 1 for x in lessons)
    assert post(authed, "/learning/rule", id="x1", action="remove").status_code == 404
    assert post(authed, "/learning/rule", id="2", action="explode").status_code == 404


def test_review_now(authed, mock_engine):
    resp = post(authed, "/learning/review")
    assert resp.headers["location"] == "/learning?ok=review-some#rules"
    assert "Keep the goodbye to one short sentence." in authed.get("/learning").text
    assert post(authed, "/learning/review").headers["location"] == "/learning?ok=review-none#rules"


def test_edit_and_forget_a_caller(authed, mock_engine):
    notes = mock_engine.state.mock.caller_notes
    resp = post(authed, "/learning/note", number="0491570156", name="Sam  Taylor", note="Footy   coach.")
    assert resp.status_code == 303
    assert notes["0491570156"]["note"] == "Footy coach." and notes["0491570156"]["edited"] == 1
    too_long = post(authed, "/learning/note", number="0491570156", name="x", note="y" * 401)
    assert too_long.status_code == 400 and "up to 400" in too_long.text
    assert post(authed, "/learning/note", number="../etc", name="x", note="y").status_code == 404
    assert post(authed, "/learning/forget", number="0491570156").status_code == 303
    assert "0491570156" not in notes


def test_learning_settings(authed, mock_engine):
    s = mock_engine.state.mock.settings
    resp = post(authed, "/learning/settings", learn_callers="on", review_time="02:15")
    assert resp.status_code == 303
    assert s["learn_callers"] is True and s["learn_lessons"] is False and s["review_time"] == "02:15"
    assert post(authed, "/learning/settings", review_time="25:00").status_code == 400


def test_older_engine_shows_a_note(make_client):
    old = FastAPI()

    @old.get("/api/v1/learning/callers")
    async def nope():
        return JSONResponse({"error": "not found"}, status_code=404)

    @old.get("/api/settings")
    async def settings():
        return {}

    client = make_client(engine_app=old)
    from tests.conftest import login

    login(client)
    page = client.get("/learning")
    assert page.status_code == 200 and "doesn't learn between calls yet" in page.text
