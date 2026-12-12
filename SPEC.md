# PaceMaker Technical Specification (`v0.5.3`)

## 1. Identity & Persona Contract

- **ID:** `pacemaker` · **Handle:** `PaceMaker` · **Version:** `0.5.3`
- **Kind / Squad:** `universal` / `delivery`
- **Alter Egos:** `Cadence Carl` (`carl`, default) & `Cadence Clara` (`clara`)
- **Wire Envelopes:** `[PACEMAKER-AUDIT]` (full audit receipts) & `[PACEMAKER-PULSE]` (continuous Crew quality & velocity health radar)
- **Single-Owner Store:** `.pacemaker.json` (sole writer; atomic `wx` `0o600` write, symlink refusal; sibling Crew stores strictly read-only)
- **Output Styles:** `["social", "corporate", "personal"]`
- **Window Presets:** `["all-time", "annual", "quarterly", "monthly", "sprint", "custom"]`
- **Collaborators:** `headhoncho`, `hipster`, `neckbeard`, `measureup`, `propellerhead`, `storyteller`, `cloutchaser`, `edgelord`
- **Non-Negotiable Gates:** `Reproducible-Receipt`, `Inflection-Verified`, `Privacy-Closed`, `Quality-Guarded`

## 2. Step 0 — Mandatory 4-Question Armored Intake Contract

Before scanning any repository or directory, PaceMaker MUST confirm all four parameters (never assuming a single workspace root or scanning `$HOME`):
1. **Q1 — Repo / Folder Location(s):** 1 repo, explicit repos, multiple folders, or full workspace (`--root` repeatable / `--roots <p1,p2>`, optional `--exclude <csv>`).
2. **Q2 — Review Timeline & Comparison Baseline:** `--window all-time | annual | quarterly | monthly | sprint | custom`, optional `--year <YYYY>`, `--quarter 2026-Q1` (shorthand `--quarter Q1 --year 2026` also accepted), or `--since <YYYY-MM-DD> --until <YYYY-MM-DD>` (passed to `engine/analyze_velocity.py`), plus automatic prior-period **QoQ / YoY / MoM / SoS** comparison vs. explicit baseline (`--baseline-since`/`--baseline-until` or `1.0×` self-baseline).
3. **Q3 — Output Style:** `--style social | corporate | personal`.
4. **Q4 — Scope & Privacy:** Solo (`--authors`) vs. Team (`--all-authors` / `--team`), with style-driven privacy default explicitly confirmed (`auto | strict | internal | local`, with legacy `--privacy open` silently normalized to `local`: `social` -> fail-closed `strict`; `corporate` -> `internal` for corporate/team repo names while blocking root/`$HOME` paths, or `--privacy strict` for external boards; `personal` -> `local` for local-only fidelity stamped with the local-only notice).

## 3. Armored Multi-Root, Windowed Telemetry (`engine/analyze_velocity.py`)

- **Flexible Root Discovery**: Accepts repeatable `--root <path>` AND comma-separated `--roots <p1,p2,...>` where each path may be either a single git repository directly (`<path>/.git`) or a parent folder containing 1..N repositories (up to depth 4).
- **Overlap & Object-Store Deduplication**: Deduplicates overlapping roots (e.g., `~/dev` + `~/dev/app`) at discovery time by canonical `realpath`, groups linked worktrees by git common-dir hash, and deduplicates commits globally by exact 40-char SHA.
- **Window Filtering & Contributor Modes**: Supports `--window`, `--year`, `--quarter 2026-Q1` (shorthand `--quarter Q1 --year 2026` also accepted), `--since`/`--until`, `--baseline-since`/`--baseline-until` (emitting **QoQ / YoY / MoM / SoS** period comparison labels), solo mode (`--authors` or auto-detected `git config`), team mode (`--all-authors` / `--team` alias), and `--exclude <csv>`.
- **Armored Edge Cases**: Handles single repo (`1` repo), tiny history (`1–5` commits), empty repo (`0` commits / unborn `HEAD`), shallow clones (flagged in `warnings`), detached `HEAD` (`git log --all HEAD`), zero remotes, zero AI trailers, zero tests, non-ASCII filenames (`core.quotePath=false`), symlink-escape protection, and corrupted/unreadable `.git` checkouts gracefully.
- **Subsystem Concurrency, Risk Probes, Complexity & Ecosystem Detection**:
  - Extracts distinct top-level code subsystems (`src/auth`, `crates/core`, `packages/api`) active per day, ISO week, and month alongside repo concurrency.
  - Computes live code structural complexity including deep-nesting lines (`>=16` leading spaces or `>=4` leading tabs), function counts, decision density, `shell_false_guards`, `shell_true_calls`, and `unsafe_or_unwrap_hits`.
  - Collects **Risk & Technical Debt** hotspots (`debt_hotspots`): `oversized_files` (`>800` non-empty prod LOC, top 10 plus `oversized_files_total_count`), `repos_missing_ci`, `doc_to_code_sprawl_repos` (`>=20` `.md` files and `.md` count strictly greater than prod source files), plus `shell_true_calls` in live complexity.
  - Detects **Maestro** orchestration artifacts/trailers for proof-backed `Built with Crew · PaceMaker + Maestro` (`https://runmaestro.ai`) attribution.
  - Unconditionally ingests existing `.neckbeard.json` and code-graph artifacts strictly read-only whenever present in owned repositories, checking `.crew/graph.json` (`crew.code-graph.v1`, `crew-graph`) → `.propellerhead-graph/graph.json` (`propellerhead.code-graph.v1`) → `rustygraphify-out/graph.json` (read-only legacy fallback). In solo mode, builds use `crew-graph build --json --owner pacemaker --respect-owner`; when `$CREW_CONFIG_DIR/graph-owner.json` sets `owner: "crew-flashmob"`, graph ownership defers to `crew-flashmob graph refresh`.
