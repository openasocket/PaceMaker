<p align="center">
  <img src="assets/logo-dark.png" width="200" alt="PaceMaker (Cadence Clara / Cadence Carl) — Crew Quality & Velocity Reporting Agent">
</p>

<h1 align="center">PaceMaker — Cadence Carl / Cadence Clara (`v0.4.2`)</h1>

<p align="center">
  <em>Crew's Quality &amp; Velocity Reporting Agent: armored from 1 single git repo to multiple folders to 100+ repos across 6 review windows (<code>all-time</code>, <code>annual</code>, <code>quarterly</code>, <code>monthly</code>, <code>sprint</code>, <code>custom</code>) and 3 purpose-built output styles (<code>social</code>, <code>corporate</code>, <code>personal</code>) — across all 10 AI coding harnesses.</em>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/badge-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/badge.svg">
    <img src="assets/badge-dark.svg" width="468" height="32" alt="PaceMaker Verified: Reproducible · Fail-Closed · Quality-Guarded">
  </picture>
</p>

<p align="center">
  <img src="assets/hero-dual-dark.png" width="760" alt="Cadence Carl and Cadence Clara — PaceMaker Dual Persona Banner">
</p>

## Step 0 — Mandatory 4-Question Armored Intake

Before scanning any repository, PaceMaker **always** confirms four decisions (never assuming a single workspace root or scanning `$HOME`):

1. **Q1 — Repo / Folder Location(s):** 1 single repo, a few explicit repos, multiple folders, or a full workspace (`--root` / `--roots`, `--exclude`).
2. **Q2 — Review Timeline & Comparison Baseline:** `--window all-time | annual | quarterly | monthly | sprint | custom`, optional `--year`, `--quarter`, `--since`/`--until`, and automatic prior-period **QoQ / YoY / SoS** comparison vs. explicit `1.0×` baseline.
3. **Q3 — Output Style (`--style social | corporate | personal`):** Pick the exact deliverable suite for your audience.
4. **Q4 — Scope & Privacy:** Solo (`--authors`) vs. Team (`--all-authors`), with style-driven privacy defaults explicitly confirmed before write.

## 3 Purpose-Built Output Styles (`v0.3.0`)

| Style | Audience & Visual Posture | Deliverables | Privacy & Attribution |
|---|---|---|---|
| **`social`** | LinkedIn / X / Executive awareness · Dark editorial magazine | `index.html`, 10-chapter `wrapped.html`, 7-slide data-visualized hash-free `1080×1350` `exports/linkedin-slideshow.pdf`, `1200×628` `2×` DPR hero cards, public-safe `linkedin_post_draft.md` (3 hooks, executive body & First Comment A via `--social-copy-out`) | Fail-closed strict privacy, hash-free slides with bespoke data visual per slide & zero internal jargon, **`Built with Crew · PaceMaker`** (or clickable **`Built with Crew · PaceMaker + Maestro · runmaestro.ai`** linking to `https://runmaestro.ai` when Maestro orchestration is detected; `--no-branding` opt-out) |
| **`corporate`** | Internal KPI / QBR / Crew Ops · Light-first boardroom dashboard | `index.html`, print-ready `exports/corporate-report.pdf`, widescreen `16:9` (`1920×1080`) `exports/corporate-deck.pdf`, `exports/kpi_summary.csv`, `.pacemaker.json` pulse, plus optional light-editorial 7-slide `1080×1350` `exports/linkedin-slideshow.pdf` (`--include-slideshow`) & `linkedin_post_draft.md` (`--social-copy-out`) | QoQ/YoY deltas, Complexity & Quality Radar, Risk & Technical Debt Register (oversized files, missing CI repos); internal repo names or `--privacy strict` for external boards & public LinkedIn QBR sharing |
| **`personal`** | Private Builder Retrospective & Public Craft Insights · Warm craft journal | `index.html` (warm craft journal), `wrapped.html` (Window Wrapped), Obsidian/Notion-ready `personal_retrospective.md`, plus optional 7-slide `1080×1350` individual performance & work-rhythm `exports/linkedin-slideshow.pdf` (`--include-slideshow`) & `linkedin_post_draft.md` (`--social-copy-out`) | 24-hour chronotype & peak 4h flow window, commit sizing DNA, craft evolution vs. past-self, personal bests, honest energy/sustainability pacing; `--privacy local` stamped *"Local Personal Copy"* or `--privacy strict` for public LinkedIn sharing (zero FTE claims) |

## Quick Start

### 1. Run End-to-End Across Any Window & Output Style

