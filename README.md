<p align="center">
  <img src="assets/logo-dark.png" width="220" alt="PaceMaker (Cadence Carl / Cadence Clara) — Crew Quality &amp; Velocity Reporting Agent">
</p>

<h1 align="center">PaceMaker — Cadence Carl / Cadence Clara (<code>v0.5.1</code>)</h1>

<p align="center">
  <em>Crew's Quality &amp; Velocity Reporting Agent: armored from 1 single git repository to multiple folders to 100+ repos across 6 review windows (<code>all-time</code>, <code>annual</code>, <code>quarterly</code>, <code>monthly</code>, <code>sprint</code>, <code>custom</code>) and 3 output styles (<code>social</code>, <code>corporate</code>, <code>personal</code>) — across all 10 AI coding harnesses.</em>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/badge-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/badge.svg">
    <img src="assets/badge-dark.svg" width="468" height="32" alt="PaceMaker Verified: Reproducible · Fail-Closed · Executive-Ready">
  </picture>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-v0.5.1%20%C2%B7%20AGPL--3.0-7d4b10?style=flat-square" alt="v0.5.1 · AGPL-3.0">
  <img src="https://img.shields.io/badge/node-%3E%3D18-1f534c?style=flat-square" alt="Node >=18">
  <img src="https://img.shields.io/badge/harnesses-10%20Harnesses-15528a?style=flat-square" alt="10 Harnesses">
  <img src="https://img.shields.io/badge/skills-6%20Skills-8c431d?style=flat-square" alt="6 Skills">
  <img src="https://img.shields.io/badge/security-Zero%20Symlinks%20%C2%B7%20Atomic%20Writes-245952?style=flat-square" alt="Zero Symlinks · Atomic Writes">
</p>

<p align="center">
  <img src="assets/hero-dual-dark.png" width="880" alt="Cadence Carl and Cadence Clara — PaceMaker Dual Persona Banner">
</p>

<p align="center">
  <strong>Turn raw git history into cryptographically verifiable executive velocity briefings, boardroom QBR decks, and private craft retrospectives — without vanity LOC inflation, private-repo leaks, or unguarded quality regressions.</strong><br>
  Every claim traces back to 4 SHA-deduplicated telemetry layers, a <code>1.0×</code> self-baseline (or honest <code>baseline_only</code>), and a 6-signal Crew Quality Radar.
</p>

| Default Persona: **Cadence Carl** (`/pacemaker persona carl`) | Companion Persona: **Cadence Clara** (`/pacemaker persona clara`) |
| :---: | :---: |
| <picture><source media="(prefers-color-scheme: dark)" srcset="assets/seal-dark.png"><source media="(prefers-color-scheme: light)" srcset="assets/seal.png"><img src="assets/seal.png" width="210" height="210" alt="PaceMaker Cadence Carl 4-Gate Verification Seal"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="assets/seal-clara-dark.png"><source media="(prefers-color-scheme: light)" srcset="assets/seal-clara.png"><img src="assets/seal-clara.png" width="210" height="210" alt="PaceMaker Cadence Clara 4-Gate Verification Seal"></picture> |

---

## How It Works: Step 0 Intake & 4 Non-Negotiable Gates

### Step 0 — Mandatory 4-Question Armored Intake

Before scanning any repository, PaceMaker **always** confirms four decisions (never assuming a single workspace root or scanning `$HOME` unprompted):

1. **Q1 — Repo / Folder Location(s):** 1 single repo, explicit repos, multiple folders, or a full workspace (`--root` repeatable / `--roots <p1,p2>`, optional `--exclude <csv>`).
2. **Q2 — Review Timeline & Comparison Baseline:** `--window all-time | annual | quarterly | monthly | sprint | custom`, optional `--year`, `--quarter 2026-Q1` (shorthand `--quarter Q1 --year 2026` also accepted), `--since`/`--until`, and automatic prior-period **QoQ / YoY / MoM / SoS** comparison vs. explicit `1.0×` baseline (`--baseline-since`/`--baseline-until`).
3. **Q3 — Output Style (`--style social | corporate | personal`):** Select the exact deliverable suite for your audience.
4. **Q4 — Scope & Privacy:** Solo (`--authors` / local `git config`) vs. Team (`--all-authors` / `--team`), with style-driven privacy defaults explicitly confirmed before write.

