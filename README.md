<p align="center">
  <img src="assets/logo-dark.png" width="200" alt="PaceMaker (Cadence Clara / Cadence Carl) — Engineering Velocity, Inflections & Executive Receipts">
</p>

<h1 align="center">PaceMaker — Cadence Carl / Cadence Clara</h1>

<p align="center">
  <em>Audits any local workspace of git repositories, isolates true 1.0× baseline-to-orchestrator inflections, measures commit &amp; code complexity, and ships executive HTML briefings, 10-chapter Spotify-Wrapped Year-in-Reviews, 2× DPR LinkedIn cards, and native 1080×1350 LinkedIn Slideshow PDFs — across all 10 AI coding harnesses.</em>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/badge-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/badge.svg">
    <img src="assets/badge-dark.svg" width="468" height="32" alt="PaceMaker Verified: Reproducible · Fail-Closed · Executive-Ready">
  </picture>
</p>

<p align="center">
  <img src="assets/hero-dual-dark.png" width="760" alt="Cadence Carl and Cadence Clara — PaceMaker Dual Persona Banner">
</p>

## Quick Start

### 1. Run the Portable Pipeline on Any Local Git Workspace

```bash
# Stage 1: Extract 4-layer SHA-deduplicated, privacy-closed git telemetry
python3 engine/analyze_velocity.py \
  --root /path/to/your/workspace \
  --out ./out/data \
  --privacy auto \
  --verify

# Stage 2: Compute 1.0x baseline, inflection changepoint, quality & complexity vector, 10-chapter Wrapped
python3 engine/compute_metrics.py \
  --telemetry ./out/data/raw_telemetry.json \
  --manifest ./out/data/repo_manifest.json \
  --out ./out/data/metrics_story.json \
  --methodology ./out/data/methodology.md \
  --audience executive

# Stage 3: Build offline-ready HTML report, Wrapped deck & LinkedIn visual plates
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

- **4-Layer Git Telemetry & Privacy-Closed Gate**: Separates `raw_all_repos`, `deduped_all_commits`, `solo_and_agent_deduped`, and `solo_ownership_split` (owned vs. forks + live HEAD). Deduplicates linked worktrees/clones by exact SHA, filters lockfiles/binaries/minified/vendored/oversized dumps, separates strict programming-language LOC from broad LOC, and fails closed on private/unverified repos.
- **`1.0×` Baseline, Era Separation & Complexity Vector**: Statistically detects changepoints, splits `Pure Orchestrator` vs. `Crew + Orchestrator` eras, pairs velocity with test-touching %, median diff size, doc %, deletion/refactor ratio, revert rate, commit structural complexity (size buckets, blast radius, vertical slices), and code-level structural complexity (McCabe branch density/kLOC, avg lines/function, deep-nesting rate, systems/trust-boundary ops/kLOC).
- **Native LinkedIn Slideshow PDF + `2×` DPR Visual Cards**: `cards.html?mode=slideshow` renders `1080×1350` slides edge-to-edge 1-per-page via Chrome CDP `Page.printToPDF` -> `exports/linkedin-slideshow.pdf` (verified `%PDF-` header & exact page count) alongside `2×` DPR PNG plates.
- **Branding & Curated Zero-Purple Themes**: Ships 4 curated themes (`obsidian-brass`, `alabaster-editorial`, `blueprint-cobalt`, `forest-copper`), `--theme-css <custom.css>`, `--images-dir <dir>`, and understated `Built with Crew · PaceMaker` trailers (disable anytime with `--no-branding`).
- **Crew Ecosystem Composition (`Hipster` & `NeckBeard`)**:
  - **`[PACEMAKER->HIPSTER]`**: `detectHipster()` auto-detects installed `Hipster` across all 10 harnesses for full visual theme & art-direction overhauls while keeping audited telemetry immutable.
  - **`[PACEMAKER->NECKBEARD]`**: `detectNeckBeard()` detects installed `NeckBeard`, and `engine/analyze_velocity.py` automatically ingests existing `.neckbeard.json` ledgers and `rustygraphify-out/graph.json` artifacts read-only rather than duplicating trust-boundary analysis.

## Running Tests

```bash
npm test
python3 engine/analyze_velocity.py --self-test
python3 engine/compute_metrics.py --self-test
```