```bash
# Stage 1: Armored 4-layer SHA-deduplicated telemetry (1 repo, repeatable --root, or --roots)
python3 engine/analyze_velocity.py \
  --root /path/to/single-repo-or-folder-a \
  --root /path/to/folder-b \
  --out ./out/data \
  --window quarterly --quarter 2026-Q1 \
  --privacy internal \
  --verify
# Add --all-authors for team/repo-wide health mode, and --exclude "archive,sandbox" to skip folders
# Window presets (passed to analyze_velocity.py only): --window all-time | annual | quarterly | monthly | sprint | custom
# Canonical quarterly syntax: --window quarterly --quarter 2026-Q1 (shorthand --quarter Q1 --year 2026 also accepted)
# Privacy modes: auto | strict (public-safe) | internal (corporate/team) | local (personal local-only)

# Stage 2: Prior-period QoQ/YoY/SoS & 1.0x baseline inflection + 6-signal Quality Radar + .pacemaker.json + Social Copy/CSV/Journal
python3 engine/compute_metrics.py \
  --telemetry ./out/data/raw_telemetry.json \
  --manifest ./out/data/repo_manifest.json \
  --out ./out/data/metrics_story.json \
  --methodology ./out/data/methodology.md \
  --pulse-out ./out/data/crew_pulse.json \
  --store-out .pacemaker.json \
  --style corporate \
  --csv-out ./out/exports/kpi_summary.csv \
  --audience executive
# For --style social, pass --social-copy-out ./out/linkedin_post_draft.md (3 hook options, scannable executive body & First Comment A methodology note; 100% public-safe)
# For --style personal, pass --journal-out ./out/personal_retrospective.md

# Stage 3: Hydrate style-matched static report suite (--style social | corporate | personal)
node engine/build_report.mjs \
  --metrics ./out/data/metrics_story.json \
  --out ./out \
  --style corporate \
  --audience executive

# Stage 4: Export style-matched PDFs (linkedin-slideshow.pdf, corporate-report.pdf, corporate-deck.pdf), 2x DPR PNGs & previews
node engine/render_exports.mjs \
  --report-dir ./out \
  --out-dir ./out/exports \
  --style corporate
```

- Swap `--style social` (with `--privacy strict`) for dark editorial 7-slide `1080×1350` `exports/linkedin-slideshow.pdf` (`hook_inflection` -> `takeaway_cta`) + `1200×628` hero cards + `wrapped.html` + public-safe `linkedin_post_draft.md` (from `compute_metrics.py --social-copy-out`).
- Swap `--style corporate` (with `--privacy internal`, or `--privacy strict` for external boards / public LinkedIn) for light-first `exports/corporate-report.pdf` + `16:9` (`1920×1080`) `exports/corporate-deck.pdf` + `exports/kpi_summary.csv` (add `--include-slideshow` + `--social-copy-out` for the light-editorial 7-slide `1080×1350` corporate LinkedIn deck & post draft).
- Swap `--style personal` (with `--privacy local` for private reflection, or `--privacy strict` for public LinkedIn sharing) for warm craft journal `index.html` + `wrapped.html` + Obsidian/Notion-ready `personal_retrospective.md` (add `--include-slideshow` + `--social-copy-out` for the 7-slide `1080×1350` personal performance, chronotype, commit-sizing DNA & energy pacing LinkedIn deck).

### Hybrid Animated Video Output (`video.html` + `exports/linkedin-video.mp4`)

Every build also generates an interactive, recordable HTML5 Canvas video (`video.html`) and can export a LinkedIn-ready `.mp4` (plus `exports/video-poster.png`) via `--include-video`:

- **Model-Independent Procedural Mode (Zero LLM / Zero API / Zero `ffmpeg` Required):** Pass `--video-seed random|<seed>` and `--video-format landscape|square|portrait|reels` (default `landscape` `1920×1080` 16:9 for edge-to-edge LinkedIn playback with zero side black bars; `1080×1080`, `1080×1350`, or `1080×1920` also supported) to `engine/build_report.mjs`, then run `engine/render_exports.mjs --include-video`. Uses `ffmpeg` H.264 when available and automatically falls back to native Chromium `MediaRecorder` (`video/mp4;codecs=avc1` / `video/webm;codecs=vp9`).
- **Capable-Model Hybrid Creative Direction (`--video-spec <file.json>`):** When running inside a capable LLM/agent session (or `[PACEMAKER->HIPSTER]`), author a bespoke `video_spec.json` with custom zero-purple palette tokens, generative canvas backdrop, custom vector `motifs`, per-scene transition choreography, and tailored intro/outro copy — validated fail-closed by `engine/video_spec.mjs` while keeping verified numbers in `metrics_story.json` 100% immutable.

### 2. Install Across All 10 AI Coding Harnesses

```bash
# Preview detected harnesses without writing files
node scripts/install-all.js --dry-run

# Sync all detected harnesses (Antigravity defaults to 1x skills mode)
node scripts/install-all.js

# Sync a specific harness (e.g., Cursor CLI)
node scripts/install-all.js --only=cursor-cli
```

## 6 Bundled Skills