### 4 Non-Negotiable Gates

| Gate | Enforced Contract |
|---|---|
| **`Reproducible-Receipt`** | Extracts 4 transparent layers (`raw_all_repos`, `deduped_all_commits`, `solo_and_agent_deduped`, `solo_ownership_split`) via `engine/analyze_velocity.py`; deduplicates overlapping roots, linked worktrees, and commit SHAs; excludes lockfiles, binaries, minified bundles, vendored/build dirs, and `>5,000`-line data dumps; separates strict `programming_code_lines` / `programming_code_insertions` from broad LOC; emits canonical SHA-256 receipts (`telemetry_sha256`, `manifest_sha256`, `metrics_story_sha256`). |
| **`Inflection-Verified`** | Anchors velocity multipliers on `commits / active day` against the developer's own `1.0×` pre-break baseline (tracking strict programming LOC alongside); computes window-isolated prior-period **QoQ / YoY / MoM / SoS** deltas; emits honest `baseline_only` (`1.0×`) when history has `<10` commits or `<4` active days; switches primary concurrency to weekly/daily **Subsystem Concurrency** when `<=2` active repos. |
| **`Privacy-Closed`** | Supports `--privacy auto \| strict \| internal \| local` (legacy `open` alias normalized silently to `local`). `auto`/`strict` fail closed on private/unverified repo names, supplied root paths, and `Path.home()`; `internal` allows corporate/team repo names while **still blocking supplied root paths and `Path.home()`**; `local` enables personal local-only fidelity with a clear local-only banner. |
| **`Quality-Guarded`** | Evaluates the 6-signal **Crew Quality Radar** (`test_coverage_trend`, `diff_bloat_signal`, `vertical_slice_rate`, `revert_rate_signal`, `complexity_health`, `harness_roi_verdict`) plus the **Risk & Technical Debt Register** (`oversized_files` `>800` prod LOC top 10, `repos_missing_ci`, `doc_to_code_sprawl_repos` `>=20` `.md` files exceeding prod source files, `shell_true_calls`). Writes exclusively to `.pacemaker.json` (PreToolUse `hooks/guard.js` blocks mutations to 14 sibling Crew stores, raw secrets, and destructive git history commands) and emits exact wire envelopes `[PACEMAKER-AUDIT]` and `[PACEMAKER-PULSE]`. |

---

## 3 Purpose-Built Output Styles

| Style | Audience & Posture | Produced Deliverables | Privacy & Attribution |
|---|---|---|---|
| **`social`** | LinkedIn / X / Executive awareness · Dark editorial magazine (`obsidian-brass` default) | `index.html`, `wrapped.html`, `cards.html`, `video.html`, `video_spec.json`, `linkedin_post_draft.md` (`compute_metrics.py --social-copy-out`), 7-slide hash-free `1080×1350` `exports/linkedin-slideshow.pdf`, `2×` DPR PNGs (2 landscape `1200×628` → `2400×1256` + 7 portrait `1080×1350` → `2160×2700`), `exports/previews/`, `exports/export_manifest.json`, optional `--include-video` (`video-poster.png` + `linkedin-video.mp4`/`.webm`) | Fail-closed `strict` privacy; hash-free slides; clickable **`Built with Crew · PaceMaker · thecrewis.here`** (`https://thecrewis.here`), or **`Built with Crew · PaceMaker + Maestro · thecrewis.here · runmaestro.ai`** (`https://thecrewis.here` + `https://runmaestro.ai`) when Maestro is detected or `--brand-maestro` is passed (`--no-branding` strips both) |
| **`corporate`** | Internal KPI / QBR / Crew Ops · Light-first boardroom dashboard (`alabaster-editorial` default) | `index.html`, `corporate-deck.html`, `wrapped.html`, `cards.html`, `video.html`, `video_spec.json`, `kpi_summary.csv` (`compute_metrics.py --csv-out`), `.pacemaker.json` + `crew_pulse.json`, print-ready `exports/corporate-report.pdf`, `16:9` (`1920×1080`) `exports/corporate-deck.pdf`, 5 `2×` DPR slide PNGs (`3840×2160`), `exports/previews/`, `exports/export_manifest.json`, optional `--include-slideshow` & `--social-copy-out` | QoQ/YoY/MoM/SoS deltas, Quality Radar, Risk & Technical Debt Register (`oversized_files`, `repos_missing_ci`, `doc_to_code_sprawl_repos`, `shell_true_calls`); `--privacy internal` (blocks root & home paths) or `--privacy strict` for external boards & public LinkedIn |
| **`personal`** | Private Builder Retrospective & Craft Insights · Warm craft journal | `index.html`, `wrapped.html`, `cards.html`, `video.html`, `video_spec.json`, Obsidian/Notion-ready `personal_retrospective.md` (`compute_metrics.py --journal-out`), desktop previews & `export_manifest.json`, optional `--include-slideshow` & `--social-copy-out` | 24-hour chronotype & peak 4h flow window, commit sizing DNA, craft evolution vs. past-self, personal bests, sustainability/burnout gauge; stamped **`"Personal Local Copy — Switch to --style social Before Sharing"`** in `local` mode (or use `--privacy strict` for public LinkedIn sharing) |

