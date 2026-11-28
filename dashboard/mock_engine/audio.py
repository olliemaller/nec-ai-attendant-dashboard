"""Generate a fictional sample recording: 8 kHz mono 16-bit WAV made of soft tones.

Each "turn" becomes a short tone (attendant higher, caller lower) with a gentle envelope,
so the audio player has something to play and seek through. Uses numpy when it is
installed and falls back to the standard library otherwise.
"""

from __future__ import annotations

import io
import math
import wave

RATE = 8000


def _segments(turns: list[dict], max_seconds: float) -> list[tuple[float, float]]:
    """(frequency Hz or 0 for silence, seconds) pairs."""
    segs: list[tuple[float, float]] = []
    total = 0.0
    for turn in turns:
        role = turn.get("role")
        if role not in ("caller", "attendant"):
            continue
        words = max(2, len(str(turn.get("text", "")).split()))
        length = min(4.0, 0.25 * words)
        freq = 523.25 if role == "attendant" else 349.23
        segs += [(freq, length), (0.0, 0.4)]
        total += length + 0.4
        if total >= max_seconds:
            break
    return segs or [(440.0, 1.0)]


def _samples_numpy(segs):
    import numpy as np

    parts = []
    for freq, seconds in segs:
        n = int(RATE * seconds)
        if freq == 0:
            parts.append(np.zeros(n))
            continue
        t = np.arange(n) / RATE
        # Two partials with a slow wobble, so it sounds less like a test tone.
        tone = 0.6 * np.sin(2 * np.pi * freq * t) + 0.25 * np.sin(2 * np.pi * freq * 1.5 * t)
        tone *= 0.8 + 0.2 * np.sin(2 * np.pi * 3.0 * t)
        attack = np.minimum(1.0, t / 0.04)
        release = np.minimum(1.0, (seconds - t) / 0.08)
        parts.append(tone * attack * release)
    audio = np.concatenate(parts) * 0.3 * 32767
    return audio.astype("<i2").tobytes()


def _samples_stdlib(segs):
    import array

    out = array.array("h")
    for freq, seconds in segs:
        n = int(RATE * seconds)
        for i in range(n):
            if freq == 0:
                out.append(0)
                continue
            t = i / RATE
            v = 0.6 * math.sin(2 * math.pi * freq * t) + 0.25 * math.sin(2 * math.pi * freq * 1.5 * t)
            v *= 0.8 + 0.2 * math.sin(2 * math.pi * 3.0 * t)
            v *= min(1.0, t / 0.04) * min(1.0, (seconds - t) / 0.08)
            out.append(int(v * 0.3 * 32767))
    return out.tobytes()


def make_wav(turns: list[dict], max_seconds: float = 30.0) -> bytes:
    segs = _segments(turns, max_seconds)
    try:
        frames = _samples_numpy(segs)
    except ImportError:
        frames = _samples_stdlib(segs)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(frames)
    return buf.getvalue()
