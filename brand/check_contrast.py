"""Check the WCAG 2.x contrast of every text and status pair in oliver-tokens.css.

    python brand/check_contrast.py

Exits non-zero if a pair falls below its target: 4.5:1 for text, 3:1 for the edges of
controls and for chart marks (WCAG 1.4.11).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

TOKENS = Path(__file__).with_name("oliver-tokens.css")

# (foreground, background, minimum ratio)
TEXT = 4.5
UI = 3.0
PAIRS = [
    ("text", "bg", TEXT),
    ("text", "surface", TEXT),
    ("text", "surface-2", TEXT),
    ("text", "surface-3", TEXT),
    ("text", "raised", TEXT),
    ("text-2", "bg", TEXT),
    ("text-2", "surface", TEXT),
    ("text-2", "surface-2", TEXT),
    ("text-2", "surface-3", TEXT),
    ("text-3", "bg", TEXT),
    ("text-3", "surface", TEXT),
    ("text-3", "surface-2", TEXT),
    ("on-primary", "primary", TEXT),
    ("on-primary", "primary-hover", TEXT),
    ("good", "good-soft", TEXT),
    ("good", "bg", TEXT),
    ("good", "surface", TEXT),
    ("warn", "warn-soft", TEXT),
    ("warn", "bg", TEXT),
    ("warn", "surface", TEXT),
    ("bad", "bad-soft", TEXT),
    ("bad", "bg", TEXT),
    ("bad", "surface", TEXT),
    ("control", "surface", UI),
    ("control", "bg", UI),
    ("primary", "surface", UI),
    ("live", "surface", UI),
    ("series-1", "surface", UI),
    ("series-2", "surface", UI),
]


def block(css: str, selector: str) -> dict[str, str]:
    start = css.index(selector)
    body = css[css.index("{", start) + 1 :]
    if selector.startswith("@media"):
        body = body[body.index("{") + 1 :]
    body = body[: body.index("}")]
    return dict(re.findall(r"--o-([\w-]+):\s*(#[0-9a-fA-F]{6})", body))


def luminance(hex_colour: str) -> float:
    channels = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def ratio(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def main() -> int:
    css = TOKENS.read_text()
    light = block(css, ":root {")
    dark = {**light, **block(css, ':root[data-theme="dark"]')}
    failures = 0
    if block(css, "@media (prefers-color-scheme: dark)") != block(css, ':root[data-theme="dark"]'):
        print("FAIL the system dark block and the data-theme=dark block differ")
        failures += 1
    for name, colours in (("light", light), ("dark", dark)):
        print(f"\n{name}")
        for fg, bg, minimum in PAIRS:
            value = ratio(colours[fg], colours[bg])
            ok = value >= minimum
            failures += not ok
            print(f"  {'ok  ' if ok else 'FAIL'} {fg:>13} on {bg:<14} {value:5.2f}:1  (needs {minimum}:1)")
    print(f"\n{failures} failure{'s' if failures != 1 else ''}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
