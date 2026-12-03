---
name: pacemaker-pulse
description: "Crew Quality & Velocity Health Radar: fast delivery-health, QoQ/YoY/SoS delta, and quality-regression checks across 1 repo, multiple folders, or a full workspace across any review window. Updates .pacemaker.json, emits [PACEMAKER-PULSE] alerts on diff bloat, test-rate drops, vertical-slice gaps, revert spikes, complexity drift, and Risk/Tech-Debt hotspots (oversized files, missing CI repos), and routes objective ROI evidence to HeadHoncho, NeckBeard, MeasureUp, PropellerHead, and EdgeLord."
---

# PaceMaker Pulse (`/pacemaker-pulse`) — Crew Quality & Velocity Health Radar

**Wire Envelope:** `[PACEMAKER-PULSE]` · **Single-Owner Store:** `.pacemaker.json`

Use `/pacemaker-pulse` as Crew's continuous internal **Delivery Health & Quality-Regression Radar** — works seamlessly on **1 repository**, **explicit repos**, **multiple folders**, or **100+ repositories**, for solo developers (`--authors`) or whole teams (`--all-authors`), across any review window (`sprint`, `monthly`, `quarterly`, `annual`, `custom`, `all-time`).

## Step 0 — Mandatory Armored Intake (Ask All 4 Questions Before Scanning!)

If the user has not explicitly supplied these answers, **ALWAYS ask before running any scan** (never blindly scan `$HOME`!):

1. **Q1 — Repo / Folder Location(s):** Which repository or folder path(s) should be checked? (Single repo `--root <repo>`, explicit repos, multiple folders `--root <dirA> --root <dirB>` or `--roots <p1,p2>`, optional `--exclude <csv>`.)
2. **Q2 — Review Timeline & Comparison Baseline:** Which window (`--window sprint | monthly | quarterly | annual | custom | all-time`, optional `--year`, `--quarter 2026-Q1` [or `--quarter Q1 --year 2026`], `--since`/`--until` passed to `engine/analyze_velocity.py`) and comparison mode (automatic prior-period **SoS / MoM / QoQ / YoY** vs. explicit `1.0×` baseline)?
3. **Q3 — Output Style:** Pulse-only (`.pacemaker.json` + `[PACEMAKER-PULSE]`) or paired with `--style corporate` (`corporate-report.pdf`, `16:9` `corporate-deck.pdf`, `kpi_summary.csv`), `--style personal`, or `--style social`?
4. **Q4 — Scope & Privacy:** Solo developer (`--authors` / local `git config`) vs. Team / Repo-Wide (`--all-authors`), plus confirmed `--privacy auto | strict | internal | local` (`internal` for corporate/team internal repo names, `local` for personal local-only, `auto`/`strict` for public-safe aliasing).

## Fast Pulse Execution

```bash
# 1. Extract armored 4-layer git telemetry + subsystem concurrency + risk/debt probes
python3 engine/analyze_velocity.py \
  --root <repo-or-folder-1> [--root <folder-2>] \
  --out <output-dir>/data \
  [--window sprint|monthly|quarterly|annual|custom|all-time] \
  [--quarter 2026-Q1] \
  [--since 2026-01-01 --until 2026-03-31] \
  [--all-authors | --authors "Name,email@example.com"] \
  [--exclude "archive,sandbox"] \
  --privacy internal \
  --verify

# 2. Compute Quality Radar, Risk/Debt Register, Crew Pulse envelope & update .pacemaker.json
python3 engine/compute_metrics.py \
  --telemetry <output-dir>/data/raw_telemetry.json \
  --manifest <output-dir>/data/repo_manifest.json \
  --out <output-dir>/data/metrics_story.json \
  --pulse-out <output-dir>/data/crew_pulse.json \
  --store-out .pacemaker.json \
  --style corporate \
  [--csv-out <output-dir>/exports/kpi_summary.csv] \
  --audience technical
```

## 6 Monitored Quality & ROI Signals (`quality_radar`) + Risk Register

| Signal | Healthy Standard | Regression / Alert Trigger | Crew Handoff |
|---|---|---|---|
| `test_coverage_trend` | Steady/rising test-touching % | Drops `> 5 pp` vs. baseline / prior period | `[PACEMAKER->MEASUREUP]` |
| `diff_bloat_signal` | Atomic commits (`<= 150` LOC median) | Median diff `> 300` LOC OR mega-commits (`500+` LOC) `> 35%` | `[PACEMAKER->PROPELLERHEAD]` |
| `vertical_slice_rate` | `>= 15%` prod source + test together | `< 5%` vertical slices (`>= 10` non-merge commits) | `[PACEMAKER->MEASUREUP]` |
| `revert_rate_signal` | `<= 1.0%` revert rate | `> 1.0%` revert spike | `[PACEMAKER->EDGELORD]` |
| `complexity_health` | `< 10%` deep-nesting, `<= 40` LOC/fn | Deep-nesting `>= 20%` OR avg function `> 50` LOC | `[PACEMAKER->NECKBEARD]` |
| `harness_roi_verdict` | `positive_both` (faster + quality intact) | `speed_at_quality_cost` (faster while quality regresses) | `[PACEMAKER->HEADHONCHO]` |

Additionally surfaces **Risk & Technical Debt Register** hotspots — **oversized source files** and **repositories missing CI** — for `corporate` QBR packs (`corporate-report.pdf`, `16:9` `corporate-deck.pdf`, `kpi_summary.csv`) and `personal` self-coaching tidy lists.

## Adaptive Single-Repo & Short-History Behavior

- Automatically sets `scope_profile: "single-repo" | "few-repos" | "multi-repo-portfolio"`.
- For `<= 2` active repos, measures **Subsystem / Module Concurrency** (`src/auth`, `crates/core`, `packages/api` active per week & per day) instead of `"1 repo/week"`.
- For short histories (`< 10` commits or `< 4` active days), sets `inflection.status = "baseline_only"` (`1.0×`) rather than inventing a synthetic multiplier.

## Canonical Wire Output

```text
[PACEMAKER-PULSE status=<HEALTHY|WATCH|ALERT> scope=<single-repo|few-repos|multi-repo-portfolio> window=<window_preset> commits=<N> pace=<...> concurrency=<...> tests=<...>% median_diff=<...>LOC vslice=<...>% reverts=<...>% roi=<...> alerts=<count>]
```
