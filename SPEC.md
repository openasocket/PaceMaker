# PaceMaker Technical Specification (`v0.2.0`)

## 1. Identity & Persona Contract

- **ID:** `pacemaker` · **Handle:** `PaceMaker` · **Version:** `0.2.0`
- **Kind / Squad:** `universal` / `delivery`
- **Alter Egos:** `Cadence Carl` (`carl`, default) & `Cadence Clara` (`clara`)
- **Wire Envelopes:** `[PACEMAKER-AUDIT]` (full audit receipts) & `[PACEMAKER-PULSE]` (continuous Crew quality & velocity health radar)
- **Single-Owner Store:** `.pacemaker.json` (sole writer; atomic write, symlink refusal; sibling Crew stores strictly read-only)
- **Collaborators:** `headhoncho`, `hipster`, `neckbeard`, `measureup`, `propellerhead`, `storyteller`, `cloutchaser`, `edgelord`
- **Non-Negotiable Gates:** `Reproducible-Receipt`, `Inflection-Verified`, `Privacy-Closed`, `Quality-Guarded`

## 2. Armored Multi-Root & Single-Repo Telemetry (`engine/analyze_velocity.py`, Schema `2.0.0`)

- **Flexible Root Discovery**: Accepts repeatable `--root <path>` AND comma-separated `--roots <p1,p2,...>` where each path may be either a single git repository directly (`<path>/.git`) or a parent folder containing 1..N repositories (up to depth 4).
- **Overlap & Object-Store Deduplication**: Deduplicates overlapping roots (e.g., `~/dev` + `~/dev/app`) at discovery time by canonical `realpath`, groups linked worktrees by git common-dir hash, and deduplicates commits globally by exact 40-char SHA.
- **Contributor Modes & Exclusions**: Supports solo mode (`--authors` or auto-detected `git config`) AND team/repo-wide mode (`--all-authors` / `--team`), plus `--exclude <csv>` folder/repo filtering.
- **Armored Edge Cases**: Handles single repo (`1` repo), tiny history (`1–5` commits), empty repo (`0` commits / unborn `HEAD`), shallow clones (flagged in `warnings`), detached `HEAD` (`git log --all HEAD`), zero remotes, zero AI trailers, zero tests, non-ASCII filenames (`core.quotePath=false`), symlink-escape protection, and corrupted/unreadable `.git` checkouts (skipped gracefully with structured leak-free warnings).
- **Subsystem / Module Concurrency**: Extracts distinct top-level code subsystems (e.g., `src/auth`, `crates/core`, `packages/api`) active per day (`daily_series`), per ISO week (`weekly_series`), and per month (`monthly_series`) alongside repo concurrency.
- **4 Transparency Layers**:
  1. `raw_all_repos`: Every commit across deduplicated checkouts discovered under supplied roots.
  2. `deduped_all_commits`: Globally deduplicated by exact commit SHA across canonical git stores.
  3. `solo_and_agent_deduped` (Primary Lens): Solo + owned-repo agent commits (or all non-bot contributors in `--all-authors` mode).
  4. `solo_ownership_split`: Owned repositories vs. upstream OSS forks paired with surviving owned live `HEAD` snapshot & code-level structural complexity.
- **Strict vs. Broad LOC Filtering**: Excludes lockfiles, binaries (`NUL` byte sniff), minified bundles, vendored/build path segments, and oversized data dumps (`>5,000` lines); separates strict `programming_code_lines` / `programming_code_insertions` from broad `code_lines` / `code_insertions`.
- **Fail-Closed Privacy Gate (`--privacy auto|strict|open`)**: `assert_zero_privacy_leaks` checks ALL supplied resolved roots + realpaths, `Path.home()`, strict repo-identifying fields, and distinctive private repo names before write.

## 3. Adaptive Single-Repo Metrics & Crew Quality-Regression Radar (`engine/compute_metrics.py`, Schema `2.0.0`)

