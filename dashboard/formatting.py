"""Jinja filters for dates, durations, latencies and Australian phone numbers."""

from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

OUTCOME_LABELS = {
    "transfer": "Transferred",
    "message": "Message taken",
    "hangup": "Ended by attendant",
    "caller_hung_up": "Caller hung up",
    "fallback": "Fallback",
}
OUTCOME_TONES = {
    "transfer": "good",
    "message": "info",
    "hangup": "neutral",
    "caller_hung_up": "neutral",
    "fallback": "warn",
}
MODE_LABELS = {"outside": "Outside line", "internal": "Internal"}


def parse_dt(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def make_filters(tz: ZoneInfo) -> dict:
    def local(value) -> datetime | None:
        dt = parse_dt(value)
        if dt is None:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        return dt.astimezone(tz)

    def datetime_filter(value, fmt: str = "%a %-d %b, %H:%M") -> str:
        dt = local(value)
        return dt.strftime(fmt) if dt else "—"

    def iso_filter(value) -> str:
        dt = local(value)
        return dt.isoformat() if dt else ""

    def time_filter(value) -> str:
        dt = local(value)
        return dt.strftime("%H:%M:%S") if dt else "—"

    return {
        "datetime": datetime_filter,
        "isotime": iso_filter,
        "clock": time_filter,
        "duration": duration,
        "ms": milliseconds,
        "phone": phone,
        "outcome_label": lambda v: OUTCOME_LABELS.get(v or "", (v or "—").replace("_", " ")),
        "outcome_tone": lambda v: OUTCOME_TONES.get(v or "", "neutral"),
        "mode_label": lambda v: MODE_LABELS.get(v or "", v or "—"),
        "offset": offset,
        "tel": tel,
        "number": number_filter,
        "filesize": filesize,
        "voice_label": voice_label,
    }


def duration(seconds) -> str:
    if seconds is None or seconds == "":
        return "—"
    try:
        total = round(float(seconds))
    except (TypeError, ValueError):
        return "—"
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def milliseconds(value) -> str:
    if value is None or value == "":
        return "—"
    try:
        ms = float(value)
    except (TypeError, ValueError):
        return "—"
    if ms >= 1000:
        return f"{ms / 1000:.1f} s"
    return f"{ms:.0f} ms"


def offset(value) -> str:
    """Turn offset from call start, e.g. ``+1:05``."""
    try:
        total = int(float(value) / 1000)
    except (TypeError, ValueError):
        return ""
    return f"+{total // 60}:{total % 60:02d}"


_DIGITS = re.compile(r"\D")


def phone(value) -> str:
    """Format an Australian number for display: 0491 570 110, 03 9xxx xxxx, 1300 xxx xxx."""
    if not value:
        return "Unknown"
    raw = str(value).strip()
    digits = _DIGITS.sub("", raw)
    if raw.startswith("+61") and len(digits) == 11:
        digits = "0" + digits[2:]
    if len(digits) == 10 and digits.startswith("04"):
        return f"{digits[:4]} {digits[4:7]} {digits[7:]}"
    if len(digits) == 10 and digits.startswith(("13", "18")):
        return f"{digits[:4]} {digits[4:7]} {digits[7:]}"
    if len(digits) == 10 and digits.startswith("0"):
        return f"{digits[:2]} {digits[2:6]} {digits[6:]}"
    return raw


def normalise_number(value: str) -> str | None:
    """Normalise user input for the allow/block lists. Returns ``None`` if invalid."""
    raw = value.strip()
    if not raw:
        return None
    plus = raw.startswith("+")
    digits = _DIGITS.sub("", raw)
    if not re.fullmatch(r"[\d\s().+-]+", raw) or not (3 <= len(digits) <= 15):
        return None
    if plus and digits.startswith("61") and len(digits) == 11:
        return "0" + digits[2:]
    return ("+" if plus else "") + digits


def tel(value) -> str:
    """A safe ``tel:`` target: digits and a leading +, or empty if there is nothing to dial."""
    raw = str(value or "").strip()
    digits = _DIGITS.sub("", raw)
    if not 3 <= len(digits) <= 15:
        return ""
    return ("+" if raw.startswith("+") else "") + digits


def number_filter(value, decimals: int = 0) -> str:
    try:
        return f"{float(value):,.{decimals}f}"
    except (TypeError, ValueError):
        return "—"


def filesize(value) -> str:
    try:
        size = float(value)
    except (TypeError, ValueError):
        return "—"
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if size < 1000 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1000
    return "—"


VOICE_ACCENTS = {
    "a": "American",
    "b": "British",
    "e": "Spanish",
    "f": "French",
    "h": "Hindi",
    "i": "Italian",
    "j": "Japanese",
    "p": "Brazilian",
    "z": "Mandarin",
}


def voice_label(name) -> str:
    """af_heart -> "Heart (American woman)". Unknown shapes are shown as they are."""
    name = str(name or "")
    if len(name) < 4 or name[2] != "_" or name[1] not in "fm":
        return name
    accent = VOICE_ACCENTS.get(name[0], name[0].upper())
    who = "woman" if name[1] == "f" else "man"
    return f"{name[3:].replace('_', ' ').title()} ({accent} {who})"
