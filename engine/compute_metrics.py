#!/usr/bin/env python3
"""
PaceMaker — Portable Velocity Inflection, Quality Delta, Style-Aware Metrics & Year-in-Review Engine.

Consumes raw_telemetry.json and repo_manifest.json from engine/analyze_velocity.py (schema 3.0.0),
anchors velocity multipliers to the developer's own 1.0x pre-AI baseline, computes apples-to-apples
period-over-period (QoQ / YoY / MoM / SoS) deltas, builds 3 distinct style payloads
(--style social | corporate | personal), Corporate KPI & Risk/Debt Register + RFC-4180 CSV export,
Personal Sustainability/Burnout Gauge + Craft Evolution + Markdown Reflection Journal, and
canonical metrics_story_sha256.

Usage:
  python3 engine/compute_metrics.py \
    --telemetry <raw_telemetry.json> --manifest <repo_manifest.json> \
    --out <metrics_story.json> [--style social|corporate|personal] \
    [--audience executive|technical] [--methodology <methodology.md>] \
    [--csv-out <kpi_summary.csv>] [--journal-out <personal_retrospective.md>]
  python3 engine/compute_metrics.py --self-test
"""

from __future__ import annotations

import argparse
import collections
import csv
import datetime
import hashlib
import io
import json
import math
import os
import pathlib
import re
import statistics
import sys
import tempfile
from typing import Any

SCHEMA_VERSION = "3.0.0"
OUTPUT_STYLES = ("social", "corporate", "personal")
MAESTRO_URL = "https://runmaestro.ai"
FTE_BENCHMARK_LOW = 10.0   # Conservative IC commits / week (lower bound)
FTE_BENCHMARK_HIGH = 20.0  # Conservative IC commits / week (upper bound)
MIN_INFLECTION_COMMITS = 10
MIN_INFLECTION_ACTIVE_DAYS = 4
TYPED_LANGUAGES = frozenset({
    "Rust",
    "TypeScript",
    "Go",
    "Swift",
    "Kotlin",
    "Java",
    "C/C++",
    "Zig",
    "Solidity",
    "Protobuf",
})


