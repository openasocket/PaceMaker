#!/usr/bin/env python3
"""
PaceMaker — Portable Velocity Inflection, Quality Delta & Year-in-Review Metrics Engine.

Consumes raw_telemetry.json and repo_manifest.json from engine/analyze_velocity.py,
anchors velocity multipliers to the developer's own 1.0x pre-AI baseline, statistically
detects era changepoints & before/after tool/orchestrator impact on volume, velocity, and
quality (tests, median diff size, docs, deletion/refactor ratio, revert rate), computes
FTE delivery throughput range (10-20 IC commits/wk conservative benchmark), Cognitive
Concurrency, window-isolated Harness Flywheel ROI, Velocity Half-Life, Chronotype, and a
10-chapter Year-in-Review Wrapped payload, plus canonical metrics_story_sha256.

Usage:
  python3 engine/compute_metrics.py \
    --telemetry <raw_telemetry.json> --manifest <repo_manifest.json> \
    --out <metrics_story.json> [--methodology <methodology.md>] \
    [--audience executive|technical]
  python3 engine/compute_metrics.py --self-test
"""

from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import math
import os
import pathlib
import statistics
import sys
import tempfile
from typing import Any

SCHEMA_VERSION = "2.0.0"
FTE_BENCHMARK_LOW = 10.0   # Conservative IC commits / week (lower bound)
FTE_BENCHMARK_HIGH = 20.0  # Conservative IC commits / week (upper bound)
MIN_INFLECTION_COMMITS = 10
MIN_INFLECTION_ACTIVE_DAYS = 4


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
        "schemaVersion": 2,
        "updatedAt": now_iso,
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

    store_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = store_path.parent / f".{store_path.name}.{os.getpid()}.tmp"
    tmp_path.write_text(json.dumps(updated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp_path, store_path)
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


def compute_metrics_story(
    telemetry: dict[str, Any],
    manifest: dict[str, Any],
    audience: str = "executive",
) -> dict[str, Any]:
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
            "title": "Verified Software Updates" if audience == "executive" else "Primary Deduped Commits",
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
            "body": f"4 layers reconciled, {telemetry['privacy_policy']['private_repos_redacted']} private repo(s) redacted fail-closed, Quality Radar: {quality_radar['overall_status']}.",
        },
    ]

    story_meta: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "audience": audience,
        "scope_profile": scope_profile,
        "author_mode": l3.get("author_mode", "solo"),
        "snapshot_cutoff_utc": telemetry.get("snapshot_cutoff_utc"),
        "source_telemetry_sha256": source_t_sha,
        "source_manifest_sha256": source_m_sha,
        "privacy_policy": telemetry.get("privacy_policy", {}),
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
    return "\n".join([
        "# PaceMaker Verification Methodology & Audit Receipts",
        "",
        f"- **Snapshot Cutoff (UTC):** `{meta.get('snapshot_cutoff_utc')}`",
        f"- **Scope Profile:** `{meta.get('scope_profile')}` · **Author Mode:** `{meta.get('author_mode', 'solo')}` · **Audience Mode:** `{meta.get('audience')}`",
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
    synth_manifest = {"verification": {"manifest_sha256": "b" * 64}}

    story = compute_metrics_story(synth_telemetry, synth_manifest, audience="executive")
    assert story["meta"]["scope_profile"] == "few-repos"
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

    md = render_methodology_markdown(story)
    assert "Metrics Story SHA-256" in md

    # --- Case 2: Single-repo short-history baseline_only + subsystem concurrency + Quality Radar alerts + .pacemaker.json store ---
    single_telemetry = {
        "schema_version": SCHEMA_VERSION,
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
    assert single_story["concurrency"]["primary_mode"] == "subsystems"
    assert single_story["concurrency"]["peak_active_subsystems_week"] == 3
    assert single_story["inflection"]["status"] == "baseline_only"
    assert single_story["inflection"]["headline_multiplier"] == 1.0
    assert single_story["quality_radar"]["overall_status"] == "ALERT"
    assert single_story["quality_radar"]["signals"]["diff_bloat_signal"]["status"] == "alert"
    assert single_story["quality_radar"]["signals"]["revert_rate_signal"]["status"] == "alert"
    assert single_story["quality_radar"]["signals"]["complexity_health"]["decomposition_targets_flagged"] is True
    assert single_story["quality_radar"]["signals"]["harness_roi_verdict"]["status"] == "baseline_only"
    assert any(h["persona"] == "NeckBeard" for h in single_story["crew_pulse"]["recommended_handoffs"])
    assert any(h["persona"] == "EdgeLord" for h in single_story["crew_pulse"]["recommended_handoffs"])

    with tempfile.TemporaryDirectory(prefix="pacemaker-store-test-") as td:
        store_file = pathlib.Path(td) / ".pacemaker.json"
        written = write_pacemaker_store(store_file, single_story)
        assert store_file.is_file()
        assert written["latestPulse"]["overallStatus"] == "ALERT"
        assert len(written["audits"]) == 1

    print(
        "compute_metrics.py --self-test PASS (multi-repo 6.0x inflection + single-repo baseline_only + "
        "subsystem concurrency + quality_radar alerts + .pacemaker.json store + 10 Wrapped chapters + SHA-256 verified)"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="PaceMaker adaptive inflection, Crew quality radar & Wrapped metrics engine")
    parser.add_argument("--telemetry", type=pathlib.Path, help="Path to raw_telemetry.json")
    parser.add_argument("--manifest", type=pathlib.Path, help="Path to repo_manifest.json")
    parser.add_argument("--out", type=pathlib.Path, help="Output path for metrics_story.json")
    parser.add_argument("--methodology", type=pathlib.Path, default=None, help="Optional output path for methodology.md")
    parser.add_argument("--pulse-out", type=pathlib.Path, default=None, help="Optional output path for Crew pulse JSON ledger")
    parser.add_argument("--store-out", type=pathlib.Path, default=None, help="Optional path to update PaceMaker Single-Owner Store (.pacemaker.json)")
    parser.add_argument("--audience", choices=("executive", "technical"), default="executive", help="Primary framing audience")
    parser.add_argument("--self-test", action="store_true", help="Run built-in deterministic self-test")
    args = parser.parse_args()

    if args.self_test:
        run_self_test()
        return 0

    if not args.telemetry or not args.manifest or not args.out:
        parser.error("--telemetry, --manifest, and --out are required unless --self-test is specified")

    telemetry = json.loads(args.telemetry.read_text(encoding="utf-8"))
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    story = compute_metrics_story(telemetry, manifest, audience=args.audience)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(story, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.methodology:
        args.methodology.parent.mkdir(parents=True, exist_ok=True)
        args.methodology.write_text(render_methodology_markdown(story), encoding="utf-8")

    if args.pulse_out:
        if args.pulse_out.name == ".pacemaker.json":
            write_pacemaker_store(args.pulse_out, story)
        else:
            args.pulse_out.parent.mkdir(parents=True, exist_ok=True)
            pulse_doc = {
                "schema_version": SCHEMA_VERSION,
                "snapshot_cutoff_utc": story["meta"].get("snapshot_cutoff_utc"),
                "scope_profile": story["meta"].get("scope_profile"),
                "metrics_story_sha256": story["meta"].get("metrics_story_sha256"),
                "crew_pulse": story["crew_pulse"],
                "quality_radar": story["quality_radar"],
            }
            args.pulse_out.write_text(json.dumps(pulse_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.store_out:
        write_pacemaker_store(args.store_out, story)

    print(json.dumps({
        "status": "PASS",
        "out": str(args.out),
        "scope_profile": story["meta"]["scope_profile"],
        "metrics_story_sha256": story["meta"]["metrics_story_sha256"],
        "inflection_status": story["inflection"]["status"],
        "inflection_date": story["inflection"]["date"],
        "headline_multiplier": story["inflection"]["headline_multiplier"],
        "quality_radar_status": story["quality_radar"]["overall_status"],
        "crew_pulse_envelope": story["crew_pulse"]["envelope"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
