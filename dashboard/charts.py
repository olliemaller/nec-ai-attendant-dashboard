"""Small server-rendered SVG charts (no JavaScript or CDN needed).

Marks follow a thin, quiet style: 2 px gaps between bars, rounded data ends anchored to
the baseline, 2 px lines, recessive grid. Each mark carries a <title> so hovering shows
the value, and every chart is paired with a table view in the template.
"""

from __future__ import annotations

import math
from datetime import date
from html import escape

WIDTH = 720
HEIGHT = 220
PAD_L = 40
PAD_R = 64
PAD_T = 14
PAD_B = 28


def _nice_max(value: float) -> int:
    """A round axis maximum; small ranges are a multiple of 4 so ticks stay whole numbers."""
    if value <= 4:
        return 4
    if value <= 20:
        return int(math.ceil(value / 4) * 4)
    magnitude = 10 ** math.floor(math.log10(value))
    for step in (1, 2, 2.5, 5, 10):
        top = step * magnitude
        if top >= value:
            return math.ceil(top)
    return math.ceil(value)


def _label(d: str) -> str:
    try:
        return date.fromisoformat(d).strftime("%-d %b")
    except ValueError:
        return d


def _frame(y_max: int, n: int, dates: list[str], every: int | None = None) -> list[str]:
    plot_w = WIDTH - PAD_L - PAD_R
    plot_h = HEIGHT - PAD_T - PAD_B
    parts = []
    for i in range(5):
        v = y_max * i / 4
        y = PAD_T + plot_h - plot_h * i / 4
        parts.append(f'<line class="gridline" x1="{PAD_L}" x2="{WIDTH - PAD_R}" y1="{y:.1f}" y2="{y:.1f}"/>')
        parts.append(f'<text class="tick" x="{PAD_L - 8}" y="{y + 4:.1f}" text-anchor="end">{v:g}</text>')
    if n:
        step = every or max(1, math.ceil(n / 7))
        for i in range(0, n, step):
            x = PAD_L + plot_w * (i + 0.5) / n
            parts.append(
                f'<text class="tick" x="{x:.1f}" y="{HEIGHT - 8}" text-anchor="middle">'
                f"{escape(_label(dates[i]))}</text>"
            )
    return parts


def bar_chart(per_day: list[dict], key: str, label: str, unit: str = "day", every: int | None = None) -> str:
    """Single-series bar chart of ``key`` per day (or per ``unit``, with ``date`` as the label)."""
    n = len(per_day)
    values = [int(d.get(key) or 0) for d in per_day]
    dates = [str(d.get("date", "")) for d in per_day]
    y_max = _nice_max(max(values, default=0))
    plot_w = WIDTH - PAD_L - PAD_R
    plot_h = HEIGHT - PAD_T - PAD_B
    parts = [
        f'<svg class="chart" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
        f'aria-label="{escape(label)} per {escape(unit)}, {n} {escape(unit)}s" '
        'preserveAspectRatio="xMidYMid meet">'
    ]
    parts += _frame(y_max, n, dates, every)
    if n:
        slot = plot_w / n
        bar_w = max(2.0, slot - 2)
        radius = min(4.0, bar_w / 2)
        base = PAD_T + plot_h
        for i, v in enumerate(values):
            x = PAD_L + slot * i + (slot - bar_w) / 2
            h = plot_h * v / y_max if y_max else 0
            title = f"{escape(_label(dates[i]))}: {v} {escape(label.lower())}"
            parts.append(f'<g class="mark"><title>{title}</title>')
            parts.append(
                f'<rect class="hit" x="{PAD_L + slot * i:.1f}" y="{PAD_T}" '
                f'width="{slot:.1f}" height="{plot_h}"/>'
            )
            if h > 0:
                r = min(radius, h)
                y = base - h
                # Rounded top only; square at the baseline.
                parts.append(
                    f'<path class="bar s1" d="M{x:.1f},{base:.1f} V{y + r:.1f} '
                    f"Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f} H{x + bar_w - r:.1f} "
                    f'Q{x + bar_w:.1f},{y:.1f} {x + bar_w:.1f},{y + r:.1f} V{base:.1f} Z"/>'
                )
            parts.append("</g>")
        parts.append(f'<line class="axis" x1="{PAD_L}" x2="{WIDTH - PAD_R}" y1="{base}" y2="{base}"/>')
    parts.append("</svg>")
    return "".join(parts)


def line_chart(per_day: list[dict], series: list[tuple[str, str]]) -> str:
    """Multi-series line chart; ``series`` is a list of (key, label). Max three series."""
    n = len(per_day)
    dates = [str(d.get("date", "")) for d in per_day]
    all_values = [int(d.get(k) or 0) for d in per_day for k, _ in series]
    y_max = _nice_max(max(all_values, default=0))
    plot_w = WIDTH - PAD_L - PAD_R
    plot_h = HEIGHT - PAD_T - PAD_B
    labels = ", ".join(lbl for _, lbl in series)
    parts = [
        f'<svg class="chart" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
        f'aria-label="{escape(labels)} per day, {n} days" preserveAspectRatio="xMidYMid meet">'
    ]
    parts += _frame(y_max, n, dates)

    def xy(i: int, v: int) -> tuple[float, float]:
        x = PAD_L + plot_w * (i + 0.5) / max(n, 1)
        y = PAD_T + plot_h - (plot_h * v / y_max if y_max else 0)
        return x, y

    end_labels = []
    for idx, (key, lbl) in enumerate(series, start=1):
        values = [int(d.get(key) or 0) for d in per_day]
        if not values:
            continue
        points = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(i, v) for i, v in enumerate(values)))
        parts.append(f'<polyline class="line s{idx}" points="{points}"/>')
        lx, ly = xy(n - 1, values[-1])
        end_labels.append([ly, lx, idx, lbl])
    # Direct labels at the line ends, nudged apart so they do not collide.
    end_labels.sort()
    for i in range(1, len(end_labels)):
        if end_labels[i][0] - end_labels[i - 1][0] < 14:
            end_labels[i][0] = end_labels[i - 1][0] + 14
    for ly, lx, _idx, lbl in end_labels:
        parts.append(f'<text class="direct" x="{lx + 8:.1f}" y="{ly + 4:.1f}">{escape(lbl)}</text>')
    # Hover columns: one hit target per day with every series' value.
    for i in range(n):
        x0 = PAD_L + plot_w * i / max(n, 1)
        text = "; ".join(f"{lbl} {int(per_day[i].get(k) or 0)}" for k, lbl in series)
        parts.append(
            f'<g class="mark"><title>{escape(_label(dates[i]))}: {escape(text)}</title>'
            f'<rect class="hit" x="{x0:.1f}" y="{PAD_T}" width="{plot_w / max(n, 1):.1f}" '
            f'height="{plot_h}"/>'
        )
        for idx, (k, _lbl) in enumerate(series, start=1):
            cx, cy = xy(i, int(per_day[i].get(k) or 0))
            parts.append(f'<circle class="dot s{idx}" cx="{cx:.1f}" cy="{cy:.1f}" r="4"/>')
        parts.append("</g>")
    base = PAD_T + plot_h
    parts.append(f'<line class="axis" x1="{PAD_L}" x2="{WIDTH - PAD_R}" y1="{base}" y2="{base}"/>')
    parts.append("</svg>")
    return "".join(parts)