| Skill | Purpose |
|---|---|
| `pacemaker` | Master workflow with Mandatory 4-Question Armored Intake (paths, timeline window & baseline, output style `social\|corporate\|personal`, scope & privacy) |
| `pacemaker-pulse` | Fast Crew Quality & Velocity Health Radar (`[PACEMAKER-PULSE]` + `.pacemaker.json` + Risk/Tech-Debt hotspots + Crew persona alerts) |
| `pacemaker-audit` | Armored 1-to-100+ repo 4-layer git telemetry, 6 window presets, subsystem concurrency, `--all-authors`, `.neckbeard.json` reuse, Maestro detection, fail-closed privacy |
| `pacemaker-inflection` | Adaptive `single-repo` / `few-repos` / `multi-repo-portfolio` analytics, QoQ/YoY/SoS & `1.0×` baseline or `baseline_only`, Quality Radar, Risk Register, and Personal craft/burnout metrics |
| `pacemaker-report` | 3-style report & export builder (`social` 7-slide data-visualized `1080×1350` Slideshow PDF + `1200×628` cards + `linkedin_post_draft.md`, `corporate` report + `16:9` deck + CSV, `personal` craft journal + `personal_retrospective.md`) |
| `pacemaker-executive` | Plain-English C-suite & boardroom framing (7-slide LinkedIn carousel contract, hard anti-slop & jargon bans, `--social-copy-out` post draft + First Comment A CTO receipt, and `corporate` QBR packs with QoQ/YoY deltas & Risk Register) |

## 10-Harness Compatibility Matrix

| # | Harness | Config / Manifests | Sync Target |
|---|---|---|---|
| 1 | **Claude Code** | `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `hooks/claude-hooks.json` | `~/.claude/plugins/{marketplaces,cache}/pacemaker` |
| 2 | **OpenAI Codex** | `.codex-plugin/plugin.json`, `skills/*/agents/openai.yaml` | `~/.codex/plugins/cache/pacemaker/pacemaker/<ver>` |
| 3 | **Grok CLI** | `.grok-plugin/marketplace.json` | `~/.grok/installed-plugins/pacemaker-local` |
| 4 | **Antigravity CLI** | `plugin.json`, `AGENTS.md`, `skills/` (`--antigravity-mode=skills` 1× default) | `~/.gemini/config/plugins/pacemaker` |
| 5 | **Gemini CLI** | `gemini-extension.json`, `AGENTS.md` | `~/.gemini/extensions/pacemaker` |
| 6 | **GitHub Copilot CLI** | `.github/plugin/plugin.json`, `.github/copilot-instructions.md` | `~/.copilot/plugins/pacemaker` |
| 7 | **Pi / Oh My Pi** | `pi-extension/index.js`, `pi-extension/package.json` | `~/.pi/agent/extensions/pacemaker` |
| 8 | **OpenCode / Kilo** | `.opencode/plugins/pacemaker.mjs` | `~/.config/opencode/plugins/pacemaker.mjs` |
| 9 | **Cursor IDE** | `.cursor-plugin/plugin.json`, `rules/pacemaker.mdc`, `hooks/cursor-hooks.json` | `~/.cursor/{plugins,skills,agents,rules,hooks.json}` |
| 10 | **Cursor CLI (`cursor-cli`)** | `cursor-agent` / `cursor-cli` / `agent` binary + `CURSOR_CLI_CONFIG_DIR` or `~/.cursor` | `$CURSOR_CLI_CONFIG_DIR` or `~/.cursor/{skills,agents,rules,hooks.json}` |

## Key Capabilities & Crew Composition

- **Armored Multi-Root & Windowed Telemetry**: Repeatable `--root` / `--roots`, overlap & worktree SHA deduplication, 6 review window presets with automatic prior-period **QoQ / YoY / SoS** comparison, `--all-authors` team mode, `--exclude`, and graceful handling of empty repos, shallow clones, detached `HEAD`, zero remotes, non-ASCII filenames (`core.quotePath=false`), symlink escapes, and corrupted `.git` checkouts.
- **Subsystem Concurrency & Honest `baseline_only` Mode**: Single-repo and monorepo developers get real parallel subsystem velocity (`src/auth`, `crates/core`, `packages/api` active per week/day) instead of `"1 repo/week"`, and short histories (`<10` commits or `<4` active days) honestly report `baseline_only` (`1.0×`).
- **6-Signal Crew Quality Radar + Risk & Technical Debt Register**: Tracks test-coverage trends, diff bloat, vertical slices, revert spikes, deep-nesting / function-size drift, empirical tool/harness ROI verdicts, oversized source files, and repositories missing CI.
- **Crew Composition (`Hipster`, `NeckBeard`, `Maestro`)**: Auto-detects `Hipster` for visual theme/photography overhauls (`[PACEMAKER->HIPSTER]`), ingests `.neckbeard.json` & `rustygraphify-out/graph.json` read-only for trust-boundary/data-flow depth (`[PACEMAKER->NECKBEARD]`), credits **`Built with Crew · PaceMaker + Maestro`** (`https://runmaestro.ai`) when Maestro orchestration is detected, and routes quality alerts via `[PACEMAKER-PULSE]` to `HeadHoncho`, `MeasureUp`, `PropellerHead`, and `EdgeLord`.

## Running Tests

```bash
npm test
python3 engine/analyze_velocity.py --self-test
python3 engine/compute_metrics.py --self-test
```