**Exact Stage Producer Split:**
- **`engine/compute_metrics.py`**: `metrics_story.json`, `methodology.md`, `crew_pulse.json` (`--pulse-out`), `.pacemaker.json` (`--store-out`), `linkedin_post_draft.md` (`--social-copy-out`), `kpi_summary.csv` (`--csv-out`), `personal_retrospective.md` (`--journal-out`).
- **`engine/build_report.mjs`**: always emits `index.html`, `styles.css`, `app.js`, `wrapped.html`, `cards.html`, `video.html`, `video_spec.json` (plus `corporate-deck.html` for `--style corporate`).
- **`engine/render_exports.mjs`**: emits style-matched PDFs (`linkedin-slideshow.pdf`, `corporate-report.pdf`, `corporate-deck.pdf`), `2×` DPR PNGs, `previews/`, `export_manifest.json`, optional `--include-slideshow` (for `corporate`/`personal`), and optional `--include-video` (`video-poster.png` + `linkedin-video.mp4` via `ffmpeg` H.264 or native Chromium `MediaRecorder` `.mp4`/`.webm` fallback; fail-closed when `public_share_safe=false` unless `--force-private-video` is passed).

---

## Included Skills, Slash Commands & Modes

All 6 bundled skills declare `disable-model-invocation: true` so PaceMaker stays strictly explicit and never hijacks unrelated turns.

| Skill | Invocation | Purpose |
|---|---|---|
| [`pacemaker`](skills/pacemaker/SKILL.md) | `/pacemaker` or `/cadence` | Master workflow: Step 0 4-Question Armored Intake → 4-layer windowed audit → inflection & Quality Radar → 3-style deliverables → verification |
| [`pacemaker-pulse`](skills/pacemaker-pulse/SKILL.md) | `/pacemaker-pulse` | Fast Crew Quality & Velocity Health Radar (`[PACEMAKER-PULSE]`, `.pacemaker.json`, Risk/Debt hotspots, Crew persona handoffs) |
| [`pacemaker-audit`](skills/pacemaker-audit/SKILL.md) | `/pacemaker-audit` | Armored 1-to-100+ repo 4-layer SHA-deduplicated git telemetry, 6 window presets, subsystem concurrency, `--all-authors` / `--team`, `.neckbeard.json`/`graph.json` read-only reuse, Maestro detection, fail-closed privacy |
| [`pacemaker-inflection`](skills/pacemaker-inflection/SKILL.md) | `/pacemaker-inflection` | Adaptive `single-repo` / `few-repos` / `multi-repo-portfolio` analytics, QoQ/YoY/MoM/SoS & `1.0×` baseline or `baseline_only`, Quality Radar, Risk Register, and Personal craft/burnout metrics |
| [`pacemaker-report`](skills/pacemaker-report/SKILL.md) | `/pacemaker-report` | 3-style static report, Hybrid Animated Video (`video.html`), 4 zero-purple themes, `--theme-css`/`--images-dir`, and CDP `2×` DPR PNG/PDF/MP4 exporter |
| [`pacemaker-executive`](skills/pacemaker-executive/SKILL.md) | `/pacemaker-executive` | Plain-English C-suite & boardroom framing: 7-slide LinkedIn carousel contract, anti-slop copy & First Comment A CTO receipt, and corporate QBR packs |

