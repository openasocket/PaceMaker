# PaceMaker Technical Specification (`v0.1.0`)

## 1. Identity & Persona Contract

- **ID:** `pacemaker` · **Handle:** `PaceMaker`
- **Alter Egos:** `Cadence Carl` (`carl`, default) & `Cadence Clara` (`clara`)
- **Wire Envelope:** `[PACEMAKER-AUDIT]`
- **Single-Owner Store:** `.pacemaker.json` (sole writer; sibling Crew stores are strictly read-only)
- **Collaborators:** `hipster`, `neckbeard`, `measureup`, `storyteller`, `cloutchaser`, `edgelord`
- **Non-Negotiable Gates:** `Reproducible-Telemetry`, `Inflection-Verified`, `Privacy-Closed`

## 2. 4-Layer Git Telemetry Specification (`engine/analyze_velocity.py`)

1. **Layer 1 (`raw_all_repos`)**: Every commit across all discovered `.git` directories and linked worktree files up to depth 4 (symlink escapes rejected).
2. **Layer 2 (`deduped_all_commits`)**: Globally deduplicated by exact 40-char commit SHA across canonical repos.
3. **Layer 3 (`solo_and_agent_deduped`, Primary Lens)**: Developer commits (matched via `--authors` or auto-detected `git config user.name` / `user.email`) plus explicitly attributed local agent commits inside owned repos.
4. **Layer 4 (`solo_ownership_split`)**: Owned repositories vs. upstream OSS forks paired with the surviving owned live `HEAD` snapshot.

### Strict vs. Broad LOC Filtering
- Excluded from both broad and strict LOC: lockfiles (`package-lock.json`, `Cargo.lock`, `pnpm-lock.yaml`, `yarn.lock`, `uv.lock`, `go.sum`, etc.), binary files (`NUL` byte sniff), minified bundles (`*.min.js`, `*.map`), vendored/build path segments (`node_modules`, `dist`, `target`, `vendor`, etc.), and oversized data dumps (`>5,000` lines on `.json`/`.csv`/`.svg`/etc.).
- Strict `programming_code_lines` / `programming_code_insertions` isolates programming languages only; broad `code_lines` / `code_insertions` includes Markdown/JSON/YAML/TOML/HTML/XML.

### Fail-Closed Privacy Gate (`--privacy auto|strict|open`)
- `auto` (default): Marks owned repos public only with verified `gh` CLI visibility or GitHub remote + `LICENSE`; all other repos fail closed to `Private Project NN (<Primary Language>)`.
- `strict`: Aliases every owned repo unconditionally.
- `open`: Retains repo names while still asserting zero personal home directory paths or secrets leak.
- Pre-write leak verifier aborts with non-zero exit if any private real name or home path appears in `raw_telemetry.json`.

### Canonical Verification Digests
- `raw_telemetry.json` includes `verification.telemetry_sha256` computed over canonical sorted-key UTF-8 JSON.
- `repo_manifest.json` includes `verification.manifest_sha256` and links `telemetry_sha256`.

## 3. Inflection, Era Separation, Quality Rubric & Complexity Vector (`engine/compute_metrics.py`)

- **`1.0×` Baseline Anchoring**: Anchors multipliers against the pre-AI (or pre-inflection) daily rate (`commits/active_day`).
- **Changepoint Detection**: Two-segment SSE-reduction objective with log-ratio weighting over active days.
- **Era Separation**: Separates `Pure Orchestrator` (`orch` markers without `crew`/`crew_config`) from `Crew + Orchestrator` (`crew`/`crew_config` markers present) in `orchestration_era_split`.
- **Window-Isolated Harness Flywheel ROI**: Restricts both numerator (downstream commits) and denominator (orchestration commits) strictly to `date >= inflection_date` (`pre_break_contaminated: false`).
- **Complexity Vector**:
  - **Commit Structural Complexity** (non-merge commits): size buckets (`<20` micro, `20–99` atomic, `100–499` feature/module, `500+` architectural), blast radius (median/mean files/commit & `%` cross-subsystem `>= 2` and `>= 3` dirs), and Verified Vertical Slices (`%` modifying both production source and automated tests in the same commit).
  - **Code-Level Structural Complexity** (production source files excluding inline Rust `#[cfg(test)]`): decision/branch density per kLOC, avg lines/function, deep-nesting rate (`>= 16` leading spaces), and systems/concurrency/trust-boundary ops per kLOC.
- **Crew Ecosystem Reuse (`[PACEMAKER->NECKBEARD]`)**: Read-only ingestion of existing `.neckbeard.json` ledgers and `rustygraphify-out/graph.json` artifacts when present, with lightweight deterministic trust-boundary proxies (`shell: false` vs `shell: true`, `unsafe`/`.unwrap()`, CI/contract files) when standalone.

## 4. Visual System, Branding, Hipster Overhaul & Slideshow PDF (`engine/build_report.mjs`, `engine/render_exports.mjs`)

- **4 Curated Zero-Purple Themes (`--theme`)**: `obsidian-brass` (default), `alabaster-editorial`, `blueprint-cobalt`, `forest-copper`, plus `--theme-css <custom.css>` and `--images-dir <dir>` for `[PACEMAKER->HIPSTER]` visual overhauls (`detectHipster()`).
- **Branding Trailer**: Understated `Built with Crew · PaceMaker` footer/trailer on `index.html`, `wrapped.html`, and every `cards.html` plate/slide (disable with `--no-branding`).
- **Native LinkedIn Slideshow PDF**: `cards.html?mode=slideshow` uses `@page { size: 1080px 1350px; margin: 0; }` and `break-after: page`; `engine/render_exports.mjs` prints `exports/linkedin-slideshow.pdf` via Chrome CDP `Page.printToPDF` (`paperWidth: 1080/96`, `paperHeight: 1350/96`, zero margins, `printBackground: true`, `preferCSSPageSize: true`), verifying `%PDF-` header and exact page count.
- **Hardened CDP Exporter**: Sibling-prefix-safe static server path containment, `try/catch` around `decodeURIComponent`, memoized `cleanup()`, `JSON.stringify`-escaped `evalJS` arguments, and failing exit code on DPR mismatch, PDF header/page failure, card overflow, or desktop/mobile horizontal overflow.

## 5. 10-Harness Installer Contract (`scripts/install-all.js`, `scripts/cursor-sync.js`, `scripts/antigravity-mode.js`)

Supports all 10 harnesses: `claude`, `codex`, `grok`, `antigravity` (`--antigravity-mode=skills|agents`, defaulting to `skills` 1× quota), `gemini`, `copilot`, `pi`, `opencode`, `cursor`, and first-class **`cursor-cli`** (`cursor-agent` / `cursor-cli` / `agent` binaries, `CURSOR_CLI_CONFIG_DIR` or `~/.cursor`, syncing `skills/`, `agents/`, `rules/`, and `hooks.json`).