- **4 Transparency Layers**:
  1. `raw_all_repos`: Every commit across deduplicated checkouts discovered under supplied roots.
  2. `deduped_all_commits`: Globally deduplicated by exact commit SHA across canonical git stores.
  3. `solo_and_agent_deduped` (Primary Lens): Solo + owned-repo agent commits (or all non-bot contributors in `--all-authors` / `--team` mode).
  4. `solo_ownership_split`: Owned repositories vs. upstream OSS forks paired with surviving owned live `HEAD` snapshot & code-level structural complexity.
- **Strict vs. Broad LOC Filtering & Fail-Closed Privacy Gate (`--privacy auto|strict|internal|local`)**:
  - Excludes lockfiles, binaries (`NUL` byte sniff), minified bundles, vendored/build path segments, and oversized data dumps (`>5,000` lines); separates strict `programming_code_lines` / `programming_code_insertions` from broad `code_lines` / `code_insertions`.
  - Legacy `--privacy open` is silently normalized to `local`.
  - `assert_zero_privacy_leaks` fails closed before write: in `auto` and `strict` modes it blocks all supplied root paths, `Path.home()`, strict repo-identifying fields, and private/unverified repo names; in `internal` mode it permits corporate/team repo names while **still blocking all supplied root paths and `Path.home()`**; `local` permits full personal local-only fidelity.

## 4. Windowed Inflection, Quality Radar & Style Payloads (`engine/compute_metrics.py`)

- **Review Windows, Self-Baseline Inflection & Prior-Period Comparison**:
  - Anchors headline velocity multipliers on `commits / active day` against the developer's own `1.0×` pre-break baseline (while tracking strict programming LOC and insertions alongside).
  - Computes window-isolated current vs. prior-period deltas (**QoQ / YoY / MoM / SoS** or equal-length prior period) with zero-denominator guards.
- **Adaptive Scope Profiles & Honest `baseline_only` Guard**:
  - Sets `scope_profile: "single-repo" | "few-repos" | "multi-repo-portfolio"`.
  - Switches primary concurrency mode to `"subsystems"` (tracking weekly and daily active subsystems) when `active_repos <= 2`.
  - Sets `inflection.status = "baseline_only"` (`1.0×`) when `commits < 10` or `active_days < 4`.
- **6-Signal Crew Quality Radar (`quality_radar`)**:
  1. `test_coverage_trend`: Compares intra-window `post - pre` test-touching commit `%` and alerts if it drops `> 5 pp` (meanwhile `corporate_kpi` separately adds prior-period QoQ/YoY/MoM/SoS comparisons).
  2. `diff_bloat_signal`: Alerts if median diff `> 300` LOC OR mega-commits (`500+` LOC) `> 35%`.
  3. `vertical_slice_rate`: `%` non-merge commits shipping production source + automated tests together.
  4. `revert_rate_signal`: Alerts if revert rate `> 1.0%`.
  5. `complexity_health`: Flags decomposition targets if deep-nesting (`>=16` spaces or `>=4` tabs) `>= 20%` OR avg function size `> 50` LOC.
  6. `harness_roi_verdict`: Empirical verdict (`positive_both`, `speed_at_quality_cost`, `baseline_only`, `neutral`) on whether adopted tools/personas improved BOTH velocity AND quality.
