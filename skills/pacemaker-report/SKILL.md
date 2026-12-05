---
name: pacemaker-report
description: "Hydrate and export social, corporate, and personal PaceMaker reports: 1080x1350 LinkedIn PDFs, 16:9 decks, hero cards, and craft journals."
disable-model-invocation: true
---

# PaceMaker Report (`/pacemaker-report`)

Use this skill to hydrate style-matched static report suites and export verified PDFs, `2×` DPR PNGs, and verification previews (paired with `engine/compute_metrics.py --social-copy-out` / `--csv-out` / `--journal-out` for `linkedin_post_draft.md`, `kpi_summary.csv`, and `personal_retrospective.md`).

## Step 0: Armored Intake (Paths, Timeline, Output Style, Scope)

Before hydrating or exporting a report (or triggering an upstream telemetry audit), **ALWAYS confirm all 4 intake decisions** with the user (never assume a single workspace root or scan `$HOME`):

1. **Q1 — Repo / Folder Location(s):** Single repo (`--root /path/to/repo`), explicit repos, multiple folders (`--root <dirA> --root <dirB>` / `--roots <p1,p2>`), or full workspace, plus optional `--exclude <csv>`.
2. **Q2 — Review Window & Comparison Baseline:** `--window all-time | annual | quarterly | monthly | sprint | custom`, optional `--year <YYYY>`, `--quarter 2026-Q1` (shorthand `--quarter Q1 --year 2026` also accepted), `--since <YYYY-MM-DD> --until <YYYY-MM-DD>`, and automatic prior-period comparison (**QoQ / YoY / MoM / SoS**) vs. explicit baseline (`--baseline-since`/`--baseline-until` or `1.0×` self-baseline).
3. **Q3 — Output Style (`--style social | corporate | personal`):**
   - `social`: dark editorial magazine, 7-slide data-visualized hash-free `1080×1350` `linkedin-slideshow.pdf`, 7 `2×` DPR carousel PNGs (`2160×2700`), `1200×628` `2×` DPR hero cards, `wrapped.html`, `video.html` + `video_spec.json`, companion `linkedin_post_draft.md` (from `compute_metrics.py --social-copy-out`), fail-closed strict privacy.
   - `corporate`: light-first boardroom dashboard, `corporate-deck.html`, `corporate-report.pdf`, widescreen `16:9` (`1920×1080`) `corporate-deck.pdf` + 5 `2×` DPR (`3840×2160`) PNG slides, `video.html` + `video_spec.json`, plus `kpi_summary.csv` (from `compute_metrics.py --csv-out`) and `.pacemaker.json` pulse.
   - `personal`: warm craft journal (`index.html`), Window Wrapped (`wrapped.html`), `video.html` + `video_spec.json`, plus Obsidian/Notion-ready `personal_retrospective.md` (from `compute_metrics.py --journal-out`), marked *"Personal Local Copy — Switch to `--style social` Before Sharing"*.
4. **Q4 — Scope & Privacy:** Solo (`--authors`) vs. Team (`--all-authors` / `--team`), with style-driven privacy mode confirmed (`auto | strict | internal | local`: `strict` for `social`/external boards, `internal` for corporate/team internal repo names, `local` for personal local-only fidelity).

## Step 1: Hydrate Static Report Suite

```bash
node engine/build_report.mjs \
  --metrics <output-dir>/data/metrics_story.json \
  --out <output-dir> \
  --style social|corporate|personal \
  [--audience executive|technical] \
  [--theme obsidian-brass|alabaster-editorial|blueprint-cobalt|forest-copper] \
  [--theme-css <custom.css>] \
  [--images-dir <optional-studio-photos-dir>] \
  [--photos <dir>] \
  [--brand-maestro] \
  [--title <string>] \
  [--video-spec <path>] \
  [--video-seed <seed|random>] \
  [--video-format landscape|square|portrait|reels] \
  [--video-fps <15..60>] \
  [--video-scene-sec <2..18>] \
  [--no-branding]
```

## 3 Purpose-Built Output Styles

