---
name: pacemaker
description: "Crew Quality & Velocity workflow (/pacemaker): armored git audit, Quality Radar, QoQ/YoY inflections, and styled HTML/PDF briefings."
disable-model-invocation: true
---

# PaceMaker (`/pacemaker`) — Crew Quality & Velocity Reporting Workflow

**Alter Egos:** Cadence Carl (`carl`, default) & Cadence Clara (`clara`) · **Wire Envelopes:** `[PACEMAKER-AUDIT]` & `[PACEMAKER-PULSE]` · **Store:** `.pacemaker.json`

PaceMaker turns raw git history across **1 repo, explicit repos, multiple folders, or 100+ repos** into reproducible engineering evidence across **6 review windows** and **3 purpose-built output styles** (`social`, `corporate`, `personal`) — with zero vanity metrics and fail-closed privacy.

## Step 0 — Mandatory Armored Intake (Ask All 4 Questions Before Scanning!)

**NEVER assume a single workspace root or blindly scan `$HOME`.** Before executing any scan, ALWAYS ask the user these 4 questions:

1. **Q1 — Repo / Folder Location(s):**
   - Which repo(s) or folder(s) should be analyzed? Accepts **1 single git repository** (`--root /path/to/repo`), **a few explicit repos**, **multiple separate folders** (`--root <dirA> --root <dirB>` or `--roots <p1,p2>`), or a **full workspace**. Overlapping paths and linked worktrees are deduplicated automatically. Confirm any folder/repo exclusions (`--exclude <csv>`).
2. **Q2 — Review Timeline & Comparison Baseline:**
   - What review window should be audited?
     - `--window all-time | annual | quarterly | monthly | sprint | custom`
     - Optional precision selectors (passed to `engine/analyze_velocity.py`): `--year <YYYY>`, `--quarter 2026-Q1` (shorthand `--quarter Q1 --year 2026` also accepted), or `--since <YYYY-MM-DD> --until <YYYY-MM-DD>`.
   - Comparison baseline: automatic **prior-period comparison (QoQ / YoY / MoM / SoS)** vs. an explicit self-baseline (`1.0×` pre-AI / earliest baseline).
3. **Q3 — Output Style (`--style social | corporate | personal`):**
   - **`social`** *(LinkedIn / X / Executive awareness)*:
     - Dark editorial magazine (`index.html`), native 7-slide data-visualized `1080×1350` `exports/linkedin-slideshow.pdf` (`hook_inflection` -> `takeaway_cta`), 7 `2×` DPR carousel PNGs (`2160×2700`), `1200×628` `2×` DPR hero cards, 10-chapter `wrapped.html`, Hybrid Animated Video (`video.html`, `video_spec.json`, plus `exports/video-poster.png` & `exports/linkedin-video.mp4`/`.webm` via `--include-video`), plus public-safe companion `linkedin_post_draft.md` (3 hook options, scannable executive body, First Comment A methodology note via `--social-copy-out`).
     - Fail-closed strict privacy, hash-free slides, zero internal status/jargon headlines, clickable **`Built with Crew · PaceMaker`** attribution linking to `https://thecrewis.here` — plus clickable **`https://runmaestro.ai`** when Maestro orchestration is detected or `--brand-maestro` is passed (`--no-branding` strips both).
   - **`corporate`** *(Internal KPI / QBR / Crew Ops)*:
     - Light-first boardroom dashboard (`index.html`), `corporate-deck.html`, print-ready `exports/corporate-report.pdf`, widescreen `16:9` (`1920×1080`) `exports/corporate-deck.pdf` + 5 `2×` DPR (`3840×2160`) PNG slides, `video.html` + `video_spec.json`, `exports/kpi_summary.csv`, `.pacemaker.json` pulse.
     - QoQ/YoY/MoM/SoS deltas, Complexity & Quality Radar, Risk & Technical Debt Register (oversized files, missing CI repos, `doc_to_code_sprawl_repos` `>=20` `.md` > prod files, `shell_true_calls`), internal repo names (or `--privacy strict` for external boards).
   - **`personal`** *(Private Builder Retrospective)*:
     - Warm craft journal (`index.html`), Window Wrapped (`wrapped.html`), `video.html` + `video_spec.json`, Obsidian/Notion-ready `personal_retrospective.md`.
     - Chronotype & sustainability/burnout gauge, craft evolution vs. past-self, personal bests, private self-coaching tidy list, full local fidelity clearly marked *"Personal Local Copy — Switch to `--style social` Before Sharing"*.
4. **Q4 — Scope & Privacy:**
   - **Contributor scope:** Solo (`--authors` / local `git config`) vs. Team / Repo-Wide (`--all-authors` / `--team`).
   - **Privacy posture:** Default is driven by `--style` using valid privacy modes (`auto | strict | internal | local`: `social` -> `strict` fail-closed; `corporate` -> `internal` for corporate/team internal repo names or `--privacy strict` for external boards; `personal` -> `local` for private local-only fidelity), explicitly confirmed with the user before scanning.

## 5-Stage End-to-End Pipeline

