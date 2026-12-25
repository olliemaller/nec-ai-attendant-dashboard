"""Normalise what the engine returns, so templates never trip over a missing or odd field.

Everything a caller says is attacker-controlled, and an older or newer engine may leave
fields out or add new ones. These helpers turn each record into a predictable shape:
strings are strings, numbers are numbers or ``None``, and unknown enum values fall back
to something safe. Jinja's autoescaping then takes care of the text itself.
"""

from __future__ import annotations

import json
import math
import re
import time
from typing import Any

from .formatting import parse_dt

OUTCOMES = ("transfer", "message", "hangup", "caller_hung_up", "fallback")
ROLES = ("caller", "attendant", "tool", "system")
MODES = ("outside", "internal")
# A call the engine still reports as live after this long is treated as unfinished: the engine
# was probably restarted mid-call and never closed it.
STALE_LIVE_S = 2 * 3600
MAX_TEXT = 20_000


# Bidi overrides and isolates can make text display in a misleading order ("\u202e" flips what
# follows), and other control characters have no business in a caller's words.
_UNSAFE_CHARS = re.compile(r"[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069\ufeff]")


def text(value: Any, limit: int = MAX_TEXT) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    return _UNSAFE_CHARS.sub("", str(value)[:limit])


def number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def integer(value: Any, default: int = 0) -> int:
    n = number(value)
    return default if n is None else int(n)


def _id(value: Any) -> str:
    return text(value, 64)


def call(raw: Any, now: float | None = None) -> dict[str, Any] | None:
    """A call summary (and its turns, if present). ``None`` if it has no usable id."""
    if not isinstance(raw, dict) or raw.get("id") in (None, ""):
        return None
    now = time.time() if now is None else now
    outcome = raw.get("outcome") if raw.get("outcome") in OUTCOMES else None
    started = parse_dt(raw.get("started_at"))
    ended_at = raw.get("ended_at") or None
    status = raw.get("status") if raw.get("status") in ("live", "done") else None
    live = ended_at is None and outcome is None and status != "done"
    if live and started is not None and now - started.timestamp() > STALE_LIVE_S:
        live = False
    extension = text(raw.get("extension"), 32)
    target = text(raw.get("target"), 200)
    target_name = text(raw.get("target_name"), 200)
    flags = raw.get("flags") if isinstance(raw.get("flags"), list) else []
    out = {
        "id": _id(raw["id"]),
        "started_at": raw.get("started_at") if started else None,
        "ended_at": ended_at if parse_dt(ended_at) else None,
        "caller": text(raw.get("caller"), 32),
        "caller_name": text(raw.get("caller_name"), 200).strip(),
        "mode": raw.get("mode") if raw.get("mode") in MODES else "outside",
        "outcome": outcome,
        "status": status,
        "in_progress": live,
        "unfinished": outcome is None and not live,
        # The engine sends target as a name where it knows one, extension as the phone that rang.
        "target": target_name or target,
        "extension": extension if extension and extension != (target_name or target) else "",
        "duration_s": number(raw.get("duration_s")),
        "first_words_ms_avg": number(raw.get("first_words_ms_avg")),
        "recording": raw.get("recording") is True,
        "allowlisted": raw.get("allowlisted") is True,
        "said": raw.get("said") is True,
        "flags": [text(f, 40) for f in flags[:10]],
        "verified_by": verified_by(raw.get("verified_by")),
    }
    if "turns" in raw:
        turns = raw.get("turns") if isinstance(raw.get("turns"), list) else []
        out["turns"] = [t for t in (turn(x) for x in turns) if t is not None]
    return out


VERIFIED_RE = re.compile(r"(voice|pin|voice\+pin)(\+app)?")


def verified_by(value: Any) -> str:
    """How a household caller was confirmed (engine 0.12.1+): voice, pin, voice+pin, each maybe +app."""
    return value if isinstance(value, str) and VERIFIED_RE.fullmatch(value) else ""


def calls(raw: Any, now: float | None = None) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    now = time.time() if now is None else now
    return [c for c in (call(x, now) for x in raw) if c is not None]