### Interactive Slash Commands & Runtime Modes (`hooks/prompt.js`)

- **Commands:** `/pacemaker` · `/cadence` · `/pacemaker-audit` · `/pacemaker-inflection` · `/pacemaker-report` · `/pacemaker-executive` · `/pacemaker-pulse`
- **Subcommands:** `lite | full | paranoid | off` · `persona carl | clara` (or direct `carl` / `clara`) · `style social | corporate | personal` · `window all-time | annual | quarterly | monthly | sprint | custom` · `audience executive | technical` · `privacy auto | strict | internal | local` · `pulse` · `status` · `<one-shot prompt>`
- **Runtime Environment Variables:** `PACEMAKER_LEVEL` (`off` default; `lite|full|paranoid`), `PACEMAKER_PERSONA` (`carl` default; `clara`), `PACEMAKER_SUBAGENTS` (`0` disables `SubagentStart` forwarding), `XDG_STATE_HOME` (session state directory, defaults to `~/.local/state/pacemaker`).

---

## Quick Install & Multi-Harness Setup (All 10 Harnesses)

Zero external dependencies (Node `>=18` built-ins only; macOS, Linux, Windows).

```bash
# Preview detected harnesses and sync actions without writing files
node scripts/install-all.js --dry-run

# Sync all detected harnesses (also available via `npm run sync` or `pacemaker-sync` bin)
npm run sync

# Sync specific harnesses (--harness, --harnesses, and --only are aliases)
node scripts/install-all.js --harness=claude,cursor,cursor-cli

# Antigravity defaults to 1x skills mode (stows agents/ -> agents.disabled/ & writes fenced ~/.gemini/GEMINI.md rule)
node scripts/install-all.js --antigravity-mode=skills    # or --antigravity-skills / CREW_ANTIGRAVITY_MODE=skills
node scripts/install-all.js --antigravity-mode=agents    # or --antigravity-agents (4x custom plugin agents)

# Offline local checkout sync & machine-readable JSON report
node scripts/install-all.js --no-pull --json
```