- **Style-Specific Metric Payloads & 7-Slide `social_story` Carousels**:
  - `social`: Executive paradox narrative, hash-free 7-slide `social_story` (`hook_inflection` → `yoy_comparison` → `quality_proof` → `parallel_concurrency` → `workflow_leverage` → `stack_and_cadence` → `takeaway_cta`), conditional Maestro attribution flag, 10-chapter Wrapped payload, and public-safe `linkedin_post_draft.md` via `--social-copy-out`.
  - `corporate`: QoQ/YoY/MoM/SoS deltas, Complexity & Quality Radar, **Risk & Technical Debt Register** (`oversized_files` `>800` prod LOC, `repos_missing_ci`, `doc_to_code_sprawl_repos`, `shell_true_calls`), light-editorial 7-slide `social_story` (`corp_velocity_headline` → `corp_value_economics` → `corp_kpi_scorecard` → `corp_toolchain_roi` → `corp_portfolio_bandwidth` → `corp_risk_governance` → `corp_executive_summary`), RFC-4180 `kpi_summary.csv` via `--csv-out`, and optional `--social-copy-out`.
  - `personal`: 24-hour chronotype & peak 4h flow window, **sustainability/burnout gauge**, **craft evolution vs. past-self**, **personal bests**, **private self-coaching tidy list**, 7-slide personal craft `social_story` (`personal_rhythm` → `personal_focus_habits` → `personal_commit_dna` → `personal_wins` → `personal_craft_growth` → `personal_improvement_areas` → `personal_action_plan`), Obsidian/Notion-ready `personal_retrospective.md` via `--journal-out`, and optional `--social-copy-out`.
- **Crew Pulse, Wire Envelopes & Single-Owner Store (`--pulse-out`, `--store-out`)**:
  - Emits `crew_pulse` with `recommended_handoffs` (`HeadHoncho`, `NeckBeard`, `MeasureUp`, `PropellerHead`, `EdgeLord`) and exact wire envelopes:
    - `[PACEMAKER-PULSE status=<status> scope=<scope_profile> commits=<N> pace=<pace> concurrency=<conc> tests=<pct>% median_diff=<N>LOC vslice=<pct>% reverts=<pct>% roi=<verdict> alerts=<N>]`
    - `[PACEMAKER-AUDIT gate=PASS scope=<scope_profile> audience=<audience> privacy=<mode> health=<status> telemetry_sha256=<12-hex>]`
  - Atomically updates `.pacemaker.json`.
- **Era Separation & Complexity Vector**: Isolates `Pure Orchestrator` vs. `Crew + Orchestrator`, maintains strictly window-isolated Harness Flywheel ROI (`date >= inflection_date`), and reuses `.neckbeard.json` / `.crew/graph.json` (with read-only `.propellerhead-graph/graph.json` / `rustygraphify-out/graph.json` fallback) read-only.

## 5. 3-Style Rendering, Hybrid Video & Exporters (`engine/build_report.mjs`, `engine/video_spec.mjs`, `engine/render_exports.mjs`)

- **Report Hydrator (`engine/build_report.mjs`)**:
  - Always emits `index.html`, `styles.css`, `app.js`, `wrapped.html`, `cards.html`, `video.html`, and `video_spec.json` (plus `corporate-deck.html` when `--style corporate`).
  - **4 Curated Zero-Purple Themes:** `obsidian-brass` (dark default for `social`/`personal`), `alabaster-editorial` (light default for `corporate`), `blueprint-cobalt`, `forest-copper`; supports `--theme-css <custom.css>`, `--images-dir` / `--photos <dir>`, and `--title`.
  - **Clickable Branding & Maestro Attribution:** Footer renders **`Built with Crew · PaceMaker · thecrewis.here`** linking `https://thecrewis.here`, or **`Built with Crew · PaceMaker + Maestro · thecrewis.here · runmaestro.ai`** linking both `https://thecrewis.here` and `https://runmaestro.ai` when Maestro is detected in telemetry or `--brand-maestro` is passed (`--no-branding` strips both).
  - **Personal Local-Only Notice:** Local personal reports display the exact banner string `"Personal Local Copy — Switch to --style social Before Sharing"`.
  - **Crew Persona Detection:** `detectHipster()` (in `build_report.mjs` and `hooks/lib.js`) and `detectNeckBeard()` (in `hooks/lib.js`) probe the Crew registry (`$CREW_CONFIG_DIR/registry/personas/<id>.json`) plus **9 installed harnesses** (Claude Code, OpenAI Codex, Cursor IDE, Cursor CLI, Antigravity CLI, Gemini CLI, Grok CLI, OpenCode, Pi/OMP).
