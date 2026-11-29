"""Fictional sample data for the mock engine.

Everything here is invented: "the Example household", first names only, and numbers from
the ACMA range reserved for fiction (0491 570 xxx).
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Australia/Melbourne")

HOUSEHOLD = {"Alex": "201", "Sam": "202", "Jordan": "203"}
OUTSIDE_CALLERS = [
    ("0491570006", "Riley"),
    ("0491570110", "Casey"),
    ("0491570156", "Morgan"),
    ("0491570157", "Taylor"),
    ("0491570158", "Bayside Plumbing"),
    ("0491570159", "Northside Dental"),
    ("0491570313", None),
    ("0491570737", "Quinn"),
]
INTERNAL_CALLERS = [("204", "Kitchen"), ("205", "Study"), ("206", "Garage")]
MESSAGES = [
    "The parcel is at the front desk, can you collect it before six?",
    "Just confirming the appointment on Thursday at 10:30.",
    "Please call back about the quote for the hot water service.",
    "Running about twenty minutes late for dinner tonight.",
    "Reminder that the bins go out tomorrow morning.",
    "Calling about the school working bee on Saturday.",
    "Your prescription is ready to pick up.",
    "Happy to help with the move this weekend, ring me back.",
]

# Worst-case data for visual tests (``--stress``): long names, a long unbroken word and
# a long message, so layouts can be checked for overflow and truncation.
STRESS_CALLERS = [
    ("0491570420", "Bayside Plumbing, Gas Fitting and Emergency Hot Water Services Pty Ltd"),
    ("0491570421", "Maximiliana Wolfeschlegelsteinhausenbergerdorff-Featherstonehaugh"),
]
STRESS_MESSAGES = [
    "Hi, it's Jordan's piano teacher. Lessons are moving from Tuesdays to Thursdays from next "
    "term, same time, and the studio has moved to the back entrance off the laneway because of "
    "the building works. Could you also let me know whether the exam on the fourteenth still "
    "suits, and bring the green theory book? Ring me back any time after four. Thanks so much!",
    "Pleasecallbackaboutreferencenumber0491570999ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 thanks.",
]


def enable_stress() -> None:
    """Add the worst-case callers and messages to the sample data (before ``generate``)."""
    for caller in STRESS_CALLERS:
        if caller not in OUTSIDE_CALLERS:
            OUTSIDE_CALLERS.extend([caller] * 3)
    for message in STRESS_MESSAGES:
        if message not in MESSAGES:
            MESSAGES.extend([message] * 3)


OUTCOMES = ["transfer"] * 8 + ["message"] * 6 + ["caller_hung_up"] * 3 + ["hangup"] * 2 + ["fallback"]


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def build_turns(rng: random.Random, mode: str, outcome: str, caller_name: str | None):
    """Return (turns, target, message_text)."""
    person = rng.choice(list(HOUSEHOLD))
    t = 0
    turns = []

    def add(role, text="", **extra):
        nonlocal t
        turn = {
            "t_ms": t,
            "role": role,
            "text": text,
            "stt_ms": None,
            "llm_ms": None,
            "first_words_ms": None,
            "tool": None,
            "args": None,
            "result": None,
        }
        turn.update(extra)
        turns.append(turn)
        t += rng.randint(900, 4200) if role in ("caller", "attendant") else rng.randint(60, 300)
        return turn

    def say(text, llm=True):
        return add(
            "attendant",
            text,
            llm_ms=rng.randint(380, 1400) if llm else None,
            first_words_ms=rng.randint(520, 1700) if llm else rng.randint(180, 420),
        )

    def hear(text):
        return add("caller", text, stt_ms=rng.randint(180, 650))

    add("system", "Answered on the outside line." if mode == "outside" else "Answered internal call.")
    if mode == "outside":
        say("Hello, you've reached the Example household. Calls may be recorded. How can I help?", llm=False)
    else:
        say("Hi, it's the attendant. Who would you like?", llm=False)

    target = None
    message = None
    if outcome == "transfer":
        hear(f"Hi, is {person} around?")
        say(f"Sure, putting you through to {person} now.")
        add(
            "tool",
            tool="transfer_call",
            args={"extension": HOUSEHOLD[person], "caller_name": caller_name or ""},
            result={"ok": True},
        )
        target = HOUSEHOLD[person]
    elif outcome == "message":
        hear(f"Can I leave a message for {person}?")
        say(f"Of course. {person} isn't available right now. What would you like me to pass on?")
        message = rng.choice(MESSAGES)
        hear(message)
        say("And the best number to call you back on?")
        hear("This one is fine, thanks.")
        add("tool", tool="take_message", args={"for_person": person, "message": message}, result={"ok": True})
        say(f"Thanks. I'll make sure {person} gets that. Goodbye.")
        target = person
    elif outcome == "caller_hung_up":
        hear("Oh, sorry, wrong number.")
        say("No worries at all. Have a good day.")
    elif outcome == "hangup":
        hear("Are you selling anything?")
        say("No, this is a private household. If you're calling about a sale, we're not interested. Goodbye.")
        add("tool", tool="end_call", args={"reason": "unsolicited"}, result={"ok": True})
    else:  # fallback
        hear("Mumble mumble, the thing about the…")
        say("Sorry, I didn't quite catch that. I'll ring the house phones for you.")
        add("tool", tool="end_call", args={"reason": "could not understand"}, result={"ok": True})
        target = None
    return turns, target, message


def target_fields(outcome: str | None, target: str | None) -> dict:
    """target is a name where known (as the real engine sends it); extension is the phone that rang."""
    if outcome == "transfer" and target:
        name = next((n for n, ext in HOUSEHOLD.items() if ext == target), "")
        return {"target": name or target, "target_name": name, "extension": target}
    return {"target": target or "", "target_name": target or "", "extension": ""}


def generate(seed: int = 7, days: int = 90, now: datetime | None = None):
    """Return (calls, messages) with calls newest first and full turns attached."""
    rng = random.Random(seed)
    now = (now or datetime.now(TZ)).astimezone(TZ)
    calls = []
    messages = []
    start_day = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    call_id = 1000
    message_id = 500
    for d in range(days):
        day = start_day + timedelta(days=d)
        weekend = day.weekday() >= 5
        n = rng.randint(1, 4) + (2 if weekend else 0) + (1 if d > days - 30 else 0)
        times = sorted(
            day + timedelta(hours=rng.randint(8, 20), minutes=rng.randint(0, 59), seconds=rng.randint(0, 59))
            for _ in range(n)
        )
        for started in times:
            if started > now - timedelta(minutes=5):
                continue
            mode = "outside" if rng.random() < 0.82 else "internal"
            if mode == "outside":
                caller, caller_name = rng.choice(OUTSIDE_CALLERS)
            else:
                caller, caller_name = rng.choice(INTERNAL_CALLERS)
            outcome = rng.choice(OUTCOMES)
            turns, target, message = build_turns(rng, mode, outcome, caller_name)
            duration = turns[-1]["t_ms"] / 1000 + rng.uniform(1.5, 6.0)
            ended = started + timedelta(seconds=duration)
            fw = [x["first_words_ms"] for x in turns if x["role"] == "attendant" and x["llm_ms"]]
            call_id += 1
            call = {
                # Asterisk UNIQUEIDs, like the real engine's call ids.
                "id": f"{int(started.timestamp())}.{call_id}",
                "started_at": _iso(started),
                "ended_at": _iso(ended),
                "caller": caller,
                "caller_name": caller_name,
                "mode": mode,
                "outcome": outcome,
                **target_fields(outcome, target),
                "status": "done",
                "allowlisted": caller in ("0491570156", "0491570157"),
                "flags": [],
                "duration_s": round(duration, 1),
                "first_words_ms_avg": round(sum(fw) / len(fw)) if fw else None,
                "recording": mode == "outside",
                "turns": turns,
            }
            calls.append(call)
            if message:
                message_id += 1
                person = target
                messages.append(
                    {
                        "id": message_id,
                        "call_id": call["id"],
                        "created_at": _iso(ended),
                        "for_person": person,
                        "caller_name": caller_name or "Unknown caller",
                        "callback_number": caller if mode == "outside" else None,
                        "message": message,
                        "status": "done",
                    }
                )
    for m in messages[-4:]:
        m["status"] = "new"
    calls.reverse()
    messages.reverse()
    return calls, messages
