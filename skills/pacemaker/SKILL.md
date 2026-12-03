---
name: pacemaker
description: "Master PaceMaker workflow (Cadence Carl / Cadence Clara): audit any local git workspace -> detect tool/harness velocity & quality inflections -> build Executive or Technical interactive HTML report + 10-chapter Year-in-Review Wrapped deck + 2x DPR LinkedIn visual cards + ready-to-post drafts + independent red-team verification."
---

# PaceMaker (`/pacemaker`) — Master Engineering Velocity & Inflection Workflow

**Alter Egos:** Cadence Carl (`carl`, default) & Cadence Clara (`clara`) · **Wire Envelope:** `[PACEMAKER-AUDIT]` · **Store:** `.pacemaker.json`

Use PaceMaker whenever a developer, founder, or engineering leader wants to turn a local workspace of git repositories into a **reproducible, privacy-safe, statistically honest** velocity audit, tool/harness inflection study, interactive dark/light report, 10-chapter Year-in-Review deck, and `2x` DPR LinkedIn stat cards.

## 5-Stage End-to-End Pipeline

1. **Stage 1 — Extract 4-Layer Git Telemetry (`/pacemaker-audit`)**:
   ```bash
   python3 engine/analyze_velocity.py \
     --root <workspace-dir> \
     --out <output-dir>/data \
     --privacy auto \
     --verify
   ```
   - Auto-detects the local developer's git identity (`git config user.name` / `user.email`) unless `--authors "name1,email1"` is provided.
   - Deduplicates worktrees/clones by exact SHA, separates strict programming LOC from broad LOC, detects AI `Co-Authored-By:` trailers and harness/orchestration markers, redacts private/unverified repos fail-closed, and emits `raw_telemetry.json`, `repo_manifest.json`, and SHA-256 digests.

2. **Stage 2 — Detect Baseline, Inflections & Quality Deltas (`/pacemaker-inflection`)**:
   ```bash
   python3 engine/compute_metrics.py \
     --telemetry <output-dir>/data/raw_telemetry.json \
     --manifest <output-dir>/data/repo_manifest.json \
     --out <output-dir>/data/metrics_story.json \
     --methodology <output-dir>/data/methodology.md \
     --audience executive
   ```
   - Anchors every velocity multiplier to the developer's own `1.0x` pre-AI baseline.
   - Detects era changepoints & before-vs-after tool/orchestrator impact on volume, velocity, AND quality (test-touching %, median diff size, doc %, deletion/refactor ratio, revert rate).
   - Computes FTE delivery throughput range (`10–20` IC commits/wk conservative benchmark), Cognitive Concurrency, Harness Flywheel ROI (with strict pre/post window isolation), Velocity Half-Life, Chronotype, and 10-chapter Year-in-Review Wrapped payload.

3. **Stage 3 — Hydrate Interactive Report, Wrapped Deck & Card Plates (`/pacemaker-report`)**:
   ```bash
   node engine/build_report.mjs \
     --metrics <output-dir>/data/metrics_story.json \
     --out <output-dir> \
     --audience executive \
     --theme obsidian-brass
   ```
   - Supports 4 curated zero-purple themes (`obsidian-brass`, `alabaster-editorial`, `blueprint-cobalt`, `forest-copper`), `--theme-css <custom.css>`, `--images-dir <dir>`, and `--no-branding` (default emits understated `Built with Crew · PaceMaker` trailers on `index.html`, `wrapped.html`, and every `cards.html` slide/plate).
   - Stamps self-contained offline-ready `index.html`, `styles.css`, `app.js`, `wrapped.html`, and `cards.html` (including `?mode=slideshow` native LinkedIn Slideshow PDF mode).

4. **Stage 4 — Render `2x` DPR LinkedIn Cards, LinkedIn Slideshow PDF & Verification Previews**:
   ```bash
   node engine/render_exports.mjs \
     --report-dir <output-dir> \
     --out-dir <output-dir>/exports
   ```
   - Launches headless Chrome/Chromium over `--remote-debugging-pipe`, exports `2x` DPR PNG cards AND **`exports/linkedin-slideshow.pdf`** (`1080×1350` 1-slide-per-page via CDP `Page.printToPDF`, verifying `%PDF-` header & exact page count), checks zero console errors, zero broken images, and zero card or `390px` mobile overflow, and writes `export_manifest.json`.

5. **Stage 5 — Crew Ecosystem Composition (`Hipster` & `NeckBeard`), Executive Framing & Independent Verification**:
   - **`[PACEMAKER->HIPSTER]` Visual Theme Overhaul**: `detectHipster()` automatically checks if `Hipster` is installed across any of the 10 harnesses or Crew registry. When present, offer a complete typography/theme/photography overhaul via `Hipster` (`--theme-css` + `--images-dir`) while keeping `metrics_story.json` immutable.
   - **`[PACEMAKER->NECKBEARD]` Trust-Boundary & Data-Flow Reuse**: `detectNeckBeard()` detects installed `NeckBeard`, and `engine/analyze_velocity.py` automatically ingests existing `.neckbeard.json` ledgers and `rustygraphify-out/graph.json` artifacts read-only rather than recomputing them (falling back to lightweight deterministic trust-boundary proxies when standalone).
   - In `executive` mode, apply `/pacemaker-executive` to translate git metrics into plain-English leadership framing above the fold while preserving full CTO receipts in the Technical Appendix.
   - Run read-only `pacemaker-auditor` verification before publishing to confirm zero private repo leaks, conserved layer math, `1.0x` baseline discipline, and `export_manifest.json` PASS.

## Non-Negotiable Gates

- **`Reproducible-Telemetry`**: Every public number traces directly to `raw_telemetry.json` and `metrics_story.json` with matching SHA-256 digests.
- **`Inflection-Verified`**: Every multiplier anchors to `1.0x` self-baseline and reports quality deltas alongside speed.
- **`Privacy-Closed`**: Private/unverified repos default to aliased/redacted (`--privacy auto|strict`) and fail closed on any leak.
