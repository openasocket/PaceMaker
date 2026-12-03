---
name: pacemaker-report
description: "Hydrate and export 3 purpose-built PaceMaker output styles via engine/build_report.mjs and engine/render_exports.mjs: social (dark editorial magazine, 1080x1350 hash-free LinkedIn Slideshow PDF, 1200x628 hero cards, Wrapped, Maestro attribution), corporate (light boardroom dashboard, corporate-report.pdf, 16:9 1920x1080 corporate-deck.pdf, kpi_summary.csv, Risk & Tech Debt Register), and personal (warm craft journal, Window Wrapped, Obsidian/Notion personal_retrospective.md)."
---

# PaceMaker Report (`/pacemaker-report`)

Use this skill to hydrate style-matched static report suites and export verified PDFs, `2×` DPR PNGs, and verification previews (paired with `engine/compute_metrics.py --csv-out` / `--journal-out` for `kpi_summary.csv` and `personal_retrospective.md`).

## Step 0: Armored Intake (Paths, Timeline, Output Style, Scope)

Before hydrating or exporting a report (or triggering an upstream telemetry audit), **ALWAYS confirm all 4 intake decisions** with the user (never assume a single workspace root or scan `$HOME`):

1. **Q1 — Repo / Folder Location(s):** Single repo (`--root /path/to/repo`), explicit repos, multiple folders (`--root <dirA> --root <dirB>` / `--roots <p1,p2>`), or full workspace, plus optional `--exclude <csv>`.
2. **Q2 — Review Window & Comparison Baseline:** `--window all-time | annual | quarterly | monthly | sprint | custom`, optional `--year <YYYY>`, `--quarter 2026-Q1` (shorthand `--quarter Q1 --year 2026` also accepted), `--since <YYYY-MM-DD> --until <YYYY-MM-DD>`, and automatic prior-period comparison (**QoQ / YoY / SoS**) vs. explicit baseline (`--baseline-since`/`--baseline-until` or `1.0×` self-baseline).
3. **Q3 — Output Style (`--style social | corporate | personal`):**
   - `social`: dark editorial magazine, hash-free `1080×1350` `linkedin-slideshow.pdf`, `1200×628` `2×` DPR hero cards, `wrapped.html`, fail-closed strict privacy.
   - `corporate`: light-first boardroom dashboard, `corporate-report.pdf`, widescreen `16:9` (`1920×1080`) `corporate-deck.pdf`, plus `kpi_summary.csv` (from `compute_metrics.py --csv-out`) and `.pacemaker.json` pulse.
   - `personal`: warm craft journal (`index.html`), Window Wrapped (`wrapped.html`), plus Obsidian/Notion-ready `personal_retrospective.md` (from `compute_metrics.py --journal-out`), marked *"Local Personal Copy — Switch to `--style social` Before Sharing"*.
4. **Q4 — Scope & Privacy:** Solo (`--authors`) vs. Team (`--all-authors`), with style-driven privacy mode confirmed (`auto | strict | internal | local`: `strict` for `social`/external boards, `internal` for corporate/team internal repo names, `local` for personal local-only fidelity).

## Step 1: Hydrate Static Report Suite

```bash
node engine/build_report.mjs \
  --metrics <output-dir>/data/metrics_story.json \
  --out <output-dir> \
  --style social|corporate|personal \
  --audience executive|technical \
  [--theme obsidian-brass|alabaster-editorial|blueprint-cobalt|forest-copper] \
  [--theme-css <custom.css>] \
  [--images-dir <optional-studio-photos-dir>] \
  [--no-branding]
```

## 3 Purpose-Built Output Styles

