---
name: pacemaker
description: "Master PaceMaker workflow (Cadence Carl / Cadence Clara): Crew's Quality & Velocity Reporting Agent — armored single-repo to 100+ repo intake -> 4-layer git telemetry & subsystem concurrency -> Quality/Complexity Regression Radar ([PACEMAKER-PULSE]) + 1.0x baseline inflection -> Executive/Technical HTML briefing + 10-chapter Wrapped deck + native 1080x1350 LinkedIn Slideshow PDF + independent red-team verification."
---

# PaceMaker (`/pacemaker`) — Crew Quality & Velocity Reporting Workflow

**Alter Egos:** Cadence Carl (`carl`, default) & Cadence Clara (`clara`) · **Wire Envelopes:** `[PACEMAKER-AUDIT]` & `[PACEMAKER-PULSE]` · **Store:** `.pacemaker.json`

PaceMaker serves a **dual mission** inside the Crew ecosystem:
1. **Core Crew Delivery-Health & Quality-Regression Radar**: Continuously tracks delivery health, catches diff bloat, test-rate drops, revert spikes, and structural complexity regressions across 1 repo, a few folders, or 100+ repos, and audits empirical tool/harness/persona ROI for `HeadHoncho`, `NeckBeard`, `MeasureUp`, `PropellerHead`, and `EdgeLord`.
2. **Executive Showcase & Organic Crew Awareness**: Turns verified telemetry into offline-ready Executive HTML briefings, 10-chapter Spotify-Wrapped Year-in-Review decks, and hash-free `1080×1350` LinkedIn Slideshow PDFs (`Built with Crew · PaceMaker`).

## Step 0 — Mandatory Armored Intake (Ask Before Scanning!)

**NEVER assume a single workspace root or blindly scan `$HOME`.** Before executing any scan, ask the user:

1. **Which folder(s) or repository path(s) do you want analyzed?**
   - Accepts a **single git repository directly** (`--root /path/to/my-repo`), **multiple separate folders** (`--root <dirA> --root <dirB>` or `--roots <p1,p2>`), or a full multi-repo workspace (overlapping paths & linked worktrees are deduplicated automatically). Ask if any folder/repo names should be skipped (`--exclude <csv>`).
2. **What is the goal?**
   - **A:** Internal Crew Quality & Velocity Health Audit (`/pacemaker-pulse` -> `quality_radar` + `.pacemaker.json` + `[PACEMAKER-PULSE]`)
   - **B:** Executive / LinkedIn Velocity Briefing + Slideshow PDF + 10-Chapter Wrapped (`/pacemaker-report` + `/pacemaker-executive`)
   - **C:** Both (full Crew Quality Radar + Executive/LinkedIn showcase suite)
3. **Scope & privacy:**
   - **Solo (`--authors` / local `git config`)** vs. **Team / Repo-Wide (`--all-authors`)**
   - **Privacy mode:** `auto` (fail-closed aliasing for private/unverified repos), `strict` (alias all owned repos), or `open` (explicitly public/internal workspace).

## 5-Stage End-to-End Pipeline

1. **Stage 1 — Extract Armored 4-Layer Git Telemetry (`/pacemaker-audit`)**:
   ```bash
   python3 engine/analyze_velocity.py \
     --root <repo-or-folder-1> [--root <folder-2>] \
     --out <output-dir>/data \
     [--authors "Name,email@example.com" | --all-authors] \
     [--exclude "sandbox,archive"] \
     --privacy auto \
     --verify
   ```
   - Handles single repos, multi-folder roots with overlap deduplication, empty repos (`0` commits), detached `HEAD`, shallow clones, zero remotes, non-ASCII filenames (`core.quotePath=false`), symlink escapes, and corrupted `.git` directories gracefully.
   - Computes **Subsystem / Module Concurrency** (distinct top-level code directories e.g. `src/auth`, `crates/core`, `packages/api` active per week & per day) alongside repo concurrency.
   - Reuses existing `.neckbeard.json` and `rustygraphify-out/graph.json` artifacts read-only.