1. **Stage 1 — Extract Armored 4-Layer Git Telemetry (`/pacemaker-audit`)**:
   ```bash
   python3 engine/analyze_velocity.py \
     --root <repo-or-folder-1> [--root <folder-2>] \
     [--roots <p1,p2,...>] \
     --out <output-dir>/data \
     [--window all-time|annual|quarterly|monthly|sprint|custom] \
     [--year 2026] [--quarter 2026-Q1] \
     [--since 2026-01-01 --until 2026-03-31] \
     [--baseline-since 2025-10-01 --baseline-until 2025-12-31] \
     [--authors "Name,email@example.com" | --all-authors | --team] \
     [--exclude "sandbox,archive"] \
     [--privacy auto|strict|internal|local] \
     [--cutoff 2026-12-31T23:59:59Z] \
     --verify
   ```
   *(Pass `--window`, `--year`, `--quarter`, `--since`, `--until` ONLY to `engine/analyze_velocity.py`; shorthand `--quarter Q1 --year 2026` is also accepted.)*
   - Deduplicates overlapping roots, linked worktrees, and duplicate clones by canonical SHA; handles empty repos, shallow clones, detached `HEAD`, zero remotes, non-ASCII filenames (`core.quotePath=false`), symlink escapes, and corrupted `.git` checkouts gracefully.
   - Computes **Subsystem / Module Concurrency** (`src/auth`, `crates/core`, `packages/api` active per week & per day), probes **Risk & Technical Debt** (oversized files, missing CI repos, `doc_to_code_sprawl_repos` `>=20` `.md` > prod files, `shell_true_calls`), detects **Maestro** orchestration signals, and reuses `.neckbeard.json` / `.crew/graph.json` (with read-only `.propellerhead-graph/graph.json` / `rustygraphify-out/graph.json` fallback) read-only.

2. **Stage 2 — Compute Baseline, Window Deltas, Quality Radar & Crew Pulse (`/pacemaker-inflection` / `/pacemaker-pulse`)**:
   ```bash
   python3 engine/compute_metrics.py \
     --telemetry <output-dir>/data/raw_telemetry.json \
     --manifest <output-dir>/data/repo_manifest.json \
     --out <output-dir>/data/metrics_story.json \
     --methodology <output-dir>/data/methodology.md \
     --pulse-out <output-dir>/data/crew_pulse.json \
     --store-out .pacemaker.json \
     --style social|corporate|personal \
     [--social-copy-out <output-dir>/linkedin_post_draft.md] \
     [--csv-out <output-dir>/exports/kpi_summary.csv] \
     [--journal-out <output-dir>/personal_retrospective.md] \
     [--audience executive|technical]
   ```
   *(Optional `--audience` defaults to `technical` for `corporate` and `executive` for `social|personal` in both `compute_metrics.py` and `build_report.mjs`.)*
   - Adapts for `single-repo`, `few-repos`, and `multi-repo-portfolio`; sets honest `baseline_only` (`1.0×`) when history has `< 10` commits or `< 4` active days.
   - Computes automatic prior-period **QoQ / YoY / MoM / SoS** comparisons (reading window bounds embedded in `raw_telemetry.json`) alongside the 6-signal **Crew Quality Radar**, 100% public-safe LinkedIn companion copy (`--social-copy-out` writes `linkedin_post_draft.md` with 3 hook options, scannable executive body, and First Comment A methodology note), Corporate Risk & Technical Debt Register (`--csv-out` writes `kpi_summary.csv`), and Personal chronotype / sustainability / craft-evolution retrospective (`--journal-out` writes `personal_retrospective.md`); emits `[PACEMAKER-PULSE]` and atomically updates `.pacemaker.json`.

3. **Stage 3 — Hydrate Style-Matched Report Suite (`/pacemaker-report`)**:
   ```bash
   node engine/build_report.mjs \
     --metrics <output-dir>/data/metrics_story.json \
     --out <output-dir> \
     --style social|corporate|personal \
     [--audience executive|technical] \
     [--theme obsidian-brass|alabaster-editorial|blueprint-cobalt|forest-copper] \
     [--theme-css <custom.css>] [--images-dir <studio-photos-dir>] \
     [--brand-maestro] [--title <string>] \
     [--video-spec <path>] [--video-seed <seed|random>] \
     [--video-format landscape|square|portrait|reels] \
     [--video-fps <15..60>] [--video-scene-sec <2..18>] \
     [--no-branding]
   ```
   - Always emits Hybrid Animated Video artifacts (`video.html` + `video_spec.json`) alongside style-matched HTML pages.