- **Adaptive Scope Profiles**: Sets `scope_profile: "single-repo" | "few-repos" | "multi-repo-portfolio"` and switches primary concurrency mode to `"subsystems"` (`parallel subsystems/week`) when `active_repos <= 2`.
- **Honest `baseline_only` Guard**: When `commits < 10` or `active_days < 4`, sets `inflection.status = "baseline_only"` (`headline_multiplier = 1.0`) with honest copy instead of fabricating a synthetic step-change multiplier.
- **6-Signal Crew Quality Radar (`quality_radar`)**:
  1. `test_coverage_trend`: Alerts if test-touching % drops `> 5 pp` vs. baseline.
  2. `diff_bloat_signal`: Alerts if median diff `> 300` LOC OR mega-commits (`500+` LOC) `> 35%`.
  3. `vertical_slice_rate`: `%` non-merge commits shipping production source + automated tests together.
  4. `revert_rate_signal`: Alerts if revert rate `> 1.0%`.
  5. `complexity_health`: Flags decomposition targets if deep-nesting `>= 20%` OR avg function size `> 50` LOC.
  6. `harness_roi_verdict`: Empirical verdict (`positive_both`, `speed_at_quality_cost`, `baseline_only`, `neutral`) on whether adopted tools/personas improved BOTH velocity AND quality.
- **Crew Pulse & Single-Owner Store (`--pulse-out`, `--store-out`)**: Emits `crew_pulse` (`[PACEMAKER-PULSE]` + `[PACEMAKER-AUDIT]` + `recommended_handoffs` for `HeadHoncho`, `NeckBeard`, `MeasureUp`, `PropellerHead`, `EdgeLord`) and atomically updates `.pacemaker.json`.
- **Era Separation & Complexity Vector**: Isolates `Pure Orchestrator` vs. `Crew + Orchestrator`, maintains strictly window-isolated Harness Flywheel ROI (`date >= inflection_date`), and reuses `.neckbeard.json` / `rustygraphify-out/graph.json` read-only.

## 4. Adaptive Visual System, Crew Quality Radar UI, Hipster Overhaul & Slideshow PDF (`engine/build_report.mjs`, `engine/render_exports.mjs`)

- **Adaptive Single-Repo & `baseline_only` Rendering**: `index.html`, `app.js`, `wrapped.html`, and `cards.html` gracefully render subsystem concurrency and Delivery & Quality Health Profiles without awkward `"1 parallel product"` or `"1.0× Step-Change"` copy.
- **Crew Ops Quality Radar Panel**: Embedded in `index.html` with `HEALTHY`/`WATCH`/`ALERT` badges, active regression alert box, and all 6 signal cards in the zero-purple Obsidian/Alabaster/Brass/Copper/Teal palette.
- **4 Curated Zero-Purple Themes + Branding**: `obsidian-brass`, `alabaster-editorial`, `blueprint-cobalt`, `forest-copper`, plus `--theme-css`, `--images-dir`, `[PACEMAKER->HIPSTER]` detection (`detectHipster()`), and `Built with Crew · PaceMaker` branding (`--no-branding` opt-out).
- **Native LinkedIn Slideshow PDF & Hardened CDP Exporter**: `cards.html?mode=slideshow` prints `exports/linkedin-slideshow.pdf` (`1080×1350`, verified `%PDF-` header & exact page count) alongside `2×` DPR PNG cards with strict overflow and path-containment verification.

## 5. 10-Harness Installer Contract (`scripts/install-all.js`, `scripts/cursor-sync.js`, `scripts/antigravity-mode.js`)

Supports all 10 harnesses: `claude`, `codex`, `grok`, `antigravity` (`--antigravity-mode=skills` 1× quota default), `gemini`, `copilot`, `pi`, `opencode`, `cursor`, and first-class **`cursor-cli`** (`cursor-agent` / `cursor-cli` / `agent`, syncing all 6 skills including `pacemaker-pulse`, agents, rules, and `hooks.json`).