| Style | Visual Posture & Privacy | Generated Artifacts | Key Features & Attribution |
|---|---|---|---|
| **`social`** *(LinkedIn / X / Executive awareness)* | Dark editorial magazine (`obsidian-brass` default), fail-closed strict privacy, **hash-free 7-slide carousel** | `index.html`, `wrapped.html`, `cards.html`, `video.html`, `video_spec.json`, 7-slide `exports/linkedin-slideshow.pdf` (`1080×1350`), 7 `2×` DPR carousel PNGs (`2160×2700`), `1200×628` (`2400×1256` `2×` DPR) hero cards, `exports/export_manifest.json`, optional `exports/video-poster.png` + `exports/linkedin-video.mp4\|.webm` (`--include-video`), plus public-safe `linkedin_post_draft.md` (from `engine/compute_metrics.py --social-copy-out`) | Bespoke data visual per slide, zero internal status/jargon headlines, clickable **`Built with Crew · PaceMaker`** linking to `https://thecrewis.here` — plus clickable **`https://runmaestro.ai`** when Maestro orchestration is detected or `--brand-maestro` is passed (`--no-branding` scrubs both). |
| **`corporate`** *(Internal KPI / QBR / Crew Ops)* | Light-first boardroom dashboard (`alabaster-editorial` default), `--privacy internal` repo names (or `--privacy strict` for external boards) | `index.html`, `corporate-deck.html`, `video.html`, `video_spec.json`, print-ready `exports/corporate-report.pdf`, widescreen `16:9` (`1920×1080`) `exports/corporate-deck.pdf` + 5 `2×` DPR (`3840×2160`) PNG slides, `exports/export_manifest.json`, optional `exports/video-poster.png` + `exports/linkedin-video.mp4\|.webm` (`--include-video`), plus `kpi_summary.csv` (from `engine/compute_metrics.py --csv-out`) & `.pacemaker.json` pulse | QoQ/YoY/MoM/SoS deltas, 6-signal Complexity & Quality Radar, **Risk & Technical Debt Register** (oversized files, missing CI repos, `doc_to_code_sprawl_repos`, `shell_true_calls`), print/boardroom typography, clickable `https://thecrewis.here` attribution (+ `https://runmaestro.ai` when Maestro detected/`--brand-maestro`; `--no-branding` scrubs both). |
| **`personal`** *(Private Builder Retrospective)* | Warm craft journal (`obsidian-brass` default), `--privacy local` full local fidelity clearly marked *"Personal Local Copy — Switch to `--style social` Before Sharing"* | `index.html` (warm craft journal), `wrapped.html` (Window Wrapped), `video.html`, `video_spec.json`, `exports/export_manifest.json`, optional `exports/video-poster.png` + `exports/linkedin-video.mp4\|.webm` (`--include-video`), plus Obsidian/Notion-ready `personal_retrospective.md` (from `engine/compute_metrics.py --journal-out`) | Chronotype & sustainability/burnout gauge, craft evolution vs. past-self, personal bests, private self-coaching tidy list, clickable `https://thecrewis.here` attribution (+ `https://runmaestro.ai` when Maestro detected/`--brand-maestro`; `--no-branding` scrubs both). |

All HTML outputs are 100% self-contained (`file://`-compatible), zero external CDN dependencies, zero-purple palette (`>= 4.80:1` WCAG AA contrast), and `390px` mobile zero-overflow verified.

## 7-Slide Executive LinkedIn Carousel Contract (`1080×1350`)

When building `--style social`, `cards.html` and `exports/linkedin-slideshow.pdf` MUST implement this exact 7-slide visual and narrative architecture:

1. **Slide 1 (`hook_inflection` — Executive Hook + Monthly Trajectory Sparkline):** Big YoY or inflection lift (e.g., `12.7× YoY`) + before/after pace + monthly shipping bar/sparkline visual + 4 crisp KPIs.
2. **Slide 2 (`yoy_comparison` — Apples-to-Apples Before vs. After Bars):** 4 horizontal proportional comparison bars (`Prior Period` vs. `Current Window`: Daily Pace, Weekly Output, Active Products/Subsystems, Strict Code Added) with delta badges.
3. **Slide 3 (`quality_proof` — Speed Without Rot 2×2 Proof Grid):** 4 high-contrast before -> after quality delta proof cards (Test Coverage `+X pts`, Median/p90 Diff Tightness `-Y%`, Rollback/Revert Rate `N× safer`, Vertical Slices Code+Tests Together).
4. **Slide 4 (`parallel_concurrency` — Wins Showcase):** `wins_showcase` visual with 4 personal+scale milestone win tiles (**Peak Shipping Day**, **Longest Shipping Streak**, **Parallel Delivery Peak**, **Biggest Refactor/Cleanup**) + highlight strip. *(Horizontal `concurrency_bars` is rendered on Corporate Slide 5 `corp_portfolio_bandwidth`.)*
5. **Slide 5 (`workflow_leverage` — Workflow Inflection & AI Leverage):** `stage_bars` multi-stage acceleration bars (`Prior Baseline 1.0×` -> `Pre-Inflection` -> `Post-Inflection Peak`) + **Builder Rhythm / Peak 4h Flow** + **AI-Assisted Craft** proof cards.
6. **Slide 6 (`stack_and_cadence` — Production Stack & Cadence):** `language_stack` proportional stacked language composition bar (e.g., Rust / TypeScript / JavaScript) + **Typed Share**, **Code Retention/Survival**, and **Upstream OSS** (or **Longest Streak**) callouts.
7. **Slide 7 (`takeaway_cta` — Executive Synthesis & Takeaway CTA):** 4-row summary scorecard + punchy leadership takeaway + clickable `https://thecrewis.here` attribution banner (expanding to `Built with Crew · PaceMaker + Maestro · runmaestro.ai` linking `https://runmaestro.ai` when Maestro is detected or `--brand-maestro` is passed; `--no-branding` scrubs both).

