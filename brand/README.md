# Oliver brand

A small design system shared by Oliver's projects: this dashboard, maller.com.au and the
README banners. One CSS file of custom properties, one self-hosted font, no build step.

## Principles

- **Black and white first.** Near-black on white in light mode, white on black in dark
  mode, with greys for everything in between. The one strong move is the primary colour:
  black (white in dark mode) for the main button, the attendant's speech bubble and a
  switch that is on.
- **Colour means something.** Green is good, amber needs a look, red is wrong or live.
  Nothing is coloured to decorate it.
- **Crisp type, plenty of room.** Inter, tight tracking on headings, small uppercase mono
  labels for figures, and a 4 px spacing grid used generously.
- **Edges, not shadows.** Cards are white (or near-black) with a hairline edge. Shadows
  are for things that float: a toast, the save bar.
- **Calm motion.** One springy curve, short durations, nothing that loops except a live
  indicator. Everything holds still for people who ask for reduced motion.
- **Readable by everyone.** Every text and status pair meets WCAG AA (4.5:1), and the
  edges of inputs, switches and chart marks reach 3:1. `check_contrast.py` proves it.

## Use

```html
<link rel="stylesheet" href="/static/oliver-tokens.css">
<link rel="stylesheet" href="/static/app.css">
```

Copy `oliver-tokens.css` and `fonts/` together; the font path is relative. Light and dark
follow the system, and `<html data-theme="light">` or `data-theme="dark"` forces one.
Build components on the `--o-*` properties only, never on raw hex values.

```css
.card { background: var(--o-surface); border: 1px solid var(--o-line); border-radius: var(--o-radius-lg); }
.button--primary { background: var(--o-primary); color: var(--o-on-primary); border-radius: var(--o-radius-pill); }
:focus-visible { outline: var(--o-focus-width) solid var(--o-focus-colour); outline-offset: var(--o-focus-offset); }
```

After changing a colour, run `python brand/check_contrast.py`; it exits non-zero on a
failure and also checks that the two dark-mode blocks still match.

## Do

- Use one primary button per view; everything else is secondary or ghost.
- Pair a status colour with words ("Blocked", "Engine offline"), never colour alone.
- Use the mono uppercase label (`--o-mono`, `--o-text-xs`, `--o-tracking-label`) for
  the caption above a figure, and tabular figures for numbers that change.
- Keep body text at `--o-text-md` or larger and lines under `--o-measure`.
- Keep touch targets at least 44 px on phones.

## Don't

- Don't add a brand hue (blue links, purple buttons). Links are the text colour, underlined.
- Don't use status colours for decoration or for categories in a chart; series are black
  and grey.
- Don't put text on `--o-control` or `--o-line` colours; they are for edges.
- Don't load fonts or scripts from a CDN. Everything is self-hosted.
- Don't animate layout (width, height, top). Animate opacity and transform.

## Tokens

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `--o-bg` | `#ffffff` | `#000000` | Page |
| `--o-surface` | `#ffffff` | `#0e0e10` | Cards, inputs |
| `--o-surface-2` | `#f4f4f5` | `#18181b` | Insets, caller bubbles, table heads |
| `--o-surface-3` | `#e9e9ec` | `#232327` | Hover on insets |
| `--o-raised` | `#ffffff` | `#27272b` | Selected segment |
| `--o-line` | `#e4e4e7` | `#26262b` | Hairlines, card edges |
| `--o-line-strong` | `#d4d4d8` | `#34343a` | Stronger dividers, secondary button edge |
| `--o-control` | `#8e8e96` | `#6e6e78` | Input and switch edges (3:1) |
| `--o-text` | `#0a0a0a` | `#ffffff` | Body text, headings |
| `--o-text-2` | `#52525b` | `#a1a1aa` | Secondary text |
| `--o-text-3` | `#63636b` | `#8e8e98` | Captions, timestamps |
| `--o-primary` | `#0a0a0a` | `#ffffff` | Primary button, attendant bubble, switch on |
| `--o-on-primary` | `#ffffff` | `#000000` | Text on primary |
| `--o-good` / `-soft` | `#157a3a` / `#e8f6ed` | `#4ade80` / `#0d2617` | Success, reachable, transferred |
| `--o-warn` / `-soft` | `#8a5300` / `#fdf1d8` | `#fbbf24` / `#2b2008` | Needs attention, flagged |
| `--o-bad` / `-soft` | `#c0262d` / `#fdecec` | `#ff8585` / `#341315` | Errors, blocked, offline |
| `--o-live` | `#d92d20` | `#ff5a4f` | The pulsing "on a call" dot |
| `--o-series-1` / `-2` | `#0a0a0a` / `#8e8e96` | `#ffffff` / `#8e8e98` | Chart series |
| `--o-font` | Inter, then the system stack | | All text |
| `--o-mono` | `ui-monospace`, SF Mono, Menlo… | | Numbers, ids, labels |
| `--o-text-xs` … `--o-text-3xl` | 12, 13, 15, 17, 22, 28, 36 px | | Type scale |
| `--o-weight-*` | 400, 550, 620, 720 | | Regular, medium, semibold, bold |
| `--o-space-1` … `--o-space-16` | 4, 8, 12, 16, 20, 24, 32, 40, 48, 64 px | | Spacing |
| `--o-radius-xs` … `--o-radius-pill` | 6, 10, 14, 20, 999 px | | Corners |
| `--o-shadow-sm` / `-md` / `-lg` | | | Hairline lift, floating bar, toast |
| `--o-ease` | `cubic-bezier(.16, 1, .3, 1)` | | Every transition |
| `--o-dur-quick` / `-move` / `-enter` | 160, 320, 600 ms (0 for reduced motion) | | Durations |
| `--o-focus-width` / `-offset` / `-colour` | 2 px / 2 px / text colour | | Focus ring |

## Font

Inter by Rasmus Andersson and the Inter Project Authors, under the SIL Open Font License
1.1 (`fonts/inter-LICENSE.txt`). The same file is served by maller.com.au.
