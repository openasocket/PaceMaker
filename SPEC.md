# PaceMaker Technical Specification (`v0.4.2`)

## 1. Identity & Persona Contract

- **ID:** `pacemaker` · **Handle:** `PaceMaker` · **Version:** `0.4.2`
- **Kind / Squad:** `universal` / `delivery`
- **Alter Egos:** `Cadence Carl` (`carl`, default) & `Cadence Clara` (`clara`)
- **Wire Envelopes:** `[PACEMAKER-AUDIT]` (full audit receipts) & `[PACEMAKER-PULSE]` (continuous Crew quality & velocity health radar)
- **Single-Owner Store:** `.pacemaker.json` (sole writer; atomic write, symlink refusal; sibling Crew stores strictly read-only)
- **Output Styles:** `["social", "corporate", "personal"]`
- **Window Presets:** `["all-time", "annual", "quarterly", "monthly", "sprint", "custom"]`
- **Collaborators:** `headhoncho`, `hipster`, `neckbeard`, `measureup`, `propellerhead`, `storyteller`, `cloutchaser`, `edgelord`
- **Non-Negotiable Gates:** `Reproducible-Receipt`, `Inflection-Verified`, `Privacy-Closed`, `Quality-Guarded`

## 2. Step 0 — Mandatory 4-Question Armored Intake Contract

Before scanning any repository or directory, PaceMaker MUST confirm all four parameters (never assuming a single workspace root or scanning `$HOME`):
1. **Q1 — Repo / Folder Location(s):** 1 repo, explicit repos, multiple folders, or full workspace (`--root` repeatable / `--roots <p1,p2>`, optional `--exclude <csv>`).
2. **Q2 — Review Timeline & Comparison Baseline:** `--window all-time | annual | quarterly | monthly | sprint | custom`, optional `--year <YYYY>`, `--quarter 2026-Q1` (shorthand `--quarter Q1 --year 2026` also accepted), or `--since <YYYY-MM-DD> --until <YYYY-MM-DD>` (passed to `engine/analyze_velocity.py`), plus automatic prior-period **QoQ / YoY / SoS** comparison vs. explicit baseline (`--baseline-since`/`--baseline-until` or `1.0×` self-baseline).
3. **Q3 — Output Style:** `--style social | corporate | personal`.
4. **Q4 — Scope & Privacy:** Solo (`--authors`) vs. Team (`--all-authors`), with style-driven privacy default explicitly confirmed (`auto | strict | internal | local`: `social` -> fail-closed `strict`; `corporate` -> `internal` for corporate/team internal repo names or `--privacy strict` for external boards; `personal` -> `local` for local-only fidelity stamped with local-only notice).

## 3. Armored Multi-Root, Windowed Telemetry (`engine/analyze_velocity.py`)

- **Flexible Root Discovery**: Accepts repeatable `--root <path>` AND comma-separated `--roots <p1,p2,...>` where each path may be either a single git repository directly (`<path>/.git`) or a parent folder containing 1..N repositories (up to depth 4).
- **Overlap & Object-Store Deduplication**: Deduplicates overlapping roots (e.g., `~/dev` + `~/dev/app`) at discovery time by canonical `realpath`, groups linked worktrees by git common-dir hash, and deduplicates commits globally by exact 40-char SHA.
- **Window Filtering & Contributor Modes**: Supports `--window`, `--year`, `--quarter 2026-Q1` (shorthand `--quarter Q1 --year 2026` also accepted), `--since`/`--until`, `--baseline-since`/`--baseline-until`, solo mode (`--authors` or auto-detected `git config`), team mode (`--all-authors` / `--team`), and `--exclude <csv>`.
- **Armored Edge Cases**: Handles single repo (`1` repo), tiny history (`1–5` commits), empty repo (`0` commits / unborn `HEAD`), shallow clones (flagged in `warnings`), detached `HEAD` (`git log --all HEAD`), zero remotes, zero AI trailers, zero tests, non-ASCII filenames (`core.quotePath=false`), symlink-escape protection, and corrupted/unreadable `.git` checkouts gracefully.
- **Subsystem Concurrency, Risk Probes & Ecosystem Detection**:
  - Extracts distinct top-level code subsystems (`src/auth`, `crates/core`, `packages/api`) active per day, ISO week, and month alongside repo concurrency.
  - Collects **Risk & Technical Debt** indicators (oversized source files and repositories missing CI configuration).
  - Detects **Maestro** orchestration artifacts/trailers for proof-backed `Built with Crew · PaceMaker + Maestro` (`https://runmaestro.ai`) attribution.
  - Reuses existing `.neckbeard.json` and `rustygraphify-out/graph.json` artifacts strictly read-only.
- **4 Transparency Layers**:
  1. `raw_all_repos`: Every commit across deduplicated checkouts discovered under supplied roots.
  2. `deduped_all_commits`: Globally deduplicated by exact commit SHA across canonical git stores.
  3. `solo_and_agent_deduped` (Primary Lens): Solo + owned-repo agent commits (or all non-bot contributors in `--all-authors` mode).
  4. `solo_ownership_split`: Owned repositories vs. upstream OSS forks paired with surviving owned live `HEAD` snapshot & code-level structural complexity.
- **Strict vs. Broad LOC Filtering & Fail-Closed Privacy Gate (`--privacy auto|strict|internal|local`)**: Excludes lockfiles, binaries (`NUL` byte sniff), minified bundles, vendored/build path segments, and oversized data dumps (`>5,000` lines); separates strict `programming_code_lines` / `programming_code_insertions` from broad `code_lines` / `code_insertions`; `assert_zero_privacy_leaks` verifies ALL supplied roots, `Path.home()`, strict repo-identifying fields, and private repo names fail closed before write in `auto`/`strict` modes (`internal` permits corporate/team repo names; `local` permits personal local-only fidelity).