**Installer Environment Overrides:** `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `CURSOR_CONFIG_DIR`, `CURSOR_CLI_CONFIG_DIR`, `CREW_CONFIG_DIR`, `CREW_ANTIGRAVITY_MODE`. *(GitHub Copilot CLI targets `~/.copilot` directly with no environment override.)*

**Installer Security Guarantees (`scripts/fs-safe.js`):**
- **Zero Symlinks:** Fail-closed `lstatSync` checks reject ancestor, leaf, and nested tree symlinks across all reads and writes.
- **Atomic Staged Copies & `wx` `0o600` Writes:** Directory syncs stage into sibling `.tmp` directories (`dereference: false`) before swap; config/manifest writes use `flag: 'wx'` with `0o600` permissions and guaranteed `.tmp` cleanup on failure.
- **OpenCode ESM Re-Export Shim:** Writes a regular ESM re-export shim (`~/.config/opencode/plugins/pacemaker.mjs`) pointing to the staged bundle (never a symlink).
- **Crew Registry Presence:** Atomically writes `$CREW_CONFIG_DIR/registry/personas/pacemaker.json` (stripping `installerTargets`) and appends a single-line event to `$CREW_CONFIG_DIR/registry/presence.jsonl` (`O_NOFOLLOW`, `0o600`).

### 10-Harness Compatibility Matrix

| # | Harness | Config / Manifests | Sync Target & Behavior |
|---|---|---|---|
| 1 | **Claude Code** | `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `hooks/claude-hooks.json` | `~/.claude/plugins/{marketplaces/pacemaker,cache/pacemaker/pacemaker/<ver>}` + 3 JSON merges (`known_marketplaces.json`, `installed_plugins.json`, `settings.json`); honors `CLAUDE_CONFIG_DIR` |
| 2 | **OpenAI Codex** | `.codex-plugin/plugin.json`, `skills/*/agents/openai.yaml` | `~/.codex/plugins/cache/pacemaker/pacemaker/<ver>` + `config.toml`; honors `CODEX_HOME` |
| 3 | **Grok CLI** | `.grok-plugin/marketplace.json` | `~/.grok/installed-plugins/pacemaker-local` + `registry.json` + `~/.grok/config.toml` |
| 4 | **Antigravity CLI** | `plugin.json`, `AGENTS.md`, `skills/` (`--antigravity-mode=skills` 1× default) | `~/.gemini/config/plugins/pacemaker` (`agents/` stowed to `agents.disabled/`) + fenced rule block in `~/.gemini/GEMINI.md` |
| 5 | **Gemini CLI** | `gemini-extension.json`, `AGENTS.md` | `~/.gemini/extensions/pacemaker` |
| 6 | **GitHub Copilot CLI** | `.github/plugin/plugin.json`, `.github/copilot-instructions.md` | `~/.copilot/plugins/pacemaker` (`~/.copilot` hardcoded) |
| 7 | **Pi / Oh My Pi** | `pi-extension/index.js`, `pi-extension/package.json` | `~/.pi/agent/extensions/pacemaker` and/or `~/.omp/agent/extensions/pacemaker` |
| 8 | **OpenCode / Kilo Code** | `.opencode/plugins/pacemaker.mjs` | `~/.config/opencode/pacemaker/` bundle + ESM re-export shim `~/.config/opencode/plugins/pacemaker.mjs` |
| 9 | **Cursor IDE** | `.cursor-plugin/plugin.json`, `.cursor-plugin/marketplace.json`, `rules/pacemaker.mdc`, `hooks/cursor-hooks.json`, `hooks/cursor-adapter.js` | `~/.cursor/{plugins/pacemaker,skills,agents,rules,hooks.json}`; honors `CURSOR_CONFIG_DIR` |
| 10 | **Cursor CLI (`cursor-cli`)** | `cursor-agent` / `cursor-cli` / `agent` + `hooks/cursor-adapter.js` | `$CURSOR_CLI_CONFIG_DIR` (or `$CURSOR_CONFIG_DIR` / `~/.cursor`) `{plugins/pacemaker,skills,agents,rules,hooks.json}` |

---

## Real Usage Examples & Outputs

### 1. End-to-End 4-Stage Pipeline

```bash
# Stage 1: Armored 4-layer SHA-deduplicated telemetry (1 repo, repeatable --root, or --roots)
python3 engine/analyze_velocity.py \
  --root /Users/<user>/work/single-repo-or-folder-a \
  --root /Users/<user>/work/folder-b \
  --out ./out/data \
  --window quarterly --quarter 2026-Q1 \
  --privacy internal \
  --verify
# Add --all-authors (or --team) for team/repo-wide health mode, and --exclude "archive,sandbox" to skip folders
# Window presets: --window all-time | annual | quarterly | monthly | sprint | custom
# Privacy modes: auto | strict (public-safe) | internal (corporate/team) | local (personal local-only)

# Stage 2: Prior-period QoQ/YoY/MoM/SoS & 1.0x baseline inflection + Quality Radar + Store/Pulse/Exports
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
# For --style social, add:   --social-copy-out ./out/linkedin_post_draft.md
# For --style personal, add: --journal-out ./out/personal_retrospective.md

# Stage 3: Hydrate static report suite + interactive HTML5 Canvas video (--style social | corporate | personal)
node engine/build_report.mjs \
  --metrics ./out/data/metrics_story.json \
  --out ./out \
  --style corporate \
  --audience executive

# Stage 4: Export style-matched PDFs, 2x DPR PNGs, verification previews & optional MP4/WebM video
node engine/render_exports.mjs \
  --report-dir ./out \
  --out-dir ./out/exports \
  --style corporate
# Add --include-slideshow for 7-slide 1080x1350 PDF on corporate/personal styles
# Add --include-video to render exports/video-poster.png + exports/linkedin-video.mp4 (fail-closed on private reports unless --force-private-video)
```

