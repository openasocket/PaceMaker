---
name: pacemaker-pulse
description: "Crew Quality & Velocity Health Radar: fast delivery-health and quality-regression checks across 1 repo, multiple folders, or a full workspace. Updates .pacemaker.json, emits [PACEMAKER-PULSE] alerts on diff bloat, test-rate drops, vertical-slice gaps, revert spikes, and complexity drift, and routes objective ROI evidence to HeadHoncho, NeckBeard, MeasureUp, PropellerHead, and EdgeLord."
---

# PaceMaker Pulse (`/pacemaker-pulse`) — Crew Quality & Velocity Health Radar

**Wire Envelope:** `[PACEMAKER-PULSE]` · **Single-Owner Store:** `.pacemaker.json`

Use `/pacemaker-pulse` as Crew's continuous internal **Delivery Health & Quality-Regression Radar** — works seamlessly on **1 repository**, **a few folders**, or **100+ repositories**, for solo developers (`--authors`) or whole teams (`--all-authors`).

## Step 0 — Mandatory Armored Intake (Ask Before Scanning!)

If the user has not explicitly named the target path(s), **ALWAYS ask before running any scan** (never blindly scan `$HOME`!):

1. **Target path(s):** Which repository or folder path(s) should be checked? (Single repo `--root <repo>`, multiple folders `--root <dirA> --root <dirB>` or `--roots <p1,p2>`, optional `--exclude <csv>`.)
2. **Contributor scope:** Solo developer (`--authors` / local `git config`) or Team / Repo-Wide health (`--all-authors`)?
3. **Privacy posture:** `auto` (fail-closed aliasing for private/unverified repos), `strict`, or `open`?

## Fast Pulse Execution

```bash
# 1. Extract armored 4-layer git telemetry + subsystem concurrency
python3 engine/analyze_velocity.py \
  --root <repo-or-folder-1> [--root <folder-2>] \
  --out <output-dir>/data \
  [--all-authors | --authors "Name,email@example.com"] \
  [--exclude "archive,sandbox"] \
  --privacy auto \
  --verify

# 2. Compute Quality Radar, Crew Pulse envelope & update .pacemaker.json
python3 engine/compute_metrics.py \
  --telemetry <output-dir>/data/raw_telemetry.json \
  --manifest <output-dir>/data/repo_manifest.json \
  --out <output-dir>/data/metrics_story.json \
  --pulse-out <output-dir>/data/crew_pulse.json \
  --store-out .pacemaker.json \
  --audience technical
```

## 6 Monitored Quality & ROI Signals (`quality_radar`)

| Signal | Healthy Standard | Regression / Alert Trigger | Crew Handoff |
|---|---|---|---|
| `test_coverage_trend` | Steady/rising test-touching % | Drops `> 5 pp` vs. baseline | `[PACEMAKER->MEASUREUP]` |
| `diff_bloat_signal` | Atomic commits (`<= 150` LOC median) | Median diff `> 300` LOC OR mega-commits (`500+` LOC) `> 35%` | `[PACEMAKER->PROPELLERHEAD]` |
| `vertical_slice_rate` | `>= 15%` prod source + test together | `< 5%` vertical slices (`>= 10` non-merge commits) | `[PACEMAKER->MEASUREUP]` |
| `revert_rate_signal` | `<= 1.0%` revert rate | `> 1.0%` revert spike | `[PACEMAKER->EDGELORD]` |
| `complexity_health` | `< 10%` deep-nesting, `<= 40` LOC/fn | Deep-nesting `>= 20%` OR avg function `> 50` LOC | `[PACEMAKER->NECKBEARD]` |
| `harness_roi_verdict` | `positive_both` (faster + quality intact) | `speed_at_quality_cost` (faster while quality regresses) | `[PACEMAKER->HEADHONCHO]` |

## Adaptive Single-Repo & Short-History Behavior

- Automatically sets `scope_profile: "single-repo" | "few-repos" | "multi-repo-portfolio"`.
- For `<= 2` active repos, measures **Subsystem / Module Concurrency** (e.g., `src/auth`, `crates/core`, `packages/api` active per week & per day) instead of `"1 repo/week"`.
- For short histories (`< 10` commits or `< 4` active days), sets `inflection.status = "baseline_only"` (`1.0x`) rather than inventing a synthetic multiplier.

## Canonical Wire Output

```text
[PACEMAKER-PULSE status=<HEALTHY|WATCH|ALERT> scope=<single-repo|few-repos|multi-repo-portfolio> commits=<N> pace=<...> concurrency=<...> tests=<...>% median_diff=<...>LOC vslice=<...>% reverts=<...>% roi=<...> alerts=<count>]
```