## 4. Windowed Inflection, Quality Radar & Style Payloads (`engine/compute_metrics.py`)

- **Review Windows & Automatic Prior-Period Comparison**: Computes window-isolated current vs. prior-period deltas (**QoQ / YoY / SoS** or equal-length prior period) alongside explicit `1.0×` self-baseline anchoring.
- **Adaptive Scope Profiles & Honest `baseline_only` Guard**: Sets `scope_profile: "single-repo" | "few-repos" | "multi-repo-portfolio"`, switches primary concurrency mode to `"subsystems"` when `active_repos <= 2`, and sets `inflection.status = "baseline_only"` (`1.0×`) when `commits < 10` or `active_days < 4`.
- **6-Signal Crew Quality Radar (`quality_radar`)**:
  1. `test_coverage_trend`: Alerts if test-touching % drops `> 5 pp` vs. baseline/prior period.
  2. `diff_bloat_signal`: Alerts if median diff `> 300` LOC OR mega-commits (`500+` LOC) `> 35%`.
  3. `vertical_slice_rate`: `%` non-merge commits shipping production source + automated tests together.
  4. `revert_rate_signal`: Alerts if revert rate `> 1.0%`.
  5. `complexity_health`: Flags decomposition targets if deep-nesting `>= 20%` OR avg function size `> 50` LOC.
  6. `harness_roi_verdict`: Empirical verdict (`positive_both`, `speed_at_quality_cost`, `baseline_only`, `neutral`) on whether adopted tools/personas improved BOTH velocity AND quality.
- **Style-Specific Metric Payloads**:
  - `social`: Executive paradox narrative, hash-free slide data, conditional Maestro attribution flag, and 10-chapter Wrapped payload.
  - `corporate`: QoQ/YoY/SoS deltas, Complexity & Quality Radar, **Risk & Technical Debt Register** (oversized files, missing CI repos), and RFC-4180 `kpi_summary.csv` emission via `--csv-out`.
  - `personal`: Chronotype & **sustainability/burnout gauge**, **craft evolution vs. past-self**, **personal bests**, **private self-coaching tidy list**, and Obsidian/Notion-ready `personal_retrospective.md` emission via `--journal-out`.
- **Crew Pulse & Single-Owner Store (`--pulse-out`, `--store-out`)**: Emits `crew_pulse` (`[PACEMAKER-PULSE]` + `[PACEMAKER-AUDIT]` + `recommended_handoffs` for `HeadHoncho`, `NeckBeard`, `MeasureUp`, `PropellerHead`, `EdgeLord`) and atomically updates `.pacemaker.json`.
- **Era Separation & Complexity Vector**: Isolates `Pure Orchestrator` vs. `Crew + Orchestrator`, maintains strictly window-isolated Harness Flywheel ROI (`date >= inflection_date`), and reuses `.neckbeard.json` / `rustygraphify-out/graph.json` read-only.

## 5. 3-Style Rendering, Exporters & Crew Visual Composition (`engine/build_report.mjs`, `engine/render_exports.mjs`)

- **`--style social`** *(LinkedIn / X / Executive awareness)*:
  - Dark editorial magazine (`index.html`), 10-chapter `wrapped.html`, hash-free `1080×1350` `exports/linkedin-slideshow.pdf` (verified `%PDF-` header & exact page count), `2×` DPR `1200×628` (`2400×1256`) hero cards, and ready-to-post copy.
  - Fail-closed strict privacy; footer credits **`Built with Crew · PaceMaker`** — or **`Built with Crew · PaceMaker + Maestro`** linking to `https://runmaestro.ai` when Maestro orchestration is detected (`--no-branding` opt-out).
- **`--style corporate`** *(Internal KPI / QBR / Crew Ops)*:
  - Light-first boardroom dashboard (`index.html`), print-ready `exports/corporate-report.pdf`, widescreen `16:9` (`1920×1080`) `exports/corporate-deck.pdf`, `exports/kpi_summary.csv`, `.pacemaker.json` pulse, QoQ/YoY deltas, Complexity & Quality Radar, and Risk & Technical Debt Register (oversized files, missing CI repos); uses internal repo names or `--privacy strict` for external boards.
- **`--style personal`** *(Private Builder Retrospective)*:
  - Warm craft journal (`index.html`), Window Wrapped (`wrapped.html`), Obsidian/Notion-ready `personal_retrospective.md`, chronotype & sustainability/burnout gauge, craft evolution vs. past-self, personal bests, and private self-coaching tidy list; full local fidelity clearly stamped *"Local Personal Copy — Switch to `--style social` Before Sharing"*.
- **Themes, Hipster Overhaul & Browser Audit**: 4 curated zero-purple themes (`obsidian-brass`, `alabaster-editorial`, `blueprint-cobalt`, `forest-copper`), `--theme-css`, `--images-dir`, `[PACEMAKER->HIPSTER]` detection (`detectHipster()`), and hardened CDP verification asserting zero console errors, zero broken images, zero card overflow, and zero `390px` mobile horizontal overflow.

## 6. 10-Harness Installer Contract (`scripts/install-all.js`, `scripts/cursor-sync.js`, `scripts/antigravity-mode.js`)

Supports all 10 harnesses: `claude`, `codex`, `grok`, `antigravity` (`--antigravity-mode=skills` 1× quota default), `gemini`, `copilot`, `pi`, `opencode`, `cursor`, and first-class **`cursor-cli`** (`cursor-agent` / `cursor-cli` / `agent`, syncing all 6 skills including `pacemaker-pulse`, agents, rules, and `hooks.json`).