- **Hybrid Animated Video (`engine/video_spec.mjs` + `video.html` + `render_exports.mjs --include-video`)**:
  - **Formats (4):** `landscape` (`1920×1080`, default 16:9), `square` (`1080×1080`), `portrait` (`1080×1350`), `reels` (`1080×1920`).
  - **Visual Grammar:** 8 zero-purple palettes (5 dark: `obsidian-brass`, `midnight-copper`, `deep-forest-gold`, `cobalt-amber`, `slate-terracotta`; 3 light: `alabaster-editorial`, `ivory-slate-teal`, `warm-vellum-copper`; `isPurpleHex()` rejects `245°–325°` hues with saturation `>= 18%`), 6 generative backdrops (`topographic-contours`, `orbital-telemetry`, `isometric-pulse-grid`, `kinetic-beams`, `horizon-waveform`, `editorial-rings`), 4 choreographies (`editorial-glide`, `kinetic-punch`, `blueprint-draft`, `magazine-cut`), and 7 declarative vector motifs (`ring`, `arc`, `grid`, `beam`, `dots`, `polyline`, `badge-seal`).
  - **Build & Export Flags:** `build_report.mjs` accepts `--video-spec <file.json>`, `--video-seed random|<seed>`, `--video-format`, `--video-fps`, `--video-scene-sec`; `render_exports.mjs` accepts `--include-video`, `--force-private-video`, `--video-fps`, `--video-duration-scale`.
  - **Video Export & Privacy Gate:** Emits `exports/video-poster.png` and `exports/linkedin-video.mp4` via `ffmpeg` H.264 (falling back to native Chromium `MediaRecorder` `.mp4`/`.webm` when `ffmpeg` is absent); fails closed on `public_share_safe=false` (`local`/`internal`) unless `--force-private-video` is explicitly passed.
- **CDP Renderer & Exporter (`engine/render_exports.mjs`)**:
  - `--style social`: 2 landscape hero PNGs (`1200×628` → `2400×1256` at `2×` DPR), 7 portrait carousel PNGs (`1080×1350` → `2160×2700` at `2×` DPR), 7-slide `1080×1350` `exports/linkedin-slideshow.pdf`, `previews/`, `export_manifest.json`.
  - `--style corporate`: 5 widescreen `16:9` slide PNGs (`1920×1080` → `3840×2160` at `2×` DPR), `exports/corporate-deck.pdf` (`16:9`), `exports/corporate-report.pdf` (Letter), `previews/`, `export_manifest.json` (plus optional public-safe 7-slide `linkedin-slideshow.pdf` with `--include-slideshow`).
  - `--style personal`: desktop `previews/` of `index.html` & `wrapped.html`, `export_manifest.json` (plus optional public-safe 7-slide `linkedin-slideshow.pdf` with `--include-slideshow`).
  - **Hardened Audit Assertions:** Sibling-prefix-safe loopback server with automatic `file://` fallback; macOS keychain-safe Chromium flags; exits non-zero on `2×` DPR mismatch, PDF `%PDF-` header/page-count mismatch, card/slide overflow, `390px` mobile horizontal overflow, broken images, console/page errors, or local network failures.

## 6. 10-Harness Installer, Hooks & Native Plugins

- **Filesystem Safety Layer (`scripts/fs-safe.js`)**:
  - Fail-closed `lstatSync` symlink checks across ancestor chains, leaf targets, and recursive directory trees (`assertNoAncestorSymlinks`, `assertNotSymlinkIfExists`, `assertNoSymlinksInTree`).
  - Bounded regular-file reads (`readRegularFileBounded`, `O_NOFOLLOW` where supported).
  - Atomic `wx` `0o600` temp-file writes (`writeFileAtomic` with `crypto.randomBytes` and guaranteed `.tmp` cleanup) and atomic staged directory copies (`copyTreeStaged`, `dereference: false`).