| Style | Visual Posture & Privacy | Generated Artifacts | Key Features & Attribution |
|---|---|---|---|
| **`social`** *(LinkedIn / X / Executive awareness)* | Dark editorial magazine (`obsidian-brass` default), fail-closed strict privacy, **hash-free slides** | `index.html`, `wrapped.html`, `cards.html`, `exports/linkedin-slideshow.pdf` (`1080×1350`), `1200×628` (`2400×1256` `2×` DPR) hero cards, ready-to-post copy | **`Built with Crew · PaceMaker`** — or **`Built with Crew · PaceMaker + Maestro`** linking to `https://runmaestro.ai` when Maestro orchestration is detected (`--no-branding` removes footer). |
| **`corporate`** *(Internal KPI / QBR / Crew Ops)* | Light-first boardroom dashboard (`alabaster-editorial` default), `--privacy internal` repo names (or `--privacy strict` for external boards) | `index.html`, print-ready `exports/corporate-report.pdf`, widescreen `16:9` (`1920×1080`) `exports/corporate-deck.pdf` (from `render_exports.mjs`), plus `kpi_summary.csv` (from `engine/compute_metrics.py --csv-out`) & `.pacemaker.json` pulse | QoQ/YoY deltas, 6-signal Complexity & Quality Radar, **Risk & Technical Debt Register** (oversized files, missing CI repos), print/boardroom typography. |
| **`personal`** *(Private Builder Retrospective)* | Warm craft journal, `--privacy local` full local fidelity clearly marked *"Local Personal Copy — Switch to `--style social` Before Sharing"* | `index.html` (warm craft journal), `wrapped.html` (Window Wrapped), plus Obsidian/Notion-ready `personal_retrospective.md` (from `engine/compute_metrics.py --journal-out`) | Chronotype & sustainability/burnout gauge, craft evolution vs. past-self, personal bests, private self-coaching tidy list. |

All HTML outputs are 100% self-contained (`file://`-compatible), zero external CDN dependencies, zero-purple palette (`>= 4.80:1` WCAG AA contrast), and `390px` mobile zero-overflow verified.

## Step 2: Export Style-Matched PDFs, `2×` DPR PNGs & Run Browser Health Audit

```bash
node engine/render_exports.mjs \
  --report-dir <output-dir> \
  --out-dir <output-dir>/exports \
  --style social|corporate|personal
```

- Uses headless Chrome/Chromium via `--remote-debugging-pipe` (zero debug port collisions, zero external npm dependencies).
- **`social`**: Emits `2×` DPR PNG hero cards (`2400×1256` landscape, `2160×2700` carousel) and **`exports/linkedin-slideshow.pdf`** (`1080×1350`, zero margins, verified `%PDF-` header, exact page count, hash-free slides).
- **`corporate`**: Emits print-ready **`exports/corporate-report.pdf`** and widescreen `16:9` (`1920×1080`) **`exports/corporate-deck.pdf`** (verified `%PDF-` header & page count) plus browser verification previews. (Generate RFC-4180 **`kpi_summary.csv`** in Stage 2 via `engine/compute_metrics.py --csv-out <path>`.)
- **`personal`**: Verifies warm craft journal (`index.html`), Window Wrapped (`wrapped.html`), and browser verification previews with local-only banner intact. (Generate Obsidian/Notion-ready **`personal_retrospective.md`** in Stage 2 via `engine/compute_metrics.py --journal-out <path>`.)
- Enforces zero console/page errors, zero broken images, zero card overflow, and zero `390px` mobile horizontal overflow (exits non-zero on failure).

## Step 3: Optional `[PACEMAKER->HIPSTER]` Visual Theme Overhaul

When `detectHipster()` confirms `Hipster` is installed, hand off art direction, custom typography, and studio photography to `Hipster` while locking `metrics_story.json` read-only:

```text
[PACEMAKER->HIPSTER]
Immutable Data: <output-dir>/data/metrics_story.json (metrics_story_sha256:<sha>)
Style: <social|corporate|personal>
Deliverables: custom theme stylesheet (--theme-css) + optional photography (--images-dir)
Constraint: Preserve all audited numbers, WCAG AA contrast (>= 4.80:1), zero 390px overflow, and target PDF slide geometry (1080x1350 social or 1920x1080 16:9 corporate).
```