### 2. Hybrid Animated Video (`video.html` + `exports/linkedin-video.mp4`)

Every `build_report.mjs` run generates an interactive HTML5 Canvas video (`video.html`) and `video_spec.json` backed by `engine/video_spec.mjs`:

```bash
# Procedural model-independent mode (zero LLM / zero API required)
node engine/build_report.mjs \
  --metrics ./out/data/metrics_story.json \
  --out ./out \
  --style social \
  --video-seed random \
  --video-format landscape

# Capable-model / Hipster creative direction (metrics_story.json stays immutable)
node engine/build_report.mjs \
  --metrics ./out/data/metrics_story.json \
  --out ./out \
  --style social \
  --video-spec ./custom_video_spec.json

# Export video-poster.png + linkedin-video.mp4 (ffmpeg H.264 or Chromium MediaRecorder fallback)
node engine/render_exports.mjs --report-dir ./out --out-dir ./out/exports --include-video
```

Supported video formats: `landscape` (`1920×1080`, default 16:9 zero-black-bars LinkedIn playback), `square` (`1080×1080`), `portrait` (`1080×1350`), and `reels` (`1080×1920`).

### 3. Interactive Slash-Command Examples

```text
/pacemaker
/pacemaker-pulse
/pacemaker style corporate
/pacemaker persona clara
```

### 4. Crew Ecosystem Composition (Detect & Reuse)

- **`[PACEMAKER->HIPSTER]` & `[PACEMAKER->NECKBEARD]`:** `detectHipster()` and `detectNeckBeard()` probe the Crew registry (`$CREW_CONFIG_DIR/registry/personas/<id>.json`) plus **9 installed harnesses** (Claude Code, OpenAI Codex, Cursor IDE, Cursor CLI, Antigravity CLI, Gemini CLI, Grok CLI, OpenCode, Pi/OMP).
- **Read-Only Architecture Reuse (`crew-graph`):** `engine/analyze_velocity.py` automatically ingests `.neckbeard.json` and code-graph JSON read-only in precedence order `.crew/graph.json` (`crew.code-graph.v1`, installed standalone via `scripts/install-tools.js` from `https://github.com/openasocket/crew-graph`) → `.propellerhead-graph/graph.json` → `rustygraphify-out/graph.json` (legacy fallback) without mutating sibling stores. Solo runs invoke `crew-graph build --json --owner pacemaker --respect-owner`; when `$CREW_CONFIG_DIR/graph-owner.json` has `owner: "crew-flashmob"`, PaceMaker yields graph writes to `crew-flashmob graph refresh`.
- **Maestro & Crew Routing:** Automatically credits **`Built with Crew · PaceMaker + Maestro · thecrewis.here · runmaestro.ai`** when Maestro orchestration is detected, and emits `[PACEMAKER-PULSE]` handoffs for `HeadHoncho`, `NeckBeard`, `MeasureUp`, `PropellerHead`, and `EdgeLord`.

---

## Verification, Testing & Safety Guarantees

```bash
# Full Node test suite (17 tests in test/pacemaker.test.js)
npm test

# Python engine self-tests
python3 engine/analyze_velocity.py --self-test
python3 engine/compute_metrics.py --self-test
```

- **CI Pipeline ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)):** Runs `npm test` and `npm pack --dry-run` across **Node 18, 20, and 22**, plus XML well-formedness validation across all `assets/*.svg` files.
- **Privacy & Hygiene Enforcement:** `test/pacemaker.test.js` enforces zero personal home paths, zero non-fixture emails, and zero secret/key prefixes across all tracked/shippable files; `hooks/guard.js` enforces PreToolUse protection at runtime against sibling Crew store writes, raw secret writes, and destructive git history mutations.
- **Render Verification:** `engine/render_exports.mjs` verifies exact `2×` DPR PNG pixel dimensions, `%PDF-` headers and exact page counts, zero console/page/network errors, zero broken images, zero card overflow, and zero `390px` mobile horizontal overflow.

