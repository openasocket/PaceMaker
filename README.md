<p align="center">
  <img src="assets/logo-dark.png" width="200" alt="PaceMaker (Cadence Clara / Cadence Carl) — Crew Quality & Velocity Reporting Agent">
</p>

<h1 align="center">PaceMaker — Cadence Carl / Cadence Clara (`v0.2.0`)</h1>

<p align="center">
  <em>Crew's Quality &amp; Velocity Reporting Agent: armored from 1 single git repo to multiple folders to 100+ repos. Tracks delivery health, catches quality/complexity regressions (<code>[PACEMAKER-PULSE]</code>), empirically audits tool/harness ROI, and ships adaptive Executive HTML briefings, 10-chapter Spotify-Wrapped Year-in-Reviews, 2× DPR LinkedIn cards, and native 1080×1350 LinkedIn Slideshow PDFs — across all 10 AI coding harnesses.</em>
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

## Dual Mission Inside Crew

1. **Core Crew Quality & Velocity Health Radar (`/pacemaker-pulse`)**:
   - Continuously audits delivery health across **1 repo, a few separate folders, or 100+ repos** (solo or `--all-authors` team mode).
   - Catches quality & structural regressions early: test-rate drops (`>5 pp`), diff bloat (`>300` LOC median or `>35%` mega-commits), low vertical-slice rigor, revert spikes (`>1%`), and deep-nesting / function-size drift (`>=20%` deep nesting or `>50` LOC/fn).
   - Updates `.pacemaker.json` and routes empirical velocity+quality evidence via `[PACEMAKER-PULSE]` to `HeadHoncho`, `NeckBeard`, `MeasureUp`, `PropellerHead`, and `EdgeLord`.
2. **Executive Showcase & Organic Crew Awareness (`/pacemaker`, `/pacemaker-report`, `/pacemaker-executive`)**:
   - Produces offline-ready dark/light Executive HTML briefings (with embedded Crew Ops Quality Radar), 10-chapter Spotify-Wrapped Year-in-Review decks, `2×` DPR PNG stat cards, and native `1080×1350` LinkedIn Slideshow PDFs (`Built with Crew · PaceMaker`, removable via `--no-branding`).

## Quick Start

### 1. Run on a Single Repo, Multiple Folders, or a Full Workspace

```bash
# Stage 1: Armored 4-layer SHA-deduplicated telemetry (1 repo, repeatable --root, or --roots)
python3 engine/analyze_velocity.py \
  --root /path/to/single-repo-or-folder-a \
  --root /path/to/folder-b \
  --out ./out/data \
  --privacy auto \
  --verify
# Add --all-authors for team/repo-wide health mode, and --exclude "archive,sandbox" to skip folders

# Stage 2: Adaptive inflection / baseline_only + 6-signal Crew Quality Radar + .pacemaker.json pulse
python3 engine/compute_metrics.py \
  --telemetry ./out/data/raw_telemetry.json \
  --manifest ./out/data/repo_manifest.json \
  --out ./out/data/metrics_story.json \
  --methodology ./out/data/methodology.md \
  --pulse-out ./out/data/crew_pulse.json \
  --store-out .pacemaker.json \
  --audience executive

# Stage 3: Build adaptive offline-ready HTML report (with Quality Radar), Wrapped deck & LinkedIn plates
node engine/build_report.mjs \
  --metrics ./out/data/metrics_story.json \
  --out ./out \
  --audience executive \
  --theme obsidian-brass

# Stage 4: Export 2x DPR PNG cards + native LinkedIn Slideshow PDF (exports/linkedin-slideshow.pdf)
node engine/render_exports.mjs \
  --report-dir ./out \
  --out-dir ./out/exports
```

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
| `pacemaker` | Master workflow with Mandatory Armored Intake (asks for paths, goal, scope & privacy before scanning) |
| `pacemaker-pulse` | Fast Crew Quality & Velocity Health Radar (`[PACEMAKER-PULSE]` + `.pacemaker.json` + Crew persona alerts) |
| `pacemaker-audit` | Armored 1-to-100+ repo 4-layer git telemetry, subsystem concurrency, `--all-authors`, `.neckbeard.json` reuse, fail-closed privacy |
| `pacemaker-inflection` | Adaptive `single-repo` / `few-repos` / `multi-repo-portfolio` metrics, `1.0×` baseline or `baseline_only`, Quality Radar & Wrapped |
| `pacemaker-report` | Adaptive dark/light HTML report + Quality Radar panel, 4 themes, `--theme-css`/`--images-dir`, `2×` DPR PNGs & Slideshow PDF |
| `pacemaker-executive` | Plain-English C-suite framing above the fold + full CTO receipts in Technical Appendix & First Comment A |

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

## Key Capabilities

- **Armored Multi-Root & Single-Repo Telemetry**: Repeatable `--root` / `--roots`, automatic overlap & worktree deduplication, `--all-authors` team mode, `--exclude`, graceful handling of empty repos, shallow clones, detached `HEAD`, zero remotes, non-ASCII filenames (`core.quotePath=false`), symlink escapes, and corrupted `.git` checkouts.
- **Subsystem Concurrency & Honest `baseline_only` Mode**: Single-repo and monorepo developers get real parallel subsystem velocity (`src/auth`, `crates/core`, `packages/api` active per week/day) instead of `"1 repo/week"`, and short histories (`<10` commits or `<4` active days) honestly report `baseline_only` (`1.0×`).
- **6-Signal Crew Quality-Regression Radar**: Monitors test-coverage trends, Era-2 AI-chat diff bloat, vertical slices, revert spikes, deep-nesting / function-size decomposition targets, and empirical tool/harness ROI verdicts.
- **Crew Ecosystem Composition (`Hipster`, `NeckBeard`, `MeasureUp`, `PropellerHead`, `EdgeLord`, `HeadHoncho`)**: Auto-detects `Hipster` for visual theme/photography overhauls (`[PACEMAKER->HIPSTER]`), ingests `.neckbeard.json` & `rustygraphify-out/graph.json` read-only (`[PACEMAKER->NECKBEARD]`), and routes quality alerts across Crew via `[PACEMAKER-PULSE]`.

## Running Tests

```bash
npm test
python3 engine/analyze_velocity.py --self-test
python3 engine/compute_metrics.py --self-test
```
