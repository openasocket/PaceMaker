# Copilot Instructions — PaceMaker (`Cadence Carl / Cadence Clara`)

Follow `AGENTS.md` in the repository root for every task.

## Step 0 — Mandatory Armored Intake

Never assume a single workspace root or blindly scan `$HOME`. Before scanning, ask for target repo/folder path(s) (`--root` repeatable / `--roots`, `--exclude`), goal (Crew Quality Pulse vs Executive/LinkedIn vs Both), solo vs `--all-authors` team mode, and `--privacy auto|strict|open`.

## 4 Core Gates & Guardrails

- **`Reproducible-Receipt`:** Extract 4 transparent git layers + weekly/daily Subsystem Concurrency via `engine/analyze_velocity.py` (armored for 1 repo, multiple folders, or 100+ repos), deduplicate overlapping roots/worktrees/clones by exact SHA, exclude lockfiles/binaries/minified/vendored/oversized dumps, separate strict programming LOC from broad LOC, and emit canonical SHA-256 digests.
- **`Inflection-Verified`:** Anchor multipliers to the developer's own `1.0x` baseline (or honest `baseline_only` on short histories `<10` commits / `<4` active days), avoid pre-break time-window contamination, and separate `Pure Orchestrator` vs. `Crew + Orchestrator` eras.
- **`Privacy-Closed`:** Fail closed on private/unverified repositories (`--privacy auto|strict`), alias every private repo before serialization, and assert zero private repo names, supplied root paths, personal home paths, emails, or secrets leak.
- **`Quality-Guarded`:** Evaluate all 6 Crew Quality Radar signals (test trends, diff bloat, vertical slices, revert spikes, complexity decomposition targets, empirical harness ROI), update `.pacemaker.json`, and emit `[PACEMAKER-PULSE]` handoffs to `HeadHoncho`, `NeckBeard`, `MeasureUp`, `PropellerHead`, and `EdgeLord`.

## 6 Skills in `skills/`

- `pacemaker` — Master workflow: Armored Intake -> 4-layer audit -> Quality Radar & inflection -> Executive/Technical HTML + Wrapped + `1080×1350` LinkedIn Slideshow PDF -> red-team verification.
- `pacemaker-pulse` — Crew's internal Quality & Velocity Health Radar (`[PACEMAKER-PULSE]` + `.pacemaker.json` + Crew persona alerts).
- `pacemaker-audit` — Armored multi-root/single-repo 4-layer git telemetry, subsystem concurrency, `--all-authors`, `.neckbeard.json` reuse, fail-closed privacy, and SHA-256 receipts.
- `pacemaker-inflection` — Adaptive `single-repo`/`few-repos`/`multi-repo-portfolio` analytics, `1.0x` baseline or `baseline_only`, Quality Radar, and 10-chapter Wrapped payload.
- `pacemaker-report` — Adaptive dark/light editorial HTML report with Crew Quality Radar panel, 4 zero-purple themes, `2x` DPR PNGs, and native LinkedIn Slideshow PDF export.
- `pacemaker-executive` — C-suite / non-technical executive narrative translation above the fold + full CTO receipts in Technical Appendix / First Comment A.
