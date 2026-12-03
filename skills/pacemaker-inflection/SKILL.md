---
name: pacemaker-inflection
description: "1.0x Pre-AI baseline anchoring, statistical era changepoint detection, before-vs-after tool & orchestrator impact on volume/velocity/quality, FTE delivery throughput range, Cognitive Concurrency, Harness Flywheel ROI, and 10-chapter Year-in-Review payload via engine/compute_metrics.py."
---

# PaceMaker Inflection (`/pacemaker-inflection`)

Use this skill to compute statistically honest velocity inflections and quality guardrails from `raw_telemetry.json` and `repo_manifest.json`.

## Command

```bash
python3 engine/compute_metrics.py \
  --telemetry <output-dir>/data/raw_telemetry.json \
  --manifest <output-dir>/data/repo_manifest.json \
  --out <output-dir>/data/metrics_story.json \
  --methodology <output-dir>/data/methodology.md \
  [--pulse-out <output-dir>/data/crew_pulse.json] \
  [--store-out .pacemaker.json] \
  --audience executive
```

## Required Analytical Standards

1. **`1.0x` Self-Baseline Discipline**:
   - Anchor all velocity multipliers against the developer's own pre-AI / earliest baseline period (`commits / active day` and `strict programming LOC / active day`).
   - Distinguish **AI chatbot adoption** (often ~`0.9x–1.2x` pace when copy-paste loops bottleneck throughput) from **custom workflow / harness / multi-agent orchestration inflections**.
2. **Quality, Era Separation & Complexity Vector Alongside Velocity**:
   - Never celebrate commit volume in isolation. Always compute pre-inflection vs. post-inflection:
     - **Test-touching commit %**, **median diff size (LOC)**, **doc-touching commit %**, **deletion/refactor ratio**, and **revert rate %**.
   - **Era Separation (`Pure Orchestrator` vs. `Crew + Orchestrator`)**:
     - Isolate non-Crew orchestrator commits (`pure_orchestrator`) from `Crew + Orchestrator` commits (`crew_plus_orchestrator`) in `orchestration_era_split` to prove incremental leverage cleanly.
   - **Complexity Vector (`complexity_vector`)**:
     - **Commit Structural Complexity** (non-merge commits): size buckets (`<20` micro, `20–99` atomic, `100–499` feature/module, `500+` architectural), blast radius (median/mean files per commit & `%` cross-subsystem `>= 2` and `>= 3` distinct dirs), and **Verified Vertical Slices** (`%` of commits modifying BOTH production source AND automated tests in the same commit).
     - **Code-Level Structural Complexity** (production source files excluding inline `#[cfg(test)]`): decision/branch density per kLOC (McCabe cyclomatic proxy), average lines per function, deep-nesting rate (`>= 16` leading spaces), and systems/concurrency/trust-boundary ops density per kLOC.
   - **Qualitative Code & Architectural Quality Rubric (`quality_rubric`)**:
     - Score Decomposition Granularity, Control-Flow Nesting Discipline, Verified Vertical Slices, Delivery Stability, and Systems/Trust-Boundary Hardness deterministically.
   - **`[PACEMAKER->NECKBEARD]` Trust-Boundary & Data-Flow Reuse**:
     - If `NeckBeard` is installed (`detectNeckBeard()`), invoke `NeckBeard` or read its `.neckbeard.json` ledger / `rustygraphify-out/graph.json` directly (read-only) for deep data-flow and trust-boundary mapping across eras; otherwise rely on PaceMaker's built-in standalone trust-boundary proxies (`shell: false` vs `shell: true`, `unsafe`/`.unwrap()`, CI/contract files).
3. **Time-Window Integrity (Zero Contamination)**:
   - Harness Flywheel ROI (`downstream product commits per 1 harness/tooling commit`) MUST strictly filter both numerator and denominator to the post-inflection window (`date >= inflection_date`), never mixing pre-break baseline months into post-break ROI.
4. **Adaptive Scope Profiles & Crew Quality Radar (`quality_radar` + `crew_pulse`)**:
   - Classifies workspace as `single-repo`, `few-repos`, or `multi-repo-portfolio`, switching concurrency headlines to parallel subsystems/week when `active_repos <= 2`.
   - Sets honest `inflection.status = "baseline_only"` (`1.0x`) on short histories (`< 10` commits or `< 4` active days) instead of fabricating a step-change multiplier.
   - Evaluates 6 delivery-health & regression signals (`test_coverage_trend`, `diff_bloat_signal`, `vertical_slice_rate`, `revert_rate_signal`, `complexity_health`, `harness_roi_verdict`), emits `[PACEMAKER-PULSE]`, and optionally updates `.pacemaker.json` (`--store-out`).
5. **Signature Executive & Technical Metrics**:
   - **FTE Delivery Throughput Range**: Conservative benchmark of `10–20` IC commits/week (explicitly framed as delivery cadence proxy, never a headcount replacement claim).
   - **Cognitive Concurrency**: Peak simultaneous active repos/products in a single month and single day.
   - **Velocity Half-Life**: Share of cumulative output shipped in the most recent 30/45/60 days.
   - **Chronotype**: Active-hour distribution across local author timestamps.
   - **10-Chapter Wrapped Payload**: Structured data for `wrapped.html` slides 1–10.

## Self-Test

```bash
python3 engine/compute_metrics.py --self-test
```
