---
name: pacemaker-report
description: "Hydrate offline-ready dark/light editorial HTML report, 10-chapter Spotify-Wrapped Year-in-Review deck, and 2x DPR LinkedIn visual stat cards via engine/build_report.mjs and engine/render_exports.mjs."
---

# PaceMaker Report (`/pacemaker-report`)

Use this skill to generate the complete static HTML report suite and verify pixel-perfect `2x` DPR exports.

## Step 1: Hydrate Static Report Suite

```bash
node engine/build_report.mjs \
  --metrics <output-dir>/data/metrics_story.json \
  --out <output-dir> \
  --audience executive \
  --theme obsidian-brass \
  [--theme-css <custom.css>] \
  [--images-dir <optional-studio-photos-dir>] \
  [--no-branding]
```

Generates 100% self-contained, `file://`-compatible files:
- `index.html` — Dual dark/light editorial report with interactive 4-layer switcher, timeline inflection chart, quality-vs-velocity comparison, portfolio breakdown, technical receipts appendix, and understated `Built with Crew · PaceMaker` footer (removable via `--no-branding`).
- `styles.css` — 4 curated zero-purple themes (`obsidian-brass`, `alabaster-editorial`, `blueprint-cobalt`, `forest-copper`), `>= 4.80:1` WCAG AA contrast, `390px` mobile zero-overflow.
- `app.js` — Zero-dependency data-driven SVG chart & tab controller reading `#telemetry-data`.
- `wrapped.html` — 10-chapter Spotify-Wrapped Year-in-Review deck with keyboard/click navigation, `.bg-scrim` `z-index: 1`, `Built with Crew · PaceMaker` trailer, and final receipt slide.
- `cards.html` — Exact-dimension LinkedIn plates (`1200x628` landscape dark/light + `1080x1350` portrait carousel slides) plus `@page { size: 1080px 1350px; margin: 0; }` & `?mode=slideshow` print mode for native LinkedIn Slideshow PDF export.

## Step 2: Export `2x` DPR PNGs, Native LinkedIn Slideshow PDF & Run Browser Health Audit

```bash
node engine/render_exports.mjs \
  --report-dir <output-dir> \
  --out-dir <output-dir>/exports
```

- Uses headless Chrome/Chromium via `--remote-debugging-pipe` (zero debug port collisions, zero external npm dependencies).
- Emits **`exports/linkedin-slideshow.pdf`** via CDP `Page.printToPDF` (`1080×1350`, zero margins, `printBackground: true`, `preferCSSPageSize: true`), verifying `%PDF-` header and exact page count!
- Enforces `2x` DPR exact pixel verification (`2400x1256` landscape, `2160x2700` carousel), zero console/page errors, zero broken images, zero card overflow, and zero `390px` mobile horizontal overflow (exits non-zero on failure).

## Step 3: Optional `[PACEMAKER->HIPSTER]` Visual Theme Overhaul

When `detectHipster()` confirms `Hipster` is installed, hand off art direction, custom typography, and studio photography to `Hipster` while locking `metrics_story.json` read-only:

```text
[PACEMAKER->HIPSTER]
Immutable Data: <output-dir>/data/metrics_story.json (metrics_story_sha256:<sha>)
Deliverables: custom theme stylesheet (--theme-css) + optional photography (--images-dir)
Constraint: Preserve all audited numbers, WCAG AA contrast (>= 4.80:1), zero 390px overflow, and 1080x1350 PDF slide geometry.
```