def _json_value(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def turn(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    role = raw.get("role") if raw.get("role") in ROLES else "system"
    args = _json_value(raw.get("args"))
    return {
        "t_ms": number(raw.get("t_ms")) or 0,
        "role": role,
        "text": text(raw.get("text")),
        "stt_ms": number(raw.get("stt_ms")),
        "llm_ms": number(raw.get("llm_ms")),
        "first_words_ms": number(raw.get("first_words_ms")),
        "tool": text(raw.get("tool"), 80) or None,
        "args": args
        if isinstance(args, dict)
        else ({"value": text(args)} if args not in (None, "") else None),
        "result": _json_value(raw.get("result")),
    }


def message(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or raw.get("id") in (None, ""):
        return None
    created = raw.get("created_at")
    return {
        "id": _id(raw["id"]),
        "call_id": _id(raw.get("call_id")) if raw.get("call_id") not in (None, "") else None,
        "created_at": created if parse_dt(created) else None,
        "for_person": text(raw.get("for_person"), 200).strip(),
        "caller_name": text(raw.get("caller_name"), 200).strip(),
        "caller_number": text(raw.get("caller_number"), 32),
        "callback_number": text(raw.get("callback_number"), 64).strip(),
        "message": text(raw.get("message")),
        "status": "done" if raw.get("status") == "done" else "new",
    }


def messages(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    return [m for m in (message(x) for x in raw) if m is not None]


def numbers(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [text(n, 32) for n in raw if isinstance(n, (str, int)) and not isinstance(n, bool)]


def stats(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    per_day = []
    for d in raw.get("per_day") if isinstance(raw.get("per_day"), list) else []:
        if not isinstance(d, dict) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d.get("date", ""))):
            continue
        per_day.append(
            {
                "date": str(d["date"]),
                "calls": max(0, integer(d.get("calls"))),
                "messages": max(0, integer(d.get("messages"))),
                "transfers": max(0, integer(d.get("transfers"))),
            }
        )
    return {
        "per_day": per_day,
        "avg_first_words_ms": number(raw.get("avg_first_words_ms")),
        "avg_stt_ms": number(raw.get("avg_stt_ms")),
        "avg_llm_ms": number(raw.get("avg_llm_ms")),
        "avg_tts_ms": number(raw.get("avg_tts_ms")),
    }


def status(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    models = raw.get("models") if isinstance(raw.get("models"), dict) else {}
    disk = raw.get("disk") if isinstance(raw.get("disk"), dict) else {}
    timings = raw.get("timings") if isinstance(raw.get("timings"), dict) else {}
    last = raw.get("last_call_at")
    return {
        "version": text(raw.get("version"), 40) or "unknown",
        "uptime_s": number(raw.get("uptime_s")),
        "answering_outside": raw.get("answering_outside") is True,
        "after_hours_now": raw.get("after_hours_now")
        if isinstance(raw.get("after_hours_now"), bool)
        else None,
        "active_calls": max(0, integer(raw.get("active_calls"))),
        "models": {k: text(models.get(k), 200) for k in ("stt", "llm", "tts")},
        "last_call_at": last if parse_dt(last) else None,
        # Optional extras a newer engine may send (see the dashboard README).
        "disk": {
            k: number(disk.get(k))
            for k in ("recordings_bytes", "recordings_count", "free_bytes", "total_bytes")
            if number(disk.get(k)) is not None
        },
        "timings": {
            k: number(timings.get(k))
            for k in ("stt_ms", "llm_ms", "tts_ms", "first_words_ms")
            if number(timings.get(k)) is not None
        },
        "restart_needed": [text(k, 40) for k in (raw.get("restart_needed") or []) if isinstance(k, str)][:10]
        if isinstance(raw.get("restart_needed"), list)
        else [],
        "updater": raw.get("updater") is True,
        "skills": _skills(raw.get("skills")),
    }


# What a call depends on, in the order a call meets it: the engine's key, name and what it does.
HEALTH_PARTS = (
    ("line", "Phone line", "The phone system can reach the attendant"),
    ("ava", "AVA", "Answers the call and runs the conversation"),
    ("speech", "Speech", "Hears the caller and speaks the reply"),
    ("llm", "Language model", "Decides what to say"),
    ("attendant", "Attendant", "Messages, voice check, PIN and do not disturb"),
    ("home_assistant", "Home Assistant", "House control and alerts to your phone"),
)


def health(raw: Any, status: dict[str, Any], api_ms: float) -> dict[str, Any]:
    """The call path for the Health page, from an engine that answered `status`."""
    sent = raw.get("parts") if isinstance(raw, dict) else None
    if not isinstance(sent, list):
        return {"title": "The parts a call depends on couldn't be checked", "parts": [], "down": 0}
    got = {p["key"]: p for p in sent if isinstance(p, dict) and isinstance(p.get("key"), str)}
    # AVA and the PBX ask the attendant through Skills for AVA: with those off, calls ring the house phones.
    got["attendant"] = {"ok": "ava" not in got or status["skills"] is not None, "ms": api_ms}
    parts = [
        {
            "key": key,
            "name": name,
            "does": does,
            "ok": got[key].get("ok") is True,
            "ms": number(got[key].get("ms")),
            "since": got[key].get("since") if parse_dt(got[key].get("since")) else None,
        }
        for key, name, does in HEALTH_PARTS
        if key in got
    ]
    down = {p["key"] for p in parts if not p["ok"]}
    if "line" in down:
        title = "Outside calls can't reach the attendant"
    elif down & {"ava", "speech", "llm", "attendant"}:
        title = "Outside calls ring the house phones"
    elif not status["answering_outside"]:
        title = "Answering is off: outside calls ring the house phones"
    elif {"line", "ava", "speech", "llm"} <= got.keys():
        title = "Outside calls are being answered"
    else:
        title = "What a call depends on"  # not everything is checked here, so don't promise anything
    return {"title": title, "parts": parts, "down": len(down)}


def _skills(raw: Any) -> dict[str, Any] | None:
    """Engine 0.7.0+: Skills for AVA (None when off or from an older engine)."""
    if not isinstance(raw, dict):
        return None
    voice = raw.get("voice_and_pin")
    return {
        "port": integer(raw.get("port")),
        "ava_calls_open": max(0, integer(raw.get("ava_calls_open"))),
        "voice_and_pin": voice if voice in ("off", "connected", "disconnected") else "unknown",
    }


def _text(value: Any, most: int) -> str:
    return " ".join(str(value or "").split())[:most]


def learning(callers: Any, lessons: Any) -> dict[str, Any]:
    """Caller notes and rules from the engine, made safe to show (see CONTRACT: /api/v1/learning)."""
    notes = []
    for c in callers if isinstance(callers, list) else []:
        if not isinstance(c, dict) or not re.fullmatch(r"\+?\d{6,15}", str(c.get("number", ""))):
            continue
        notes.append(
            {
                "number": str(c["number"]),
                "name": _text(c.get("name"), 60),
                "note": _text(c.get("note"), 400),
                "calls": c.get("calls") if isinstance(c.get("calls"), int) else 0,
                "last_seen": c.get("last_seen"),
                "edited": bool(c.get("edited")),
            }
        )
    groups: dict[str, list[dict[str, Any]]] = {"proposed": [], "approved": [], "rejected": []}
    for x in lessons if isinstance(lessons, list) else []:
        if not isinstance(x, dict) or not isinstance(x.get("id"), int) or x.get("status") not in groups:
            continue
        calls = [
            str(c) for c in x.get("calls") or [] if re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._-]{0,63}", str(c))
        ]
        groups[x["status"]].append(
            {
                "id": x["id"],
                "text": _text(x.get("text"), 200),
                "reason": _text(x.get("reason"), 300),
                "calls": calls[:10],
                "source": "household" if x.get("source") == "household" else "review",
                "created_at": x.get("created_at"),
            }
        )
    return {"notes": notes, **groups}


def settings(raw: Any) -> dict[str, Any]:
    return dict(raw) if isinstance(raw, dict) else {}


def local_date(value: Any, tz) -> str:
    dt = parse_dt(value)
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(tz).date().isoformat()


def local_hour(value: Any, tz) -> int | None:
    dt = parse_dt(value)
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(tz).hour


def updates(raw: Any) -> dict[str, Any]:
    """The engine's update check (see CONTRACT: /api/v1/updates), made safe to show.

    Also accepts a bare list of components and the older current/latest/update_available names.
    Release links are kept only if they are https. Model versions are commit hashes: shortened.
    """
    if isinstance(raw, list):
        raw = {"components": raw}
    raw = raw if isinstance(raw, dict) else {}
    items = raw.get("components")
    if not isinstance(items, list):
        items = []
    components = []
    for c in items[:20]:
        if not isinstance(c, dict):
            continue
        kind = "model" if c.get("kind") == "model" else "app"
        limit = 12 if kind == "model" else 40

        def version(*keys: str, c=c, limit=limit) -> str:
            for key in keys:
                if c.get(key) not in (None, ""):
                    return text(c.get(key), 80)[:limit]
            return ""

        current = version("installed", "current", "current_version")
        latest = version("latest", "latest_version")
        url = text(c.get("url") or c.get("release_url"), 300)
        if not re.fullmatch(r"https://[^\s\"'<>]+", url):
            url = ""
        flag = c.get("newer", c.get("update_available"))
        components.append(
            {
                "name": text(c.get("name") or c.get("component"), 80) or "component",
                "kind": kind,
                "source": text(c.get("source"), 120),
                "current": current,
                "latest": latest,
                "url": url,
                "update_available": flag
                if isinstance(flag, bool)
                else bool(latest and current and latest != current),
                "error": text(c.get("error"), 200),
            }
        )
    checked = raw.get("checked_at") or raw.get("last_checked")
    return {
        "checked_at": checked if parse_dt(checked) else None,
        "ok": raw.get("ok") if isinstance(raw.get("ok"), bool) else None,
        "any_newer": any(c["update_available"] for c in components) or raw.get("any_newer") is True,
        "components": components,
        "error": text(raw.get("error"), 200),
    }


ENROL_STATES = ("waiting", "in_call", "done", "failed", "expired")
CHECK_KINDS = ("voice", "pin", "enrol")
VOICE_PHONES = ("house", "outside")  # the main voiceprint, then one from the voice set-up line


def phones(p: dict[str, Any]) -> list[str]:
    """Which phones the voiceprints are from. Engines before 0.10.1 only say "enrolled": the house phone."""
    raw = p.get("phones")
    if not isinstance(raw, list):
        return ["house"] if p.get("enrolled") else []
    return [k for k in VOICE_PHONES if k in raw]


def voice(raw: Any) -> dict[str, Any]:
    """The engine's voice ID summary: who is enrolled, any enrolment in progress, recent checks."""
    raw = raw if isinstance(raw, dict) else {}
    people = []
    for p in raw.get("people") or []:
        if not isinstance(p, dict) or not text(p.get("person"), 60):
            continue
        people.append(
            {
                "person": text(p.get("person"), 60),
                "extension": text(p.get("extension"), 10),
                "enrolled": bool(p.get("enrolled")),
                "enrolled_at": text(p.get("enrolled_at"), 40),
                "samples": integer(p.get("samples")),
                "consistency": number(p.get("consistency")),
                "pass_mark": number(p.get("pass_mark")),
                "pin_set": bool(p.get("pin_set")),
                "locked": bool(p.get("locked")),
                "phones": phones(p),
                # Engine 0.12.1+: which check is locked, the phone that approves, the last 10 checks.
                "locks": {k: bool((p.get("locks") or {}).get(k)) for k in ("voice", "pin")}
                if isinstance(p.get("locks"), dict)
                else {"voice": bool(p.get("locked")), "pin": False},
                "approve_on": notify_service(p.get("approve_on")),
                "recent_checks": [c for c in map(check, p.get("recent_checks") or []) if c][:10],
            }
        )
    enrolment = None
    e = raw.get("enrolment")
    if isinstance(e, dict) and text(e.get("person"), 60):
        state = e.get("state") if e.get("state") in ENROL_STATES else "waiting"
        total = max(1, integer(e.get("total"), 6))
        enrolment = {
            "person": text(e.get("person"), 60),
            "extension": text(e.get("extension"), 10),
            "dial": text(e.get("dial"), 20) or "900",
            "code": text(e.get("code"), 6) if re.fullmatch(r"\d{4,6}", str(e.get("code") or "")) else "",
            "state": state,
            "done": min(max(integer(e.get("done")), 0), total),
            "total": total,
            "expires_at": text(e.get("expires_at"), 40),
        }
    checks = [c for c in map(check, raw.get("checks") or []) if c]
    two_factor = raw.get("two_factor")
    return {
        "model": text(raw.get("model"), 120),
        "model_ok": bool(raw.get("model_ok")),
        "model_error": text(raw.get("model_error"), 300),
        "threshold": number(raw.get("threshold")),
        "dial": text(raw.get("dial"), 20) or "900",
        "people": people,
        "enrolment": enrolment,
        "checks": checks,
        # Engine 0.12.1+ (None/[] before): the clone defences in force.
        "current": isinstance(two_factor, list),
        "rounds": integer(raw.get("rounds"), 1) if raw.get("rounds") is not None else None,
        "answer_start_within": number(raw.get("answer_start_within")),
        "two_factor": [a for a in TWO_FACTOR if isinstance(two_factor, list) and a in two_factor],
        "max_fails": integer(raw.get("max_fails"), 3),
        "enrol_minutes": number(raw.get("enrol_minutes")),
    }


TWO_FACTOR = ("house", "messages", "who_is_home")
NOTIFY_RE = re.compile(r"[a-z0-9_]{1,80}")


def notify_service(value: Any) -> str:
    value = value.removeprefix("notify.") if isinstance(value, str) else ""
    return value if NOTIFY_RE.fullmatch(value) else ""


def check(c: Any) -> dict[str, Any] | None:
    """One voice ID check: voice, PIN or set-up, with its round and how the call was verified (0.12.1+)."""
    if not isinstance(c, dict) or c.get("kind") not in CHECK_KINDS:
        return None
    rnd = integer(c.get("round"), 0)
    return {
        "time": text(c.get("time"), 40),
        "person": text(c.get("person"), 60),
        "kind": c["kind"],
        "score": number(c.get("score")),
        "passed": bool(c.get("passed")),
        "detail": text(c.get("detail"), 200),
        "call_id": text(c.get("call_id"), 64),
        "round": rnd if rnd > 0 else None,
        "verified_by": verified_by(c.get("verified_by")),
    }


SECURITY_KINDS = {
    "voice_failed": "Voice check failed",
    "pin_failed": "Wrong PIN",
    "lockout": "Locked out",
    "pin_fallback": "Passed by PIN",
    "house_control": "House control",
    "approval_denied": "Denied on phone",
    "approval_timeout": "Phone didn't answer",
    "unlocked": "Unlocked",
    "settings_changed": "Security settings changed",
}


# The words the security log uses for the engine's codes in an event's detail: which lock, and which
# security setting changed (the labels the Voice ID page gives them).
SECURITY_DETAIL_LABELS = {
    "voice": "Voice",
    "pin": "PIN",
    "voice_two_factor": "Needs voice AND PIN",
    "voice_challenge_rounds": "Rounds of words",
    "voice_answer_start_within": "Start answering within",
    "voice_threshold": "Match level",
    "voice_max_fails": "Failed checks before a lock",
    "approval_notify": "Approval phone",
    "approval_required": "Phone approval required",
    "approval_timeout": "Wait for a phone approval",
}
CODE_RE = re.compile(r"[a-z_]+(, ?[a-z_]+)*")


def security_detail(kind: str, action: str) -> str:
    """The detail worth showing: nothing when it only repeats the kind, codes as words, free text as is."""
    if action in (kind, "verify"):
        return ""
    if not CODE_RE.fullmatch(action):
        return action  # e.g. what a caller asked the house to do
    return ", ".join(SECURITY_DETAIL_LABELS.get(c, c.replace("_", " ")) for c in re.split(r", ?", action))


def security_event(e: Any) -> dict[str, Any] | None:
    """A security event from the log or the live feed. The caller is already masked by the engine; anything
    that still looks like a whole number is cut to its last 3 digits here too."""
    if not isinstance(e, dict) or not text(e.get("kind"), 40):
        return None
    caller = re.sub(r"\D", "", text(e.get("caller"), 32))
    return {
        "id": integer(e.get("id"), 0) or None,
        "time": text(e.get("time"), 40),
        "kind": text(e.get("kind"), 40),
        "label": SECURITY_KINDS.get(e.get("kind"), text(e.get("kind"), 40).replace("_", " ")),
        "person": text(e.get("person"), 60),
        "call_id": text(e.get("call_id"), 64),
        "caller": f"***{caller[-3:]}" if caller else "",
        "action": security_detail(text(e.get("kind"), 40), text(e.get("action"), 120)),
    }


def security_events(raw: Any) -> list[dict[str, Any]]:
    return [e for e in map(security_event, raw if isinstance(raw, list) else []) if e]


INSTALL_STATES = ("idle", "queued", "running", "done", "failed")


def install_status(raw: Any) -> dict[str, Any]:
    """The root updater's progress, as the engine reports it (GET /api/v1/updates/install)."""
    raw = raw if isinstance(raw, dict) else {}
    state = raw.get("state") if raw.get("state") in INSTALL_STATES else "idle"
    steps = [text(s, 200) for s in (raw.get("steps") or []) if isinstance(s, str)][-12:]
    return {
        "state": state,
        "component": text(raw.get("component"), 20)
        if raw.get("component") in ("engine", "dashboard")
        else "",
        "version": text(raw.get("version"), 20),
        "message": text(raw.get("message"), 300),
        "steps": steps,
        "rolled_back": raw.get("rolled_back") is True,
        "finished_at": number(raw.get("finished_at")),
    }


def homes(raw: Any) -> list[dict[str, Any]]:
    out = []
    for h in raw if isinstance(raw, list) else []:
        if not isinstance(h, dict) or not text(h.get("key"), 32):
            continue
        stages = [s for s in (h.get("announce_stages") or ["transfer", "message"]) if isinstance(s, str)]
        out.append(
            {
                "key": text(h.get("key"), 32),
                "name": text(h.get("name"), 60),
                "ha_url": text(h.get("ha_url"), 200),
                "agent_id": text(h.get("agent_id"), 100),
                "announce_script": text(h.get("announce_script"), 100),
                "announce_stages": stages,
                "token_set": h.get("token_set") is True,
            }
        )
    return out
