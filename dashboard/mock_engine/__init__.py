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
}
LIMITS = {"barge_rms": (0, 32767), "barge_echo_factor": (0.0, 10.0), "max_call_seconds": (30, 3600)}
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
)


class MockState:
    def __init__(self, seed: int = 7):
        self.started = time.monotonic()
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
        }
        self.updates: dict = {"checked_at": None, "ok": None, "any_newer": False, "components": []}
        # Voice ID (fictional household): Alex is set up with a PIN; Sam and Jordan aren't yet.
        now = datetime.now(TZ)
        self.voice_people = {"Alex": "101", "Sam": "102", "Jordan": "103"}
        self.voice = {
            "Alex": {
                "enrolled": True,
                "enrolled_at": (now - timedelta(days=12)).isoformat(timespec="seconds"),
                "samples": 6,
                "consistency": 0.82,
                "pin_set": True,
            },
        }
        self.enrolment: dict | None = None
        self.voice_checks = [
            {
                "time": (now - timedelta(hours=h)).isoformat(timespec="seconds"),
                "call_id": None,
                "person": "Alex",
                "kind": k,
                "score": sc,
                "passed": ok,
                "detail": d,
            }
            for h, k, sc, ok, d in (
                (3, "pin", None, True, "ok"),
                (3, "voice", 0.71, True, "ok"),
                (30, "voice", 0.31, False, "voice didn't match"),
                (290, "enrol", 0.82, True, "6 sentences"),
            )
        ]
        self.clients: set[WebSocket] = set()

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
            "version": "0.1.0-mock",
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
        }

    @app.get("/api/calls")
    async def calls(limit: int = Query(50, ge=1, le=500), before: str | None = None):
        rows = state.calls
        if before:
            index = next((i for i, c in enumerate(rows) if str(c["id"]) == before), None)
            rows = [] if index is None else rows[index + 1 :]
        return [summary(c) for c in rows[:limit]]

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
            elif kind == "time":
                if not isinstance(value, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
                    raise HTTPException(400, f"{key} must be a time such as 22:00")
            elif kind is bool:
                if not isinstance(value, bool):
                    raise HTTPException(400, f"{key} must be true or false")
            else:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise HTTPException(400, f"{key} must be a number")
                value = kind(value)
                low, high = LIMITS[key]
                if not low <= value <= high:
                    raise HTTPException(400, f"{key} must be between {low} and {high}")
            changes[key] = value
        state.settings.update(changes)
        return state.settings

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
                    "pin_set": bool(row.get("pin_set")),
                    "locked": False,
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