- **10-Harness Installer (`scripts/install-all.js`, `scripts/cursor-sync.js`, `scripts/antigravity-mode.js`)**:
  - Harnesses: `claude`, `codex`, `grok`, `antigravity` (`--antigravity-mode=skills` 1× default stowing `agents/` → `agents.disabled/` and writing the fenced `<!-- crew-antigravity-1x:start -->` block in `~/.gemini/GEMINI.md`), `gemini`, `copilot`, `pi` (`~/.pi/agent/extensions/pacemaker` and/or `~/.omp/agent/extensions/pacemaker`), `opencode` (staged bundle + ESM re-export shim, zero symlinks), `cursor`, and first-class `cursor-cli` (`cursor-agent` / `cursor-cli` / `agent`).
  - CLI Flags: `--dry-run`, `--harness=<csv>` (aliases `--harnesses`, `--only`), `--antigravity-mode=skills|agents` (`--antigravity-skills`, `--antigravity-agents`), `--no-pull`, `--json`, `--help`/`-h`.
  - Environment Overrides: `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `CURSOR_CONFIG_DIR`, `CURSOR_CLI_CONFIG_DIR`, `CREW_CONFIG_DIR`, `CREW_ANTIGRAVITY_MODE` *(GitHub Copilot CLI targets `~/.copilot` directly with no environment override)*.
  - Crew Registry Presence: `registerPersonaPresence()` validates `crew-persona.json`, strips `installerTargets`, atomically writes `$CREW_CONFIG_DIR/registry/personas/pacemaker.json` (`0o600`), and appends an installation event to `$CREW_CONFIG_DIR/registry/presence.jsonl` (`O_NOFOLLOW`, `0o600`).
- **Lifecycle Hooks (`hooks/`)**:
  - `hooks/claude-hooks.json` & `hooks/cursor-hooks.json` (bridged via `hooks/cursor-adapter.js` with `shell: false` and exit code `2` on PreToolUse denial).
  - `hooks/session-start.js` (dormant by default unless `PACEMAKER_LEVEL` or active session) & `hooks/subagent-start.js` (`PACEMAKER_SUBAGENTS=0` opt-out).
  - `hooks/prompt.js`: routes `/pacemaker`, `/cadence`, and `/pacemaker-{audit,inflection,report,executive,pulse}` commands plus `lite|full|paranoid|off`, `persona carl|clara`, `style`, `window`, `audience`, `privacy`, `pulse`, and `status`; stores per-session state under `$XDG_STATE_HOME/pacemaker` (`~/.local/state/pacemaker`).
  - `hooks/guard.js` (PreToolUse fail-closed guard): blocks writes to all **14 sibling Crew stores** (`.crew.json`, `.headhoncho.json`, `.rainmaker.json`, `.propellerhead.json`, `.neckbeard.json`, `.hipster.json`, `.edgelord.json`, `.infrasmith.json`, `.storyteller.json`, `.cloutchaser.json`, `.userchamp.json`, `.redline.json`, `.measureup.json`, `.dealmaker.json`), blocks raw API keys / private keys in `.pacemaker.json` or telemetry/report outputs, and blocks destructive git history commands (`git push --force`/`-f`/`--force-with-lease`, `git reset --hard`, `git clean -f`, `git filter-branch`, `git filter-repo`).
- **Native Plugins**:
  - OpenCode / Kilo Code (`.opencode/plugins/pacemaker.mjs`): mounts all 6 bundled skills, registers `/pacemaker`, and injects active rules + `.pacemaker.json` digest into system context/compaction hooks.
  - Pi / Oh My Pi (`pi-extension/index.js`): registers `/pacemaker`, `/cadence`, and `/pacemaker-{audit,inflection,report,executive,pulse}` commands with completions, status strip, and `before_agent_start` system prompt injection.

## 7. Git Commit Trailer & Release Notes Policy

- **`Crew:` Git Commit Trailer**: Every git commit made by PaceMaker MUST end with the single-line `Crew:` trailer (`Crew: PaceMaker <https://thecrewis.here/pacemaker>`, or `plan.gitTrailer` during a FlashMob run), skipped ONLY when explicitly opted out via `CREW_GIT_TRAILERS=0` or `"gitTrailers": false`.
- **Structured Commit Notes**: Every git commit MUST include a clear subject line plus a concise bulleted body describing what changed and how it was verified, followed by the `Crew:` trailer (never bare one-line commits without context).
- **Explicit Release Notes**: Every tag / GitHub Release MUST publish explicit written Markdown release notes (`gh release create vX.Y.Z --title "vX.Y.Z" --notes "..."` or `--notes-file`) covering `## What's Changed`, highlights, commits included, verification results, and a `**Full Changelog**` compare link — NEVER relying on bare `gh release create --generate-notes` alone.
