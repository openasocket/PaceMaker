---
name: pacemaker-inflection
description: "1.0x Pre-AI baseline anchoring, 6 review window presets (all-time|annual|quarterly|monthly|sprint|custom) with automatic prior-period QoQ/YoY/SoS comparison, statistical era changepoint detection, 6-signal Quality Radar, Corporate Risk & Technical Debt Register, Personal chronotype/sustainability/craft evolution, FTE delivery throughput range, Cognitive Concurrency, Harness Flywheel ROI, and 10-chapter Wrapped payload via engine/compute_metrics.py."
---

# PaceMaker Inflection (`/pacemaker-inflection`)

Use this skill to compute statistically honest velocity inflections, prior-period **QoQ / YoY / SoS** comparisons, and style-aware quality guardrails from `raw_telemetry.json` and `repo_manifest.json`.

## Command

```bash
python3 engine/compute_metrics.py \
  --telemetry <output-dir>/data/raw_telemetry.json \
  --manifest <output-dir>/data/repo_manifest.json \
  --out <output-dir>/data/metrics_story.json \
  --methodology <output-dir>/data/methodology.md \
  [--pulse-out <output-dir>/data/crew_pulse.json] \
  [--store-out .pacemaker.json] \
  [--style social|corporate|personal] \
  [--csv-out <output-dir>/exports/kpi_summary.csv] \
  [--journal-out <output-dir>/personal_retrospective.md] \
  --audience executive|technical
```

*(Window flags `--window`, `--year`, `--quarter 2026-Q1` [or `--quarter Q1 --year 2026`], `--since`, `--until`, and `--baseline-since`/`--baseline-until` are passed to Stage 1 `engine/analyze_velocity.py`, which embeds resolved window metadata into `raw_telemetry.json` for `compute_metrics.py`.)*

## Required Analytical Standards

1. **Review Timeline Windows & Prior-Period Deltas (`QoQ / YoY / SoS`)**:
   - Stage 1 (`engine/analyze_velocity.py`) resolves `--window all-time | annual | quarterly | monthly | sprint | custom`, plus `--year <YYYY>`, `--quarter 2026-Q1` (shorthand `--quarter Q1 --year 2026` also accepted), and `--since`/`--until`, writing window bounds into `raw_telemetry.json`.
   - `engine/compute_metrics.py` computes automatic **prior-period comparison deltas** (Quarter-over-Quarter `QoQ`, Year-over-Year `YoY`, Sprint-over-Sprint `SoS`, or equal-length prior window) alongside explicit self-baseline anchoring (`1.0×` pre-AI / earliest baseline).
   - Strictly isolates review-window boundaries and pre/post boundaries — zero cross-window contamination.
2. **`1.0x` Self-Baseline Discipline**:
   - Anchor all velocity multipliers against the developer's own pre-AI / earliest baseline period (`commits / active day` and `strict programming LOC / active day`).
   - Distinguish **AI chatbot adoption** (often ~`0.9×–1.2×` pace when copy-paste loops bottleneck throughput) from **custom workflow / harness / multi-agent orchestration inflections**.
   - Emit honest `inflection.status = "baseline_only"` (`1.0×`) on short histories (`< 10` commits or `< 4` active days) instead of fabricating a step-change multiplier.
3. **Quality, Era Separation & Complexity Vector Alongside Velocity**:
   - Never celebrate commit volume in isolation. Always pair velocity with:
     - **Test-touching commit %**, **median diff size (LOC)**, **doc-touching commit %**, **deletion/refactor ratio**, and **revert rate %**.
   - **Era Separation (`Pure Orchestrator` vs. `Crew + Orchestrator`)**:
     - Isolate non-Crew orchestrator commits (`pure_orchestrator`) from `Crew + Orchestrator` commits (`crew_plus_orchestrator`) in `orchestration_era_split` to prove incremental leverage cleanly.
   - **Complexity Vector (`complexity_vector`)**:
     - **Commit Structural Complexity** (non-merge commits): size buckets (`<20` micro, `20–99` atomic, `100–499` feature/module, `500+` architectural), blast radius (median/mean files per commit & `%` cross-subsystem `>= 2` and `>= 3` distinct dirs), and **Verified Vertical Slices** (`%` modifying BOTH production source AND automated tests together).
     - **Code-Level Structural Complexity** (production source files excluding inline `#[cfg(test)]`): decision/branch density per kLOC, average lines per function, deep-nesting rate (`>= 16` leading spaces), and systems/concurrency/trust-boundary ops density per kLOC.
   - **`[PACEMAKER->NECKBEARD]` Trust-Boundary & Data-Flow Reuse**:
     - When `NeckBeard` is installed (`detectNeckBeard()`), read `.neckbeard.json` and `rustygraphify-out/graph.json` read-only for trust-boundary and data-flow mapping across eras; otherwise rely on built-in standalone trust-boundary proxies.
4. **Time-Window Integrity (Zero Contamination)**:
   - Harness Flywheel ROI (`downstream product commits per 1 harness/tooling commit`) MUST strictly filter both numerator and denominator to the post-inflection window (`date >= inflection_date`).
5. **Adaptive Scope Profiles, Quality Radar & Style Payloads**:
   - Classifies workspace as `single-repo`, `few-repos`, or `multi-repo-portfolio`, switching concurrency headlines to parallel subsystems/week when `active_repos <= 2`.
   - Evaluates all 6 **Crew Quality Radar** signals (`test_coverage_trend`, `diff_bloat_signal`, `vertical_slice_rate`, `revert_rate_signal`, `complexity_health`, `harness_roi_verdict`), emits `[PACEMAKER-PULSE]`, and updates `.pacemaker.json` (`--store-out`).
   - **`corporate` payload**: QoQ/YoY deltas, Complexity & Quality Radar, **Risk & Technical Debt Register** (oversized files, missing CI repos), and `kpi_summary.csv` row data.
   - **`personal` payload**: Chronotype & **sustainability/burnout gauge**, **craft evolution vs. past-self**, **personal bests**, and **private self-coaching tidy list**.
   - **Maestro detection**: Sets empirical Maestro detection flag so downstream renderers surface `Built with Crew · PaceMaker + Maestro` (`https://runmaestro.ai`) only when verified in telemetry.
6. **Signature Executive & Technical Metrics**:
   - **FTE Delivery Throughput Range**: Conservative benchmark of `10–20` IC commits/week (explicitly framed as a delivery cadence proxy, never a headcount replacement claim).
   - **Cognitive Concurrency**: Peak simultaneous active repos/products (or subsystems for `<= 2` repos) per month and day.
   - **Velocity Half-Life**, **Chronotype**, and **10-Chapter Wrapped Payload** (`wrapped.html` slides 1–10).

## Self-Test

```bash
python3 engine/compute_metrics.py --self-test
```
