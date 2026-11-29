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

## Logos

Everything is in `logos/`: hand-written SVG sources and PNG exports. The text in the
lock-up and wordmark is outlined Inter, so no file needs a font.

| Folder | What |
| --- | --- |
| `logos/oliver/` | The Oliver mark (the "OM." monogram in a tile), the "Oliver Maller" lock-up and wordmark, the glyph without a tile, and the favicon and app icon set for maller.com.au |
| `logos/attendant/` | The AI attendant app icon, its small cut, and the favicon and app icon set used by this dashboard |
| `logos/projects/` | The project glyphs used on the README banners and maller.com.au: `nec-pbx`, `protege`, `escea`, `blind`, `chip`, `document`, `code` |

Each mark has a light version (black `#0a0a0a` tile, white glyph) and a `-dark` version
(white tile, black glyph). Like the primary colour, the tile is black in light mode and
white in dark mode. The dashboard draws the attendant icon inline on `--o-primary` and
`--o-on-primary`, so it follows the theme switch; `favicon.svg` follows the browser's
own light or dark setting.

### How the marks are built

- **One grid, one stroke.** A 256 unit square; main strokes 28 units, details 22, round
  caps and joins. The tile's corners are radius 56, which is `--o-radius-md` (14 px) at
  64 px. Inner corners (handset pads, chip, page) are 12 to 24 units.
- **The ring and the point.** The Oliver mark is an OM monogram: a geometric O (radius 35,
  stroke 28), an M whose first stem is the ring's right side, so both letters share the
  full 98-unit height, and a full stop (radius 17) on the baseline. The point turns up across
  the family: the shield's centre, the fireplace's ember, the blind's pull, the chip's core.
- **The attendant.** A handset drawn as a quarter of a ring in the same stroke, pads on its
  inner side, and three voice bars where the caller hears it.
- **Centred by ink.** Each glyph's ink box is centred on the tile.

### Files

| File | Use |
| --- | --- |
| `oliver/oliver-mark.svg`, `-dark.svg` | The mark on a tile |
| `oliver/oliver-mark-glyph.svg`, `-glyph-white.svg` | The OM. alone, for a signature line (the banners' "maller.com.au" footer) or a watermark |
| `oliver/oliver-lockup.svg`, `-dark.svg` (and `.png` at 2x) | Mark and name, for site headers, README footers, slides |
| `oliver/oliver-wordmark.svg`, `-dark.svg` | The name alone |
| `attendant/attendant-icon.svg`, `-dark.svg` | The app icon, 25 px and up |
| `attendant/attendant-icon-small.svg`, `-dark.svg` | The small cut, 24 px and below: two heavier bars that stay apart at 16 px |
| `*/favicon.svg` | Browser tab icon (small cut for the attendant); switches with the browser's theme |
| `*/favicon-32.png`, `favicon-16.png` | PNG fallbacks |
| `*/apple-touch-icon.png` | 180 px, full bleed: iOS rounds the corners itself |
| `*/icon-192.png`, `icon-512.png` | Web app icons, rounded tile with transparent corners |
| `*/icon-maskable-512.png` | Full-bleed tile with the glyph inside the 80 % safe zone, for `"purpose": "maskable"` |
| `*/png/` | Each mark at 512, 192 and 64 px (and the small cuts at 32 and 16), light and dark |

### Clear space and size

- **Clear space:** keep a quarter of the tile's height clear on every side (32 px around a
  128 px tile). In the lock-up the gap between tile and name is 36/128 of the tile height,
  and the name's cap height is 0.44 of it.
- **Smallest:** the Oliver mark 16 px (it reads as "O, M, point" there; crisp from 24 px); the attendant icon 25 px, and the small cut below
  that down to 16 px; the lock-up 24 px tall. Below 24 px use the mark alone.
- **On colour:** black tile on white or light grey (`--o-surface-2` at most); white tile on
  black or near-black. On a mid-grey, use whichever tile has the stronger contrast.

### Don't

- Don't redraw, stretch, rotate or outline the marks, or set the name in another font.
- Don't colour them. They are black and white like the rest of the brand; never a status
  colour, never a gradient or a shadow.
- Don't put the glyph on a tile of the same colour as the page without an edge, or drop
  the tile and the glyph onto a busy photo.
- Don't use the full attendant icon below 25 px or the Oliver lock-up below 24 px tall.
- Don't add sparkles, stars or "AI" lettering to the attendant icon; the voice bars carry it.
- Don't mix in other icon sets next to the marks. New project glyphs follow the grid,
  stroke and point rules above.

## Font

Inter by Rasmus Andersson and the Inter Project Authors, under the SIL Open Font License
1.1 (`fonts/inter-LICENSE.txt`). The same file is served by maller.com.au.