### Hard LinkedIn Anti-Slop & Jargon Ban Rules (Non-Negotiable)

- **NEVER** render internal operational status labels (`WATCH`, `ALERT`, `HEALTHY`, `GREEN`, `AMBER`) as a giant hero headline stat on LinkedIn slides.
- **NEVER** use unexplained shorthand jargon like `(LB)`, `LOC/fn`, `non-merge`, or raw git plumbing terms on social slides — translate to plain executive English (`AI-Assisted Commits`, `Tighter Diffs`, `Automated Tests`, `Rollbacks`).
- **NEVER** ship blank/empty-middle slides that only show a title + 1 sentence over a repeated photo — every slide MUST contain a bespoke data visualization (chart, proportional bars, 2×2 delta proof grid, stacked composition bar, or executive summary table).
- **NEVER** put SHA-256 hashes or cryptographic receipt stamps on LinkedIn slides (keep hashes in Technical Appendix / First Comment A only).
- **Consistent Denominator Discipline:** Keep YoY comparison metrics and post-inflection metrics clearly labeled and never contradict Slide 1 vs. Slide 3. Keep FTE claims conservative or let verifiable YoY multipliers & active-product counts lead.

## Step 2: Export Style-Matched PDFs, `2×` DPR PNGs & Run Browser Health Audit

```bash
node engine/render_exports.mjs \
  --report-dir <output-dir> \
  [--out-dir <output-dir>/exports] \
  [--style auto|social|corporate|personal] \
  [--dpr <1..4>] \
  [--chrome <path>] \
  [--include-slideshow] \
  [--include-video] \
  [--force-private-video] \
  [--video-fps <15..60>] \
  [--video-duration-scale <0.08..1.0>]
```

- Uses headless Chrome/Chromium via `--remote-debugging-pipe` (zero debug port collisions, zero external npm dependencies); `--style` defaults to `auto` (read from hydrated report metadata), and every run emits `exports/export_manifest.json` (plus `exports/video-poster.png` + `exports/linkedin-video.mp4`/`.webm` when `--include-video` is passed).
- **`social`**: Emits `2×` DPR PNG hero cards (`2400×1256` landscape), 7 `2×` DPR carousel PNGs (`2160×2700`), and 7-slide **`exports/linkedin-slideshow.pdf`** (`1080×1350`, zero margins, verified `%PDF-` header, exact 7-page count, hash-free, bespoke data visual on every slide). (Generate 100% public-safe **`linkedin_post_draft.md`** — 3 hook options, scannable executive body, and First Comment A methodology note — in Stage 2 via `engine/compute_metrics.py --social-copy-out <output-dir>/linkedin_post_draft.md`.)
- **`corporate`**: Emits print-ready **`exports/corporate-report.pdf`**, widescreen `16:9` (`1920×1080`) **`exports/corporate-deck.pdf`** + 5 `2×` DPR (`3840×2160`) PNG slides from `corporate-deck.html` (verified `%PDF-` header & page count), and browser verification previews; pass `--include-slideshow` (with `--privacy strict` for public sharing) to also emit the light-editorial 7-slide `1080×1350` **`exports/linkedin-slideshow.pdf`** (`corp_velocity_headline` -> `corp_executive_summary`: `corp_velocity_headline`, `corp_value_economics`, `corp_kpi_scorecard`, `corp_toolchain_roi`, `corp_portfolio_bandwidth`, `corp_risk_governance`, `corp_executive_summary`) paired with `--social-copy-out`. (Generate RFC-4180 **`kpi_summary.csv`** in Stage 2 via `engine/compute_metrics.py --csv-out <path>`.)
- **`personal`**: Verifies warm craft journal (`index.html`), Window Wrapped (`wrapped.html`), and browser verification previews with local-only banner intact (`--privacy local`); pass `--include-slideshow` (with `--privacy strict` for public sharing) to also emit the 7-slide `1080×1350` personal performance & craft **`exports/linkedin-slideshow.pdf`** (`personal_rhythm` -> `personal_action_plan`: `personal_rhythm`, `personal_focus_habits`, `personal_commit_dna`, `personal_wins`, `personal_craft_growth`, `personal_improvement_areas`, `personal_action_plan`, featuring 24h chronotype & peak 4h flow window, commit sizing DNA, personal bests, and honest energy pacing — zero FTE claims) paired with `--social-copy-out`. (Generate Obsidian/Notion-ready **`personal_retrospective.md`** in Stage 2 via `engine/compute_metrics.py --journal-out <path>`.)
- Enforces zero console/page errors, zero broken images, zero card overflow, and zero `390px` mobile horizontal overflow (exits non-zero on failure).