4. **Stage 4 — Render Style-Matched Exports & Verification Previews**:
   ```bash
   node engine/render_exports.mjs \
     --report-dir <output-dir> \
     [--out-dir <output-dir>/exports] \
     [--style auto|social|corporate|personal] \
     [--dpr <1..4>] [--chrome <path>] \
     [--include-slideshow] [--include-video] [--force-private-video] \
     [--video-fps <15..60>] [--video-duration-scale <0.08..1.0>]
   ```
   *(Defaults `--style auto` from the hydrated report metadata; every export run writes `export_manifest.json`, and `--include-video` emits `video-poster.png` + `linkedin-video.mp4`/`.webm`.)*
   - **`social`**: `2×` DPR `1200×628` hero cards + 7 `2×` DPR carousel PNGs (`2160×2700`) + 7-slide data-visualized, hash-free `1080×1350` `exports/linkedin-slideshow.pdf` + `export_manifest.json` + verification previews (plus `video-poster.png` & `linkedin-video.mp4`/`.webm` with `--include-video`; `linkedin_post_draft.md` is generated by `engine/compute_metrics.py --social-copy-out`).
   - **`corporate`**: `corporate-deck.html`, print-ready `exports/corporate-report.pdf`, `16:9` (`1920×1080`) `exports/corporate-deck.pdf` + 5 `2×` DPR (`3840×2160`) PNG slides, `export_manifest.json`, and verification previews (plus optional `--include-slideshow` / `--include-video`; `kpi_summary.csv` is generated by `engine/compute_metrics.py --csv-out`).
   - **`personal`**: verified warm craft journal (`index.html`), Window Wrapped (`wrapped.html`), `export_manifest.json`, and verification previews stamped with the local-only banner (plus optional `--include-slideshow` / `--include-video`; `personal_retrospective.md` is generated by `engine/compute_metrics.py --journal-out`).
   - Asserts zero console errors, zero broken images, zero card overflow, and zero `390px` mobile horizontal overflow.

5. **Stage 5 — Crew Composition & Independent Red-Team Verification**:
   - **`[PACEMAKER->HIPSTER]`**: Auto-detect installed `Hipster` (`detectHipster()`) for visual theme/photography overhauls (`--theme-css` + `--images-dir`) while locking `metrics_story.json` immutable.
   - **`[PACEMAKER->NECKBEARD]`**: Reuse `.neckbeard.json` / `.crew/graph.json` (`crew-graph`, with read-only `.propellerhead-graph/graph.json` / `rustygraphify-out/graph.json` fallback) read-only and escalate `complexity_health` decomposition targets. Solo graph builds use `crew-graph build --json --owner pacemaker --respect-owner`; when `$CREW_CONFIG_DIR/graph-owner.json` sets `owner: "crew-flashmob"`, defer graph rebuilds to `crew-flashmob graph refresh`.
   - **Micro-Spark**: Gate `CREW_MICROSPARK!=off/0`, `CREW_MICROSPARK_STANDALONE!=0`, `microspark.json` (`personas.pacemaker`; `crew-flashmob microspark persona-contract|toggle --persona pacemaker`); 0-tok skip if off/trivial/no CLI. When (Wave 1/2): roadmap sequencing, de-risking large launches, slice ordering. How: 1 zero-tool check (20% slice->80% learning, reversible doors) -> 1-3 `SPARK_HYPOTHESIS | id=SPK-## | breaks=A#|none | target= | hypothesis= | check=` on gaps.
   - **Crew & Maestro Attribution**: All branded outputs link to `https://thecrewis.here`, adding `Built with Crew · PaceMaker + Maestro` linking to `https://runmaestro.ai` when Maestro orchestration is detected in telemetry or `--brand-maestro` is passed (`--no-branding` strips both).
   - Route `quality_radar` alerts to `MeasureUp`, `PropellerHead`, `EdgeLord`, and `HeadHoncho`; run read-only `pacemaker-auditor` verification before sharing.

## 4 Non-Negotiable Gates

- **`Reproducible-Receipt`**: Every number traces directly to `raw_telemetry.json` and `metrics_story.json` with canonical SHA-256 digests.
- **`Inflection-Verified`**: Every multiplier anchors to `1.0×` self-baseline (or honest `baseline_only`) and window-isolated QoQ/YoY/MoM/SoS comparisons.
- **`Privacy-Closed`**: Style-driven privacy defaults (`social` = strict fail-closed; `corporate` = internal or `--privacy strict` for external boards; `personal` = explicitly labeled local copy) with zero leaks across all supplied roots.
- **`Quality-Guarded`**: Never celebrate speed without pairing test trends, diff bloat, vertical slices, revert stability, structural complexity, and risk/debt visibility.

## Git Commits & Release Discipline (Mandatory)

- **`Crew:` Git Commit Trailer**: Every git commit made by PaceMaker MUST end with the single-line `Crew:` trailer (`Crew: PaceMaker <https://thecrewis.here/pacemaker>`, or `plan.gitTrailer` during a FlashMob run), skipped ONLY if explicitly opted out via `CREW_GIT_TRAILERS=0` or `"gitTrailers": false`.
- **Structured Commit Notes**: Every git commit MUST include a clear subject line plus a concise bulleted body describing what changed and how it was verified, followed by the `Crew:` trailer (never bare one-line commits without context).
- **Explicit Release Notes**: Every tag / GitHub Release MUST include explicit written Markdown release notes (`gh release create vX.Y.Z --title "vX.Y.Z" --notes "..."` or `--notes-file`) covering `## What's Changed`, highlights, commits included, verification results, and a `**Full Changelog**` compare link. **NEVER** rely on `gh release create --generate-notes` alone (GitHub omits direct-to-main commits and produces empty 1-line changelog links).