---

## Crew Interface & Brand Assets

All on-disk visual assets in `assets/` (plus root [`favicon.ico`](favicon.ico)) with measured dimensions:

| Asset Role | Light Polarity | Dark Polarity | Measured Dimensions & Format |
|---|---|---|---|
| **Primary Emblem** | [`assets/logo.svg`](assets/logo.svg) *(vector mark)* | [`assets/logo-dark.png`](assets/logo-dark.png) | `128×128` viewBox SVG · `1024×1024` PNG (HiDPI) |
| **Dual Persona Hero** | — | [`assets/hero-dual-dark.png`](assets/hero-dual-dark.png) | `1376×768` PNG (HiDPI) |
| **Single Hero Banner** | — | [`assets/hero-dark.png`](assets/hero-dark.png) | `1376×768` PNG (HiDPI) |
| **Alter Ego Portraits** | — | [`assets/carl-dark.png`](assets/carl-dark.png) · [`assets/clara-dark.png`](assets/clara-dark.png) | `1024×1024` PNG (HiDPI) each |
| **Die-Cut Sticker Portraits** | [`assets/carl-sticker.png`](assets/carl-sticker.png) · [`assets/clara-sticker.png`](assets/clara-sticker.png) | *(transparent RGBA universal)* | `1024×1024` transparent RGBA PNG each |
| **Verified Badge** | [`assets/badge.svg`](assets/badge.svg) | [`assets/badge-dark.svg`](assets/badge-dark.svg) | `468×32` SVG (adaptive `<picture>`) |
| **4-Gate Verification Seal (Default / Carl)** | [`assets/seal.png`](assets/seal.png) · [`assets/seal.svg`](assets/seal.svg) · [`assets/seal-light.png`](assets/seal-light.png) · [`assets/seal-light.svg`](assets/seal-light.svg) · [`assets/seal-carl.png`](assets/seal-carl.png) · [`assets/seal-carl.svg`](assets/seal-carl.svg) · [`assets/seal-carl-light.png`](assets/seal-carl-light.png) · [`assets/seal-carl-light.svg`](assets/seal-carl-light.svg) | [`assets/seal-dark.png`](assets/seal-dark.png) · [`assets/seal-dark.svg`](assets/seal-dark.svg) · [`assets/seal-carl-dark.png`](assets/seal-carl-dark.png) · [`assets/seal-carl-dark.svg`](assets/seal-carl-dark.svg) | `512×512` serrated tax-stamp medallion PNG &amp; SVG (exact parity; light-identity default; rebuilt via [`scripts/build-assets.py`](scripts/build-assets.py)) |
| **4-Gate Verification Seal (Clara)** | [`assets/seal-clara.png`](assets/seal-clara.png) · [`assets/seal-clara.svg`](assets/seal-clara.svg) · [`assets/seal-clara-light.png`](assets/seal-clara-light.png) · [`assets/seal-clara-light.svg`](assets/seal-clara-light.svg) | [`assets/seal-clara-dark.png`](assets/seal-clara-dark.png) · [`assets/seal-clara-dark.svg`](assets/seal-clara-dark.svg) | `512×512` serrated tax-stamp medallion PNG &amp; SVG (exact parity; light-identity default) |
| **App Icon & Favicons** | [`assets/icon.svg`](assets/icon.svg) | [`assets/favicon.ico`](assets/favicon.ico) · [`favicon.ico`](favicon.ico) | `128×128` viewBox SVG · `16×16 / 32×32 / 48×48` ICO |

---

## Specification, License & Crew Universe

- **Technical Specification:** [SPEC.md](./SPEC.md)
- **License:** AGPL-3.0-only — see [LICENSE](./LICENSE). Commercial dual-licensing for proprietary or closed-source use is available via [thecrewis.here](https://thecrewis.here).
- **Crew Universe:** [https://thecrewis.here](https://thecrewis.here)
