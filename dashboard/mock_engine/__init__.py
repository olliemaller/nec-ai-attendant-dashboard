"""A mock attendant engine implementing the CONTRACT HTTP API with fictional data.

Run it with ``python -m dashboard.mock_engine`` and point the dashboard at it.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import hmac
import random
import re
import time
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Annotated

from fastapi import Body, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response

from .audio import make_wav
from .data import INTERNAL_CALLERS, OUTCOMES, OUTSIDE_CALLERS, TZ, build_turns, generate, target_fields

SETTINGS_KEYS = {
    "answering_outside": bool,
    "voice": "voice",
    "barge_rms": int,
    "barge_echo_factor": float,
    "max_call_seconds": int,
    "record_calls": bool,
    "after_hours_enabled": bool,
    "after_hours_start": "time",
    "after_hours_end": "time",
    # engine 0.17+: "" is the same as on weekdays, or no summary
    "after_hours_weekend_start": "time0",
    "after_hours_weekend_end": "time0",
    "away": bool,
    "blocked_summary": "time0",
    "do_not_disturb": "people",  # engine 0.18+
    # newer engines (0.3+): editable from the dashboard
    "household": "text",
    "home_name": "text0",
    "directory": "directory",
    "operator_ext": "text0",
    "internal_requires_directory": bool,
    "greeting": "text",
    "after_hours_greeting": "text",
    "recording_notice": "text",
    "pronunciations": "map",
    "other_homes": "homes",
    "voice_threshold": float,
    "voice_max_fails": int,
    "voice_enrol_minutes": int,
    "voice_enrol_dial": "text",
    "llm_url": "text",
    "llm_model": "text",
    "llm_slot": int,
    "whisper_model": "text",
    "tts_speed": float,
    "retention_days": int,
    # engine 0.4+: learning between calls
    "learn_callers": bool,
    "learn_lessons": bool,
    "review_time": "time",
    # engine 0.12.1+: clone defences and phone approval
    "voice_two_factor": "two_factor",
    "voice_challenge_rounds": int,
    "voice_answer_start_within": float,
    "approval_notify": "approval",
    "approval_required": bool,
    "approval_timeout": int,
    # newer engines: whose phone gets an alert for messages left ("" is off)
    "message_alerts": "phone_person",
}
SECURITY_SETTINGS = (
    "voice_two_factor",
    "approval_notify",
    "approval_required",
    "approval_timeout",
    "voice_challenge_rounds",
    "voice_answer_start_within",
    "voice_threshold",
    "voice_max_fails",
)
SECURITY_KINDS = (
    "voice_failed",
    "pin_failed",
    "lockout",
    "pin_fallback",
    "house_control",
    "approval_denied",
    "approval_timeout",
    "unlocked",
    "settings_changed",
)
LIMITS = {
    "barge_rms": (0, 32767),
    "barge_echo_factor": (0.0, 10.0),
    "max_call_seconds": (30, 3600),
    "voice_threshold": (0.2, 0.95),
    "voice_max_fails": (1, 10),
    "voice_enrol_minutes": (1, 15),
    "llm_slot": (-1, 15),
    "tts_speed": (0.7, 1.3),
    "retention_days": (7, 3650),
    "voice_challenge_rounds": (1, 3),
    "voice_answer_start_within": (0.0, 5.0),
    "approval_timeout": (15, 120),
}
SUMMARY_KEYS = (
    "id",
    "started_at",
    "ended_at",
    "caller",
    "caller_name",
    "mode",
    "outcome",
    "target",
    "target_name",
    "extension",
    "status",
    "allowlisted",
    "flags",
    "duration_s",
    "first_words_ms_avg",
    "recording",
    "verified_by",
)


class MockState:
    def __init__(self, seed: int = 7):
        self.started = time.monotonic()
        self.version = "0.12.1-mock"
        self.rng = random.Random(seed + 1)
        self.calls, self.messages = generate(seed=seed)
        self.allow = ["0491570156", "0491570157"]
        self.block = ["0491570313"]
        self.settings = {
            "answering_outside": True,
            "voice": "bf_emma",
            "barge_rms": 900,
            "barge_echo_factor": 2.5,
            "max_call_seconds": 300,
            "record_calls": True,
            "after_hours_enabled": True,
            "after_hours_start": "22:00",
            "after_hours_end": "07:00",
            "after_hours_weekend_start": "23:00",
            "after_hours_weekend_end": "09:00",
            "away": False,
            "blocked_summary": "",
            "do_not_disturb": [],
            "household": "the Example household",
            "home_name": "Home",
            "directory": {
                "101": "the kitchen",
                "102": "the study",
                "103": "Alex",
                "104": "Sam",
                "106": "Jordan",
            },
            "operator_ext": "",
            "internal_requires_directory": True,
            "greeting": "Hi there, you've reached {household}. How can I help you today?",
            "after_hours_greeting": (
                "Hi there, you've reached {household}. It's after hours, so I can take a message."
            ),
            "recording_notice": "Calls may be recorded.",
            "pronunciations": {"Example": "ɪɡzˈæmpəl"},
            "other_homes": [
                {
                    "key": "beach_house",
                    "name": "the beach house",
                    "ha_url": "http://100.64.0.2",
                    "agent_id": "conversation.home_assistant",
                    "announce_script": "script.phone_attendant_announce",
                    "announce_stages": ["transfer", "message"],
                }
            ],
            "voice_threshold": 0.5,
            "voice_max_fails": 3,
            "voice_enrol_minutes": 3,
            "voice_enrol_dial": "900",
            "llm_url": "http://127.0.0.1:8081/v1",
            "llm_model": "qwen3-30b-a3b",
            "llm_slot": 0,
            "whisper_model": "large-v3-turbo",
            "tts_speed": 0.95,
            "retention_days": 90,
            "learn_callers": True,
            "learn_lessons": True,
            "review_time": "03:30",
            "voice_two_factor": ["house", "messages", "who_is_home"],
            "voice_challenge_rounds": 2,
            "voice_answer_start_within": 2.0,
            "approval_notify": {"Alex": "mobile_app_alexs_phone"},
            "approval_required": False,
            "approval_timeout": 45,
            "message_alerts": "",
        }
        # Fictional phones Home Assistant knows (notify.mobile_app_*).
        self.phones = ["mobile_app_alexs_phone", "mobile_app_sams_phone"]
        self.approval_result = "approved"
        self.started_whisper = "large-v3-turbo"
        self.home_tokens: set[str] = set()
        self.install: dict = {"state": "idle"}
        self.down: dict[str, str] = {}  # health part -> since when it isn't answering
        self.updates: dict = {"checked_at": None, "ok": None, "any_newer": False, "components": []}
        # Voice ID (fictional household): Alex is set up on the house phone and a mobile, with a PIN;
        # Sam on the house phone only; Jordan not yet.
        now = datetime.now(TZ)
        self.voice_people = {"Alex": "101", "Sam": "102", "Jordan": "103"}
        self.voice = {
            "Alex": {
                "enrolled": True,
                "enrolled_at": (now - timedelta(days=12)).isoformat(timespec="seconds"),
                "samples": 6,
                "consistency": 0.82,
                "pin_set": True,
                "phones": ["house", "outside"],
            },
            "Sam": {
                "enrolled": True,
                "enrolled_at": (now - timedelta(days=3)).isoformat(timespec="seconds"),
                "samples": 6,
                "consistency": 0.76,
            },
        }
        self.enrolment: dict | None = None
        self.locks: dict[str, set[str]] = {"Sam": {"voice"}}  # Sam failed too many voice checks this hour
        self.voice_checks = [
            {
                "time": (now - timedelta(hours=h)).isoformat(timespec="seconds"),
                "call_id": None,
                "person": who,
                "kind": k,
                "score": sc,
                "passed": ok,
                "detail": d,
                "round": rnd,
                "verified_by": vb,
            }
            for h, who, k, sc, ok, d, rnd, vb in (
                (1, "Sam", "voice", 0.33, False, "voice didn't match", 1, ""),
                (3, "Alex", "pin", None, True, "ok", None, "voice+pin+app"),
                (3, "Alex", "voice", 0.71, True, "ok", 2, "voice+pin+app"),
                (3, "Alex", "voice", 0.74, True, "ok", 1, "voice+pin+app"),
                (30, "Alex", "voice", 0.31, False, "voice didn't match", 1, ""),
                (290, "Alex", "enrol", 0.82, True, "6 sentences", None, ""),
            )
        ]
        sec = lambda h: (now - timedelta(hours=h)).isoformat(timespec="seconds")  # noqa: E731
        self.security = [
            {"id": i + 1, "time": sec(h), "kind": k, "person": who, "call_id": None, "caller": c, "action": a}
            for i, (h, k, who, c, a) in enumerate(
                (
                    (30, "voice_failed", "Alex", "***313", "verify"),
                    (6, "settings_changed", "", "", "approval_notify"),
                    (3, "house_control", "Alex", "***156", "turn on the porch light"),
                    (1.2, "voice_failed", "Sam", "***313", "verify"),
                    (1, "lockout", "Sam", "***313", "voice"),
                )
            )
        ]
        # Learning (fictional): two caller notes, one approved rule and one suggestion waiting.
        iso = lambda d: (now - timedelta(days=d)).isoformat(timespec="seconds")  # noqa: E731
        self.caller_notes = {
            "0491570156": {
                "number": "0491570156",
                "name": "Sam Taylor",
                "note": "Coaches the junior footy team and calls about training times.",
                "calls": 4,
                "first_seen": iso(40),
                "last_seen": iso(2),
                "edited": 0,
            },
            "0491570188": {
                "number": "0491570188",
                "name": "Jordan",
                "note": "Alex's cousin.",
                "calls": 1,
                "first_seen": iso(9),
                "last_seen": iso(9),
                "edited": 1,
            },
        }
        self.lessons = [
            {
                "id": 1,
                "text": "Read callback numbers back in pairs of digits.",
                "reason": "",
                "calls": [],
                "status": "approved",
                "source": "household",
                "created_at": iso(5),
                "decided_at": iso(5),
            },
            {
                "id": 2,
                "text": "If the caller already gave their name, don't ask for it again.",
                "reason": "The caller gave their name twice.",
                "calls": ["900101"],
                "status": "proposed",
                "source": "review",
                "created_at": iso(1),
                "decided_at": None,
            },
        ]
        self.clients: set[WebSocket] = set()
        # One outside call confirmed by voice, PIN and a tap on Alex's phone (engine 0.12.1+ records how).
        for c in self.calls:
            if c["mode"] == "outside" and c.get("allowlisted"):
                c["verified_by"] = "voice+pin+app"
                break

    def security_event(self, kind: str, person: str = "", action: str = "") -> dict:
        event = {
            "id": max((e["id"] for e in self.security), default=0) + 1,
            "time": datetime.now(TZ).isoformat(timespec="seconds"),
            "kind": kind,
            "person": person,
            "call_id": None,
            "caller": "",
            "action": action,
        }
        self.security.append(event)
        return event

    def next_call_id(self) -> str:
        self.call_seq = getattr(self, "call_seq", 900000) + 1
        return f"{int(time.time())}.{self.call_seq}"

    def next_message_id(self) -> int:
        return max((m["id"] for m in self.messages), default=500) + 1

    async def broadcast(self, kind: str, data: dict) -> None:
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_json({"type": kind, "data": data})
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


def summary(call: dict) -> dict:
    return {k: call.get(k) for k in SUMMARY_KEYS}


def create_mock_app(
    token: str = "mock-token",
    seed: int = 7,
    sim_interval: float = 30.0,
    turn_delay: float = 2.0,
) -> FastAPI:
    state = MockState(seed)
    background: set[asyncio.Task] = set()

    async def simulate_call() -> None:
        rng = state.rng
        mode = "outside" if rng.random() < 0.8 else "internal"
        caller, caller_name = rng.choice(OUTSIDE_CALLERS if mode == "outside" else INTERNAL_CALLERS)
        outcome = rng.choice(OUTCOMES)
        turns, target, message = build_turns(rng, mode, outcome, caller_name)
        started = datetime.now(TZ)
        call = {
            "id": state.next_call_id(),
            "started_at": started.isoformat(timespec="seconds"),
            "ended_at": None,
            "caller": caller,
            "caller_name": caller_name,
            "mode": mode,
            "outcome": None,
            "target": "",
            "target_name": "",
            "extension": "",
            "status": "live",
            "allowlisted": False,
            "flags": [],
            "duration_s": None,
            "first_words_ms_avg": None,
            "recording": mode == "outside" and state.settings["record_calls"],
            "turns": [],
        }
        state.calls.insert(0, call)
        del state.calls[1500:]
        await state.broadcast("call_started", summary(call))
        for turn in turns:
            await asyncio.sleep(turn_delay * (0.3 if turn["role"] in ("tool", "system") else 1))
            turn = {**turn, "t_ms": int((datetime.now(TZ) - started).total_seconds() * 1000)}
            call["turns"].append(turn)
            await state.broadcast("turn", {"call_id": call["id"], **turn})
        await asyncio.sleep(turn_delay * 0.5)
        ended = datetime.now(TZ)
        fw = [t["first_words_ms"] for t in turns if t["role"] == "attendant" and t["llm_ms"]]
        call.update(
            ended_at=ended.isoformat(timespec="seconds"),
            outcome=outcome,
            status="done",
            **target_fields(outcome, target),
            duration_s=round((ended - started).total_seconds(), 1),
            first_words_ms_avg=round(sum(fw) / len(fw)) if fw else None,
        )
        await state.broadcast("call_ended", summary(call))
        if message:
            msg = {
                "id": state.next_message_id(),
                "call_id": call["id"],
                "created_at": call["ended_at"],
                "for_person": call["target"],
                "caller_name": caller_name or "Unknown caller",
                "callback_number": caller if mode == "outside" else None,
                "message": message,
                "status": "new",
            }
            state.messages.insert(0, msg)
            for old in state.messages[6:]:
                old["status"] = "done"  # someone reads them, so a long-running demo doesn't pile them up
            await state.broadcast("message", msg)

    async def simulator() -> None:
        while True:
            await asyncio.sleep(sim_interval)
            if state.settings["answering_outside"] or state.rng.random() < 0.3:
                await simulate_call()

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        task = asyncio.create_task(simulator()) if sim_interval > 0 else None
        yield
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="Mock NEC AI attendant engine", lifespan=lifespan, docs_url=None, redoc_url=None)

    @app.exception_handler(HTTPException)
    async def _error(_request: Request, exc: HTTPException):
        # The real engine answers errors as {"error": "..."}.
        return JSONResponse({"error": str(exc.detail)}, status_code=exc.status_code)

    app.state.mock = state
    app.state.simulate_call = simulate_call

    def authorised(headers) -> bool:
        value = headers.get("authorization", "")
        return value.startswith("Bearer ") and hmac.compare_digest(value[7:], token)

    @app.middleware("http")
    async def auth(request: Request, call_next):
        if request.url.path.startswith("/api/") and not authorised(request.headers):
            return Response('{"error":"unauthorised"}', status_code=401, media_type="application/json")
        return await call_next(request)

    def find_call(call_id: str) -> dict:
        for call in state.calls:
            if str(call["id"]) == call_id:
                return call
        raise HTTPException(404, "no such call")

    @app.get("/api/status")
    async def status():
        active = sum(1 for c in state.calls[:5] if c.get("status") == "live")
        last = next((c["started_at"] for c in state.calls), None)
        return {
            "version": state.version,
            "uptime_s": int(time.monotonic() - state.started) + 86_400 * 3 + 3_600 * 5,
            "answering_outside": state.settings["answering_outside"],
            "active_calls": active,
            "models": {
                "stt": "faster-whisper small.en (int8)",
                "tts": f"kokoro {state.settings['voice']}",
                "llm": "qwen2.5:7b-instruct-q4_K_M",
            },
            "last_call_at": last,
            # Optional extras the dashboard shows when an engine sends them.
            "disk": {
                "recordings_count": sum(1 for c in state.calls if c.get("recording")),
                "recordings_bytes": 48_000 * 60 * sum(1 for c in state.calls if c.get("recording")),
                "free_bytes": 182_400_000_000,
                "total_bytes": 250_000_000_000,
            },
            "restart_needed": ["whisper_model"]
            if state.settings["whisper_model"] != state.started_whisper
            else [],
            "updater": True,
            "skills": {"port": 8097, "ava_calls_open": 0, "voice_and_pin": "connected"},
        }

    @app.get("/api/calls")
    async def calls(limit: int = Query(50, ge=1, le=500), before: str | None = None, said: str = ""):
        rows = state.calls
        if before:
            index = next((i for i, c in enumerate(rows) if str(c["id"]) == before), None)
            rows = [] if index is None else rows[index + 1 :]
        if not said:
            return [summary(c) for c in rows[:limit]]

        def spoken(c):
            return any(
                t["role"] in ("caller", "attendant") and said.lower() in t["text"].lower() for t in c["turns"]
            )

        return [{**summary(c), "said": spoken(c)} for c in rows[:limit]]

    @app.get("/api/calls/{call_id}")
    async def call(call_id: str):
        c = find_call(call_id)
        return {**summary(c), "turns": copy.deepcopy(c["turns"])}

    @lru_cache(maxsize=64)
    def wav_for(call_id: str, n_turns: int) -> bytes:
        c = find_call(str(call_id))
        return make_wav(c["turns"])

    @app.get("/api/calls/{call_id}/recording")
    async def recording(call_id: str):
        c = find_call(call_id)
        if not c.get("recording") or not c.get("ended_at"):
            raise HTTPException(404, "no recording")
        return Response(wav_for(c["id"], len(c["turns"])), media_type="audio/wav")

    @app.get("/api/messages")
    async def messages(status: str = Query("new", pattern="^(new|done|all)$")):
        if status == "all":
            return state.messages
        return [m for m in state.messages if m["status"] == status]

    @app.post("/api/messages/{message_id}")
    async def message_status(message_id: str, body: Annotated[dict, Body()]):
        if body.get("status") not in ("new", "done"):
            raise HTTPException(400, "status must be new or done")
        for m in state.messages:
            if str(m["id"]) == message_id:
                m["status"] = body["status"]
                return m
        raise HTTPException(404, "no such message")

    @app.get("/api/lists/{kind}")
    async def get_list(kind: str):
        if kind not in ("allow", "block"):
            raise HTTPException(404, "no such list")
        return getattr(state, kind)

    @app.put("/api/lists/{kind}")
    async def put_list(kind: str, body: Annotated[list, Body()]):
        if kind not in ("allow", "block"):
            raise HTTPException(404, "no such list")
        if not all(isinstance(n, str) for n in body):
            raise HTTPException(400, "list of strings expected")
        setattr(state, kind, list(body))
        return getattr(state, kind)

    @app.put("/api/contacts")
    async def put_contacts(body: Annotated[list, Body()]):
        state.contacts = list(body)
        return state.contacts

    @app.get("/api/settings")
    async def get_settings():
        return state.settings

    @app.put("/api/settings")
    async def put_settings(body: Annotated[dict, Body()]):
        # The same checks as the real engine's check_settings(); nothing is saved if one fails.
        changes = {}
        for key, value in body.items():
            kind = SETTINGS_KEYS.get(key)
            if kind is None:
                raise HTTPException(400, f"unknown setting {key!r}")
            if kind == "voice":
                if not isinstance(value, str) or not re.fullmatch(r"[a-z]{2}_[a-z0-9]{1,20}", value):
                    raise HTTPException(400, f"{key} must be a voice name such as af_heart")
            elif kind in ("time", "time0"):
                if not isinstance(value, str) or not (
                    re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value) or (value == "" and kind == "time0")
                ):
                    raise HTTPException(400, f"{key} must be a time such as 22:00")
            elif kind is bool:
                if not isinstance(value, bool):
                    raise HTTPException(400, f"{key} must be true or false")
            elif kind in ("text", "text0"):
                if not isinstance(value, str) or (kind == "text" and not value.strip()) or len(value) > 300:
                    raise HTTPException(400, f"{key} must be text")
            elif kind == "directory":
                if not isinstance(value, dict) or not all(
                    re.fullmatch(r"\d{2,6}", str(k)) and isinstance(v, str) and v for k, v in value.items()
                ):
                    raise HTTPException(400, "directory must map extensions to names")
            elif kind == "people":
                names = set(state.settings["directory"].values())
                if not isinstance(value, list) or not all(isinstance(p, str) and p in names for p in value):
                    raise HTTPException(400, f"{key} must be people in the directory")
            elif kind == "map":
                if not isinstance(value, dict):
                    raise HTTPException(400, f"{key} must be words and sounds")
            elif kind == "two_factor":
                if not isinstance(value, list) or not all(
                    v in ("house", "messages", "who_is_home") for v in value
                ):
                    raise HTTPException(400, f"{key} must be a list from: house, messages, who_is_home")
            elif kind == "approval":
                if not isinstance(value, dict) or not all(
                    isinstance(v, str) and re.fullmatch(r"(notify\.)?[a-z0-9_]{1,80}", v)
                    for v in value.values()
                ):
                    raise HTTPException(400, f"{key} must map people to notify services")
                if any(p not in state.voice_people for p in value):
                    raise HTTPException(400, "approval_notify: someone isn't a person in the directory")
                value = {p: v.removeprefix("notify.") for p, v in value.items()}
            elif kind == "phone_person":
                phones = {**state.settings, **body}["approval_notify"]
                if value != "" and value not in phones:
                    raise HTTPException(400, f"{key} must be someone with a phone in approval_notify")
            elif kind == "homes":
                if not isinstance(value, list) or not all(
                    isinstance(h, dict) and re.fullmatch(r"[a-z][a-z0-9_]{0,31}", str(h.get("key", "")))
                    for h in value
                ):
                    raise HTTPException(400, "other_homes must be a list of homes with a key")
                value = [{k: v for k, v in h.items() if k != "token"} for h in value]
            else:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise HTTPException(400, f"{key} must be a number")
                value = kind(value)
                low, high = LIMITS[key]
                if not low <= value <= high:
                    raise HTTPException(400, f"{key} must be between {low} and {high}")
            changes[key] = value
        changed = [k for k in SECURITY_SETTINGS if k in changes and state.settings.get(k) != changes[k]]
        state.settings.update(changes)
        if changed:
            await state.broadcast(
                "security", state.security_event("settings_changed", "", ", ".join(changed))
            )
        return state.settings

    # ---- other homes, restart, installing updates ----
    @app.get("/api/v1/homes")
    async def homes():
        return [{**h, "token_set": h["key"] in state.home_tokens} for h in state.settings["other_homes"]]

    @app.put("/api/v1/homes/{key}/token")
    async def home_token(key: str, body: Annotated[dict, Body()]):
        if key not in {h["key"] for h in state.settings["other_homes"]}:
            raise HTTPException(404, "no home with that key")
        token = body.get("token")
        if token is None:
            state.home_tokens.discard(key)
        elif not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._-]{20,1000}", token.strip()):
            raise HTTPException(400, "that doesn't look like a Home Assistant long-lived token")
        else:
            state.home_tokens.add(key)
        return await homes()

    @app.post("/api/v1/restart")
    async def restart():
        state.started_whisper = state.settings["whisper_model"]
        return {"ok": True, "restarting": True}

    @app.get("/api/v1/health")
    async def health():
        parts = (("line", 30), ("ava", 59), ("speech", 8), ("llm", 9), ("home_assistant", 16))
        return {
            "parts": [
                {"key": k, "ok": k not in state.down, "ms": ms, "since": state.down.get(k)} for k, ms in parts
            ]
        }

    @app.get("/api/v1/updates/install")
    async def install_status():
        inst = state.install
        if inst.get("state") in ("queued", "running"):
            # The mock install takes 12 seconds, one step every 3.
            steps = [
                "Downloading and checking its checksum",
                "Backing up the current version",
                "Checking the settings with the new version",
                "Installing and restarting",
                "Checking the new version answers",
            ]
            n = min(len(steps), int((time.monotonic() - inst["t0"]) / 3) + 1)
            inst.update(state="running", steps=steps[:n], message=steps[n - 1])
            if time.monotonic() - inst["t0"] > 15:
                inst.update(
                    state="done",
                    message=f"{inst['component']} {inst['version']} is installed and answering",
                    finished_at=time.time(),
                )
        return {k: v for k, v in inst.items() if k != "t0"}

    @app.post("/api/v1/updates/install")
    async def install(body: Annotated[dict, Body()]):
        if state.install.get("state") in ("queued", "running"):
            raise HTTPException(409, "an update is already being installed")
        comp, ver = str(body.get("component", "")), str(body.get("version", ""))
        if comp not in ("engine", "dashboard") or not re.fullmatch(r"\d+\.\d+\.\d+", ver):
            raise HTTPException(400, "component must be engine or dashboard, with a version like 1.2.3")
        state.install = {
            "state": "queued",
            "component": comp,
            "version": ver,
            "steps": [],
            "t0": time.monotonic(),
        }
        return {"state": "queued", "component": comp, "version": ver}

    # ---- voice ID ----
    def voice_summary() -> dict:
        e = state.enrolment
        if e and e["state"] in ("waiting", "in_call"):
            # The mock "call" arrives 5 s after the button press and reads a sentence every 3 s.
            elapsed = time.monotonic() - e["armed"]
            if elapsed > e["expires_in"]:
                e["state"] = "expired"
            elif elapsed > 5:
                e["state"] = "in_call"
                e["done"] = min(6, int((elapsed - 5) / 3))
                if e["done"] == 6:
                    e["state"] = "done"
                    state.voice.setdefault(e["person"], {}).update(
                        enrolled=True,
                        enrolled_at=datetime.now(TZ).isoformat(timespec="seconds"),
                        samples=6,
                        consistency=0.79,
                    )
        people = []
        for person, ext in state.voice_people.items():
            row = state.voice.get(person, {})
            people.append(
                {
                    "person": person,
                    "extension": ext,
                    "enrolled": bool(row.get("enrolled")),
                    "enrolled_at": row.get("enrolled_at"),
                    "samples": row.get("samples", 0),
                    "consistency": row.get("consistency"),
                    "pass_mark": round(max(0.5, min(row["consistency"] - 0.1, 0.7)), 3)
                    if row.get("enrolled") and row.get("consistency") is not None
                    else None,
                    "pin_set": bool(row.get("pin_set")),
                    "locked": bool(state.locks.get(person)),
                    "phones": row.get("phones", ["house"] if row.get("enrolled") else []),
                    "locks": {k: k in state.locks.get(person, set()) for k in ("voice", "pin")},
                    "approve_on": state.settings.get("approval_notify", {}).get(person),
                    "recent_checks": [c for c in state.voice_checks if c["person"] == person][:10],
                }
            )
        public = None if e is None else {k: v for k, v in e.items() if k not in ("armed", "expires_in")}
        return {
            "enabled": True,
            "model": "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx",
            "model_ok": True,
            "model_error": "",
            "threshold": 0.5,
            "dial": "#0 004 900 #",
            "people": people,
            "enrolment": public,
            "checks": state.voice_checks[:20],
            "max_fails": state.settings["voice_max_fails"],
            "enrol_minutes": state.settings["voice_enrol_minutes"],
            "rounds": state.settings.get("voice_challenge_rounds"),
            "answer_start_within": state.settings.get("voice_answer_start_within"),
            "two_factor": state.settings.get("voice_two_factor"),
        }

    def voice_person(name: str) -> str:
        if name not in state.voice_people:
            raise HTTPException(400, f"{name!r} isn't a person in the directory")
        return name

    @app.get("/api/v1/voice")
    async def get_voice():
        return voice_summary()

    @app.post("/api/v1/voice/enrol")
    async def voice_enrol(body: Annotated[dict, Body()]):
        person = voice_person(str(body.get("person", "")))
        state.enrolment = {
            "person": person,
            "extension": state.voice_people[person],
            "dial": "#0 004 900 #",
            "code": f"{state.rng.randrange(10000):04d}",
            "state": "waiting",
            "done": 0,
            "total": 6,
            "armed": time.monotonic(),
            "expires_in": 180,
            "expires_at": (datetime.now(TZ) + timedelta(minutes=3)).isoformat(timespec="seconds"),
        }
        return voice_summary()["enrolment"]

    @app.delete("/api/v1/voice/enrol")
    async def voice_cancel():
        state.enrolment = None
        return {"ok": True}

    @app.delete("/api/v1/voice/people/{person}")
    async def voice_forget(person: str):
        if person not in state.voice_people:
            raise HTTPException(404, "no such person")
        return {"ok": state.voice.pop(person, None) is not None}

    @app.put("/api/v1/voice/people/{person}/pin")
    async def voice_pin(person: str, body: Annotated[dict, Body()]):
        person = voice_person(person)
        pin = body.get("pin")
        if pin is not None and (not isinstance(pin, str) or not re.fullmatch(r"\d{4,6}", pin)):
            raise HTTPException(400, "a PIN is 4 to 6 digits")
        state.voice.setdefault(person, {})["pin_set"] = pin is not None
        return {"ok": True}

    @app.delete("/api/v1/voice/people/{person}/lockout")
    async def voice_unlock(person: str):
        if person not in state.voice_people:
            raise HTTPException(404, "no such person")
        state.locks.pop(person, None)
        await state.broadcast("security", state.security_event("unlocked", person, "voice, pin"))
        return {"ok": True}

    # ---- security log and phone approval (engine 0.12.1+) ----
    @app.get("/api/v1/security")
    async def security(
        limit: int = Query(50, ge=1, le=500), before: int | None = None, kind: str = "", person: str = ""
    ):
        if kind and kind not in SECURITY_KINDS:
            raise HTTPException(400, "unknown kind")
        rows = [
            e
            for e in reversed(state.security)
            if (before is None or e["id"] < before)
            and (not kind or e["kind"] == kind)
            and (not person or e["person"] == person)
        ]
        return rows[:limit]

    @app.get("/api/v1/approval/services")
    async def approval_services():
        return {"services": state.phones}

    @app.post("/api/v1/approval/test")
    async def approval_test(body: Annotated[dict, Body()]):
        person = voice_person(str(body.get("person", "")))
        if not state.settings["approval_notify"].get(person):
            raise HTTPException(400, f"{person} has no phone set for approval")
        return {"result": state.approval_result}

    # ---- test calls (engine 0.5+) ----
    test_scripts = {
        "transfer": {
            "title": "Ask for someone",
            "caller": "outside",
            "lines": ["Hi, could I please speak to {person}?", "It's Sam Lee."],
        },
        "message": {
            "title": "Leave a message",
            "caller": "outside",
            "lines": ["Hi, can I leave a message for {person}?", "It's Sam Lee, my number is 0491 570 156."],
        },
    }

    @app.get("/api/v1/test-call/scripts")
    async def test_call_scripts():
        return test_scripts

    @app.post("/api/v1/test-call")
    async def test_call(body: Annotated[dict, Body()]):
        state.test_calls = [*getattr(state, "test_calls", []), body]
        if getattr(state, "test_busy", False):  # tests set it to act out a live call
            raise HTTPException(409, "a call is in progress: try again when it has finished")
        lines = body.get("lines") or test_scripts.get(body.get("script", ""), {}).get("lines")
        if not lines or len(lines) > 8:
            raise HTTPException(400, "lines must be 1 to 8 caller lines of up to 200 characters")
        person = body.get("person") or "Alex"
        lines = [x.replace("{person}", person) for x in lines]
        replies = [
            {
                "caller": lines[0],
                "reply": "No worries. Can I grab your name first?",
                "path": "fast: asked name",
                "waited_ms": 560,
                "stt_ms": 40,
                "early_stt": True,
                "first_words_ms": 0,
                "first_audio_ms": 60,
                "caller_waited_ms": 620,
            },
        ]
        if len(lines) > 1:
            replies.append(
                {
                    "caller": lines[1],
                    "reply": f"Putting you through to {person} now.",
                    "path": "fast: put through",
                    "waited_ms": 540,
                    "stt_ms": 30,
                    "early_stt": True,
                    "first_words_ms": 0,
                    "first_audio_ms": 80,
                    "caller_waited_ms": 620,
                }
            )
        return {
            "caller": body.get("caller", "outside"),
            "extension": "",
            "after_hours": False,
            "seconds": 11.2,
            "lines": [{"said": x, "answered_after_ms": 700} for x in lines],
            "replies": replies,
            "outcome": {
                "action": "transfer" if len(lines) > 1 else "none",
                "target": "103",
                "name": person,
                "caller_name": "Sam Lee",
            },
            "flags": [],
            "transcript": [],
        }

    # ---- learning between calls ----
    banned = re.compile(r"\b(transfer|through|pin|password|alarm|unlock|security|ignore)\b", re.I)

    @app.get("/api/v1/learning/callers")
    async def learning_callers():
        return sorted(state.caller_notes.values(), key=lambda n: n["last_seen"], reverse=True)

    @app.put("/api/v1/learning/callers/{number}")
    async def learning_set_caller(number: str, body: Annotated[dict, Body()]):
        if not re.fullmatch(r"\+?\d{6,15}", number):
            raise HTTPException(400, "number must be a phone number")
        now = datetime.now(TZ).isoformat(timespec="seconds")
        old = state.caller_notes.get(number, {"calls": 0, "first_seen": now, "last_seen": now})
        state.caller_notes[number] = {
            **old,
            "number": number,
            "name": str(body.get("name", ""))[:60],
            "note": str(body.get("note", ""))[:400],
            "edited": 1,
        }
        return state.caller_notes[number]

    @app.delete("/api/v1/learning/callers/{number}")
    async def learning_forget(number: str):
        return {"ok": state.caller_notes.pop(number, None) is not None}

    @app.get("/api/v1/learning/lessons")
    async def learning_lessons():
        return sorted(state.lessons, key=lambda x: x["id"], reverse=True)

    def find_lesson(lesson_id: int) -> dict:
        for x in state.lessons:
            if x["id"] == lesson_id:
                return x
        raise HTTPException(404, "no such rule")

    @app.post("/api/v1/learning/lessons")
    async def learning_add(body: Annotated[dict, Body()]):
        text = str(body.get("text", "")).strip()
        if not text or len(text) > 200:
            raise HTTPException(400, "a rule must be 1 to 200 characters")
        if banned.search(text):
            raise HTTPException(
                400,
                "rules can't touch transfers, callers' permissions, security or the house; "
                "change those in the settings",
            )
        now = datetime.now(TZ).isoformat(timespec="seconds")
        lesson = {
            "id": max([x["id"] for x in state.lessons] + [0]) + 1,
            "text": text,
            "reason": "",
            "calls": [],
            "status": "approved",
            "source": "household",
            "created_at": now,
            "decided_at": now,
        }
        state.lessons.append(lesson)
        return lesson

    @app.put("/api/v1/learning/lessons/{lesson_id}")
    async def learning_decide(lesson_id: int, body: Annotated[dict, Body()]):
        lesson = find_lesson(lesson_id)
        if "text" in body:
            text = str(body["text"]).strip()
            if not text or len(text) > 200 or banned.search(text):
                raise HTTPException(
                    400, "rules can't touch transfers, callers' permissions, security or the house"
                )
            lesson["text"] = text
        if "status" in body:
            if body["status"] not in ("approved", "rejected", "proposed"):
                raise HTTPException(400, "status must be approved, rejected or proposed")
            lesson["status"] = body["status"]
            lesson["decided_at"] = datetime.now(TZ).isoformat(timespec="seconds")
        return lesson

    @app.delete("/api/v1/learning/lessons/{lesson_id}")
    async def learning_delete(lesson_id: int):
        state.lessons.remove(find_lesson(lesson_id))
        return {"ok": True}

    @app.post("/api/v1/learning/review")
    async def learning_review():
        """The mock's review always suggests the same fictional rule, once."""
        text = "Keep the goodbye to one short sentence."
        if any(x["text"] == text for x in state.lessons):
            return {"suggested": []}
        lesson = {
            "id": max([x["id"] for x in state.lessons] + [0]) + 1,
            "text": text,
            "reason": "A caller said goodbye twice while the attendant kept talking.",
            "calls": ["900102"],
            "status": "proposed",
            "source": "review",
            "created_at": datetime.now(TZ).isoformat(timespec="seconds"),
            "decided_at": None,
        }
        state.lessons.append(lesson)
        return {"suggested": [lesson]}

    @app.get("/api/v1/updates")
    async def get_updates():
        """The last update check. Like the real engine, it contacts nothing."""
        return state.updates

    @app.post("/api/v1/updates/check")
    async def check_updates(body: Annotated[dict | None, Body()] = None):
        """The mock never goes online: it pretends a check found these (fictional) versions."""
        version = (body or {}).get("dashboard_version")
        if version is not None and not re.fullmatch(r"\d+(\.\d+){1,3}", str(version)):
            raise HTTPException(400, "dashboard_version must be a version such as 1.2.3")
        state.updates = {
            "checked_at": datetime.now(TZ).isoformat(timespec="seconds"),
            "ok": True,
            "any_newer": True,
            "components": [
                {
                    "name": "engine",
                    "kind": "app",
                    "source": "github:olliemaller/nec-ai-attendant",
                    "installed": "0.1.0",
                    "latest": "0.2.0",
                    "newer": True,
                    "error": None,
                    "url": "https://github.com/olliemaller/nec-ai-attendant/releases",
                },
                {
                    "name": "dashboard",
                    "kind": "app",
                    "source": "github:olliemaller/nec-ai-attendant-dashboard",
                    "installed": version,
                    "latest": version or "0.2.0",
                    "newer": False,
                    "error": None,
                    "url": "https://github.com/olliemaller/nec-ai-attendant-dashboard/releases",
                },
                {
                    "name": "whisper",
                    "kind": "model",
                    "source": "huggingface:example/whisper-model",
                    "installed": "3f1c9a2b7d4e5f60718293a4b5c6d7e8f9a0b1c2",
                    "latest": "3f1c9a2b7d4e5f60718293a4b5c6d7e8f9a0b1c2",
                    "newer": False,
                    "error": None,
                    "url": "https://huggingface.co/example/whisper-model",
                },
            ],
        }
        return state.updates

    @app.get("/api/stats")
    async def stats(days: int = Query(30, ge=1, le=365)):
        today = datetime.now(TZ).date()
        first = today - timedelta(days=days - 1)
        per_day = {
            (first + timedelta(days=i)).isoformat(): {"calls": 0, "messages": 0, "transfers": 0}
            for i in range(days)
        }
        fw, stt, llm = [], [], []
        for c in state.calls:
            d = c["started_at"][:10]
            if d not in per_day:
                continue
            per_day[d]["calls"] += 1
            if c.get("outcome") == "transfer":
                per_day[d]["transfers"] += 1
            for t in c["turns"]:
                if t.get("first_words_ms") and t.get("llm_ms"):
                    fw.append(t["first_words_ms"])
                if t.get("stt_ms"):
                    stt.append(t["stt_ms"])
                if t.get("llm_ms"):
                    llm.append(t["llm_ms"])
        for m in state.messages:
            d = m["created_at"][:10]
            if d in per_day:
                per_day[d]["messages"] += 1

        def avg(xs):
            return round(sum(xs) / len(xs)) if xs else None

        return {
            "per_day": [{"date": d, **v} for d, v in per_day.items()],
            "avg_first_words_ms": avg(fw),
            "avg_stt_ms": avg(stt),
            "avg_llm_ms": avg(llm),
        }

    @app.post("/mock/simulate")
    async def mock_simulate(request: Request):
        """Mock-only helper: start a simulated call now (needs the token)."""
        if not authorised(request.headers):
            raise HTTPException(401, "unauthorised")
        task = asyncio.create_task(simulate_call())
        background.add(task)
        task.add_done_callback(background.discard)
        return {"ok": True}

    @app.websocket("/api/events")
    async def events(ws: WebSocket):
        if not authorised(ws.headers):
            await ws.close(code=4401)
            return
        await ws.accept()
        state.clients.add(ws)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            state.clients.discard(ws)

    return app