2. **Stage 2 — Detect Baseline, Inflections, Quality Radar & Crew Pulse (`/pacemaker-inflection` / `/pacemaker-pulse`)**:
   ```bash
   python3 engine/compute_metrics.py \
     --telemetry <output-dir>/data/raw_telemetry.json \
     --manifest <output-dir>/data/repo_manifest.json \
     --out <output-dir>/data/metrics_story.json \
     --methodology <output-dir>/data/methodology.md \
     --pulse-out <output-dir>/data/crew_pulse.json \
     --store-out .pacemaker.json \
     --audience executive
   ```
   - Adapts cleanly for `single-repo`, `few-repos`, and `multi-repo-portfolio`, switching concurrency headlines to parallel subsystems/week for `<= 2` repos and setting honest `baseline_only` (`1.0×`) when history has `< 10` commits or `< 4` active days.
   - Evaluates the 6-signal **Crew Quality Radar** (`test_coverage_trend`, `diff_bloat_signal`, `vertical_slice_rate`, `revert_rate_signal`, `complexity_health`, `harness_roi_verdict`), emits `[PACEMAKER-PULSE]`, and atomically updates `.pacemaker.json`.

3. **Stage 3 — Hydrate Adaptive Interactive Report, Wrapped Deck & Card Plates (`/pacemaker-report`)**:
   ```bash
   node engine/build_report.mjs \
     --metrics <output-dir>/data/metrics_story.json \
     --out <output-dir> \
     --audience executive \
     --theme obsidian-brass
   ```
   - Renders the Crew Ops Quality Radar panel inside `index.html`, adapts single-repo / `baseline_only` copy cleanly across `index.html`, `wrapped.html`, and `cards.html`, supports 4 zero-purple themes + `--theme-css` + `--images-dir` + `--no-branding` (`Built with Crew · PaceMaker` default).

4. **Stage 4 — Render `2x` DPR LinkedIn Cards, LinkedIn Slideshow PDF & Verification Previews**:
   ```bash
   node engine/render_exports.mjs \
     --report-dir <output-dir> \
     --out-dir <output-dir>/exports
   ```
   - Exports `2x` DPR PNG cards and **`exports/linkedin-slideshow.pdf`** (`1080×1350`, verified `%PDF-` header & exact page count), asserting zero console errors, zero broken images, and zero card or `390px` mobile overflow.

5. **Stage 5 — Crew Ecosystem Composition (`Hipster`, `NeckBeard`, `MeasureUp`, `PropellerHead`, `EdgeLord`, `HeadHoncho`) & Independent Verification**:
   - **`[PACEMAKER->HIPSTER]`**: Auto-detect installed `Hipster` (`detectHipster()`) for custom art direction (`--theme-css` + `--images-dir`) with immutable `metrics_story.json`.
   - **`[PACEMAKER->NECKBEARD]`**: Reuse `.neckbeard.json` / `rustygraphify-out/graph.json` read-only and escalate `complexity_health` decomposition alerts.
   - Route `quality_radar` alerts to `MeasureUp` (tests/vertical slices), `PropellerHead` (diff bloat), `EdgeLord` (revert spikes), and `HeadHoncho` (delivery health).
   - Run read-only `pacemaker-auditor` verification before publishing.

## 4 Non-Negotiable Gates

- **`Reproducible-Receipt`**: Every public number traces directly to `raw_telemetry.json` and `metrics_story.json` with matching canonical SHA-256 digests.
- **`Inflection-Verified`**: Every multiplier anchors to `1.0x` self-baseline (or honest `baseline_only` on short histories) with strictly isolated pre/post windows.
- **`Privacy-Closed`**: Private/unverified repos default to aliased/redacted (`--privacy auto|strict`) and fail closed on any leak across all supplied roots.
- **`Quality-Guarded`**: Never celebrate speed without pairing test trends, diff bloat, vertical slices, revert stability, and structural complexity health.