def write_text_atomic(target_path: pathlib.Path, content: str) -> None:
    """Atomically write UTF-8 text while refusing to overwrite symlinks."""
    if target_path.is_symlink():
        raise RuntimeError(f"Refused writing to symlink: {target_path}")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.parent / f".{target_path.name}.{os.getpid()}.tmp"
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, target_path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def compute_percentile(values: list[int | float], pct: float) -> float:
    """Linear-interpolated percentile (0-100) rounded to 1 decimal place."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(float(ordered[0]), 1)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = int(idx)
    hi = min(len(ordered) - 1, lo + 1)
    frac = idx - lo
    return round(float(ordered[lo] + (ordered[hi] - ordered[lo]) * frac), 1)


def safe_ratio(current: float, prior: float) -> float | None:
    if prior <= 0:
        return None
    return round(float(current) / float(prior), 2)


def safe_delta_pct(current: float, prior: float) -> float | None:
    if prior <= 0:
        return None
    return round(((float(current) - float(prior)) / float(prior)) * 100.0, 1)


def fmt_signed_pct(val: float | None) -> str:
    if val is None:
        return "N/A"
    return f"{val:+.1f}%"


def fmt_signed_pts(val: float | None, decimals: int = 1) -> str:
    if val is None:
        return "N/A"
    return f"{val:+.{decimals}f} pts"


def fmt_ratio(val: float | None) -> str:
    if val is None:
        return "N/A"
    return f"{val:.2f}x"


def canonical_sha256(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def fmt_int(n: float | int) -> str:
    return f"{int(round(n)):,}"


def fmt_compact(n: float | int) -> str:
    val = float(n)
    abs_v = abs(val)
    sign = "-" if val < 0 else ""
    if abs_v >= 1_000_000:
        return f"{sign}{abs_v / 1_000_000:.2f}M"
    if abs_v >= 1_000:
        return f"{sign}{abs_v / 1_000:.1f}k"
    return f"{sign}{int(round(abs_v))}"


def compute_longest_streak(dates: list[str]) -> dict[str, Any]:
    if not dates:
        return {"days": 0, "start": None, "end": None}
    uniq = sorted({datetime.date.fromisoformat(d) for d in dates})
    best_len = 1
    best_start = uniq[0]
    best_end = uniq[0]
    cur_len = 1
    cur_start = uniq[0]
    for i in range(1, len(uniq)):
        if (uniq[i] - uniq[i - 1]).days == 1:
            cur_len += 1
            if cur_len > best_len:
                best_len = cur_len
                best_start = cur_start
                best_end = uniq[i]
        else:
            cur_len = 1
            cur_start = uniq[i]
    return {
        "days": best_len,
        "start": best_start.isoformat(),
        "end": best_end.isoformat(),
    }


def detect_inflection_changepoint(daily_series: list[dict[str, Any]], commit_events: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Statistically detect the strongest sustained velocity step-change (changepoint) in commits/active-day.
    Returns an honest 'baseline_only' status (multiplier=1.0) whenever history is too short
    (<10 commits or <4 active days) instead of inventing a fake step-change multiplier.
    """
    n = len(daily_series)
    total_commits = len(commit_events)
    if n == 0 or total_commits == 0:
        return {
            "status": "baseline_only",
            "date": None,
            "method": "empty_series",
            "pre_active_days": 0,
            "post_active_days": 0,
            "pre_rate": 0.0,
            "post_rate": 0.0,
            "multiplier": 1.0,
        }
    if total_commits < MIN_INFLECTION_COMMITS or n < MIN_INFLECTION_ACTIVE_DAYS:
        overall_rate = round(sum(d["commits"] for d in daily_series) / max(1, n), 2)
        return {
            "status": "baseline_only",
            "date": None,
            "method": "baseline_only_short_history",
            "pre_active_days": n,
            "post_active_days": 0,
            "pre_rate": overall_rate,
            "post_rate": overall_rate,
            "multiplier": 1.0,
        }

    # Check if there is a clear first orchestration commit date
    orch_dates = sorted({e["date"] for e in commit_events if e.get("orch")})
    first_orch_date = orch_dates[0] if orch_dates else None

    values = [float(d["commits"]) for d in daily_series]
    prefix_sum = [0.0]
    prefix_sq = [0.0]
    for v in values:
        prefix_sum.append(prefix_sum[-1] + v)
        prefix_sq.append(prefix_sq[-1] + v * v)

    min_seg = max(2, min(10, n // 5))
    best_idx = min_seg
    best_score = -1.0

    total_mean = prefix_sum[n] / n
    total_sse = prefix_sq[n] - n * total_mean * total_mean

    for idx in range(min_seg, n - min_seg + 1):
        n1 = idx
        n2 = n - idx
        s1 = prefix_sum[idx]
        s2 = prefix_sum[n] - s1
        m1 = s1 / n1
        m2 = s2 / n2
        if m2 <= m1:
            continue
        sse1 = max(0.0, prefix_sq[idx] - n1 * m1 * m1)
        sse2 = max(0.0, (prefix_sq[n] - prefix_sq[idx]) - n2 * m2 * m2)
        sse_gain = max(0.0, total_sse - (sse1 + sse2))
        ratio = m2 / max(0.25, m1)
        score = sse_gain * math.log1p(ratio)
        if first_orch_date and daily_series[idx]["date"] == first_orch_date:
            score *= 1.15
        if score > best_score:
            best_score = score
            best_idx = idx

    # Fallback if monotonic decreasing / flat
    if best_score <= 0:
        best_idx = n // 2

    pre = daily_series[:best_idx]
    post = daily_series[best_idx:]
    pre_rate = sum(d["commits"] for d in pre) / max(1, len(pre))
    post_rate = sum(d["commits"] for d in post) / max(1, len(post))
    mult = round(post_rate / pre_rate, 2) if pre_rate > 0 else 1.0
    status = "inflection_detected" if (best_score > 0 and mult >= 1.15) else "steady_cadence"

    return {
        "status": status,
        "date": post[0]["date"],
        "method": "two_segment_sse_changepoint",
        "first_orchestration_date": first_orch_date,
        "pre_active_days": len(pre),
        "post_active_days": len(post),
        "pre_rate": round(pre_rate, 2),
        "post_rate": round(post_rate, 2),
        "multiplier": mult,
    }


def summarize_commit_complexity(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute Commit Structural Complexity on non-merge commits."""
    non_merge = [e for e in events if not e.get("is_merge")]
    n = len(non_merge)
    if n == 0:
        return {
            "non_merge_commits": 0,
            "size_buckets": {"micro_lt20": 0, "atomic_20_99": 0, "feature_100_499": 0, "architectural_500_plus": 0},
            "size_buckets_pct": {"micro_lt20": 0.0, "atomic_20_99": 0.0, "feature_100_499": 0.0, "architectural_500_plus": 0.0},
            "median_files_per_commit": 0.0,
            "mean_files_per_commit": 0.0,
            "cross_subsystem_2plus_pct": 0.0,
            "cross_subsystem_3plus_pct": 0.0,
            "vertical_slice_pct": 0.0,
        }

    b_micro = b_atomic = b_feature = b_arch = 0
    files_list: list[int] = []
    cross2 = 0
    cross3 = 0
    vslices = 0

    for e in non_merge:
        diff = int(e.get("prog_ins", 0)) + int(e.get("prog_del", 0))
        if diff < 20:
            b_micro += 1
        elif diff < 100:
            b_atomic += 1
        elif diff < 500:
            b_feature += 1
        else:
            b_arch += 1
        files_list.append(int(e.get("files_touched", 1)))
        ddirs = int(e.get("distinct_dirs", 1))
        if ddirs >= 2:
            cross2 += 1
        if ddirs >= 3:
            cross3 += 1
        if e.get("is_vertical_slice"):
            vslices += 1

    return {
        "non_merge_commits": n,
        "size_buckets": {
            "micro_lt20": b_micro,
            "atomic_20_99": b_atomic,
            "feature_100_499": b_feature,
            "architectural_500_plus": b_arch,
        },
        "size_buckets_pct": {
            "micro_lt20": round(100.0 * b_micro / n, 1),
            "atomic_20_99": round(100.0 * b_atomic / n, 1),
            "feature_100_499": round(100.0 * b_feature / n, 1),
            "architectural_500_plus": round(100.0 * b_arch / n, 1),
        },
        "median_files_per_commit": round(statistics.median(files_list), 1),
        "mean_files_per_commit": round(sum(files_list) / n, 2),
        "cross_subsystem_2plus_pct": round(100.0 * cross2 / n, 1),
        "cross_subsystem_3plus_pct": round(100.0 * cross3 / n, 1),
        "vertical_slice_pct": round(100.0 * vslices / n, 1),
    }


def build_quality_rubric(
    post_summary: dict[str, Any],
    commit_cx: dict[str, Any],
    code_cx: dict[str, Any],
) -> dict[str, Any]:
    """Qualitative Code & Architectural Quality Rubric grounded in deterministic telemetry."""
    avg_fn = float(code_cx.get("avg_lines_per_function", 0.0))
    deep_nest = float(code_cx.get("deep_nesting_rate_pct", 0.0))
    sys_ops = float(code_cx.get("systems_ops_per_kloc", 0.0))
    vslice = float(commit_cx.get("vertical_slice_pct", 0.0))
    tests = float(post_summary.get("test_touching_pct", 0.0))
    reverts = float(post_summary.get("revert_rate_pct", 0.0))

    return {
        "dimensions": [
            {
                "id": "decomposition_granularity",
                "label": "Decomposition Granularity",
                "metric": f"{avg_fn:.1f} avg lines/function",
                "tier": "Strong" if 0 < avg_fn <= 45 else ("Watch" if avg_fn <= 80 else "Audit"),
            },
            {
                "id": "nesting_discipline",
                "label": "Control-Flow Nesting Discipline",
                "metric": f"{deep_nest:.2f}% deep-nested (>=16sp)",
                "tier": "Strong" if deep_nest <= 5.0 else ("Watch" if deep_nest <= 12.0 else "Audit"),
            },
            {
                "id": "vertical_slice_rigor",
                "label": "Verified Vertical Slices",
                "metric": f"{vslice:.1f}% source+test atomic commits ({tests:.1f}% test-touching)",
                "tier": "Strong" if vslice >= 15.0 or tests >= 25.0 else ("Watch" if tests >= 10.0 else "Audit"),
            },
            {
                "id": "stability_guardrail",
                "label": "Delivery Stability (Revert Rate)",
                "metric": f"{reverts:.2f}% revert rate",
                "tier": "Strong" if reverts <= 2.0 else ("Watch" if reverts <= 5.0 else "Audit"),
            },
            {
                "id": "systems_boundary_hardness",
                "label": "Systems / Trust-Boundary Ops",
                "metric": f"{sys_ops:.1f} ops/kLOC",
                "tier": "High-Systems" if sys_ops >= 8.0 else "Standard",
            },
        ]
    }


def build_quality_radar(
    pre_summary: dict[str, Any],
    post_summary: dict[str, Any],
    active_commit_cx: dict[str, Any],
    live_code_cx: dict[str, Any],
    inflection_status: str,
    headline_multiplier: float,
) -> dict[str, Any]:
    """
    Crew Ecosystem Delivery Health & Quality-Regression Radar.
    Catches test-rate drops, Era-2 AI-chat diff bloat, vertical-slice gaps, revert spikes,
    deep-nesting / function-size decomposition drift, and empirical tool/harness ROI tradeoffs.
    """
    is_baseline_only = inflection_status == "baseline_only"
    alerts: list[str] = []

    # 1. Test Coverage Trend
    base_tests = float(pre_summary.get("test_touching_pct", 0.0))
    cur_tests = float(post_summary.get("test_touching_pct", 0.0))
    test_delta = 0.0 if is_baseline_only else round(cur_tests - base_tests, 2)
    cur_commits = int(post_summary.get("commits", 0))
    if not is_baseline_only and test_delta < -5.0:
        test_status = "alert"
        test_msg = f"Regression alert: test-touching commits dropped {abs(test_delta):.1f} pp ({base_tests:.1f}% -> {cur_tests:.1f}%)."
        alerts.append(test_msg)
    elif not is_baseline_only and test_delta > 5.0:
        test_status = "up"
        test_msg = f"Improving: test-touching commits rose +{test_delta:.1f} pp ({base_tests:.1f}% -> {cur_tests:.1f}%)."
    elif cur_tests >= 20.0:
        test_status = "steady"
        test_msg = f"Steady verification rigor: {cur_tests:.1f}% of commits touch tests."
    elif cur_commits >= 5 and cur_tests == 0.0:
        test_status = "watch"
        test_msg = "Zero test-touching commits observed in current window — add automated verification tests."
    else:
        test_status = "steady" if cur_commits < 5 else "watch"
        test_msg = f"Baseline test-touching rate at {cur_tests:.1f}%."

    # 2. Diff Bloat Signal (catches Era 2 AI-chat mega-diff bloat!)
    med_diff = float(post_summary.get("median_diff_lines", 0.0))
    mega_pct = float(active_commit_cx.get("size_buckets_pct", {}).get("architectural_500_plus", 0.0))
    if med_diff > 300.0 or mega_pct > 35.0:
        bloat_status = "alert"
        bloat_msg = (
            f"Diff bloat alert: median diff {med_diff:.0f} LOC, mega-commits (500+ LOC) at {mega_pct:.1f}% "
            f"(thresholds: >300 LOC or >35%)."
        )
        alerts.append(bloat_msg)
    elif med_diff > 150.0 or mega_pct > 20.0:
        bloat_status = "watch"
        bloat_msg = f"Watch diff size: median {med_diff:.0f} LOC, {mega_pct:.1f}% commits >= 500 LOC."
    else:
        bloat_status = "healthy"
        bloat_msg = f"Clean atomic sizing: median diff {med_diff:.0f} LOC ({mega_pct:.1f}% >= 500 LOC)."

    # 3. Vertical Slice Rate (prod source + automated tests shipped together)
    vslice_pct = float(active_commit_cx.get("vertical_slice_pct", 0.0))
    nm_commits = int(active_commit_cx.get("non_merge_commits", 0))
    if vslice_pct >= 15.0:
        vslice_status = "healthy"
        vslice_msg = f"Strong vertical slicing: {vslice_pct:.1f}% of non-merge commits ship source + tests together."
    elif vslice_pct >= 5.0 or nm_commits < 10:
        vslice_status = "watch"
        vslice_msg = f"{vslice_pct:.1f}% vertical-slice rate (target >= 15% source + tests per commit)."
    else:
        vslice_status = "alert"
        vslice_msg = f"Low vertical-slice rigor: only {vslice_pct:.1f}% of commits pair production code with tests."
        alerts.append(vslice_msg)

    # 4. Revert Rate Signal
    revert_pct = float(post_summary.get("revert_rate_pct", 0.0))
    if revert_pct > 1.0:
        revert_status = "alert"
        revert_msg = f"Revert spike alert: {revert_pct:.2f}% revert rate exceeds 1.0% guardrail."
        alerts.append(revert_msg)
    else:
        revert_status = "healthy"
        revert_msg = f"Stable delivery: {revert_pct:.2f}% revert rate (<= 1.0% guardrail)."

    # 5. Complexity Health (deep-nesting >= 20% or avg function size > 50 LOC)
    deep_nest = float(live_code_cx.get("deep_nesting_rate_pct", 0.0))
    avg_fn = float(live_code_cx.get("avg_lines_per_function", 0.0))
    dec_density = float(live_code_cx.get("decision_density_per_kloc", 0.0))
    decomp_flagged = deep_nest >= 20.0 or avg_fn > 50.0
    if decomp_flagged:
        cx_status = "alert"
        cx_msg = (
            f"Decomposition target alert: deep-nesting {deep_nest:.1f}% (threshold >=20%) / "
            f"avg function {avg_fn:.1f} LOC (threshold >50 LOC)."
        )
        alerts.append(cx_msg)
    elif deep_nest >= 10.0 or avg_fn > 40.0:
        cx_status = "watch"
        cx_msg = f"Watch structural complexity: deep-nesting {deep_nest:.1f}%, avg function {avg_fn:.1f} LOC."
    else:
        cx_status = "healthy"
        cx_msg = f"Healthy modularity: deep-nesting {deep_nest:.1f}%, avg function {avg_fn:.1f} LOC ({dec_density:.1f} branches/kLOC)."

    # 6. Empirical Harness / Tool ROI Verdict
    quality_regressed = (
        test_status == "alert"
        or bloat_status == "alert"
        or revert_status == "alert"
        or cx_status == "alert"
    )
    if is_baseline_only:
        roi_status = "baseline_only"
        roi_msg = "Baseline profile established (<10 commits or <4 active days); collect more history to measure tool/harness ROI."
    elif headline_multiplier >= 1.25:
        if not quality_regressed:
            roi_status = "positive_both"
            roi_msg = f"Positive ROI on BOTH velocity ({headline_multiplier:.1f}x) and quality guardrails."
        else:
            roi_status = "speed_at_quality_cost"
            roi_msg = f"Velocity rose ({headline_multiplier:.1f}x), but quality regression alerts fired — tighten Crew gates."
            alerts.append(roi_msg)
    else:
        roi_status = "neutral" if not quality_regressed else "speed_at_quality_cost"
        roi_msg = (
            f"Steady cadence ({headline_multiplier:.1f}x) with intact quality guardrails."
            if not quality_regressed
            else f"Cadence ({headline_multiplier:.1f}x) accompanied by quality alerts — prioritize cleanup."
        )

    signals = {
        "test_coverage_trend": {
            "label": "Test Coverage Trend",
            "status": test_status,
            "current_pct": cur_tests,
            "baseline_pct": base_tests,
            "delta_pp": test_delta,
            "summary": test_msg,
        },
        "diff_bloat_signal": {
            "label": "Diff Discipline & Bloat",
            "status": bloat_status,
            "median_diff_lines": med_diff,
            "mega_commit_500_plus_pct": mega_pct,
            "summary": bloat_msg,
        },
        "vertical_slice_rate": {
            "label": "Vertical Slice Rate",
            "status": vslice_status,
            "pct": vslice_pct,
            "summary": vslice_msg,
        },
        "revert_rate_signal": {
            "label": "Revert Rate Stability",
            "status": revert_status,
            "revert_rate_pct": revert_pct,
            "summary": revert_msg,
        },
        "complexity_health": {
            "label": "Code Complexity & Decomposition",
            "status": cx_status,
            "deep_nesting_rate_pct": deep_nest,
            "avg_lines_per_function": avg_fn,
            "decision_density_per_kloc": dec_density,
            "decomposition_targets_flagged": decomp_flagged,
            "summary": cx_msg,
        },
        "harness_roi_verdict": {
            "label": "Tool & Harness ROI Verdict",
            "status": roi_status,
            "velocity_multiplier": headline_multiplier,
            "quality_preserved": not quality_regressed,
            "summary": roi_msg,
        },
    }

    any_alert = len(alerts) > 0 or any(s["status"] in ("alert", "speed_at_quality_cost") for s in signals.values())
    any_watch = any(s["status"] == "watch" for s in signals.values())
    overall_status = "ALERT" if any_alert else ("WATCH" if any_watch else "HEALTHY")

    return {
        "overall_status": overall_status,
        "alerts_count": len(alerts),
        "alerts": alerts,
        "signals": signals,
    }


def build_crew_pulse(
    story_meta: dict[str, Any],
    l3: dict[str, Any],
    inflection: dict[str, Any],
    post_summary: dict[str, Any],
    concurrency: dict[str, Any],
    quality_radar: dict[str, Any],
) -> dict[str, Any]:
    """Build wire-ready [PACEMAKER-PULSE] & [PACEMAKER-AUDIT] summaries and Crew persona handoffs."""
    signals = quality_radar["signals"]
    handoffs: list[dict[str, str]] = []

    if signals["complexity_health"]["status"] == "alert":
        handoffs.append({
            "persona": "NeckBeard",
            "envelope": "[PACEMAKER->NECKBEARD]",
            "reason": signals["complexity_health"]["summary"],
        })
    if signals["test_coverage_trend"]["status"] == "alert" or signals["vertical_slice_rate"]["status"] == "alert":
        handoffs.append({
            "persona": "MeasureUp",
            "envelope": "[PACEMAKER->MEASUREUP]",
            "reason": signals["test_coverage_trend"]["summary"],
        })
    if signals["revert_rate_signal"]["status"] == "alert":
        handoffs.append({
            "persona": "EdgeLord",
            "envelope": "[PACEMAKER->EDGELORD]",
            "reason": signals["revert_rate_signal"]["summary"],
        })
    if signals["diff_bloat_signal"]["status"] == "alert":
        handoffs.append({
            "persona": "PropellerHead",
            "envelope": "[PACEMAKER->PROPELLERHEAD]",
            "reason": signals["diff_bloat_signal"]["summary"],
        })
    handoffs.append({
        "persona": "HeadHoncho",
        "envelope": "[PACEMAKER->HEADHONCHO]",
        "reason": f"Delivery health={quality_radar['overall_status']} ({story_meta['scope_profile']}, {l3.get('commits', 0)} commits, ROI={signals['harness_roi_verdict']['status']}).",
    })

    pace_str = (
        f"{post_summary.get('commits_per_active_day', 0.0):.1f}/day(baseline_only)"
        if inflection.get("status") == "baseline_only"
        else f"{inflection.get('headline_multiplier', 1.0):.1f}x"
    )
    conc_str = (
        f"{concurrency.get('peak_active_subsystems_week', 0)}subsystems/wk"
        if concurrency.get("primary_mode") == "subsystems"
        else f"{concurrency.get('peak_active_repos_month', 0)}repos/mo"
    )
    pulse_envelope = (
        f"[PACEMAKER-PULSE status={quality_radar['overall_status']} scope={story_meta['scope_profile']} "
        f"commits={l3.get('commits', 0)} pace={pace_str} concurrency={conc_str} "
        f"tests={post_summary.get('test_touching_pct', 0.0):.1f}% "
        f"median_diff={post_summary.get('median_diff_lines', 0.0):.0f}LOC "
        f"vslice={signals['vertical_slice_rate']['pct']:.1f}% "
        f"reverts={post_summary.get('revert_rate_pct', 0.0):.2f}% "
        f"roi={signals['harness_roi_verdict']['status']} alerts={quality_radar['alerts_count']}]"
    )
    audit_envelope = (
        f"[PACEMAKER-AUDIT gate=PASS scope={story_meta['scope_profile']} "
        f"audience={story_meta.get('audience', 'executive')} "
        f"privacy={story_meta.get('privacy_policy', {}).get('mode', 'auto')} "
        f"health={quality_radar['overall_status']} "
        f"telemetry_sha256={str(story_meta.get('source_telemetry_sha256', ''))[:12]}]"
    )

    return {
        "envelope": pulse_envelope,
        "audit_envelope": audit_envelope,
        "overall_status": quality_radar["overall_status"],
        "scope_profile": story_meta["scope_profile"],
        "alerts_count": quality_radar["alerts_count"],
        "alerts": quality_radar["alerts"],
        "recommended_handoffs": handoffs,
    }


def write_pacemaker_store(store_path: pathlib.Path, story: dict[str, Any]) -> dict[str, Any]:
    """Atomically update PaceMaker's Single-Owner Store (.pacemaker.json) without touching sibling Crew stores."""
    if store_path.is_symlink():
        raise RuntimeError(f"Refused writing to symlink store: {store_path}")

    existing: dict[str, Any] = {
        "schemaVersion": 2,
        "persona": "carl",
        "audience": story.get("meta", {}).get("audience", "executive"),
        "privacyMode": story.get("meta", {}).get("privacy_policy", {}).get("mode", "auto"),
        "audits": [],
    }
    if store_path.is_file():
        try:
            loaded = json.loads(store_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing.update(loaded)
        except Exception:
            pass

    meta = story.get("meta", {})
    l3 = story.get("layers", {}).get("solo_and_agent_deduped", {})
    radar = story.get("quality_radar", {})
    pulse = story.get("crew_pulse", {})
    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    audit_entry = {
        "timestamp": now_iso,
        "schemaVersion": SCHEMA_VERSION,
        "style": meta.get("style", "social"),
        "windowPreset": meta.get("window_preset", "all-time"),
        "windowLabel": meta.get("window_label", "All-Time"),
        "maestroDetected": bool(meta.get("maestro_detected", False)),
        "scopeProfile": meta.get("scope_profile"),
        "commits": l3.get("commits", 0),
        "activeRepos": l3.get("active_repos_count", 0),
        "activeSubsystems": l3.get("active_subsystems_count", 0),
        "inflectionStatus": story.get("inflection", {}).get("status"),
        "headlineMultiplier": story.get("inflection", {}).get("headline_multiplier", 1.0),
        "healthStatus": radar.get("overall_status", "HEALTHY"),
        "alertsCount": radar.get("alerts_count", 0),
        "telemetrySha256": meta.get("source_telemetry_sha256", ""),
        "metricsSha256": meta.get("metrics_story_sha256", ""),
    }

    audits = list(existing.get("audits") or [])
    audits.append(audit_entry)
    audits = audits[-25:]

    updated = {
        **existing,
        "schemaVersion": 3,
        "updatedAt": now_iso,
        "style": meta.get("style", "social"),
        "windowPreset": meta.get("window_preset", "all-time"),
        "windowLabel": meta.get("window_label", "All-Time"),
        "maestroDetected": bool(meta.get("maestro_detected", False)),
        "scopeProfile": meta.get("scope_profile"),
        "latestPulse": {
            "timestamp": now_iso,
            "envelope": pulse.get("envelope", ""),
            "auditEnvelope": pulse.get("audit_envelope", ""),
            "overallStatus": radar.get("overall_status", "HEALTHY"),
            "alertsCount": radar.get("alerts_count", 0),
            "alerts": radar.get("alerts", []),
            "roiVerdict": radar.get("signals", {}).get("harness_roi_verdict", {}).get("status", "baseline_only"),
            "recommendedHandoffs": pulse.get("recommended_handoffs", []),
        },
        "qualityRadar": radar,
        "audits": audits,
    }

    write_text_atomic(store_path, json.dumps(updated, indent=2, ensure_ascii=False) + "\n")
    return updated


def summarize_window_quality(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute volume, velocity, and quality metrics cleanly for any isolated event window."""
    commits = len(events)
    if commits == 0:
        return {
            "commits": 0,
            "active_days": 0,
            "commits_per_active_day": 0.0,
            "programming_code_insertions": 0,
            "programming_code_deletions": 0,
            "prog_loc_per_active_day": 0.0,
            "test_touching_pct": 0.0,
            "doc_touching_pct": 0.0,
            "median_diff_lines": 0.0,
            "deletion_refactor_ratio": 0.0,
            "revert_rate_pct": 0.0,
            "ai_co_authored_pct": 0.0,
            "orchestration_pct": 0.0,
        }

    days = {e["date"] for e in events}
    ad = max(1, len(days))
    prog_ins = sum(int(e.get("prog_ins", 0)) for e in events)
    prog_del = sum(int(e.get("prog_del", 0)) for e in events)
    diffs = [int(e.get("prog_ins", 0)) + int(e.get("prog_del", 0)) for e in events]
    tests = sum(1 for e in events if e.get("touches_test"))
    docs = sum(1 for e in events if e.get("touches_doc"))
    reverts = sum(1 for e in events if e.get("is_revert"))
    ai_c = sum(1 for e in events if e.get("has_ai"))
    orch_c = sum(1 for e in events if e.get("orch"))

    return {
        "commits": commits,
        "active_days": len(days),
        "commits_per_active_day": round(commits / ad, 2),
        "programming_code_insertions": prog_ins,
        "programming_code_deletions": prog_del,
        "prog_loc_per_active_day": round(prog_ins / ad, 1),
        "test_touching_pct": round(100.0 * tests / commits, 2),
        "doc_touching_pct": round(100.0 * docs / commits, 2),
        "median_diff_lines": round(statistics.median(diffs), 1) if diffs else 0.0,
        "deletion_refactor_ratio": round(prog_del / prog_ins, 3) if prog_ins > 0 else 0.0,
        "revert_rate_pct": round(100.0 * reverts / commits, 2),
        "ai_co_authored_pct": round(100.0 * ai_c / commits, 2),
        "orchestration_pct": round(100.0 * orch_c / commits, 2),
    }


def build_eras(
    events: list[dict[str, Any]],
    inflection_date: str | None,
    baseline_rate: float,
) -> list[dict[str, Any]]:
    """Segment the commit history into interpretable, non-overlapping eras anchored to 1.0x baseline."""
    if not events:
        return []

    first_ai_dates = [e["date"] for e in events if e.get("has_ai")]
    first_ai_date = min(first_ai_dates) if first_ai_dates else None

    if not inflection_date:
        w = summarize_window_quality(events)
        return [{
            "id": "era_1_baseline",
            "name": "Baseline Engineering",
            "start": events[0]["date"],
            "end": events[-1]["date"],
            "multiplier_vs_baseline": 1.0,
            **w,
        }]

    pre_events = [e for e in events if e["date"] < inflection_date]
    post_events = [e for e in events if e["date"] >= inflection_date]

    eras: list[dict[str, Any]] = []

    # Split pre-inflection into Pure Pre-AI Baseline vs Early AI Chatbots if AI started before inflection
    if first_ai_date and pre_events and first_ai_date > pre_events[0]["date"] and first_ai_date < inflection_date:
        e1 = [e for e in pre_events if e["date"] < first_ai_date]
        e2 = [e for e in pre_events if e["date"] >= first_ai_date]
        if e1:
            w1 = summarize_window_quality(e1)
            base = w1["commits_per_active_day"] or baseline_rate or 1.0
            eras.append({
                "id": "era_1_baseline",
                "name": "Pre-AI Baseline",
                "start": e1[0]["date"],
                "end": e1[-1]["date"],
                "multiplier_vs_baseline": 1.0,
                **w1,
            })
            baseline_rate = base
        if e2:
            w2 = summarize_window_quality(e2)
            eras.append({
                "id": "era_2_early_ai",
                "name": "Early AI Assistance",
                "start": e2[0]["date"],
                "end": e2[-1]["date"],
                "multiplier_vs_baseline": round(w2["commits_per_active_day"] / max(0.1, baseline_rate), 2),
                **w2,
            })
    elif pre_events:
        w1 = summarize_window_quality(pre_events)
        baseline_rate = w1["commits_per_active_day"] or baseline_rate or 1.0
        eras.append({
            "id": "era_1_baseline",
            "name": "Pre-Inflection Baseline",
            "start": pre_events[0]["date"],
            "end": pre_events[-1]["date"],
            "multiplier_vs_baseline": 1.0,
            **w1,
        })

    # Split post-inflection into Breakout vs Peak Orchestration if enough post days exist
    post_days = sorted({e["date"] for e in post_events})
    if len(post_days) >= 6:
        split_d = post_days[len(post_days) // 2]
        e3 = [e for e in post_events if e["date"] < split_d]
        e4 = [e for e in post_events if e["date"] >= split_d]
        if e3:
            w3 = summarize_window_quality(e3)
            eras.append({
                "id": "era_3_harness_inflection",
                "name": "Workflow & Harness Inflection",
                "start": e3[0]["date"],
                "end": e3[-1]["date"],
                "multiplier_vs_baseline": round(w3["commits_per_active_day"] / max(0.1, baseline_rate), 2),
                **w3,
            })
        if e4:
            w4 = summarize_window_quality(e4)
            eras.append({
                "id": "era_4_peak_orchestration",
                "name": "Scaled Parallel Orchestration",
                "start": e4[0]["date"],
                "end": e4[-1]["date"],
                "multiplier_vs_baseline": round(w4["commits_per_active_day"] / max(0.1, baseline_rate), 2),
                **w4,
            })
    elif post_events:
        w3 = summarize_window_quality(post_events)
        eras.append({
            "id": "era_3_harness_inflection",
            "name": "Post-Inflection Delivery",
            "start": post_events[0]["date"],
            "end": post_events[-1]["date"],
            "multiplier_vs_baseline": round(w3["commits_per_active_day"] / max(0.1, baseline_rate), 2),
            **w3,
        })

    return eras


def compute_chronotype_summary(chronotype: dict[str, Any]) -> dict[str, Any]:
    by_hour = chronotype.get("by_hour", [])
    by_weekday = chronotype.get("by_weekday", [])
    total = sum(h["commits"] for h in by_hour) or 1
    peak_hour_row = max(by_hour, key=lambda h: h["commits"]) if by_hour else {"hour": 14, "commits": 0}
    peak_day_row = max(by_weekday, key=lambda d: d["commits"]) if by_weekday else {"weekday": "Wed", "commits": 0}

    night = sum(h["commits"] for h in by_hour if h["hour"] >= 21 or h["hour"] < 5)
    morning = sum(h["commits"] for h in by_hour if 5 <= h["hour"] < 12)
    afternoon = sum(h["commits"] for h in by_hour if 12 <= h["hour"] < 17)
    evening = sum(h["commits"] for h in by_hour if 17 <= h["hour"] < 21)

    buckets = [
        ("Late-Night Architect", night),
        ("Morning Deep-Work Builder", morning),
        ("Afternoon Systems Sprinter", afternoon),
        ("Evening Finisher", evening),
    ]
    label = max(buckets, key=lambda kv: kv[1])[0]

    return {
        "label": label,
        "peak_hour": peak_hour_row["hour"],
        "peak_hour_commits": peak_hour_row["commits"],
        "peak_weekday": peak_day_row["weekday"],
        "peak_weekday_commits": peak_day_row["commits"],
        "morning_pct": round(100.0 * morning / total, 1),
        "afternoon_pct": round(100.0 * afternoon / total, 1),
        "evening_pct": round(100.0 * evening / total, 1),
        "night_pct": round(100.0 * night / total, 1),
        "by_hour": by_hour,
        "by_weekday": by_weekday,
    }


def format_window_label(
    window_config: dict[str, Any],
    date_start: str | None,
    date_end: str | None,
) -> str:
    """Produce a human-readable review window title (e.g., 'Q4 2026', '2026 Annual Review', 'Last 30 Days', 'All-Time')."""
    preset = str(window_config.get("preset") or "all-time").strip().lower()
    since = window_config.get("since") or date_start
    until = window_config.get("until") or date_end
    cal_days = int(window_config.get("calendar_days") or 0)

    if preset == "all-time":
        return "All-Time"

    if preset == "quarterly":
        if since and until and len(since) == 10 and len(until) == 10:
            yr = since[:4]
            if until[:4] == yr:
                q_bounds = {
                    (f"{yr}-01-01", f"{yr}-03-31"): f"Q1 {yr}",
                    (f"{yr}-04-01", f"{yr}-06-30"): f"Q2 {yr}",
                    (f"{yr}-07-01", f"{yr}-09-30"): f"Q3 {yr}",
                    (f"{yr}-10-01", f"{yr}-12-31"): f"Q4 {yr}",
                }
                if (since, until) in q_bounds:
                    return q_bounds[(since, until)]
        return f"Last {cal_days} Days" if cal_days > 0 else "Quarterly Review"

    if preset == "annual":
        if since and until and len(since) == 10 and len(until) == 10:
            yr = since[:4]
            if since == f"{yr}-01-01" and until == f"{yr}-12-31":
                return f"{yr} Annual Review"
        return "Trailing 12 Months"

    if preset == "monthly":
        if cal_days == 30:
            return "Last 30 Days"
        if cal_days > 0:
            return f"Last {cal_days} Days"
        return "Monthly Review"

    if preset == "sprint":
        if cal_days == 14:
            return "Last 14-Day Sprint"
        if cal_days > 0:
            return f"Last {cal_days}-Day Sprint"
        return "Sprint Review"

    if since and until:
        return f"{since} to {until}"
    return "Custom Window"


def resolve_period_label(window_config: dict[str, Any]) -> str:
    """Map window preset & comparison mode to standard period-over-period notation (QoQ, YoY, MoM, SoS)."""
    comparison_mode = str(window_config.get("comparison_mode") or "intra_window_era")
    preset = str(window_config.get("preset") or "all-time").strip().lower()
    if comparison_mode == "explicit_baseline":
        return "vs. Baseline"
    mapping = {
        "quarterly": "QoQ",
        "annual": "YoY",
        "monthly": "MoM",
        "sprint": "SoS",
    }
    return mapping.get(preset, "vs. Prior Window")


def build_period_comparison(
    window_config: dict[str, Any],
    comparison_summary: dict[str, Any],
    l3: dict[str, Any],
    overall_summary: dict[str, Any],
    overall_commit_cx: dict[str, Any],
    overall_p90_diff: float,
    total_active_subsystems: int,
    use_subsystems_concurrency: bool,
    is_baseline_only: bool,
) -> dict[str, Any]:
    """Compute apples-to-apples denominator-honest period-over-period deltas with zero division-by-zero."""
    comparison_mode = str(window_config.get("comparison_mode") or "intra_window_era")
    period_label = resolve_period_label(window_config)

    cur_commits = int(l3.get("commits", 0))
    cur_active_days = int(l3.get("active_days", 0))
    cur_cal_days = max(0, int(window_config.get("calendar_days") or l3.get("calendar_days") or 0))
    cur_cal_weeks = (cur_cal_days / 7.0) if cur_cal_days > 0 else 0.0
    cur_cpad = round(cur_commits / cur_active_days, 2) if cur_active_days > 0 else 0.0
    cur_cpcw = round(cur_commits / cur_cal_weeks, 2) if cur_cal_weeks > 0 else 0.0
    cur_prog_ins = int(l3.get("programming_code_insertions", 0))
    cur_test_pct = round(float(l3.get("test_touching_pct", overall_summary.get("test_touching_pct", 0.0))), 2)
    cur_vslice_pct = round(float(overall_commit_cx.get("vertical_slice_pct", 0.0)), 2)
    cur_med_diff = round(float(l3.get("median_diff_lines", overall_summary.get("median_diff_lines", 0.0))), 1)
    cur_p90_diff = round(float(l3.get("p90_diff_lines", overall_p90_diff)), 1)
    cur_revert_pct = round(float(l3.get("revert_rate_pct", overall_summary.get("revert_rate_pct", 0.0))), 2)
    cur_repos = int(l3.get("active_repos_count", 0))
    cur_subsystems = int(total_active_subsystems)
    concurrency_unit = "subsystems" if use_subsystems_concurrency else "repos"
    cur_concurrency = cur_subsystems if use_subsystems_concurrency else cur_repos

    current_window = {
        "since": window_config.get("since") or l3.get("date_start"),
        "until": window_config.get("until") or l3.get("date_end"),
        "calendar_days": cur_cal_days,
        "commits": cur_commits,
        "active_days": cur_active_days,
        "commits_per_active_day": cur_cpad,
        "commits_per_calendar_week": cur_cpcw,
        "programming_code_insertions": cur_prog_ins,
        "test_touching_pct": cur_test_pct,
        "vertical_slice_pct": cur_vslice_pct,
        "median_diff_lines": cur_med_diff,
        "p90_diff_lines": cur_p90_diff,
        "revert_rate_pct": cur_revert_pct,
        "active_repos_count": cur_repos,
        "active_subsystems_count": cur_subsystems,
        "concurrency_value": cur_concurrency,
        "concurrency_unit": concurrency_unit,
    }

    has_data = bool(comparison_summary.get("has_data")) and int(comparison_summary.get("commits", 0)) > 0
    if not has_data:
        empty_deltas = {
            "commits_ratio": None,
            "commits_delta_pct": None,
            "commits_per_active_day_ratio": None,
            "commits_per_active_day_delta_pct": None,
            "commits_per_calendar_week_ratio": None,
            "commits_per_calendar_week_delta_pct": None,
            "prog_loc_ratio": None,
            "prog_loc_delta_pct": None,
            "test_touching_delta_pts": None,
            "vertical_slice_delta_pts": None,
            "median_diff_delta_pct": None,
            "p90_diff_delta_pct": None,
            "revert_rate_delta_pts": None,
            "concurrency_delta": None,
            "concurrency_unit": concurrency_unit,
        }
        return {
            "has_comparison": False,
            "comparison_mode": comparison_mode,
            "fallback_mode": "baseline_only" if is_baseline_only else "intra_window_era",
            "period_label": period_label,
            "current_window": current_window,
            "prior_window": None,
            "deltas": empty_deltas,
            "commits_ratio": None,
            "commits_delta_pct": None,
            "commits_per_active_day_ratio": None,
            "commits_per_active_day_delta_pct": None,
            "commits_per_calendar_week_ratio": None,
            "prog_loc_ratio": None,
            "test_touching_delta_pts": None,
            "vertical_slice_delta_pts": None,
            "median_diff_delta_pct": None,
            "revert_rate_delta_pts": None,
            "concurrency_delta": None,
            "concurrency_unit": concurrency_unit,
        }

    prior_commits = int(comparison_summary.get("commits", 0))
    prior_ad = int(comparison_summary.get("active_days", 0))
    prior_cpad = round(float(comparison_summary.get("commits_per_active_day", 0.0)), 2)
    prior_cpcw = round(float(comparison_summary.get("commits_per_calendar_week", 0.0)), 2)
    prior_prog_ins = int(comparison_summary.get("programming_code_insertions", 0))
    prior_test_pct = round(float(comparison_summary.get("test_touching_pct", 0.0)), 2)
    prior_vslice_pct = round(float(comparison_summary.get("vertical_slice_pct", 0.0)), 2)
    prior_med_diff = round(float(comparison_summary.get("median_diff_lines", 0.0)), 1)
    prior_p90_diff = round(float(comparison_summary.get("p90_diff_lines", 0.0)), 1)
    prior_revert_pct = round(float(comparison_summary.get("revert_rate_pct", 0.0)), 2)
    prior_repos = int(comparison_summary.get("active_repos_count", 0))
    prior_subsystems = int(comparison_summary.get("active_subsystems_count", 0))
    prior_concurrency = prior_subsystems if use_subsystems_concurrency else prior_repos

    prior_window = {
        "since": window_config.get("comparison_since"),
        "until": window_config.get("comparison_until"),
        "calendar_days": int(window_config.get("comparison_calendar_days") or 0),
        "commits": prior_commits,
        "active_days": prior_ad,
        "commits_per_active_day": prior_cpad,
        "commits_per_calendar_week": prior_cpcw,
        "programming_code_insertions": prior_prog_ins,
        "test_touching_pct": prior_test_pct,
        "vertical_slice_pct": prior_vslice_pct,
        "median_diff_lines": prior_med_diff,
        "p90_diff_lines": prior_p90_diff,
        "revert_rate_pct": prior_revert_pct,
        "active_repos_count": prior_repos,
        "active_subsystems_count": prior_subsystems,
        "concurrency_value": prior_concurrency,
        "concurrency_unit": concurrency_unit,
    }

    commits_ratio = safe_ratio(cur_commits, prior_commits)
    commits_delta_pct = safe_delta_pct(cur_commits, prior_commits)
    cpad_ratio = safe_ratio(cur_cpad, prior_cpad)
    cpad_delta_pct = safe_delta_pct(cur_cpad, prior_cpad)
    cpcw_ratio = safe_ratio(cur_cpcw, prior_cpcw)
    cpcw_delta_pct = safe_delta_pct(cur_cpcw, prior_cpcw)
    prog_loc_ratio = safe_ratio(cur_prog_ins, prior_prog_ins)
    prog_loc_delta_pct = safe_delta_pct(cur_prog_ins, prior_prog_ins)
    test_delta_pts = round(cur_test_pct - prior_test_pct, 1)
    vslice_delta_pts = round(cur_vslice_pct - prior_vslice_pct, 1)
    med_diff_delta_pct = safe_delta_pct(cur_med_diff, prior_med_diff)
    p90_diff_delta_pct = safe_delta_pct(cur_p90_diff, prior_p90_diff)
    revert_delta_pts = round(cur_revert_pct - prior_revert_pct, 2)
    concurrency_delta = cur_concurrency - prior_concurrency

    deltas = {
        "commits_ratio": commits_ratio,
        "commits_delta_pct": commits_delta_pct,
        "commits_per_active_day_ratio": cpad_ratio,
        "commits_per_active_day_delta_pct": cpad_delta_pct,
        "commits_per_calendar_week_ratio": cpcw_ratio,
        "commits_per_calendar_week_delta_pct": cpcw_delta_pct,
        "prog_loc_ratio": prog_loc_ratio,
        "prog_loc_delta_pct": prog_loc_delta_pct,
        "test_touching_delta_pts": test_delta_pts,
        "vertical_slice_delta_pts": vslice_delta_pts,
        "median_diff_delta_pct": med_diff_delta_pct,
        "p90_diff_delta_pct": p90_diff_delta_pct,
        "revert_rate_delta_pts": revert_delta_pts,
        "concurrency_delta": concurrency_delta,
        "concurrency_unit": concurrency_unit,
    }

    return {
        "has_comparison": True,
        "comparison_mode": comparison_mode,
        "fallback_mode": None,
        "period_label": period_label,
        "current_window": current_window,
        "prior_window": prior_window,
        "deltas": deltas,
        "commits_ratio": commits_ratio,
        "commits_delta_pct": commits_delta_pct,
        "commits_per_active_day_ratio": cpad_ratio,
        "commits_per_active_day_delta_pct": cpad_delta_pct,
        "commits_per_calendar_week_ratio": cpcw_ratio,
        "prog_loc_ratio": prog_loc_ratio,
        "test_touching_delta_pts": test_delta_pts,
        "vertical_slice_delta_pts": vslice_delta_pts,
        "median_diff_delta_pct": med_diff_delta_pct,
        "revert_rate_delta_pts": revert_delta_pts,
        "concurrency_delta": concurrency_delta,
        "concurrency_unit": concurrency_unit,
    }


def _radar_to_kpi_status(radar_status: str) -> str:
    if radar_status in ("alert", "speed_at_quality_cost"):
        return "ALERT"
    if radar_status == "watch":
        return "WATCH"
    return "HEALTHY"


def build_corporate_kpi(
    window_label: str,
    l3: dict[str, Any],
    pre_summary: dict[str, Any],
    post_summary: dict[str, Any],
    pre_commit_cx: dict[str, Any],
    active_commit_cx: dict[str, Any],
    live_code_cx: dict[str, Any],
    debt_hotspots: dict[str, Any],
    concurrency: dict[str, Any],
    quality_radar: dict[str, Any],
    period_comparison: dict[str, Any],
    inflection: dict[str, Any],
) -> dict[str, Any]:
    """Build decision-grade Corporate QBR / Engineering Leadership KPI scorecard, risk/debt register, and tool ROI verdict."""
    has_comp = bool(period_comparison.get("has_comparison"))
    cur_w = period_comparison["current_window"]
    prior_w = period_comparison["prior_window"] or {}
    period_label = period_comparison["period_label"]
    is_baseline_only = inflection.get("status") == "baseline_only"
    signals = quality_radar["signals"]

    # 1. Delivery Pace
    if has_comp:
        pace_cur = f"{cur_w['commits_per_active_day']:.1f}/day ({cur_w['commits_per_calendar_week']:.1f}/wk)"
        pace_prior = f"{prior_w['commits_per_active_day']:.1f}/day ({prior_w['commits_per_calendar_week']:.1f}/wk)"
        cpad_dp = period_comparison["commits_per_active_day_delta_pct"]
        cpad_rat = period_comparison["commits_per_active_day_ratio"]
        pace_delta = f"{fmt_signed_pct(cpad_dp)} ({fmt_ratio(cpad_rat)})"
        if cpad_dp is not None and cpad_dp <= -25.0:
            pace_status = "WATCH"
            pace_interp = f"Delivery pace slowed {cpad_dp:.1f}% {period_label}; check scope, blockers, or team capacity."
        elif cpad_dp is not None and cpad_dp >= 15.0:
            pace_status = "HEALTHY"
            pace_interp = f"Sustained pace expansion ({fmt_ratio(cpad_rat)} {period_label}) across {cur_w['active_days']} active days."
        else:
            pace_status = "HEALTHY"
            pace_interp = f"Steady delivery pace {period_label} ({cur_w['commits']} verified commits)."
    elif not is_baseline_only:
        pace_cur = f"{post_summary['commits_per_active_day']:.1f}/day"
        pace_prior = f"{pre_summary['commits_per_active_day']:.1f}/day (1.0x)"
        mult = float(inflection.get("headline_multiplier", 1.0))
        pace_delta = f"{mult:.2f}x vs. baseline"
        pace_status = "HEALTHY" if mult >= 0.9 else "WATCH"
        pace_interp = f"Post-inflection cadence at {mult:.2f}x self-baseline."
    else:
        pace_cur = f"{cur_w['commits_per_active_day']:.1f}/day"
        pace_prior = "N/A (Baseline)"
        pace_delta = "1.0x baseline"
        pace_status = "HEALTHY"
        pace_interp = "Baseline delivery cadence established; collect prior window or longer history for trend deltas."

    # 2. Test Coverage
    cur_test = cur_w["test_touching_pct"] if has_comp else float(post_summary["test_touching_pct"])
    if has_comp:
        prior_test_str = f"{prior_w['test_touching_pct']:.1f}%"
        test_dpts = period_comparison["test_touching_delta_pts"]
        test_delta_str = fmt_signed_pts(test_dpts)
        if test_dpts is not None and test_dpts < -5.0:
            test_status = "ALERT"
            test_interp = f"Verification regression: test-touching share fell {test_dpts:.1f} pts {period_label}."
        elif cur_test < 10.0 and cur_w["commits"] >= 5:
            test_status = "WATCH"
            test_interp = f"Low test-touching share ({cur_test:.1f}%); expand automated test gates."
        else:
            test_status = "HEALTHY"
            test_interp = f"Test verification {'expanded' if (test_dpts or 0) > 2 else 'held steady'} ({test_delta_str} {period_label})."
    else:
        prior_test_str = "N/A" if is_baseline_only else f"{pre_summary['test_touching_pct']:.1f}%"
        tdelta = 0.0 if is_baseline_only else round(cur_test - float(pre_summary["test_touching_pct"]), 1)
        test_delta_str = "Baseline" if is_baseline_only else fmt_signed_pts(tdelta)
        test_status = _radar_to_kpi_status(signals["test_coverage_trend"]["status"])
        test_interp = signals["test_coverage_trend"]["summary"]

    # 3. Vertical Slices
    cur_vs = cur_w["vertical_slice_pct"] if has_comp else float(active_commit_cx["vertical_slice_pct"])
    if has_comp:
        prior_vs_str = f"{prior_w['vertical_slice_pct']:.1f}%"
        vs_dpts = period_comparison["vertical_slice_delta_pts"]
        vs_delta_str = fmt_signed_pts(vs_dpts)
    else:
        prior_vs_str = "N/A" if is_baseline_only else f"{pre_commit_cx['vertical_slice_pct']:.1f}%"
        vs_dpts = None if is_baseline_only else round(cur_vs - float(pre_commit_cx["vertical_slice_pct"]), 1)
        vs_delta_str = "Baseline" if is_baseline_only else fmt_signed_pts(vs_dpts)
    vs_status = _radar_to_kpi_status(signals["vertical_slice_rate"]["status"])
    if has_comp and vs_dpts is not None and vs_dpts < -10.0 and vs_status == "HEALTHY":
        vs_status = "WATCH"
    vs_interp = (
        f"{cur_vs:.1f}% of non-merge commits pair production source + automated tests together"
        + (f" ({vs_delta_str} {period_label})." if has_comp else ".")
    )

    # 4. Median / p90 Diff Discipline
    cur_med = cur_w["median_diff_lines"] if has_comp else float(post_summary["median_diff_lines"])
    cur_p90 = cur_w["p90_diff_lines"]
    if has_comp:
        prior_diff_str = f"{prior_w['median_diff_lines']:.0f} / {prior_w['p90_diff_lines']:.0f} LOC"
        md_dp = period_comparison["median_diff_delta_pct"]
        diff_delta_str = fmt_signed_pct(md_dp)
        if md_dp is not None and md_dp < -10.0:
            diff_dir = "tighter, easier-to-review diffs"
        elif md_dp is not None and md_dp > 25.0:
            diff_dir = "larger diffs (watch review load)"
        else:
            diff_dir = "stable diff sizing"
        diff_status = _radar_to_kpi_status(signals["diff_bloat_signal"]["status"])
        if cur_med > 300.0:
            diff_status = "ALERT"
        elif cur_med > 150.0 and diff_status == "HEALTHY":
            diff_status = "WATCH"
        diff_interp = f"Median {cur_med:.0f} LOC, p90 {cur_p90:.0f} LOC ({diff_dir}; negative delta = tighter)."
    else:
        prior_diff_str = "N/A" if is_baseline_only else f"{pre_summary['median_diff_lines']:.0f} LOC"
        md_dp = None if is_baseline_only else safe_delta_pct(cur_med, float(pre_summary["median_diff_lines"]))
        diff_delta_str = "Baseline" if is_baseline_only else fmt_signed_pct(md_dp)
        diff_status = _radar_to_kpi_status(signals["diff_bloat_signal"]["status"])
        diff_interp = f"Median {cur_med:.0f} LOC, p90 {cur_p90:.0f} LOC — {signals['diff_bloat_signal']['summary']}"

    # 5. Revert Rate
    cur_rev = cur_w["revert_rate_pct"] if has_comp else float(post_summary["revert_rate_pct"])
    if has_comp:
        prior_rev_str = f"{prior_w['revert_rate_pct']:.2f}%"
        rev_dpts = period_comparison["revert_rate_delta_pts"]
        rev_delta_str = fmt_signed_pts(rev_dpts, decimals=2)
    else:
        prior_rev_str = "N/A" if is_baseline_only else f"{pre_summary['revert_rate_pct']:.2f}%"
        rev_dpts = None if is_baseline_only else round(cur_rev - float(pre_summary["revert_rate_pct"]), 2)
        rev_delta_str = "Baseline" if is_baseline_only else fmt_signed_pts(rev_dpts, decimals=2)
    if cur_rev > 1.0:
        rev_status = "ALERT"
        rev_interp = f"Revert rate {cur_rev:.2f}% exceeds 1.0% stability guardrail."
    elif cur_rev > 0.5:
        rev_status = "WATCH"
        rev_interp = f"Revert rate {cur_rev:.2f}% approaching 1.0% guardrail."
    else:
        rev_status = "HEALTHY"
        rev_interp = f"Stable delivery ({cur_rev:.2f}% rollbacks; negative delta = fewer rollbacks)."

    # 6. Concurrency
    conc_unit = cur_w["concurrency_unit"]
    if has_comp:
        conc_cur_str = f"{cur_w['concurrency_value']} {conc_unit}"
        conc_prior_str = f"{prior_w['concurrency_value']} {conc_unit}"
        cd = period_comparison["concurrency_delta"]
        conc_delta_str = f"{cd:+d} {conc_unit}" if cd is not None else "N/A"
        conc_interp = f"{cur_w['concurrency_value']} active {conc_unit} in window (peak: {concurrency['peak_active_subsystems_week'] if conc_unit == 'subsystems' else concurrency['peak_active_repos_month']})."
    else:
        peak_val = concurrency["peak_active_subsystems_week"] if conc_unit == "subsystems" else concurrency["peak_active_repos_month"]
        peak_cadence = "wk" if conc_unit == "subsystems" else "mo"
        conc_cur_str = f"{cur_w['concurrency_value']} active (peak {peak_val}/{peak_cadence})"
        conc_prior_str = "N/A"
        conc_delta_str = "Baseline"
        conc_interp = f"Parallel execution spanning {cur_w['concurrency_value']} active {conc_unit}."
    conc_status = "HEALTHY"

    # 7. Code Complexity
    avg_fn = float(live_code_cx.get("avg_lines_per_function", 0.0))
    deep_nest = float(live_code_cx.get("deep_nesting_rate_pct", 0.0))
    cx_status = _radar_to_kpi_status(signals["complexity_health"]["status"])
    cx_cur_str = f"{avg_fn:.1f} LOC/fn · {deep_nest:.1f}% deep"
    cx_interp = signals["complexity_health"]["summary"]

    scorecard_rows = [
        {
            "id": "delivery_pace",
            "kpi": "Delivery Pace",
            "current": pace_cur,
            "prior": pace_prior,
            "delta": pace_delta,
            "status": pace_status,
            "unit": "commits/active-day",
            "interpretation": pace_interp,
        },
        {
            "id": "test_coverage",
            "kpi": "Test Coverage",
            "current": f"{cur_test:.1f}%",
            "prior": prior_test_str,
            "delta": test_delta_str,
            "status": test_status,
            "unit": "% test-touching commits",
            "interpretation": test_interp,
        },
        {
            "id": "vertical_slices",
            "kpi": "Vertical Slices",
            "current": f"{cur_vs:.1f}%",
            "prior": prior_vs_str,
            "delta": vs_delta_str,
            "status": vs_status,
            "unit": "% source+test commits",
            "interpretation": vs_interp,
        },
        {
            "id": "diff_discipline",
            "kpi": "Median / p90 Diff Discipline",
            "current": f"{cur_med:.0f} / {cur_p90:.0f} LOC",
            "prior": prior_diff_str,
            "delta": diff_delta_str,
            "status": diff_status,
            "unit": "LOC/commit",
            "interpretation": diff_interp,
        },
        {
            "id": "revert_rate",
            "kpi": "Revert Rate",
            "current": f"{cur_rev:.2f}%",
            "prior": prior_rev_str,
            "delta": rev_delta_str,
            "status": rev_status,
            "unit": "% reverted commits",
            "interpretation": rev_interp,
        },
        {
            "id": "concurrency",
            "kpi": "Concurrency",
            "current": conc_cur_str,
            "prior": conc_prior_str,
            "delta": conc_delta_str,
            "status": conc_status,
            "unit": conc_unit,
            "interpretation": conc_interp,
        },
        {
            "id": "code_complexity",
            "kpi": "Code Complexity",
            "current": cx_cur_str,
            "prior": "Live HEAD Snapshot",
            "delta": "Snapshot",
            "status": cx_status,
            "unit": "avg LOC/fn & % >=16sp",
            "interpretation": cx_interp,
        },
    ]

    # Risk & Technical Debt Register (synthesized from debt_hotspots + quality_radar + complexity_health)
    register: list[dict[str, str]] = []
    oversized_files = debt_hotspots.get("oversized_files") or []
    for item in oversized_files[:5]:
        plines = int(item.get("prod_lines", 0))
        rdisp = str(item.get("repo_display", "Repository"))
        fpath = str(item.get("file", "module"))
        lang = str(item.get("language", "Code"))
        register.append({
            "severity": "HIGH" if plines >= 1500 else "MEDIUM",
            "category": "Modularity / Oversized Module",
            "finding": f"{plines:,} production lines ({lang}) exceeds the 800-LOC maintainability threshold.",
            "target": f"{rdisp}: {fpath}",
            "recommended_action": "Decompose into cohesive modules with isolated unit tests.",
        })

    repos_missing_ci = debt_hotspots.get("repos_missing_ci") or []
    if repos_missing_ci:
        shown = repos_missing_ci[:5]
        extra = len(repos_missing_ci) - len(shown)
        target_str = ", ".join(shown) + (f" (+{extra} more)" if extra > 0 else "")
        register.append({
            "severity": "HIGH" if len(repos_missing_ci) >= 3 else "MEDIUM",
            "category": "CI / Automated Verification",
            "finding": f"{len(repos_missing_ci)} owned repository(ies) have no detected CI workflow configuration.",
            "target": target_str,
            "recommended_action": "Add lightweight lint + unit-test CI workflow on push/PR.",
        })

    sprawl_repos = debt_hotspots.get("doc_to_code_sprawl_repos") or []
    for sp in sprawl_repos[:3]:
        md_n = int(sp.get("md_files", 0))
        prod_n = int(sp.get("prod_files", 0))
        ratio = float(sp.get("ratio", 0.0))
        register.append({
            "severity": "MEDIUM" if ratio >= 5.0 else "LOW",
            "category": "Documentation-to-Code Sprawl",
            "finding": f"{md_n} Markdown files vs. {prod_n} production source files ({ratio:.1f}:1 doc-to-code ratio).",
            "target": str(sp.get("repo_display", "Repository")),
            "recommended_action": "Archive obsolete planning/scratch Markdown and keep one living architecture spec.",
        })

    if test_status == "ALERT":
        register.append({
            "severity": "HIGH",
            "category": "Verification Regression",
            "finding": test_interp,
            "target": f"Window: {window_label}",
            "recommended_action": "Require test coverage on new features and audit skipped test suites.",
        })
    if diff_status == "ALERT":
        register.append({
            "severity": "HIGH",
            "category": "Diff Bloat & Reviewability",
            "finding": signals["diff_bloat_signal"]["summary"],
            "target": f"Window: {window_label}",
            "recommended_action": "Enforce atomic vertical slices (<250 LOC median) before merging agent-assisted changes.",
        })
    if vs_status == "ALERT":
        register.append({
            "severity": "MEDIUM",
            "category": "Delivery Atomicity",
            "finding": signals["vertical_slice_rate"]["summary"],
            "target": f"Window: {window_label}",
            "recommended_action": "Pair production source edits with regression tests in the same commit/PR.",
        })
    if rev_status == "ALERT":
        register.append({
            "severity": "HIGH",
            "category": "Release Stability",
            "finding": rev_interp,
            "target": f"Window: {window_label}",
            "recommended_action": "Add pre-merge smoke verification and review rollback root causes.",
        })
    if cx_status == "ALERT":
        register.append({
            "severity": "HIGH",
            "category": "Structural Complexity",
            "finding": cx_interp,
            "target": "Owned Live Codebase",
            "recommended_action": "Refactor deeply nested control flow and functions exceeding 50 LOC.",
        })
    elif cx_status == "WATCH":
        register.append({
            "severity": "LOW",
            "category": "Structural Complexity",
            "finding": cx_interp,
            "target": "Owned Live Codebase",
            "recommended_action": "Extract helper functions during upcoming feature edits to prevent nesting drift.",
        })

    shell_true = int(live_code_cx.get("shell_true_calls", 0))
    if shell_true > 0:
        register.append({
            "severity": "MEDIUM",
            "category": "Trust Boundary Hygiene",
            "finding": f"{shell_true} shell=True subprocess call(s) detected in live production source.",
            "target": "Owned Live Codebase",
            "recommended_action": "Replace shell=True calls with argument-array subprocess invocations.",
        })

    sev_rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    register.sort(key=lambda r: (sev_rank.get(r["severity"], 9), r["category"], r["target"]))

    # Tool & Orchestrator ROI Summary (honest empirical verdict)
    roi_sig = signals["harness_roi_verdict"]
    ai_pct = round(float(l3.get("co_authored_by_ai_pct", 0.0)), 1)
    orch_commits = int(l3.get("orchestration_marked_commits", 0))
    orch_pct = round(100.0 * orch_commits / max(1, cur_w["commits"]), 1) if cur_w["commits"] > 0 else 0.0
    pace_rose = (
        (has_comp and (period_comparison["commits_per_active_day_ratio"] or 1.0) >= 1.15)
        or (not is_baseline_only and float(inflection.get("headline_multiplier", 1.0)) >= 1.25)
    )
    warning_flags: list[str] = []
    if pace_rose and test_status == "ALERT":
        warning_flags.append("Velocity rose while test-touching coverage dropped — speed-at-quality-cost detected.")
    if pace_rose and diff_status == "ALERT":
        warning_flags.append("Velocity rose alongside mega-diff bloat — tighten review & vertical-slice gates.")
    if pace_rose and rev_status == "ALERT":
        warning_flags.append("Velocity rose alongside elevated revert rate — strengthen pre-merge verification.")
    if pace_rose and cx_status == "ALERT":
        warning_flags.append("Velocity rose while structural complexity exceeded thresholds — schedule modularization.")

    quality_preserved = len(warning_flags) == 0 and all(
        row["status"] != "ALERT" for row in scorecard_rows if row["id"] in ("test_coverage", "diff_discipline", "revert_rate", "code_complexity")
    )
    if warning_flags:
        roi_verdict = "speed_at_quality_cost"
        roi_label = "Speed-at-Quality-Cost Warning"
        roi_narrative = (
            f"Delivery pace accelerated ({fmt_ratio(period_comparison['commits_per_active_day_ratio']) if has_comp else str(inflection['headline_multiplier']) + 'x'}), "
            f"but quality guardrails tripped ({len(warning_flags)} flag(s)). Tighten verification gates before scaling automation."
        )
    elif pace_rose and quality_preserved:
        roi_verdict = "positive_both"
        roi_label = "Verified Positive Leverage"
        roi_narrative = (
            f"AI/workflow leverage ({ai_pct:.1f}% AI co-authored lower bound, {orch_pct:.1f}% orchestration-marked) "
            f"increased delivery pace while preserving test rigor, atomic diff sizing, and rollback stability."
        )
    elif is_baseline_only and not has_comp:
        roi_verdict = "baseline_only"
        roi_label = "Baseline Profile Only"
        roi_narrative = "Insufficient longitudinal history for causal tool ROI; baseline quality and cadence guardrails recorded."
    else:
        roi_verdict = roi_sig["status"]
        roi_label = "Steady Cadence" if quality_preserved else "Quality Cleanup Priority"
        roi_narrative = (
            f"Cadence held steady with intact quality guardrails ({ai_pct:.1f}% AI co-authored lower bound)."
            if quality_preserved
            else "Current delivery shows active quality alerts without net pace lift — prioritize debt reduction."
        )

    has_high_alert = any(r["status"] == "ALERT" for r in scorecard_rows) or quality_radar["overall_status"] == "ALERT"
    has_watch = any(r["status"] == "WATCH" for r in scorecard_rows) or any(r["severity"] == "HIGH" for r in register) or quality_radar["overall_status"] == "WATCH"
    overall_status = "ALERT" if has_high_alert else ("WATCH" if has_watch else "HEALTHY")

    return {
        "overall_status": overall_status,
        "window_label": window_label,
        "period_label": period_label,
        "has_comparison": has_comp,
        "scorecard_rows": scorecard_rows,
        "risk_and_debt_register": register,
        "tool_roi_summary": {
            "verdict": roi_verdict,
            "label": roi_label,
            "velocity_multiplier": float(inflection.get("headline_multiplier", 1.0)),
            "period_pace_ratio": period_comparison["commits_per_active_day_ratio"],
            "ai_co_authored_pct": ai_pct,
            "orchestration_pct": orch_pct,
            "quality_preserved": quality_preserved,
            "warning_flags": warning_flags,
            "narrative": roi_narrative,
        },
    }


def build_personal_retro(
    public_share_safe: bool,
    chronotype_summary: dict[str, Any],
    l3: dict[str, Any],
    overall_summary: dict[str, Any],
    pre_summary: dict[str, Any],
    post_summary: dict[str, Any],
    pre_commit_cx: dict[str, Any],
    active_commit_cx: dict[str, Any],
    live: dict[str, Any],
    debt_hotspots: dict[str, Any],
    daily_series: list[dict[str, Any]],
    streak: dict[str, Any],
    concurrency: dict[str, Any],
    period_comparison: dict[str, Any],
    inflection: dict[str, Any],
    quality_radar: dict[str, Any],
) -> dict[str, Any]:
    """Build private self-coaching & craft reflection payload (with honest sustainability/burnout check)."""
    local_only_banner = (
        None
        if public_share_safe
        else "Personal Local Copy — Switch to --style social Before Sharing"
    )

    by_hour = chronotype_summary.get("by_hour") or []
    by_weekday = chronotype_summary.get("by_weekday") or []
    total_hour_commits = sum(int(h.get("commits", 0)) for h in by_hour) or 1
    total_wd_commits = sum(int(d.get("commits", 0)) for d in by_weekday) or 1
    late_night_commits = sum(int(h.get("commits", 0)) for h in by_hour if int(h.get("hour", 0)) >= 22 or int(h.get("hour", 0)) < 5)
    weekend_commits = sum(int(d.get("commits", 0)) for d in by_weekday if str(d.get("weekday", "")) in ("Sat", "Sun"))
    late_night_pct = round(100.0 * late_night_commits / total_hour_commits, 1)
    weekend_pct = round(100.0 * weekend_commits / total_wd_commits, 1)
    longest_streak_days = int(streak.get("days", 0))
    active_day_density_pct = round(float(l3.get("active_day_density_pct", 0.0)), 1)
    cal_days = int(l3.get("calendar_days", 0))

    # Honest Sustainability / Burnout Gauge (never glorifies hustle!)
    if (
        (longest_streak_days >= 21 and active_day_density_pct >= 80.0)
        or (late_night_pct >= 30.0 and (weekend_pct >= 30.0 or longest_streak_days >= 14))
        or late_night_pct >= 40.0
        or (active_day_density_pct >= 90.0 and cal_days >= 21)
    ):
        sust_status = "BURNOUT_RISK"
        sust_note = (
            f"Sustained intensity alert: {late_night_pct:.1f}% late-night commits (22:00–04:59), "
            f"{weekend_pct:.1f}% weekend share, and a {longest_streak_days}-day streak. "
            "Protect deliberate offline recovery days — sustainable craft outperforms marathon burnout."
        )
    elif (
        late_night_pct >= 20.0
        or weekend_pct >= 30.0
        or longest_streak_days >= 14
        or (active_day_density_pct >= 75.0 and cal_days >= 14)
    ):
        sust_status = "ELEVATED"
        sust_note = (
            f"Elevated cadence: {late_night_pct:.1f}% late-night, {weekend_pct:.1f}% weekend share, "
            f"{longest_streak_days}-day longest streak. Schedule clear wind-down boundaries to keep velocity sustainable."
        )
    else:
        sust_status = "BALANCED"
        sust_note = (
            f"Balanced rhythm: {late_night_pct:.1f}% late-night and {weekend_pct:.1f}% weekend activity "
            f"with healthy rest gaps ({active_day_density_pct:.1f}% active-day density)."
        )

    # Top programming languages & typed share
    prog_langs = [row for row in (live.get("by_language") or []) if row.get("is_programming")]
    live_prog_loc = sum(int(row.get("code_lines", 0)) for row in prog_langs)
    typed_loc = sum(int(row.get("code_lines", 0)) for row in prog_langs if row.get("language") in TYPED_LANGUAGES)
    typed_share_pct = round(100.0 * typed_loc / live_prog_loc, 1) if live_prog_loc > 0 else 0.0
    top_lang_name = prog_langs[0]["language"] if prog_langs else "Code"
    top_languages = [
        {
            "language": row["language"],
            "code_lines": int(row.get("code_lines", 0)),
            "share_pct": round(100.0 * int(row.get("code_lines", 0)) / max(1, live_prog_loc), 1),
        }
        for row in prog_langs[:5]
    ]

    # Playful builder archetype derived from chronotype + stack + cadence
    use_subsystems = concurrency.get("primary_mode") == "subsystems"
    peak_repos = int(concurrency.get("peak_active_repos_month", 0))
    peak_subs = int(concurrency.get("peak_active_subsystems_week", 0))
    if weekend_pct >= 35.0:
        archetype = "Weekend Maker"
        archetype_tagline = "Turns quiet weekends into concentrated shipping sessions."
    elif late_night_pct >= 25.0:
        archetype = (
            "Night-Owl Systems Architect"
            if top_lang_name in ("Rust", "Go", "C/C++", "Zig", "Python", "TypeScript")
            else "Night-Owl Builder"
        )
        archetype_tagline = f"Does deep {top_lang_name} architecture work after hours when interruptions disappear."
    elif peak_repos >= 5 or peak_subs >= 6:
        archetype = "Multi-Track Shipper"
        archetype_tagline = "Keeps multiple parallel workstreams moving forward in tight loops."
    elif float(post_summary.get("test_touching_pct", 0.0)) >= 30.0 and float(post_summary.get("median_diff_lines", 0.0)) <= 120.0:
        archetype = "Steady Craft Builder"
        archetype_tagline = "Favors clean, atomic, test-backed increments over sprawling rewrites."
    elif float(chronotype_summary.get("morning_pct", 0.0)) >= 35.0:
        archetype = "Dawn Deep-Work Builder"
        archetype_tagline = "Front-loads core design and implementation during peak morning focus."
    elif float(chronotype_summary.get("afternoon_pct", 0.0)) >= 40.0:
        archetype = "Afternoon Systems Sprinter"
        archetype_tagline = "Builds momentum through midday blocks and closes strong in the afternoon."
    else:
        archetype = "Steady Craft Builder"
        archetype_tagline = f"Ships reliable {top_lang_name} increments with steady day-to-day rhythm."

    archetype_traits = [
        f"Chronotype: {chronotype_summary.get('label', 'Steady Builder')} (peak {int(chronotype_summary.get('peak_hour', 14)):02d}:00)",
        f"Primary stack: {top_lang_name} ({typed_share_pct:.1f}% statically typed live LOC)",
        f"Sustainability: {sust_status.replace('_', ' ').title()}",
    ]

    # Personal Bests
    peak_day_row = concurrency.get("peak_day")
    busiest_day = (
        {
            "date": peak_day_row["date"],
            "commits": int(peak_day_row.get("commits", 0)),
            "programming_code_insertions": int(peak_day_row.get("programming_code_insertions", 0)),
        }
        if peak_day_row
        else None
    )
    cleanup_candidates = [d for d in daily_series if int(d.get("programming_code_deletions", 0)) > 0]
    best_cleanup = (
        max(cleanup_candidates, key=lambda d: (int(d.get("programming_code_deletions", 0)), int(d.get("commits", 0))))
        if cleanup_candidates
        else None
    )
    biggest_cleanup_day = (
        {
            "date": best_cleanup["date"],
            "lines_deleted": int(best_cleanup.get("programming_code_deletions", 0)),
            "commits": int(best_cleanup.get("commits", 0)),
        }
        if best_cleanup
        else None
    )
    parallel_peak = (
        {
            "value": peak_subs,
            "unit": "subsystems/week",
            "peak_day_value": int(concurrency.get("peak_active_subsystems_day", 0)),
        }
        if use_subsystems
        else {
            "value": peak_repos,
            "unit": "repos/month",
            "peak_day_value": int(concurrency.get("peak_active_repos_day", 0)),
        }
    )

    # Craft Growth (test discipline, vertical slices, typed share, diff tightness)
    has_comp = bool(period_comparison.get("has_comparison"))
    is_baseline_only = inflection.get("status") == "baseline_only"
    cur_w = period_comparison["current_window"]
    prior_w = period_comparison["prior_window"] or {}

    if has_comp:
        basis = "prior_window"
        cg_label = period_comparison["period_label"]
        cur_t, pri_t, d_t = cur_w["test_touching_pct"], prior_w["test_touching_pct"], period_comparison["test_touching_delta_pts"]
        cur_v, pri_v, d_v = cur_w["vertical_slice_pct"], prior_w["vertical_slice_pct"], period_comparison["vertical_slice_delta_pts"]
        cur_m, pri_m, d_m = cur_w["median_diff_lines"], prior_w["median_diff_lines"], period_comparison["median_diff_delta_pct"]
    elif not is_baseline_only:
        basis = "intra_window_baseline"
        cg_label = "vs. 1.0x Baseline"
        cur_t, pri_t = float(post_summary["test_touching_pct"]), float(pre_summary["test_touching_pct"])
        d_t = round(cur_t - pri_t, 1)
        cur_v, pri_v = float(active_commit_cx["vertical_slice_pct"]), float(pre_commit_cx["vertical_slice_pct"])
        d_v = round(cur_v - pri_v, 1)
        cur_m, pri_m = float(post_summary["median_diff_lines"]), float(pre_summary["median_diff_lines"])
        d_m = safe_delta_pct(cur_m, pri_m)
    else:
        basis = "baseline_only"
        cg_label = "Baseline"
        cur_t, pri_t, d_t = float(overall_summary["test_touching_pct"]), None, None
        cur_v, pri_v, d_v = float(active_commit_cx["vertical_slice_pct"]), None, None
        cur_m, pri_m, d_m = float(overall_summary["median_diff_lines"]), None, None

    def _pts_trend(delta: float | None) -> str:
        if delta is None:
            return "baseline"
        if delta > 2.0:
            return "up"
        if delta < -2.0:
            return "down"
        return "steady"

    def _diff_trend(delta_pct: float | None) -> str:
        if delta_pct is None:
            return "baseline"
        if delta_pct < -10.0:
            return "tighter"
        if delta_pct > 15.0:
            return "wider"
        return "steady"

    craft_summary_parts = [
        f"Tests at {cur_t:.1f}%" + (f" ({d_t:+.1f} pts {cg_label})" if d_t is not None else ""),
        f"vertical slices at {cur_v:.1f}%",
        f"median diff {cur_m:.0f} LOC",
        f"{typed_share_pct:.1f}% typed stack",
    ]

    # Top 5 Actionable Tidy Checklist from debt_hotspots + radar gaps
    tidy_items: list[dict[str, Any]] = []
    for item in (debt_hotspots.get("oversized_files") or []):
        if len(tidy_items) >= 5:
            break
        tidy_items.append({
            "priority": len(tidy_items) + 1,
            "kind": "oversized_file",
            "target": f"{item.get('repo_display', 'Repository')}: {item.get('file', 'module')}",
            "detail": f"{int(item.get('prod_lines', 0)):,} prod lines ({item.get('language', 'Code')})",
            "action": "Split into smaller, focused modules with unit tests.",
        })
    for rname in (debt_hotspots.get("repos_missing_ci") or []):
        if len(tidy_items) >= 5:
            break
        tidy_items.append({
            "priority": len(tidy_items) + 1,
            "kind": "missing_ci",
            "target": str(rname),
            "detail": "No CI workflow detected",
            "action": "Add a fast push/PR test & lint workflow.",
        })
    for sp in (debt_hotspots.get("doc_to_code_sprawl_repos") or []):
        if len(tidy_items) >= 5:
            break
        tidy_items.append({
            "priority": len(tidy_items) + 1,
            "kind": "doc_sprawl",
            "target": str(sp.get("repo_display", "Repository")),
            "detail": f"{int(sp.get('md_files', 0))} Markdown docs vs. {int(sp.get('prod_files', 0))} prod files",
            "action": "Prune stale notes and consolidate into one living doc.",
        })
    cx_sig = quality_radar["signals"]["complexity_health"]
    if len(tidy_items) < 5 and cx_sig["status"] in ("alert", "watch"):
        tidy_items.append({
            "priority": len(tidy_items) + 1,
            "kind": "complexity",
            "target": "Owned Live Codebase",
            "detail": f"Avg {cx_sig['avg_lines_per_function']:.1f} LOC/fn · {cx_sig['deep_nesting_rate_pct']:.1f}% deep-nested",
            "action": "Flatten nested branches and extract helper functions.",
        })
    if len(tidy_items) < 5 and quality_radar["signals"]["test_coverage_trend"]["status"] in ("alert", "watch"):
        tidy_items.append({
            "priority": len(tidy_items) + 1,
            "kind": "tests",
            "target": "Test Coverage",
            "detail": f"{cur_t:.1f}% test-touching commits",
            "action": "Pair your next 5 feature commits with focused regression tests.",
        })

    return {
        "local_only_banner": local_only_banner,
        "archetype": archetype,
        "archetype_detail": {
            "title": archetype,
            "tagline": archetype_tagline,
            "traits": archetype_traits,
        },
        "sustainability_gauge": {
            "status": sust_status,
            "late_night_pct": late_night_pct,
            "weekend_pct": weekend_pct,
            "longest_streak_days": longest_streak_days,
            "active_day_density_pct": active_day_density_pct,
            "note": sust_note,
        },
        "personal_bests": {
            "busiest_day": busiest_day,
            "longest_streak": streak,
            "top_languages": top_languages,
            "biggest_cleanup_day": biggest_cleanup_day,
            "deletion_refactor_ratio": float(overall_summary.get("deletion_refactor_ratio", 0.0)),
            "parallel_peak": parallel_peak,
        },
        "craft_growth": {
            "comparison_basis": basis,
            "period_label": cg_label,
            "test_discipline": {
                "current_pct": cur_t,
                "prior_pct": pri_t,
                "delta_pts": d_t,
                "trend": _pts_trend(d_t),
            },
            "vertical_slices": {
                "current_pct": cur_v,
                "prior_pct": pri_v,
                "delta_pts": d_v,
                "trend": _pts_trend(d_v),
            },
            "diff_tightness": {
                "current_median_loc": cur_m,
                "prior_median_loc": pri_m,
                "delta_pct": d_m,
                "trend": _diff_trend(d_m),
            },
            "typed_share_pct": typed_share_pct,
            "summary": "; ".join(craft_summary_parts) + ".",
        },
        "tidy_checklist": tidy_items[:5],
    }


def build_social_story(
    window_label: str,
    scope_profile: str,
    branding_label: str,
    maestro_url: str | None,
    public_share_safe: bool,
    l3: dict[str, Any],
    live: dict[str, Any],
    post_summary: dict[str, Any],
    active_commit_cx: dict[str, Any],
    inflection: dict[str, Any],
    period_comparison: dict[str, Any],
    concurrency: dict[str, Any],
    quality_radar: dict[str, Any],
    top_langs: list[dict[str, Any]],
    streak: dict[str, Any],
) -> dict[str, Any]:
    """Build hash-free, jargon-free executive LinkedIn/X showcase payload (6 cards, <=45 words each)."""
    is_baseline_only = inflection.get("status") == "baseline_only"
    has_comp = bool(period_comparison.get("has_comparison"))
    mult = float(inflection.get("headline_multiplier", 1.0))
    use_subsystems = concurrency.get("primary_mode") == "subsystems"
    top_lang_name = top_langs[0]["language"] if top_langs else "Code"
    period_label = period_comparison["period_label"]
    cpad_ratio = period_comparison.get("commits_per_active_day_ratio")

    if has_comp and cpad_ratio is not None and cpad_ratio >= 1.15:
        headline = f"{window_label}: {cpad_ratio:.1f}× Faster Delivery Pace {period_label}"
        subtitle = (
            f"{fmt_int(l3['commits'])} verified software updates shipped with "
            f"{post_summary['test_touching_pct']:.0f}% test-backed changes and {quality_radar['overall_status']} quality health."
        )
    elif not is_baseline_only and mult >= 1.15:
        headline = f"{window_label}: {mult:.1f}× Sustained Delivery Lift Over 1.0× Baseline"
        subtitle = (
            f"From {inflection['pre_window']['commits_per_active_day']:.1f} to "
            f"{post_summary['commits_per_active_day']:.1f} updates/active day while holding quality guardrails."
        )
    else:
        scope_text = "Core Product" if scope_profile == "single-repo" else "Engineering Portfolio"
        headline = f"{window_label} {scope_text} Health Profile"
        subtitle = (
            f"{fmt_int(l3['commits'])} verified software updates across {l3['active_days']} active day(s) "
            f"with {quality_radar['overall_status']} quality status."
        )

    if has_comp and cpad_ratio is not None:
        lift_stat = f"{cpad_ratio:.1f}× {period_label}"
        lift_copy = (
            f"Active-day pace moved from {period_comparison['prior_window']['commits_per_active_day']:.1f} "
            f"to {period_comparison['current_window']['commits_per_active_day']:.1f} updates/day "
            f"across {window_label}."
        )
    elif not is_baseline_only:
        lift_stat = f"{mult:.1f}×"
        lift_copy = (
            f"Anchored to a 1.0× self-baseline ({inflection['pre_window']['commits_per_active_day']:.1f}/day), "
            f"sustained delivery reached {post_summary['commits_per_active_day']:.1f} updates per active day."
        )
    else:
        lift_stat = f"{post_summary['commits_per_active_day']:.1f}/day"
        lift_copy = (
            f"Honest 1.0× delivery baseline recorded across {l3['active_days']} active day(s) "
            f"with zero synthetic multipliers."
        )

    volume_scope = (
        f"{concurrency['total_active_subsystems']} active code subsystems"
        if use_subsystems
        else f"{l3['active_repos_count']} active products"
    )
    parallel_title = "Parallel Architecture" if use_subsystems else "Parallel Product Portfolio"
    parallel_stat = (
        f"{concurrency['peak_active_subsystems_week']}/wk"
        if use_subsystems
        else f"{concurrency['peak_active_repos_month']}/mo"
    )
    parallel_copy = (
        f"Up to {concurrency['peak_active_subsystems_week']} distinct subsystems advanced in a single week, "
        f"peaking at {concurrency['peak_active_subsystems_day']} in one day."
        if use_subsystems
        else f"Up to {concurrency['peak_active_repos_month']} products shipped in parallel in one month, "
        f"averaging {concurrency['avg_active_repos_month']} active products monthly."
    )

    roi_verdict = quality_radar["signals"]["harness_roi_verdict"]["status"]
    if roi_verdict == "positive_both":
        leverage_title = "Speed Without Rot"
        leverage_copy = (
            f"Workflow leverage accelerated shipping while keeping test coverage, atomic change sizes, "
            f"and rollback stability intact."
        )
    elif roi_verdict == "speed_at_quality_cost":
        leverage_title = "Honest Quality Check"
        leverage_copy = (
            f"Pace rose, but {quality_radar['alerts_count']} quality alert(s) surfaced. "
            f"Next priority: tighten test and diff guardrails."
        )
    else:
        leverage_title = "Verified Delivery Health"
        leverage_copy = (
            f"Quality Radar status is {quality_radar['overall_status']} with "
            f"{l3['co_authored_by_ai_pct']:.0f}% AI-assisted updates (verified lower bound)."
        )

    cards = [
        {
            "slide": 1,
            "id": "headline_lift",
            "eyebrow": window_label,
            "title": "Delivery Pace",
            "stat": lift_stat,
            "copy": lift_copy,
        },
        {
            "slide": 2,
            "id": "verified_volume",
            "eyebrow": "Verified Output",
            "title": "Software Shipped",
            "stat": f"{fmt_int(l3['commits'])} Updates",
            "copy": (
                f"{fmt_compact(l3['programming_code_insertions'])} strict programming lines added across "
                f"{volume_scope}, backed by {fmt_compact(live['programming_code_lines'])} surviving live lines."
            ),
        },
        {
            "slide": 3,
            "id": "quality_without_rot",
            "eyebrow": f"Quality Radar · {quality_radar['overall_status']}",
            "title": "Built-In Quality",
            "stat": f"{post_summary['test_touching_pct']:.0f}% Tested",
            "copy": (
                f"{active_commit_cx['vertical_slice_pct']:.0f}% of updates paired code and tests together, "
                f"holding median change size at {post_summary['median_diff_lines']:.0f} lines and rollbacks at "
                f"{post_summary['revert_rate_pct']:.1f}%."
            ),
        },
        {
            "slide": 4,
            "id": "parallel_capacity",
            "eyebrow": "Concurrency",
            "title": parallel_title,
            "stat": parallel_stat,
            "copy": parallel_copy,
        },
        {
            "slide": 5,
            "id": "workflow_leverage",
            "eyebrow": "Workflow Leverage",
            "title": leverage_title,
            "stat": quality_radar["overall_status"],
            "copy": leverage_copy,
        },
        {
            "slide": 6,
            "id": "stack_and_cadence",
            "eyebrow": branding_label,
            "title": f"{top_lang_name} Leads the Stack",
            "stat": f"{streak['days']}-Day Streak",
            "copy": (
                f"{top_lang_name} anchors the live codebase across {l3['active_days']} active shipping days. "
                f"Privacy-audited and verified for leadership sharing."
            ),
        },
    ]

    return {
        "headline": headline,
        "subtitle": subtitle,
        "window_label": window_label,
        "branding_label": branding_label,
        "maestro_url": maestro_url,
        "public_share_safe": public_share_safe,
        "cards": cards,
    }


def compute_metrics_story(
    telemetry: dict[str, Any],
    manifest: dict[str, Any],
    audience: str | None = None,
    style: str = "social",
) -> dict[str, Any]:
    if style not in OUTPUT_STYLES:
        raise ValueError(f"Invalid style {style!r}; expected one of {OUTPUT_STYLES}")
    resolved_audience = audience if audience in ("executive", "technical") else (
        "technical" if style == "corporate" else "executive"
    )

    l1 = telemetry["layers"]["raw_all_repos"]
    l2 = telemetry["layers"]["deduped_all_commits"]
    l3 = telemetry["layers"]["solo_and_agent_deduped"]
    l4 = telemetry["layers"]["solo_ownership_split"]
    live = l4["owned_live_codebase_snapshot"]

    daily_series = telemetry.get("daily_series", [])
    weekly_series = telemetry.get("weekly_series", [])
    monthly_series = telemetry.get("monthly_series", [])
    commit_events = telemetry.get("commit_events", [])
    repos = telemetry.get("repos", [])

    window_config = dict(telemetry.get("window_config") or {
        "preset": "all-time",
        "since": l3.get("date_start"),
        "until": l3.get("date_end"),
        "calendar_days": int(l3.get("calendar_days") or 0),
        "comparison_mode": "intra_window_era",
        "comparison_since": None,
        "comparison_until": None,
        "comparison_calendar_days": 0,
    })
    window_preset = str(window_config.get("preset") or "all-time")
    window_label = format_window_label(window_config, l3.get("date_start"), l3.get("date_end"))
    comparison_summary = telemetry.get("comparison_summary") or {"has_data": False}
    debt_hotspots = live.get("debt_hotspots") or {
        "oversized_files": [],
        "oversized_files_total_count": 0,
        "repos_missing_ci": [],
        "doc_to_code_sprawl_repos": [],
    }

    privacy_policy = dict(telemetry.get("privacy_policy") or {})
    privacy_mode = str(
        privacy_policy.get("privacy_mode")
        or privacy_policy.get("mode")
        or (telemetry.get("meta") or {}).get("privacy_mode")
        or "auto"
    )
    if "public_share_safe" in privacy_policy:
        public_share_safe = bool(privacy_policy["public_share_safe"])
    elif "public_share_safe" in (telemetry.get("meta") or {}):
        public_share_safe = bool(telemetry["meta"]["public_share_safe"])
    else:
        public_share_safe = privacy_mode in ("auto", "strict")
    privacy_policy.setdefault("mode", privacy_mode)
    privacy_policy.setdefault("privacy_mode", privacy_mode)
    privacy_policy["public_share_safe"] = public_share_safe

    maestro_detected = bool(
        (telemetry.get("meta") or {}).get("maestro_detected")
        or l3.get("maestro_detected")
        or any(
            k == "maestro" or str(k).startswith("maestro_")
            for k in (l3.get("orchestration_marker_counts") or {}).keys()
        )
        or any(
            any(tag == "maestro" or str(tag).startswith("maestro_") for tag in (e.get("orch") or []))
            for e in commit_events
        )
    )
    branding_label = "Built with Crew · PaceMaker + Maestro" if maestro_detected else "Built with Crew · PaceMaker"
    maestro_url = MAESTRO_URL if maestro_detected else None

    active_repos = int(l3.get("active_repos_count") or 0)
    if active_repos <= 1:
        scope_profile = "single-repo"
    elif active_repos <= 4:
        scope_profile = "few-repos"
    else:
        scope_profile = "multi-repo-portfolio"

    inflection = detect_inflection_changepoint(daily_series, commit_events)
    inflection_status = inflection.get("status", "baseline_only")
    is_baseline_only = inflection_status == "baseline_only"
    inflection_date = None if is_baseline_only else inflection["date"]

    # Strict pre vs post windows (ZERO cross-window contamination!)
    overall_summary = summarize_window_quality(commit_events)
    overall_diffs = [int(e.get("prog_ins", 0)) + int(e.get("prog_del", 0)) for e in commit_events]
    overall_p90_diff = compute_percentile(overall_diffs, 90.0)
    if inflection_date:
        pre_events = [e for e in commit_events if e["date"] < inflection_date]
        post_events = [e for e in commit_events if e["date"] >= inflection_date]
        pre_summary = summarize_window_quality(pre_events)
        post_summary = summarize_window_quality(post_events)
    else:
        pre_events = commit_events
        post_events = []
        pre_summary = overall_summary
        post_summary = overall_summary

    # Anchor 1.0x baseline to pre-AI baseline (or pre-inflection when AI existed from day 1)
    first_ai_dates = [e["date"] for e in commit_events if e.get("has_ai")]
    first_ai_date = min(first_ai_dates) if first_ai_dates else None
    if is_baseline_only:
        baseline_events = commit_events
        baseline_label = "Baseline Delivery Profile (1.0x)"
        baseline_summary = overall_summary
        baseline_rate = overall_summary["commits_per_active_day"]
        post_rate = baseline_rate
        headline_multiplier = 1.0
    elif first_ai_date and inflection_date and first_ai_date < inflection_date:
        pure_pre_ai = [e for e in pre_events if e["date"] < first_ai_date]
        baseline_events = pure_pre_ai if len(pure_pre_ai) >= 2 else pre_events
        baseline_label = "Pre-AI Baseline (1.0x)" if len(pure_pre_ai) >= 2 else "Pre-Inflection Baseline (1.0x)"
        baseline_summary = summarize_window_quality(baseline_events)
        baseline_rate = baseline_summary["commits_per_active_day"] or pre_summary["commits_per_active_day"] or 1.0
        post_rate = post_summary["commits_per_active_day"] or baseline_rate
        headline_multiplier = round(post_rate / max(0.01, baseline_rate), 2)
    else:
        baseline_events = pre_events
        baseline_label = "Pre-Inflection Baseline (1.0x)"
        baseline_summary = summarize_window_quality(baseline_events)
        baseline_rate = baseline_summary["commits_per_active_day"] or pre_summary["commits_per_active_day"] or 1.0
        post_rate = post_summary["commits_per_active_day"] or baseline_rate
        headline_multiplier = round(post_rate / max(0.01, baseline_rate), 2)

    eras = build_eras(commit_events, inflection_date, baseline_rate or 1.0)

    # Era separation: Pure Orchestrator vs Crew + Orchestrator
    crew_tags = {"crew", "crew_config"}
    pure_orch_events = [e for e in commit_events if e.get("orch") and not (set(e.get("orch", [])) & crew_tags)]
    crew_orch_events = [e for e in commit_events if set(e.get("orch", [])) & crew_tags]
    orchestration_era_split = {
        "pure_orchestrator": {
            "label": "Pure Orchestrator (Non-Crew)",
            **summarize_window_quality(pure_orch_events),
            "complexity": summarize_commit_complexity(pure_orch_events),
        },
        "crew_plus_orchestrator": {
            "label": "Crew + Orchestrator",
            **summarize_window_quality(crew_orch_events),
            "complexity": summarize_commit_complexity(crew_orch_events),
        },
    }

    overall_commit_cx = summarize_commit_complexity(commit_events)
    pre_commit_cx = summarize_commit_complexity(pre_events)
    post_commit_cx = summarize_commit_complexity(post_events)
    live_code_cx = live.get("code_complexity", {
        "prod_files_analyzed": 0,
        "prod_non_empty_lines": 0,
        "decisions": 0,
        "functions": 0,
        "deep_nested_lines": 0,
        "systems_ops": 0,
        "decision_density_per_kloc": 0.0,
        "avg_lines_per_function": 0.0,
        "deep_nesting_rate_pct": 0.0,
        "systems_ops_per_kloc": 0.0,
    })
    active_commit_cx = post_commit_cx if post_events else overall_commit_cx
    quality_rubric = build_quality_rubric(post_summary, active_commit_cx, live_code_cx)
    quality_radar = build_quality_radar(
        pre_summary=pre_summary,
        post_summary=post_summary,
        active_commit_cx=active_commit_cx,
        live_code_cx=live_code_cx,
        inflection_status=inflection_status,
        headline_multiplier=headline_multiplier,
    )

    # Strict window-isolated Harness Flywheel ROI (ONLY post-inflection events!)
    post_harness_commits = sum(1 for e in post_events if e.get("orch"))
    post_product_commits = len(post_events) - post_harness_commits
    flywheel_ratio = round(post_product_commits / post_harness_commits, 2) if post_harness_commits > 0 else 0.0

    # FTE Delivery Throughput Range (10-20 IC commits/wk conservative benchmark)
    cal_days = max(1, int(l3.get("calendar_days") or 1))
    cal_weeks = max(1.0 / 7.0, cal_days / 7.0)
    commits_per_cal_week = l3["commits"] / cal_weeks
    post_cal_weeks = 1.0
    if post_events:
        pd0 = datetime.date.fromisoformat(post_events[0]["date"])
        pd1 = datetime.date.fromisoformat(post_events[-1]["date"])
        post_cal_weeks = max(1.0 / 7.0, ((pd1 - pd0).days + 1) / 7.0)
    post_commits_per_week = len(post_events) / post_cal_weeks if post_events else commits_per_cal_week

    fte_low = round(post_commits_per_week / FTE_BENCHMARK_HIGH, 1)
    fte_high = round(post_commits_per_week / FTE_BENCHMARK_LOW, 1)

    # Cognitive Concurrency — BOTH Repo Concurrency AND Subsystem/Module Concurrency (for single-repo & monorepos!)
    peak_month_repos = max((m.get("active_repos_count", 0) for m in monthly_series), default=0)
    peak_week_repos = max((w.get("active_repos_count", 0) for w in weekly_series), default=peak_month_repos)
    peak_day_row = max(daily_series, key=lambda d: (d["commits"], d.get("active_repos_count", 0))) if daily_series else None
    peak_day_repos = max((d.get("active_repos_count", 0) for d in daily_series), default=0)
    avg_month_repos = round(
        sum(m.get("active_repos_count", 0) for m in monthly_series) / max(1, len(monthly_series)), 1
    )
    avg_week_repos = round(
        sum(w.get("active_repos_count", 0) for w in weekly_series) / max(1, len(weekly_series)), 1
    ) if weekly_series else avg_month_repos

    total_active_subsystems = int(
        l3.get("active_subsystems_count")
        or max((d.get("active_subsystems_count", 0) for d in daily_series), default=0)
        or (1 if l3.get("commits", 0) > 0 else 0)
    )
    peak_week_subsystems = max(
        (w.get("active_subsystems_count", 0) for w in weekly_series),
        default=max((d.get("active_subsystems_count", 0) for d in daily_series), default=total_active_subsystems),
    )
    peak_month_subsystems = max(
        (m.get("active_subsystems_count", 0) for m in monthly_series),
        default=peak_week_subsystems,
    )
    peak_day_subsystems = max(
        (d.get("active_subsystems_count", 0) for d in daily_series),
        default=0,
    )
    avg_week_subsystems = round(
        sum(w.get("active_subsystems_count", 0) for w in weekly_series) / max(1, len(weekly_series)), 1
    ) if weekly_series else float(peak_week_subsystems)
    use_subsystems_concurrency = active_repos <= 2

    # Velocity Half-Life & Streak
    streak = compute_longest_streak([d["date"] for d in daily_series])
    recent_30_pct = 0.0
    recent_45_pct = 0.0
    if daily_series and l3["commits"] > 0:
        end_dt = datetime.date.fromisoformat(daily_series[-1]["date"])
        c30 = sum(d["commits"] for d in daily_series if (end_dt - datetime.date.fromisoformat(d["date"])).days < 30)
        c45 = sum(d["commits"] for d in daily_series if (end_dt - datetime.date.fromisoformat(d["date"])).days < 45)
        recent_30_pct = round(100.0 * c30 / l3["commits"], 1)
        recent_45_pct = round(100.0 * c45 / l3["commits"], 1)

    chronotype_summary = compute_chronotype_summary(telemetry.get("chronotype", {}))

    # Peak month
    peak_month_row = max(monthly_series, key=lambda m: m["commits_per_active_day"]) if monthly_series else None
    peak_month_mult = (
        round(peak_month_row["commits_per_active_day"] / max(0.01, baseline_rate), 2)
        if (peak_month_row and not is_baseline_only and baseline_rate > 0)
        else 1.0
    )

    source_t_sha = telemetry.get("verification", {}).get("telemetry_sha256", "")
    source_m_sha = manifest.get("verification", {}).get("manifest_sha256", "")

    inflection_card = (
        {
            "id": "harness_inflection_multiplier",
            "eyebrow": "Baseline Delivery Profile",
            "title": "Baseline Delivery Pace",
            "value_formatted": f"{baseline_rate:.1f}/day",
            "value_raw": 1.0,
            "unit": "commits / active day (1.0× baseline established)",
            "subtitle": f"Short history ({l3['commits']} commits across {l3['active_days']} active day(s)) — honest 1.0× baseline without fabricating a step-change multiplier",
        }
        if is_baseline_only
        else {
            "id": "harness_inflection_multiplier",
            "eyebrow": "Self-Baseline Step-Change",
            "title": "Workflow Inflection Multiplier",
            "value_formatted": f"{headline_multiplier:.1f}×",
            "value_raw": headline_multiplier,
            "unit": "commits / active day vs. 1.0x self-baseline",
            "subtitle": f"{post_rate:.1f}/day post-inflection vs. {baseline_rate:.1f}/day baseline (peak month {peak_month_mult:.1f}×)",
        }
    )

    concurrency_card = (
        {
            "id": "cognitive_concurrency",
            "eyebrow": "Architecture Leverage",
            "title": "Peak Parallel Subsystems",
            "value_formatted": f"{peak_week_subsystems}",
            "value_raw": peak_week_subsystems,
            "unit": f"parallel subsystems/week (avg {avg_week_subsystems}/wk)",
            "subtitle": f"Peak single day: {peak_day_subsystems} subsystems advancing in parallel ({total_active_subsystems} total across {max(1, active_repos)} repo)",
        }
        if use_subsystems_concurrency
        else {
            "id": "cognitive_concurrency",
            "eyebrow": "Portfolio Leverage",
            "title": "Peak Parallel Products",
            "value_formatted": f"{peak_month_repos}",
            "value_raw": peak_month_repos,
            "unit": f"simultaneous repos/month (avg {avg_month_repos}/mo)",
            "subtitle": f"Peak single day: {peak_day_repos} repos advancing in parallel ({peak_week_subsystems} subsystems/wk)",
        }
    )

    signature_metrics = [
        inflection_card,
        {
            "id": "primary_verified_output",
            "eyebrow": "Layer 3 · Deduplicated Output",
            "title": "Verified Software Updates" if resolved_audience == "executive" else "Primary Deduped Commits",
            "value_formatted": fmt_int(l3["commits"]),
            "value_raw": l3["commits"],
            "unit": f"{fmt_compact(l3['programming_code_insertions'])} strict programming LOC added",
            "subtitle": (
                f"Across {total_active_subsystems} active subsystems and {l3['active_days']} active day(s)"
                if use_subsystems_concurrency
                else f"Across {l3['active_repos_count']} active repos and {l3['active_days']} active days"
            ),
        },
        {
            "id": "quality_rigor_guardrail",
            "eyebrow": f"Quality Radar · {quality_radar['overall_status']}",
            "title": "Test-Touching Delivery Share",
            "value_formatted": f"{post_summary['test_touching_pct']:.1f}%",
            "value_raw": post_summary["test_touching_pct"],
            "unit": f"median diff {post_summary['median_diff_lines']:.0f} LOC · revert rate {post_summary['revert_rate_pct']:.2f}%",
            "subtitle": (
                f"Vertical slices: {active_commit_cx['vertical_slice_pct']:.1f}% · {quality_radar['alerts_count']} radar alert(s)"
                if is_baseline_only
                else f"Pre-inflection tests: {pre_summary['test_touching_pct']:.1f}% -> Post-inflection: {post_summary['test_touching_pct']:.1f}%"
            ),
        },
        concurrency_card,
        {
            "id": "fte_throughput_proxy",
            "eyebrow": "Delivery Cadence Benchmark",
            "title": "FTE Throughput Range",
            "value_formatted": f"{fte_low:.1f}–{fte_high:.1f}×",
            "value_raw": fte_low,
            "unit": "vs. 10–20 IC commits/wk conservative benchmark",
            "subtitle": f"Current cadence: {post_commits_per_week:.1f} commits/calendar-week (cadence proxy, not headcount)",
        },
        {
            "id": "harness_flywheel_roi",
            "eyebrow": "Post-Inflection Window Isolated" if not is_baseline_only else "Crew Quality & ROI Radar",
            "title": "Harness Flywheel Ratio" if not is_baseline_only else "Delivery Health Status",
            "value_formatted": (
                (f"{flywheel_ratio:.1f}:1" if post_harness_commits > 0 else "N/A")
                if not is_baseline_only
                else quality_radar["overall_status"]
            ),
            "value_raw": flywheel_ratio if not is_baseline_only else quality_radar["alerts_count"],
            "unit": (
                "downstream commits per 1 orchestration/harness commit"
                if not is_baseline_only
                else f"{quality_radar['alerts_count']} regression/threshold alert(s) detected"
            ),
            "subtitle": (
                f"Strictly isolated to date >= {inflection_date or 'start'} ({post_product_commits} downstream / {post_harness_commits} harness)"
                if not is_baseline_only
                else quality_radar["signals"]["harness_roi_verdict"]["summary"]
            ),
        },
    ]

    # Build 10-chapter Year-in-Review Wrapped payload (adaptive for single-repo & baseline_only!)
    top_langs = [l for l in live.get("by_language", []) if l.get("is_programming")][:5]
    top_lang_name = top_langs[0]["language"] if top_langs else "Code"
    top_repo = repos[0] if repos else {"display_name": "Primary Repository", "commits": 0}

    wrapped_chapters = [
        {
            "chapter": 1,
            "id": "opening",
            "eyebrow": "Chapter 01 · The Audit Opens",
            "title": f"{fmt_int(l3['commits'])} Verified Updates",
            "stat": f"{fmt_compact(live['programming_code_lines'])} LOC",
            "body": (
                f"Across {total_active_subsystems} active code subsystems in {top_repo['display_name']} over {l3['active_days']} active day(s) ({l3['date_start']} to {l3['date_end']})."
                if use_subsystems_concurrency
                else f"Across {l3['active_repos_count']} active repositories and {l3['active_days']} active days ({l3['date_start']} to {l3['date_end']}), deduplicated down from {fmt_int(l1['commits'])} raw workspace commits."
            ),
        },
        {
            "chapter": 2,
            "id": "baseline",
            "eyebrow": "Chapter 02 · Your 1.0× Anchor",
            "title": f"{baseline_rate:.1f} Updates / Active Day",
            "stat": "1.0×",
            "body": f"{baseline_label} established your honest personal cadence before measuring workflow or tooling shifts.",
        },
        {
            "chapter": 3,
            "id": "inflection",
            "eyebrow": "Chapter 03 · Delivery Trajectory",
            "title": "1.0× Baseline Established" if is_baseline_only else f"{headline_multiplier:.1f}× Sustained Step-Change",
            "stat": "Baseline" if is_baseline_only else f"{inflection_date or 'N/A'}",
            "body": (
                f"With {l3['commits']} commits across {l3['active_days']} active day(s), PaceMaker records an honest 1.0× baseline profile rather than inventing a synthetic multiplier."
                if is_baseline_only
                else f"Daily delivery jumped from {pre_summary['commits_per_active_day']:.1f} to {post_summary['commits_per_active_day']:.1f} commits/active-day after {inflection_date or 'the midpoint'}."
            ),
        },
        {
            "chapter": 4,
            "id": "quality",
            "eyebrow": "Chapter 04 · Speed Without Rot",
            "title": f"{post_summary['test_touching_pct']:.1f}% Test-Touching Rate",
            "stat": f"{post_summary['revert_rate_pct']:.2f}% Reverts",
            "body": f"Median diff held at {post_summary['median_diff_lines']:.0f} LOC with {active_commit_cx['vertical_slice_pct']:.1f}% vertical slices and Quality Radar status {quality_radar['overall_status']}.",
        },
        {
            "chapter": 5,
            "id": "concurrency",
            "eyebrow": "Chapter 05 · Parallel Architecture" if use_subsystems_concurrency else "Chapter 05 · Cognitive Concurrency",
            "title": (
                f"{peak_week_subsystems} Subsystems / Week"
                if use_subsystems_concurrency
                else f"{peak_month_repos} Products in One Month"
            ),
            "stat": (
                f"{peak_day_subsystems} / Day"
                if use_subsystems_concurrency
                else f"{peak_day_repos} / Day"
            ),
            "body": (
                f"Parallel architecture velocity reached {peak_week_subsystems} distinct code subsystems advancing in a single week ({total_active_subsystems} total subsystems active)."
                if use_subsystems_concurrency
                else f"Workflow orchestration expanded parallel shipping capacity to {peak_month_repos} repos in a single month (averaging {avg_month_repos} active repos/month)."
            ),
        },
        {
            "chapter": 6,
            "id": "flywheel",
            "eyebrow": "Chapter 06 · Harness & Quality ROI",
            "title": (
                f"Health Radar: {quality_radar['overall_status']}"
                if is_baseline_only
                else (f"{flywheel_ratio:.1f}:1 Leverage Ratio" if post_harness_commits > 0 else "Direct Delivery Leverage")
            ),
            "stat": f"{l3['co_authored_by_ai_pct']:.1f}% AI Lower Bound",
            "body": (
                quality_radar["signals"]["harness_roi_verdict"]["summary"]
                if is_baseline_only
                else f"Window-isolated post-inflection leverage: {post_product_commits} downstream product updates backed by {post_harness_commits} orchestration-marked updates."
            ),
        },
        {
            "chapter": 7,
            "id": "craft",
            "eyebrow": "Chapter 07 · Surviving Codebase",
            "title": f"{top_lang_name} Leads Your Stack",
            "stat": f"{fmt_compact(live['programming_code_lines'])} Strict LOC",
            "body": f"Top repository: {top_repo['display_name']} ({fmt_int(top_repo['commits'])} commits). Broad live snapshot: {fmt_compact(live['code_lines'])} lines including docs/config.",
        },
        {
            "chapter": 8,
            "id": "streak",
            "eyebrow": "Chapter 08 · Velocity Half-Life",
            "title": f"{streak['days']}-Day Shipping Streak",
            "stat": f"{recent_30_pct:.1f}% Last 30d",
            "body": f"Longest streak ran {streak['start']} to {streak['end']}. {recent_45_pct:.1f}% of all output landed in the final 45 days.",
        },
        {
            "chapter": 9,
            "id": "chronotype",
            "eyebrow": "Chapter 09 · Engineering Chronotype",
            "title": chronotype_summary["label"],
            "stat": f"{chronotype_summary['peak_hour']:02d}:00 · {chronotype_summary['peak_weekday']}",
            "body": f"Peak shipping hour is {chronotype_summary['peak_hour']:02d}:00 local time on {chronotype_summary['peak_weekday']}s ({chronotype_summary['peak_weekday_commits']} commits).",
        },
        {
            "chapter": 10,
            "id": "receipt",
            "eyebrow": "Chapter 10 · Audited & Privacy-Closed",
            "title": "Verified & Privacy-Closed",
            "stat": "0 Leaks · PASS",
            "body": f"4 layers reconciled, {privacy_policy.get('private_repos_redacted', 0)} private repo(s) redacted fail-closed, Quality Radar: {quality_radar['overall_status']}.",
        },
    ]

    story_meta: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "style": style,
        "audience": resolved_audience,
        "window_preset": window_preset,
        "window_label": window_label,
        "window_config": window_config,
        "maestro_detected": maestro_detected,
        "public_share_safe": public_share_safe,
        "branding_label": branding_label,
        "maestro_url": maestro_url,
        "scope_profile": scope_profile,
        "author_mode": l3.get("author_mode", "solo"),
        "snapshot_cutoff_utc": telemetry.get("snapshot_cutoff_utc"),
        "source_telemetry_sha256": source_t_sha,
        "source_manifest_sha256": source_m_sha,
        "privacy_policy": privacy_policy,
        "workspace_inventory": telemetry.get("workspace_inventory", {}),
        "date_range": {
            "start": l3.get("date_start"),
            "end": l3.get("date_end"),
            "calendar_days": cal_days,
            "calendar_weeks": round(cal_weeks, 2),
            "active_days": l3.get("active_days", 0),
            "active_day_density_pct": l3.get("active_day_density_pct", 0.0),
        },
        "precision_disclosures": [
            f"Lead source-code LOC claims use strict programming_code_lines ({fmt_int(live['programming_code_lines'])} owned live) and programming_code_insertions ({fmt_int(l3['programming_code_insertions'])} committed), strictly separated from broad code_lines ({fmt_int(live['code_lines'])}) which include docs/JSON/YAML/HTML.",
            f"Primary Layer 3 count ({fmt_int(l3['commits'])}) reflects all-refs SHA-deduplicated commits ({fmt_int(l4['solo_in_owned_repos']['commits'])} owned + {fmt_int(l4['solo_in_upstream_oss_forks']['commits'])} upstream forks), deduplicated from {fmt_int(l1['commits'])} raw workspace commits.",
            f"AI Co-Authored-By share ({l3['co_authored_by_ai_pct']:.2f}%) is a verified lower bound because not all AI workflows emit git Co-Authored-By trailers.",
            f"FTE delivery throughput range ({fte_low:.1f}–{fte_high:.1f}x) uses a conservative {int(FTE_BENCHMARK_LOW)}–{int(FTE_BENCHMARK_HIGH)} IC commits/week cadence benchmark and is explicitly a delivery pace proxy, not a headcount replacement claim.",
        ],
    }

    concurrency_obj = {
        "scope_profile": scope_profile,
        "primary_mode": "subsystems" if use_subsystems_concurrency else "repos",
        "peak_active_repos_month": peak_month_repos,
        "peak_active_repos_week": peak_week_repos,
        "peak_active_repos_day": peak_day_repos,
        "avg_active_repos_month": avg_month_repos,
        "avg_active_repos_week": avg_week_repos,
        "total_active_subsystems": total_active_subsystems,
        "peak_active_subsystems_week": peak_week_subsystems,
        "peak_active_subsystems_month": peak_month_subsystems,
        "peak_active_subsystems_day": peak_day_subsystems,
        "avg_active_subsystems_week": avg_week_subsystems,
        "peak_day": peak_day_row,
    }

    inflection_obj = {
        **inflection,
        "status": inflection_status,
        "headline_multiplier": headline_multiplier,
        "pre_window": pre_summary,
        "post_window": post_summary,
        "quality_delta": {
            "test_touching_pct_delta": 0.0 if is_baseline_only else round(post_summary["test_touching_pct"] - pre_summary["test_touching_pct"], 2),
            "doc_touching_pct_delta": 0.0 if is_baseline_only else round(post_summary["doc_touching_pct"] - pre_summary["doc_touching_pct"], 2),
            "median_diff_lines_delta": 0.0 if is_baseline_only else round(post_summary["median_diff_lines"] - pre_summary["median_diff_lines"], 1),
            "deletion_refactor_ratio_delta": 0.0 if is_baseline_only else round(post_summary["deletion_refactor_ratio"] - pre_summary["deletion_refactor_ratio"], 3),
            "revert_rate_pct_delta": 0.0 if is_baseline_only else round(post_summary["revert_rate_pct"] - pre_summary["revert_rate_pct"], 2),
        },
    }

    period_comparison = build_period_comparison(
        window_config=window_config,
        comparison_summary=comparison_summary,
        l3=l3,
        overall_summary=overall_summary,
        overall_commit_cx=overall_commit_cx,
        overall_p90_diff=overall_p90_diff,
        total_active_subsystems=total_active_subsystems,
        use_subsystems_concurrency=use_subsystems_concurrency,
        is_baseline_only=is_baseline_only,
    )

    corporate_kpi = build_corporate_kpi(
        window_label=window_label,
        l3=l3,
        pre_summary=pre_summary,
        post_summary=post_summary,
        pre_commit_cx=pre_commit_cx,
        active_commit_cx=active_commit_cx,
        live_code_cx=live_code_cx,
        debt_hotspots=debt_hotspots,
        concurrency=concurrency_obj,
        quality_radar=quality_radar,
        period_comparison=period_comparison,
        inflection=inflection_obj,
    )

    personal_retro = build_personal_retro(
        public_share_safe=public_share_safe,
        chronotype_summary=chronotype_summary,
        l3=l3,
        overall_summary=overall_summary,
        pre_summary=pre_summary,
        post_summary=post_summary,
        pre_commit_cx=pre_commit_cx,
        active_commit_cx=active_commit_cx,
        live=live,
        debt_hotspots=debt_hotspots,
        daily_series=daily_series,
        streak=streak,
        concurrency=concurrency_obj,
        period_comparison=period_comparison,
        inflection=inflection_obj,
        quality_radar=quality_radar,
    )

    social_story = build_social_story(
        window_label=window_label,
        scope_profile=scope_profile,
        branding_label=branding_label,
        maestro_url=maestro_url,
        public_share_safe=public_share_safe,
        l3=l3,
        live=live,
        post_summary=post_summary,
        active_commit_cx=active_commit_cx,
        inflection=inflection_obj,
        period_comparison=period_comparison,
        concurrency=concurrency_obj,
        quality_radar=quality_radar,
        top_langs=top_langs,
        streak=streak,
    )

    crew_pulse = build_crew_pulse(
        story_meta=story_meta,
        l3=l3,
        inflection=inflection_obj,
        post_summary=post_summary,
        concurrency=concurrency_obj,
        quality_radar=quality_radar,
    )

    story: dict[str, Any] = {
        "meta": story_meta,
        "layers": telemetry["layers"],
        "period_comparison": period_comparison,
        "corporate_kpi": corporate_kpi,
        "personal_retro": personal_retro,
        "social_story": social_story,
        "baseline": {
            "label": baseline_label,
            "rate_commits_per_active_day": baseline_rate,
            "summary": baseline_summary,
        },
        "inflection": inflection_obj,
        "eras": eras,
        "orchestration_era_split": orchestration_era_split,
        "complexity_vector": {
            "commit_structural_overall": overall_commit_cx,
            "commit_structural_pre": pre_commit_cx,
            "commit_structural_post": post_commit_cx,
            "code_structural_live": live_code_cx,
            "trust_boundary_signals": {
                "reused_from_neckbeard_or_graph": live.get("trust_boundary_reuse", {
                    "neckbeard_ledgers_ingested": 0,
                    "neckbeard_trust_boundaries": 0,
                    "neckbeard_invariants": 0,
                    "graph_artifacts_ingested": 0,
                    "graph_nodes": 0,
                    "graph_edges": 0,
                }),
                "standalone_proxies": {
                    "shell_false_guards": live_code_cx.get("shell_false_guards", 0),
                    "shell_true_calls": live_code_cx.get("shell_true_calls", 0),
                    "unsafe_or_unwrap_hits": live_code_cx.get("unsafe_or_unwrap_hits", 0),
                    "ci_or_contract_files": live_code_cx.get("ci_or_contract_files", 0),
                },
            },
        },
        "quality_rubric": quality_rubric,
        "quality_radar": quality_radar,
        "crew_pulse": crew_pulse,
        "signature_metrics": signature_metrics,
        "benchmarks": {
            "fte_ic_commits_per_week_low": FTE_BENCHMARK_LOW,
            "fte_ic_commits_per_week_high": FTE_BENCHMARK_HIGH,
            "post_inflection_commits_per_week": round(post_commits_per_week, 1),
            "fte_range_low": fte_low,
            "fte_range_high": fte_high,
        },
        "concurrency": concurrency_obj,
        "flywheel": {
            "window_start": inflection_date,
            "post_harness_commits": post_harness_commits,
            "post_product_commits": post_product_commits,
            "downstream_per_harness_ratio": flywheel_ratio,
            "pre_break_contaminated": False,
        },
        "half_life": {
            "longest_streak": streak,
            "recent_30d_share_pct": recent_30_pct,
            "recent_45d_share_pct": recent_45_pct,
        },
        "chronotype": chronotype_summary,
        "monthly_series": monthly_series,
        "weekly_series": weekly_series,
        "top_repos": repos[:15],
        "top_languages": top_langs,
        "wrapped_chapters": wrapped_chapters,
    }

    story_sha = canonical_sha256(story)
    story["meta"]["metrics_story_sha256"] = story_sha
    return story


def render_kpi_csv(story: dict[str, Any]) -> str:
    """Render RFC-4180 flat KPI CSV for Corporate QBR / BI / spreadsheet drops (zero personal paths)."""
    meta = story["meta"]
    window_label = str(meta.get("window_label") or "All-Time")
    l3 = story["layers"]["solo_and_agent_deduped"]
    corp = story["corporate_kpi"]
    pc = story["period_comparison"]
    has_comp = bool(pc.get("has_comparison"))
    prior_w = pc.get("prior_window") or {}

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["metric", "current", "prior", "delta", "status", "unit", "window"])

    for row in corp.get("scorecard_rows", []):
        writer.writerow([
            row["kpi"],
            row["current"],
            row["prior"],
            row["delta"],
            row["status"],
            row.get("unit", ""),
            window_label,
        ])

    writer.writerow([
        "Verified Commits",
        str(l3.get("commits", 0)),
        str(prior_w.get("commits", "N/A")) if has_comp else "N/A",
        fmt_signed_pct(pc.get("commits_delta_pct")) if has_comp else "Baseline",
        corp["overall_status"],
        "commits",
        window_label,
    ])
    writer.writerow([
        "Strict Programming LOC Added",
        str(l3.get("programming_code_insertions", 0)),
        str(prior_w.get("programming_code_insertions", "N/A")) if has_comp else "N/A",
        fmt_ratio(pc.get("prog_loc_ratio")) if has_comp else "Baseline",
        "HEALTHY",
        "LOC",
        window_label,
    ])
    writer.writerow([
        "AI Co-Authored Lower Bound",
        f"{float(l3.get('co_authored_by_ai_pct', 0.0)):.1f}%",
        "N/A",
        corp["tool_roi_summary"]["label"],
        "ALERT" if corp["tool_roi_summary"]["verdict"] == "speed_at_quality_cost" else "HEALTHY",
        "% commits",
        window_label,
    ])
    writer.writerow([
        "Active Shipping Days",
        str(l3.get("active_days", 0)),
        str(prior_w.get("active_days", "N/A")) if has_comp else "N/A",
        f"{float(l3.get('active_day_density_pct', 0.0)):.1f}% density",
        "HEALTHY",
        "days",
        window_label,
    ])
    writer.writerow([
        "Quality Radar Alerts",
        str(story["quality_radar"]["alerts_count"]),
        "0 target",
        story["quality_radar"]["overall_status"],
        story["quality_radar"]["overall_status"],
        "alerts",
        window_label,
    ])
    return buf.getvalue()


def render_personal_journal_markdown(story: dict[str, Any]) -> str:
    """Render warm drop-in Markdown retrospective for Obsidian / Notion / Apple Notes."""
    meta = story["meta"]
    window_label = str(meta.get("window_label") or "All-Time")
    l3 = story["layers"]["solo_and_agent_deduped"]
    live = story["layers"]["solo_ownership_split"]["owned_live_codebase_snapshot"]
    pr = story["personal_retro"]
    sust = pr["sustainability_gauge"]
    bests = pr["personal_bests"]
    craft = pr["craft_growth"]
    pc = story["period_comparison"]
    date_range = meta.get("date_range") or {}

    lines: list[str] = [
        f"# Personal Engineering Retrospective — {window_label}",
        "",
    ]
    if pr.get("local_only_banner"):
        lines.extend([
            f"> **Local Only:** {pr['local_only_banner']}",
            "",
        ])

    lines.extend([
        f"- **Date Range:** `{date_range.get('start') or 'N/A'}` to `{date_range.get('end') or 'N/A'}` ({l3.get('active_days', 0)} active day(s))",
        f"- **Builder Archetype:** **{pr['archetype']}** — {pr['archetype_detail']['tagline']}",
        f"- **Delivery Health:** `{story['quality_radar']['overall_status']}` · **Sustainability:** `{sust['status']}`",
        f"- **Generated With:** {meta['branding_label']}" + (f" ({meta['maestro_url']})" if meta.get("maestro_url") else ""),
        "",
        "## Wins & Highlights",
        "",
        f"- **Verified Output:** {fmt_int(l3.get('commits', 0))} commits adding {fmt_int(l3.get('programming_code_insertions', 0))} strict programming LOC ({fmt_compact(live.get('programming_code_lines', 0))} surviving live LOC).",
    ])

    if pc.get("has_comparison") and pc.get("commits_per_active_day_ratio") is not None:
        lines.append(
            f"- **Period Pace ({pc['period_label']}):** {pc['current_window']['commits_per_active_day']:.1f} commits/active-day "
            f"vs. {pc['prior_window']['commits_per_active_day']:.1f} prior ({fmt_signed_pct(pc['commits_per_active_day_delta_pct'])}, {fmt_ratio(pc['commits_per_active_day_ratio'])})."
        )
    elif story["inflection"]["status"] != "baseline_only":
        lines.append(
            f"- **Inflection Trajectory:** {story['inflection']['headline_multiplier']:.1f}× over your 1.0× self-baseline "
            f"({story['inflection']['pre_window']['commits_per_active_day']:.1f} -> {story['inflection']['post_window']['commits_per_active_day']:.1f} commits/active-day)."
        )
    else:
        lines.append(
            f"- **Baseline Cadence:** {story['baseline']['rate_commits_per_active_day']:.1f} commits/active-day established cleanly."
        )

    if bests.get("busiest_day"):
        bd = bests["busiest_day"]
        lines.append(f"- **Busiest Day:** `{bd['date']}` with {bd['commits']} commits ({fmt_compact(bd['programming_code_insertions'])} strict LOC added).")
    st_info = bests["longest_streak"]
    if st_info.get("days", 0) > 0:
        lines.append(f"- **Longest Shipping Streak:** {st_info['days']} day(s) (`{st_info['start']}` to `{st_info['end']}`).")
    if bests.get("top_languages"):
        lang_str = ", ".join(f"{row['language']} ({row['share_pct']:.0f}%)" for row in bests["top_languages"][:3])
        lines.append(f"- **Top Languages:** {lang_str}.")
    if bests.get("biggest_cleanup_day"):
        cd = bests["biggest_cleanup_day"]
        lines.append(f"- **Biggest Cleanup / Refactor Day:** `{cd['date']}` ({fmt_int(cd['lines_deleted'])} lines pruned; overall deletion/refactor ratio {bests['deletion_refactor_ratio']:.2f}).")
    pp = bests["parallel_peak"]
    lines.append(f"- **Parallel Peak:** {pp['value']} {pp['unit']} (peak single day: {pp['peak_day_value']}).")

    lines.extend([
        "",
        "## Energy & Sustainability Check",
        "",
        f"- **Gauge Status:** `{sust['status']}`",
        f"- **Late-Night Commits (22:00–04:59):** {sust['late_night_pct']:.1f}%",
        f"- **Weekend Commits (Sat/Sun):** {sust['weekend_pct']:.1f}%",
        f"- **Longest Streak:** {sust['longest_streak_days']} day(s) · **Active-Day Density:** {sust['active_day_density_pct']:.1f}%",
        f"- **Coaching Note:** {sust['note']}",
        "",
        "## Craft Evolution",
        "",
        f"- **Comparison Basis:** {craft['period_label']}",
        f"- **Test Discipline:** {craft['test_discipline']['current_pct']:.1f}%"
        + (f" ({fmt_signed_pts(craft['test_discipline']['delta_pts'])}, trend: {craft['test_discipline']['trend']})" if craft['test_discipline']['delta_pts'] is not None else " (baseline)"),
        f"- **Vertical Slices (Source + Tests Together):** {craft['vertical_slices']['current_pct']:.1f}%"
        + (f" ({fmt_signed_pts(craft['vertical_slices']['delta_pts'])}, trend: {craft['vertical_slices']['trend']})" if craft['vertical_slices']['delta_pts'] is not None else " (baseline)"),
        f"- **Diff Tightness (Median LOC):** {craft['diff_tightness']['current_median_loc']:.0f} LOC"
        + (f" ({fmt_signed_pct(craft['diff_tightness']['delta_pct'])}, trend: {craft['diff_tightness']['trend']})" if craft['diff_tightness']['delta_pct'] is not None else " (baseline)"),
        f"- **Statically Typed Stack Share:** {craft['typed_share_pct']:.1f}%",
        f"- **Takeaway:** {craft['summary']}",
        "",
        "## Top 5 Things to Tidy Next",
        "",
    ])

    if pr["tidy_checklist"]:
        for item in pr["tidy_checklist"]:
            lines.append(f"- [ ] **{item['target']}** — {item['detail']} -> {item['action']}")
    else:
        lines.append("- [ ] No oversized modules, missing CI workflows, or complexity hotspots flagged — keep shipping clean vertical slices!")

    lines.extend([
        "",
        "## Next-Period Goals",
        "",
        "- [ ] **Craft Goal:** Keep median diff size lean and raise vertical-slice test coverage.",
        "- [ ] **Debt Paydown:** Close at least 2 items from the Top 5 Tidy list above.",
        "- [ ] **Sustainability:** Protect offline rest days and avoid unnecessary late-night shipping sprints.",
        "- [ ] **Reflection Prompt:** *Which workflow habit or tool gave the cleanest leverage without adding complexity?*",
        "",
    ])
    return "\n".join(lines)


def render_methodology_markdown(story: dict[str, Any]) -> str:
    meta = story["meta"]
    l1 = story["layers"]["raw_all_repos"]
    l2 = story["layers"]["deduped_all_commits"]
    l3 = story["layers"]["solo_and_agent_deduped"]
    l4 = story["layers"]["solo_ownership_split"]
    inf = story["inflection"]
    pre = inf["pre_window"]
    post = inf["post_window"]
    radar = story.get("quality_radar", {})
    pulse = story.get("crew_pulse", {})
    pc = story.get("period_comparison", {})
    lines = [
        "# PaceMaker Verification Methodology & Audit Receipts",
        "",
        f"- **Schema Version:** `{meta.get('schema_version')}` · **Style:** `{meta.get('style')}` · **Window:** `{meta.get('window_label')}` (`{meta.get('window_preset')}`)",
        f"- **Snapshot Cutoff (UTC):** `{meta.get('snapshot_cutoff_utc')}`",
        f"- **Scope Profile:** `{meta.get('scope_profile')}` · **Author Mode:** `{meta.get('author_mode', 'solo')}` · **Audience Mode:** `{meta.get('audience')}`",
        f"- **Public Share Safe:** `{meta.get('public_share_safe')}` · **Branding:** `{meta.get('branding_label')}`",
        f"- **Quality Radar Status:** `{radar.get('overall_status', 'HEALTHY')}` ({radar.get('alerts_count', 0)} alert(s))",
        f"- **Crew Pulse Envelope:** `{pulse.get('envelope', '')}`",
        f"- **Source Telemetry SHA-256:** `{meta.get('source_telemetry_sha256')}`",
        f"- **Source Manifest SHA-256:** `{meta.get('source_manifest_sha256')}`",
        f"- **Metrics Story SHA-256:** `{meta.get('metrics_story_sha256')}`",
        "",
        "## 4 Transparency Layers",
        "",
        f"1. **Layer 1 (Raw All Repos):** {fmt_int(l1['commits'])} commits across {l1['discovered_checkouts']} checkouts.",
        f"2. **Layer 2 (Deduped Canonical):** {fmt_int(l2['commits'])} unique commits across {l2['canonical_repos']} canonical repos.",
        f"3. **Layer 3 (Primary Solo + Agent):** {fmt_int(l3['commits'])} commits ({fmt_int(l3['programming_code_insertions'])} strict programming LOC inserted; {fmt_int(l3['code_insertions'])} broad LOC).",
        f"4. **Layer 4 (Owned vs. Forks + Live HEAD):** {fmt_int(l4['solo_in_owned_repos']['commits'])} owned + {fmt_int(l4['solo_in_upstream_oss_forks']['commits'])} fork commits; {fmt_int(l4['owned_live_codebase_snapshot']['programming_code_lines'])} strict live programming LOC.",
        "",
    ]

    if pc.get("has_comparison"):
        cw = pc["current_window"]
        pw = pc["prior_window"]
        lines.extend([
            f"## Period-over-Period Comparison ({pc.get('period_label')})",
            "",
            f"- **Current Window:** `{cw.get('since')}` to `{cw.get('until')}` ({cw.get('commits')} commits, {cw.get('commits_per_active_day'):.2f}/active-day)",
            f"- **Prior Window:** `{pw.get('since')}` to `{pw.get('until')}` ({pw.get('commits')} commits, {pw.get('commits_per_active_day'):.2f}/active-day)",
            f"- **Pace Ratio / Delta:** {fmt_ratio(pc.get('commits_per_active_day_ratio'))} ({fmt_signed_pct(pc.get('commits_per_active_day_delta_pct'))})",
            f"- **Test-Touching Delta:** {fmt_signed_pts(pc.get('test_touching_delta_pts'))} · **Vertical Slice Delta:** {fmt_signed_pts(pc.get('vertical_slice_delta_pts'))}",
            f"- **Median Diff Delta:** {fmt_signed_pct(pc.get('median_diff_delta_pct'))} · **Revert Rate Delta:** {fmt_signed_pts(pc.get('revert_rate_delta_pts'), decimals=2)}",
            "",
        ])

    lines.extend([
        "## Inflection & Quality Guardrails",
        "",
        f"- **Inflection Status:** `{inf.get('status')}` · **Detected Changepoint Date:** `{inf.get('date')}` (`{inf.get('method')}`)",
        f"- **Baseline Rate (`1.0x`):** {story['baseline']['rate_commits_per_active_day']:.2f} commits/active-day",
        f"- **Post-Inflection Rate:** {post['commits_per_active_day']:.2f} commits/active-day (**{inf['headline_multiplier']:.2f}x**)",
        f"- **Test-Touching %:** {pre['test_touching_pct']:.1f}% -> {post['test_touching_pct']:.1f}%",
        f"- **Median Diff Size:** {pre['median_diff_lines']:.1f} -> {post['median_diff_lines']:.1f} LOC",
        f"- **Doc-Touching %:** {pre['doc_touching_pct']:.1f}% -> {post['doc_touching_pct']:.1f}%",
        f"- **Deletion/Refactor Ratio:** {pre['deletion_refactor_ratio']:.3f} -> {post['deletion_refactor_ratio']:.3f}",
        f"- **Revert Rate:** {pre['revert_rate_pct']:.2f}% -> {post['revert_rate_pct']:.2f}%",
        "",
        "## Precision Disclosures",
        "",
        *[f"- {d}" for d in meta.get("precision_disclosures", [])],
        "",
    ])
    return "\n".join(lines)


def run_self_test() -> None:
    """Self-test baseline anchoring, changepoint detection, quality deltas, window-isolated flywheel, and 10 Wrapped chapters."""
    events: list[dict[str, Any]] = []
    daily: list[dict[str, Any]] = []
    monthly_counts: dict[str, dict[str, Any]] = {}

    # 10 pre-inflection baseline days (2 commits/day)
    for idx in range(10):
        d = (datetime.date(2026, 1, 1) + datetime.timedelta(days=idx * 2)).isoformat()
        m = d[:7]
        daily.append({"date": d, "commits": 2, "active_repos_count": 1})
        for j in range(2):
            events.append({
                "date": d, "month": m, "repo": "core-app", "is_owned": True,
                "has_ai": idx >= 5, "orch": [], "prog_ins": 40, "prog_del": 10,
                "touches_test": (j == 0), "touches_doc": False, "is_revert": False,
            })
        mr = monthly_counts.setdefault(m, {"month": m, "solo_commits": 0, "active_days": 0, "programming_code_insertions": 0, "code_insertions": 0, "ai_co_authored": 0, "active_repos_count": 1})
        mr["solo_commits"] += 2
        mr["active_days"] += 1
        mr["programming_code_insertions"] += 80
        mr["code_insertions"] += 90

    # 10 post-inflection days (12 commits/day -> 6.0x step-change!)
    for idx in range(10):
        d = (datetime.date(2026, 3, 1) + datetime.timedelta(days=idx)).isoformat()
        m = d[:7]
        daily.append({"date": d, "commits": 12, "active_repos_count": 4})
        for j in range(12):
            events.append({
                "date": d, "month": m, "repo": f"product-{j % 4}", "is_owned": True,
                "is_merge": False, "has_ai": True,
                "orch": ["crew", "maestro"] if (idx >= 5 and j < 2) else (["maestro"] if j < 2 else []),
                "prog_ins": 60, "prog_del": 18, "files_touched": 3, "distinct_dirs": 2,
                "is_vertical_slice": (j % 2 == 0),
                "touches_test": (j % 2 == 0), "touches_doc": (j % 4 == 0), "is_revert": False,
            })
        mr = monthly_counts.setdefault(m, {"month": m, "solo_commits": 0, "active_days": 0, "programming_code_insertions": 0, "code_insertions": 0, "ai_co_authored": 0, "active_repos_count": 4})
        mr["solo_commits"] += 12
        mr["active_days"] += 1
        mr["programming_code_insertions"] += 720
        mr["code_insertions"] += 800
        mr["ai_co_authored"] += 12

    monthly = []
    for k in sorted(monthly_counts.keys()):
        row = monthly_counts[k]
        row["commits_per_active_day"] = round(row["solo_commits"] / row["active_days"], 2)
        row["ai_co_authored_pct"] = round(100.0 * row["ai_co_authored"] / row["solo_commits"], 2)
        monthly.append(row)

    synth_telemetry = {
        "schema_version": SCHEMA_VERSION,
        "snapshot_cutoff_utc": "2026-03-11T00:00:00Z",
        "privacy_policy": {"mode": "auto", "private_repos_redacted": 1},
        "workspace_inventory": {"discovered_git_checkouts": 5, "canonical_repos_total": 4},
        "layers": {
            "raw_all_repos": {"discovered_checkouts": 5, "commits": 160},
            "deduped_all_commits": {"canonical_repos": 4, "commits": 140},
            "solo_and_agent_deduped": {
                "commits": 140,
                "solo_human_commits": 140,
                "agent_authored_commits": 0,
                "co_authored_by_ai_commits": 130,
                "co_authored_by_ai_pct": 92.86,
                "active_days": 20,
                "calendar_days": 70,
                "active_day_density_pct": 28.57,
                "date_start": "2026-01-01",
                "date_end": "2026-03-10",
                "active_repos_count": 4,
                "programming_code_insertions": 8000,
                "programming_code_deletions": 2360,
                "code_insertions": 8900,
                "code_deletions": 2500,
            },
            "solo_ownership_split": {
                "solo_in_owned_repos": {"commits": 140},
                "solo_in_upstream_oss_forks": {"commits": 0},
                "owned_live_codebase_snapshot": {
                    "programming_code_lines": 5640,
                    "code_lines": 6400,
                    "by_language": [{"language": "Python", "files": 20, "code_lines": 5640, "is_programming": True}],
                },
            },
        },
        "chronotype": {
            "by_hour": [{"hour": h, "commits": 50 if h == 15 else 3} for h in range(24)],
            "by_weekday": [{"weekday": w, "commits": 20} for w in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")],
        },
        "monthly_series": monthly,
        "daily_series": daily,
        "repos": [{"display_name": "product-0", "commits": 40, "is_owned_repo": True}],
        "commit_events": events,
        "verification": {"telemetry_sha256": "a" * 64},
    }
    synth_manifest = {
        "repos": [{"canonical_repo": "SecretClientRepo", "display_name": "Private Project 01 (Python)", "visibility": "private_or_unverified"}],
        "verification": {"manifest_sha256": "b" * 64},
    }

    # --- Case 1: Multi-repo social style + 6.0x inflection + maestro_detected + privacy leak verification ---
    story = compute_metrics_story(synth_telemetry, synth_manifest, style="social")
    assert story["meta"]["schema_version"] == "3.0.0"
    assert story["meta"]["style"] == "social"
    assert story["meta"]["audience"] == "executive"
    assert story["meta"]["window_preset"] == "all-time"
    assert story["meta"]["window_label"] == "All-Time"
    assert story["meta"]["maestro_detected"] is True
    assert story["meta"]["public_share_safe"] is True
    assert story["meta"]["branding_label"] == "Built with Crew · PaceMaker + Maestro"
    assert story["meta"]["maestro_url"] == "https://runmaestro.ai"
    assert story["meta"]["scope_profile"] == "few-repos"
    assert story["period_comparison"]["has_comparison"] is False
    assert story["period_comparison"]["fallback_mode"] == "intra_window_era"
    assert story["inflection"]["status"] == "inflection_detected"
    assert story["inflection"]["date"] == "2026-03-01", f"Expected changepoint 2026-03-01, got {story['inflection']['date']}"
    assert story["inflection"]["headline_multiplier"] == 6.0, f"Expected 6.0x, got {story['inflection']['headline_multiplier']}"
    assert story["flywheel"]["pre_break_contaminated"] is False
    assert story["flywheel"]["post_harness_commits"] == 20
    assert story["flywheel"]["post_product_commits"] == 100
    assert story["flywheel"]["downstream_per_harness_ratio"] == 5.0
    assert len(story["wrapped_chapters"]) == 10
    assert len(story["meta"]["metrics_story_sha256"]) == 64
    assert story["orchestration_era_split"]["pure_orchestrator"]["commits"] == 10
    assert story["orchestration_era_split"]["crew_plus_orchestrator"]["commits"] == 10
    assert story["complexity_vector"]["commit_structural_post"]["vertical_slice_pct"] == 50.0
    assert story["complexity_vector"]["commit_structural_post"]["cross_subsystem_2plus_pct"] == 100.0
    assert len(story["quality_rubric"]["dimensions"]) == 5
    assert story["quality_radar"]["overall_status"] == "HEALTHY"
    assert story["quality_radar"]["signals"]["harness_roi_verdict"]["status"] == "positive_both"
    assert story["crew_pulse"]["envelope"].startswith("[PACEMAKER-PULSE ")

    # Social story assertions: 5-6 concise cards <=45 words, zero hashes, zero git plumbing
    social = story["social_story"]
    assert 5 <= len(social["cards"]) <= 6
    hex64_re = re.compile(r"\b[0-9a-f]{64}\b", re.I)
    plumbing_re = re.compile(r"\b(?:sha-256|numstat|worktree|deduped|git log|layer 3)\b", re.I)
    assert not hex64_re.search(social["headline"])
    assert not plumbing_re.search(social["headline"])
    for card in social["cards"]:
        wc = len(card["copy"].split())
        assert wc <= 45, f"Social card {card['id']} exceeded 45 words ({wc}): {card['copy']}"
        assert not hex64_re.search(card["copy"]), f"Hash leaked in social card {card['id']}"
        assert not plumbing_re.search(card["copy"]), f"Git plumbing leaked in social card {card['id']}: {card['copy']}"

    story_json_text = json.dumps(story, ensure_ascii=False)
    assert "SecretClientRepo" not in story_json_text, "Private repo name leaked into metrics_story.json!"
    md = render_methodology_markdown(story)
    assert "Metrics Story SHA-256" in md
    assert "SecretClientRepo" not in md, "Private repo name leaked into methodology.md!"

    # --- Case 2: Quarterly corporate style + QoQ period_comparison + debt_hotspots register + --csv-out ---
    q4_events = []
    q4_daily = []
    for idx in range(10):
        d = (datetime.date(2026, 10, 5) + datetime.timedelta(days=idx * 5)).isoformat()
        q4_daily.append({
            "date": d,
            "commits": 6,
            "programming_code_insertions": 300,
            "programming_code_deletions": 90,
            "active_repos_count": 3,
            "active_subsystems_count": 5,
        })
        for j in range(6):
            q4_events.append({
                "date": d,
                "week": f"2026-W{41 + idx}",
                "month": d[:7],
                "repo": f"service-{j % 3}",
                "is_owned": True,
                "is_merge": False,
                "has_ai": j < 4,
                "orch": ["crew"] if j == 0 else [],
                "prog_ins": 50,
                "prog_del": 15,
                "files_touched": 3,
                "distinct_dirs": 2,
                "is_vertical_slice": (j < 2),
                "touches_test": (j < 3),
                "touches_doc": (j == 0),
                "is_revert": False,
            })

    q4_telemetry = {
        "schema_version": SCHEMA_VERSION,
        "snapshot_cutoff_utc": "2026-12-31T23:59:59Z",
        "meta": {"schema_version": SCHEMA_VERSION, "privacy_mode": "internal", "public_share_safe": False, "maestro_detected": False},
        "window_config": {
            "preset": "quarterly",
            "since": "2026-10-01",
            "until": "2026-12-31",
            "calendar_days": 92,
            "comparison_mode": "prior_period",
            "comparison_since": "2026-07-01",
            "comparison_until": "2026-09-30",
            "comparison_calendar_days": 92,
        },
        "comparison_summary": {
            "has_data": True,
            "commits": 40,
            "active_days": 10,
            "commits_per_active_day": 4.0,
            "commits_per_calendar_week": 3.04,
            "programming_code_insertions": 2000,
            "programming_code_deletions": 400,
            "test_touching_pct": 35.8,
            "vertical_slice_pct": 20.0,
            "median_diff_lines": 100.0,
            "p90_diff_lines": 220.0,
            "revert_rate_pct": 2.5,
            "active_repos_count": 2,
            "active_subsystems_count": 3,
            "cross_subsystem_2plus_pct": 40.0,
            "doc_touching_pct": 10.0,
        },
        "privacy_policy": {"mode": "internal", "privacy_mode": "internal", "public_share_safe": False, "private_repos_redacted": 0},
        "workspace_inventory": {"discovered_git_checkouts": 3, "canonical_repos_total": 3},
        "layers": {
            "raw_all_repos": {"discovered_checkouts": 3, "commits": 60},
            "deduped_all_commits": {"canonical_repos": 3, "commits": 60},
            "solo_and_agent_deduped": {
                "commits": 60,
                "solo_human_commits": 60,
                "agent_authored_commits": 0,
                "co_authored_by_ai_commits": 40,
                "co_authored_by_ai_pct": 66.67,
                "orchestration_marked_commits": 10,
                "orchestration_marker_counts": {"crew": 10},
                "active_days": 10,
                "calendar_days": 92,
                "active_day_density_pct": 10.87,
                "date_start": "2026-10-05",
                "date_end": "2026-11-19",
                "active_repos_count": 3,
                "active_subsystems_count": 5,
                "programming_code_insertions": 3000,
                "programming_code_deletions": 900,
                "code_insertions": 3200,
                "code_deletions": 950,
                "test_touching_pct": 50.0,
                "doc_touching_pct": 16.67,
                "revert_rate_pct": 0.0,
                "median_diff_lines": 65.0,
                "p90_diff_lines": 90.0,
                "maestro_detected": False,
            },
            "solo_ownership_split": {
                "solo_in_owned_repos": {"commits": 60},
                "solo_in_upstream_oss_forks": {"commits": 0},
                "owned_live_codebase_snapshot": {
                    "programming_code_lines": 9200,
                    "code_lines": 10500,
                    "by_language": [
                        {"language": "TypeScript", "files": 30, "code_lines": 6200, "is_programming": True},
                        {"language": "Python", "files": 12, "code_lines": 3000, "is_programming": True},
                    ],
                    "code_complexity": {
                        "prod_files_analyzed": 42,
                        "prod_non_empty_lines": 8000,
                        "decisions": 400,
                        "functions": 250,
                        "deep_nested_lines": 120,
                        "systems_ops": 75,
                        "decision_density_per_kloc": 50.0,
                        "avg_lines_per_function": 32.0,
                        "deep_nesting_rate_pct": 1.5,
                        "systems_ops_per_kloc": 9.4,
                    },
                    "debt_hotspots": {
                        "oversized_files": [
                            {"repo_display": "service-0", "file": "src/engine/big_router.ts", "prod_lines": 1620, "language": "TypeScript"},
                        ],
                        "oversized_files_total_count": 1,
                        "repos_missing_ci": ["service-2"],
                        "doc_to_code_sprawl_repos": [
                            {"repo_display": "service-1", "md_files": 24, "prod_files": 4, "ratio": 6.0},
                        ],
                    },
                },
            },
        },
        "chronotype": {
            "by_hour": [{"hour": h, "commits": 30 if h in (10, 14) else 0} for h in range(24)],
            "by_weekday": [{"weekday": w, "commits": 12 if w in ("Mon", "Tue", "Wed", "Thu", "Fri") else 0} for w in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")],
        },
        "monthly_series": [
            {"month": "2026-10", "solo_commits": 36, "active_days": 6, "commits_per_active_day": 6.0, "active_repos_count": 3, "active_subsystems_count": 5},
            {"month": "2026-11", "solo_commits": 24, "active_days": 4, "commits_per_active_day": 6.0, "active_repos_count": 3, "active_subsystems_count": 5},
        ],
        "weekly_series": [{"week": "2026-W41", "commits": 12, "active_days": 2, "active_repos_count": 3, "active_subsystems_count": 5}],
        "daily_series": q4_daily,
        "repos": [{"display_name": "service-0", "commits": 20, "is_owned_repo": True}],
        "commit_events": q4_events,
        "verification": {"telemetry_sha256": "d" * 64},
    }

    corp_story = compute_metrics_story(q4_telemetry, synth_manifest, style="corporate")
    assert corp_story["meta"]["style"] == "corporate"
    assert corp_story["meta"]["audience"] == "technical"
    assert corp_story["meta"]["window_label"] == "Q4 2026"
    assert corp_story["meta"]["maestro_detected"] is False
    assert corp_story["meta"]["branding_label"] == "Built with Crew · PaceMaker"
    assert corp_story["meta"]["maestro_url"] is None
    assert corp_story["meta"]["public_share_safe"] is False

    pc = corp_story["period_comparison"]
    assert pc["has_comparison"] is True
    assert pc["period_label"] == "QoQ"
    assert pc["commits_ratio"] == 1.5
    assert pc["commits_delta_pct"] == 50.0
    assert pc["commits_per_active_day_ratio"] == 1.5
    assert pc["commits_per_active_day_delta_pct"] == 50.0
    assert pc["commits_per_calendar_week_ratio"] == 1.5
    assert pc["prog_loc_ratio"] == 1.5
    assert pc["test_touching_delta_pts"] == 14.2
    assert pc["vertical_slice_delta_pts"] == 13.3
    assert pc["median_diff_delta_pct"] == -35.0
    assert pc["revert_rate_delta_pts"] == -2.5
    assert pc["concurrency_delta"] == 1

    ck = corp_story["corporate_kpi"]
    assert len(ck["scorecard_rows"]) == 7
    assert any(r["category"] == "Modularity / Oversized Module" and r["severity"] == "HIGH" for r in ck["risk_and_debt_register"])
    assert any(r["category"] == "CI / Automated Verification" for r in ck["risk_and_debt_register"])
    assert any(r["category"] == "Documentation-to-Code Sprawl" for r in ck["risk_and_debt_register"])
    assert ck["tool_roi_summary"]["verdict"] == "positive_both"
    assert ck["tool_roi_summary"]["quality_preserved"] is True

    # Test CSV output & symlink refusal
    with tempfile.TemporaryDirectory(prefix="pacemaker-csv-test-") as td:
        csv_path = pathlib.Path(td) / "kpi_summary.csv"
        csv_text = render_kpi_csv(corp_story)
        write_text_atomic(csv_path, csv_text)
        rows = list(csv.reader(io.StringIO(csv_path.read_text(encoding="utf-8"))))
        assert rows[0] == ["metric", "current", "prior", "delta", "status", "unit", "window"]
        assert len(rows) >= 12
        assert str(pathlib.Path.home()) not in csv_text

        sym_path = pathlib.Path(td) / "evil-link.csv"
        sym_path.symlink_to(csv_path)
        refused = False
        try:
            write_text_atomic(sym_path, "bad")
        except RuntimeError:
            refused = True
        assert refused, "Expected symlink write refusal!"

    # --- Case 3: Personal style + BURNOUT_RISK sustainability gauge + tidy checklist + --journal-out ---
    pers_telemetry = json.loads(json.dumps(q4_telemetry))
    pers_telemetry["privacy_policy"] = {"mode": "local", "privacy_mode": "local", "public_share_safe": False, "private_repos_redacted": 0}
    pers_telemetry["meta"]["public_share_safe"] = False
    pers_telemetry["chronotype"] = {
        "by_hour": [{"hour": h, "commits": 25 if h in (23, 1) else (10 if h == 15 else 0)} for h in range(24)],
        "by_weekday": [{"weekday": w, "commits": 22 if w in ("Sat", "Sun") else 4} for w in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")],
    }
    pers_story = compute_metrics_story(pers_telemetry, synth_manifest, style="personal")
    assert pers_story["meta"]["style"] == "personal"
    assert pers_story["meta"]["audience"] == "executive"
    pr = pers_story["personal_retro"]
    assert pr["local_only_banner"] == "Personal Local Copy — Switch to --style social Before Sharing"
    assert pr["sustainability_gauge"]["status"] == "BURNOUT_RISK"
    assert pr["sustainability_gauge"]["late_night_pct"] > 50.0
    assert pr["sustainability_gauge"]["weekend_pct"] > 50.0
    assert pr["archetype"] == "Weekend Maker"
    assert pr["craft_growth"]["typed_share_pct"] == 67.4
    assert pr["craft_growth"]["diff_tightness"]["trend"] == "tighter"
    assert len(pr["tidy_checklist"]) == 3
    assert "big_router.ts" in pr["tidy_checklist"][0]["target"]

    with tempfile.TemporaryDirectory(prefix="pacemaker-journal-test-") as td:
        journal_path = pathlib.Path(td) / "personal_retrospective.md"
        journal_md = render_personal_journal_markdown(pers_story)
        write_text_atomic(journal_path, journal_md)
        txt = journal_path.read_text(encoding="utf-8")
        for required_heading in (
            "# Personal Engineering Retrospective — Q4 2026",
            "Personal Local Copy — Switch to --style social Before Sharing",
            "## Wins & Highlights",
            "## Energy & Sustainability Check",
            "## Craft Evolution",
            "## Top 5 Things to Tidy Next",
            "## Next-Period Goals",
        ):
            assert required_heading in txt, f"Missing journal section: {required_heading}"

    # --- Case 4: Backward compatibility (2.0.0-shaped single-repo baseline_only + zero-division safety + .pacemaker.json) ---
    single_telemetry = {
        "schema_version": "2.0.0",
        "snapshot_cutoff_utc": "2026-02-05T00:00:00Z",
        "privacy_policy": {"mode": "auto", "private_repos_redacted": 1},
        "workspace_inventory": {"discovered_git_checkouts": 1, "canonical_repos_total": 1},
        "layers": {
            "raw_all_repos": {"discovered_checkouts": 1, "commits": 3},
            "deduped_all_commits": {"canonical_repos": 1, "commits": 3},
            "solo_and_agent_deduped": {
                "commits": 3,
                "solo_human_commits": 3,
                "agent_authored_commits": 0,
                "co_authored_by_ai_commits": 0,
                "co_authored_by_ai_pct": 0.0,
                "active_days": 3,
                "calendar_days": 3,
                "active_day_density_pct": 100.0,
                "date_start": "2026-02-02",
                "date_end": "2026-02-04",
                "active_repos_count": 1,
                "active_subsystems_count": 3,
                "programming_code_insertions": 1100,
                "programming_code_deletions": 20,
                "code_insertions": 1120,
                "code_deletions": 20,
            },
            "solo_ownership_split": {
                "solo_in_owned_repos": {"commits": 3},
                "solo_in_upstream_oss_forks": {"commits": 0},
                "owned_live_codebase_snapshot": {
                    "programming_code_lines": 1080,
                    "code_lines": 1100,
                    "by_language": [{"language": "Python", "files": 3, "code_lines": 1080, "is_programming": True}],
                    "code_complexity": {
                        "prod_files_analyzed": 2,
                        "prod_non_empty_lines": 200,
                        "decisions": 30,
                        "functions": 3,
                        "deep_nested_lines": 50,
                        "systems_ops": 2,
                        "decision_density_per_kloc": 150.0,
                        "avg_lines_per_function": 66.7,
                        "deep_nesting_rate_pct": 25.0,
                        "systems_ops_per_kloc": 10.0,
                    },
                },
            },
        },
        "chronotype": {
            "by_hour": [{"hour": h, "commits": 3 if h == 11 else 0} for h in range(24)],
            "by_weekday": [{"weekday": w, "commits": 1 if w in ("Mon", "Tue", "Wed") else 0} for w in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")],
        },
        "monthly_series": [{"month": "2026-02", "solo_commits": 3, "active_days": 3, "commits_per_active_day": 1.0, "active_repos_count": 1, "active_subsystems_count": 3}],
        "weekly_series": [{"week": "2026-W06", "commits": 3, "active_days": 3, "active_repos_count": 1, "active_subsystems_count": 3}],
        "daily_series": [
            {"date": "2026-02-02", "commits": 1, "active_repos_count": 1, "active_subsystems_count": 1},
            {"date": "2026-02-03", "commits": 1, "active_repos_count": 1, "active_subsystems_count": 2},
            {"date": "2026-02-04", "commits": 1, "active_repos_count": 1, "active_subsystems_count": 1},
        ],
        "repos": [{"display_name": "Private Project 01 (Python)", "commits": 3, "is_owned_repo": True}],
        "commit_events": [
            {"date": "2026-02-02", "week": "2026-W06", "month": "2026-02", "repo": "Private Project 01 (Python)", "is_owned": True, "is_merge": False, "has_ai": False, "orch": [], "prog_ins": 550, "prog_del": 10, "files_touched": 2, "distinct_dirs": 1, "is_vertical_slice": False, "touches_test": False, "touches_doc": False, "is_revert": False},
            {"date": "2026-02-03", "week": "2026-W06", "month": "2026-02", "repo": "Private Project 01 (Python)", "is_owned": True, "is_merge": False, "has_ai": False, "orch": [], "prog_ins": 520, "prog_del": 10, "files_touched": 2, "distinct_dirs": 2, "is_vertical_slice": True, "touches_test": True, "touches_doc": False, "is_revert": False},
            {"date": "2026-02-04", "week": "2026-W06", "month": "2026-02", "repo": "Private Project 01 (Python)", "is_owned": True, "is_merge": False, "has_ai": False, "orch": [], "prog_ins": 30, "prog_del": 0, "files_touched": 1, "distinct_dirs": 1, "is_vertical_slice": False, "touches_test": False, "touches_doc": False, "is_revert": True},
        ],
        "verification": {"telemetry_sha256": "c" * 64},
    }
    single_story = compute_metrics_story(single_telemetry, synth_manifest, audience="executive")
    assert single_story["meta"]["scope_profile"] == "single-repo"
    assert single_story["meta"]["public_share_safe"] is True
    assert single_story["personal_retro"]["local_only_banner"] is None
    assert single_story["concurrency"]["primary_mode"] == "subsystems"
    assert single_story["concurrency"]["peak_active_subsystems_week"] == 3
    assert single_story["inflection"]["status"] == "baseline_only"
    assert single_story["inflection"]["headline_multiplier"] == 1.0
    assert single_story["period_comparison"]["has_comparison"] is False
    assert single_story["period_comparison"]["fallback_mode"] == "baseline_only"
    assert single_story["quality_radar"]["overall_status"] == "ALERT"
    assert single_story["corporate_kpi"]["overall_status"] == "ALERT"
    assert single_story["quality_radar"]["signals"]["diff_bloat_signal"]["status"] == "alert"
    assert single_story["quality_radar"]["signals"]["revert_rate_signal"]["status"] == "alert"
    assert single_story["quality_radar"]["signals"]["complexity_health"]["decomposition_targets_flagged"] is True
    assert single_story["quality_radar"]["signals"]["harness_roi_verdict"]["status"] == "baseline_only"
    assert any(h["persona"] == "NeckBeard" for h in single_story["crew_pulse"]["recommended_handoffs"])
    assert any(h["persona"] == "EdgeLord" for h in single_story["crew_pulse"]["recommended_handoffs"])

    # Zero-division guard test: comparison_summary with prior prog_ins=0 & median_diff=0
    zero_div_telemetry = json.loads(json.dumps(q4_telemetry))
    zero_div_telemetry["comparison_summary"]["programming_code_insertions"] = 0
    zero_div_telemetry["comparison_summary"]["median_diff_lines"] = 0.0
    zero_div_story = compute_metrics_story(zero_div_telemetry, synth_manifest, style="corporate")
    assert zero_div_story["period_comparison"]["has_comparison"] is True
    assert zero_div_story["period_comparison"]["prog_loc_ratio"] is None
    assert zero_div_story["period_comparison"]["median_diff_delta_pct"] is None

    with tempfile.TemporaryDirectory(prefix="pacemaker-store-test-") as td:
        store_file = pathlib.Path(td) / ".pacemaker.json"
        written = write_pacemaker_store(store_file, single_story)
        assert store_file.is_file()
        assert written["schemaVersion"] == 3
        assert written["latestPulse"]["overallStatus"] == "ALERT"
        assert len(written["audits"]) == 1

    print(
        "compute_metrics.py --self-test PASS (schema 3.0.0: social/corporate/personal styles + QoQ period_comparison + "
        "corporate_kpi register + RFC-4180 CSV + personal_retro sustainability/journal + maestro branding + "
        "single-repo baseline_only backward-compat + zero-division & symlink guards + privacy check + SHA-256 verified)"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="PaceMaker v0.3.0 adaptive inflection, style-aware KPI/retro, Crew quality radar & Wrapped metrics engine")
    parser.add_argument("--telemetry", type=pathlib.Path, help="Path to raw_telemetry.json")
    parser.add_argument("--manifest", type=pathlib.Path, help="Path to repo_manifest.json")
    parser.add_argument("--out", type=pathlib.Path, help="Output path for metrics_story.json")
    parser.add_argument("--style", choices=OUTPUT_STYLES, default="social", help="Output style payload: social | corporate | personal (default: social)")
    parser.add_argument("--audience", choices=("executive", "technical"), default=None, help="Primary framing audience (default: technical for corporate, executive for social/personal)")
    parser.add_argument("--methodology", type=pathlib.Path, default=None, help="Optional output path for methodology.md")
    parser.add_argument("--csv-out", type=pathlib.Path, default=None, help="Optional output path for RFC-4180 kpi_summary.csv")
    parser.add_argument("--journal-out", type=pathlib.Path, default=None, help="Optional output path for personal_retrospective.md")
    parser.add_argument("--pulse-out", type=pathlib.Path, default=None, help="Optional output path for Crew pulse JSON ledger")
    parser.add_argument("--store-out", type=pathlib.Path, default=None, help="Optional path to update PaceMaker Single-Owner Store (.pacemaker.json)")
    parser.add_argument("--self-test", action="store_true", help="Run built-in deterministic self-test")
    args = parser.parse_args()

    if args.self_test:
        run_self_test()
        return 0

    if not args.telemetry or not args.manifest or not args.out:
        parser.error("--telemetry, --manifest, and --out are required unless --self-test is specified")

    telemetry = json.loads(args.telemetry.read_text(encoding="utf-8"))
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    story = compute_metrics_story(telemetry, manifest, audience=args.audience, style=args.style)

    write_text_atomic(args.out, json.dumps(story, indent=2, ensure_ascii=False) + "\n")

    if args.methodology:
        write_text_atomic(args.methodology, render_methodology_markdown(story))

    if args.csv_out:
        write_text_atomic(args.csv_out, render_kpi_csv(story))

    if args.journal_out:
        write_text_atomic(args.journal_out, render_personal_journal_markdown(story))

    if args.pulse_out:
        if args.pulse_out.name == ".pacemaker.json":
            write_pacemaker_store(args.pulse_out, story)
        else:
            pulse_doc = {
                "schema_version": SCHEMA_VERSION,
                "style": story["meta"].get("style"),
                "window_label": story["meta"].get("window_label"),
                "snapshot_cutoff_utc": story["meta"].get("snapshot_cutoff_utc"),
                "scope_profile": story["meta"].get("scope_profile"),
                "metrics_story_sha256": story["meta"].get("metrics_story_sha256"),
                "crew_pulse": story["crew_pulse"],
                "quality_radar": story["quality_radar"],
            }
            write_text_atomic(args.pulse_out, json.dumps(pulse_doc, indent=2, ensure_ascii=False) + "\n")

    if args.store_out:
        write_pacemaker_store(args.store_out, story)

    summary = {
        "status": "PASS",
        "schema_version": SCHEMA_VERSION,
        "out": str(args.out),
        "style": story["meta"]["style"],
        "audience": story["meta"]["audience"],
        "window_label": story["meta"]["window_label"],
        "scope_profile": story["meta"]["scope_profile"],
        "maestro_detected": story["meta"]["maestro_detected"],
        "public_share_safe": story["meta"]["public_share_safe"],
        "metrics_story_sha256": story["meta"]["metrics_story_sha256"],
        "inflection_status": story["inflection"]["status"],
        "inflection_date": story["inflection"]["date"],
        "headline_multiplier": story["inflection"]["headline_multiplier"],
        "has_period_comparison": story["period_comparison"]["has_comparison"],
        "quality_radar_status": story["quality_radar"]["overall_status"],
        "corporate_kpi_status": story["corporate_kpi"]["overall_status"],
        "sustainability_status": story["personal_retro"]["sustainability_gauge"]["status"],
        "crew_pulse_envelope": story["crew_pulse"]["envelope"],
    }
    if args.csv_out:
        summary["csv_out"] = str(args.csv_out)
    if args.journal_out:
        summary["journal_out"] = str(args.journal_out)

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