## Step 3: Hybrid Animated Video Output (`video.html` + `exports/linkedin-video.mp4`)

PaceMaker generates an interactive, recordable animated HTML5 Canvas video (`video.html`) for every build and can export a LinkedIn-ready `.mp4` (or `.webm`) video via `engine/render_exports.mjs --include-video`:

1. **Model-Independent Procedural Mode (Zero LLM / Zero API / Zero `ffmpeg` Required):**
   - Pass `--video-seed random|<seed>` and `--video-format landscape|square|portrait|reels` (default `landscape` `1920×1080` 16:9 for edge-to-edge LinkedIn feed playback with zero black bars; `1080×1080`, `1080×1350`, and `1080×1920` also supported) to `engine/build_report.mjs`.
   - `engine/video_spec.mjs` procedurally composes curated zero-purple palettes, 6 generative animated canvas backdrops (`topographic-contours`, `orbital-telemetry`, `isometric-pulse-grid`, `kinetic-beams`, `horizon-waveform`, `editorial-rings`), and 4 motion choreographies (`editorial-glide`, `kinetic-punch`, `blueprint-draft`, `magazine-cut`) while keeping every metric in `metrics_story.json` 100% immutable.
   - `engine/render_exports.mjs --include-video` uses deterministic frame stepping + `ffmpeg` (H.264 `yuv420p` `+faststart`) when `ffmpeg` is installed, and automatically falls back to zero-dependency native Chromium `MediaRecorder` (`video/mp4;codecs=avc1` / `video/webm;codecs=vp9`) when `ffmpeg` is absent.
   - Fail-closed privacy guard: `--include-video` refuses to export `exports/linkedin-video.mp4` on `public_share_safe=false` reports unless `--force-private-video` is explicitly passed.
2. **Capable-Model Hybrid Creative Direction (`--video-spec <path.json>`):**
   - Whenever running inside a capable agent/LLM session (or with `[PACEMAKER->HIPSTER]`), inspect `<output-dir>/data/metrics_story.json` and author a bespoke `video_spec.json` tailored to the user's story (custom zero-purple `palette`, `backdrop`, custom declarative vector `motifs` — `ring`, `arc`, `grid`, `beam`, `dots`, `polyline`, `badge-seal` — `choreography`, `sceneOverrides`, and tailored `intro`/`outro` headlines).
   - Pass `--video-spec <path/to/video_spec.json>` to `engine/build_report.mjs`. `engine/video_spec.mjs` validates and sanitizes the spec fail-closed (rejecting purple hues, 64-hex hashes, home paths, internal status words, and `FTE` mentions in `personal` style) while guaranteeing zero numbers from `metrics_story.json` can ever be altered.

## Step 4: Optional `[PACEMAKER->HIPSTER]` Visual Theme & Motion Overhaul

When `detectHipster()` confirms `Hipster` is installed, hand off art direction, custom typography, bespoke `video_spec.json` motion specs, and studio photography to `Hipster` while locking `metrics_story.json` read-only:

```text
[PACEMAKER->HIPSTER]
Immutable Data: <output-dir>/data/metrics_story.json (metrics_story_sha256:<sha>)
Style: <social|corporate|personal>
Deliverables: custom theme stylesheet (--theme-css) + optional bespoke video_spec.json (--video-spec) + optional photography (--images-dir)
Constraint: Preserve all audited numbers, bespoke 7-slide social data visualizations (zero empty-middle slides, zero SHA hashes, zero internal status/jargon headlines), WCAG AA contrast (>= 4.80:1), zero 390px overflow, and target PDF/video geometry (1080x1350 social, 1080x1920 reels, or 1920x1080 16:9 corporate).
```
