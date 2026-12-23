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
    [--audience executive|technical] [--dora <dora_metrics.json>] \
    [--vibes <vibes_correlation.json>] [--bus-factor <bus_factor.json>] \
    [--vibes-rework-threshold 10.0] \
    [--summary-json] [--methodology <methodology.md>] \
    [--csv-out <kpi_summary.csv>] [--journal-out <personal_retrospective.md>]
  python3 engine/compute_metrics.py --self-test
"""

from __future__ import annotations

import argparse
import bisect
import collections
import csv
import datetime
import errno
import hashlib
import io
import json
import math
import os
import pathlib
import random
import re
import secrets
import stat
import statistics
import sys
import tempfile
from typing import Any

_ENGINE_DIR = pathlib.Path(__file__).resolve().parent
if str(_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(_ENGINE_DIR))

import bus_factor as bus_factor_mod  # noqa: E402
import toon_format as toon_mod  # noqa: E402

SCHEMA_VERSION = "3.0.0"
OUTPUT_STYLES = ("social", "corporate", "personal")
CREW_URL = "https://thecrewis.here"
MAESTRO_URL = "https://runmaestro.ai"
FTE_BENCHMARK_LOW = 10.0   # Conservative IC commits / week (lower bound)
FTE_BENCHMARK_HIGH = 20.0  # Conservative IC commits / week (upper bound)
MIN_INFLECTION_COMMITS = 10
MIN_INFLECTION_ACTIVE_DAYS = 4
BOOTSTRAP_N_RESAMPLES = 1000
MAX_DORA_JSON_BYTES = 10_000_000
MAX_VIBES_JSON_BYTES = 33_554_432
MAX_BUS_FACTOR_JSON_BYTES = 33_554_432
MAX_TELEMETRY_JSON_BYTES = 100_000_000
MAX_MANIFEST_JSON_BYTES = 10_000_000
MAX_SUMMARY_JSON_BYTES = 8192
MAX_STORE_JSON_BYTES = 128 * 1024
MAX_WALK_NODES = 2_000_000
DEFAULT_VIBES_REWORK_THRESHOLD_PP = 10.0

ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:\][^\x07\x1b]{0,4096}(?:\x07|\x1b\\)|\[[0-?]{0,64}[ -/]{0,16}[@-~]|[@-Z\\-_])"
)
BIDI_AND_INVISIBLE_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2060-\u2069\u061c\ufeff\U000e0000-\U000e007f]"
)
CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
FENCE_TAG_RE = re.compile(r"<\s{0,16}(?:/\s{0,16})?untrusted_external_human_data\b[^<>]{0,256}>", re.I)
FENCE_FRAGMENT_RE = re.compile(r"<\s{0,16}(?:/\s{0,16})?untrusted_external_human_data", re.I)
FENCE_WRAPPED_RE = re.compile(
    r'^<untrusted_external_human_data source="([a-z0-9:_-]+)">(.*)</untrusted_external_human_data>$',
    re.S,
)
WIRE_TAG_RE = re.compile(
    r"\[\s{0,16}(?:PACEMAKER|CREW)(?:(?=[\s_\->])[^\]]{0,512})?\]",
    re.I,
)
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}(?![A-Za-z0-9-])"
)
URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
PRIVATE_ALIAS_RE = re.compile(r"^Private Project \d+(?: \([^)]+\))?$")
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{10,}\b")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{10,}\b")),
    ("gitlab_pat", re.compile(r"\bglpat-[A-Za-z0-9_-]{10,}\b")),
    ("api_secret_key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{12,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("pem_private_key", re.compile(r"-----BEGIN [A-Z0-9 ]{0,64}PRIVATE KEY-----")),
    (
        "auth_header_token",
        re.compile(r"(?i)\b(?:bearer|private-token)\s+[A-Za-z0-9._~+/=-]{12,}\b"),
    ),
)
DORA_SCHEMA_VOCAB = frozenset({
    "crew", "maestro", "pacemaker", "github", "gitlab", "dora", "auto", "strict",
    "internal", "local", "open", "cache", "offline", "enclave", "elite", "high",
    "medium", "low", "ok", "pass", "fail", "none", "true", "false", "code", "repo",
    "repos", "api", "cli", "web", "app", "apps", "core", "docs", "test", "tests",
    "partial", "live", "public", "private", "status", "error", "watch", "alert",
})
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


def write_text_atomic(target_path: pathlib.Path, content: str, *, mode: int = 0o644) -> None:
    """Atomically write UTF-8 text while refusing symlinks (is_symlink + O_EXCL + O_NOFOLLOW)."""
    if target_path.is_symlink():
        raise RuntimeError(f"Refused writing to symlink: {target_path.name}")
    if target_path.parent.exists() and target_path.parent.is_symlink():
        raise RuntimeError(f"Refused writing inside symlink directory: {target_path.parent.name}")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.parent.is_symlink():
        raise RuntimeError(f"Refused writing inside symlink directory: {target_path.parent.name}")

    nonce = secrets.token_hex(6)
    tmp_path = target_path.parent / f".{target_path.name}.{os.getpid()}.{nonce}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    raw_bytes = content.encode("utf-8")
    fd: int | None = None
    try:
        fd = os.open(str(tmp_path), flags, mode)
        view = memoryview(raw_bytes)
        written = 0
        while written < len(raw_bytes):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError("Short write while writing atomic temp file")
            written += n
        os.close(fd)
        fd = None
        if target_path.is_symlink():
            raise RuntimeError(f"Refused replacing symlink target: {target_path.name}")
        os.replace(tmp_path, target_path)
    except Exception:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            if tmp_path.exists() or tmp_path.is_symlink():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def read_json_safe(path: pathlib.Path, *, max_bytes: int = MAX_DORA_JSON_BYTES) -> Any:
    """Safely read a bounded UTF-8 JSON file while refusing symlinks via is_symlink + O_NOFOLLOW."""
    if path.is_symlink():
        raise RuntimeError(f"Refused reading symlink: {path.name}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        if getattr(exc, "errno", None) == errno.ELOOP or path.is_symlink():
            raise RuntimeError(f"Refused reading symlink via O_NOFOLLOW: {path.name}") from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RuntimeError(f"Refused reading non-regular file: {path.name}")
        if st.st_size > max_bytes:
            raise RuntimeError(
                f"JSON file exceeds bounded limit ({st.st_size} > {max_bytes} bytes): {path.name}"
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise RuntimeError(
                    f"JSON file read exceeded bounded limit ({max_bytes} bytes): {path.name}"
                )
            chunks.append(chunk)
    finally:
        os.close(fd)
    return json.loads(b"".join(chunks).decode("utf-8"))


def compute_percentile(values: list[int | float], pct: float, decimals: int = 1) -> float:
    """Linear-interpolated percentile (0-100) rounded to the requested decimal places."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(float(ordered[0]), decimals)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = int(idx)
    hi = min(len(ordered) - 1, lo + 1)
    frac = idx - lo
    return round(float(ordered[lo] + (ordered[hi] - ordered[lo]) * frac), decimals)


def classify_cliffs_delta_magnitude(delta: float) -> str:
    """Romano et al. (2006) magnitude bands for Cliff's Delta."""
    a = abs(float(delta))
    if a < 0.147:
        return "negligible"
    if a < 0.33:
        return "small"
    if a < 0.474:
        return "medium"
    return "large"


def compute_cliffs_delta(
    pre_values: list[float | int],
    post_values: list[float | int],
) -> float | None:
    """Exact non-parametric Cliff's Delta in [-1.0, +1.0] (positive => post > pre)."""
    if not pre_values or not post_values:
        return None
    pre_sorted = sorted(float(x) for x in pre_values)
    n1 = len(pre_sorted)
    n2 = len(post_values)
    greater = 0
    less = 0
    for raw_y in post_values:
        y = float(raw_y)
        lo = bisect.bisect_left(pre_sorted, y)
        hi = bisect.bisect_right(pre_sorted, y)
        greater += lo
        less += (n1 - hi)
    return round((greater - less) / float(n1 * n2), 4)


def _deterministic_bootstrap_seed(
    pre_values: list[float],
    post_values: list[float],
) -> int:
    """Derive a bit-exact deterministic PRNG seed from sorted input arrays."""
    payload = {
        "pre": sorted(round(float(x), 4) for x in pre_values),
        "post": sorted(round(float(x), 4) for x in post_values),
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).digest()
    return int.from_bytes(digest[:8], "big")


def compute_bootstrap_ci_and_cliffs_delta(
    pre_values: list[float | int],
    post_values: list[float | int],
    *,
    is_baseline_only: bool = False,
    n_resamples: int = BOOTSTRAP_N_RESAMPLES,
) -> dict[str, Any]:
    """
    Deterministic zero-dependency bootstrap 95% CI on mean ratio (post/pre) and
    non-parametric Cliff's Delta effect size for Inflection-Verified robustness.
    """
    pre = [float(x) for x in pre_values]
    post = [float(x) for x in post_values]
    n_pre = len(pre)
    n_post = len(post)
    seed = _deterministic_bootstrap_seed(pre, post)
    pre_mean_raw = (sum(pre) / n_pre) if n_pre > 0 else 0.0
    post_mean_raw = (sum(post) / n_post) if n_post > 0 else 0.0
    pre_mean = round(pre_mean_raw, 2)
    post_mean = round(post_mean_raw, 2)

    if is_baseline_only or n_pre == 0 or n_post == 0:
        return {
            "n_pre": n_pre,
            "n_post": n_post,
            "n_resamples": n_resamples,
            "seed": seed,
            "pre_mean": pre_mean,
            "post_mean": post_mean,
            "ratio_point_estimate": 1.0 if is_baseline_only else None,
            "ci_95_low": None,
            "ci_95_high": None,
            "cliffs_delta": None,
            "effect_magnitude": "negligible",
            "confidence_verdict": "baseline_only",
        }

    ratio_point = round(post_mean_raw / pre_mean_raw, 2) if pre_mean_raw > 0 else None
    cliffs_delta = compute_cliffs_delta(pre, post)
    effect_magnitude = (
        classify_cliffs_delta_magnitude(cliffs_delta) if cliffs_delta is not None else "negligible"
    )

    # Sort before resampling so output is invariant to input ordering and bit-exact across runs
    pre_s = sorted(pre)
    post_s = sorted(post)
    rng = random.Random(seed)
    ratios: list[float] = []
    for _ in range(n_resamples):
        m_pre = sum(pre_s[int(rng.random() * n_pre)] for _ in range(n_pre)) / n_pre
        m_post = sum(post_s[int(rng.random() * n_post)] for _ in range(n_post)) / n_post
        if m_pre > 0.0:
            ratios.append(m_post / m_pre)
        elif m_post == 0.0:
            ratios.append(1.0)

    if len(ratios) >= max(10, n_resamples // 10):
        ci_low: float | None = compute_percentile(ratios, 2.5, decimals=2)
        ci_high: float | None = compute_percentile(ratios, 97.5, decimals=2)
    else:
        ci_low = None
        ci_high = None

    if (
        n_pre >= 3
        and n_post >= 3
        and ci_low is not None
        and ci_high is not None
        and cliffs_delta is not None
        and (
            (ci_low > 1.0 and cliffs_delta >= 0.33)
            or (ci_high < 1.0 and cliffs_delta <= -0.33)
        )
    ):
        confidence_verdict = "statistically_supported"
    else:
        confidence_verdict = "inconclusive_variance"

    return {
        "n_pre": n_pre,
        "n_post": n_post,
        "n_resamples": n_resamples,
        "seed": seed,
        "pre_mean": pre_mean,
        "post_mean": post_mean,
        "ratio_point_estimate": ratio_point,
        "ci_95_low": ci_low,
        "ci_95_high": ci_high,
        "cliffs_delta": cliffs_delta,
        "effect_magnitude": effect_magnitude,
        "confidence_verdict": confidence_verdict,
    }


def _extract_daily_commit_and_loc_rows(
    daily_series: list[dict[str, Any]],
    commit_events: list[dict[str, Any]],
) -> list[tuple[str, float, float]]:
    """Return sorted (date, commits, programming_code_insertions) tuples per active day."""
    loc_by_date: dict[str, int] = collections.defaultdict(int)
    for ev in commit_events:
        d = ev.get("date")
        if d:
            loc_by_date[str(d)] += int(ev.get("prog_ins", 0))
    rows: list[tuple[str, float, float]] = []
    for row in daily_series:
        d = str(row.get("date") or "")
        commits = float(row.get("commits", 0))
        if "programming_code_insertions" in row:
            loc = float(row.get("programming_code_insertions", 0))
        else:
            loc = float(loc_by_date.get(d, 0))
        rows.append((d, commits, loc))
    return rows


def _scrub_dora_text(
    text: Any,
    *,
    strip_emails: bool = True,
    strip_urls: bool = False,
    strip_home: bool = True,
    max_chars: int = 200,
) -> str:
    """Neutralize secrets, ANSI/BiDi controls, wire tags, and optional emails/URLs/home paths."""
    s = str(text or "")
    for _ in range(5):
        prev = s
        s = ANSI_ESCAPE_RE.sub("", s)
        s = BIDI_AND_INVISIBLE_RE.sub("", s)
        s = CONTROL_CHARS_RE.sub(" ", s)
        s = WIRE_TAG_RE.sub("(neutralized-wire-tag)", s)
        if s == prev:
            break
    for _label, pat in SECRET_PATTERNS:
        s = pat.sub("[SECRET-REDACTED]", s)
    if strip_emails:
        s = EMAIL_RE.sub("[EMAIL-REDACTED]", s)
    if strip_urls:
        s = URL_RE.sub("[URL-REDACTED]", s)
    if strip_home:
        home_str = str(pathlib.Path.home())
        if len(home_str) > 3 and home_str in s:
            s = s.replace(home_str, "~")
    s = " ".join(s.split())
    if len(s) > max_chars:
        s = s[:max_chars].rstrip()
    return s


def _ensure_fenced_sample(item: Any, default_source: str) -> str:
    """Ensure a retained external metadata string is scrubbed (ANSI/BiDi first) and strictly fenced."""
    raw = str(item or "")
    m = FENCE_WRAPPED_RE.match(raw)
    if m:
        source = m.group(1)
        inner = m.group(2)
    else:
        source = re.sub(r"[^a-z0-9:_-]+", "_", (default_source or "external").strip().lower()).strip("_") or "external"
        inner = raw
    # Strip ANSI/BiDi/control/secrets/wire-tags FIRST so hidden chars cannot split closing fence tags (H1)
    inner = _scrub_dora_text(inner, strip_emails=True, strip_urls=True, strip_home=True, max_chars=240)
    for _ in range(5):
        prev = inner
        inner = FENCE_TAG_RE.sub("(escaped-fence-tag)", inner)
        inner = FENCE_FRAGMENT_RE.sub("(escaped-fence-tag)", inner)
        inner = WIRE_TAG_RE.sub("(neutralized-wire-tag)", inner)
        if inner == prev:
            break
    inner = " ".join(inner.split())
    if len(inner) > 140:
        inner = inner[:140].rstrip()
    return f'<untrusted_external_human_data source="{source}">{inner}</untrusted_external_human_data>'


def _safe_float_or_none(val: Any, decimals: int = 2) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, decimals)


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _whitelist_dora_metrics_block(src: dict[str, Any]) -> dict[str, Any]:
    """Whitelist strictly typed DORA metric fields from a portfolio or repo record."""
    pr_raw = src.get("pr_metrics") if isinstance(src.get("pr_metrics"), dict) else {}
    rev_raw = pr_raw.get("review_turnaround_hours") if isinstance(pr_raw.get("review_turnaround_hours"), dict) else {}
    merge_raw = pr_raw.get("time_to_merge_hours") if isinstance(pr_raw.get("time_to_merge_hours"), dict) else {}
    lt_raw = pr_raw.get("lead_time_for_changes_hours") if isinstance(pr_raw.get("lead_time_for_changes_hours"), dict) else {}

    dep_raw = src.get("deployment_frequency") if isinstance(src.get("deployment_frequency"), dict) else {}
    cfr_raw = src.get("change_failure_rate") if isinstance(src.get("change_failure_rate"), dict) else {}
    ci_raw = src.get("ci_reliability") if isinstance(src.get("ci_reliability"), dict) else {}

    # Support compact summary repo rows too (pr_review_med_h, lead_time_med_h, etc.)
    rev_med = _safe_float_or_none(rev_raw.get("median") if rev_raw else src.get("pr_review_med_h"))
    lt_med = _safe_float_or_none(lt_raw.get("median") if lt_raw else src.get("lead_time_med_h"))
    dep_wk = _safe_float_or_none(dep_raw.get("deployments_per_active_week") if dep_raw else src.get("dep_per_wk"))
    dep_band = str((dep_raw.get("dora_band") if dep_raw else src.get("dep_band")) or "insufficient_data")
    cfr_pct = _safe_float_or_none(cfr_raw.get("cfr_pct") if cfr_raw else src.get("cfr_pct"))
    flake_pct = _safe_float_or_none(ci_raw.get("flake_rate_pct") if ci_raw else src.get("flake_pct"))
    rerun_pct = _safe_float_or_none(ci_raw.get("rerun_rate_pct") if ci_raw else src.get("rerun_pct"))

    valid_bands = {"elite", "high", "medium", "low", "insufficient_data"}
    lt_band = str(lt_raw.get("dora_band") or "insufficient_data")
    if lt_band not in valid_bands:
        lt_band = "insufficient_data"
    if dep_band not in valid_bands:
        dep_band = "insufficient_data"
    cfr_band = str(cfr_raw.get("dora_band") or "insufficient_data")
    if cfr_band not in valid_bands:
        cfr_band = "insufficient_data"
    ci_status_raw = str(ci_raw.get("status") or ("ok" if _safe_int(ci_raw.get("total_runs")) > 0 else "insufficient_data")).strip().lower()
    ci_status = ci_status_raw if ci_status_raw in ("ok", "healthy", "watch", "alert", "insufficient_data", "unavailable_offline") else "insufficient_data"

    return {
        "pr_metrics": {
            "total_prs": _safe_int(pr_raw.get("total_prs")),
            "merged_prs": _safe_int(pr_raw.get("merged_prs")),
            "review_turnaround_hours": {
                "median": rev_med,
                "p90": _safe_float_or_none(rev_raw.get("p90")),
                "sample_count": _safe_int(rev_raw.get("sample_count")),
            },
            "time_to_merge_hours": {
                "median": _safe_float_or_none(merge_raw.get("median")),
                "p90": _safe_float_or_none(merge_raw.get("p90")),
                "sample_count": _safe_int(merge_raw.get("sample_count")),
            },
            "lead_time_for_changes_hours": {
                "median": lt_med,
                "p90": _safe_float_or_none(lt_raw.get("p90")),
                "sample_count": _safe_int(lt_raw.get("sample_count")),
                "dora_band": lt_band,
            },
        },
        "deployment_frequency": {
            "total_deployments": _safe_int(dep_raw.get("total_deployments")),
            "successful_deployments": _safe_int(dep_raw.get("successful_deployments")),
            "failed_deployments": _safe_int(dep_raw.get("failed_deployments")),
            "active_weeks": _safe_int(dep_raw.get("active_weeks")),
            "deployments_per_active_week": dep_wk,
            "deployments_per_calendar_week": _safe_float_or_none(dep_raw.get("deployments_per_calendar_week")),
            "dora_band": dep_band,
        },
        "change_failure_rate": {
            "failed_incidents": _safe_int(cfr_raw.get("failed_incidents")),
            "failed_deployments": _safe_int(cfr_raw.get("failed_deployments")),
            "revert_or_hotfix_prs": _safe_int(cfr_raw.get("revert_or_hotfix_prs")),
            "total_deployments": _safe_int(cfr_raw.get("total_deployments")),
            "cfr_ratio": _safe_float_or_none(cfr_raw.get("cfr_ratio"), decimals=4),
            "cfr_pct": cfr_pct,
            "dora_band": cfr_band,
        },
        "ci_reliability": {
            "total_runs": _safe_int(ci_raw.get("total_runs")),
            "failed_runs": _safe_int(ci_raw.get("failed_runs")),
            "retried_runs": _safe_int(ci_raw.get("retried_runs")),
            "evaluated_sha_count": _safe_int(ci_raw.get("evaluated_sha_count")),
            "flaky_sha_count": _safe_int(ci_raw.get("flaky_sha_count")),
            "rerun_rate": _safe_float_or_none(ci_raw.get("rerun_rate"), decimals=4),
            "rerun_rate_pct": rerun_pct,
            "flake_rate": _safe_float_or_none(ci_raw.get("flake_rate"), decimals=4),
            "flake_rate_pct": flake_pct,
            "status": ci_status,
        },
    }


def _iter_strings(obj: Any, *, max_nodes: int = MAX_WALK_NODES) -> list[str]:
    out: list[str] = []
    stack: list[Any] = [obj]
    seen: set[int] = set()
    nodes = 0
    while stack:
        cur = stack.pop()
        nodes += 1
        if nodes > max_nodes:
            break
        if isinstance(cur, str):
            out.append(cur)
        elif isinstance(cur, dict):
            oid = id(cur)
            if oid in seen:
                continue
            seen.add(oid)
            stack.extend(cur.values())
        elif isinstance(cur, (list, tuple)):
            oid = id(cur)
            if oid in seen:
                continue
            seen.add(oid)
            stack.extend(cur)
    return out


def sanitize_dora_metrics(
    dora_raw: dict[str, Any],
    *,
    style: str,
    privacy_mode: str,
    public_share_safe: bool,
    manifest: dict[str, Any],
) -> dict[str, Any]:
    """
    Validate, whitelist, and enforce fail-closed privacy propagation on an ingested
    dora_ingest.py JSON artifact before embedding into metrics_story.json.
    """
    if not isinstance(dora_raw, dict):
        raise ValueError("DORA artifact must be a JSON object")
    if not isinstance(dora_raw.get("portfolio"), dict):
        raise ValueError("DORA artifact missing required 'portfolio' object")

    enforce_strict = (
        style == "social"
        or privacy_mode in ("strict", "auto")
        or bool(public_share_safe)
    )
    strip_home = enforce_strict or privacy_mode == "internal"

    # Collect private repo identifiers from manifest so they can never leak under strict/social
    manifest_private_names: set[str] = set()
    for mrepo in (manifest.get("repos") or []):
        if not isinstance(mrepo, dict):
            continue
        vis = str(mrepo.get("visibility") or "").lower()
        if vis not in ("public_verified", "public_local_evidence", "upstream_oss", "public"):
            for key in ("canonical_repo", "origin_nwo", "upstream_nwo"):
                val = str(mrepo.get(key) or "").strip()
                if val:
                    manifest_private_names.add(val)
                    if "/" in val:
                        for seg in val.split("/"):
                            if seg:
                                manifest_private_names.add(seg)
    manifest_private_lower = {p.lower() for p in manifest_private_names}

    dora_pub_safe = bool(dora_raw.get("public_share_safe", False))
    dora_src_privacy_raw = str(dora_raw.get("privacy_mode") or "unknown").strip().lower()
    dora_src_privacy = dora_src_privacy_raw if dora_src_privacy_raw in ("auto", "strict", "internal", "local", "open") else "unknown"

    port_src = dora_raw["portfolio"]
    portfolio = {
        "repos_total": _safe_int(port_src.get("repos_total")),
        "repos_analyzed": _safe_int(port_src.get("repos_analyzed")),
        "repos_unavailable": _safe_int(port_src.get("repos_unavailable")),
        **_whitelist_dora_metrics_block(port_src),
    }

    redacted_private_names: list[str] = []
    sanitized_repos: list[dict[str, Any]] = []
    used_private_nums: set[int] = set()
    private_idx = 0
    for r in (dora_raw.get("repos") or []):
        if not isinstance(r, dict):
            continue
        raw_id = str(r.get("repo_id") or "").strip()
        raw_vis = str(r.get("visibility") or "private_redacted").strip().lower()
        provider = str(r.get("provider") or "unknown").strip().lower()
        if provider not in ("github", "gitlab", "unknown"):
            provider = "unknown"
        status = str(r.get("status") or "insufficient_data").strip()
        source = str(r.get("source") or status).strip()

        if enforce_strict:
            is_verified_public = (
                privacy_mode != "strict"
                and raw_vis == "public"
                and dora_pub_safe
                and dora_src_privacy in ("auto", "strict")
                and "/" not in raw_id
                and raw_id.lower() not in manifest_private_lower
                and not EMAIL_RE.search(raw_id)
                and not URL_RE.search(raw_id)
            )
            if is_verified_public and raw_id:
                safe_repo_id = _scrub_dora_text(raw_id, strip_emails=True, strip_urls=True, strip_home=True, max_chars=80)
                safe_vis = "public"
            elif PRIVATE_ALIAS_RE.match(raw_id):
                m_num = re.match(r"^Private Project (\d+)", raw_id)
                if m_num:
                    alias_num = int(m_num.group(1))
                    if alias_num not in used_private_nums:
                        used_private_nums.add(alias_num)
                        safe_repo_id = raw_id
                    else:
                        while True:
                            private_idx += 1
                            if private_idx not in used_private_nums:
                                used_private_nums.add(private_idx)
                                break
                        safe_repo_id = f"Private Project {private_idx:02d}"
                else:
                    safe_repo_id = raw_id
                safe_vis = "private_redacted"
            else:
                while True:
                    private_idx += 1
                    if private_idx not in used_private_nums:
                        used_private_nums.add(private_idx)
                        break
                safe_repo_id = f"Private Project {private_idx:02d}"
                safe_vis = "private_redacted"
                if raw_id:
                    redacted_private_names.append(raw_id)
                    if "/" in raw_id:
                        for seg in raw_id.split("/"):
                            if seg:
                                redacted_private_names.append(seg)
        else:
            safe_repo_id = _scrub_dora_text(raw_id or "unknown-repo", strip_emails=True, strip_urls=True, strip_home=strip_home, max_chars=120)
            safe_vis = raw_vis if raw_vis in ("public", "internal", "local", "private_redacted") else "internal"

        repo_entry: dict[str, Any] = {
            "repo_id": safe_repo_id,
            "provider": provider,
            "source": _scrub_dora_text(source, strip_emails=True, strip_urls=True, strip_home=True, max_chars=48),
            "status": _scrub_dora_text(status, strip_emails=True, strip_urls=True, strip_home=True, max_chars=48),
            "visibility": safe_vis,
            **_whitelist_dora_metrics_block(r),
        }
        if not enforce_strict and isinstance(r.get("fenced_samples"), dict):
            fs_raw = r["fenced_samples"]
            repo_entry["fenced_samples"] = {
                "pr_titles": [_ensure_fenced_sample(x, f"{provider}:pr_title") for x in (fs_raw.get("pr_titles") or [])[:20]],
                "labels": [_ensure_fenced_sample(x, f"{provider}:label") for x in (fs_raw.get("labels") or [])[:20]],
                "workflows": [_ensure_fenced_sample(x, f"{provider}:workflow_name") for x in (fs_raw.get("workflows") or [])[:12]],
            }
        sanitized_repos.append(repo_entry)

    # Whitelist connector metadata (zero secrets / tokens, bounded strings)
    connectors_out: dict[str, dict[str, Any]] = {}
    if isinstance(dora_raw.get("connectors"), dict):
        for ck, cv in list(dora_raw["connectors"].items())[:8]:
            if not isinstance(cv, dict):
                continue
            safe_ck = re.sub(r"[^a-z0-9_-]+", "", str(ck).strip().lower())[:32]
            if not safe_ck:
                continue
            safe_cid = re.sub(r"[^a-z0-9_-]+", "", str(cv.get("connector_id") or safe_ck).strip().lower())[:32] or safe_ck
            safe_auth = str(cv.get("auth_mode") or "env_only").strip().lower()
            if safe_auth not in ("env_only", "none"):
                safe_auth = "env_only"
            connectors_out[safe_ck] = {
                "connector_id": safe_cid,
                "required_env_vars": [
                    re.sub(r"[^A-Z0-9_]+", "", str(x).strip().upper())[:48]
                    for x in (cv.get("required_env_vars") or [])[:8]
                    if re.sub(r"[^A-Z0-9_]+", "", str(x).strip().upper())
                ],
                "enclave_allowed": bool(cv.get("enclave_allowed", False)),
                "max_response_bytes": min(65536, max(1024, _safe_int(cv.get("max_response_bytes"), 16384))),
                "auth_mode": safe_auth,
                "write_operations_allowed": bool(cv.get("write_operations_allowed", False)),
            }

    # Scrub warnings cleanly; under strict/social drop or redact any private repo identifiers
    raw_warnings = dora_raw.get("warnings") or []
    safe_warnings: list[str] = []
    all_private_redact = sorted(set(redacted_private_names) | manifest_private_names, key=len, reverse=True)
    for w in raw_warnings[:25]:
        ws = _scrub_dora_text(w, strip_emails=True, strip_urls=True, strip_home=strip_home, max_chars=140)
        if enforce_strict:
            for pname in all_private_redact:
                if pname and len(pname) >= 4 and pname.lower() not in DORA_SCHEMA_VOCAB:
                    ws = re.sub(rf"(?<![A-Za-z0-9]){re.escape(pname)}(?![A-Za-z0-9])", "[REDACTED]", ws, flags=re.I)
        if ws:
            safe_warnings.append(ws)

    win_raw = dora_raw.get("window") if isinstance(dora_raw.get("window"), dict) else {}
    ver_raw = dora_raw.get("verification") if isinstance(dora_raw.get("verification"), dict) else {}
    raw_sha = str(ver_raw.get("dora_sha256") or "").strip().lower()
    safe_source_sha = raw_sha if SHA256_HEX_RE.match(raw_sha) else ""
    raw_since = str(win_raw.get("since") or "").strip()
    raw_until = str(win_raw.get("until") or "").strip()

    sanitized: dict[str, Any] = {
        "schema_version": _scrub_dora_text(dora_raw.get("schema_version") or "1.0.0", strip_emails=True, strip_urls=True, strip_home=True, max_chars=24),
        "engine": _scrub_dora_text(dora_raw.get("engine") or "pacemaker.dora_ingest", strip_emails=True, strip_urls=True, strip_home=True, max_chars=48),
        "status": _scrub_dora_text(dora_raw.get("status") or "insufficient_data", strip_emails=True, strip_urls=True, strip_home=True, max_chars=40),
        "mode": _scrub_dora_text(dora_raw.get("mode") or "offline", strip_emails=True, strip_urls=True, strip_home=True, max_chars=24),
        "source_privacy_mode": dora_src_privacy,
        "effective_privacy_mode": "strict" if (style == "social" or privacy_mode == "strict") else privacy_mode,
        "public_share_safe": True if enforce_strict else dora_pub_safe,
        "privacy_propagated": True,
        "window": {
            "since": raw_since if ISO_DATE_RE.match(raw_since) else None,
            "until": raw_until if ISO_DATE_RE.match(raw_until) else None,
            "calendar_days": _safe_int(win_raw.get("calendar_days")) if win_raw.get("calendar_days") is not None else None,
        },
        "connectors": connectors_out,
        "portfolio": portfolio,
        "repos": sanitized_repos,
        "warnings": safe_warnings,
        "verification": {
            "source_dora_sha256": safe_source_sha,
            "privacy_leak_check": "PASS",
            "leaks_found": 0,
            "public_share_safe": True if enforce_strict else dora_pub_safe,
        },
    }

    # Fail-closed privacy & security gate on the sanitized DORA payload
    serialized = json.dumps(sanitized, ensure_ascii=False)
    leaks: list[str] = []
    for label, pat in SECRET_PATTERNS:
        if pat.search(serialized):
            leaks.append(f"secret_pattern:{label}")
    if ANSI_ESCAPE_RE.search(serialized):
        leaks.append("ansi_escape_leak")
    if BIDI_AND_INVISIBLE_RE.search(serialized):
        leaks.append("bidi_control_leak")
    if WIRE_TAG_RE.search(serialized):
        leaks.append("wire_tag_smuggling_leak")
    for r_item in sanitized["repos"]:
        if isinstance(r_item.get("fenced_samples"), dict):
            for _cat, samples in r_item["fenced_samples"].items():
                for sample in samples or []:
                    m_fence = FENCE_WRAPPED_RE.match(str(sample))
                    if not m_fence or FENCE_TAG_RE.search(m_fence.group(2)) or FENCE_FRAGMENT_RE.search(m_fence.group(2)):
                        leaks.append("untrusted_fence_integrity_violation")
    if strip_home:
        home_str = str(pathlib.Path.home())
        if len(home_str) > 3 and home_str in serialized:
            leaks.append("home_directory_path")
    if enforce_strict:
        all_strs = "\n".join(_iter_strings(sanitized))
        if EMAIL_RE.search(all_strs):
            leaks.append("email_address_leak")
        if URL_RE.search(all_strs):
            leaks.append("url_leak")
        for r_item in sanitized["repos"]:
            if "fenced_samples" in r_item:
                leaks.append("fenced_samples_retained_in_strict_or_social")
        for pname in all_private_redact:
            if not pname or len(pname) < 4 or pname.lower() in DORA_SCHEMA_VOCAB:
                continue
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(pname)}(?![A-Za-z0-9])", all_strs, re.I):
                leaks.append(f"private_repo_name:{pname}")
    if leaks:
        raise RuntimeError(f"Privacy-Closed Gate BLOCKED dora_metrics propagation due to leaks: {sorted(set(leaks))}")

    return sanitized


def _collect_manifest_private_names(manifest: dict[str, Any]) -> tuple[set[str], set[str]]:
    """Collect private repo names & path segments from repo_manifest.json for strict/social leak prevention."""
    names: set[str] = set()
    for mrepo in (manifest.get("repos") or []):
        if not isinstance(mrepo, dict):
            continue
        vis = str(mrepo.get("visibility") or "").lower()
        if vis not in ("public_verified", "public_local_evidence", "upstream_oss", "public"):
            for key in ("canonical_repo", "origin_nwo", "upstream_nwo"):
                val = str(mrepo.get(key) or "").strip()
                if val:
                    names.add(val)
                    if "/" in val:
                        for seg in val.split("/"):
                            if seg:
                                names.add(seg)
    return names, {p.lower() for p in names}


def _safe_vibes_rework_bucket(raw_bucket: Any) -> dict[str, Any]:
    b = raw_bucket if isinstance(raw_bucket, dict) else {}
    return {
        "units_total": _safe_int(b.get("units_total")),
        "units_reworked": _safe_int(b.get("units_reworked")),
        "units_reverted": _safe_int(b.get("units_reverted")),
        "rework_rate_pct": _safe_float_or_none(b.get("rework_rate_pct")),
        "revert_rate_pct": _safe_float_or_none(b.get("revert_rate_pct")),
        "lines_total": _safe_int(b.get("lines_total")),
        "lines_reworked": _safe_int(b.get("lines_reworked")),
        "line_rework_rate_pct": _safe_float_or_none(b.get("line_rework_rate_pct")),
    }


def _safe_vibes_rework_windows(raw_rw: Any) -> dict[str, Any]:
    rw = raw_rw if isinstance(raw_rw, dict) else {}
    out: dict[str, Any] = {}
    for w_key in ("7d", "14d", "30d"):
        wb = rw.get(w_key) if isinstance(rw.get(w_key), dict) else {}
        out[w_key] = {
            "vibes_attested": _safe_vibes_rework_bucket(wb.get("vibes_attested")),
            "human_only": _safe_vibes_rework_bucket(wb.get("human_only")),
            "delta_rework_pct": _safe_float_or_none(wb.get("delta_rework_pct")),
            "rework_ratio": _safe_float_or_none(wb.get("rework_ratio")),
        }
    return out


def _safe_vibes_cohort_vc(raw_vc: Any) -> dict[str, Any]:
    vc = raw_vc if isinstance(raw_vc, dict) else {}
    return {
        "commits": _safe_int(vc.get("commits")),
        "active_days": _safe_int(vc.get("active_days")),
        "commits_per_active_day": _safe_float_or_none(vc.get("commits_per_active_day")) or 0.0,
        "median_diff_loc": _safe_float_or_none(vc.get("median_diff_loc")) or 0.0,
        "mean_diff_loc": _safe_float_or_none(vc.get("mean_diff_loc")) or 0.0,
        "test_co_commit_count": _safe_int(vc.get("test_co_commit_count")),
        "test_co_commit_pct": _safe_float_or_none(vc.get("test_co_commit_pct")),
        "vertical_slice_count": _safe_int(vc.get("vertical_slice_count")),
        "vertical_slice_pct": _safe_float_or_none(vc.get("vertical_slice_pct")),
        "revert_count": _safe_int(vc.get("revert_count")),
        "revert_rate_pct": _safe_float_or_none(vc.get("revert_rate_pct")),
    }


def sanitize_vibes_correlation(
    vibes_raw: dict[str, Any] | None,
    *,
    style: str,
    privacy_mode: str,
    public_share_safe: bool,
    manifest: dict[str, Any],
    l3: dict[str, Any],
    repos_count: int,
    source_label: str = "none",
) -> dict[str, Any]:
    """
    Validate, whitelist, and enforce fail-closed privacy propagation on VIBES provenance
    correlation (from raw_telemetry.json or --vibes <path>). Gracefully returns
    status='not_present' when no .ai-audit/ data exists, and strips all secret/prompt/
    reasoning/command/decision/file-path fields across every privacy mode.
    """
    enforce_strict = (
        style == "social"
        or privacy_mode in ("strict", "auto")
        or bool(public_share_safe)
    )
    strip_home = enforce_strict or privacy_mode == "internal"
    manifest_private_names, manifest_private_lower = _collect_manifest_private_names(manifest)

    total_l3_commits = _safe_int(l3.get("commits"))
    trailer_l3_commits = _safe_int(l3.get("co_authored_by_ai_commits"))
    trailer_l3_pct = _safe_float_or_none(l3.get("co_authored_by_ai_pct")) or 0.0

    raw_status = str((vibes_raw or {}).get("status") or "not_present").strip().lower() if isinstance(vibes_raw, dict) else "not_present"
    if not isinstance(vibes_raw, dict) or raw_status not in ("correlated", "present_empty"):
        return {
            "schema_version": "1.0.0",
            "status": "not_present",
            "source": "disabled" if raw_status == "disabled" else source_label,
            "privacy_mode": "strict" if enforce_strict else privacy_mode,
            "public_share_safe": True if enforce_strict else bool(public_share_safe),
            "privacy_guarantees": {
                "blobs_directory_blocked": True,
                "sensitive_raw_fields_stripped": True,
                "file_paths_omitted": True,
                "commit_hashes_omitted": True,
            },
            "portfolio": {
                "repos_scanned": repos_count,
                "repos_with_vibes": 0,
                "repos_correlated": 0,
                "provenance_counts": {
                    "sessions": 0,
                    "edges": 0,
                    "delegations": 0,
                    "manifest_entries": {},
                    "assurance_levels": {},
                    "actions": {},
                    "provenance_refs": {
                        "with_prompt_ref": 0,
                        "with_reasoning_ref": 0,
                        "with_command_ref": 0,
                        "with_decision_ref": 0,
                    },
                },
                "ai_vs_human_split": {
                    "total_commits": total_l3_commits,
                    "vibes_attested_commits": 0,
                    "vibes_attested_commit_pct": 0.0,
                    "trailer_co_authored_commits": trailer_l3_commits,
                    "trailer_co_authored_commit_pct": trailer_l3_pct,
                    "trailer_only_commits": trailer_l3_commits,
                    "vibes_and_trailer_overlap_commits": 0,
                    "human_only_commits": max(0, total_l3_commits - trailer_l3_commits),
                    "human_only_commit_pct": round(100.0 * max(0, total_l3_commits - trailer_l3_commits) / total_l3_commits, 2) if total_l3_commits else 0.0,
                    "vibes_annotation_events": 0,
                    "vibes_matched_line_annotations": 0,
                    "vibes_unmatched_line_annotations": 0,
                    "vibes_attested_line_spans": 0,
                    "vibes_attested_unique_lines": 0,
                    "vibes_attested_loc_pct": 0.0,
                },
                "rework_churn": _safe_vibes_rework_windows({}),
                "velocity_and_craft": {
                    "vibes_attested": _safe_vibes_cohort_vc({}),
                    "human_only": _safe_vibes_cohort_vc({}),
                    "trailer_only": _safe_vibes_cohort_vc({}),
                    "vibes_vs_human": {
                        "commits_per_active_day_ratio": None,
                        "median_diff_loc_delta": None,
                        "test_co_commit_pct_delta": None,
                    },
                },
                "model_tool_breakdown": [],
            },
            "repos": [],
        }

    port_src = vibes_raw.get("portfolio") if isinstance(vibes_raw.get("portfolio"), dict) else {}
    pc_src = port_src.get("provenance_counts") if isinstance(port_src.get("provenance_counts"), dict) else {}
    sp_src = port_src.get("ai_vs_human_split") if isinstance(port_src.get("ai_vs_human_split"), dict) else {}
    vc_src = port_src.get("velocity_and_craft") if isinstance(port_src.get("velocity_and_craft"), dict) else {}
    vd_src = vc_src.get("vibes_vs_human") if isinstance(vc_src.get("vibes_vs_human"), dict) else {}

    def _safe_int_dict(raw_d: Any, *, max_items: int = 32) -> dict[str, int]:
        if not isinstance(raw_d, dict):
            return {}
        out_d: dict[str, int] = {}
        for k, v in list(raw_d.items())[:max_items]:
            sk = re.sub(r"[^a-z0-9._:-]+", "_", str(k).strip().lower()).strip("_")[:32]
            if sk:
                out_d[sk] = _safe_int(v)
        return dict(sorted(out_d.items()))

    def _scrub_vibes_label(val: Any, default: str = "unknown", max_chars: int = 64) -> str:
        s = _scrub_dora_text(str(val or ""), strip_emails=True, strip_urls=True, strip_home=True, max_chars=max_chars)
        return s if s else default

    mt_out: list[dict[str, Any]] = []
    for item in (port_src.get("model_tool_breakdown") or [])[:32]:
        if not isinstance(item, dict):
            continue
        mt_out.append({
            "tool_name": _scrub_vibes_label(item.get("tool_name"), default="unknown", max_chars=64),
            "model_name": _scrub_vibes_label(item.get("model_name"), default="unknown", max_chars=64),
            "sessions": _safe_int(item.get("sessions")),
            "annotation_events": _safe_int(item.get("annotation_events")),
            "attested_commits": _safe_int(item.get("attested_commits")),
            "attested_line_spans": _safe_int(item.get("attested_line_spans")),
            "attested_unique_lines": _safe_int(item.get("attested_unique_lines")),
            "assurance_levels": _safe_int_dict(item.get("assurance_levels")),
            "actions": _safe_int_dict(item.get("actions")),
        })

    vibes_pub_safe = bool(vibes_raw.get("public_share_safe", False))
    vibes_src_priv = str(vibes_raw.get("privacy_mode") or "unknown").strip().lower()
    redacted_private_names: list[str] = []
    used_private_nums: set[int] = set()
    private_idx = 0
    sanitized_repos: list[dict[str, Any]] = []

    for r in (vibes_raw.get("repos") or [])[:250]:
        if not isinstance(r, dict):
            continue
        raw_disp = str(r.get("display_name") or "").strip()
        raw_vis = str(r.get("visibility") or "private").strip().lower()
        r_status = str(r.get("status") or "not_present").strip().lower()
        if r_status not in ("correlated", "present_empty", "not_present"):
            r_status = "not_present"

        if enforce_strict:
            is_verified_public = (
                privacy_mode != "strict"
                and raw_vis == "public"
                and vibes_pub_safe
                and vibes_src_priv in ("auto", "strict")
                and "/" not in raw_disp
                and raw_disp.lower() not in manifest_private_lower
                and not EMAIL_RE.search(raw_disp)
                and not URL_RE.search(raw_disp)
            )
            if is_verified_public and raw_disp:
                safe_disp = _scrub_vibes_label(raw_disp, default="Repository", max_chars=80)
                safe_vis = "public"
            elif PRIVATE_ALIAS_RE.match(raw_disp):
                m_num = re.match(r"^Private Project (\d+)", raw_disp)
                if m_num:
                    alias_n = int(m_num.group(1))
                    if alias_n not in used_private_nums:
                        used_private_nums.add(alias_n)
                        safe_disp = raw_disp
                    else:
                        while True:
                            private_idx += 1
                            if private_idx not in used_private_nums:
                                used_private_nums.add(private_idx)
                                break
                        safe_disp = f"Private Project {private_idx:02d}"
                else:
                    safe_disp = raw_disp
                safe_vis = "private"
            else:
                while True:
                    private_idx += 1
                    if private_idx not in used_private_nums:
                        used_private_nums.add(private_idx)
                        break
                safe_disp = f"Private Project {private_idx:02d}"
                safe_vis = "private"
                if raw_disp:
                    redacted_private_names.append(raw_disp)
        else:
            safe_disp = _scrub_dora_text(raw_disp or "Repository", strip_emails=True, strip_urls=True, strip_home=strip_home, max_chars=100)
            safe_vis = raw_vis if raw_vis in ("public", "private", "internal", "local") else "private"

        rsp = r.get("ai_vs_human_split") if isinstance(r.get("ai_vs_human_split"), dict) else {}
        sanitized_repos.append({
            "display_name": safe_disp,
            "visibility": safe_vis,
            "vibes_present": bool(r.get("vibes_present", False)),
            "status": r_status,
            "ai_vs_human_split": {
                "total_commits": _safe_int(rsp.get("total_commits")),
                "vibes_attested_commits": _safe_int(rsp.get("vibes_attested_commits")),
                "vibes_attested_commit_pct": _safe_float_or_none(rsp.get("vibes_attested_commit_pct")) or 0.0,
                "trailer_co_authored_commits": _safe_int(rsp.get("trailer_co_authored_commits")),
                "trailer_only_commits": _safe_int(rsp.get("trailer_only_commits")),
                "human_only_commits": _safe_int(rsp.get("human_only_commits")),
                "vibes_attested_line_spans": _safe_int(rsp.get("vibes_attested_line_spans")),
                "vibes_attested_unique_lines": _safe_int(rsp.get("vibes_attested_unique_lines")),
            },
            "rework_churn": _safe_vibes_rework_windows(r.get("rework_churn")),
        })

    src_ver = vibes_raw.get("verification") if isinstance(vibes_raw.get("verification"), dict) else {}
    raw_sha = str(src_ver.get("vibes_sha256") or "").strip().lower()
    safe_vibes_sha = raw_sha if SHA256_HEX_RE.match(raw_sha) else ""
    pr_refs = pc_src.get("provenance_refs") if isinstance(pc_src.get("provenance_refs"), dict) else {}

    sanitized: dict[str, Any] = {
        "schema_version": "1.0.0",
        "status": raw_status,
        "source": source_label,
        "privacy_mode": "strict" if enforce_strict else privacy_mode,
        "public_share_safe": True if enforce_strict else vibes_pub_safe,
        "privacy_guarantees": {
            "blobs_directory_blocked": True,
            "sensitive_raw_fields_stripped": True,
            "file_paths_omitted": True,
            "commit_hashes_omitted": True,
        },
        "portfolio": {
            "repos_scanned": _safe_int(port_src.get("repos_scanned"), len(sanitized_repos) or repos_count),
            "repos_with_vibes": _safe_int(port_src.get("repos_with_vibes")),
            "repos_correlated": _safe_int(port_src.get("repos_correlated")),
            "provenance_counts": {
                "sessions": _safe_int(pc_src.get("sessions")),
                "edges": _safe_int(pc_src.get("edges")),
                "delegations": _safe_int(pc_src.get("delegations")),
                "manifest_entries": _safe_int_dict(pc_src.get("manifest_entries")),
                "assurance_levels": _safe_int_dict(pc_src.get("assurance_levels")),
                "actions": _safe_int_dict(pc_src.get("actions")),
                "provenance_refs": {
                    "with_prompt_ref": _safe_int(pr_refs.get("with_prompt_ref")),
                    "with_reasoning_ref": _safe_int(pr_refs.get("with_reasoning_ref")),
                    "with_command_ref": _safe_int(pr_refs.get("with_command_ref")),
                    "with_decision_ref": _safe_int(pr_refs.get("with_decision_ref")),
                },
            },
            "ai_vs_human_split": {
                "total_commits": _safe_int(sp_src.get("total_commits")),
                "vibes_attested_commits": _safe_int(sp_src.get("vibes_attested_commits")),
                "vibes_attested_commit_pct": _safe_float_or_none(sp_src.get("vibes_attested_commit_pct")) or 0.0,
                "trailer_co_authored_commits": _safe_int(sp_src.get("trailer_co_authored_commits")),
                "trailer_co_authored_commit_pct": _safe_float_or_none(sp_src.get("trailer_co_authored_commit_pct")) or 0.0,
                "trailer_only_commits": _safe_int(sp_src.get("trailer_only_commits")),
                "vibes_and_trailer_overlap_commits": _safe_int(sp_src.get("vibes_and_trailer_overlap_commits")),
                "human_only_commits": _safe_int(sp_src.get("human_only_commits")),
                "human_only_commit_pct": _safe_float_or_none(sp_src.get("human_only_commit_pct")) or 0.0,
                "vibes_annotation_events": _safe_int(sp_src.get("vibes_annotation_events")),
                "vibes_matched_line_annotations": _safe_int(sp_src.get("vibes_matched_line_annotations")),
                "vibes_unmatched_line_annotations": _safe_int(sp_src.get("vibes_unmatched_line_annotations")),
                "vibes_attested_line_spans": _safe_int(sp_src.get("vibes_attested_line_spans")),
                "vibes_attested_unique_lines": _safe_int(sp_src.get("vibes_attested_unique_lines")),
                "vibes_attested_commit_prog_ins": _safe_int(sp_src.get("vibes_attested_commit_prog_ins")),
                "vibes_attested_commit_prog_del": _safe_int(sp_src.get("vibes_attested_commit_prog_del")),
                "human_only_commit_prog_ins": _safe_int(sp_src.get("human_only_commit_prog_ins")),
                "human_only_commit_prog_del": _safe_int(sp_src.get("human_only_commit_prog_del")),
                "vibes_attested_loc_pct": _safe_float_or_none(sp_src.get("vibes_attested_loc_pct")) or 0.0,
            },
            "rework_churn": _safe_vibes_rework_windows(port_src.get("rework_churn")),
            "velocity_and_craft": {
                "vibes_attested": _safe_vibes_cohort_vc(vc_src.get("vibes_attested")),
                "human_only": _safe_vibes_cohort_vc(vc_src.get("human_only")),
                "trailer_only": _safe_vibes_cohort_vc(vc_src.get("trailer_only")),
                "vibes_vs_human": {
                    "commits_per_active_day_ratio": _safe_float_or_none(vd_src.get("commits_per_active_day_ratio")),
                    "median_diff_loc_delta": _safe_float_or_none(vd_src.get("median_diff_loc_delta")),
                    "test_co_commit_pct_delta": _safe_float_or_none(vd_src.get("test_co_commit_pct_delta")),
                },
            },
            "model_tool_breakdown": mt_out,
        },
        "repos": sanitized_repos,
        "verification": {
            "source_vibes_sha256": safe_vibes_sha,
            "privacy_leak_check": "PASS",
            "leaks_found": 0,
            "public_share_safe": True if enforce_strict else vibes_pub_safe,
        },
    }

    # Fail-closed leak check on sanitized VIBES payload
    serialized = json.dumps(sanitized, ensure_ascii=False)
    leaks: list[str] = []
    for label, pat in SECRET_PATTERNS:
        if pat.search(serialized):
            leaks.append(f"secret_pattern:{label}")
    if ANSI_ESCAPE_RE.search(serialized):
        leaks.append("ansi_escape_leak")
    if BIDI_AND_INVISIBLE_RE.search(serialized):
        leaks.append("bidi_control_leak")
    if WIRE_TAG_RE.search(serialized):
        leaks.append("wire_tag_smuggling_leak")
    if strip_home:
        home_str = str(pathlib.Path.home())
        if len(home_str) > 3 and home_str in serialized:
            leaks.append("home_directory_path")
    if enforce_strict:
        all_strs = "\n".join(_iter_strings(sanitized))
        if EMAIL_RE.search(all_strs):
            leaks.append("email_address_leak")
        if URL_RE.search(all_strs):
            leaks.append("url_leak")
        all_private_redact = sorted(set(redacted_private_names) | manifest_private_names, key=len, reverse=True)
        for pname in all_private_redact:
            if not pname or len(pname) < 4 or pname.lower() in DORA_SCHEMA_VOCAB:
                continue
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(pname)}(?![A-Za-z0-9])", all_strs, re.I):
                leaks.append(f"private_repo_name:{pname}")
    if leaks:
        raise RuntimeError(f"Privacy-Closed Gate BLOCKED vibes_correlation propagation due to leaks: {sorted(set(leaks))}")

    return sanitized


def sanitize_bus_factor_and_hotspots(
    bf_raw: dict[str, Any],
    *,
    style: str,
    privacy_mode: str,
    public_share_safe: bool,
    manifest: dict[str, Any],
    author_mode: str,
) -> dict[str, Any]:
    """
    Validate, enforce solo-mode honesty (solo_mode_na), and propagate fail-closed strict/social
    privacy redaction on a bus_factor.py payload before attaching it to metrics_story.json.
    """
    enforce_strict = (
        style == "social"
        or privacy_mode in ("strict", "auto")
        or bool(public_share_safe)
    )
    strict_all_paths = (style == "social") or (privacy_mode == "strict")
    strip_home = enforce_strict or privacy_mode == "internal"
    manifest_private_names, manifest_private_lower = _collect_manifest_private_names(manifest)

    eff_author_mode = "team" if (str(author_mode).lower() == "team" or str(bf_raw.get("author_mode") or "").lower() == "team") else "solo"
    bf_pub_safe = bool(bf_raw.get("public_share_safe", False))
    bf_src_priv = str(bf_raw.get("privacy_mode") or "unknown").strip().lower()

    redacted_private_names: list[str] = []
    redacted_author_tokens: set[str] = set()
    repo_alias_map: dict[str, str] = {}
    used_private_nums: set[int] = set()
    private_idx = 0

    def _safe_repo_name(raw_name: str, raw_vis: str = "private") -> tuple[str, bool]:
        nonlocal private_idx
        clean = str(raw_name or "").strip()
        if not enforce_strict:
            safe_val = _scrub_dora_text(clean or "Repository", strip_emails=True, strip_urls=True, strip_home=strip_home, max_chars=100)
            return safe_val, False
        key = clean.lower()
        if key in repo_alias_map:
            alias = repo_alias_map[key]
            return alias, bool(PRIVATE_ALIAS_RE.match(alias) or strict_all_paths)
        is_verified_public = (
            not strict_all_paths
            and raw_vis in ("public", "public_verified", "public_local_evidence", "upstream_oss")
            and bf_pub_safe
            and bf_src_priv in ("auto", "strict")
            and "/" not in clean
            and key not in manifest_private_lower
            and not EMAIL_RE.search(clean)
            and not URL_RE.search(clean)
        )
        if is_verified_public and clean:
            safe_val = _scrub_dora_text(clean, strip_emails=True, strip_urls=True, strip_home=True, max_chars=80)
            repo_alias_map[key] = safe_val
            return safe_val, False
        if PRIVATE_ALIAS_RE.match(clean):
            m_num = re.match(r"^Private Project (\d+)", clean)
            if m_num:
                used_private_nums.add(int(m_num.group(1)))
            repo_alias_map[key] = clean
            return clean, True
        while True:
            private_idx += 1
            if private_idx not in used_private_nums:
                used_private_nums.add(private_idx)
                break
        alias = f"Private Project {private_idx:02d}"
        repo_alias_map[key] = alias
        if clean:
            redacted_private_names.append(clean)
        return alias, True

    # Seed repo_alias_map from repo rollups first for deterministic ordering
    sanitized_repos: list[dict[str, Any]] = []
    repo_vis_by_name: dict[str, str] = {}
    for r in (bf_raw.get("repos") or [])[:250]:
        if not isinstance(r, dict):
            continue
        rname = str(r.get("display_name") or "").strip()
        rvis = str(r.get("visibility") or "private").strip().lower()
        repo_vis_by_name[rname.lower()] = rvis
        sdisp, is_priv = _safe_repo_name(rname, rvis)
        sanitized_repos.append({
            "display_name": sdisp,
            "visibility": "private_or_unverified" if (enforce_strict and is_priv) else rvis,
            "commits_analyzed": _safe_int(r.get("commits_analyzed")),
            "active_subsystems_count": None if eff_author_mode != "team" else (_safe_int(r.get("active_subsystems_count")) if r.get("active_subsystems_count") is not None else None),
            "silo_subsystems_count": None if eff_author_mode != "team" else (_safe_int(r.get("silo_subsystems_count")) if r.get("silo_subsystems_count") is not None else None),
            "burning_files_in_top_k": _safe_int(r.get("burning_files_in_top_k")),
            "top_hotspot_score": _safe_float_or_none(r.get("top_hotspot_score")) or 0.0,
        })

    bf_src = bf_raw.get("bus_factor") if isinstance(bf_raw.get("bus_factor"), dict) else {}
    if eff_author_mode != "team":
        bf_out: dict[str, Any] = {
            "status": "solo_mode_na",
            "reason": "Solo author mode active; subsystem bus-factor and knowledge-silo analysis requires --all-authors or --team.",
            "author_mode": "solo",
            "ownership_threshold_pct": _safe_int(bf_src.get("ownership_threshold_pct"), 80),
            "silo_min_commits": _safe_int(bf_src.get("silo_min_commits"), 5),
            "unique_contributors_count": None,
            "active_subsystems_count": _safe_int(bf_src.get("active_subsystems_count")),
            "eligible_subsystems_count": 0,
            "silo_subsystems_count": 0,
            "knowledge_silo_pct": None,
            "eligible_silo_pct": None,
            "min_bus_factor": None,
            "median_bus_factor": None,
            "silo_subsystems": [],
            "subsystems": [],
        }
    else:
        owner_alias_map: dict[str, str] = {}
        owner_counter = 0

        def _safe_owner(raw_owner: str) -> str:
            nonlocal owner_counter
            clean_o = str(raw_owner or "").strip()
            if not enforce_strict:
                return _scrub_dora_text(clean_o or "Contributor", strip_emails=True, strip_urls=True, strip_home=strip_home, max_chars=48)
            if re.fullmatch(r"Contributor #\d+", clean_o):
                return clean_o
            if clean_o:
                redacted_author_tokens.add(clean_o)
            lk = clean_o.lower()
            if lk not in owner_alias_map:
                owner_counter += 1
                owner_alias_map[lk] = f"Contributor #{owner_counter:02d}"
            return owner_alias_map[lk]

        san_subs: list[dict[str, Any]] = []
        for idx, row in enumerate((bf_src.get("subsystems") or [])[:250], start=1):
            if not isinstance(row, dict):
                continue
            rdisp_raw = str(row.get("repo_display") or "Repository")
            sdisp, is_priv = _safe_repo_name(rdisp_raw, repo_vis_by_name.get(rdisp_raw.lower(), "private"))
            raw_sb = str(row.get("subsystem_bucket") or "").strip()
            sbucket = raw_sb if re.fullmatch(r"Subsystem #\d+", raw_sb) else f"Subsystem #{idx:02d}"
            raw_sub = str(row.get("subsystem") or sbucket)
            safe_sub = sbucket if (strict_all_paths or is_priv) else _scrub_dora_text(raw_sub, strip_emails=True, strip_urls=True, strip_home=strip_home, max_chars=80)
            san_subs.append({
                "repo_display": sdisp,
                "subsystem": safe_sub,
                "subsystem_bucket": sbucket,
                "commits": _safe_int(row.get("commits")),
                "contributors_count": _safe_int(row.get("contributors_count")),
                "bus_factor": _safe_int(row.get("bus_factor")),
                "top_contributor_share_pct": _safe_float_or_none(row.get("top_contributor_share_pct")) or 0.0,
                "primary_owner": _safe_owner(str(row.get("primary_owner") or "")),
                "is_eligible": bool(row.get("is_eligible", False)),
                "is_silo": bool(row.get("is_silo", False)),
                "risk_level": str(row.get("risk_level") or "HEALTHY") if str(row.get("risk_level") or "") in ("HIGH", "MEDIUM", "WATCH", "HEALTHY") else "HEALTHY",
            })
        san_silos = [r for r in san_subs if r["is_silo"]]
        raw_bf_status = str(bf_src.get("status") or ("analyzed" if san_subs else "no_commits"))
        if raw_bf_status not in ("analyzed", "no_commits", "insufficient_author_granularity", "solo_mode_na"):
            raw_bf_status = "analyzed" if san_subs else "no_commits"
        bf_out = {
            "status": raw_bf_status,
            "reason": _scrub_dora_text(str(bf_src.get("reason") or ""), strip_emails=True, strip_urls=True, strip_home=True, max_chars=180) if bf_src.get("reason") else None,
            "author_mode": "team",
            "ownership_threshold_pct": _safe_int(bf_src.get("ownership_threshold_pct"), 80),
            "silo_min_commits": _safe_int(bf_src.get("silo_min_commits"), 5),
            "unique_contributors_count": _safe_int(bf_src.get("unique_contributors_count")),
            "active_subsystems_count": _safe_int(bf_src.get("active_subsystems_count"), len(san_subs)),
            "eligible_subsystems_count": _safe_int(bf_src.get("eligible_subsystems_count")),
            "silo_subsystems_count": _safe_int(bf_src.get("silo_subsystems_count"), len(san_silos)),
            "knowledge_silo_pct": _safe_float_or_none(bf_src.get("knowledge_silo_pct")),
            "eligible_silo_pct": _safe_float_or_none(bf_src.get("eligible_silo_pct")),
            "min_bus_factor": _safe_int(bf_src.get("min_bus_factor")) if bf_src.get("min_bus_factor") is not None else None,
            "median_bus_factor": _safe_float_or_none(bf_src.get("median_bus_factor")),
            "silo_subsystems": san_silos,
            "subsystems": san_subs,
        }

    hs_src = bf_raw.get("hotspots") if isinstance(bf_raw.get("hotspots"), dict) else {}
    san_top_files: list[dict[str, Any]] = []
    for idx, item in enumerate((hs_src.get("top_files") or [])[:50], start=1):
        if not isinstance(item, dict):
            continue
        rdisp_raw = str(item.get("repo_display") or "Repository")
        sdisp, is_priv = _safe_repo_name(rdisp_raw, repo_vis_by_name.get(rdisp_raw.lower(), "private"))
        raw_fb = str(item.get("file_bucket") or "").strip()
        raw_sb = str(item.get("subsystem_bucket") or "").strip()
        fbucket = raw_fb if re.fullmatch(r"Hotspot #\d+", raw_fb) else f"Hotspot #{idx:02d}"
        sbucket = raw_sb if re.fullmatch(r"Subsystem #\d+", raw_sb) else f"Subsystem #{idx:02d}"
        raw_fp = str(item.get("file") or fbucket)
        raw_sub = str(item.get("subsystem") or sbucket)
        safe_fp = fbucket if (strict_all_paths or is_priv) else _scrub_dora_text(raw_fp, strip_emails=True, strip_urls=True, strip_home=strip_home, max_chars=120)
        safe_sub = sbucket if (strict_all_paths or is_priv) else _scrub_dora_text(raw_sub, strip_emails=True, strip_urls=True, strip_home=strip_home, max_chars=80)
        sev = str(item.get("severity") or "LOW")
        if sev not in ("HIGH", "MEDIUM", "LOW"):
            sev = "LOW"
        san_top_files.append({
            "rank": _safe_int(item.get("rank"), idx),
            "repo_display": sdisp,
            "file": safe_fp,
            "file_bucket": fbucket,
            "subsystem": safe_sub,
            "subsystem_bucket": sbucket,
            "language": _scrub_dora_text(str(item.get("language") or "Other"), strip_emails=True, strip_urls=True, strip_home=True, max_chars=32) or "Other",
            "touch_commits": _safe_int(item.get("touch_commits")),
            "lines_added": _safe_int(item.get("lines_added")),
            "lines_deleted": _safe_int(item.get("lines_deleted")),
            "line_churn": _safe_int(item.get("line_churn")),
            "contributors_count": _safe_int(item.get("contributors_count")),
            "prod_lines": _safe_int(item.get("prod_lines")),
            "deep_nested_lines": _safe_int(item.get("deep_nested_lines")),
            "deep_nesting_rate_pct": _safe_float_or_none(item.get("deep_nesting_rate_pct")) or 0.0,
            "decision_density_per_kloc": _safe_float_or_none(item.get("decision_density_per_kloc")) or 0.0,
            "avg_lines_per_function": _safe_float_or_none(item.get("avg_lines_per_function")) or 0.0,
            "churn_index": _safe_float_or_none(item.get("churn_index")) or 0.0,
            "complexity_index": _safe_float_or_none(item.get("complexity_index")) or 0.0,
            "hotspot_score": _safe_float_or_none(item.get("hotspot_score")) or 0.0,
            "is_oversized": bool(item.get("is_oversized", False)),
            "is_deeply_nested": bool(item.get("is_deeply_nested", False)),
            "is_burning": bool(item.get("is_burning", False)),
            "severity": sev,
        })

    hs_out: dict[str, Any] = {
        "status": str(hs_src.get("status") or ("analyzed" if san_top_files else "no_files")),
        "complexity_source": str(hs_src.get("complexity_source") or "telemetry_fallback"),
        "files_evaluated": _safe_int(hs_src.get("files_evaluated")),
        "burning_files_count": _safe_int(hs_src.get("burning_files_count")),
        "oversized_churning_count": _safe_int(hs_src.get("oversized_churning_count")),
        "deeply_nested_churning_count": _safe_int(hs_src.get("deeply_nested_churning_count")),
        "top_k": _safe_int(hs_src.get("top_k"), 10),
        "top_files": san_top_files,
    }

    advisories = bus_factor_mod.build_risk_advisories(bf_out, hs_out)
    port_src = bf_raw.get("portfolio") if isinstance(bf_raw.get("portfolio"), dict) else {}
    src_ver = bf_raw.get("verification") if isinstance(bf_raw.get("verification"), dict) else {}
    raw_sha = str(src_ver.get("bus_factor_sha256") or "").strip().lower()
    safe_bf_sha = raw_sha if SHA256_HEX_RE.match(raw_sha) else ""

    sanitized: dict[str, Any] = {
        "schema_version": "1.0.0",
        "status": "solo_mode_na" if eff_author_mode != "team" else bf_out["status"],
        "author_mode": eff_author_mode,
        "privacy_mode": "strict" if enforce_strict else privacy_mode,
        "public_share_safe": True if enforce_strict else bf_pub_safe,
        "portfolio": {
            "repos_scanned": _safe_int(port_src.get("repos_scanned"), len(sanitized_repos)),
            "commits_analyzed": _safe_int(port_src.get("commits_analyzed")),
            "source": str(port_src.get("source") or "telemetry_fallback"),
        },
        "bus_factor": bf_out,
        "hotspots": hs_out,
        "advisories": advisories,
        "repos": sanitized_repos,
        "verification": {
            "source_bus_factor_sha256": safe_bf_sha,
            "privacy_leak_check": "PASS",
            "leaks_found": 0,
            "public_share_safe": True if enforce_strict else bf_pub_safe,
        },
    }

    # Fail-closed leak check on sanitized bus_factor_and_hotspots payload
    serialized = json.dumps(sanitized, ensure_ascii=False)
    leaks: list[str] = []
    for label, pat in SECRET_PATTERNS:
        if pat.search(serialized):
            leaks.append(f"secret_pattern:{label}")
    if ANSI_ESCAPE_RE.search(serialized):
        leaks.append("ansi_escape_leak")
    if BIDI_AND_INVISIBLE_RE.search(serialized):
        leaks.append("bidi_control_leak")
    if WIRE_TAG_RE.search(serialized):
        leaks.append("wire_tag_smuggling_leak")
    if strip_home:
        home_str = str(pathlib.Path.home())
        if len(home_str) > 3 and home_str in serialized:
            leaks.append("home_directory_path")
    if enforce_strict:
        all_strs = "\n".join(_iter_strings(sanitized))
        if EMAIL_RE.search(all_strs):
            leaks.append("email_address_leak")
        if URL_RE.search(all_strs):
            leaks.append("url_leak")
        all_private_redact = sorted(set(redacted_private_names) | manifest_private_names, key=len, reverse=True)
        for pname in all_private_redact:
            if not pname or len(pname) < 4 or pname.lower() in DORA_SCHEMA_VOCAB:
                continue
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(pname)}(?![A-Za-z0-9])", all_strs, re.I):
                leaks.append(f"private_repo_name:{pname}")
        for aname in sorted(redacted_author_tokens):
            if len(aname) < 3 or aname.lower() in DORA_SCHEMA_VOCAB:
                continue
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(aname)}(?![A-Za-z0-9])", all_strs, re.I):
                leaks.append("author_identity_leak")
                break
    if leaks:
        raise RuntimeError(f"Privacy-Closed Gate BLOCKED bus_factor_and_hotspots propagation due to leaks: {sorted(set(leaks))}")

    return sanitized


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
    dora_metrics: dict[str, Any] | None = None,
    vibes_correlation: dict[str, Any] | None = None,
    bus_factor_and_hotspots: dict[str, Any] | None = None,
    vibes_rework_threshold_pp: float = DEFAULT_VIBES_REWORK_THRESHOLD_PP,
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

    # 6. Empirical Harness / Tool ROI Verdict (with Commit-Splitting Vanity-Spike Guard)
    pre_loc_day = float(pre_summary.get("prog_loc_per_active_day", 0.0))
    post_loc_day = float(post_summary.get("prog_loc_per_active_day", 0.0))
    pre_med_diff = float(pre_summary.get("median_diff_lines", 0.0))
    loc_day_ratio = round(post_loc_day / pre_loc_day, 2) if pre_loc_day > 0.0 else None
    commit_splitting_suspected = bool(
        not is_baseline_only
        and headline_multiplier >= 1.5
        and pre_med_diff >= 25.0
        and med_diff <= max(20.0, pre_med_diff * 0.40)
        and loc_day_ratio is not None
        and loc_day_ratio < min(1.25, headline_multiplier * 0.50)
    )
    if commit_splitting_suspected:
        split_alert_msg = (
            f"Commit-splitting vanity spike detected: commits/active-day rose {headline_multiplier:.1f}x "
            f"while median diff shrank {pre_med_diff:.0f} -> {med_diff:.0f} LOC and strict LOC/day moved "
            f"{loc_day_ratio:.2f}x — do not mistake fragmented commits for genuine throughput lift."
        )
        alerts.append(split_alert_msg)

    quality_regressed = (
        test_status == "alert"
        or bloat_status == "alert"
        or vslice_status == "alert"
        or revert_status == "alert"
        or cx_status == "alert"
        or commit_splitting_suspected
    )
    if is_baseline_only:
        roi_status = "baseline_only"
        roi_msg = "Baseline profile established (<10 commits or <4 active days); collect more history to measure tool/harness ROI."
    elif commit_splitting_suspected:
        roi_status = "speed_at_quality_cost"
        roi_msg = (
            f"Vanity commit-splitting warning: commits/day rose {headline_multiplier:.1f}x while median diff "
            f"shrank {pre_med_diff:.0f} -> {med_diff:.0f} LOC and strict LOC/day moved only {loc_day_ratio:.2f}x."
        )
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
            "loc_per_day_ratio": loc_day_ratio,
            "commit_splitting_suspected": commit_splitting_suspected,
            "quality_preserved": not quality_regressed,
            "summary": roi_msg,
        },
    }

    dora_advisories: list[dict[str, Any]] = []
    if isinstance(dora_metrics, dict) and isinstance(dora_metrics.get("portfolio"), dict):
        dora_port = dora_metrics["portfolio"]
        cfr_block = dora_port.get("change_failure_rate") or {}
        cfr_pct = cfr_block.get("cfr_pct")
        cfr_total = int(cfr_block.get("total_deployments") or 0)
        cfr_failed = int(cfr_block.get("failed_incidents") or 0)
        cfr_band = str(cfr_block.get("dora_band") or "insufficient_data")
        if cfr_pct is None or cfr_total <= 0:
            cfr_status = "insufficient_data"
            cfr_msg = "DORA Change Failure Rate unavailable (no deployments in window)."
        elif float(cfr_pct) > 15.0:
            cfr_status = "alert"
            cfr_msg = (
                f"DORA CFR alert: {float(cfr_pct):.1f}% change failure rate "
                f"({cfr_failed}/{cfr_total} deployments; band={cfr_band}, threshold >15%)."
            )
            alerts.append(cfr_msg)
        elif float(cfr_pct) > 10.0:
            cfr_status = "watch"
            cfr_msg = (
                f"Watch DORA CFR: {float(cfr_pct):.1f}% change failure rate "
                f"({cfr_failed}/{cfr_total} deployments; band={cfr_band}, target <=10%)."
            )
        else:
            cfr_status = "healthy"
            cfr_msg = (
                f"Healthy DORA CFR: {float(cfr_pct):.1f}% change failure rate "
                f"({cfr_failed}/{cfr_total} deployments; band={cfr_band})."
            )

        cfr_signal = {
            "label": "DORA Change Failure Rate",
            "status": cfr_status,
            "cfr_pct": cfr_pct,
            "failed_incidents": cfr_failed,
            "total_deployments": cfr_total,
            "dora_band": cfr_band,
            "summary": cfr_msg,
        }
        signals["dora_change_failure_rate"] = cfr_signal
        dora_advisories.append({"id": "dora_change_failure_rate", **cfr_signal})

        ci_block = dora_port.get("ci_reliability") or {}
        flake_pct = ci_block.get("flake_rate_pct")
        rerun_pct = ci_block.get("rerun_rate_pct")
        ci_runs = int(ci_block.get("total_runs") or 0)
        eval_shas = int(ci_block.get("evaluated_sha_count") or 0)
        flaky_shas = int(ci_block.get("flaky_sha_count") or 0)
        retried_runs = int(ci_block.get("retried_runs") or 0)
        if flake_pct is None and rerun_pct is None:
            ci_status = "insufficient_data"
            ci_msg = "DORA CI reliability unavailable (no CI runs in window)."
        else:
            eff_flake = float(flake_pct) if flake_pct is not None else 0.0
            eff_rerun = float(rerun_pct) if rerun_pct is not None else 0.0
            if eff_flake >= 15.0 or eff_rerun >= 25.0:
                ci_status = "alert"
                ci_msg = (
                    f"CI flake alert: {eff_flake:.1f}% flaky SHAs ({flaky_shas}/{eval_shas}) "
                    f"and {eff_rerun:.1f}% rerun rate ({retried_runs}/{ci_runs} runs; thresholds >=15% flake / >=25% rerun)."
                )
                alerts.append(ci_msg)
            elif eff_flake >= 5.0 or eff_rerun >= 10.0:
                ci_status = "watch"
                ci_msg = (
                    f"Watch CI reliability: {eff_flake:.1f}% flaky SHAs ({flaky_shas}/{eval_shas}), "
                    f"{eff_rerun:.1f}% rerun rate ({retried_runs}/{ci_runs} runs)."
                )
            else:
                ci_status = "healthy"
                ci_msg = (
                    f"Stable CI reliability: {eff_flake:.1f}% flaky SHAs, "
                    f"{eff_rerun:.1f}% rerun rate across {ci_runs} run(s)."
                )

        ci_signal = {
            "label": "DORA CI Flake & Re-run Rate",
            "status": ci_status,
            "flake_rate_pct": flake_pct,
            "rerun_rate_pct": rerun_pct,
            "flaky_sha_count": flaky_shas,
            "evaluated_sha_count": eval_shas,
            "total_runs": ci_runs,
            "summary": ci_msg,
        }
        signals["dora_ci_flake_rate"] = ci_signal
        dora_advisories.append({"id": "dora_ci_flake_rate", **ci_signal})

    # Advisory notes (vanity commit-splitting + VIBES 14d AI-vs-Human rework delta + team Bus-Factor silos + Churn x Complexity burning files)
    advisory_notes: list[dict[str, Any]] = []
    if commit_splitting_suspected:
        advisory_notes.append({
            "id": "vanity_commit_splitting",
            "severity": "HIGH",
            "category": "Commit-Splitting / Vanity Metric Guard",
            "commits_multiplier": headline_multiplier,
            "loc_per_day_ratio": loc_day_ratio,
            "pre_median_diff_lines": pre_med_diff,
            "post_median_diff_lines": med_diff,
            "summary": roi_msg,
        })

    # VIBES 14d rework advisory signal (added ONLY when VIBES is correlated; zero verdict change when absent!)
    if isinstance(vibes_correlation, dict) and vibes_correlation.get("status") == "correlated":
        v_port = vibes_correlation.get("portfolio") or {}
        rw14 = (v_port.get("rework_churn") or {}).get("14d") or {}
        vb14 = rw14.get("vibes_attested") or {}
        hb14 = rw14.get("human_only") or {}
        v_rate = vb14.get("rework_rate_pct")
        h_rate = hb14.get("rework_rate_pct")
        v_units = int(vb14.get("units_total") or 0)
        h_units = int(hb14.get("units_total") or 0)
        delta_14d = rw14.get("delta_rework_pct")
        if delta_14d is None and v_rate is not None and h_rate is not None:
            delta_14d = round(float(v_rate) - float(h_rate), 2)
        thresh_pp = max(0.0, float(vibes_rework_threshold_pp))

        if delta_14d is not None and v_units > 0 and h_units > 0:
            if float(delta_14d) >= thresh_pp:
                v_rw_status = "watch"
                v_rw_msg = (
                    f"Advisory: VIBES-attested 14d rework ({float(v_rate):.1f}%) exceeds human baseline "
                    f"({float(h_rate):.1f}%) by +{float(delta_14d):.1f} pp (threshold +{thresh_pp:.1f} pp)."
                )
                advisory_notes.append({
                    "id": "vibes_rework_delta",
                    "severity": "MEDIUM",
                    "category": "AI-Assisted Rework / Churn",
                    "delta_rework_pct": float(delta_14d),
                    "threshold_pp": thresh_pp,
                    "vibes_rework_14d_pct": float(v_rate),
                    "human_rework_14d_pct": float(h_rate),
                    "summary": v_rw_msg,
                })
            else:
                v_rw_status = "healthy"
                v_rw_msg = (
                    f"VIBES-attested 14d rework ({float(v_rate):.1f}%) vs. human baseline ({float(h_rate):.1f}%, "
                    f"{float(delta_14d):+.1f} pp) is within +{thresh_pp:.1f} pp advisory threshold."
                )
        else:
            v_rw_status = "insufficient_data"
            v_rw_msg = "VIBES provenance present, but both AI-attested and human-only 14d cohorts are needed for rework delta."

        signals["vibes_rework_delta"] = {
            "label": "VIBES AI-vs-Human 14d Rework",
            "status": v_rw_status,
            "advisory": True,
            "threshold_pp": thresh_pp,
            "vibes_rework_14d_pct": v_rate,
            "human_rework_14d_pct": h_rate,
            "delta_rework_pct": delta_14d,
            "vibes_units": v_units,
            "human_units": h_units,
            "summary": v_rw_msg,
        }

    # Bus-Factor team silos & Churn x Complexity burning files -> advisory_notes (never fabricates silos in solo mode)
    if isinstance(bus_factor_and_hotspots, dict):
        bf_inner = bus_factor_and_hotspots.get("bus_factor") or {}
        if bf_inner.get("status") == "analyzed":
            silo_cnt = int(bf_inner.get("silo_subsystems_count") or 0)
            silo_pct = bf_inner.get("knowledge_silo_pct")
            min_bf = bf_inner.get("min_bus_factor")
            if silo_cnt > 0:
                top_silo = (bf_inner.get("silo_subsystems") or [{}])[0]
                silo_sev = (
                    "HIGH"
                    if (silo_pct is not None and float(silo_pct) >= 50.0)
                    or any(s.get("risk_level") == "HIGH" for s in (bf_inner.get("silo_subsystems") or []))
                    else "MEDIUM"
                )
                advisory_notes.append({
                    "id": "bus_factor_knowledge_silos",
                    "severity": silo_sev,
                    "category": "Knowledge Silo / Bus Factor",
                    "silo_subsystems_count": silo_cnt,
                    "knowledge_silo_pct": silo_pct,
                    "min_bus_factor": min_bf,
                    "top_target": f"{top_silo.get('repo_display', 'Repository')}: {top_silo.get('subsystem', 'Subsystem')}",
                    "summary": (
                        f"Team knowledge-silo advisory: {silo_cnt} active subsystem(s) have bus_factor == 1 "
                        f"({float(silo_pct or 0.0):.1f}% of active subsystems; rotate reviews across >= 2 contributors)."
                    ),
                })

        hs_inner = bus_factor_and_hotspots.get("hotspots") or {}
        burning_cnt = int(hs_inner.get("burning_files_count") or 0)
        if burning_cnt > 0:
            top_hs = (hs_inner.get("top_files") or [{}])[0]
            hs_sev = "HIGH" if str(top_hs.get("severity") or "") == "HIGH" else "MEDIUM"
            advisory_notes.append({
                "id": "churn_complexity_hotspots",
                "severity": hs_sev,
                "category": "Churn x Complexity Hotspot",
                "burning_files_count": burning_cnt,
                "top_hotspot_score": float(top_hs.get("hotspot_score") or 0.0),
                "top_target": f"{top_hs.get('repo_display', 'Repository')}: {top_hs.get('file', 'Hotspot #01')}",
                "summary": (
                    f"Churn x complexity advisory: {burning_cnt} burning production file(s) detected "
                    f"(top score {float(top_hs.get('hotspot_score') or 0.0):.1f}/100 at "
                    f"{top_hs.get('repo_display', 'Repository')}: {top_hs.get('file', 'Hotspot #01')})."
                ),
            })

    any_alert = len(alerts) > 0 or any(s["status"] in ("alert", "speed_at_quality_cost") for s in signals.values())
    any_watch = any(s["status"] == "watch" for s in signals.values())
    overall_status = "ALERT" if any_alert else ("WATCH" if any_watch else "HEALTHY")

    radar_out: dict[str, Any] = {
        "overall_status": overall_status,
        "alerts_count": len(alerts),
        "alerts": alerts,
        "signals": signals,
        "advisory_notes": advisory_notes,
    }
    if dora_advisories:
        radar_out["dora_advisories"] = dora_advisories
    return radar_out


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
    elif (signals.get("dora_ci_flake_rate") or {}).get("status") == "alert":
        handoffs.append({
            "persona": "MeasureUp",
            "envelope": "[PACEMAKER->MEASUREUP]",
            "reason": signals["dora_ci_flake_rate"]["summary"],
        })
    if signals["revert_rate_signal"]["status"] == "alert":
        handoffs.append({
            "persona": "EdgeLord",
            "envelope": "[PACEMAKER->EDGELORD]",
            "reason": signals["revert_rate_signal"]["summary"],
        })
    elif (signals.get("dora_change_failure_rate") or {}).get("status") == "alert":
        handoffs.append({
            "persona": "EdgeLord",
            "envelope": "[PACEMAKER->EDGELORD]",
            "reason": signals["dora_change_failure_rate"]["summary"],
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
            loaded = read_json_safe(store_path, max_bytes=MAX_STORE_JSON_BYTES)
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
    daily_series: list[dict[str, Any]] | None = None,
    commit_events: list[dict[str, Any]] | None = None,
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

    cur_daily_rows = _extract_daily_commit_and_loc_rows(daily_series or [], commit_events or [])
    cur_daily_commits = [r[1] for r in cur_daily_rows]
    cur_daily_loc = [r[2] for r in cur_daily_rows]

    has_data = bool(comparison_summary.get("has_data")) and int(comparison_summary.get("commits", 0)) > 0
    if not has_data:
        empty_stat = compute_bootstrap_ci_and_cliffs_delta([], cur_daily_commits, is_baseline_only=True)
        empty_loc_stat = compute_bootstrap_ci_and_cliffs_delta([], cur_daily_loc, is_baseline_only=True)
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
            "ci_95_low": empty_stat["ci_95_low"],
            "ci_95_high": empty_stat["ci_95_high"],
            "n_resamples": empty_stat["n_resamples"],
            "cliffs_delta": empty_stat["cliffs_delta"],
            "effect_magnitude": empty_stat["effect_magnitude"],
            "confidence_verdict": empty_stat["confidence_verdict"],
            "statistical_confidence": {
                "prior_series_mode": "unavailable",
                "commits_per_active_day": empty_stat,
                "prog_loc_per_active_day": empty_loc_stat,
                "ci_95_low": empty_stat["ci_95_low"],
                "ci_95_high": empty_stat["ci_95_high"],
                "n_resamples": empty_stat["n_resamples"],
                "cliffs_delta": empty_stat["cliffs_delta"],
                "effect_magnitude": empty_stat["effect_magnitude"],
                "confidence_verdict": empty_stat["confidence_verdict"],
            },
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

    # Statistical confidence for period-over-period active-day commits & LOC
    prior_ds = comparison_summary.get("daily_series")
    prior_dc = comparison_summary.get("daily_commits")
    prior_dl = comparison_summary.get("daily_prog_loc")
    if isinstance(prior_ds, list) and prior_ds:
        prior_series_mode = "exact_daily_series"
        prior_commits_arr = [float(d.get("commits", 0)) for d in prior_ds if isinstance(d, dict)]
        prior_loc_arr = [float(d.get("programming_code_insertions", 0)) for d in prior_ds if isinstance(d, dict)]
    elif isinstance(prior_dc, list) and prior_dc:
        prior_series_mode = "exact_daily_series"
        prior_commits_arr = [float(x) for x in prior_dc]
        prior_loc_arr = (
            [float(x) for x in prior_dl]
            if (isinstance(prior_dl, list) and prior_dl)
            else ([round(prior_prog_ins / max(1, prior_ad), 2)] * max(1, prior_ad) if prior_ad > 0 else [])
        )
    elif prior_ad > 0:
        prior_series_mode = "constant_rate_proxy"
        prior_commits_arr = [float(prior_cpad)] * prior_ad
        prior_loc_arr = [round(prior_prog_ins / float(prior_ad), 2)] * prior_ad
    else:
        prior_series_mode = "unavailable"
        prior_commits_arr = []
        prior_loc_arr = []

    if not cur_daily_commits and cur_active_days > 0:
        cur_daily_commits = [float(cur_cpad)] * cur_active_days
    if not cur_daily_loc and cur_active_days > 0:
        cur_daily_loc = [round(cur_prog_ins / float(cur_active_days), 2)] * cur_active_days

    pc_commits_stat = compute_bootstrap_ci_and_cliffs_delta(
        prior_commits_arr,
        cur_daily_commits,
        is_baseline_only=(prior_series_mode == "unavailable"),
    )
    pc_loc_stat = compute_bootstrap_ci_and_cliffs_delta(
        prior_loc_arr,
        cur_daily_loc,
        is_baseline_only=(prior_series_mode == "unavailable"),
    )
    # When prior daily variance is unobserved (constant_rate_proxy), never overclaim statistically_supported
    if prior_series_mode == "constant_rate_proxy":
        if pc_commits_stat["confidence_verdict"] == "statistically_supported":
            pc_commits_stat["confidence_verdict"] = "inconclusive_variance"
        if pc_loc_stat["confidence_verdict"] == "statistically_supported":
            pc_loc_stat["confidence_verdict"] = "inconclusive_variance"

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
        "ci_95_low": pc_commits_stat["ci_95_low"],
        "ci_95_high": pc_commits_stat["ci_95_high"],
        "n_resamples": pc_commits_stat["n_resamples"],
        "cliffs_delta": pc_commits_stat["cliffs_delta"],
        "effect_magnitude": pc_commits_stat["effect_magnitude"],
        "confidence_verdict": pc_commits_stat["confidence_verdict"],
        "statistical_confidence": {
            "prior_series_mode": prior_series_mode,
            "commits_per_active_day": pc_commits_stat,
            "prog_loc_per_active_day": pc_loc_stat,
            "ci_95_low": pc_commits_stat["ci_95_low"],
            "ci_95_high": pc_commits_stat["ci_95_high"],
            "n_resamples": pc_commits_stat["n_resamples"],
            "cliffs_delta": pc_commits_stat["cliffs_delta"],
            "effect_magnitude": pc_commits_stat["effect_magnitude"],
            "confidence_verdict": pc_commits_stat["confidence_verdict"],
        },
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
    dora_metrics: dict[str, Any] | None = None,
    vibes_correlation: dict[str, Any] | None = None,
    bus_factor_and_hotspots: dict[str, Any] | None = None,
    vibes_rework_threshold_pp: float = DEFAULT_VIBES_REWORK_THRESHOLD_PP,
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

    dora_summary: dict[str, Any] | None = None
    if isinstance(dora_metrics, dict) and isinstance(dora_metrics.get("portfolio"), dict):
        dp = dora_metrics["portfolio"]
        cfr_sig = signals.get("dora_change_failure_rate") or {}
        ci_sig = signals.get("dora_ci_flake_rate") or {}
        if cfr_sig.get("status") in ("alert", "watch"):
            register.append({
                "severity": "HIGH" if cfr_sig["status"] == "alert" else "MEDIUM",
                "category": "DORA Change Failure Rate",
                "finding": str(cfr_sig.get("summary") or "Elevated DORA change failure rate."),
                "target": f"Window: {window_label}",
                "recommended_action": "Strengthen pre-deploy smoke checks, staged rollouts, and incident postmortems.",
            })
        if ci_sig.get("status") in ("alert", "watch"):
            register.append({
                "severity": "HIGH" if ci_sig["status"] == "alert" else "MEDIUM",
                "category": "CI Reliability & Flake Rate",
                "finding": str(ci_sig.get("summary") or "Elevated CI flake/rerun rate."),
                "target": f"Window: {window_label}",
                "recommended_action": "Quarantine non-deterministic tests and stabilize flaky CI workflows.",
            })
        dora_summary = {
            "status": dora_metrics.get("status"),
            "pr_review_med_h": (dp.get("pr_metrics") or {}).get("review_turnaround_hours", {}).get("median"),
            "lead_time_med_h": (dp.get("pr_metrics") or {}).get("lead_time_for_changes_hours", {}).get("median"),
            "lead_time_band": (dp.get("pr_metrics") or {}).get("lead_time_for_changes_hours", {}).get("dora_band"),
            "deployments_per_active_week": (dp.get("deployment_frequency") or {}).get("deployments_per_active_week"),
            "deploy_band": (dp.get("deployment_frequency") or {}).get("dora_band"),
            "cfr_pct": (dp.get("change_failure_rate") or {}).get("cfr_pct"),
            "cfr_band": (dp.get("change_failure_rate") or {}).get("dora_band"),
            "ci_flake_pct": (dp.get("ci_reliability") or {}).get("flake_rate_pct"),
            "ci_rerun_pct": (dp.get("ci_reliability") or {}).get("rerun_rate_pct"),
        }

    # Bus-Factor team silos & Churn x Complexity burning files -> Corporate Risk & Technical Debt Register
    bus_factor_summary: dict[str, Any] | None = None
    if isinstance(bus_factor_and_hotspots, dict):
        bf_inner = bus_factor_and_hotspots.get("bus_factor") or {}
        hs_inner = bus_factor_and_hotspots.get("hotspots") or {}
        if bf_inner.get("status") == "analyzed":
            for silo in (bf_inner.get("silo_subsystems") or [])[:5]:
                commits_n = int(silo.get("commits", 0))
                share = float(silo.get("top_contributor_share_pct", 100.0))
                rdisp = str(silo.get("repo_display", "Repository"))
                sub = str(silo.get("subsystem", "Subsystem"))
                register.append({
                    "severity": str(silo.get("risk_level", "MEDIUM")) if str(silo.get("risk_level", "")) in ("HIGH", "MEDIUM", "LOW") else "MEDIUM",
                    "category": "Knowledge Silo / Bus Factor",
                    "finding": f"Bus factor = 1 across {commits_n} window commits ({share:.1f}% single-contributor ownership).",
                    "target": f"{rdisp}: {sub}",
                    "recommended_action": "Pair-review upcoming changes and rotate ownership across >= 2 contributors.",
                })
        top_hs_files = hs_inner.get("top_files") or []
        for item in top_hs_files[:5]:
            if not item.get("is_burning") and item.get("severity") != "HIGH":
                continue
            rdisp = str(item.get("repo_display", "Repository"))
            fpath = str(item.get("file", "Hotspot"))
            score = float(item.get("hotspot_score", 0.0))
            touches = int(item.get("touch_commits", 0))
            plines = int(item.get("prod_lines", 0))
            deep = float(item.get("deep_nesting_rate_pct", 0.0))
            register.append({
                "severity": str(item.get("severity", "MEDIUM")) if str(item.get("severity", "")) in ("HIGH", "MEDIUM", "LOW") else "MEDIUM",
                "category": "Churn x Complexity Hotspot",
                "finding": f"Burning file score {score:.1f}/100 ({touches} touches, {plines:,} prod LOC, {deep:.1f}% deep nesting).",
                "target": f"{rdisp}: {fpath}",
                "recommended_action": "Split high-churn responsibilities into smaller cohesive modules with targeted tests.",
            })
        bus_factor_summary = {
            "status": bus_factor_and_hotspots.get("status", "solo_mode_na"),
            "author_mode": bus_factor_and_hotspots.get("author_mode", l3.get("author_mode", "solo")),
            "knowledge_silo_pct": bf_inner.get("knowledge_silo_pct"),
            "silo_subsystems_count": int(bf_inner.get("silo_subsystems_count") or 0),
            "min_bus_factor": bf_inner.get("min_bus_factor"),
            "burning_files_count": int(hs_inner.get("burning_files_count") or 0),
            "top_hotspot_score": float(top_hs_files[0].get("hotspot_score") or 0.0) if top_hs_files else 0.0,
        }

    # VIBES AI-vs-Human rework & craft summary for Corporate QBR
    vibes_summary: dict[str, Any] | None = None
    if isinstance(vibes_correlation, dict) and vibes_correlation.get("status") == "correlated":
        vp = vibes_correlation.get("portfolio") or {}
        vsp = vp.get("ai_vs_human_split") or {}
        vrw14 = (vp.get("rework_churn") or {}).get("14d") or {}
        vvc = vp.get("velocity_and_craft") or {}
        v_rw14_pct = (vrw14.get("vibes_attested") or {}).get("rework_rate_pct")
        h_rw14_pct = (vrw14.get("human_only") or {}).get("rework_rate_pct")
        d_rw14_pp = vrw14.get("delta_rework_pct")
        if d_rw14_pp is not None and float(d_rw14_pp) >= max(0.0, float(vibes_rework_threshold_pp)):
            register.append({
                "severity": "MEDIUM",
                "category": "AI-Assisted Rework / Churn",
                "finding": (
                    f"VIBES-attested 14d rework ({float(v_rw14_pct or 0.0):.1f}%) exceeds human baseline "
                    f"({float(h_rw14_pct or 0.0):.1f}%) by +{float(d_rw14_pp):.1f} pp."
                ),
                "target": f"Window: {window_label}",
                "recommended_action": "Tighten agent review specs, vertical-slice test gates, and prompt verification loops.",
            })
        vibes_summary = {
            "status": vibes_correlation.get("status"),
            "repos_with_vibes": int(vp.get("repos_with_vibes") or 0),
            "vibes_attested_commits": int(vsp.get("vibes_attested_commits") or 0),
            "vibes_attested_commit_pct": float(vsp.get("vibes_attested_commit_pct") or 0.0),
            "human_only_commits": int(vsp.get("human_only_commits") or 0),
            "vibes_attested_unique_lines": int(vsp.get("vibes_attested_unique_lines") or 0),
            "rework_14d_vibes_pct": v_rw14_pct,
            "rework_14d_human_pct": h_rw14_pct,
            "rework_14d_delta_pp": d_rw14_pp,
            "vibes_test_co_commit_pct": (vvc.get("vibes_attested") or {}).get("test_co_commit_pct"),
            "human_test_co_commit_pct": (vvc.get("human_only") or {}).get("test_co_commit_pct"),
            "top_tools": [
                {"tool_name": m.get("tool_name"), "model_name": m.get("model_name"), "attested_commits": m.get("attested_commits", 0)}
                for m in (vp.get("model_tool_breakdown") or [])[:5]
            ],
        }

    sev_rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    register.sort(key=lambda r: (sev_rank.get(r["severity"], 9), r["category"], r["target"]))

    # Tool & Orchestrator ROI Summary (honest empirical verdict)
    roi_sig = signals["harness_roi_verdict"]
    commit_splitting_suspected = bool(roi_sig.get("commit_splitting_suspected", False))
    if commit_splitting_suspected:
        register.append({
            "severity": "HIGH",
            "category": "Commit-Splitting / Vanity Metric Guard",
            "finding": str(roi_sig.get("summary") or "Commit count surged while median diff collapsed and strict LOC/day stayed flat."),
            "target": f"Window: {window_label}",
            "recommended_action": "Evaluate delivery on surviving vertical slices, strict LOC, and DORA lead time rather than raw commit counts.",
        })
        register.sort(key=lambda r: (sev_rank.get(r["severity"], 9), r["category"], r["target"]))

    ai_pct = round(float(l3.get("co_authored_by_ai_pct", 0.0)), 1)
    orch_commits = int(l3.get("orchestration_marked_commits", 0))
    orch_pct = round(100.0 * orch_commits / max(1, cur_w["commits"]), 1) if cur_w["commits"] > 0 else 0.0
    pace_rose = (
        (has_comp and (period_comparison["commits_per_active_day_ratio"] or 1.0) >= 1.15)
        or (not is_baseline_only and float(inflection.get("headline_multiplier", 1.0)) >= 1.25)
    )
    warning_flags: list[str] = []
    if commit_splitting_suspected:
        warning_flags.append(
            f"Commit-splitting vanity spike flagged: {roi_sig.get('summary') or 'commits surged while diff size collapsed and LOC/day stayed flat.'}"
        )
    if pace_rose and test_status == "ALERT":
        warning_flags.append("Velocity rose while test-touching coverage dropped — speed-at-quality-cost detected.")
    if pace_rose and diff_status == "ALERT":
        warning_flags.append("Velocity rose alongside mega-diff bloat — tighten review & vertical-slice gates.")
    if pace_rose and vs_status == "ALERT":
        warning_flags.append("Velocity rose while vertical-slice test pairing stayed below threshold — pair tests with source edits.")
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

    corp_out: dict[str, Any] = {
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
    if dora_summary is not None:
        corp_out["dora_summary"] = dora_summary
    if bus_factor_summary is not None:
        corp_out["bus_factor_summary"] = bus_factor_summary
    if vibes_summary is not None:
        corp_out["vibes_summary"] = vibes_summary
    return corp_out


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
    vibes_correlation: dict[str, Any] | None = None,
    bus_factor_and_hotspots: dict[str, Any] | None = None,
    vibes_rework_threshold_pp: float = DEFAULT_VIBES_REWORK_THRESHOLD_PP,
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

    # Optional burning hotspots & VIBES rework coaching items for personal retro
    existing_targets = {str(t.get("target") or "") for t in tidy_items}
    personal_bus_factor_summary: dict[str, Any] | None = None
    if isinstance(bus_factor_and_hotspots, dict):
        bf_inner = bus_factor_and_hotspots.get("bus_factor") or {}
        hs_inner = bus_factor_and_hotspots.get("hotspots") or {}
        top_hs = hs_inner.get("top_files") or []
        for item in top_hs[:3]:
            if len(tidy_items) >= 5:
                break
            if not item.get("is_burning"):
                continue
            tgt = f"{item.get('repo_display', 'Repository')}: {item.get('file', 'Hotspot')}"
            if tgt in existing_targets:
                continue
            existing_targets.add(tgt)
            tidy_items.append({
                "priority": len(tidy_items) + 1,
                "kind": "burning_hotspot",
                "target": tgt,
                "detail": f"Hotspot score {float(item.get('hotspot_score') or 0.0):.1f}/100 ({int(item.get('touch_commits') or 0)} touches, {int(item.get('prod_lines') or 0):,} LOC)",
                "action": "Extract volatile logic into smaller cohesive modules with unit tests.",
            })
        personal_bus_factor_summary = {
            "status": bus_factor_and_hotspots.get("status", "solo_mode_na"),
            "author_mode": bus_factor_and_hotspots.get("author_mode", l3.get("author_mode", "solo")),
            "silo_subsystems_count": int(bf_inner.get("silo_subsystems_count") or 0),
            "knowledge_silo_pct": bf_inner.get("knowledge_silo_pct"),
            "burning_files_count": int(hs_inner.get("burning_files_count") or 0),
        }

    personal_vibes_summary: dict[str, Any] | None = None
    if isinstance(vibes_correlation, dict) and vibes_correlation.get("status") == "correlated":
        vp = vibes_correlation.get("portfolio") or {}
        vsp = vp.get("ai_vs_human_split") or {}
        vrw14 = (vp.get("rework_churn") or {}).get("14d") or {}
        vvc = vp.get("velocity_and_craft") or {}
        v_rw14 = (vrw14.get("vibes_attested") or {}).get("rework_rate_pct")
        h_rw14 = (vrw14.get("human_only") or {}).get("rework_rate_pct")
        d_rw14 = vrw14.get("delta_rework_pct")
        if len(tidy_items) < 5 and d_rw14 is not None and float(d_rw14) >= max(0.0, float(vibes_rework_threshold_pp)):
            tidy_items.append({
                "priority": len(tidy_items) + 1,
                "kind": "vibes_rework",
                "target": "AI-Assisted Craft Loop",
                "detail": f"VIBES 14d rework {float(v_rw14 or 0.0):.1f}% vs. human {float(h_rw14 or 0.0):.1f}% ({float(d_rw14):+.1f} pp)",
                "action": "Write tighter specs and run unit tests before accepting agent edits.",
            })
        top_mt = (vp.get("model_tool_breakdown") or [None])[0]
        personal_vibes_summary = {
            "status": vibes_correlation.get("status"),
            "vibes_attested_commits": int(vsp.get("vibes_attested_commits") or 0),
            "vibes_attested_commit_pct": float(vsp.get("vibes_attested_commit_pct") or 0.0),
            "human_only_commits": int(vsp.get("human_only_commits") or 0),
            "vibes_attested_unique_lines": int(vsp.get("vibes_attested_unique_lines") or 0),
            "rework_14d_vibes_pct": v_rw14,
            "rework_14d_human_pct": h_rw14,
            "rework_14d_delta_pp": d_rw14,
            "vibes_test_co_commit_pct": (vvc.get("vibes_attested") or {}).get("test_co_commit_pct"),
            "human_test_co_commit_pct": (vvc.get("human_only") or {}).get("test_co_commit_pct"),
            "primary_tool": top_mt.get("tool_name") if isinstance(top_mt, dict) else None,
            "primary_model": top_mt.get("model_name") if isinstance(top_mt, dict) else None,
        }

    retro_out: dict[str, Any] = {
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
    if personal_bus_factor_summary is not None:
        retro_out["bus_factor_summary"] = personal_bus_factor_summary
    if personal_vibes_summary is not None:
        retro_out["vibes_summary"] = personal_vibes_summary
    return retro_out


def _fmt_hour_12(hour: int) -> str:
    h = int(hour) % 24
    if h == 0:
        return "12 AM"
    if h < 12:
        return f"{h} AM"
    if h == 12:
        return "12 PM"
    return f"{h - 12} PM"


def _compute_peak_focus_window(by_hour: list[dict[str, Any]], width: int = 4) -> dict[str, Any]:
    """Find the contiguous multi-hour window (wrapping midnight) with highest shipping activity."""
    counts = [0] * 24
    for row in by_hour or []:
        h = int(row.get("hour", 0)) % 24
        counts[h] += int(row.get("commits", 0))
    total = sum(counts)
    if total <= 0:
        return {
            "start_hour": 14,
            "end_hour": 18,
            "label": "2 PM – 6 PM",
            "commits": 0,
            "share_pct": 0.0,
            "hours": list(range(14, 18)),
        }
    best_start = 0
    best_sum = -1
    for start in range(24):
        s = sum(counts[(start + offset) % 24] for offset in range(width))
        if s > best_sum:
            best_sum = s
            best_start = start
    end_h = (best_start + width) % 24
    window_hours = [(best_start + offset) % 24 for offset in range(width)]
    return {
        "start_hour": best_start,
        "end_hour": end_h,
        "label": f"{_fmt_hour_12(best_start)} – {_fmt_hour_12(end_h)}",
        "commits": best_sum,
        "share_pct": round(100.0 * best_sum / total, 1),
        "hours": window_hours,
    }


def _natural_window_phrase(window_label: str) -> str:
    """Turn formal window labels like '2026 Annual Review' into natural prose like '2026'."""
    wl = str(window_label or "All-Time").strip()
    if wl.endswith(" Annual Review"):
        return wl[: -len(" Annual Review")]
    if wl == "All-Time":
        return "the audited timeline"
    return wl


def _build_language_segments(
    live: dict[str, Any],
    top_langs: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str, float]:
    """Compute top-4 + Other proportional language segments and statically typed code share."""
    prog_langs = [row for row in (live.get("by_language") or []) if row.get("is_programming")]
    if not prog_langs and top_langs:
        prog_langs = list(top_langs)
    live_prog_loc = sum(int(row.get("code_lines", 0)) for row in prog_langs)
    typed_loc = sum(int(row.get("code_lines", 0)) for row in prog_langs if row.get("language") in TYPED_LANGUAGES)
    typed_share_pct = round(100.0 * typed_loc / live_prog_loc, 1) if live_prog_loc > 0 else 0.0
    top_lang_name = prog_langs[0]["language"] if prog_langs else "Code"

    lang_palette = ["brass", "teal", "copper", "sand", "slate"]
    lang_segments: list[dict[str, Any]] = []
    if live_prog_loc > 0:
        top_four = prog_langs[:4]
        other_loc = max(0, live_prog_loc - sum(int(r.get("code_lines", 0)) for r in top_four))
        for idx, row in enumerate(top_four):
            lines_val = int(row.get("code_lines", 0))
            share = round(100.0 * lines_val / live_prog_loc, 1)
            if lines_val > 0:
                lang_segments.append({
                    "language": str(row.get("language") or "Code"),
                    "lines": lines_val,
                    "lines_fmt": fmt_compact(lines_val),
                    "share_pct": share,
                    "color": lang_palette[idx % len(lang_palette)],
                })
        if other_loc > 0:
            lang_segments.append({
                "language": "Other",
                "lines": other_loc,
                "lines_fmt": fmt_compact(other_loc),
                "share_pct": round(100.0 * other_loc / live_prog_loc, 1),
                "color": "slate",
            })
    else:
        lang_segments.append({
            "language": top_lang_name,
            "lines": int(live.get("programming_code_lines") or 0),
            "lines_fmt": fmt_compact(live.get("programming_code_lines") or 0),
            "share_pct": 100.0,
            "color": "brass",
        })
    return lang_segments, top_lang_name, typed_share_pct


def _build_month_points(monthly_series: list[dict[str, Any]], inflection_month: str) -> list[dict[str, Any]]:
    month_names = {
        "01": "Jan", "02": "Feb", "03": "Mar", "04": "Apr",
        "05": "May", "06": "Jun", "07": "Jul", "08": "Aug",
        "09": "Sep", "10": "Oct", "11": "Nov", "12": "Dec",
    }
    points: list[dict[str, Any]] = []
    for row in (monthly_series or [])[-12:]:
        m_str = str(row.get("month") or "")
        short_m = m_str[5:7] if len(m_str) >= 7 else m_str
        points.append({
            "month": m_str,
            "label": month_names.get(short_m, m_str[-3:] or "M"),
            "commits": int(row.get("solo_commits") or 0),
            "pace": round(float(row.get("commits_per_active_day") or 0.0), 1),
            "is_post": bool(inflection_month and m_str >= inflection_month),
        })
    return points


def _compute_focus_habits(
    daily_series: list[dict[str, Any]] | None,
    repos: list[dict[str, Any]] | None,
    l3: dict[str, Any],
    use_subsystems: bool = False,
) -> dict[str, Any]:
    """Compute focus vs. context-switching distribution and daily craft habit shares."""
    days = [d for d in (daily_series or []) if int(d.get("commits") or 0) > 0]
    total_days = len(days)
    key = "active_subsystems_count" if use_subsystems else "active_repos_count"
    unit_plural = "subsystems" if use_subsystems else "projects"

    if total_days > 0:
        deep_cnt = sum(1 for d in days if int(d.get(key) or 1) <= 2)
        multi_cnt = sum(1 for d in days if 3 <= int(d.get(key) or 1) <= 4)
        juggle_cnt = sum(1 for d in days if int(d.get(key) or 1) >= 5)
        deep_pct = round(100.0 * deep_cnt / total_days, 1)
        multi_pct = round(100.0 * multi_cnt / total_days, 1)
        juggle_pct = round(max(0.0, 100.0 - deep_pct - multi_pct), 1)
    else:
        deep_cnt = multi_cnt = juggle_cnt = 0
        deep_pct, multi_pct, juggle_pct = 100.0, 0.0, 0.0

    total_commits = max(1, int(l3.get("commits") or 0))
    repo_list = sorted((repos or []), key=lambda r: int(r.get("commits") or 0), reverse=True)
    top3_commits = sum(int(r.get("commits") or 0) for r in repo_list[:3])
    top3_share_pct = round(min(100.0, 100.0 * top3_commits / total_commits), 1) if repo_list else 100.0

    doc_pct = round(float(l3.get("doc_touching_pct") or 0.0), 1)
    test_pct = round(float(l3.get("test_touching_pct") or 0.0), 1)
    active_density = float(l3.get("active_day_density_pct") or 0.0)
    rest_days_pct = round(max(0.0, 100.0 - active_density), 1)

    return {
        "unit_plural": unit_plural,
        "total_active_days": total_days,
        "deep_days": deep_cnt,
        "multi_days": multi_cnt,
        "juggle_days": juggle_cnt,
        "deep_focus_pct": deep_pct,
        "multi_track_pct": multi_pct,
        "high_switch_pct": juggle_pct,
        "top3_share_pct": top3_share_pct,
        "doc_touching_pct": doc_pct,
        "test_touching_pct": test_pct,
        "rest_days_pct": rest_days_pct,
    }


def _compute_value_economics(
    l3: dict[str, Any],
    l4: dict[str, Any] | None,
    live: dict[str, Any],
    benchmarks: dict[str, Any] | None,
    debt_hotspots: dict[str, Any] | None,
    workspace_inventory: dict[str, Any] | None,
    live_code_cx: dict[str, Any] | None,
    cur_rev_pct: float = 0.0,
) -> dict[str, Any]:
    """Compute value-economics, code retention, IP ownership, toolchain mix, and governance posture."""
    l4 = l4 or {}
    benchmarks = benchmarks or {}
    debt_hotspots = debt_hotspots or {}
    workspace_inventory = workspace_inventory or {}
    live_code_cx = live_code_cx or {}

    total_commits = int(l3.get("commits") or 0)
    owned_commits = int((l4.get("solo_in_owned_repos") or {}).get("commits") or total_commits)
    fork_commits = int((l4.get("solo_in_upstream_oss_forks") or {}).get("commits") or 0)
    owned_share_pct = round(100.0 * owned_commits / max(1, total_commits), 1)

    l3_ins = int(l3.get("programming_code_insertions") or 0)
    l3_del = int(l3.get("programming_code_deletions") or 0)
    live_loc = int(live.get("programming_code_lines") or 0)

    if l3_ins > 0 and live_loc <= l3_ins:
        retention_pct = round(100.0 * live_loc / l3_ins, 1)
        retention_label = "Surviving IP Retention"
        retention_detail = f"{fmt_compact(live_loc)} live lines surviving from {fmt_compact(l3_ins)} added"
    elif l3_ins > 0:
        net_added = max(0, l3_ins - l3_del)
        retention_pct = round(100.0 * net_added / l3_ins, 1)
        retention_label = "Net Code Retention"
        retention_detail = f"+{fmt_compact(net_added)} net retained ({fmt_compact(live_loc)} live codebase)"
    else:
        retention_pct = 0.0
        retention_label = "Live Production Code"
        retention_detail = f"{fmt_compact(live_loc)} surviving live production lines"

    clean_landing_pct = round(max(0.0, 100.0 - float(cur_rev_pct)), 2)
    revert_commits = l3.get("revert_commits")
    if revert_commits is None:
        revert_commits = int(round(total_commits * float(cur_rev_pct) / 100.0))
    else:
        revert_commits = int(revert_commits)

    missing_ci_list = debt_hotspots.get("repos_missing_ci") or []
    missing_ci_count = len(missing_ci_list)
    owned_repos_total = int(
        workspace_inventory.get("canonical_owned_repos")
        or live.get("canonical_repos")
        or max(missing_ci_count, int(l3.get("active_repos_count") or 1))
    )
    owned_repos_total = max(owned_repos_total, missing_ci_count, 1)
    ci_covered = max(0, owned_repos_total - missing_ci_count)
    ci_coverage_pct = round(100.0 * ci_covered / owned_repos_total, 1)

    oversized_total = int(
        debt_hotspots.get("oversized_files_total_count")
        or len(debt_hotspots.get("oversized_files") or [])
    )

    functions_count = int(live_code_cx.get("functions") or 0)
    avg_fn = float(live_code_cx.get("avg_lines_per_function") or 0.0)
    deep_nest = float(live_code_cx.get("deep_nesting_rate_pct") or 0.0)
    flat_flow_pct = round(max(0.0, 100.0 - deep_nest), 1)
    shell_false_guards = int(live_code_cx.get("shell_false_guards") or 0)
    shell_true_calls = int(live_code_cx.get("shell_true_calls") or 0)
    ci_contract_files = int(live_code_cx.get("ci_or_contract_files") or 0)

    # Human-friendly toolchain mix from orchestration_marker_counts
    raw_markers = l3.get("orchestration_marker_counts") or {}
    marker_labels = [
        ("maestro", "Maestro"),
        ("claude", "Claude"),
        ("maestro_playbooks", "Playbooks"),
        ("harness", "Harness"),
        ("codex", "Codex"),
        ("crew", "Crew"),
        ("cursor", "Cursor"),
    ]
    toolchain_top = [
        {"name": label, "count": int(raw_markers.get(key) or 0)}
        for key, label in marker_labels
        if int(raw_markers.get(key) or 0) > 0
    ]
    toolchain_top.sort(key=lambda x: x["count"], reverse=True)
    toolchain_top = toolchain_top[:4]

    fte_low = float(benchmarks.get("fte_range_low") or 0.0)
    fte_high = float(benchmarks.get("fte_range_high") or 0.0)
    post_wk = float(benchmarks.get("post_inflection_commits_per_week") or 0.0)

    return {
        "owned_commits": owned_commits,
        "fork_commits": fork_commits,
        "owned_share_pct": owned_share_pct,
        "retention_pct": retention_pct,
        "retention_label": retention_label,
        "retention_detail": retention_detail,
        "clean_landing_pct": clean_landing_pct,
        "revert_commits": revert_commits,
        "owned_repos_total": owned_repos_total,
        "missing_ci_count": missing_ci_count,
        "ci_covered": ci_covered,
        "ci_coverage_pct": ci_coverage_pct,
        "oversized_total": oversized_total,
        "functions_count": functions_count,
        "avg_fn": avg_fn,
        "flat_flow_pct": flat_flow_pct,
        "shell_false_guards": shell_false_guards,
        "shell_true_calls": shell_true_calls,
        "ci_contract_files": ci_contract_files,
        "toolchain_top": toolchain_top,
        "fte_low": fte_low,
        "fte_high": fte_high,
        "post_commits_per_week": post_wk,
    }


def _compute_personal_improvement_areas(
    personal_retro: dict[str, Any],
    focus_habits: dict[str, Any],
    value_econ: dict[str, Any],
    cur_vs: float,
    cur_med: float,
    streak: dict[str, Any],
    use_subsystems: bool = False,
) -> list[dict[str, Any]]:
    """Build 3 public-safe, data-driven, honest self-coaching improvement areas (zero private repo names, zero status words)."""
    sust = personal_retro.get("sustainability_gauge") or {}
    late_night_pct = float(sust.get("late_night_pct", 0.0))
    weekend_pct = float(sust.get("weekend_pct", 0.0))
    streak_days = int(streak.get("days", 0))
    high_switch_pct = float(focus_habits.get("high_switch_pct", 0.0))
    oversized_total = int(value_econ.get("oversized_total", 0))
    missing_ci = int(value_econ.get("missing_ci_count", 0))
    unit_plural = focus_habits.get("unit_plural", "projects")

    areas: list[dict[str, Any]] = []

    # 1. Energy & Recovery Pacing
    if late_night_pct >= 25.0 or weekend_pct >= 30.0 or streak_days >= 21:
        areas.append({
            "priority": "01",
            "title": "Protect Offline Recovery & Sleep Boundaries",
            "metric": f"{late_night_pct:.0f}% late-night · {weekend_pct:.0f}% weekend",
            "accent": "copper",
            "action": (
                f"After a {streak_days}-day streak, schedule deliberate zero-commit rest days and pull late-night sessions earlier so pace stays sustainable."
                if streak_days >= 14
                else "Pull evening shipping earlier and block off dedicated offline recovery days to protect long-term creative energy."
            ),
        })
    else:
        areas.append({
            "priority": "01",
            "title": "Keep Protecting Your Sustainable Rhythm",
            "metric": f"{late_night_pct:.0f}% late-night · {weekend_pct:.0f}% weekend",
            "accent": "teal",
            "action": "Your off-hours boundaries look balanced — guard your peak 4-hour flow block from meetings and shallow tasks.",
        })

    # 2. Focus Fragmentation & Vertical Slices
    if high_switch_pct >= 20.0:
        areas.append({
            "priority": "02",
            "title": "Trim High Context-Switching Days",
            "metric": f"{high_switch_pct:.0f}% days with 5+ {unit_plural}",
            "accent": "brass",
            "action": (
                f"Nearly a third of active days span 5+ {unit_plural} (vertical slices at {cur_vs:.0f}%). "
                "Batch work into 1–2 primary tracks per day and pair tests in the same change."
                if cur_vs < 35.0
                else f"Batch deep-work days around 1–2 primary {unit_plural} to reduce context-switch drag and finish larger milestones cleanly."
            ),
        })
    elif cur_vs < 35.0:
        areas.append({
            "priority": "02",
            "title": "Pair More Features & Tests Atomically",
            "metric": f"{cur_vs:.1f}% vertical slices",
            "accent": "brass",
            "action": f"Lift code + test co-updates from {cur_vs:.0f}% toward 40%+ so every new feature lands verified in one tight pass.",
        })
    elif cur_med > 140.0:
        areas.append({
            "priority": "02",
            "title": "Keep Individual Changes Tighter",
            "metric": f"{cur_med:.0f}-line median change",
            "accent": "brass",
            "action": f"Break larger sweeps down from a {cur_med:.0f}-line median toward <120 lines for faster reviews and easier rollbacks.",
        })
    else:
        areas.append({
            "priority": "02",
            "title": "Expand Atomic Feature-Plus-Test Loops",
            "metric": f"{cur_vs:.1f}% vertical slices",
            "accent": "teal",
            "action": "Your daily focus and diff sizing are tight — keep pairing behavior changes with automated checks in every milestone.",
        })

    # 3. Modularization & Automated CI Safety Nets
    if oversized_total > 0 or missing_ci > 0:
        parts = []
        if oversized_total > 0:
            parts.append(f"{fmt_int(oversized_total)} files >800 lines")
        if missing_ci > 0:
            parts.append(f"{fmt_int(missing_ci)} projects without CI")
        areas.append({
            "priority": "03",
            "title": "Split Oversized Files & Add CI Safety Nets",
            "metric": " · ".join(parts),
            "accent": "copper" if (oversized_total >= 10 or missing_ci >= 5) else "brass",
            "action": (
                "Dedicate one tidy pass per week to decomposing long modules and dropping a starter CI workflow into active repositories."
                if (oversized_total > 0 and missing_ci > 0)
                else (
                    "Refactor the longest production files into smaller, focused modules before adding new features."
                    if oversized_total > 0
                    else "Add lightweight automated test workflows to remaining repositories so regressions are caught automatically."
                )
            ),
        })
    else:
        areas.append({
            "priority": "03",
            "title": "Deepen Architecture & Documentation Craft",
            "metric": f"{focus_habits['doc_touching_pct']:.0f}% documented",
            "accent": "teal",
            "action": "Zero oversized modules or CI gaps detected — keep capturing architectural decisions alongside clean, small modules.",
        })

    return areas


def build_social_story(
    window_label: str,
    scope_profile: str,
    branding_label: str,
    maestro_url: str | None,
    public_share_safe: bool,
    l3: dict[str, Any],
    live: dict[str, Any],
    overall_summary: dict[str, Any],
    pre_summary: dict[str, Any],
    post_summary: dict[str, Any],
    overall_commit_cx: dict[str, Any],
    pre_commit_cx: dict[str, Any],
    active_commit_cx: dict[str, Any],
    overall_p90_diff: float,
    pre_p90_diff: float,
    post_p90_diff: float,
    inflection: dict[str, Any],
    period_comparison: dict[str, Any],
    concurrency: dict[str, Any],
    quality_radar: dict[str, Any],
    top_langs: list[dict[str, Any]],
    streak: dict[str, Any],
    monthly_series: list[dict[str, Any]],
    eras: list[dict[str, Any]],
    personal_retro: dict[str, Any] | None = None,
    chronotype_summary: dict[str, Any] | None = None,
    l4: dict[str, Any] | None = None,
    daily_series: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build hash-free, jargon-free 7-slide Social Achievement Celebration carousel combining personal wins + velocity scale."""
    is_baseline_only = inflection.get("status") == "baseline_only"
    has_comp = bool(period_comparison.get("has_comparison"))
    mult = float(inflection.get("headline_multiplier", 1.0))
    use_subsystems = concurrency.get("primary_mode") == "subsystems"
    period_label = str(period_comparison.get("period_label") or "Period")
    cw = period_comparison.get("current_window") or {}
    pw = period_comparison.get("prior_window") or {}
    deltas = period_comparison.get("deltas") or {}
    cpad_ratio = period_comparison.get("commits_per_active_day_ratio")
    nat_window = _natural_window_phrase(window_label)

    # Consistent denominator discipline:
    if has_comp:
        basis_label = f"Prior Period → {window_label} ({period_label})"
        prior_since = str(pw.get("since") or "")
        cur_since = str(cw.get("since") or "")
        if period_label == "YoY" and len(prior_since) >= 4 and len(cur_since) >= 4:
            prior_short = prior_since[:4]
            cur_short = cur_since[:4]
            basis_label = f"{prior_short} → {cur_short} Year-over-Year"
        else:
            prior_short = "Prior Period"
            cur_short = window_label

        cur_pace = float(cw.get("commits_per_active_day") or overall_summary.get("commits_per_active_day") or 0.0)
        pri_pace = float(pw.get("commits_per_active_day") or 0.0)
        cur_weekly = float(cw.get("commits_per_calendar_week") or 0.0)
        pri_weekly = float(pw.get("commits_per_calendar_week") or 0.0)
        cur_test = float(cw.get("test_touching_pct") or overall_summary.get("test_touching_pct") or 0.0)
        pri_test = float(pw.get("test_touching_pct") or 0.0)
        test_delta_pts = deltas.get("test_touching_delta_pts")
        if test_delta_pts is None:
            test_delta_pts = round(cur_test - pri_test, 1)

        cur_med = float(cw.get("median_diff_lines") or overall_summary.get("median_diff_lines") or 0.0)
        pri_med = float(pw.get("median_diff_lines") or 0.0)
        med_delta_pct = deltas.get("median_diff_delta_pct")
        if med_delta_pct is None:
            med_delta_pct = safe_delta_pct(cur_med, pri_med)

        cur_p90 = float(cw.get("p90_diff_lines") or overall_p90_diff or 0.0)
        pri_p90 = float(pw.get("p90_diff_lines") or 0.0)
        p90_delta_pct = deltas.get("p90_diff_delta_pct")
        if p90_delta_pct is None:
            p90_delta_pct = safe_delta_pct(cur_p90, pri_p90)

        cur_rev = float(cw.get("revert_rate_pct") if cw.get("revert_rate_pct") is not None else overall_summary.get("revert_rate_pct", 0.0))
        pri_rev = float(pw.get("revert_rate_pct") or 0.0)
        rev_delta_pts = deltas.get("revert_rate_delta_pts")
        if rev_delta_pts is None:
            rev_delta_pts = round(cur_rev - pri_rev, 2)

        cur_vs = float(cw.get("vertical_slice_pct") or overall_commit_cx.get("vertical_slice_pct") or 0.0)
        pri_vs = float(pw.get("vertical_slice_pct") or 0.0)
        vs_delta_pts = deltas.get("vertical_slice_delta_pts")
        if vs_delta_pts is None:
            vs_delta_pts = round(cur_vs - pri_vs, 1)

        cur_loc = int(cw.get("programming_code_insertions") or l3.get("programming_code_insertions") or 0)
        pri_loc = int(pw.get("programming_code_insertions") or 0)
        cur_conc = int(cw.get("active_subsystems_count") if use_subsystems else cw.get("active_repos_count") or 0)
        pri_conc = int(pw.get("active_subsystems_count") if use_subsystems else pw.get("active_repos_count") or 0)
    elif not is_baseline_only:
        basis_label = "Pre-Inflection → Post-Inflection"
        prior_short = "Pre-Inflection"
        cur_short = "Post-Inflection"

        cur_pace = float(post_summary.get("commits_per_active_day") or 0.0)
        pri_pace = float(pre_summary.get("commits_per_active_day") or 0.0)
        cur_weekly = round(cur_pace * 7.0, 1)
        pri_weekly = round(pri_pace * 7.0, 1)
        cur_test = float(post_summary.get("test_touching_pct") or 0.0)
        pri_test = float(pre_summary.get("test_touching_pct") or 0.0)
        test_delta_pts = round(cur_test - pri_test, 1)

        cur_med = float(post_summary.get("median_diff_lines") or 0.0)
        pri_med = float(pre_summary.get("median_diff_lines") or 0.0)
        med_delta_pct = safe_delta_pct(cur_med, pri_med)

        cur_p90 = float(post_p90_diff or overall_p90_diff or 0.0)
        pri_p90 = float(pre_p90_diff or overall_p90_diff or 0.0)
        p90_delta_pct = safe_delta_pct(cur_p90, pri_p90)

        cur_rev = float(post_summary.get("revert_rate_pct") or 0.0)
        pri_rev = float(pre_summary.get("revert_rate_pct") or 0.0)
        rev_delta_pts = round(cur_rev - pri_rev, 2)

        cur_vs = float(active_commit_cx.get("vertical_slice_pct") or 0.0)
        pri_vs = float(pre_commit_cx.get("vertical_slice_pct") or 0.0)
        vs_delta_pts = round(cur_vs - pri_vs, 1)

        cur_loc = int(post_summary.get("programming_code_insertions") or l3.get("programming_code_insertions") or 0)
        pri_loc = int(pre_summary.get("programming_code_insertions") or 0)
        cur_conc = int(concurrency.get("total_active_subsystems") if use_subsystems else l3.get("active_repos_count") or 0)
        pri_conc = max(1, int(round(cur_conc / max(1.0, mult))))
    else:
        basis_label = f"{window_label} Baseline Profile"
        prior_short = "1.0× Baseline"
        cur_short = window_label

        cur_pace = float(overall_summary.get("commits_per_active_day") or 0.0)
        pri_pace = cur_pace
        cal_weeks = max(1.0 / 7.0, float(l3.get("calendar_days") or 7) / 7.0)
        cur_weekly = round(float(l3.get("commits") or 0) / cal_weeks, 1)
        pri_weekly = cur_weekly
        cur_test = float(overall_summary.get("test_touching_pct") or 0.0)
        pri_test = cur_test
        test_delta_pts = None

        cur_med = float(overall_summary.get("median_diff_lines") or 0.0)
        pri_med = cur_med
        med_delta_pct = None

        cur_p90 = float(overall_p90_diff or 0.0)
        pri_p90 = cur_p90
        p90_delta_pct = None

        cur_rev = float(overall_summary.get("revert_rate_pct") or 0.0)
        pri_rev = cur_rev
        rev_delta_pts = None

        cur_vs = float(overall_commit_cx.get("vertical_slice_pct") or 0.0)
        pri_vs = cur_vs
        vs_delta_pts = None

        cur_loc = int(l3.get("programming_code_insertions") or 0)
        pri_loc = cur_loc
        cur_conc = int(concurrency.get("total_active_subsystems") if use_subsystems else l3.get("active_repos_count") or 0)
        pri_conc = cur_conc

    # Language composition, survival, ownership, and personal wins synthesis
    lang_segments, top_lang_name, typed_share_pct = _build_language_segments(live, top_langs)
    value_econ = _compute_value_economics(
        l3=l3, l4=l4, live=live, benchmarks=None, debt_hotspots=None,
        workspace_inventory=None, live_code_cx=None, cur_rev_pct=cur_rev,
    )
    pr_data = personal_retro or {}
    bests = pr_data.get("personal_bests") or {}
    archetype = str(pr_data.get("archetype") or "Systems Builder")
    chron = chronotype_summary or {}
    focus_window = _compute_peak_focus_window(chron.get("by_hour") or [], width=4)
    clean_landing_pct = value_econ["clean_landing_pct"]
    revert_commits = value_econ["revert_commits"]
    doc_pct = float(l3.get("doc_touching_pct") or 0.0)
    fork_commits = value_econ["fork_commits"]
    retention_pct = value_econ["retention_pct"]
    pruned_lines = int(l3.get("programming_code_deletions") or 0)

    # Fallback busiest/cleanup day if personal_retro wasn't passed (backward-compat)
    busiest = bests.get("busiest_day") or {}
    if not busiest and daily_series:
        top_day = max(daily_series, key=lambda d: int(d.get("commits") or 0))
        busiest = {
            "date": top_day.get("date", "N/A"),
            "commits": int(top_day.get("commits") or 0),
            "programming_code_insertions": int(top_day.get("programming_code_insertions") or 0),
        }
    busiest_commits = int(busiest.get("commits") or 0)
    busiest_date = str(busiest.get("date") or "N/A")
    cleanup = bests.get("biggest_cleanup_day") or {}
    cleanup_del = int(cleanup.get("lines_deleted") or 0)
    cleanup_date = str(cleanup.get("date") or "N/A")

    # Headline & subtitle (celebrating genuine growth; staying candid when quality guardrails or commit-splitting flag!)
    roi_sig_social = (quality_radar.get("signals") or {}).get("harness_roi_verdict") or {}
    vanity_or_quality_caution = (
        roi_sig_social.get("status") == "speed_at_quality_cost"
        or bool(roi_sig_social.get("commit_splitting_suspected", False))
    )
    if vanity_or_quality_caution:
        headline = f"{window_label}: Pace vs. Craft Reality Check"
        subtitle = (
            f"{fmt_int(l3['commits'])} verified updates logged ({cur_pace:.1f}/active day), "
            f"with commit-sizing or guardrail review recommended before celebrating raw pace."
        )
    elif has_comp and cpad_ratio is not None and cpad_ratio >= 1.15:
        headline = f"{window_label}: {cpad_ratio:.1f}× Faster Delivery Pace {period_label}"
        subtitle = (
            f"{fmt_int(l3['commits'])} verified milestones shipped at {clean_landing_pct:.2f}% clean-landing reliability "
            f"with a {streak['days']}-day streak and {cur_test:.1f}% automated tests."
        )
    elif not is_baseline_only and mult >= 1.15:
        headline = f"{window_label}: {mult:.1f}× Sustained Delivery Step-Change"
        subtitle = (
            f"Daily shipping rose from {pri_pace:.1f} to {cur_pace:.1f} updates/active day "
            f"with {clean_landing_pct:.2f}% clean landings and {cur_test:.1f}% automated tests."
        )
    else:
        scope_text = "Core Product" if scope_profile == "single-repo" else "Builder Portfolio"
        headline = f"{window_label} {scope_text} Milestones"
        subtitle = (
            f"{fmt_int(l3['commits'])} verified software updates across {l3['active_days']} active day(s) "
            f"with {clean_landing_pct:.2f}% clean landings and {cur_test:.1f}% automated tests."
        )

    # --- Slide 1: hook_inflection (Breakout Growth Curve) ---
    inf_month = str(inflection.get("date") or "")[:7] if not is_baseline_only else ""
    month_points = _build_month_points(monthly_series, inf_month)

    if vanity_or_quality_caution:
        s1_stat = f"{mult:.1f}× Raw Pace"
        s1_delta = "Guardrail Review"
        s1_copy = (
            f"Daily updates shifted from {pri_pace:.1f} to {cur_pace:.1f}/day, "
            f"but commit-sizing or quality guardrails flagged trade-offs to fix before claiming net lift."
        )
    elif has_comp and cpad_ratio is not None:
        s1_stat = f"{cpad_ratio:.1f}× {period_label}"
        s1_delta = fmt_signed_pct(period_comparison.get("commits_per_active_day_delta_pct"))
        s1_copy = (
            f"What a breakthrough year: daily pace climbed from {pri_pace:.1f} to {cur_pace:.1f} updates/day "
            f"across {fmt_int(l3['commits'])} verified milestones in {nat_window}."
        )
    elif not is_baseline_only:
        s1_stat = f"{mult:.1f}× Lift"
        s1_delta = fmt_signed_pct(safe_delta_pct(cur_pace, pri_pace))
        s1_copy = (
            f"Sustained shipping accelerated from {pri_pace:.1f} to {cur_pace:.1f} updates per active day "
            f"once structured workflow orchestration clicked."
        )
    else:
        s1_stat = f"{cur_pace:.1f}/day"
        s1_delta = "1.0× Baseline"
        s1_copy = (
            f"Verified baseline of {fmt_int(l3['commits'])} milestones shipped across {l3['active_days']} active day(s) "
            f"with {clean_landing_pct:.2f}% clean-landing reliability."
        )

    conc_unit_short = "Subsystems / Wk" if use_subsystems else "Products / Mo"
    conc_peak_val = (
        int(concurrency.get("peak_active_subsystems_week") or concurrency.get("total_active_subsystems") or 0)
        if use_subsystems
        else int(concurrency.get("peak_active_repos_month") or l3.get("active_repos_count") or 0)
    )

    slide_1 = {
        "slide": 1,
        "id": "hook_inflection",
        "eyebrow": f"{window_label} · Guardrail Check" if vanity_or_quality_caution else f"{window_label} · Breakthrough Year",
        "title": "Pace vs. Craft Reality Check" if vanity_or_quality_caution else "A Step-Change Worth Celebrating",
        "stat": s1_stat,
        "copy": s1_copy,
        "kpis": [
            {"value": fmt_int(l3["commits"]), "label": "Shipped Updates", "accent": "brass"},
            {"value": fmt_compact(l3["programming_code_insertions"]), "label": "Production Code Added"},
            {"value": f"{streak['days']} days", "label": "Longest Streak"},
            {"value": f"{clean_landing_pct:.2f}%", "label": "Clean Landings", "accent": "teal"},
        ],
        "visual": {
            "type": "monthly_sparkline",
            "caption": "Monthly Shipping Momentum (Updates / Active Day)",
            "before_label": prior_short,
            "before_value": f"{pri_pace:.1f}/day",
            "after_label": cur_short,
            "after_value": f"{cur_pace:.1f}/day",
            "delta_badge": s1_delta,
            "inflection_month": inf_month or None,
            "series": month_points,
        },
    }

    # --- Slide 2: yoy_comparison (Growth Leap) ---
    conc_bar_label = "Active Subsystems" if use_subsystems else "Active Products"
    pace_delta_str = (
        f"{cpad_ratio:.1f}×" if (has_comp and cpad_ratio is not None)
        else (f"{mult:.1f}×" if not is_baseline_only else "1.0×")
    )
    weekly_ratio = safe_ratio(cur_weekly, pri_weekly) if pri_weekly > 0 else None
    weekly_delta_str = (
        f"{weekly_ratio:.1f}×" if (has_comp or not is_baseline_only) and weekly_ratio is not None else "Baseline"
    )
    conc_delta_int = cur_conc - pri_conc
    conc_delta_str = (
        f"{conc_delta_int:+d}" if (has_comp or not is_baseline_only) and pri_conc > 0 else "Baseline"
    )
    loc_ratio = safe_ratio(float(cur_loc), float(pri_loc)) if pri_loc > 0 else None
    loc_delta_str = (
        f"{loc_ratio:.1f}×" if (has_comp or not is_baseline_only) and loc_ratio is not None else "Baseline"
    )

    s2_stat = (
        f"{fmt_int(l3['commits'])} Updates"
        if not (has_comp and period_comparison.get("commits_ratio") is not None)
        else f"{period_comparison['commits_ratio']:.1f}× Output"
    )
    s2_copy = (
        f"Every core growth milestone expanded together in {nat_window}: "
        f"{fmt_int(l3['commits'])} verified updates and {fmt_compact(l3['programming_code_insertions'])} lines of production code."
        if has_comp
        else f"Comparing {prior_short.lower()} to {cur_short.lower()} highlights compounding gains across pace, scope, and {fmt_compact(live['programming_code_lines'])} surviving live lines."
    )

    slide_2 = {
        "slide": 2,
        "id": "yoy_comparison",
        "eyebrow": f"Growth Leap · {basis_label}",
        "title": "Before vs. After Output Milestones",
        "stat": s2_stat,
        "copy": s2_copy,
        "kpis": [
            {"value": fmt_int(l3["commits"]), "label": "Verified Updates", "accent": "brass"},
            {"value": fmt_compact(live["programming_code_lines"]), "label": "Surviving Live Code"},
            {"value": fmt_int(l3["active_days"]), "label": "Active Days"},
            {"value": fmt_int(cur_conc), "label": conc_bar_label, "accent": "teal"},
        ],
        "visual": {
            "type": "comparison_bars",
            "prior_legend": prior_short,
            "current_legend": cur_short,
            "rows": [
                {
                    "label": "Daily Pace (Updates / Active Day)",
                    "prior_val": round(pri_pace, 1),
                    "current_val": round(cur_pace, 1),
                    "prior_str": f"{pri_pace:.1f}/d",
                    "current_str": f"{cur_pace:.1f}/d",
                    "delta_badge": pace_delta_str,
                },
                {
                    "label": "Weekly Output (Updates / Week)",
                    "prior_val": round(pri_weekly, 1),
                    "current_val": round(cur_weekly, 1),
                    "prior_str": f"{pri_weekly:.1f}/wk",
                    "current_str": f"{cur_weekly:.1f}/wk",
                    "delta_badge": weekly_delta_str,
                },
                {
                    "label": conc_bar_label,
                    "prior_val": pri_conc,
                    "current_val": cur_conc,
                    "prior_str": fmt_int(pri_conc),
                    "current_str": fmt_int(cur_conc),
                    "delta_badge": conc_delta_str,
                },
                {
                    "label": "Production Code Added",
                    "prior_val": pri_loc,
                    "current_val": cur_loc,
                    "prior_str": fmt_compact(pri_loc),
                    "current_str": fmt_compact(cur_loc),
                    "delta_badge": loc_delta_str,
                },
            ],
        },
    }

    # --- Slide 3: quality_proof (Craft Milestones Under Scale) ---
    if pri_rev > 0 and cur_rev > 0 and pri_rev > cur_rev:
        rollback_badge = f"{pri_rev / cur_rev:.1f}× safer"
    elif pri_rev > 0 and cur_rev == 0:
        rollback_badge = "Zero rollbacks"
    elif rev_delta_pts is not None:
        rollback_badge = fmt_signed_pts(rev_delta_pts, decimals=2)
    else:
        rollback_badge = "Baseline"

    test_badge = fmt_signed_pts(test_delta_pts, decimals=1) if test_delta_pts is not None else "Baseline"
    diff_badge = fmt_signed_pct(med_delta_pct) if med_delta_pct is not None else "Baseline"
    if vs_delta_pts is None:
        vs_badge = "Baseline"
    elif abs(vs_delta_pts) < 0.5:
        vs_badge = "Held steady"
    else:
        vs_badge = fmt_signed_pts(vs_delta_pts, decimals=1)

    p90_sub = (
        f"Large-change tail (p90): {fmt_int(pri_p90)} → {fmt_int(cur_p90)} lines ({fmt_signed_pct(p90_delta_pct)})"
        if (has_comp or not is_baseline_only) and pri_p90 > 0 and cur_p90 > 0 and p90_delta_pct is not None
        else f"Large-change tail (p90) held at {fmt_int(cur_p90)} lines"
    )

    s3_stat = f"{clean_landing_pct:.2f}% Clean" if cur_rev <= 0.25 else f"{cur_test:.1f}% Tested"
    s3_copy = (
        f"The proudest win isn't speed alone — it's craft under scale: {cur_test:.1f}% automated tests, "
        f"{cur_med:.0f}-line median changes, and {clean_landing_pct:.2f}% clean landings."
    )

    has_before_after = has_comp or (not is_baseline_only)
    slide_3 = {
        "slide": 3,
        "id": "quality_proof",
        "eyebrow": f"Craft Wins at Scale · {basis_label}",
        "title": "Faster Shipping, Cleaner Craft",
        "stat": s3_stat,
        "copy": s3_copy,
        "kpis": [
            {"value": f"{cur_test:.1f}%", "label": "Automated Tests", "accent": "brass"},
            {"value": f"{cur_med:.0f} lines", "label": "Tighter Diffs"},
            {"value": f"{cur_rev:.2f}%", "label": "Rollbacks", "accent": "teal"},
            {"value": f"{doc_pct:.0f}%", "label": "Documented"},
        ],
        "visual": {
            "type": "proof_grid_2x2",
            "basis_label": f"Verified Craft Milestones · {basis_label}",
            "items": [
                {
                    "title": "Automated Tests",
                    "before": f"{pri_test:.1f}%" if has_before_after else None,
                    "after": f"{cur_test:.1f}%",
                    "delta_badge": test_badge,
                    "tone": "good" if (test_delta_pts is None or test_delta_pts >= 0) else "neutral",
                    "detail": "Updates paired with automated verification",
                },
                {
                    "title": "Tighter Diffs",
                    "before": f"{pri_med:.0f} lines" if has_before_after else None,
                    "after": f"{cur_med:.0f} lines",
                    "delta_badge": diff_badge,
                    "tone": "good" if (med_delta_pct is None or med_delta_pct <= 0) else "neutral",
                    "detail": p90_sub,
                },
                {
                    "title": "Rollbacks",
                    "before": f"{pri_rev:.2f}%" if has_before_after else None,
                    "after": f"{cur_rev:.2f}%",
                    "delta_badge": rollback_badge,
                    "tone": "good" if (rev_delta_pts is None or rev_delta_pts <= 0) else "neutral",
                    "detail": f"Only {fmt_int(revert_commits)} rollback(s) across {fmt_int(l3['commits'])} updates ({clean_landing_pct:.2f}% clean)",
                },
                {
                    "title": "Vertical Slices & Docs",
                    "before": f"{pri_vs:.1f}%" if has_before_after else None,
                    "after": f"{cur_vs:.1f}%",
                    "delta_badge": vs_badge,
                    "tone": "good" if (vs_delta_pts is None or vs_delta_pts >= -1.0) else "neutral",
                    "detail": f"Code + tests paired together · {doc_pct:.0f}% updates documented",
                },
            ],
        },
    }

    # --- Slide 4: parallel_concurrency (Synthesizes Personal Bests + Parallel Scale into a Celebration Trophy Wall!) ---
    peak_day_tracks = (
        int(concurrency.get("peak_active_subsystems_day") or 0)
        if use_subsystems
        else int(concurrency.get("peak_active_repos_day") or 0)
    )
    if use_subsystems:
        s4_stat = f"{concurrency['peak_active_subsystems_week']} Subsystems/Wk"
        par_tile_val = f"{fmt_int(concurrency['peak_active_subsystems_week'])}/wk"
        par_tile_detail = f"Peak {fmt_int(peak_day_tracks)} subsystems in a single day · {fmt_int(concurrency['total_active_subsystems'])} total"
        strip_text = (
            f"Peak shipping day hit {fmt_int(busiest_commits)} updates while advancing "
            f"{fmt_int(concurrency['total_active_subsystems'])} distinct subsystems across {fmt_int(l3['active_days'])} active days."
        )
    else:
        s4_stat = f"{concurrency['peak_active_repos_month']} Products/Mo"
        par_tile_val = f"{fmt_int(concurrency['peak_active_repos_month'])}/mo"
        par_tile_detail = f"{fmt_int(l3['active_repos_count'])} active products · {fmt_int(concurrency['total_active_subsystems'])} subsystems · {fmt_int(peak_day_tracks)}/day peak"
        strip_text = (
            f"Scaled personal execution to {fmt_int(l3['active_repos_count'])} active products and "
            f"{fmt_int(concurrency['total_active_subsystems'])} subsystems while keeping {clean_landing_pct:.2f}% clean landings."
        )

    slide_4 = {
        "slide": 4,
        "id": "parallel_concurrency",
        "eyebrow": "Milestones Worth Celebrating · Personal × Scale",
        "title": "Standout Wins & Parallel Reach",
        "stat": s4_stat,
        "copy": (
            f"Combining personal shipping bests with multi-track scale: {fmt_int(busiest_commits)} updates on our peak day, "
            f"a {streak['days']}-day streak, and {conc_peak_val} parallel {conc_unit_short.lower().replace(' / ', '/')}."
        ),
        "kpis": [
            {"value": fmt_int(conc_peak_val), "label": conc_unit_short, "accent": "brass"},
            {"value": fmt_int(busiest_commits), "label": "Peak Single Day"},
            {"value": f"{streak['days']} days", "label": "Longest Streak"},
            {"value": fmt_int(concurrency["total_active_subsystems"]), "label": "Active Subsystems", "accent": "teal"},
        ],
        "visual": {
            "type": "wins_showcase",
            "caption": "Headline Personal Milestones & Parallel Execution Scale",
            "badge": f"{window_label} Highlights",
            "wins": [
                {
                    "kicker": "Peak Shipping Day",
                    "value": f"{fmt_int(busiest_commits)} updates",
                    "badge": busiest_date,
                    "detail": f"Single-day personal best (+{fmt_compact(busiest.get('programming_code_insertions') or 0)} code lines)",
                    "accent": "brass",
                },
                {
                    "kicker": "Longest Shipping Streak",
                    "value": f"{streak['days']} days",
                    "badge": f"{l3['active_days']} active days",
                    "detail": f"Consecutive shipping momentum across {nat_window}",
                    "accent": "teal",
                },
                {
                    "kicker": "Parallel Delivery Peak",
                    "value": par_tile_val,
                    "badge": f"{fmt_int(peak_day_tracks)}/day peak",
                    "detail": par_tile_detail,
                    "accent": "copper",
                },
                {
                    "kicker": "Biggest Refactor / Cleanup",
                    "value": f"−{fmt_compact(cleanup_del)} lines" if cleanup_del > 0 else f"−{fmt_compact(pruned_lines)} pruned",
                    "badge": cleanup_date if cleanup_del > 0 else "Active pruning",
                    "detail": f"{fmt_compact(pruned_lines)} total lines pruned to keep the codebase lean",
                    "accent": "brass",
                },
            ],
            "highlight_strip": strip_text,
        },
    }

    # --- Slide 5: workflow_leverage (Synthesizes Multi-Stage Orchestration × Personal Builder Rhythm!) ---
    ai_pct = float(l3.get("co_authored_by_ai_pct") or 0.0)
    pre_pace = float(pre_summary.get("commits_per_active_day") or 0.0)
    post_pace = float(post_summary.get("commits_per_active_day") or 0.0)
    peak_month_pace = max((float(m.get("commits_per_active_day") or 0.0) for m in monthly_series), default=post_pace)

    stages: list[dict[str, Any]] = []
    if has_comp and not is_baseline_only and pri_pace > 0:
        stages = [
            {"label": f"{prior_short} Baseline", "pace": round(pri_pace, 1), "pace_str": f"{pri_pace:.1f}/day", "mult_str": "1.0×", "accent": "muted"},
            {"label": f"{cur_short} Pre-Inflection", "pace": round(pre_pace, 1), "pace_str": f"{pre_pace:.1f}/day", "mult_str": f"{pre_pace / pri_pace:.1f}×", "accent": "teal"},
            {"label": "Post-Inflection Peak", "pace": round(post_pace, 1), "pace_str": f"{post_pace:.1f}/day", "mult_str": f"{post_pace / pri_pace:.1f}×", "accent": "brass"},
        ]
        s5_stat = f"{post_pace / pri_pace:.1f}× Peak Pace"
        s5_copy = (
            f"Pairing structured orchestration with my {focus_window['label']} deep-work window lifted pace from "
            f"{pri_pace:.1f} to {post_pace:.1f} updates/day."
        )
    elif not is_baseline_only and pre_pace > 0:
        stages = [
            {"label": "1.0× Baseline", "pace": round(pre_pace, 1), "pace_str": f"{pre_pace:.1f}/day", "mult_str": "1.0×", "accent": "muted"},
            {"label": "Post-Inflection Sustained", "pace": round(post_pace, 1), "pace_str": f"{post_pace:.1f}/day", "mult_str": f"{mult:.1f}×", "accent": "teal"},
        ]
        if peak_month_pace > post_pace * 1.05:
            stages.append({"label": "Peak Shipping Month", "pace": round(peak_month_pace, 1), "pace_str": f"{peak_month_pace:.1f}/day", "mult_str": f"{peak_month_pace / pre_pace:.1f}×", "accent": "brass"})
        s5_stat = f"{mult:.1f}× Step-Change"
        s5_copy = (
            f"Structured orchestration aligned with my {focus_window['label']} focus rhythm lifted sustained shipping "
            f"from {pre_pace:.1f} to {post_pace:.1f} updates/day."
        )
    else:
        stages = [{"label": "Current Baseline", "pace": round(cur_pace, 1), "pace_str": f"{cur_pace:.1f}/day", "mult_str": "1.0×", "accent": "brass"}]
        s5_stat = f"{ai_pct:.0f}% AI-Assisted" if ai_pct > 0 else f"{cur_pace:.1f}/day"
        s5_copy = (
            f"Steady cadence at {cur_pace:.1f} updates/day during my {focus_window['label']} flow window, "
            f"with {ai_pct:.0f}% AI-assisted updates and {clean_landing_pct:.2f}% clean landings."
        )

    slide_5 = {
        "slide": 5,
        "id": "workflow_leverage",
        "eyebrow": "Orchestration × Personal Rhythm",
        "title": "How Workflow & Flow Compounded",
        "stat": s5_stat,
        "copy": s5_copy,
        "kpis": [
            {"value": f"{ai_pct:.0f}%", "label": "AI-Assisted Commits", "accent": "brass"},
            {"value": focus_window["label"], "label": "Peak 4h Flow"},
            {"value": f"{post_pace:.1f}/day", "label": "Post-Inflection Pace"},
            {"value": f"{clean_landing_pct:.2f}%", "label": "Clean Landings", "accent": "teal"},
        ],
        "visual": {
            "type": "stage_bars",
            "caption": "Multi-Stage Acceleration Powered by Structured Orchestration",
            "stages": stages,
            "proof_cards": [
                {
                    "title": "Builder Rhythm & Flow",
                    "value": focus_window["label"],
                    "detail": f"{archetype} · {focus_window['share_pct']:.0f}% of output lands in this peak 4-hour block",
                    "accent": "brass",
                },
                {
                    "title": "AI-Assisted Craft",
                    "value": f"{ai_pct:.1f}% AI · {clean_landing_pct:.2f}% Clean",
                    "detail": "Explicitly attested collaboration while preserving low-rollback stability",
                    "accent": "teal",
                },
            ],
        },
    }

    # --- Slide 6: stack_and_cadence (Codebase Legacy, Retention & Ecosystem Contributions) ---
    top_lang_share = lang_segments[0]["share_pct"] if lang_segments else 0.0
    third_callout = (
        {"value": fmt_int(fork_commits), "label": "Upstream OSS Updates", "accent": "copper"}
        if fork_commits > 0
        else {"value": f"{streak['days']} days", "label": "Longest Shipping Streak", "accent": "copper"}
    )
    slide_6 = {
        "slide": 6,
        "id": "stack_and_cadence",
        "eyebrow": f"Codebase Legacy & Craft · {window_label}",
        "title": f"{top_lang_name} Anchors a Durable Stack",
        "stat": f"{fmt_compact(live['programming_code_lines'])} Live Lines",
        "copy": (
            f"{top_lang_name} anchors a statically typed codebase ({typed_share_pct:.0f}% typed) with {retention_pct:.0f}% code retention"
            + (f" plus {fmt_int(fork_commits)} upstream open-source updates." if fork_commits > 0 else f" across {fmt_int(l3['active_days'])} active shipping days.")
        ),
        "kpis": [
            {"value": top_lang_name, "label": "Primary Language", "accent": "brass"},
            {"value": f"{typed_share_pct:.1f}%", "label": "Statically Typed"},
            {"value": f"{retention_pct:.0f}%", "label": "Code Survival"},
            {"value": fmt_int(fork_commits) if fork_commits > 0 else fmt_int(l3["active_days"]), "label": "Upstream OSS" if fork_commits > 0 else "Active Days", "accent": "teal"},
        ],
        "visual": {
            "type": "language_stack",
            "caption": f"Surviving Live Production Code ({fmt_compact(live['programming_code_lines'])} Lines)",
            "segments": lang_segments,
            "typed_share_pct": typed_share_pct,
            "callouts": [
                {"value": f"{typed_share_pct:.1f}%", "label": "Statically Typed Share", "accent": "brass"},
                {"value": f"{retention_pct:.1f}%", "label": value_econ["retention_label"], "accent": "teal"},
                third_callout,
            ],
        },
    }

    # --- Slide 7: takeaway_cta (Year-in-Review Celebration Scorecard) ---
    s7_pace_proof = (
        f"{pri_pace:.1f} → {cur_pace:.1f} updates/day · {fmt_int(l3['commits'])} total updates"
        if has_before_after
        else f"{cur_pace:.1f} updates/day · {fmt_int(l3['commits'])} total updates"
    )
    s7_qual_proof = (
        f"Tests {test_badge} · {cur_med:.0f}-line median ({diff_badge}) · {clean_landing_pct:.2f}% clean landings"
        if has_before_after
        else f"{cur_test:.1f}% tests · {cur_med:.0f}-line median · {clean_landing_pct:.2f}% clean landings"
    )
    s7_win_metric = f"{fmt_int(busiest_commits)} Peak Day" if busiest_commits > 0 else f"{streak['days']}-Day Streak"
    s7_win_proof = f"{streak['days']}-day streak · {s4_stat} · {focus_window['label']} peak flow"
    s7_stack_metric = f"{fmt_compact(live['programming_code_lines'])} Live LOC"
    s7_stack_proof = (
        f"{top_lang_name} ({typed_share_pct:.0f}% typed) · {retention_pct:.0f}% retained · {fmt_int(fork_commits)} OSS updates"
        if fork_commits > 0
        else f"{top_lang_name} ({typed_share_pct:.0f}% typed) · {retention_pct:.0f}% retained"
    )

    takeaway_quote = (
        "When personal work rhythm meets disciplined workflow orchestration, velocity compounds and craft gets sharper together."
        if (has_before_after and float(cpad_ratio or mult) >= 1.5)
        else "Measuring both personal rhythm and delivery scale turns daily shipping into milestones worth celebrating."
    )

    slide_7 = {
        "slide": 7,
        "id": "takeaway_cta",
        "eyebrow": f"Achievements Scorecard · {window_label}",
        "title": "Milestones That Compound",
        "stat": "Growth + Craft",
        "copy": f"Four verified highlights from {nat_window}: breakout pace, sharper engineering craft, standout personal records, and durable code.",
        "kpis": [
            {"value": s1_stat, "label": "Growth Leap", "accent": "brass"},
            {"value": f"{clean_landing_pct:.2f}%", "label": "Clean Landings"},
            {"value": f"{streak['days']} days", "label": "Longest Streak", "accent": "teal"},
            {"value": fmt_compact(live["programming_code_lines"]), "label": "Surviving Code"},
        ],
        "visual": {
            "type": "executive_scorecard",
            "caption": "4-Pillar Year-in-Review Celebration Scorecard",
            "badge": archetype,
            "rows": [
                {"dimension": "Growth Leap", "metric": s1_stat, "proof": s7_pace_proof},
                {"dimension": "Craft Milestone", "metric": f"{cur_test:.1f}% Tests", "proof": s7_qual_proof},
                {"dimension": "Personal Best", "metric": s7_win_metric, "proof": s7_win_proof},
                {"dimension": "Codebase Legacy", "metric": s7_stack_metric, "proof": s7_stack_proof},
            ],
            "takeaway": takeaway_quote,
            "cta_label": branding_label,
            "crew_url": CREW_URL,
            "cta_url": maestro_url,
        },
    }

    cards = [slide_1, slide_2, slide_3, slide_4, slide_5, slide_6, slide_7]

    return {
        "style": "social",
        "theme_variant": "dark",
        "headline": headline,
        "subtitle": subtitle,
        "window_label": window_label,
        "basis_label": basis_label,
        "branding_label": branding_label,
        "crew_url": CREW_URL,
        "maestro_url": maestro_url,
        "public_share_safe": public_share_safe,
        "cards": cards,
    }


def build_personal_social_story(
    window_label: str,
    scope_profile: str,
    branding_label: str,
    maestro_url: str | None,
    public_share_safe: bool,
    l3: dict[str, Any],
    live: dict[str, Any],
    overall_summary: dict[str, Any],
    pre_summary: dict[str, Any],
    post_summary: dict[str, Any],
    overall_commit_cx: dict[str, Any],
    pre_commit_cx: dict[str, Any],
    active_commit_cx: dict[str, Any],
    overall_p90_diff: float,
    pre_p90_diff: float,
    post_p90_diff: float,
    inflection: dict[str, Any],
    period_comparison: dict[str, Any],
    concurrency: dict[str, Any],
    personal_retro: dict[str, Any],
    chronotype_summary: dict[str, Any],
    top_langs: list[dict[str, Any]],
    streak: dict[str, Any],
    monthly_series: list[dict[str, Any]],
    recent_45_pct: float,
    daily_series: list[dict[str, Any]] | None = None,
    repos: list[dict[str, Any]] | None = None,
    l4: dict[str, Any] | None = None,
    debt_hotspots: dict[str, Any] | None = None,
    workspace_inventory: dict[str, Any] | None = None,
    live_code_cx: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build hash-free, FTE-free 7-slide Personal Builder Reflection deck focused on habits, wins, and areas to improve."""
    is_baseline_only = inflection.get("status") == "baseline_only"
    has_comp = bool(period_comparison.get("has_comparison"))
    mult = float(inflection.get("headline_multiplier", 1.0))
    use_subsystems = concurrency.get("primary_mode") == "subsystems"
    period_label = str(period_comparison.get("period_label") or "Period")
    cw = period_comparison.get("current_window") or {}
    pw = period_comparison.get("prior_window") or {}
    deltas = period_comparison.get("deltas") or {}
    cpad_ratio = period_comparison.get("commits_per_active_day_ratio")
    nat_window = _natural_window_phrase(window_label)

    if has_comp:
        prior_since = str(pw.get("since") or "")
        cur_since = str(cw.get("since") or "")
        if period_label == "YoY" and len(prior_since) >= 4 and len(cur_since) >= 4:
            prior_short = prior_since[:4]
            cur_short = cur_since[:4]
            basis_label = f"{prior_short} → {cur_short} vs. Past Self"
        else:
            prior_short = "Prior Period"
            cur_short = window_label
            basis_label = f"Prior → {window_label} ({period_label})"
        cur_pace = float(cw.get("commits_per_active_day") or overall_summary.get("commits_per_active_day") or 0.0)
        pri_pace = float(pw.get("commits_per_active_day") or 0.0)
        cur_test = float(cw.get("test_touching_pct") or overall_summary.get("test_touching_pct") or 0.0)
        pri_test = float(pw.get("test_touching_pct") or 0.0)
        test_delta_pts = deltas.get("test_touching_delta_pts")
        if test_delta_pts is None:
            test_delta_pts = round(cur_test - pri_test, 1)
        cur_med = float(cw.get("median_diff_lines") or overall_summary.get("median_diff_lines") or 0.0)
        pri_med = float(pw.get("median_diff_lines") or 0.0)
        med_delta_pct = deltas.get("median_diff_delta_pct")
        if med_delta_pct is None:
            med_delta_pct = safe_delta_pct(cur_med, pri_med)
        cur_p90 = float(cw.get("p90_diff_lines") or overall_p90_diff or 0.0)
        pri_p90 = float(pw.get("p90_diff_lines") or 0.0)
        p90_delta_pct = deltas.get("p90_diff_delta_pct")
        if p90_delta_pct is None:
            p90_delta_pct = safe_delta_pct(cur_p90, pri_p90)
        cur_rev = float(cw.get("revert_rate_pct") if cw.get("revert_rate_pct") is not None else overall_summary.get("revert_rate_pct", 0.0))
        pri_rev = float(pw.get("revert_rate_pct") or 0.0)
        rev_delta_pts = deltas.get("revert_rate_delta_pts")
        if rev_delta_pts is None:
            rev_delta_pts = round(cur_rev - pri_rev, 2)
        cur_vs = float(cw.get("vertical_slice_pct") or overall_commit_cx.get("vertical_slice_pct") or 0.0)
        pri_vs = float(pw.get("vertical_slice_pct") or 0.0)
        vs_delta_pts = deltas.get("vertical_slice_delta_pts")
        if vs_delta_pts is None:
            vs_delta_pts = round(cur_vs - pri_vs, 1)
    elif not is_baseline_only:
        prior_short = "Early Baseline"
        cur_short = "Recent Pace"
        basis_label = "Early Baseline → Recent Pace"
        cur_pace = float(post_summary.get("commits_per_active_day") or 0.0)
        pri_pace = float(pre_summary.get("commits_per_active_day") or 0.0)
        cur_test = float(post_summary.get("test_touching_pct") or 0.0)
        pri_test = float(pre_summary.get("test_touching_pct") or 0.0)
        test_delta_pts = round(cur_test - pri_test, 1)
        cur_med = float(post_summary.get("median_diff_lines") or 0.0)
        pri_med = float(pre_summary.get("median_diff_lines") or 0.0)
        med_delta_pct = safe_delta_pct(cur_med, pri_med)
        cur_p90 = float(post_p90_diff or overall_p90_diff or 0.0)
        pri_p90 = float(pre_p90_diff or overall_p90_diff or 0.0)
        p90_delta_pct = safe_delta_pct(cur_p90, pri_p90)
        cur_rev = float(post_summary.get("revert_rate_pct") or 0.0)
        pri_rev = float(pre_summary.get("revert_rate_pct") or 0.0)
        rev_delta_pts = round(cur_rev - pri_rev, 2)
        cur_vs = float(active_commit_cx.get("vertical_slice_pct") or 0.0)
        pri_vs = float(pre_commit_cx.get("vertical_slice_pct") or 0.0)
        vs_delta_pts = round(cur_vs - pri_vs, 1)
    else:
        prior_short = "1.0× Baseline"
        cur_short = window_label
        basis_label = f"{window_label} Personal Baseline"
        cur_pace = float(overall_summary.get("commits_per_active_day") or 0.0)
        pri_pace = cur_pace
        cur_test = float(overall_summary.get("test_touching_pct") or 0.0)
        pri_test = cur_test
        test_delta_pts = None
        cur_med = float(overall_summary.get("median_diff_lines") or 0.0)
        pri_med = cur_med
        med_delta_pct = None
        cur_p90 = float(overall_p90_diff or 0.0)
        pri_p90 = cur_p90
        p90_delta_pct = None
        cur_rev = float(overall_summary.get("revert_rate_pct") or 0.0)
        pri_rev = cur_rev
        rev_delta_pts = None
        cur_vs = float(overall_commit_cx.get("vertical_slice_pct") or 0.0)
        pri_vs = cur_vs
        vs_delta_pts = None

    has_before_after = has_comp or (not is_baseline_only)
    lang_segments, top_lang_name, typed_share_pct = _build_language_segments(live, top_langs)
    focus_habits = _compute_focus_habits(daily_series, repos, l3, use_subsystems=use_subsystems)
    value_econ = _compute_value_economics(
        l3=l3, l4=l4, live=live, benchmarks=None, debt_hotspots=debt_hotspots,
        workspace_inventory=workspace_inventory, live_code_cx=live_code_cx, cur_rev_pct=cur_rev,
    )
    improvement_areas = _compute_personal_improvement_areas(
        personal_retro=personal_retro,
        focus_habits=focus_habits,
        value_econ=value_econ,
        cur_vs=cur_vs,
        cur_med=cur_med,
        streak=streak,
        use_subsystems=use_subsystems,
    )

    archetype = str(personal_retro.get("archetype") or "Steady Craft Builder")
    sust = personal_retro.get("sustainability_gauge") or {}
    bests = personal_retro.get("personal_bests") or {}
    late_night_pct = float(sust.get("late_night_pct", 0.0))
    weekend_pct = float(sust.get("weekend_pct", 0.0))
    active_density_pct = float(sust.get("active_day_density_pct", l3.get("active_day_density_pct", 0.0)))

    focus_window = _compute_peak_focus_window(chronotype_summary.get("by_hour") or [], width=4)
    peak_hour_12 = _fmt_hour_12(int(chronotype_summary.get("peak_hour", 14)))
    peak_weekday = str(chronotype_summary.get("peak_weekday") or "Wed")
    peak_weekday_commits = int(chronotype_summary.get("peak_weekday_commits") or 0)
    weekday_full = {
        "Mon": "Mondays", "Tue": "Tuesdays", "Wed": "Wednesdays",
        "Thu": "Thursdays", "Fri": "Fridays", "Sat": "Saturdays", "Sun": "Sundays",
    }.get(peak_weekday, peak_weekday)
    chron_label = str(chronotype_summary.get("label") or "Steady Builder")

    size_pct = (overall_commit_cx.get("size_buckets_pct") or {})
    micro_pct = float(size_pct.get("micro_lt20", 0.0))
    atomic_pct = float(size_pct.get("atomic_20_99", 0.0))
    feature_pct = float(size_pct.get("feature_100_499", 0.0))
    arch_pct = float(size_pct.get("architectural_500_plus", 0.0))
    under_100_pct = round(micro_pct + atomic_pct, 1)
    pruned_lines = int(l3.get("programming_code_deletions") or 0)
    refactor_ratio = float(bests.get("deletion_refactor_ratio", 0.0))
    clean_landing_pct = value_econ["clean_landing_pct"]
    revert_commits = value_econ["revert_commits"]

    headline = f"{archetype}: My {window_label} Habits, Wins & Blind Spots"
    subtitle = (
        f"Peak flow {focus_window['label']}, {focus_habits['deep_focus_pct']:.0f}% deep-focus days, "
        f"{clean_landing_pct:.2f}% clean landings, and 3 honest next-period habits."
    )

    # Slide 1: personal_rhythm (WHO YOU ARE & WHEN YOU FLOW — opens with Builder Rhythm, NOT YoY multiplier!)
    by_hour = [
        {"hour": int(h.get("hour", idx)) % 24, "commits": int(h.get("commits", 0))}
        for idx, h in enumerate(chronotype_summary.get("by_hour") or [{"hour": x, "commits": 0} for x in range(24)])
    ]
    by_weekday = [
        {"weekday": str(d.get("weekday", "")), "commits": int(d.get("commits", 0))}
        for d in (chronotype_summary.get("by_weekday") or [])
    ]
    slide_1 = {
        "slide": 1,
        "id": "personal_rhythm",
        "eyebrow": f"My Work Rhythm · {window_label}",
        "title": f"{archetype} · When I Actually Flow",
        "stat": focus_window["label"],
        "copy": (
            f"{focus_window['share_pct']:.0f}% of my building happens inside {focus_window['label']} ({chron_label.lower()}), "
            f"with {weekday_full} leading my week at {fmt_int(peak_weekday_commits)} updates."
        ),
        "kpis": [
            {"value": peak_hour_12, "label": "Peak Flow Hour", "accent": "brass"},
            {"value": weekday_full, "label": "Strongest Day"},
            {"value": f"{focus_window['share_pct']:.0f}%", "label": "Peak 4h Share"},
            {"value": f"{active_density_pct:.0f}%", "label": "Active-Day Rhythm", "accent": "teal"},
        ],
        "visual": {
            "type": "chronotype_rhythm",
            "caption": "My 24-Hour Circadian Flow & Weekday Cadence",
            "focus_window_label": focus_window["label"],
            "focus_window_hours": focus_window["hours"],
            "focus_window_share_pct": focus_window["share_pct"],
            "peak_hour": int(chronotype_summary.get("peak_hour", 14)),
            "peak_weekday": peak_weekday,
            "by_hour": by_hour,
            "by_weekday": by_weekday,
            "blocks": [
                {"label": "Morning", "pct": float(chronotype_summary.get("morning_pct", 0.0)), "accent": "teal"},
                {"label": "Afternoon", "pct": float(chronotype_summary.get("afternoon_pct", 0.0)), "accent": "sand"},
                {"label": "Evening", "pct": float(chronotype_summary.get("evening_pct", 0.0)), "accent": "copper"},
                {"label": "Night", "pct": float(chronotype_summary.get("night_pct", 0.0)), "accent": "brass"},
            ],
        },
    }

    # Slide 2: personal_focus_habits (Focus vs. Context-Switching & Daily Craft Habits)
    unit_pl = focus_habits["unit_plural"]
    focus_note = (
        f"On {focus_habits['high_switch_pct']:.0f}% of active days I juggled 5+ {unit_pl} — "
        f"meanwhile {focus_habits['top3_share_pct']:.0f}% of all updates still concentrated in my top 3 tracks."
        if focus_habits["high_switch_pct"] >= 15.0
        else f"Strong single-track discipline: {focus_habits['deep_focus_pct']:.0f}% of active days stayed focused on 1–2 {unit_pl}, with {focus_habits['doc_touching_pct']:.0f}% of updates documented."
    )
    slide_2 = {
        "slide": 2,
        "id": "personal_focus_habits",
        "eyebrow": "Daily Working Habits · Focus vs. Fragmentation",
        "title": "How I Focus vs. Context-Switch",
        "stat": f"{focus_habits['deep_focus_pct']:.0f}% Deep Focus",
        "copy": (
            f"Across {fmt_int(l3['active_days'])} active days, {focus_habits['deep_focus_pct']:.0f}% stayed locked on 1–2 {unit_pl} "
            f"while {focus_habits['high_switch_pct']:.0f}% stretched across 5+ tracks."
        ),
        "kpis": [
            {"value": f"{focus_habits['deep_focus_pct']:.0f}%", "label": "Deep-Focus Days", "accent": "teal"},
            {"value": f"{focus_habits['high_switch_pct']:.0f}%", "label": "High-Switch Days", "accent": "copper"},
            {"value": f"{focus_habits['doc_touching_pct']:.0f}%", "label": "Doc Habit"},
            {"value": f"{focus_habits['test_touching_pct']:.0f}%", "label": "Test Habit", "accent": "brass"},
        ],
        "visual": {
            "type": "habit_breakdown",
            "caption": f"Active-Day Attention Split (How Many {unit_pl.title()} Touched per Day)",
            "badge": f"{fmt_int(l3['active_days'])} Active Days",
            "segments": [
                {"label": f"Deep Focus (1–2 {unit_pl})", "pct": focus_habits["deep_focus_pct"], "days": focus_habits["deep_days"], "color": "teal"},
                {"label": f"Multi-Track (3–4 {unit_pl})", "pct": focus_habits["multi_track_pct"], "days": focus_habits["multi_days"], "color": "brass"},
                {"label": f"High-Switch (5+ {unit_pl})", "pct": focus_habits["high_switch_pct"], "days": focus_habits["juggle_days"], "color": "copper"},
            ],
            "habits": [
                {
                    "title": "Top-3 Track Focus Concentration",
                    "value": f"{focus_habits['top3_share_pct']:.0f}%",
                    "pct": focus_habits["top3_share_pct"],
                    "detail": "Share of all updates concentrated in my top 3 primary tracks",
                    "accent": "brass",
                },
                {
                    "title": "Documentation & Specs Habit",
                    "value": f"{focus_habits['doc_touching_pct']:.0f}%",
                    "pct": focus_habits["doc_touching_pct"],
                    "detail": "Share of updates capturing docs, notes, or architectural context",
                    "accent": "teal",
                },
                {
                    "title": "Offline Rest-Day Margin",
                    "value": f"{focus_habits['rest_days_pct']:.0f}%",
                    "pct": focus_habits["rest_days_pct"],
                    "detail": "Calendar days spent fully offline away from committing code",
                    "accent": "copper" if focus_habits["rest_days_pct"] < 25.0 else "teal",
                },
            ],
            "note": focus_note,
        },
    }

    # Slide 3: personal_commit_dna (How I Write, Prune & Size Code)
    slide_3 = {
        "slide": 3,
        "id": "personal_commit_dna",
        "eyebrow": "Coding Style & Refactoring DNA",
        "title": "How I Write, Prune & Keep Code",
        "stat": f"{under_100_pct:.0f}% Compact",
        "copy": (
            f"{under_100_pct:.0f}% of my updates stay under 100 lines, {value_econ['retention_pct']:.0f}% of written code survives live, "
            f"and I pruned {fmt_compact(pruned_lines)} lines through refactoring."
        ),
        "kpis": [
            {"value": f"{under_100_pct:.0f}%", "label": "Updates <100 Lines", "accent": "brass"},
            {"value": f"{value_econ['retention_pct']:.0f}%", "label": "Code Survival"},
            {"value": f"−{fmt_compact(pruned_lines)}", "label": "Lines Pruned"},
            {"value": f"{typed_share_pct:.0f}%", "label": "Typed Stack", "accent": "teal"},
        ],
        "visual": {
            "type": "bests_and_dna",
            "caption": "Code Survival, Pruning Discipline & Change Sizing DNA",
            "records": [
                {
                    "kicker": value_econ["retention_label"],
                    "value": f"{value_econ['retention_pct']:.0f}% kept",
                    "detail": value_econ["retention_detail"],
                    "accent": "teal",
                },
                {
                    "kicker": "Refactoring & Pruning",
                    "value": f"−{fmt_compact(pruned_lines)} lines",
                    "detail": f"Deletion/refactor ratio {refactor_ratio:.2f} · actively trimming bloat",
                    "accent": "brass",
                },
                {
                    "kicker": "Primary Stack Anchor",
                    "value": f"{top_lang_name} ({typed_share_pct:.0f}%)",
                    "detail": f"{fmt_compact(live['programming_code_lines'])} surviving live production lines",
                    "accent": "copper",
                },
            ],
            "dna_badge": f"{under_100_pct:.0f}% Compact (<100 Lines)",
            "dna_note": (
                f"{under_100_pct:.0f}% of changes stay small and reviewable (<100 lines) while {arch_pct:.0f}% handle deep architectural sweeps (500+ lines)."
            ),
            "size_buckets": [
                {"label": "Micro (<20)", "pct": micro_pct, "color": "teal"},
                {"label": "Atomic (20–99)", "pct": atomic_pct, "color": "brass"},
                {"label": "Feature (100–499)", "pct": feature_pct, "color": "copper"},
                {"label": "Architectural (500+)", "pct": arch_pct, "color": "slate"},
            ],
        },
    }

    # Slide 4: personal_wins (My Biggest Personal Wins — Trophy Wall)
    busiest = bests.get("busiest_day") or {}
    cleanup = bests.get("biggest_cleanup_day") or {}
    busiest_commits = int(busiest.get("commits", 0))
    busiest_date = str(busiest.get("date") or "N/A")
    busiest_loc = int(busiest.get("programming_code_insertions", 0))
    cleanup_del = int(cleanup.get("lines_deleted", 0))
    cleanup_date = str(cleanup.get("date") or "N/A")
    pace_growth_str = (
        f"{cpad_ratio:.1f}× {period_label}" if (has_comp and cpad_ratio is not None)
        else (f"{mult:.1f}× Lift" if not is_baseline_only else f"{cur_pace:.1f}/day")
    )

    slide_4 = {
        "slide": 4,
        "id": "personal_wins",
        "eyebrow": f"My Biggest Wins · {window_label}",
        "title": "Personal Bests & Reliability Wins",
        "stat": f"{clean_landing_pct:.2f}% Clean" if cur_rev <= 0.25 else f"{streak['days']}-Day Streak",
        "copy": (
            f"Standout personal wins from {nat_window}: {fmt_int(busiest_commits)} updates on my busiest day, "
            f"a {streak['days']}-day streak, and only {fmt_int(revert_commits)} rollback(s) in {fmt_int(l3['commits'])} updates."
        ),
        "kpis": [
            {"value": fmt_int(l3["commits"]), "label": "Updates Shipped", "accent": "brass"},
            {"value": fmt_int(busiest_commits), "label": "Peak Day Record"},
            {"value": f"{streak['days']} days", "label": "Longest Streak"},
            {"value": f"{recent_45_pct:.0f}%", "label": "Last 45d Momentum", "accent": "teal"},
        ],
        "visual": {
            "type": "wins_showcase",
            "caption": "Personal Records & Craft Milestones Worth Remembering",
            "badge": pace_growth_str,
            "wins": [
                {
                    "kicker": "Peak Shipping Day",
                    "value": f"{fmt_int(busiest_commits)} updates",
                    "badge": busiest_date,
                    "detail": f"+{fmt_compact(busiest_loc)} production lines shipped in one day",
                    "accent": "brass",
                },
                {
                    "kicker": "Longest Streak",
                    "value": f"{streak['days']} days",
                    "badge": f"{l3['active_days']} active days",
                    "detail": f"Consecutive daily shipping run ({recent_45_pct:.0f}% output in final 45d)",
                    "accent": "teal",
                },
                {
                    "kicker": "Biggest Cleanup Win",
                    "value": f"−{fmt_compact(cleanup_del)} lines" if cleanup_del > 0 else "Clean slate",
                    "badge": cleanup_date if cleanup_del > 0 else "Greenfield",
                    "detail": f"Single-day refactor record ({fmt_compact(pruned_lines)} pruned overall)",
                    "accent": "copper",
                },
                {
                    "kicker": "Clean-Landing Reliability",
                    "value": f"{clean_landing_pct:.2f}%",
                    "badge": f"{fmt_int(revert_commits)} rollback(s)",
                    "detail": f"Out of {fmt_int(l3['commits'])} verified personal updates shipped",
                    "accent": "teal",
                },
            ],
            "highlight_strip": (
                f"Compared to past me ({prior_short}), daily pace grew {pace_growth_str} ({pri_pace:.1f} → {cur_pace:.1f}/day) while maintaining {clean_landing_pct:.2f}% clean landings."
                if has_before_after
                else f"Consistent personal cadence established at {cur_pace:.1f} updates/active day across {fmt_int(l3['active_days'])} shipping days."
            ),
        },
    }

    # Slide 5: personal_craft_growth (How My Habits Improved vs. Past Self)
    test_badge = fmt_signed_pts(test_delta_pts, decimals=1) if test_delta_pts is not None else "Baseline"
    diff_badge = fmt_signed_pct(med_delta_pct) if med_delta_pct is not None else "Baseline"
    if pri_rev > 0 and cur_rev > 0 and pri_rev > cur_rev:
        rollback_badge = f"{pri_rev / cur_rev:.1f}× safer"
    elif pri_rev > 0 and cur_rev == 0:
        rollback_badge = "Zero rollbacks"
    elif rev_delta_pts is not None:
        rollback_badge = fmt_signed_pts(rev_delta_pts, decimals=2)
    else:
        rollback_badge = "Baseline"
    if vs_delta_pts is None:
        vs_badge = "Baseline"
    elif abs(vs_delta_pts) < 0.5:
        vs_badge = "Held steady"
    else:
        vs_badge = fmt_signed_pts(vs_delta_pts, decimals=1)

    p90_sub = (
        f"Large-change tail (p90): {fmt_int(pri_p90)} → {fmt_int(cur_p90)} lines ({fmt_signed_pct(p90_delta_pct)})"
        if has_before_after and pri_p90 > 0 and cur_p90 > 0 and p90_delta_pct is not None
        else f"Large-change tail (p90) held at {fmt_int(cur_p90)} lines"
    )
    s5_stat = (
        f"+{test_delta_pts:.1f} pts Tests"
        if (test_delta_pts is not None and test_delta_pts >= 2.0)
        else f"{cur_test:.1f}% Tested"
    )

    slide_5 = {
        "slide": 5,
        "id": "personal_craft_growth",
        "eyebrow": f"Growth vs. Past Self · {basis_label}",
        "title": "How My Engineering Habits Improved",
        "stat": s5_stat,
        "copy": (
            f"Measuring against my own past self shows sharper discipline: tests moved to {cur_test:.1f}%, "
            f"median diffs tightened to {cur_med:.0f} lines, and rollbacks dropped to {cur_rev:.2f}%."
            if (med_delta_pct is not None and med_delta_pct < 0)
            else f"My personal engineering habits held steady at {cur_test:.1f}% automated tests, "
            f"{cur_med:.0f}-line median changes, and {cur_rev:.2f}% rollbacks."
        ),
        "kpis": [
            {"value": f"{cur_test:.1f}%", "label": "Automated Tests", "accent": "brass"},
            {"value": f"{cur_med:.0f} lines", "label": "Median Change"},
            {"value": f"{cur_rev:.2f}%", "label": "Rollbacks", "accent": "teal"},
            {"value": f"{cur_vs:.1f}%", "label": "Vertical Slices"},
        ],
        "visual": {
            "type": "proof_grid_2x2",
            "basis_label": f"Personal Craft Delta · {basis_label}",
            "items": [
                {
                    "title": "Automated Tests",
                    "before": f"{pri_test:.1f}%" if has_before_after else None,
                    "after": f"{cur_test:.1f}%",
                    "delta_badge": test_badge,
                    "tone": "good" if (test_delta_pts is None or test_delta_pts >= 0) else "neutral",
                    "detail": "Share of my updates backed by automated tests",
                },
                {
                    "title": "Tighter Diffs",
                    "before": f"{pri_med:.0f} lines" if has_before_after else None,
                    "after": f"{cur_med:.0f} lines",
                    "delta_badge": diff_badge,
                    "tone": "good" if (med_delta_pct is None or med_delta_pct <= 0) else "neutral",
                    "detail": p90_sub,
                },
                {
                    "title": "Rollbacks",
                    "before": f"{pri_rev:.2f}%" if has_before_after else None,
                    "after": f"{cur_rev:.2f}%",
                    "delta_badge": rollback_badge,
                    "tone": "good" if (rev_delta_pts is None or rev_delta_pts <= 0) else "neutral",
                    "detail": "How rarely shipped updates needed reverting",
                },
                {
                    "title": "Vertical Slices",
                    "before": f"{pri_vs:.1f}%" if has_before_after else None,
                    "after": f"{cur_vs:.1f}%",
                    "delta_badge": vs_badge,
                    "tone": "good" if (vs_delta_pts is None or vs_delta_pts >= -1.0) else "neutral",
                    "detail": "Feature code and tests landed together in one pass",
                },
            ],
        },
    }

    # Slide 6: personal_improvement_areas (Honest Blind Spots & Concrete Areas to Improve)
    slide_6 = {
        "slide": 6,
        "id": "personal_improvement_areas",
        "eyebrow": "Honest Self-Audit · Areas to Improve",
        "title": "3 Blind Spots to Fix Next Period",
        "stat": "3 Focus Areas",
        "copy": (
            f"The most valuable part of auditing my own data isn't vanity numbers — it's spotting "
            f"late-night fatigue ({late_night_pct:.0f}%), context-switching ({focus_habits['high_switch_pct']:.0f}%), and hygiene gaps."
        ),
        "kpis": [
            {"value": f"{late_night_pct:.0f}%", "label": "Late-Night Share", "accent": "copper"},
            {"value": f"{weekend_pct:.0f}%", "label": "Weekend Share"},
            {"value": f"{focus_habits['high_switch_pct']:.0f}%", "label": "High-Switch Days", "accent": "brass"},
            {"value": fmt_int(value_econ["oversized_total"]), "label": "Files >800 Lines", "accent": "teal"},
        ],
        "visual": {
            "type": "improvement_areas",
            "caption": "Data-Driven Personal Coaching Queue (Public-Safe Summary)",
            "badge": "Next-Cycle Habits",
            "areas": improvement_areas,
            "note": "Private repository names and file paths stay strictly redacted on public slides — run locally for your exact file-by-file tidy checklist.",
        },
    }

    # Slide 7: personal_action_plan (Next-Period Builder Playbook)
    top_area = improvement_areas[0]
    next_habit_title = (
        top_area["title"]
        .replace("Protect Offline Recovery & Sleep Boundaries", "Protect Recovery")
        .replace("Keep Protecting Your Sustainable Rhythm", "Guard Flow Block")
    )
    blind_spot_short = (
        f"{late_night_pct:.0f}% Late-Night"
        if late_night_pct >= 25.0
        else (f"{weekend_pct:.0f}% Weekend" if weekend_pct >= 30.0 else top_area["metric"])
    )
    blind_spot_proof = (
        f"{weekend_pct:.0f}% weekend · {top_area['title']}"
        if late_night_pct >= 25.0
        else top_area["title"]
    )
    next_habit_proof = f"{improvement_areas[1]['title']} · {improvement_areas[2]['title']}"
    takeaway_quote = (
        f"Data makes personal craft honest: celebrate {clean_landing_pct:.2f}% clean landings and {focus_window['label']} flow, "
        f"then fix the top blind spot so momentum compounds sustainably."
    )

    slide_7 = {
        "slide": 7,
        "id": "personal_action_plan",
        "eyebrow": f"My Builder Playbook · {window_label}",
        "title": "Habits to Keep & Habits to Shift",
        "stat": "Self-Coached",
        "copy": f"Four personal takeaways from {nat_window} — pairing honest reflection on habits with clear next-period goals.",
        "kpis": [
            {"value": focus_window["label"], "label": "Peak Flow", "accent": "brass"},
            {"value": f"{focus_habits['deep_focus_pct']:.0f}%", "label": "Deep-Focus Days"},
            {"value": f"{clean_landing_pct:.2f}%", "label": "Clean Landings", "accent": "teal"},
            {"value": "3 Habits", "label": "Next Focus"},
        ],
        "visual": {
            "type": "executive_scorecard",
            "caption": "Personal Builder Reflection & Action Plan",
            "badge": archetype,
            "rows": [
                {
                    "dimension": "Core Strength",
                    "metric": focus_window["label"],
                    "proof": f"{chron_label} · {under_100_pct:.0f}% compact changes · {focus_habits['doc_touching_pct']:.0f}% documented",
                },
                {
                    "dimension": "Biggest Win",
                    "metric": f"{clean_landing_pct:.2f}% Clean",
                    "proof": f"{fmt_int(busiest_commits)} peak day · {streak['days']}-day streak · tests {test_badge}",
                },
                {
                    "dimension": "#1 Blind Spot",
                    "metric": blind_spot_short,
                    "proof": blind_spot_proof,
                },
                {
                    "dimension": "Next Habit",
                    "metric": next_habit_title,
                    "proof": next_habit_proof,
                },
            ],
            "takeaway": takeaway_quote,
            "cta_label": branding_label,
            "crew_url": CREW_URL,
            "cta_url": maestro_url,
        },
    }

    cards = [slide_1, slide_2, slide_3, slide_4, slide_5, slide_6, slide_7]

    return {
        "style": "personal",
        "theme_variant": "dark",
        "headline": headline,
        "subtitle": subtitle,
        "window_label": window_label,
        "basis_label": basis_label,
        "branding_label": branding_label,
        "crew_url": CREW_URL,
        "maestro_url": maestro_url,
        "public_share_safe": public_share_safe,
        "cards": cards,
    }


def build_corporate_social_story(
    window_label: str,
    scope_profile: str,
    branding_label: str,
    maestro_url: str | None,
    public_share_safe: bool,
    l3: dict[str, Any],
    live: dict[str, Any],
    overall_summary: dict[str, Any],
    pre_summary: dict[str, Any],
    post_summary: dict[str, Any],
    overall_commit_cx: dict[str, Any],
    pre_commit_cx: dict[str, Any],
    active_commit_cx: dict[str, Any],
    live_code_cx: dict[str, Any],
    overall_p90_diff: float,
    pre_p90_diff: float,
    post_p90_diff: float,
    inflection: dict[str, Any],
    period_comparison: dict[str, Any],
    concurrency: dict[str, Any],
    corporate_kpi: dict[str, Any],
    top_langs: list[dict[str, Any]],
    streak: dict[str, Any],
    monthly_series: list[dict[str, Any]],
    l4: dict[str, Any] | None = None,
    benchmarks: dict[str, Any] | None = None,
    debt_hotspots: dict[str, Any] | None = None,
    workspace_inventory: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build hash-free, jargon-free 7-slide Corporate Velocity & Value Economics QBR deck (light editorial)."""
    is_baseline_only = inflection.get("status") == "baseline_only"
    has_comp = bool(period_comparison.get("has_comparison"))
    mult = float(inflection.get("headline_multiplier", 1.0))
    use_subsystems = concurrency.get("primary_mode") == "subsystems"
    period_label = str(period_comparison.get("period_label") or "Period")
    cw = period_comparison.get("current_window") or {}
    pw = period_comparison.get("prior_window") or {}
    deltas = period_comparison.get("deltas") or {}
    cpad_ratio = period_comparison.get("commits_per_active_day_ratio")
    nat_window = _natural_window_phrase(window_label)

    if has_comp:
        prior_since = str(pw.get("since") or "")
        cur_since = str(cw.get("since") or "")
        if period_label == "YoY" and len(prior_since) >= 4 and len(cur_since) >= 4:
            prior_short = prior_since[:4]
            cur_short = cur_since[:4]
            basis_label = f"{prior_short} → {cur_short} ({period_label})"
        else:
            prior_short = "Prior Period"
            cur_short = window_label
            basis_label = f"Prior → {window_label} ({period_label})"
        cur_pace = float(cw.get("commits_per_active_day") or overall_summary.get("commits_per_active_day") or 0.0)
        pri_pace = float(pw.get("commits_per_active_day") or 0.0)
        cur_weekly = float(cw.get("commits_per_calendar_week") or 0.0)
        pri_weekly = float(pw.get("commits_per_calendar_week") or 0.0)
        cur_test = float(cw.get("test_touching_pct") or overall_summary.get("test_touching_pct") or 0.0)
        pri_test = float(pw.get("test_touching_pct") or 0.0)
        test_delta_pts = deltas.get("test_touching_delta_pts")
        if test_delta_pts is None:
            test_delta_pts = round(cur_test - pri_test, 1)
        cur_med = float(cw.get("median_diff_lines") or overall_summary.get("median_diff_lines") or 0.0)
        pri_med = float(pw.get("median_diff_lines") or 0.0)
        med_delta_pct = deltas.get("median_diff_delta_pct")
        if med_delta_pct is None:
            med_delta_pct = safe_delta_pct(cur_med, pri_med)
        cur_rev = float(cw.get("revert_rate_pct") if cw.get("revert_rate_pct") is not None else overall_summary.get("revert_rate_pct", 0.0))
        pri_rev = float(pw.get("revert_rate_pct") or 0.0)
        rev_delta_pts = deltas.get("revert_rate_delta_pts")
        if rev_delta_pts is None:
            rev_delta_pts = round(cur_rev - pri_rev, 2)
        cur_conc = int(cw.get("active_subsystems_count") if use_subsystems else cw.get("active_repos_count") or 0)
        pri_conc = int(pw.get("active_subsystems_count") if use_subsystems else pw.get("active_repos_count") or 0)
    elif not is_baseline_only:
        prior_short = "Pre-Inflection"
        cur_short = "Post-Inflection"
        basis_label = "Pre-Inflection → Post-Inflection"
        cur_pace = float(post_summary.get("commits_per_active_day") or 0.0)
        pri_pace = float(pre_summary.get("commits_per_active_day") or 0.0)
        cur_weekly = round(cur_pace * 7.0, 1)
        pri_weekly = round(pri_pace * 7.0, 1)
        cur_test = float(post_summary.get("test_touching_pct") or 0.0)
        pri_test = float(pre_summary.get("test_touching_pct") or 0.0)
        test_delta_pts = round(cur_test - pri_test, 1)
        cur_med = float(post_summary.get("median_diff_lines") or 0.0)
        pri_med = float(pre_summary.get("median_diff_lines") or 0.0)
        med_delta_pct = safe_delta_pct(cur_med, pri_med)
        cur_rev = float(post_summary.get("revert_rate_pct") or 0.0)
        pri_rev = float(pre_summary.get("revert_rate_pct") or 0.0)
        rev_delta_pts = round(cur_rev - pri_rev, 2)
        cur_conc = int(concurrency.get("total_active_subsystems") if use_subsystems else l3.get("active_repos_count") or 0)
        pri_conc = max(1, int(round(cur_conc / max(1.0, mult))))
    else:
        prior_short = "1.0× Baseline"
        cur_short = window_label
        basis_label = f"{window_label} Baseline"
        cur_pace = float(overall_summary.get("commits_per_active_day") or 0.0)
        pri_pace = cur_pace
        cal_weeks = max(1.0 / 7.0, float(l3.get("calendar_days") or 7) / 7.0)
        cur_weekly = round(float(l3.get("commits") or 0) / cal_weeks, 1)
        pri_weekly = cur_weekly
        cur_test = float(overall_summary.get("test_touching_pct") or 0.0)
        pri_test = cur_test
        test_delta_pts = None
        cur_med = float(overall_summary.get("median_diff_lines") or 0.0)
        pri_med = cur_med
        med_delta_pct = None
        cur_rev = float(overall_summary.get("revert_rate_pct") or 0.0)
        pri_rev = cur_rev
        rev_delta_pts = None
        cur_conc = int(concurrency.get("total_active_subsystems") if use_subsystems else l3.get("active_repos_count") or 0)
        pri_conc = cur_conc

    has_before_after = has_comp or (not is_baseline_only)
    lang_segments, top_lang_name, typed_share_pct = _build_language_segments(live, top_langs)
    inf_month = str(inflection.get("date") or "")[:7] if not is_baseline_only else ""
    month_points = _build_month_points(monthly_series, inf_month)

    value_econ = _compute_value_economics(
        l3=l3, l4=l4, live=live, benchmarks=benchmarks, debt_hotspots=debt_hotspots,
        workspace_inventory=workspace_inventory, live_code_cx=live_code_cx, cur_rev_pct=cur_rev,
    )
    roi = corporate_kpi.get("tool_roi_summary") or {}
    ai_pct = float(roi.get("ai_co_authored_pct", l3.get("co_authored_by_ai_pct", 0.0)))
    orch_pct = float(roi.get("orchestration_pct", 0.0))
    quality_preserved = bool(roi.get("quality_preserved", True))

    conc_unit_short = "Subsystems / Wk" if use_subsystems else "Products / Mo"
    conc_peak_val = (
        int(concurrency.get("peak_active_subsystems_week") or concurrency.get("total_active_subsystems") or 0)
        if use_subsystems
        else int(concurrency.get("peak_active_repos_month") or l3.get("active_repos_count") or 0)
    )

    fte_low = value_econ["fte_low"]
    fte_high = value_econ["fte_high"]
    if fte_high >= 10.0:
        fte_str = f"{fte_low:.0f}–{fte_high:.0f}× FTE"
    elif fte_high > 0:
        fte_str = f"{fte_low:.1f}–{fte_high:.1f}× FTE"
    else:
        fte_str = f"{cur_weekly:.1f}/wk"
    clean_landing_pct = value_econ["clean_landing_pct"]
    revert_commits = value_econ["revert_commits"]

    # Slide 1: corp_velocity_headline
    if has_comp and cpad_ratio is not None:
        s1_stat = f"{cpad_ratio:.1f}× {period_label}"
        s1_delta = fmt_signed_pct(period_comparison.get("commits_per_active_day_delta_pct"))
        s1_copy = (
            f"Audited engineering throughput expanded from {pri_pace:.1f} to {cur_pace:.1f} updates/active day "
            f"in {nat_window} ({cur_weekly:.1f}/wk) at {clean_landing_pct:.2f}% release reliability."
        )
    elif not is_baseline_only:
        s1_stat = f"{mult:.1f}× Lift"
        s1_delta = fmt_signed_pct(safe_delta_pct(cur_pace, pri_pace))
        s1_copy = (
            f"Sustained engineering pace moved from {pri_pace:.1f} to {cur_pace:.1f} updates/active day "
            f"with verifiable quality and rollback guardrails."
        )
    else:
        s1_stat = f"{cur_pace:.1f}/day"
        s1_delta = "1.0× Baseline"
        s1_copy = (
            f"Decision-grade delivery baseline across {fmt_int(l3['commits'])} verified updates, "
            f"{cur_test:.1f}% automated tests, and {clean_landing_pct:.2f}% clean landings."
        )

    headline = f"{window_label} Engineering Velocity & Value Briefing"
    subtitle = (
        f"Audited QBR telemetry: {s1_stat} pace, {value_econ['retention_pct']:.0f}% IP retention, "
        f"{clean_landing_pct:.2f}% clean landings, and {value_econ['ci_coverage_pct']:.0f}% CI coverage."
    )

    slide_1 = {
        "slide": 1,
        "id": "corp_velocity_headline",
        "eyebrow": f"Engineering QBR Brief · {window_label}",
        "title": "Velocity Expansion & Release Reliability",
        "stat": s1_stat,
        "copy": s1_copy,
        "kpis": [
            {"value": fmt_int(l3["commits"]), "label": "Shipped Updates", "accent": "brass"},
            {"value": f"{cur_weekly:.1f}/wk", "label": "Weekly Throughput"},
            {"value": f"{clean_landing_pct:.2f}%", "label": "Clean Landings", "accent": "teal"},
            {"value": f"{cur_test:.1f}%", "label": "Automated Tests"},
        ],
        "visual": {
            "type": "monthly_sparkline",
            "caption": "Monthly Engineering Velocity (Updates / Active Day)",
            "before_label": prior_short,
            "before_value": f"{pri_pace:.1f}/day",
            "after_label": cur_short,
            "after_value": f"{cur_pace:.1f}/day",
            "delta_badge": s1_delta,
            "inflection_month": inf_month or None,
            "series": month_points,
        },
    }

    # Slide 2: corp_value_economics (Delivery Value, Capacity Benchmark, IP Retention & Release Reliability)
    slide_2 = {
        "slide": 2,
        "id": "corp_value_economics",
        "eyebrow": f"Delivery Value & Capacity Economics · {window_label}",
        "title": "Output Value Beyond Raw Activity",
        "stat": f"{value_econ['retention_pct']:.0f}% IP Kept",
        "copy": (
            f"Translating engineering cadence into durable software assets: {fmt_compact(live['programming_code_lines'])} surviving live lines, "
            f"{fmt_int(value_econ['owned_commits'])} owned product updates, and {clean_landing_pct:.2f}% clean landings."
        ),
        "kpis": [
            {"value": fte_str, "label": "Cadence Proxy", "accent": "brass"},
            {"value": f"{value_econ['retention_pct']:.1f}%", "label": "IP Retention"},
            {"value": f"{value_econ['owned_share_pct']:.0f}%", "label": "Owned IP Share"},
            {"value": f"{fmt_int(revert_commits)}", "label": "Total Rollbacks", "accent": "teal"},
        ],
        "visual": {
            "type": "value_metrics",
            "caption": "4 Executive Value & Capacity Indicators",
            "badge": "Audited Economics",
            "metrics": [
                {
                    "title": "Cadence Throughput Benchmark",
                    "value": fte_str,
                    "badge": "Cadence Proxy",
                    "detail": f"{fmt_int(value_econ['post_commits_per_week'])} updates/wk vs. 10–20 IC updates/wk benchmark (pace proxy, not headcount)",
                    "accent": "brass",
                },
                {
                    "title": value_econ["retention_label"],
                    "value": f"{value_econ['retention_pct']:.1f}%",
                    "badge": f"{fmt_compact(live['programming_code_lines'])} live",
                    "detail": value_econ["retention_detail"],
                    "accent": "teal",
                },
                {
                    "title": "Owned Product IP vs. Ecosystem",
                    "value": f"{fmt_int(value_econ['owned_commits'])} owned",
                    "badge": f"+{fmt_int(value_econ['fork_commits'])} OSS" if value_econ["fork_commits"] > 0 else "100% Owned IP",
                    "detail": (
                        f"{value_econ['owned_share_pct']:.0f}% proprietary product delivery plus {fmt_int(value_econ['fork_commits'])} upstream ecosystem updates"
                        if value_econ["fork_commits"] > 0
                        else "100% of verified delivery concentrated directly in owned product repositories"
                    ),
                    "accent": "copper",
                },
                {
                    "title": "Release Reliability",
                    "value": f"{clean_landing_pct:.2f}%",
                    "badge": f"{fmt_int(revert_commits)} rollback(s)",
                    "detail": f"Clean-landing share across {fmt_int(l3['commits'])} verified production updates",
                    "accent": "teal",
                },
            ],
            "footnote": "Throughput benchmark compares calendar-week delivery cadence to a conservative 10–20 IC updates/wk baseline; it measures delivery velocity, never headcount replacement.",
        },
    }

    # Slide 3: corp_kpi_scorecard (5-Row Boardroom KPI Table)
    test_badge = fmt_signed_pts(test_delta_pts, decimals=1) if test_delta_pts is not None else "Baseline"
    diff_badge = fmt_signed_pct(med_delta_pct) if med_delta_pct is not None else "Baseline"
    if pri_rev > 0 and cur_rev > 0 and pri_rev > cur_rev:
        rollback_badge = f"{pri_rev / cur_rev:.1f}× safer"
    elif pri_rev > 0 and cur_rev == 0:
        rollback_badge = "Zero rollbacks"
    elif rev_delta_pts is not None:
        rollback_badge = fmt_signed_pts(rev_delta_pts, decimals=2)
    else:
        rollback_badge = "Baseline"
    pace_delta_badge = f"{cpad_ratio:.1f}×" if (has_comp and cpad_ratio is not None) else (f"{mult:.1f}×" if not is_baseline_only else "1.0×")
    weekly_ratio = safe_ratio(cur_weekly, pri_weekly) if pri_weekly > 0 else None
    weekly_delta_badge = f"{weekly_ratio:.1f}×" if has_before_after and weekly_ratio is not None else "Baseline"

    s3_stat = f"{period_comparison['commits_ratio']:.1f}× Volume" if (has_comp and period_comparison.get("commits_ratio") is not None) else f"{fmt_int(l3['commits'])} Updates"
    slide_3 = {
        "slide": 3,
        "id": "corp_kpi_scorecard",
        "eyebrow": f"Executive KPI Scorecard · {basis_label}",
        "title": "Period-over-Period Velocity & Quality",
        "stat": s3_stat,
        "copy": (
            f"Apples-to-apples boardroom KPIs comparing {prior_short} to {cur_short} across daily pace, "
            f"weekly throughput, automated tests, review size, and rollback rate."
        ),
        "kpis": [
            {"value": fmt_compact(l3["programming_code_insertions"]), "label": "Production Code Added", "accent": "brass"},
            {"value": f"{cur_med:.0f} lines", "label": "Median Review Size"},
            {"value": fmt_int(l3["active_days"]), "label": "Active Days"},
            {"value": f"{cur_rev:.2f}%", "label": "Rollback Rate", "accent": "teal"},
        ],
        "visual": {
            "type": "kpi_table",
            "caption": "5 Core Engineering Delivery & Stability KPIs",
            "prior_header": prior_short,
            "current_header": cur_short,
            "rows": [
                {
                    "kpi": "Daily Delivery Pace",
                    "prior": f"{pri_pace:.1f}/day" if has_before_after else "—",
                    "current": f"{cur_pace:.1f}/day",
                    "delta": pace_delta_badge,
                    "tone": "good",
                },
                {
                    "kpi": "Weekly Throughput",
                    "prior": f"{pri_weekly:.1f}/wk" if has_before_after else "—",
                    "current": f"{cur_weekly:.1f}/wk",
                    "delta": weekly_delta_badge,
                    "tone": "good",
                },
                {
                    "kpi": "Automated Test Coverage",
                    "prior": f"{pri_test:.1f}%" if has_before_after else "—",
                    "current": f"{cur_test:.1f}%",
                    "delta": test_badge,
                    "tone": "good" if (test_delta_pts is None or test_delta_pts >= 0) else "neutral",
                },
                {
                    "kpi": "Median Review Size",
                    "prior": f"{pri_med:.0f} lines" if has_before_after else "—",
                    "current": f"{cur_med:.0f} lines",
                    "delta": diff_badge,
                    "tone": "good" if (med_delta_pct is None or med_delta_pct <= 0) else "neutral",
                },
                {
                    "kpi": "Production Rollback Rate",
                    "prior": f"{pri_rev:.2f}%" if has_before_after else "—",
                    "current": f"{cur_rev:.2f}%",
                    "delta": rollback_badge,
                    "tone": "good" if (rev_delta_pts is None or rev_delta_pts <= 0) else "neutral",
                },
            ],
        },
    }

    # Slide 4: corp_toolchain_roi (Empirical AI & Orchestration Toolchain ROI)
    pre_pace = float(pre_summary.get("commits_per_active_day") or 0.0)
    post_pace = float(post_summary.get("commits_per_active_day") or 0.0)
    peak_month_pace = max((float(m.get("commits_per_active_day") or 0.0) for m in monthly_series), default=post_pace)
    stages: list[dict[str, Any]] = []
    if has_comp and not is_baseline_only and pri_pace > 0:
        stages = [
            {"label": f"{prior_short} Baseline", "pace": round(pri_pace, 1), "pace_str": f"{pri_pace:.1f}/day", "mult_str": "1.0×", "accent": "muted"},
            {"label": f"{cur_short} Pre-Inflection", "pace": round(pre_pace, 1), "pace_str": f"{pre_pace:.1f}/day", "mult_str": f"{pre_pace / pri_pace:.1f}×", "accent": "teal"},
            {"label": "Post-Inflection Peak", "pace": round(post_pace, 1), "pace_str": f"{post_pace:.1f}/day", "mult_str": f"{post_pace / pri_pace:.1f}×", "accent": "brass"},
        ]
        s4_stat = f"{post_pace / pri_pace:.1f}× Peak ROI"
    elif not is_baseline_only and pre_pace > 0:
        stages = [
            {"label": "1.0× Baseline", "pace": round(pre_pace, 1), "pace_str": f"{pre_pace:.1f}/day", "mult_str": "1.0×", "accent": "muted"},
            {"label": "Post-Inflection Sustained", "pace": round(post_pace, 1), "pace_str": f"{post_pace:.1f}/day", "mult_str": f"{mult:.1f}×", "accent": "teal"},
        ]
        if peak_month_pace > post_pace * 1.05:
            stages.append({"label": "Peak Shipping Month", "pace": round(peak_month_pace, 1), "pace_str": f"{peak_month_pace:.1f}/day", "mult_str": f"{peak_month_pace / pre_pace:.1f}×", "accent": "brass"})
        s4_stat = f"{mult:.1f}× Lift"
    else:
        stages = [{"label": "Current Baseline", "pace": round(cur_pace, 1), "pace_str": f"{cur_pace:.1f}/day", "mult_str": "1.0×", "accent": "brass"}]
        s4_stat = f"{ai_pct:.0f}% AI-Assisted" if ai_pct > 0 else f"{cur_pace:.1f}/day"

    roi_verdict_str = "Guardrails Preserved" if quality_preserved else "Tighten Guardrails"
    tool_mix = value_econ["toolchain_top"]
    tool_mix_str = " · ".join(t["name"] for t in tool_mix[:3]) if tool_mix else f"{ai_pct:.0f}% AI-Assisted"
    tool_mix_detail = (
        ", ".join(f"{t['name']} ({fmt_compact(t['count'])})" for t in tool_mix)
        if tool_mix
        else f"{ai_pct:.1f}% explicitly attested AI-assisted updates verified from git history"
    )

    slide_4 = {
        "slide": 4,
        "id": "corp_toolchain_roi",
        "eyebrow": "AI Tool & Orchestration ROI",
        "title": "Empirical Value Beyond Seat Licenses",
        "stat": s4_stat,
        "copy": (
            f"Measured against shipped software rather than seat counts: {ai_pct:.0f}% AI-assisted updates "
            f"paired with structured orchestration and {clean_landing_pct:.2f}% clean landings."
        ),
        "kpis": [
            {"value": f"{ai_pct:.0f}%", "label": "AI-Assisted Share", "accent": "brass"},
            {"value": f"{orch_pct:.0f}%", "label": "Orchestrated Work"},
            {"value": f"{post_pace:.1f}/day", "label": "Post-Inflection Pace"},
            {"value": f"{cur_rev:.2f}%", "label": "Rollbacks", "accent": "teal"},
        ],
        "visual": {
            "type": "stage_bars",
            "caption": "Multi-Stage Velocity Return on Workflow Investment",
            "stages": stages,
            "proof_cards": [
                {
                    "title": "Verified Toolchain Mix",
                    "value": tool_mix_str,
                    "detail": tool_mix_detail,
                    "accent": "brass",
                },
                {
                    "title": "Quality ROI Verdict",
                    "value": roi_verdict_str,
                    "detail": f"{clean_landing_pct:.2f}% clean landings with {cur_test:.1f}% automated tests",
                    "accent": "teal",
                },
            ],
        },
    }

    # Slide 5: corp_portfolio_bandwidth (Parallel Product Delivery Bandwidth)
    if use_subsystems:
        s5_title = "Parallel Subsystem Bandwidth"
        s5_stat = f"{concurrency['peak_active_subsystems_week']}/wk"
        s5_copy = (
            f"Up to {concurrency['peak_active_subsystems_week']} distinct subsystems shipped in parallel per week "
            f"({concurrency['peak_active_subsystems_day']}/day peak) across {fmt_int(concurrency['total_active_subsystems'])} active subsystems."
        )
        s5_rows = [
            {"label": "Total Active Subsystems", "value": int(concurrency["total_active_subsystems"]), "value_str": fmt_int(concurrency["total_active_subsystems"]), "accent": "brass"},
            {"label": "Peak Weekly Subsystems", "value": int(concurrency["peak_active_subsystems_week"]), "value_str": f"{fmt_int(concurrency['peak_active_subsystems_week'])}/wk", "accent": "teal"},
            {"label": "Peak Daily Parallel", "value": int(concurrency["peak_active_subsystems_day"]), "value_str": f"{fmt_int(concurrency['peak_active_subsystems_day'])}/day", "accent": "copper"},
            {"label": "Avg Weekly Active", "value": float(concurrency["avg_active_subsystems_week"]), "value_str": f"{concurrency['avg_active_subsystems_week']}/wk", "accent": "muted"},
        ]
        s5_callouts = [
            {"value": fmt_int(concurrency["total_active_subsystems"]), "label": "Active Subsystems"},
            {"value": f"{active_commit_cx['cross_subsystem_2plus_pct']:.0f}%", "label": "Multi-Module Changes"},
        ]
    else:
        prior_repos = int(pw.get("active_repos_count") or 0) if has_comp else 0
        s5_title = "Parallel Portfolio Delivery Bandwidth"
        s5_stat = f"{concurrency['peak_active_repos_month']} Products/Mo"
        s5_copy = (
            f"Execution bandwidth scaled to {concurrency['peak_active_repos_month']} parallel products in one month "
            f"and {concurrency['peak_active_repos_day']} in a single day across {fmt_int(concurrency['total_active_subsystems'])} subsystems."
        )
        fourth_row = (
            {"label": f"Prior Baseline ({prior_short})", "value": prior_repos, "value_str": f"{fmt_int(prior_repos)} total", "accent": "muted"}
            if prior_repos > 0
            else {"label": "Peak Weekly Products", "value": int(concurrency["peak_active_repos_week"]), "value_str": f"{fmt_int(concurrency['peak_active_repos_week'])}/wk", "accent": "muted"}
        )
        s5_rows = [
            {"label": "Peak Monthly Products", "value": int(concurrency["peak_active_repos_month"]), "value_str": f"{fmt_int(concurrency['peak_active_repos_month'])}/mo", "accent": "brass"},
            {"label": "Peak Daily Parallel", "value": int(concurrency["peak_active_repos_day"]), "value_str": f"{fmt_int(concurrency['peak_active_repos_day'])}/day", "accent": "teal"},
            {"label": "Avg Monthly Active", "value": float(concurrency["avg_active_repos_month"]), "value_str": f"{concurrency['avg_active_repos_month']}/mo", "accent": "copper"},
            fourth_row,
        ]
        s5_callouts = [
            {"value": fmt_int(l3["active_repos_count"]), "label": "Total Active Products"},
            {"value": fmt_int(concurrency["total_active_subsystems"]), "label": "Active Subsystems"},
        ]

    slide_5 = {
        "slide": 5,
        "id": "corp_portfolio_bandwidth",
        "eyebrow": "Delivery Capacity & Portfolio Bandwidth",
        "title": s5_title,
        "stat": s5_stat,
        "copy": s5_copy,
        "kpis": [
            {"value": fmt_int(conc_peak_val), "label": conc_unit_short, "accent": "brass"},
            {"value": fmt_int(l3["active_repos_count"]), "label": "Active Products"},
            {"value": fmt_int(concurrency["total_active_subsystems"]), "label": "Active Subsystems"},
            {"value": f"{concurrency['peak_active_repos_day'] if not use_subsystems else concurrency['peak_active_subsystems_day']}/day", "label": "Peak Single Day", "accent": "teal"},
        ],
        "visual": {
            "type": "concurrency_bars",
            "mode": "subsystems" if use_subsystems else "repos",
            "rows": s5_rows,
            "callouts": s5_callouts,
        },
    }

    # Slide 6: corp_risk_governance (CI Coverage, Modularity, Security Hygiene & Tech Debt Backlog — 100% Redacted!)
    ci_pct = value_econ["ci_coverage_pct"]
    ci_covered = value_econ["ci_covered"]
    owned_total = value_econ["owned_repos_total"]
    missing_ci = value_econ["missing_ci_count"]
    flat_flow_pct = value_econ["flat_flow_pct"]
    avg_fn = value_econ["avg_fn"]
    fn_cnt = value_econ["functions_count"]
    s_false = value_econ["shell_false_guards"]
    s_true = value_econ["shell_true_calls"]
    oversized_total = value_econ["oversized_total"]
    safe_subproc_pct = round(100.0 * s_false / max(1, s_false + s_true), 1) if (s_false + s_true) > 0 else 100.0

    slide_6 = {
        "slide": 6,
        "id": "corp_risk_governance",
        "eyebrow": "Risk, CI Coverage & Codebase Governance",
        "title": "Operational Risk & Tech Debt Posture",
        "stat": f"{ci_pct:.0f}% CI Gated",
        "copy": (
            f"Audited governance across {fmt_int(owned_total)} owned repositories: {fmt_int(ci_covered)} CI-gated, "
            f"{flat_flow_pct:.1f}% flat control flow, and {fmt_int(oversized_total)} oversized modules tracked."
        ),
        "kpis": [
            {"value": f"{ci_covered}/{owned_total}", "label": "CI-Gated Repos", "accent": "brass"},
            {"value": f"{flat_flow_pct:.1f}%", "label": "Flat Control Flow", "accent": "teal"},
            {"value": fmt_int(s_false), "label": "Safe Subproc Guards"},
            {"value": fmt_int(oversized_total), "label": "Files >800 Lines", "accent": "copper"},
        ],
        "visual": {
            "type": "governance_posture",
            "caption": "Redacted Boardroom Governance & Technical Debt Posture",
            "typed_share_pct": typed_share_pct,
            "segments": lang_segments,
            "health_cards": [
                {
                    "title": "CI Automation Coverage (Owned Repositories)",
                    "value": f"{ci_covered} / {owned_total} ({ci_pct:.0f}%)",
                    "pct": ci_pct,
                    "detail": (
                        f"{fmt_int(missing_ci)} owned repositories queued for starter CI workflows"
                        if missing_ci > 0
                        else "100% of owned repositories protected by automated CI pipelines"
                    ),
                    "accent": "copper" if ci_pct < 60.0 else "teal",
                },
                {
                    "title": "Structural Modularity & Function Discipline",
                    "value": f"{flat_flow_pct:.1f}% flat · {avg_fn:.0f} lines avg" if avg_fn > 0 else f"{flat_flow_pct:.1f}% flat",
                    "pct": flat_flow_pct,
                    "detail": (
                        f"Measured across {fmt_compact(fn_cnt)} live production functions ({typed_share_pct:.0f}% statically typed)"
                        if fn_cnt > 0
                        else f"Statically typed share at {typed_share_pct:.0f}% across live production code"
                    ),
                    "accent": "teal",
                },
                {
                    "title": "Subprocess Safety & Modularization Backlog",
                    "value": f"{fmt_int(s_false)} safe · {fmt_int(oversized_total)} >800L",
                    "pct": safe_subproc_pct if oversized_total == 0 else max(22.0, min(88.0, safe_subproc_pct - 15.0)),
                    "detail": f"{fmt_int(s_true)} shell-true review item(s) · {fmt_int(oversized_total)} oversized modules prioritized for refactoring",
                    "accent": "brass",
                },
            ],
        },
    }

    # Slide 7: corp_executive_summary (Boardroom Readiness & Audit Trail)
    takeaway_quote = (
        "Decision-grade telemetry links velocity directly to durable IP retention, empirical toolchain ROI, and auditable risk governance."
    )
    slide_7 = {
        "slide": 7,
        "id": "corp_executive_summary",
        "eyebrow": f"Executive QBR Summary · {window_label}",
        "title": "Boardroom Value & Audit Readiness",
        "stat": "Audited ROI",
        "copy": f"Four boardroom pillars from {nat_window} — connecting velocity, IP economics, toolchain ROI, and governance without self-reporting bias.",
        "kpis": [
            {"value": s1_stat, "label": "Velocity Lift", "accent": "brass"},
            {"value": f"{value_econ['retention_pct']:.0f}%", "label": "IP Retained"},
            {"value": f"{clean_landing_pct:.2f}%", "label": "Clean Landings", "accent": "teal"},
            {"value": "0", "label": "Privacy Leaks"},
        ],
        "visual": {
            "type": "executive_scorecard",
            "caption": "4-Pillar Boardroom Value & Governance Scorecard",
            "badge": "Public-Safe Brief",
            "rows": [
                {
                    "dimension": "Velocity ROI",
                    "metric": s1_stat,
                    "proof": f"{cur_weekly:.1f} updates/wk · {s4_stat} ({roi_verdict_str})",
                },
                {
                    "dimension": "Delivery Value",
                    "metric": f"{value_econ['retention_pct']:.0f}% IP Kept",
                    "proof": f"{fmt_compact(live['programming_code_lines'])} live lines · {fte_str} cadence proxy",
                },
                {
                    "dimension": "Release Reliability",
                    "metric": f"{clean_landing_pct:.2f}% Clean",
                    "proof": f"{cur_test:.1f}% tests ({test_badge}) · {cur_med:.0f}-line median · {fmt_int(revert_commits)} rollback(s)",
                },
                {
                    "dimension": "Governance Queue",
                    "metric": f"{ci_pct:.0f}% CI Gated",
                    "proof": f"{fmt_int(missing_ci)} CI onboarding · {fmt_int(oversized_total)} modules >800L · fail-closed privacy",
                },
            ],
            "takeaway": takeaway_quote,
            "cta_label": branding_label,
            "crew_url": CREW_URL,
            "cta_url": maestro_url,
        },
    }

    cards = [slide_1, slide_2, slide_3, slide_4, slide_5, slide_6, slide_7]

    return {
        "style": "corporate",
        "theme_variant": "light",
        "headline": headline,
        "subtitle": subtitle,
        "window_label": window_label,
        "basis_label": basis_label,
        "branding_label": branding_label,
        "crew_url": CREW_URL,
        "maestro_url": maestro_url,
        "public_share_safe": public_share_safe,
        "cards": cards,
    }


def compute_metrics_story(
    telemetry: dict[str, Any],
    manifest: dict[str, Any],
    audience: str | None = None,
    style: str = "social",
    dora: dict[str, Any] | None = None,
    vibes: dict[str, Any] | None = None,
    bus_factor: dict[str, Any] | None = None,
    vibes_rework_threshold_pp: float = DEFAULT_VIBES_REWORK_THRESHOLD_PP,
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
        pre_p90_diff = compute_percentile([int(e.get("prog_ins", 0)) + int(e.get("prog_del", 0)) for e in pre_events], 90.0)
        post_p90_diff = compute_percentile([int(e.get("prog_ins", 0)) + int(e.get("prog_del", 0)) for e in post_events], 90.0)
    else:
        pre_events = commit_events
        post_events = []
        pre_summary = overall_summary
        post_summary = overall_summary
        pre_p90_diff = overall_p90_diff
        post_p90_diff = overall_p90_diff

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
        use_pure_pre_ai = len(pure_pre_ai) >= 2
        baseline_events = pure_pre_ai if use_pure_pre_ai else pre_events
        baseline_cutoff_date = first_ai_date if use_pure_pre_ai else inflection_date
        baseline_label = "Pre-AI Baseline (1.0x)" if use_pure_pre_ai else "Pre-Inflection Baseline (1.0x)"
        baseline_summary = summarize_window_quality(baseline_events)
        baseline_rate = baseline_summary["commits_per_active_day"] or pre_summary["commits_per_active_day"] or 1.0
        post_rate = post_summary["commits_per_active_day"] or baseline_rate
        headline_multiplier = round(post_rate / max(0.01, baseline_rate), 2)
    else:
        baseline_events = pre_events
        baseline_cutoff_date = inflection_date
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
    sanitized_dora: dict[str, Any] | None = None
    if dora is not None:
        sanitized_dora = sanitize_dora_metrics(
            dora,
            style=style,
            privacy_mode=privacy_mode,
            public_share_safe=public_share_safe,
            manifest=manifest,
        )

    # Ingest VIBES provenance (explicit --vibes overrides embedded raw_telemetry.json vibes_provenance)
    if vibes is not None:
        vibes_raw_input: dict[str, Any] | None = vibes
        vibes_source_label = "vibes_arg"
    elif isinstance(telemetry.get("vibes_provenance"), dict):
        vibes_raw_input = telemetry.get("vibes_provenance")
        vibes_source_label = "telemetry"
    else:
        vibes_raw_input = None
        vibes_source_label = "none"
    sanitized_vibes = sanitize_vibes_correlation(
        vibes_raw_input,
        style=style,
        privacy_mode=privacy_mode,
        public_share_safe=public_share_safe,
        manifest=manifest,
        l3=l3,
        repos_count=len(repos),
        source_label=vibes_source_label,
    )

    # Compute / sanitize Bus-Factor & Churn x Complexity Hotspots via engine/bus_factor.py
    author_mode = str(l3.get("author_mode") or (telemetry.get("workspace_inventory") or {}).get("author_mode") or "solo").lower()
    if bus_factor is not None:
        bf_raw_input = bus_factor
    elif isinstance(telemetry.get("bus_factor_and_hotspots"), dict):
        bf_raw_input = telemetry["bus_factor_and_hotspots"]
    else:
        bf_raw_input = bus_factor_mod.analyze_bus_factor_and_hotspots(
            roots=None,
            telemetry_data=telemetry,
            manifest_data=manifest,
            team_mode=(author_mode == "team"),
            privacy_mode="strict" if (style == "social" or privacy_mode == "strict") else privacy_mode,
        )
    sanitized_bus_factor = sanitize_bus_factor_and_hotspots(
        bf_raw_input,
        style=style,
        privacy_mode=privacy_mode,
        public_share_safe=public_share_safe,
        manifest=manifest,
        author_mode=author_mode,
    )

    active_commit_cx = post_commit_cx if post_events else overall_commit_cx
    quality_rubric = build_quality_rubric(post_summary, active_commit_cx, live_code_cx)
    quality_radar = build_quality_radar(
        pre_summary=pre_summary,
        post_summary=post_summary,
        active_commit_cx=active_commit_cx,
        live_code_cx=live_code_cx,
        inflection_status=inflection_status,
        headline_multiplier=headline_multiplier,
        dora_metrics=sanitized_dora,
        vibes_correlation=sanitized_vibes,
        bus_factor_and_hotspots=sanitized_bus_factor,
        vibes_rework_threshold_pp=vibes_rework_threshold_pp,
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
        "crew_url": CREW_URL,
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

    daily_rows = _extract_daily_commit_and_loc_rows(daily_series, commit_events)
    if inflection_date and not is_baseline_only:
        pre_cutoff = baseline_cutoff_date if ("baseline_cutoff_date" in locals() and baseline_cutoff_date) else inflection_date
        pre_daily_commits = [r[1] for r in daily_rows if r[0] < pre_cutoff]
        post_daily_commits = [r[1] for r in daily_rows if r[0] >= inflection_date]
        pre_daily_loc = [r[2] for r in daily_rows if r[0] < pre_cutoff]
        post_daily_loc = [r[2] for r in daily_rows if r[0] >= inflection_date]
    else:
        pre_daily_commits = [r[1] for r in daily_rows]
        post_daily_commits = []
        pre_daily_loc = [r[2] for r in daily_rows]
        post_daily_loc = []

    inflection_commits_stat = compute_bootstrap_ci_and_cliffs_delta(
        pre_daily_commits,
        post_daily_commits,
        is_baseline_only=is_baseline_only,
    )
    inflection_loc_stat = compute_bootstrap_ci_and_cliffs_delta(
        pre_daily_loc,
        post_daily_loc,
        is_baseline_only=is_baseline_only,
    )

    inflection_obj = {
        **inflection,
        "status": inflection_status,
        "headline_multiplier": headline_multiplier,
        "ci_95_low": inflection_commits_stat["ci_95_low"],
        "ci_95_high": inflection_commits_stat["ci_95_high"],
        "n_resamples": inflection_commits_stat["n_resamples"],
        "cliffs_delta": inflection_commits_stat["cliffs_delta"],
        "effect_magnitude": inflection_commits_stat["effect_magnitude"],
        "confidence_verdict": inflection_commits_stat["confidence_verdict"],
        "statistical_confidence": {
            "commits_per_active_day": inflection_commits_stat,
            "prog_loc_per_active_day": inflection_loc_stat,
            "ci_95_low": inflection_commits_stat["ci_95_low"],
            "ci_95_high": inflection_commits_stat["ci_95_high"],
            "n_resamples": inflection_commits_stat["n_resamples"],
            "cliffs_delta": inflection_commits_stat["cliffs_delta"],
            "effect_magnitude": inflection_commits_stat["effect_magnitude"],
            "confidence_verdict": inflection_commits_stat["confidence_verdict"],
        },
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
        daily_series=daily_series,
        commit_events=commit_events,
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
        dora_metrics=sanitized_dora,
        vibes_correlation=sanitized_vibes,
        bus_factor_and_hotspots=sanitized_bus_factor,
        vibes_rework_threshold_pp=vibes_rework_threshold_pp,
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
        vibes_correlation=sanitized_vibes,
        bus_factor_and_hotspots=sanitized_bus_factor,
        vibes_rework_threshold_pp=vibes_rework_threshold_pp,
    )

    benchmarks_obj = {
        "fte_ic_commits_per_week_low": FTE_BENCHMARK_LOW,
        "fte_ic_commits_per_week_high": FTE_BENCHMARK_HIGH,
        "post_inflection_commits_per_week": round(post_commits_per_week, 1),
        "fte_range_low": fte_low,
        "fte_range_high": fte_high,
    }

    if style == "personal":
        social_story = build_personal_social_story(
            window_label=window_label,
            scope_profile=scope_profile,
            branding_label=branding_label,
            maestro_url=maestro_url,
            public_share_safe=public_share_safe,
            l3=l3,
            live=live,
            overall_summary=overall_summary,
            pre_summary=pre_summary,
            post_summary=post_summary,
            overall_commit_cx=overall_commit_cx,
            pre_commit_cx=pre_commit_cx,
            active_commit_cx=active_commit_cx,
            overall_p90_diff=overall_p90_diff,
            pre_p90_diff=pre_p90_diff,
            post_p90_diff=post_p90_diff,
            inflection=inflection_obj,
            period_comparison=period_comparison,
            concurrency=concurrency_obj,
            personal_retro=personal_retro,
            chronotype_summary=chronotype_summary,
            top_langs=top_langs,
            streak=streak,
            monthly_series=monthly_series,
            recent_45_pct=recent_45_pct,
            daily_series=daily_series,
            repos=repos,
            l4=l4,
            debt_hotspots=debt_hotspots,
            workspace_inventory=telemetry.get("workspace_inventory", {}),
            live_code_cx=live_code_cx,
        )
    elif style == "corporate":
        social_story = build_corporate_social_story(
            window_label=window_label,
            scope_profile=scope_profile,
            branding_label=branding_label,
            maestro_url=maestro_url,
            public_share_safe=public_share_safe,
            l3=l3,
            live=live,
            overall_summary=overall_summary,
            pre_summary=pre_summary,
            post_summary=post_summary,
            overall_commit_cx=overall_commit_cx,
            pre_commit_cx=pre_commit_cx,
            active_commit_cx=active_commit_cx,
            live_code_cx=live_code_cx,
            overall_p90_diff=overall_p90_diff,
            pre_p90_diff=pre_p90_diff,
            post_p90_diff=post_p90_diff,
            inflection=inflection_obj,
            period_comparison=period_comparison,
            concurrency=concurrency_obj,
            corporate_kpi=corporate_kpi,
            top_langs=top_langs,
            streak=streak,
            monthly_series=monthly_series,
            l4=l4,
            benchmarks=benchmarks_obj,
            debt_hotspots=debt_hotspots,
            workspace_inventory=telemetry.get("workspace_inventory", {}),
        )
    else:
        social_story = build_social_story(
            window_label=window_label,
            scope_profile=scope_profile,
            branding_label=branding_label,
            maestro_url=maestro_url,
            public_share_safe=public_share_safe,
            l3=l3,
            live=live,
            overall_summary=overall_summary,
            pre_summary=pre_summary,
            post_summary=post_summary,
            overall_commit_cx=overall_commit_cx,
            pre_commit_cx=pre_commit_cx,
            active_commit_cx=active_commit_cx,
            overall_p90_diff=overall_p90_diff,
            pre_p90_diff=pre_p90_diff,
            post_p90_diff=post_p90_diff,
            inflection=inflection_obj,
            period_comparison=period_comparison,
            concurrency=concurrency_obj,
            quality_radar=quality_radar,
            top_langs=top_langs,
            streak=streak,
            monthly_series=monthly_series,
            eras=eras,
            personal_retro=personal_retro,
            chronotype_summary=chronotype_summary,
            l4=l4,
            daily_series=daily_series,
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
                    "graph_sources": {},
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
        "benchmarks": benchmarks_obj,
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
        "vibes_correlation": sanitized_vibes,
        "bus_factor_and_hotspots": sanitized_bus_factor,
    }
    if sanitized_dora is not None:
        story["dora_metrics"] = sanitized_dora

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
    dora = story.get("dora_metrics") if isinstance(story.get("dora_metrics"), dict) else None

    dora_cols: list[str] = []
    dora_extra_rows: list[list[str]] = []
    if dora is not None and isinstance(dora.get("portfolio"), dict):
        dp = dora["portfolio"]
        pr_m = dp.get("pr_metrics") or {}
        rev_med = (pr_m.get("review_turnaround_hours") or {}).get("median")
        lt_block = pr_m.get("lead_time_for_changes_hours") or {}
        lt_med = lt_block.get("median")
        lt_band = str(lt_block.get("dora_band") or "insufficient_data")
        dep_block = dp.get("deployment_frequency") or {}
        dep_wk = dep_block.get("deployments_per_active_week")
        dep_band = str(dep_block.get("dora_band") or "insufficient_data")
        cfr_block = dp.get("change_failure_rate") or {}
        cfr_pct = cfr_block.get("cfr_pct")
        cfr_band = str(cfr_block.get("dora_band") or "insufficient_data")
        ci_block = dp.get("ci_reliability") or {}
        flake_pct = ci_block.get("flake_rate_pct")
        rerun_pct = ci_block.get("rerun_rate_pct")

        rev_s = f"{float(rev_med):.2f}" if rev_med is not None else "N/A"
        lt_s = f"{float(lt_med):.2f}" if lt_med is not None else "N/A"
        dep_s = f"{float(dep_wk):.2f}" if dep_wk is not None else "N/A"
        cfr_s = f"{float(cfr_pct):.2f}%" if cfr_pct is not None else "N/A"
        flake_s = f"{float(flake_pct):.2f}%" if flake_pct is not None else "N/A"
        dora_cols = [rev_s, lt_s, dep_s, dep_band, cfr_s, flake_s]

        signals = story.get("quality_radar", {}).get("signals") or {}
        cfr_stat = _radar_to_kpi_status((signals.get("dora_change_failure_rate") or {}).get("status", "healthy"))
        ci_stat = _radar_to_kpi_status((signals.get("dora_ci_flake_rate") or {}).get("status", "healthy"))
        dora_extra_rows = [
            [
                "DORA PR Review Turnaround",
                f"{rev_s}h" if rev_med is not None else "N/A",
                "N/A",
                "DORA",
                "HEALTHY",
                "hours (median)",
                window_label,
                *dora_cols,
            ],
            [
                "DORA Lead Time for Changes",
                f"{lt_s}h" if lt_med is not None else "N/A",
                "N/A",
                lt_band,
                "HEALTHY" if lt_band in ("elite", "high", "insufficient_data") else ("WATCH" if lt_band == "medium" else "ALERT"),
                "hours (median)",
                window_label,
                *dora_cols,
            ],
            [
                "DORA Deployment Frequency",
                f"{dep_s}/wk" if dep_wk is not None else "N/A",
                "N/A",
                dep_band,
                "HEALTHY" if dep_band in ("elite", "high", "insufficient_data") else ("WATCH" if dep_band == "medium" else "ALERT"),
                "deploys/active-week",
                window_label,
                *dora_cols,
            ],
            [
                "DORA Change Failure Rate",
                cfr_s,
                "<=10% target",
                cfr_band,
                cfr_stat,
                "% failed deployments",
                window_label,
                *dora_cols,
            ],
            [
                "DORA CI Flake Rate",
                flake_s,
                "<5% target",
                f"rerun {float(rerun_pct):.1f}%" if rerun_pct is not None else "N/A",
                ci_stat,
                "% flaky SHAs",
                window_label,
                *dora_cols,
            ],
        ]

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    header = ["metric", "current", "prior", "delta", "status", "unit", "window"]
    if dora_cols:
        header.extend([
            "dora_pr_review_med_h",
            "dora_lead_time_med_h",
            "dora_deploy_freq_wk",
            "dora_deploy_band",
            "dora_cfr_pct",
            "dora_ci_flake_pct",
        ])
    writer.writerow(header)

    for row in corp.get("scorecard_rows", []):
        writer.writerow([
            row["kpi"],
            row["current"],
            row["prior"],
            row["delta"],
            row["status"],
            row.get("unit", ""),
            window_label,
            *dora_cols,
        ])

    writer.writerow([
        "Verified Commits",
        str(l3.get("commits", 0)),
        str(prior_w.get("commits", "N/A")) if has_comp else "N/A",
        fmt_signed_pct(pc.get("commits_delta_pct")) if has_comp else "Baseline",
        corp["overall_status"],
        "commits",
        window_label,
        *dora_cols,
    ])
    writer.writerow([
        "Strict Programming LOC Added",
        str(l3.get("programming_code_insertions", 0)),
        str(prior_w.get("programming_code_insertions", "N/A")) if has_comp else "N/A",
        fmt_ratio(pc.get("prog_loc_ratio")) if has_comp else "Baseline",
        "HEALTHY",
        "LOC",
        window_label,
        *dora_cols,
    ])
    writer.writerow([
        "AI Co-Authored Lower Bound",
        f"{float(l3.get('co_authored_by_ai_pct', 0.0)):.1f}%",
        "N/A",
        corp["tool_roi_summary"]["label"],
        "ALERT" if corp["tool_roi_summary"]["verdict"] == "speed_at_quality_cost" else "HEALTHY",
        "% commits",
        window_label,
        *dora_cols,
    ])
    writer.writerow([
        "Active Shipping Days",
        str(l3.get("active_days", 0)),
        str(prior_w.get("active_days", "N/A")) if has_comp else "N/A",
        f"{float(l3.get('active_day_density_pct', 0.0)):.1f}% density",
        "HEALTHY",
        "days",
        window_label,
        *dora_cols,
    ])
    writer.writerow([
        "Quality Radar Alerts",
        str(story["quality_radar"]["alerts_count"]),
        "0 target",
        story["quality_radar"]["overall_status"],
        story["quality_radar"]["overall_status"],
        "alerts",
        window_label,
        *dora_cols,
    ])
    for erow in dora_extra_rows:
        writer.writerow(erow)
    return buf.getvalue()


def _safe_summary_path(
    raw_path: pathlib.Path | str | None,
    *,
    strip_home: bool,
    basename_only: bool = False,
) -> str | None:
    if raw_path is None:
        return None
    s = str(raw_path)
    if basename_only:
        return pathlib.Path(s).name
    if strip_home:
        home_str = str(pathlib.Path.home())
        if len(home_str) > 3 and home_str in s:
            return pathlib.Path(s).name
    return s


def build_compact_summary(
    story: dict[str, Any],
    *,
    out_path: pathlib.Path | str | None = None,
    social_copy_out: pathlib.Path | str | None = None,
    csv_out: pathlib.Path | str | None = None,
    journal_out: pathlib.Path | str | None = None,
    max_bytes: int = MAX_SUMMARY_JSON_BYTES,
    include_tables: bool = False,
    cap_json: bool = True,
) -> dict[str, Any]:
    """Build a compact structured summary (JSON-capped <= max_bytes unless cap_json=False for post-TOON capping)."""
    cap = max(512, min(MAX_SUMMARY_JSON_BYTES, int(max_bytes)))
    meta = story.get("meta") or {}
    l3 = (story.get("layers") or {}).get("solo_and_agent_deduped") or {}
    inf = story.get("inflection") or {}
    pc = story.get("period_comparison") or {}
    radar = story.get("quality_radar") or {}
    corp = story.get("corporate_kpi") or {}
    pers = story.get("personal_retro") or {}
    pulse = story.get("crew_pulse") or {}

    priv_mode = str((meta.get("privacy_policy") or {}).get("mode") or "auto")
    strip_home = priv_mode in ("auto", "strict", "internal") or bool(meta.get("public_share_safe"))
    basename_only = priv_mode in ("auto", "strict")

    summary: dict[str, Any] = {
        "status": "PASS",
        "schema_version": SCHEMA_VERSION,
        "out": _safe_summary_path(out_path, strip_home=strip_home, basename_only=basename_only),
        "style": meta.get("style"),
        "audience": meta.get("audience"),
        "window_label": meta.get("window_label"),
        "scope_profile": meta.get("scope_profile"),
        "maestro_detected": bool(meta.get("maestro_detected", False)),
        "public_share_safe": bool(meta.get("public_share_safe", False)),
        "metrics_story_sha256": meta.get("metrics_story_sha256", ""),
        "commits": int(l3.get("commits", 0)),
        "active_days": int(l3.get("active_days", 0)),
        "programming_code_insertions": int(l3.get("programming_code_insertions", 0)),
        "inflection_status": inf.get("status"),
        "inflection_date": inf.get("date"),
        "headline_multiplier": inf.get("headline_multiplier"),
        "ci_95_low": inf.get("ci_95_low"),
        "ci_95_high": inf.get("ci_95_high"),
        "n_resamples": inf.get("n_resamples"),
        "cliffs_delta": inf.get("cliffs_delta"),
        "effect_magnitude": inf.get("effect_magnitude"),
        "confidence_verdict": inf.get("confidence_verdict"),
        "has_period_comparison": bool(pc.get("has_comparison", False)),
        "period_label": pc.get("period_label"),
        "period_confidence_verdict": pc.get("confidence_verdict"),
        "quality_radar_status": radar.get("overall_status"),
        "quality_radar_alerts_count": int(radar.get("alerts_count", 0)),
        "corporate_kpi_status": corp.get("overall_status"),
        "sustainability_status": (pers.get("sustainability_gauge") or {}).get("status"),
        "crew_pulse_envelope": pulse.get("envelope", ""),
    }

    if social_copy_out is not None:
        summary["social_copy_out"] = _safe_summary_path(social_copy_out, strip_home=strip_home, basename_only=basename_only)
    if csv_out is not None:
        summary["csv_out"] = _safe_summary_path(csv_out, strip_home=strip_home, basename_only=basename_only)
    if journal_out is not None:
        summary["journal_out"] = _safe_summary_path(journal_out, strip_home=strip_home, basename_only=basename_only)

    dora = story.get("dora_metrics")
    if isinstance(dora, dict) and isinstance(dora.get("portfolio"), dict):
        dp = dora["portfolio"]
        pr_m = dp.get("pr_metrics") or {}
        lt_b = pr_m.get("lead_time_for_changes_hours") or {}
        dep_b = dp.get("deployment_frequency") or {}
        cfr_b = dp.get("change_failure_rate") or {}
        ci_b = dp.get("ci_reliability") or {}
        summary["dora"] = {
            "status": dora.get("status"),
            "mode": dora.get("mode"),
            "public_share_safe": bool(dora.get("public_share_safe", False)),
            "repos_total": int(dp.get("repos_total", 0)),
            "repos_analyzed": int(dp.get("repos_analyzed", 0)),
            "pr_review_med_h": (pr_m.get("review_turnaround_hours") or {}).get("median"),
            "lead_time_med_h": lt_b.get("median"),
            "lead_time_band": lt_b.get("dora_band"),
            "deployments_per_active_week": dep_b.get("deployments_per_active_week"),
            "deploy_band": dep_b.get("dora_band"),
            "cfr_pct": cfr_b.get("cfr_pct"),
            "cfr_band": cfr_b.get("dora_band"),
            "ci_flake_pct": ci_b.get("flake_rate_pct"),
            "ci_rerun_pct": ci_b.get("rerun_rate_pct"),
            "source_dora_sha256": (dora.get("verification") or {}).get("source_dora_sha256", ""),
        }

    vibes_c = story.get("vibes_correlation")
    if isinstance(vibes_c, dict):
        vp = vibes_c.get("portfolio") or {}
        vsp = vp.get("ai_vs_human_split") or {}
        vrw14 = (vp.get("rework_churn") or {}).get("14d") or {}
        summary["vibes"] = {
            "status": vibes_c.get("status", "not_present"),
            "repos_with_vibes": int(vp.get("repos_with_vibes", 0)),
            "vibes_attested_commits": int(vsp.get("vibes_attested_commits", 0)),
            "human_only_commits": int(vsp.get("human_only_commits", 0)),
            "rework_14d_vibes_pct": (vrw14.get("vibes_attested") or {}).get("rework_rate_pct"),
            "rework_14d_human_pct": (vrw14.get("human_only") or {}).get("rework_rate_pct"),
            "rework_14d_delta_pct": vrw14.get("delta_rework_pct"),
        }

    bfh = story.get("bus_factor_and_hotspots")
    if isinstance(bfh, dict):
        bf_i = bfh.get("bus_factor") or {}
        hs_i = bfh.get("hotspots") or {}
        summary["bus_factor"] = {
            "status": bfh.get("status", "solo_mode_na"),
            "author_mode": bfh.get("author_mode", "solo"),
            "silo_subsystems_count": int(bf_i.get("silo_subsystems_count", 0)),
            "knowledge_silo_pct": bf_i.get("knowledge_silo_pct"),
            "burning_files_count": int(hs_i.get("burning_files_count", 0)),
        }

    if include_tables:
        scorecard = corp.get("scorecard_rows") or []
        if scorecard:
            summary["scorecard"] = [
                {
                    "id": r.get("id"),
                    "kpi": r.get("kpi"),
                    "current": r.get("current"),
                    "prior": r.get("prior"),
                    "delta": r.get("delta"),
                    "status": r.get("status"),
                    "unit": r.get("unit", ""),
                }
                for r in scorecard
            ]
        radar_sigs = radar.get("signals") or {}
        if isinstance(radar_sigs, dict) and radar_sigs:
            summary["quality_signals"] = [
                {
                    "signal": k,
                    "status": (v or {}).get("status"),
                    "summary": (v or {}).get("summary", ""),
                }
                for k, v in radar_sigs.items()
                if isinstance(v, dict)
            ]
        risk_reg = corp.get("risk_and_debt_register") or []
        if risk_reg:
            summary["risk_register"] = [
                {
                    "severity": r.get("severity"),
                    "category": r.get("category"),
                    "target": r.get("target"),
                    "finding": r.get("finding"),
                }
                for r in risk_reg
            ]
        top_repos = story.get("top_repos") or []
        if top_repos:
            summary["top_repos"] = [
                {
                    "display_name": r.get("display_name"),
                    "visibility": r.get("visibility"),
                    "commits": int(r.get("commits", 0)),
                    "prog_ins": int(r.get("prog_ins", 0)),
                    "ai_commits": int(r.get("ai_co_authored", 0)),
                    "test_commits": int(r.get("test_commits", 0)),
                }
                for r in top_repos
            ]

    if not cap_json:
        return summary

    def _byte_len(obj: dict[str, Any]) -> int:
        # Reserve 1 byte for trailing newline when printed to stdout
        return len(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) + 1

    if _byte_len(summary) > cap:
        summary["crew_pulse_envelope"] = str(summary.get("crew_pulse_envelope") or "")[:240]
    if _byte_len(summary) > cap:
        for drop_key in ("social_copy_out", "csv_out", "journal_out", "crew_pulse_envelope", "out", "bus_factor", "vibes"):
            summary.pop(drop_key, None)
            if _byte_len(summary) <= cap:
                break
    if _byte_len(summary) > cap and isinstance(summary.get("dora"), dict):
        summary["dora"].pop("source_dora_sha256", None)
    if _byte_len(summary) > cap:
        summary.pop("dora", None)
    if _byte_len(summary) > cap:
        raise RuntimeError(f"Compact summary JSON exceeded {cap}-byte budget ({_byte_len(summary)} bytes)")
    return summary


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
        f"- **Generated With:** {meta['branding_label']} ({meta.get('crew_url') or CREW_URL}"
        + (f" · {meta['maestro_url']}" if meta.get("maestro_url") else "")
        + ")",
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
        inf_j = story["inflection"]
        lines.append(
            f"- **Inflection Trajectory:** {inf_j['headline_multiplier']:.1f}× over your 1.0× self-baseline "
            f"({inf_j['pre_window']['commits_per_active_day']:.1f} -> {inf_j['post_window']['commits_per_active_day']:.1f} commits/active-day)."
        )
    else:
        lines.append(
            f"- **Baseline Cadence:** {story['baseline']['rate_commits_per_active_day']:.1f} commits/active-day established cleanly."
        )

    inf_stat = story.get("inflection") or {}
    stat_src = pc if (pc.get("has_comparison") and pc.get("ci_95_low") is not None) else inf_stat
    if stat_src.get("ci_95_low") is not None and stat_src.get("ci_95_high") is not None:
        ci_n = int(stat_src.get("n_resamples") or BOOTSTRAP_N_RESAMPLES)
        cd_val = stat_src.get("cliffs_delta")
        cd_str = f"{float(cd_val):+.4f} ({stat_src.get('effect_magnitude') or 'negligible'})" if cd_val is not None else "N/A"
        lines.append(
            f"- **Statistical Confidence:** Bootstrap 95% CI `[{float(stat_src['ci_95_low']):.2f}×, {float(stat_src['ci_95_high']):.2f}×]` "
            f"({ci_n} resamples) · Cliff's Delta `{cd_str}` · Verdict `{stat_src.get('confidence_verdict') or 'inconclusive_variance'}`."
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
    ])

    v_sum = pr.get("vibes_summary")
    if isinstance(v_sum, dict) and v_sum.get("status") == "correlated":
        lines.extend([
            "## AI vs. Human Craft & Rework (VIBES)",
            "",
            f"- **VIBES-Attested Commits:** {v_sum['vibes_attested_commits']} ({v_sum['vibes_attested_commit_pct']:.1f}%) vs. {v_sum['human_only_commits']} human-only commits ({fmt_int(v_sum['vibes_attested_unique_lines'])} attested unique lines).",
        ])
        if v_sum.get("rework_14d_vibes_pct") is not None or v_sum.get("rework_14d_human_pct") is not None:
            v14 = f"{v_sum['rework_14d_vibes_pct']:.1f}%" if v_sum.get("rework_14d_vibes_pct") is not None else "N/A"
            h14 = f"{v_sum['rework_14d_human_pct']:.1f}%" if v_sum.get("rework_14d_human_pct") is not None else "N/A"
            d14 = f" ({v_sum['rework_14d_delta_pp']:+.1f} pp)" if v_sum.get("rework_14d_delta_pp") is not None else ""
            lines.append(f"- **14-Day Rework / Churn:** VIBES-attested {v14} vs. human baseline {h14}{d14}.")
        if v_sum.get("vibes_test_co_commit_pct") is not None or v_sum.get("human_test_co_commit_pct") is not None:
            vt = f"{v_sum['vibes_test_co_commit_pct']:.1f}%" if v_sum.get("vibes_test_co_commit_pct") is not None else "N/A"
            ht = f"{v_sum['human_test_co_commit_pct']:.1f}%" if v_sum.get("human_test_co_commit_pct") is not None else "N/A"
            lines.append(f"- **Test Co-Commit Rate:** VIBES-attested {vt} vs. human baseline {ht}.")
        if v_sum.get("primary_tool") or v_sum.get("primary_model"):
            lines.append(f"- **Primary Tool / Model:** `{v_sum.get('primary_tool') or 'unknown'}` · `{v_sum.get('primary_model') or 'unknown'}`.")
        lines.append("")

    dora_j = story.get("dora_metrics")
    if isinstance(dora_j, dict) and isinstance(dora_j.get("portfolio"), dict):
        dp = dora_j["portfolio"]
        pr_m = dp.get("pr_metrics") or {}
        lt_b = pr_m.get("lead_time_for_changes_hours") or {}
        rt_b = pr_m.get("review_turnaround_hours") or {}
        dep_b = dp.get("deployment_frequency") or {}
        cfr_b = dp.get("change_failure_rate") or {}
        ci_b = dp.get("ci_reliability") or {}
        lt_s = f"{float(lt_b['median']):.2f}h" if lt_b.get("median") is not None else "N/A"
        rt_s = f"{float(rt_b['median']):.2f}h" if rt_b.get("median") is not None else "N/A"
        dep_s = f"{float(dep_b['deployments_per_active_week']):.2f}/wk" if dep_b.get("deployments_per_active_week") is not None else "N/A"
        cfr_s = f"{float(cfr_b['cfr_pct']):.2f}%" if cfr_b.get("cfr_pct") is not None else "N/A"
        flk_s = f"{float(ci_b['flake_rate_pct']):.2f}%" if ci_b.get("flake_rate_pct") is not None else "N/A"
        lines.extend([
            "## DORA Delivery & CI Reliability",
            "",
            f"- **PR Review Turnaround / Lead Time:** {rt_s} review median · {lt_s} lead time (`{lt_b.get('dora_band') or 'insufficient_data'}`).",
            f"- **Deployment Frequency / CFR:** {dep_s} (`{dep_b.get('dora_band') or 'insufficient_data'}`) · Change Failure Rate {cfr_s} (`{cfr_b.get('dora_band') or 'insufficient_data'}`).",
            f"- **CI Reliability:** {flk_s} flaky SHAs across {int(ci_b.get('total_runs') or 0)} run(s).",
            "",
        ])

    bf_j = story.get("bus_factor_and_hotspots")
    if isinstance(bf_j, dict):
        bf_in = bf_j.get("bus_factor") or {}
        hs_in = bf_j.get("hotspots") or {}
        lines.extend([
            "## Bus Factor & Churn × Complexity Hotspots",
            "",
        ])
        if bf_in.get("status") == "analyzed":
            silo_cnt = int(bf_in.get("silo_subsystems_count") or 0)
            silo_pct = bf_in.get("knowledge_silo_pct")
            silo_pct_s = f"{float(silo_pct):.1f}%" if silo_pct is not None else "N/A"
            lines.append(
                f"- **Team Bus Factor:** min bus factor `{bf_in.get('min_bus_factor')}` · "
                f"{silo_cnt} single-contributor silo subsystem(s) ({silo_pct_s} of active subsystems)."
            )
        else:
            lines.append(
                f"- **Bus Factor Mode:** `{bf_in.get('status') or bf_j.get('status') or 'solo_mode_na'}` "
                f"(solo mode — team knowledge silos are not fabricated for a single-author audit)."
            )
        burn_cnt = int(hs_in.get("burning_files_count") or 0)
        lines.append(f"- **Churn × Complexity Burning Files:** {burn_cnt} burning file(s) flagged.")
        for hs_item in (hs_in.get("top_files") or [])[:3]:
            lines.append(
                f"  - `{hs_item.get('repo_display', 'Repository')}: {hs_item.get('file', 'Hotspot')}` — "
                f"score {float(hs_item.get('hotspot_score') or 0.0):.1f}/100 "
                f"({int(hs_item.get('touch_commits') or 0)} touches, {int(hs_item.get('prod_lines') or 0)} prod LOC)."
            )
        lines.append("")

    lines.extend([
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


def render_social_copy_markdown(story: dict[str, Any]) -> str:
    """Render 100% public-safe companion LinkedIn post draft tailored to social, corporate, or personal style."""
    meta = story["meta"]
    style = str(meta.get("style") or "social")
    window_label = str(meta.get("window_label") or "All-Time")
    nat_window = _natural_window_phrase(window_label)
    social = story["social_story"]
    cards_by_id = {c["id"]: c for c in social.get("cards", [])}
    l1 = story["layers"]["raw_all_repos"]
    l2 = story["layers"]["deduped_all_commits"]
    l3 = story["layers"]["solo_and_agent_deduped"]
    l4 = story["layers"]["solo_ownership_split"]
    live = l4["owned_live_codebase_snapshot"]
    pc = story["period_comparison"]
    inf = story["inflection"]
    conc = story["concurrency"]
    streak = story["half_life"]["longest_streak"]
    privacy_policy = meta.get("privacy_policy") or {}

    cards_list = social.get("cards") or []
    c1 = cards_list[0] if len(cards_list) > 0 else {}
    c2 = cards_list[1] if len(cards_list) > 1 else {}
    c3 = cards_list[2] if len(cards_list) > 2 else {}
    c4 = cards_list[3] if len(cards_list) > 3 else {}
    c5 = cards_list[4] if len(cards_list) > 4 else {}
    c6 = cards_list[5] if len(cards_list) > 5 else {}
    c7 = cards_list[6] if len(cards_list) > 6 else {}

    v1 = c1.get("visual") or {}
    proof_card = next((c for c in cards_list if (c.get("visual") or {}).get("type") == "proof_grid_2x2"), c3)
    v_proof_items = {item["title"]: item for item in (proof_card.get("visual") or {}).get("items", [])}
    v6 = c6.get("visual") or {}

    tests_item = v_proof_items.get("Automated Tests", {})
    diffs_item = v_proof_items.get("Tighter Diffs", {})
    rollbacks_item = v_proof_items.get("Rollbacks", {})
    slices_item = v_proof_items.get("Vertical Slices") or v_proof_items.get("Vertical Slices & Docs", {})

    pace_stat = str(c1.get("stat") or "1.0×")
    before_pace = str(v1.get("before_value") or "")
    after_pace = str(v1.get("after_value") or "")
    has_comp = bool(pc.get("has_comparison"))
    is_baseline = inf.get("status") == "baseline_only"
    use_subsystems = conc.get("primary_mode") == "subsystems"

    # Attribution line (strictly proof-backed)
    branding_label = str(meta.get("branding_label") or "")
    crew_url = meta.get("crew_url") or CREW_URL
    maestro_url = meta.get("maestro_url")
    attribution_line = ""
    if branding_label:
        url_parts = [u for u in (crew_url, maestro_url) if u]
        attribution_line = f"{branding_label} ({' · '.join(url_parts)})" if url_parts else branding_label

    lang_parts = [f"{seg['language']} ({seg['share_pct']:.0f}%)" for seg in (v6.get("segments") or [])[:3]]
    if not lang_parts:
        lang_parts = [f"{row['language']}" for row in (story.get("top_languages") or [])[:3]]
    lang_summary = ", ".join(lang_parts) if lang_parts else "Production code"
    typed_pct = float(v6.get("typed_share_pct") or (story.get("personal_retro") or {}).get("craft_growth", {}).get("typed_share_pct") or 0.0)

    if style == "personal":
        pr = story.get("personal_retro") or {}
        archetype = str(pr.get("archetype") or "Steady Craft Builder")
        focus_lbl = str(v1.get("focus_window_label") or c1.get("stat") or "")
        focus_share = float(v1.get("focus_window_share_pct") or 0.0)
        v2 = c2.get("visual") or {}
        v3 = c3.get("visual") or {}
        v4 = c4.get("visual") or {}
        v6_areas = (c6.get("visual") or {}).get("areas") or []
        segs2 = v2.get("segments") or []
        deep_pct = float(segs2[0]["pct"]) if len(segs2) > 0 else 0.0
        juggle_pct = float(segs2[2]["pct"]) if len(segs2) > 2 else 0.0
        dna_badge = str(v3.get("dna_badge") or "compact atomic changes")
        wins_list = v4.get("wins") or []
        busiest_val = str(wins_list[0]["value"]) if len(wins_list) > 0 else f"{fmt_int(l3['commits'])} updates"
        clean_val = str(wins_list[3]["value"]) if len(wins_list) > 3 else "99.9%"
        top_blind_spot = v6_areas[0] if v6_areas else {"title": "Protect sustainable pacing", "metric": ""}
        second_blind_spot = v6_areas[1] if len(v6_areas) > 1 else {"title": "Expand vertical slices", "metric": ""}
        third_blind_spot = v6_areas[2] if len(v6_areas) > 2 else {"title": "Keep modules lean", "metric": ""}
        pruned_lines = int(l3.get("programming_code_deletions") or 0)

        hook_1 = (
            f"I audited my own {nat_window} git history to see my real habits — not the ones I assume I have. "
            f"Turns out {focus_share:.0f}% of my best work lands between {focus_lbl}, and {juggle_pct:.0f}% of days I'm juggling 5+ tracks."
        )
        hook_2 = (
            f"Personal craft reflection from {nat_window}: {clean_val} clean-landing reliability, {busiest_val} on my peak day, "
            f"a {streak['days']}-day streak — plus 3 honest blind spots I'm fixing next."
        )
        hook_3 = (
            f"The best part of measuring your own engineering habits isn't vanity stats. "
            f"It's seeing {deep_pct:.0f}% deep-focus days vs. {juggle_pct:.0f}% high-switch days and knowing exactly what to adjust next."
        )

        lines: list[str] = [
            f"# LinkedIn Post Draft (Personal Craft & Habits Edition) — {window_label}",
            "",
            "> **Attachment:** Upload `exports/linkedin-slideshow.pdf` (7-slide `1080×1350` personal habits, wins & self-coaching carousel) as a LinkedIn Document post.",
            "> **Privacy Check:** 100% public-safe — zero private repository names, zero local paths, zero SHA-256 hashes in the main post.",
            "",
            "---",
            "",
            "## Hook Options (Pick One)",
            "",
            "### Option 1 — How I Actually Work",
            f"> {hook_1}",
            "",
            "### Option 2 — Personal Wins + Honest Blind Spots",
            f"> {hook_2}",
            "",
            "### Option 3 — Focus vs. Fragmentation",
            f"> {hook_3}",
            "",
            "---",
            "",
            "## Main Post Body (Scannable Personal Reflection)",
            "",
            f"I ran a personal audit on my {nat_window} git history ({archetype}) to look honestly at three things: my daily habits, my biggest wins, and where I need to improve.",
            "",
            "What the data showed me:",
            "",
            f"- **When I Flow:** {focus_share:.0f}% of my work lands between {focus_lbl} across {fmt_int(l3['active_days'])} active days.",
            f"- **Focus vs. Context-Switching:** {deep_pct:.0f}% deep-focus days (1–2 tracks) vs. {juggle_pct:.0f}% high-switch days (5+ tracks), with {float(l3.get('doc_touching_pct') or 0.0):.0f}% documented updates and {dna_badge}.",
            f"- **Biggest Personal Wins:** {busiest_val} on my peak day, a {streak['days']}-day streak, −{fmt_compact(pruned_lines)} lines pruned, and {clean_val} clean landings.",
            f"- **Craft Growth ({social.get('basis_label', window_label)}):** Automated tests {tests_item.get('before') + ' → ' if tests_item.get('before') else ''}{tests_item.get('after', '0%')} ({tests_item.get('delta_badge', 'Baseline')}), median change {diffs_item.get('before') + ' → ' if diffs_item.get('before') else ''}{diffs_item.get('after', '0 lines')} ({diffs_item.get('delta_badge', 'Baseline')}).",
            f"- **3 Blind Spots I'm Fixing Next:** (1) {top_blind_spot['title']} ({top_blind_spot['metric']}); (2) {second_blind_spot['title']} ({second_blind_spot['metric']}); (3) {third_blind_spot['title']} ({third_blind_spot['metric']}).",
            "",
            f"**Next-Period Playbook:** {(c7.get('visual') or {}).get('takeaway', 'Celebrate real craft wins, then fix the top blind spot so momentum compounds sustainably.')}",
            "",
            "Swipe through the 7-slide personal breakdown below for my 24-hour flow rhythm, focus vs. context-switching split, commit sizing DNA, personal records, and 3-item coaching queue. Methodology and verification stamps are in the first comment.",
        ]
    elif style == "corporate":
        roi = (story.get("corporate_kpi") or {}).get("tool_roi_summary") or {}
        roi_lbl = "Guardrails Preserved" if roi.get("quality_preserved", True) else "Guardrail Review Prioritized"
        v2_metrics = (c2.get("visual") or {}).get("metrics") or []
        cadence_val = str(v2_metrics[0]["value"]) if len(v2_metrics) > 0 else pace_stat
        ip_ret_val = str(v2_metrics[1]["value"]) if len(v2_metrics) > 1 else "100%"
        owned_val = str(v2_metrics[2]["value"]) if len(v2_metrics) > 2 else f"{fmt_int(l4['solo_in_owned_repos']['commits'])} owned"
        clean_val = str(v2_metrics[3]["value"]) if len(v2_metrics) > 3 else "99.9%"
        v3_rows = (c3.get("visual") or {}).get("rows") or []
        kpi_tests = next((r for r in v3_rows if "Test" in r.get("kpi", "")), {})
        kpi_med = next((r for r in v3_rows if "Review" in r.get("kpi", "") or "Change" in r.get("kpi", "")), {})
        kpi_rev = next((r for r in v3_rows if "Rollback" in r.get("kpi", "")), {})
        v4_cards = (c4.get("visual") or {}).get("proof_cards") or []
        tool_mix_str = str(v4_cards[0]["value"]) if len(v4_cards) > 0 else f"{l3.get('co_authored_by_ai_pct', 0.0):.0f}% AI-assisted"
        ci_stat = str(c6.get("stat") or "")

        hook_1 = (
            f"Boards don't want AI seat counts — they want audited velocity and durable software value. "
            f"In {nat_window}: {pace_stat} delivery pace ({before_pace} → {after_pace}), {ip_ret_val} surviving IP retention, and {clean_val} clean landings."
            if (has_comp or not is_baseline)
            else f"Replacing engineering guesswork with audited value telemetry: {fmt_int(l3['commits'])} verified updates, "
            f"{ip_ret_val} IP retention, and {clean_val} clean-landing reliability."
        )
        hook_2 = (
            f"Can an engineering org expand velocity {pace_stat} while preserving governance and IP durability? "
            f"Our {nat_window} QBR brief: {cadence_val} cadence proxy, {kpi_tests.get('current', '0%')} test coverage ({kpi_tests.get('delta', 'steady')}), and {ci_stat}."
        )
        hook_3 = (
            f"Measuring AI tool ROI from shipped production code instead of license seats: "
            f"{c4.get('stat', pace_stat)} across {tool_mix_str}, with {kpi_med.get('current', '0 lines')} median reviews and {clean_val} clean landings."
        )
        conc_bullet = (
            f"- **Parallel Architecture Bandwidth:** Up to {fmt_int(conc['peak_active_subsystems_week'])} subsystems/week advancing simultaneously."
            if use_subsystems
            else f"- **Portfolio Delivery Bandwidth:** {fmt_int(l3['active_repos_count'])} active products across {fmt_int(conc['total_active_subsystems'])} subsystems (peaking at {fmt_int(conc['peak_active_repos_month'])} products/month)."
        )
        lines = [
            f"# LinkedIn Post Draft (Corporate Velocity & Value QBR Edition) — {window_label}",
            "",
            "> **Attachment:** Upload `exports/linkedin-slideshow.pdf` (7-slide `1080×1350` light-editorial executive velocity & value carousel) as a LinkedIn Document post.",
            "> **Privacy Check:** 100% public-safe — strict fail-closed redaction, zero private repository names, zero SHA-256 hashes in the main post.",
            "",
            "---",
            "",
            "## Hook Options (Pick One)",
            "",
            "### Option 1 — Audited Velocity & IP Value",
            f"> {hook_1}",
            "",
            "### Option 2 — Boardroom Capacity & Governance",
            f"> {hook_2}",
            "",
            "### Option 3 — Empirical Toolchain ROI",
            f"> {hook_3}",
            "",
            "---",
            "",
            "## Main Post Body (Scannable Boardroom Brief)",
            "",
            f"We audited our {nat_window} engineering delivery directly from verified git history (duplicates and third-party vendor code removed) to connect velocity directly to durable software value and governance.",
            "",
            f"Boardroom value & velocity brief ({social.get('basis_label', window_label)}):",
            "",
            f"- **Velocity Expansion ({pace_stat}):** {before_pace} → {after_pace} updates/active day across {fmt_int(l3['commits'])} verified updates ({fmt_compact(l3['programming_code_insertions'])} production lines added)."
            if (has_comp or not is_baseline)
            else f"- **Velocity Baseline:** {after_pace} updates/active day across {fmt_int(l3['commits'])} verified updates.",
            f"- **Delivery Value & Capacity Economics:** {ip_ret_val} surviving IP retention ({fmt_compact(live['programming_code_lines'])} live lines), {owned_val} product updates, {clean_val} clean landings, and {cadence_val} cadence benchmark (vs. 10–20 IC updates/wk proxy, not headcount).",
            f"- **Period KPI Scorecard:** Automated tests {kpi_tests.get('current', '0%')} ({kpi_tests.get('delta', 'Baseline')}), median review size {kpi_med.get('current', '0 lines')} ({kpi_med.get('delta', 'Baseline')}), rollbacks {kpi_rev.get('current', '0.00%')} ({kpi_rev.get('delta', 'Baseline')}).",
            f"- **Empirical Toolchain ROI ({roi_lbl}):** {c4.get('stat', pace_stat)} across {tool_mix_str} ({l3.get('co_authored_by_ai_pct', 0.0):.1f}% explicitly attested AI-assisted updates).",
            conc_bullet,
            f"- **Risk, CI & Governance Posture:** {ci_stat} across owned repositories, {typed_pct:.0f}% statically typed production code ({lang_summary}), with modularization and subprocess safety tracked continuously.",
            "",
            f"**Takeaway:** {(c7.get('visual') or {}).get('takeaway', 'Decision-grade telemetry links velocity directly to durable IP retention, empirical toolchain ROI, and auditable risk governance.')}",
            "",
            "Swipe through the 7-slide corporate brief below for velocity trends, value economics, the 5-row KPI table, empirical toolchain ROI, and redacted governance posture. Full reconciliation receipts are in the first comment.",
        ]
    else:
        v4_wins = (c4.get("visual") or {}).get("wins") or []
        peak_day_val = str(v4_wins[0]["value"]) if len(v4_wins) > 0 else f"{fmt_int(l3['commits'])} updates"
        v5_cards = (c5.get("visual") or {}).get("proof_cards") or []
        rhythm_val = str(v5_cards[0]["value"]) if len(v5_cards) > 0 else ""
        fork_commits = int((l4.get("solo_in_upstream_oss_forks") or {}).get("commits") or 0)
        clean_pct = round(max(0.0, 100.0 - float(l3.get("revert_rate_pct") or 0.0)), 2)

        # 3 Hook Options (celebrating achievements: combining personal milestones + velocity scale — zero AI-slop clichés)
        if has_comp or not is_baseline:
            hook_1 = (
                f"Sharing our {nat_window} engineering year-in-review: {pace_stat} faster delivery ({before_pace} → {after_pace}), "
                f"{clean_pct:.2f}% clean-landing reliability, a {streak['days']}-day streak, and {peak_day_val} on our peak day."
            )
            hook_2 = (
                f"What happens when personal deep-work rhythm ({rhythm_val}) meets structured workflow orchestration? "
                f"{fmt_int(l3['commits'])} verified milestones shipped, tests up to {tests_item.get('after', '0%')} ({tests_item.get('delta_badge', 'steady')}), "
                f"and diffs tightened to {diffs_item.get('after', '0 lines')}."
            )
            hook_3 = (
                f"Proud of how both speed and craft compounded in {nat_window}: "
                f"{fmt_compact(live['programming_code_lines'])} surviving live production lines, {tests_item.get('after', '0%')} automated tests, "
                f"and {rollbacks_item.get('after', '0.00%')} rollbacks across {fmt_int(l3['active_repos_count'])} active products."
            )
        else:
            hook_1 = (
                f"Celebrating our verified {window_label} milestones: "
                f"{fmt_int(l3['commits'])} software updates across {l3['active_days']} active day(s) at {clean_pct:.2f}% clean-landing reliability."
            )
            hook_2 = (
                f"{window_label} builder snapshot: {after_pace} shipping pace, "
                f"{tests_item.get('after', '0%')} automated tests, and a {streak['days']}-day shipping streak."
            )
            hook_3 = (
                f"Building with verifiable craft first: {tests_item.get('after', '0%')} automated tests, "
                f"{diffs_item.get('after', '0 lines')} median change size, and {fmt_compact(live['programming_code_lines'])} surviving live lines."
            )

        if use_subsystems:
            conc_bullet = (
                f"- **Standout Milestones:** {peak_day_val} peak single day, {streak['days']}-day streak, and up to "
                f"{fmt_int(conc['peak_active_subsystems_week'])} code subsystems advancing per week."
            )
        else:
            conc_bullet = (
                f"- **Standout Milestones:** {peak_day_val} peak single day, {streak['days']}-day streak, and "
                f"{fmt_int(conc['peak_active_repos_month'])} parallel products/month across {fmt_int(conc['total_active_subsystems'])} subsystems."
            )

        oss_note = f" + {fmt_int(fork_commits)} upstream open-source updates" if fork_commits > 0 else ""

        lines = [
            f"# LinkedIn Post Draft (Social Achievements Edition) — {window_label}",
            "",
            "> **Attachment:** Upload `exports/linkedin-slideshow.pdf` (7-slide `1080×1350` milestone & growth celebration carousel) as a LinkedIn Document post.",
            "> **Privacy Check:** 100% public-safe — zero private repository names, zero local paths, zero SHA-256 hashes in the main post.",
            "",
            "---",
            "",
            "## Hook Options (Pick One)",
            "",
            "### Option 1 — Headline Milestones Celebration",
            f"> {hook_1}",
            "",
            "### Option 2 — Personal Rhythm × Orchestration",
            f"> {hook_2}",
            "",
            "### Option 3 — Speed + Craft Legacy",
            f"> {hook_3}",
            "",
            "---",
            "",
            "## Main Post Body (Scannable Achievements Story)",
            "",
            f"We audited our full {nat_window} engineering history directly from verified git telemetry (duplicates and third-party vendor code removed) to celebrate the milestones that actually moved the needle.",
            "",
            f"Highlights worth sharing ({social.get('basis_label', window_label)}):",
            "",
            f"- **Breakthrough Pace ({pace_stat}):** {before_pace} → {after_pace} updates/active day across {fmt_int(l3['commits'])} verified milestones ({fmt_compact(l3['programming_code_insertions'])} lines of production code added)."
            if (has_comp or not is_baseline)
            else f"- **Verified Pace:** {after_pace} updates/active day across {fmt_int(l3['commits'])} verified milestones.",
            f"- **Craft Wins at Scale:** Automated tests {tests_item.get('before') + ' → ' if tests_item.get('before') else ''}{tests_item.get('after', '0%')} ({tests_item.get('delta_badge', 'Baseline')}), median diffs {diffs_item.get('after', '0 lines')} ({diffs_item.get('delta_badge', 'Baseline')}), and {clean_pct:.2f}% clean landings ({rollbacks_item.get('after', '0.00%')} rollbacks).",
            conc_bullet,
            f"- **Orchestration × Builder Rhythm:** {c5.get('stat', pace_stat)} acceleration aligned with a {rhythm_val or 'focused'} peak flow window and {l3.get('co_authored_by_ai_pct', 0.0):.1f}% explicitly attested AI-assisted collaboration.",
            f"- **Codebase Legacy:** {fmt_compact(live['programming_code_lines'])} surviving live lines ({typed_pct:.0f}% statically typed — {lang_summary}){oss_note}.",
            "",
            f"**Takeaway:** {(c7.get('visual') or {}).get('takeaway', 'When personal work rhythm meets disciplined workflow orchestration, velocity compounds and craft gets sharper together.')}",
            "",
            "Swipe through the 7-slide milestone deck below for the monthly curve, growth leap, craft wins, personal records wall, orchestration × rhythm synthesis, and codebase legacy. Full 4-layer reconciliation and cryptographic receipts are in the first comment.",
        ]

    if attribution_line:
        lines.extend(["", f"*{attribution_line}*"])

    # Optional Statistical Confidence, DORA, VIBES, and Bus-Factor receipts for First Comment A (100% public-safe)
    fc_extra: list[str] = []
    fc_stat = pc if (pc.get("has_comparison") and pc.get("ci_95_low") is not None) else inf
    if fc_stat.get("ci_95_low") is not None and fc_stat.get("ci_95_high") is not None:
        fc_cd = fc_stat.get("cliffs_delta")
        fc_cd_s = f"{float(fc_cd):+.4f} ({fc_stat.get('effect_magnitude') or 'negligible'})" if fc_cd is not None else "N/A"
        fc_extra.append(
            f"- **Statistical Confidence (Bootstrap 95% CI & Cliff's Delta):** "
            f"`[{float(fc_stat['ci_95_low']):.2f}×, {float(fc_stat['ci_95_high']):.2f}×]` "
            f"({int(fc_stat.get('n_resamples') or BOOTSTRAP_N_RESAMPLES)} resamples) · "
            f"Cliff's Delta `{fc_cd_s}` · Verdict `{fc_stat.get('confidence_verdict') or 'inconclusive_variance'}`."
        )
    elif fc_stat.get("confidence_verdict"):
        fc_extra.append(
            f"- **Statistical Confidence:** Verdict `{fc_stat.get('confidence_verdict')}` (baseline / insufficient paired variance)."
        )

    fc_dora = story.get("dora_metrics")
    if isinstance(fc_dora, dict) and isinstance(fc_dora.get("portfolio"), dict):
        dp = fc_dora["portfolio"]
        pr_m = dp.get("pr_metrics") or {}
        lt_b = pr_m.get("lead_time_for_changes_hours") or {}
        dep_b = dp.get("deployment_frequency") or {}
        cfr_b = dp.get("change_failure_rate") or {}
        ci_b = dp.get("ci_reliability") or {}
        lt_s = f"{float(lt_b['median']):.2f}h" if lt_b.get("median") is not None else "N/A"
        dep_s = f"{float(dep_b['deployments_per_active_week']):.2f}/wk" if dep_b.get("deployments_per_active_week") is not None else "N/A"
        cfr_s = f"{float(cfr_b['cfr_pct']):.2f}%" if cfr_b.get("cfr_pct") is not None else "N/A"
        flk_s = f"{float(ci_b['flake_rate_pct']):.2f}%" if ci_b.get("flake_rate_pct") is not None else "N/A"
        fc_extra.append(
            f"- **DORA Delivery & CI Reliability:** Lead time {lt_s} (`{lt_b.get('dora_band') or 'insufficient_data'}`), "
            f"deploys {dep_s} (`{dep_b.get('dora_band') or 'insufficient_data'}`), "
            f"CFR {cfr_s} (`{cfr_b.get('dora_band') or 'insufficient_data'}`), CI flake {flk_s}."
        )

    fc_vibes = story.get("vibes_correlation")
    if isinstance(fc_vibes, dict) and fc_vibes.get("status") == "correlated":
        vp = fc_vibes.get("portfolio") or {}
        vsp = vp.get("ai_vs_human_split") or {}
        vrw14 = (vp.get("rework_churn") or {}).get("14d") or {}
        v14_p = (vrw14.get("vibes_attested") or {}).get("rework_rate_pct")
        h14_p = (vrw14.get("human_only") or {}).get("rework_rate_pct")
        d14_p = vrw14.get("delta_rework_pct")
        rw_s = (
            f"14d rework VIBES {float(v14_p):.1f}% vs human {float(h14_p):.1f}% ({float(d14_p):+.1f} pp)"
            if (v14_p is not None and h14_p is not None and d14_p is not None)
            else "14d rework baseline recorded"
        )
        fc_extra.append(
            f"- **VIBES Provenance & Rework:** {int(vsp.get('vibes_attested_commits') or 0)} attested commits "
            f"({float(vsp.get('vibes_attested_commit_pct') or 0.0):.1f}%) · {rw_s}."
        )

    fc_bf = story.get("bus_factor_and_hotspots")
    if isinstance(fc_bf, dict):
        bf_in = fc_bf.get("bus_factor") or {}
        hs_in = fc_bf.get("hotspots") or {}
        if bf_in.get("status") == "analyzed":
            fc_extra.append(
                f"- **Bus Factor & Hotspots:** min bus factor `{bf_in.get('min_bus_factor')}`, "
                f"{int(bf_in.get('silo_subsystems_count') or 0)} knowledge-silo subsystem(s), "
                f"{int(hs_in.get('burning_files_count') or 0)} burning churn × complexity hotspot(s)."
            )
        else:
            fc_extra.append(
                f"- **Bus Factor & Hotspots:** `{bf_in.get('status') or fc_bf.get('status') or 'solo_mode_na'}` · "
                f"{int(hs_in.get('burning_files_count') or 0)} burning churn × complexity hotspot(s)."
            )

    fc_sha_extra: list[str] = []
    if isinstance(fc_dora, dict) and (fc_dora.get("verification") or {}).get("source_dora_sha256"):
        fc_sha_extra.append(f"  - `dora_sha256`: `{(fc_dora.get('verification') or {}).get('source_dora_sha256')}`")
    if isinstance(fc_vibes, dict):
        fc_v_sha = (fc_vibes.get("verification") or {}).get("source_vibes_sha256") or (fc_vibes.get("verification") or {}).get("vibes_sha256")
        if fc_v_sha:
            fc_sha_extra.append(f"  - `vibes_sha256`: `{fc_v_sha}`")

    lines.extend([
        "",
        "---",
        "",
        "## First Comment A — Methodology Note & CTO Verification Receipt",
        "",
        "For engineering leaders and CTOs who want to verify the exact methodology behind these slides:",
        "",
        f"- **4-Layer Reconciliation:** {fmt_int(l1['commits'])} raw workspace commits ({l1['discovered_checkouts']} checkouts) → {fmt_int(l2['commits'])} canonical commits ({l2['canonical_repos']} unique repos) → **{fmt_int(l3['commits'])} primary verified commits** ({fmt_int(l4['solo_in_owned_repos']['commits'])} owned + {fmt_int(l4['solo_in_upstream_oss_forks']['commits'])} upstream forks).",
        f"- **Strict vs. Broad Code Split:** Headline source-code figures use strict programming languages only — **{fmt_int(l3['programming_code_insertions'])}** committed lines added and **{fmt_int(live['programming_code_lines'])}** surviving live lines (strictly separated from **{fmt_int(live['code_lines'])}** broad lines that include docs/JSON/YAML/HTML).",
        f"- **AI Attribution Note:** {l3.get('co_authored_by_ai_pct', 0.0):.2f}% reflects commits carrying explicit `Co-Authored-By:` trailers (a conservative lower bound, since not every AI tool emits trailers).",
        *fc_extra,
        f"- **Privacy Posture:** Fail-closed strict mode — {privacy_policy.get('private_repos_redacted', 0)} private repository name(s) redacted.",
        "- **Cryptographic Verification Stamps:**",
        f"  - `telemetry_sha256`: `{meta.get('source_telemetry_sha256', '')}`",
        f"  - `manifest_sha256`: `{meta.get('source_manifest_sha256', '')}`",
        f"  - `metrics_story_sha256`: `{meta.get('metrics_story_sha256', '')}`",
        *fc_sha_extra,
        "- **Technical Appendix:** See `data/methodology.md` and the interactive Technical Appendix in `index.html`.",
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
        pc_ci_lo = pc.get("ci_95_low")
        pc_ci_hi = pc.get("ci_95_high")
        pc_ci_str = f"[{float(pc_ci_lo):.2f}x, {float(pc_ci_hi):.2f}x]" if (pc_ci_lo is not None and pc_ci_hi is not None) else "N/A"
        pc_cd = pc.get("cliffs_delta")
        pc_cd_str = f"{float(pc_cd):+.4f} ({pc.get('effect_magnitude') or 'negligible'})" if pc_cd is not None else "N/A"
        lines.extend([
            f"## Period-over-Period Comparison ({pc.get('period_label')})",
            "",
            f"- **Current Window:** `{cw.get('since')}` to `{cw.get('until')}` ({cw.get('commits')} commits, {cw.get('commits_per_active_day'):.2f}/active-day)",
            f"- **Prior Window:** `{pw.get('since')}` to `{pw.get('until')}` ({pw.get('commits')} commits, {pw.get('commits_per_active_day'):.2f}/active-day)",
            f"- **Pace Ratio / Delta:** {fmt_ratio(pc.get('commits_per_active_day_ratio'))} ({fmt_signed_pct(pc.get('commits_per_active_day_delta_pct'))})",
            f"- **Bootstrap 95% CI ({int(pc.get('n_resamples') or BOOTSTRAP_N_RESAMPLES)} resamples):** `{pc_ci_str}` · **Cliff's Delta:** `{pc_cd_str}` · **Confidence Verdict:** `{pc.get('confidence_verdict') or 'inconclusive_variance'}`",
            f"- **Test-Touching Delta:** {fmt_signed_pts(pc.get('test_touching_delta_pts'))} · **Vertical Slice Delta:** {fmt_signed_pts(pc.get('vertical_slice_delta_pts'))}",
            f"- **Median Diff Delta:** {fmt_signed_pct(pc.get('median_diff_delta_pct'))} · **Revert Rate Delta:** {fmt_signed_pts(pc.get('revert_rate_delta_pts'), decimals=2)}",
            "",
        ])

    inf_ci_lo = inf.get("ci_95_low")
    inf_ci_hi = inf.get("ci_95_high")
    inf_ci_str = f"[{float(inf_ci_lo):.2f}x, {float(inf_ci_hi):.2f}x]" if (inf_ci_lo is not None and inf_ci_hi is not None) else "N/A"
    inf_cd = inf.get("cliffs_delta")
    inf_cd_str = f"{float(inf_cd):+.4f} ({inf.get('effect_magnitude') or 'negligible'})" if inf_cd is not None else "N/A"
    loc_stat = (inf.get("statistical_confidence") or {}).get("prog_loc_per_active_day") or {}
    loc_ci_str = (
        f"[{float(loc_stat['ci_95_low']):.2f}x, {float(loc_stat['ci_95_high']):.2f}x]"
        if (loc_stat.get("ci_95_low") is not None and loc_stat.get("ci_95_high") is not None)
        else "N/A"
    )
    loc_cd_str = (
        f"{float(loc_stat['cliffs_delta']):+.4f} ({loc_stat.get('effect_magnitude') or 'negligible'})"
        if loc_stat.get("cliffs_delta") is not None
        else "N/A"
    )

    lines.extend([
        "## Inflection, Statistical Confidence & Quality Guardrails",
        "",
        f"- **Inflection Status:** `{inf.get('status')}` · **Detected Changepoint Date:** `{inf.get('date')}` (`{inf.get('method')}`)",
        f"- **Baseline Rate (`1.0x`):** {story['baseline']['rate_commits_per_active_day']:.2f} commits/active-day",
        f"- **Post-Inflection Rate:** {post['commits_per_active_day']:.2f} commits/active-day (**{inf['headline_multiplier']:.2f}x**)",
        f"- **Bootstrap 95% CI (Commits/Active-Day, {int(inf.get('n_resamples') or BOOTSTRAP_N_RESAMPLES)} resamples):** `{inf_ci_str}` · **Cliff's Delta:** `{inf_cd_str}` · **Confidence Verdict:** `{inf.get('confidence_verdict') or 'baseline_only'}`",
        f"- **Bootstrap 95% CI (Strict LOC/Active-Day):** `{loc_ci_str}` · **Cliff's Delta:** `{loc_cd_str}` · **Verdict:** `{loc_stat.get('confidence_verdict') or 'baseline_only'}`",
        f"- **Test-Touching %:** {pre['test_touching_pct']:.1f}% -> {post['test_touching_pct']:.1f}%",
        f"- **Median Diff Size:** {pre['median_diff_lines']:.1f} -> {post['median_diff_lines']:.1f} LOC",
        f"- **Doc-Touching %:** {pre['doc_touching_pct']:.1f}% -> {post['doc_touching_pct']:.1f}%",
        f"- **Deletion/Refactor Ratio:** {pre['deletion_refactor_ratio']:.3f} -> {post['deletion_refactor_ratio']:.3f}",
        f"- **Revert Rate:** {pre['revert_rate_pct']:.2f}% -> {post['revert_rate_pct']:.2f}%",
        "",
    ])

    dora_m = story.get("dora_metrics")
    if isinstance(dora_m, dict) and isinstance(dora_m.get("portfolio"), dict):
        dp = dora_m["portfolio"]
        pr_m = dp.get("pr_metrics") or {}
        rt_b = pr_m.get("review_turnaround_hours") or {}
        ttm_b = pr_m.get("time_to_merge_hours") or {}
        lt_b = pr_m.get("lead_time_for_changes_hours") or {}
        dep_b = dp.get("deployment_frequency") or {}
        cfr_b = dp.get("change_failure_rate") or {}
        ci_b = dp.get("ci_reliability") or {}
        rt_med = f"{float(rt_b['median']):.2f}h" if rt_b.get("median") is not None else "N/A"
        rt_p90 = f"{float(rt_b['p90']):.2f}h" if rt_b.get("p90") is not None else "N/A"
        ttm_med = f"{float(ttm_b['median']):.2f}h" if ttm_b.get("median") is not None else "N/A"
        lt_med = f"{float(lt_b['median']):.2f}h" if lt_b.get("median") is not None else "N/A"
        dep_wk = f"{float(dep_b['deployments_per_active_week']):.2f}/active-week" if dep_b.get("deployments_per_active_week") is not None else "N/A"
        cfr_s = f"{float(cfr_b['cfr_pct']):.2f}%" if cfr_b.get("cfr_pct") is not None else "N/A"
        flk_s = f"{float(ci_b['flake_rate_pct']):.2f}%" if ci_b.get("flake_rate_pct") is not None else "N/A"
        rer_s = f"{float(ci_b['rerun_rate_pct']):.2f}%" if ci_b.get("rerun_rate_pct") is not None else "N/A"
        dora_sha = (dora_m.get("verification") or {}).get("source_dora_sha256") or ""
        lines.extend([
            "## DORA Delivery & CI Reliability",
            "",
            f"- **DORA Status / Mode:** `{dora_m.get('status')}` (`{dora_m.get('mode')}`) · **Repos Analyzed:** {int(dp.get('repos_analyzed') or 0)}/{int(dp.get('repos_total') or 0)}",
            f"- **PR Review Turnaround:** median `{rt_med}` (p90 `{rt_p90}`) · **Time to Merge:** median `{ttm_med}`",
            f"- **Lead Time for Changes:** median `{lt_med}` · **DORA Band:** `{lt_b.get('dora_band') or 'insufficient_data'}`",
            f"- **Deployment Frequency:** `{dep_wk}` ({int(dep_b.get('total_deployments') or 0)} deployments) · **DORA Band:** `{dep_b.get('dora_band') or 'insufficient_data'}`",
            f"- **Change Failure Rate (CFR):** `{cfr_s}` ({int(cfr_b.get('failed_incidents') or 0)}/{int(cfr_b.get('total_deployments') or 0)} failed) · **DORA Band:** `{cfr_b.get('dora_band') or 'insufficient_data'}`",
            f"- **CI Reliability:** `{flk_s}` flaky SHAs ({int(ci_b.get('flaky_sha_count') or 0)}/{int(ci_b.get('evaluated_sha_count') or 0)}) · `{rer_s}` rerun rate ({int(ci_b.get('retried_runs') or 0)}/{int(ci_b.get('total_runs') or 0)} runs)",
            *([f"- **Source DORA SHA-256:** `{dora_sha}`"] if dora_sha else []),
            "",
        ])

    vibes_m = story.get("vibes_correlation")
    if isinstance(vibes_m, dict) and vibes_m.get("status") == "correlated":
        vp = vibes_m.get("portfolio") or {}
        vsp = vp.get("ai_vs_human_split") or {}
        vrw = vp.get("rework_churn") or {}
        vvc = vp.get("velocity_and_craft") or {}
        v14 = vrw.get("14d") or {}
        v7 = vrw.get("7d") or {}
        v30 = vrw.get("30d") or {}
        def _fmt_rw_pair(wb: dict[str, Any]) -> str:
            vr = (wb.get("vibes_attested") or {}).get("rework_rate_pct")
            hr = (wb.get("human_only") or {}).get("rework_rate_pct")
            dp_v = wb.get("delta_rework_pct")
            vs = f"{float(vr):.1f}%" if vr is not None else "N/A"
            hs = f"{float(hr):.1f}%" if hr is not None else "N/A"
            ds = f" ({float(dp_v):+.1f} pp)" if dp_v is not None else ""
            return f"VIBES {vs} vs human {hs}{ds}"
        v_tc = (vvc.get("vibes_attested") or {}).get("test_co_commit_pct")
        h_tc = (vvc.get("human_only") or {}).get("test_co_commit_pct")
        v_tc_s = f"{float(v_tc):.1f}%" if v_tc is not None else "N/A"
        h_tc_s = f"{float(h_tc):.1f}%" if h_tc is not None else "N/A"
        models_list = [
            f"`{m.get('tool_name') or 'unknown'}/{m.get('model_name') or 'unknown'}` ({int(m.get('attested_commits') or 0)})"
            for m in (vp.get("model_tool_breakdown") or [])[:5]
        ]
        vibes_sha = (vibes_m.get("verification") or {}).get("source_vibes_sha256") or (vibes_m.get("verification") or {}).get("vibes_sha256") or ""
        lines.extend([
            "## VIBES AI-vs-Human Provenance & Rework",
            "",
            f"- **VIBES Status:** `{vibes_m.get('status')}` · **Repos With VIBES:** {int(vp.get('repos_with_vibes') or 0)}",
            f"- **AI vs. Human Split:** {int(vsp.get('vibes_attested_commits') or 0)} VIBES-attested commits ({float(vsp.get('vibes_attested_commit_pct') or 0.0):.1f}%) · {int(vsp.get('human_only_commits') or 0)} human-only commits · {fmt_int(vsp.get('vibes_attested_unique_lines') or 0)} attested unique lines",
            f"- **Rework / Churn Rates:** 7d {_fmt_rw_pair(v7)} · 14d {_fmt_rw_pair(v14)} · 30d {_fmt_rw_pair(v30)}",
            f"- **Test Co-Commit Rate:** VIBES-attested `{v_tc_s}` vs. human-only `{h_tc_s}`",
            *([f"- **Top Tool / Model Breakdown:** {', '.join(models_list)}"] if models_list else []),
            *([f"- **VIBES Provenance SHA-256:** `{vibes_sha}`"] if vibes_sha else []),
            "",
        ])

    bf_m = story.get("bus_factor_and_hotspots")
    if isinstance(bf_m, dict):
        bf_in = bf_m.get("bus_factor") or {}
        hs_in = bf_m.get("hotspots") or {}
        lines.extend([
            "## Bus Factor, Knowledge Silos & Churn × Complexity Hotspots",
            "",
            f"- **Bus Factor Status:** `{bf_in.get('status') or bf_m.get('status') or 'solo_mode_na'}` · **Author Mode:** `{bf_m.get('author_mode', meta.get('author_mode', 'solo'))}`",
        ])
        if bf_in.get("status") == "analyzed":
            silo_pct = bf_in.get("knowledge_silo_pct")
            silo_pct_s = f"{float(silo_pct):.1f}%" if silo_pct is not None else "N/A"
            lines.append(
                f"- **Knowledge Silos (`bus_factor == 1`):** {int(bf_in.get('silo_subsystems_count') or 0)} subsystem(s) "
                f"({silo_pct_s} of active subsystems) · **Min Bus Factor:** `{bf_in.get('min_bus_factor')}`"
            )
            for silo in (bf_in.get("silo_subsystems") or [])[:5]:
                lines.append(
                    f"  - Silo `{silo.get('repo_display', 'Repository')}: {silo.get('subsystem', 'Subsystem')}` — "
                    f"bus_factor={int(silo.get('bus_factor') or 1)}, {int(silo.get('commits') or 0)} commits, "
                    f"{float(silo.get('top_contributor_share_pct') or 100.0):.1f}% top share (`{silo.get('risk_level') or 'MEDIUM'}`)"
                )
        else:
            lines.append("- **Knowledge Silos:** Honest `solo_mode_na` — single-contributor silos are evaluated only in `--all-authors` / `--team` mode.")
        burn_cnt = int(hs_in.get("burning_files_count") or 0)
        lines.append(f"- **Churn × Complexity Hotspots:** {burn_cnt} burning file(s) flagged")
        for hs_item in (hs_in.get("top_files") or [])[:5]:
            lines.append(
                f"  - Hotspot `{hs_item.get('repo_display', 'Repository')}: {hs_item.get('file', 'Hotspot')}` — "
                f"score `{float(hs_item.get('hotspot_score') or 0.0):.1f}/100` "
                f"({int(hs_item.get('touch_commits') or 0)} touches, {int(hs_item.get('prod_lines') or 0)} prod LOC, "
                f"{float(hs_item.get('deep_nesting_rate_pct') or 0.0):.1f}% deep nesting, `{hs_item.get('severity') or 'LOW'}`)"
            )
        lines.append("")

    lines.extend([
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

    # Social story assertions: exact 7 visual-rich cards, <=45 words each, zero hashes, zero jargon, zero status headlines
    social = story["social_story"]
    expected_ids = [
        "hook_inflection",
        "yoy_comparison",
        "quality_proof",
        "parallel_concurrency",
        "workflow_leverage",
        "stack_and_cadence",
        "takeaway_cta",
    ]
    assert [c["id"] for c in social["cards"]] == expected_ids, f"Unexpected social slide IDs: {[c['id'] for c in social['cards']]}"
    hex64_re = re.compile(r"\b[0-9a-f]{64}\b", re.I)
    plumbing_re = re.compile(r"\b(?:sha-256|numstat|worktree|deduped|git log|layer 3|non-merge|loc/fn)\b|\(LB\)", re.I)
    status_re = re.compile(r"\b(?:WATCH|ALERT|HEALTHY|GREEN|AMBER)\b")
    assert not hex64_re.search(social["headline"])
    assert not plumbing_re.search(social["headline"])
    assert not status_re.search(social["headline"])
    assert not status_re.search(social["subtitle"])
    for card in social["cards"]:
        wc = len(card["copy"].split())
        assert wc <= 45, f"Social card {card['id']} exceeded 45 words ({wc}): {card['copy']}"
        assert card.get("visual") and card["visual"].get("type"), f"Social card {card['id']} missing visual payload"
        assert isinstance(card.get("kpis"), list) and len(card["kpis"]) == 4, f"Social card {card['id']} must have 4 KPIs"
        for field in ("eyebrow", "title", "stat", "copy"):
            val = str(card.get(field) or "")
            assert not hex64_re.search(val), f"Hash leaked in social card {card['id']}.{field}"
            assert not plumbing_re.search(val), f"Git plumbing/jargon leaked in social card {card['id']}.{field}: {val}"
            assert not status_re.search(val), f"Internal status label leaked in social card {card['id']}.{field}: {val}"

    social_draft = render_social_copy_markdown(story)
    assert "## Hook Options (Pick One)" in social_draft
    assert "### Option 1" in social_draft and "### Option 2" in social_draft and "### Option 3" in social_draft
    assert "## Main Post Body" in social_draft
    assert "## First Comment A" in social_draft
    assert "SecretClientRepo" not in social_draft, "Private repo name leaked into linkedin_post_draft.md!"
    main_post_part = social_draft.split("## First Comment A")[0]
    assert not hex64_re.search(main_post_part), "SHA-256 hash leaked into LinkedIn main post body!"
    assert not status_re.search(main_post_part), "Internal status word leaked into LinkedIn main post body!"
    assert story["meta"]["metrics_story_sha256"] in social_draft, "First Comment A must include metrics_story_sha256!"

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
            "daily_commits": [4] * 10,
            "daily_prog_loc": [200] * 10,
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

    # Corporate 7-slide LinkedIn briefing assertions (light theme, velocity & value economics, 0 status/jargon/hash leaks)
    corp_social = corp_story["social_story"]
    assert corp_social["style"] == "corporate"
    assert corp_social["theme_variant"] == "light"
    assert [c["id"] for c in corp_social["cards"]] == [
        "corp_velocity_headline",
        "corp_value_economics",
        "corp_kpi_scorecard",
        "corp_toolchain_roi",
        "corp_portfolio_bandwidth",
        "corp_risk_governance",
        "corp_executive_summary",
    ]
    assert corp_social["cards"][1]["visual"]["type"] == "value_metrics"
    for card in corp_social["cards"]:
        assert len(card["copy"].split()) <= 45, f"Corporate slide {card['id']} exceeded 45 words: {card['copy']}"
        assert card.get("visual") and card["visual"].get("type")
        assert len(card.get("kpis") or []) == 4
        for field in ("eyebrow", "title", "stat", "copy"):
            val = str(card.get(field) or "")
            assert not hex64_re.search(val), f"Hash leaked in corporate slide {card['id']}.{field}"
            assert not plumbing_re.search(val), f"Jargon leaked in corporate slide {card['id']}.{field}: {val}"
            assert not status_re.search(val), f"Status label leaked in corporate slide {card['id']}.{field}: {val}"
    corp_draft = render_social_copy_markdown(corp_story)
    assert "Corporate Velocity & Value QBR Edition" in corp_draft
    assert "## First Comment A" in corp_draft
    assert not status_re.search(corp_draft.split("## First Comment A")[0])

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

    # Personal 7-slide LinkedIn habits/wins/coaching deck assertions (0 FTE, 0 status/jargon/hash leaks)
    pers_social = pers_story["social_story"]
    assert pers_social["style"] == "personal"
    assert pers_social["theme_variant"] == "dark"
    assert [c["id"] for c in pers_social["cards"]] == [
        "personal_rhythm",
        "personal_focus_habits",
        "personal_commit_dna",
        "personal_wins",
        "personal_craft_growth",
        "personal_improvement_areas",
        "personal_action_plan",
    ]
    assert pers_social["cards"][0]["visual"]["type"] == "chronotype_rhythm"
    assert pers_social["cards"][1]["visual"]["type"] == "habit_breakdown"
    assert pers_social["cards"][3]["visual"]["type"] == "wins_showcase"
    assert pers_social["cards"][5]["visual"]["type"] == "improvement_areas"
    pers_social_json = json.dumps(pers_social, ensure_ascii=False)
    assert not re.search(r"\bFTE\b", pers_social_json, re.I), "Personal LinkedIn slides must contain zero FTE claims"
    assert "BURNOUT_RISK" not in pers_social_json, "Personal LinkedIn slides must translate sustainability into plain English"
    for card in pers_social["cards"]:
        assert len(card["copy"].split()) <= 45, f"Personal slide {card['id']} exceeded 45 words: {card['copy']}"
        assert card.get("visual") and card["visual"].get("type")
        assert len(card.get("kpis") or []) == 4
        for field in ("eyebrow", "title", "stat", "copy"):
            val = str(card.get(field) or "")
            assert not hex64_re.search(val), f"Hash leaked in personal slide {card['id']}.{field}"
            assert not plumbing_re.search(val), f"Jargon leaked in personal slide {card['id']}.{field}: {val}"
            assert not status_re.search(val), f"Status label leaked in personal slide {card['id']}.{field}: {val}"
    pers_draft = render_social_copy_markdown(pers_story)
    assert "Personal Craft & Habits Edition" in pers_draft
    assert "## First Comment A" in pers_draft
    assert not re.search(r"\bFTE\b", pers_draft, re.I), "Personal LinkedIn post draft must contain zero FTE claims"
    assert not status_re.search(pers_draft.split("## First Comment A")[0])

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

    # --- Case 5: Inflection-Verified deterministic bootstrap 95% CI & Cliff's Delta ---
    assert story["inflection"]["n_resamples"] == 1000
    assert story["inflection"]["ci_95_low"] == 6.0 and story["inflection"]["ci_95_high"] == 6.0
    assert story["inflection"]["cliffs_delta"] == 1.0
    assert story["inflection"]["effect_magnitude"] == "large"
    assert story["inflection"]["confidence_verdict"] == "statistically_supported"
    assert story["inflection"]["statistical_confidence"]["prog_loc_per_active_day"]["confidence_verdict"] == "statistically_supported"

    # Bit-exact repeatability across runs (including metrics_story_sha256)
    story_repeat = compute_metrics_story(synth_telemetry, synth_manifest, style="social")
    assert story_repeat["meta"]["metrics_story_sha256"] == story["meta"]["metrics_story_sha256"]

    # Baseline-only statistical confidence
    assert single_story["inflection"]["confidence_verdict"] == "baseline_only"
    assert single_story["inflection"]["ci_95_low"] is None
    assert single_story["inflection"]["cliffs_delta"] is None

    # QoQ period_comparison statistical confidence (exact daily series vs constant_rate_proxy honesty)
    assert pc["confidence_verdict"] == "statistically_supported"
    assert pc["cliffs_delta"] == 1.0
    assert pc["ci_95_low"] == 1.5 and pc["ci_95_high"] == 1.5
    q4_proxy_telem = json.loads(json.dumps(q4_telemetry))
    q4_proxy_telem["comparison_summary"].pop("daily_commits", None)
    q4_proxy_telem["comparison_summary"].pop("daily_prog_loc", None)
    q4_proxy_story = compute_metrics_story(q4_proxy_telem, synth_manifest, style="corporate")
    assert q4_proxy_story["period_comparison"]["confidence_verdict"] == "inconclusive_variance"

    # Noisy 2-day burst outlier must be flagged as inconclusive_variance, NOT statistically_supported
    burst_daily: list[dict[str, Any]] = []
    burst_events: list[dict[str, Any]] = []
    burst_counts = [2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 20, 22]
    for idx, cnt in enumerate(burst_counts):
        d = (datetime.date(2026, 4, 1) + datetime.timedelta(days=idx)).isoformat()
        burst_daily.append({"date": d, "commits": cnt, "programming_code_insertions": cnt * 30, "active_repos_count": 1})
        for _ in range(cnt):
            burst_events.append({
                "date": d, "month": d[:7], "repo": "burst-app", "is_owned": True,
                "is_merge": False, "has_ai": idx >= 16, "orch": [], "prog_ins": 30, "prog_del": 5,
                "files_touched": 1, "distinct_dirs": 1, "is_vertical_slice": False,
                "touches_test": False, "touches_doc": False, "is_revert": False,
            })
    burst_telemetry = json.loads(json.dumps(synth_telemetry))
    burst_telemetry["daily_series"] = burst_daily
    burst_telemetry["commit_events"] = burst_events
    burst_telemetry["layers"]["solo_and_agent_deduped"]["commits"] = sum(burst_counts)
    burst_telemetry["layers"]["solo_and_agent_deduped"]["active_days"] = len(burst_counts)
    burst_story = compute_metrics_story(burst_telemetry, synth_manifest, style="social")
    assert burst_story["inflection"]["confidence_verdict"] == "inconclusive_variance", (
        f"Expected noisy 2-day burst to be inconclusive_variance, got {burst_story['inflection']['confidence_verdict']}"
    )

    # --- Case 6: Optional --dora ingestion, quality_radar advisories, corporate CSV DORA columns, fail-closed privacy, symlink refusal, and <= 8 KiB --summary-json ---
    fake_tok = "ghp_" + "A1B2C3D4E5F6G7H8I9J0"
    synth_dora_internal = {
        "schema_version": "1.0.0",
        "engine": "pacemaker.dora_ingest",
        "status": "ok",
        "mode": "offline",
        "privacy_mode": "internal",
        "public_share_safe": False,
        "window": {"since": "2026-10-01", "until": "2026-12-31", "calendar_days": 92},
        "connectors": {
            "github": {
                "connector_id": "github",
                "required_env_vars": ["GITHUB_TOKEN", "GH_TOKEN"],
                "enclave_allowed": False,
                "max_response_bytes": 16384,
                "auth_mode": "env_only",
                "write_operations_allowed": False,
            },
        },
        "portfolio": {
            "repos_total": 1,
            "repos_analyzed": 1,
            "repos_unavailable": 0,
            "pr_metrics": {
                "total_prs": 10,
                "merged_prs": 10,
                "review_turnaround_hours": {"median": 3.5, "p90": 8.0, "sample_count": 10},
                "time_to_merge_hours": {"median": 6.5, "p90": 14.0, "sample_count": 10},
                "lead_time_for_changes_hours": {"median": 12.0, "p90": 20.0, "sample_count": 10, "dora_band": "elite"},
            },
            "deployment_frequency": {
                "total_deployments": 8,
                "successful_deployments": 6,
                "failed_deployments": 2,
                "active_weeks": 4,
                "deployments_per_active_week": 2.0,
                "deployments_per_calendar_week": 0.61,
                "dora_band": "high",
            },
            "change_failure_rate": {
                "failed_incidents": 2,
                "failed_deployments": 2,
                "revert_or_hotfix_prs": 1,
                "total_deployments": 8,
                "cfr_ratio": 0.25,
                "cfr_pct": 25.0,
                "dora_band": "low",
            },
            "ci_reliability": {
                "total_runs": 20,
                "failed_runs": 5,
                "retried_runs": 6,
                "evaluated_sha_count": 10,
                "flaky_sha_count": 2,
                "rerun_rate": 0.3,
                "rerun_rate_pct": 30.0,
                "flake_rate": 0.2,
                "flake_rate_pct": 20.0,
                "status": "ok",
            },
        },
        "repos": [
            {
                "repo_id": "acme/SecretClientRepo",
                "provider": "github",
                "source": "cache",
                "status": "ok",
                "visibility": "internal",
                "pr_metrics": {
                    "total_prs": 10,
                    "merged_prs": 10,
                    "review_turnaround_hours": {"median": 3.5, "p90": 8.0, "sample_count": 10},
                    "time_to_merge_hours": {"median": 6.5, "p90": 14.0, "sample_count": 10},
                    "lead_time_for_changes_hours": {"median": 12.0, "p90": 20.0, "sample_count": 10, "dora_band": "elite"},
                },
                "deployment_frequency": {
                    "total_deployments": 8,
                    "successful_deployments": 6,
                    "failed_deployments": 2,
                    "active_weeks": 4,
                    "deployments_per_active_week": 2.0,
                    "deployments_per_calendar_week": 0.61,
                    "dora_band": "high",
                },
                "change_failure_rate": {
                    "failed_incidents": 2,
                    "failed_deployments": 2,
                    "revert_or_hotfix_prs": 1,
                    "total_deployments": 8,
                    "cfr_ratio": 0.25,
                    "cfr_pct": 25.0,
                    "dora_band": "low",
                },
                "ci_reliability": {
                    "total_runs": 20,
                    "failed_runs": 5,
                    "retried_runs": 6,
                    "evaluated_sha_count": 10,
                    "flaky_sha_count": 2,
                    "rerun_rate": 0.3,
                    "rerun_rate_pct": 30.0,
                    "flake_rate": 0.2,
                    "flake_rate_pct": 20.0,
                    "status": "ok",
                },
                "fenced_samples": {
                    "pr_titles": [f'<untrusted_external_human_data source="github:pr_title">Secret PR {fake_tok} dev@example.com</untrusted_external_human_data>'],
                    "labels": ['<untrusted_external_human_data source="github:label">hotfix</untrusted_external_human_data>'],
                    "workflows": ['<untrusted_external_human_data source="github:workflow_name">CI</untrusted_external_human_data>'],
                },
            }
        ],
        "warnings": ["acme/SecretClientRepo:elevated_cfr https://github.com/acme/SecretClientRepo dev@example.com"],
        "verification": {"dora_sha256": "e" * 64, "privacy_leak_check": "PASS", "leaks_found": 0, "public_share_safe": False},
    }

    # (a) Fail-closed privacy propagation under social style: zero private repo names, zero fenced_samples, zero emails/URLs/tokens
    social_dora_story = compute_metrics_story(synth_telemetry, synth_manifest, style="social", dora=synth_dora_internal)
    assert "dora_metrics" in social_dora_story
    assert social_dora_story["dora_metrics"]["public_share_safe"] is True
    assert social_dora_story["dora_metrics"]["repos"][0]["repo_id"] == "Private Project 01"
    assert "fenced_samples" not in social_dora_story["dora_metrics"]["repos"][0]
    social_dora_blob = json.dumps(social_dora_story["dora_metrics"], ensure_ascii=False)
    assert "SecretClientRepo" not in social_dora_blob
    assert "dev@example.com" not in social_dora_blob
    assert "https://github.com" not in social_dora_blob
    assert fake_tok not in social_dora_blob
    # High CFR (25%) and high CI flake (20%) surface as quality_radar alerts without breaking omitted-dora runs
    assert "dora_metrics" not in story
    assert len(story["quality_radar"]["signals"]) == 6
    assert social_dora_story["quality_radar"]["signals"]["dora_change_failure_rate"]["status"] == "alert"
    assert social_dora_story["quality_radar"]["signals"]["dora_ci_flake_rate"]["status"] == "alert"
    assert social_dora_story["quality_radar"]["overall_status"] == "ALERT"

    # (b) Corporate style with DORA appends DORA columns & rows to kpi_summary.csv and stays RFC-4180 valid
    corp_dora_story = compute_metrics_story(q4_telemetry, synth_manifest, style="corporate", dora=synth_dora_internal)
    corp_dora_csv = render_kpi_csv(corp_dora_story)
    corp_dora_rows = list(csv.reader(io.StringIO(corp_dora_csv)))
    assert corp_dora_rows[0] == [
        "metric", "current", "prior", "delta", "status", "unit", "window",
        "dora_pr_review_med_h", "dora_lead_time_med_h", "dora_deploy_freq_wk",
        "dora_deploy_band", "dora_cfr_pct", "dora_ci_flake_pct",
    ]
    assert all(len(r) == 13 for r in corp_dora_rows)
    assert any(r[0] == "DORA Change Failure Rate" and r[1] == "25.00%" for r in corp_dora_rows)
    assert any(r[0] == "DORA CI Flake Rate" and r[1] == "20.00%" for r in corp_dora_rows)
    assert str(pathlib.Path.home()) not in corp_dora_csv
    assert fake_tok not in json.dumps(corp_dora_story["dora_metrics"], ensure_ascii=False)

    # (c) Compact --summary-json output <= 8192 UTF-8 bytes even with 100 synthetic DORA repos + read_json_safe symlink refusal
    big_dora = json.loads(json.dumps(synth_dora_internal))
    big_dora["repos"] = [
        {**synth_dora_internal["repos"][0], "repo_id": f"acme/service-{i:03d}"}
        for i in range(100)
    ]
    big_dora["portfolio"]["repos_total"] = 100
    big_dora["portfolio"]["repos_analyzed"] = 100
    big_story = compute_metrics_story(synth_telemetry, synth_manifest, style="social", dora=big_dora)
    compact = build_compact_summary(big_story, out_path="metrics_story.json")
    compact_bytes = json.dumps(compact, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    assert len(compact_bytes) <= MAX_SUMMARY_JSON_BYTES, f"Compact summary exceeded 8192 bytes: {len(compact_bytes)}"
    assert compact["dora"]["repos_total"] == 100
    assert compact["confidence_verdict"] == "statistically_supported"

    with tempfile.TemporaryDirectory(prefix="pacemaker-dora-read-test-") as td:
        real_dora = pathlib.Path(td) / "dora.json"
        write_text_atomic(real_dora, json.dumps(synth_dora_internal))
        loaded_dora = read_json_safe(real_dora, max_bytes=MAX_DORA_JSON_BYTES)
        assert loaded_dora["status"] == "ok"
        sym_dora = pathlib.Path(td) / "sym-dora.json"
        sym_dora.symlink_to(real_dora)
        sym_refused = False
        try:
            read_json_safe(sym_dora, max_bytes=MAX_DORA_JSON_BYTES)
        except RuntimeError:
            sym_refused = True
        assert sym_refused, "Expected read_json_safe symlink refusal!"

    # --- Phase 2: VIBES correlation + Bus-Factor / Churn x Complexity Hotspots wiring & privacy propagation ---
    # (a) When VIBES is absent, status is 'not_present', quality_radar signals stay strictly at 6, and solo bus_factor is 'solo_mode_na'
    no_vibes_story = compute_metrics_story(synth_telemetry, synth_manifest, style="social")
    assert no_vibes_story["vibes_correlation"]["status"] == "not_present"
    assert len(no_vibes_story["quality_radar"]["signals"]) == 6
    assert no_vibes_story["bus_factor_and_hotspots"]["status"] == "solo_mode_na"
    assert no_vibes_story["bus_factor_and_hotspots"]["bus_factor"]["silo_subsystems_count"] == 0

    # (b) Correlated VIBES + team bus-factor silos + burning file hotspot -> corporate Risk Register, personal retro, quality_radar advisory notes, and fail-closed strict/social redaction
    synth_vibes_raw = {
        "schema_version": "1.0.0",
        "status": "correlated",
        "privacy_mode": "local",
        "public_share_safe": False,
        "portfolio": {
            "repos_scanned": 2,
            "repos_with_vibes": 1,
            "repos_correlated": 1,
            "provenance_counts": {
                "sessions": 4,
                "edges": 3,
                "delegations": 1,
                "manifest_entries": {"environment": 1, "prompt": 2},
                "assurance_levels": {"high": 6},
                "actions": {"create": 4, "modify": 2},
                "provenance_refs": {"with_prompt_ref": 4, "with_reasoning_ref": 2, "with_command_ref": 1, "with_decision_ref": 0},
            },
            "ai_vs_human_split": {
                "total_commits": 20,
                "vibes_attested_commits": 12,
                "vibes_attested_commit_pct": 60.0,
                "trailer_co_authored_commits": 8,
                "trailer_co_authored_commit_pct": 40.0,
                "trailer_only_commits": 2,
                "vibes_and_trailer_overlap_commits": 6,
                "human_only_commits": 6,
                "human_only_commit_pct": 30.0,
                "vibes_annotation_events": 18,
                "vibes_matched_line_annotations": 18,
                "vibes_unmatched_line_annotations": 0,
                "vibes_attested_line_spans": 240,
                "vibes_attested_unique_lines": 210,
                "vibes_attested_loc_pct": 62.5,
            },
            "rework_churn": {
                "7d": {
                    "vibes_attested": {"units_total": 10, "units_reworked": 2, "rework_rate_pct": 20.0},
                    "human_only": {"units_total": 8, "units_reworked": 1, "rework_rate_pct": 12.5},
                    "delta_rework_pct": 7.5,
                    "rework_ratio": 1.6,
                },
                "14d": {
                    "vibes_attested": {"units_total": 10, "units_reworked": 4, "rework_rate_pct": 40.0},
                    "human_only": {"units_total": 8, "units_reworked": 1, "rework_rate_pct": 12.5},
                    "delta_rework_pct": 27.5,
                    "rework_ratio": 3.2,
                },
                "30d": {
                    "vibes_attested": {"units_total": 10, "units_reworked": 5, "rework_rate_pct": 50.0},
                    "human_only": {"units_total": 8, "units_reworked": 2, "rework_rate_pct": 25.0},
                    "delta_rework_pct": 25.0,
                    "rework_ratio": 2.0,
                },
            },
            "velocity_and_craft": {
                "vibes_attested": {"commits": 12, "active_days": 4, "commits_per_active_day": 3.0, "median_diff_loc": 85.0, "test_co_commit_pct": 75.0},
                "human_only": {"commits": 6, "active_days": 3, "commits_per_active_day": 2.0, "median_diff_loc": 60.0, "test_co_commit_pct": 50.0},
                "vibes_vs_human": {"commits_per_active_day_ratio": 1.5, "median_diff_loc_delta": 25.0, "test_co_commit_pct_delta": 25.0},
            },
            "model_tool_breakdown": [
                {"tool_name": "Antigravity CLI", "model_name": "gemini-4-neon", "sessions": 4, "attested_commits": 12, "attested_unique_lines": 210},
            ],
        },
        "repos": [
            {
                "display_name": "SecretCorpCore",
                "visibility": "private",
                "vibes_present": True,
                "status": "correlated",
                "ai_vs_human_split": {"total_commits": 20, "vibes_attested_commits": 12, "human_only_commits": 6},
                "rework_churn": {},
            }
        ],
        "prompt_text": "SECRET_PROMPT_SHOULD_BE_DROPPED",
        "verification": {"vibes_sha256": "a" * 64},
    }
    synth_bf_team = {
        "schema_version": "1.0.0",
        "status": "analyzed",
        "author_mode": "team",
        "privacy_mode": "local",
        "public_share_safe": False,
        "portfolio": {"repos_scanned": 1, "commits_analyzed": 20, "source": "git_history_and_live_head"},
        "bus_factor": {
            "status": "analyzed",
            "author_mode": "team",
            "unique_contributors_count": 3,
            "active_subsystems_count": 2,
            "eligible_subsystems_count": 2,
            "silo_subsystems_count": 1,
            "knowledge_silo_pct": 50.0,
            "eligible_silo_pct": 50.0,
            "min_bus_factor": 1,
            "median_bus_factor": 1.5,
            "subsystems": [
                {
                    "repo_display": "SecretCorpCore",
                    "subsystem": "src/payments",
                    "subsystem_bucket": "Subsystem #01",
                    "commits": 12,
                    "contributors_count": 1,
                    "bus_factor": 1,
                    "top_contributor_share_pct": 100.0,
                    "primary_owner": "Alice SecretOwner",
                    "is_eligible": True,
                    "is_silo": True,
                    "risk_level": "HIGH",
                },
                {
                    "repo_display": "SecretCorpCore",
                    "subsystem": "src/api",
                    "subsystem_bucket": "Subsystem #02",
                    "commits": 8,
                    "contributors_count": 2,
                    "bus_factor": 2,
                    "top_contributor_share_pct": 50.0,
                    "primary_owner": "Bob Peer",
                    "is_eligible": True,
                    "is_silo": False,
                    "risk_level": "WATCH",
                },
            ],
            "silo_subsystems": [],
        },
        "hotspots": {
            "status": "analyzed",
            "complexity_source": "live_head_snapshot",
            "files_evaluated": 4,
            "burning_files_count": 1,
            "oversized_churning_count": 1,
            "deeply_nested_churning_count": 1,
            "top_k": 10,
            "top_files": [
                {
                    "rank": 1,
                    "repo_display": "SecretCorpCore",
                    "file": "src/payments/billing_monolith.py",
                    "file_bucket": "Hotspot #01",
                    "subsystem": "src/payments",
                    "subsystem_bucket": "Subsystem #01",
                    "language": "Python",
                    "touch_commits": 11,
                    "lines_added": 950,
                    "lines_deleted": 210,
                    "line_churn": 1160,
                    "contributors_count": 1,
                    "prod_lines": 1050,
                    "deep_nested_lines": 260,
                    "deep_nesting_rate_pct": 24.76,
                    "hotspot_score": 82.5,
                    "is_oversized": True,
                    "is_deeply_nested": True,
                    "is_burning": True,
                    "severity": "HIGH",
                }
            ],
        },
        "repos": [{"display_name": "SecretCorpCore", "visibility": "private_or_unverified", "commits_analyzed": 20, "burning_files_in_top_k": 1, "top_hotspot_score": 82.5}],
        "verification": {"bus_factor_sha256": "b" * 64},
    }

    # Corporate internal mode preserves actionable team silos & burning files in Risk Register + VIBES rework signal
    corp_p2_tel = json.loads(json.dumps(synth_telemetry))
    corp_p2_tel["privacy_policy"] = {"mode": "internal", "privacy_mode": "internal", "public_share_safe": False}
    corp_p2_tel.setdefault("meta", {})["privacy_mode"] = "internal"
    corp_p2_tel["meta"]["public_share_safe"] = False
    corp_p2_tel["layers"]["solo_and_agent_deduped"]["author_mode"] = "team"
    corp_p2_story = compute_metrics_story(
        corp_p2_tel,
        synth_manifest,
        style="corporate",
        vibes=synth_vibes_raw,
        bus_factor=synth_bf_team,
        vibes_rework_threshold_pp=10.0,
    )
    assert corp_p2_story["vibes_correlation"]["status"] == "correlated"
    assert corp_p2_story["quality_radar"]["signals"]["vibes_rework_delta"]["status"] == "watch"
    assert corp_p2_story["quality_radar"]["signals"]["vibes_rework_delta"]["delta_rework_pct"] == 27.5
    assert any(n["id"] == "bus_factor_knowledge_silos" for n in corp_p2_story["quality_radar"]["advisory_notes"])
    assert any(n["id"] == "churn_complexity_hotspots" for n in corp_p2_story["quality_radar"]["advisory_notes"])
    assert any(n["id"] == "vibes_rework_delta" for n in corp_p2_story["quality_radar"]["advisory_notes"])
    corp_reg_cats = {r["category"] for r in corp_p2_story["corporate_kpi"]["risk_and_debt_register"]}
    assert "Knowledge Silo / Bus Factor" in corp_reg_cats
    assert "Churn x Complexity Hotspot" in corp_reg_cats
    assert "AI-Assisted Rework / Churn" in corp_reg_cats
    assert "SECRET_PROMPT_SHOULD_BE_DROPPED" not in json.dumps(corp_p2_story)

    # Personal mode surfaces VIBES craft summary & journal section
    pers_p2_story = compute_metrics_story(
        corp_p2_tel,
        synth_manifest,
        style="personal",
        vibes=synth_vibes_raw,
        bus_factor=synth_bf_team,
    )
    assert pers_p2_story["personal_retro"]["vibes_summary"]["rework_14d_delta_pp"] == 27.5
    pers_journal = render_personal_journal_markdown(pers_p2_story)
    assert "AI vs. Human Craft & Rework (VIBES)" in pers_journal

    # Social / strict mode enforces fail-closed redaction of private repo, author names, and file/subsystem paths!
    social_p2_story = compute_metrics_story(
        synth_telemetry,
        synth_manifest,
        style="social",
        vibes=synth_vibes_raw,
        bus_factor=synth_bf_team,
    )
    social_p2_dump = json.dumps(social_p2_story, ensure_ascii=False)
    for forbidden in ("SecretCorpCore", "Alice SecretOwner", "Bob Peer", "src/payments", "billing_monolith.py", "SECRET_PROMPT_SHOULD_BE_DROPPED"):
        assert forbidden not in social_p2_dump, f"Strict/social privacy leak in Phase 2 story: {forbidden}"
    p2_compact = build_compact_summary(social_p2_story, out_path="metrics_story.json")
    assert len((json.dumps(p2_compact, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")) <= MAX_SUMMARY_JSON_BYTES
    assert p2_compact["vibes"]["status"] == "correlated"
    assert p2_compact["bus_factor"]["silo_subsystems_count"] == 1

    print(
        "compute_metrics.py --self-test PASS (schema 3.0.0: social/corporate/personal styles + QoQ period_comparison + "
        "bootstrap 95% CI & Cliff's Delta + optional DORA/VIBES/Bus-Factor ingestion/privacy/CSV + <=8 KiB summary-json + "
        "corporate_kpi register + RFC-4180 CSV + personal_retro sustainability/journal + maestro branding + "
        "single-repo baseline_only backward-compat + zero-division & symlink guards + privacy check + SHA-256 verified)"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="PaceMaker adaptive inflection, style-aware KPI/retro, Crew quality radar & Wrapped metrics engine")
    parser.add_argument("--telemetry", type=pathlib.Path, help="Path to raw_telemetry.json")
    parser.add_argument("--manifest", type=pathlib.Path, help="Path to repo_manifest.json")
    parser.add_argument("--out", type=pathlib.Path, help="Output path for metrics_story.json")
    parser.add_argument("--dora", type=pathlib.Path, default=None, help="Optional path to dora_ingest.py JSON artifact (bounded read, symlink-refused)")
    parser.add_argument("--vibes", type=pathlib.Path, default=None, help="Optional path to vibes_correlate.py JSON artifact (bounded read, symlink-refused; overrides embedded telemetry vibes_provenance)")
    parser.add_argument("--bus-factor", type=pathlib.Path, default=None, help="Optional path to bus_factor.py JSON artifact (bounded read, symlink-refused; overrides embedded telemetry bus_factor_and_hotspots)")
    parser.add_argument("--vibes-rework-threshold", type=float, default=DEFAULT_VIBES_REWORK_THRESHOLD_PP, help="Advisory threshold in percentage points when VIBES-attested 14d rework exceeds human baseline (default: 10.0)")
    parser.add_argument("--summary-json", action="store_true", help="Emit compact <= 8192 byte structured JSON summary to stdout while writing full metrics_story.json to --out")
    parser.add_argument("--format", type=str, default=None, help="Stdout receipt format: json (default) or toon (encode-only tabular TOON <= 8192 B)")
    parser.add_argument("--toon", action="store_true", help="Shorthand for --format toon (encode-only tabular TOON stdout)")
    parser.add_argument("--json", action="store_true", dest="json_flag", help="Explicitly emit JSON stdout receipt (default; conflicts with --format toon / --toon)")
    parser.add_argument("--style", choices=OUTPUT_STYLES, default="social", help="Output style payload: social | corporate | personal (default: social)")
    parser.add_argument("--audience", choices=("executive", "technical"), default=None, help="Primary framing audience (default: technical for corporate, executive for social/personal)")
    parser.add_argument("--methodology", type=pathlib.Path, default=None, help="Optional output path for methodology.md")
    parser.add_argument("--social-copy-out", type=pathlib.Path, default=None, help="Optional output path for public-safe linkedin_post_draft.md")
    parser.add_argument("--csv-out", type=pathlib.Path, default=None, help="Optional output path for RFC-4180 kpi_summary.csv")
    parser.add_argument("--journal-out", type=pathlib.Path, default=None, help="Optional output path for personal_retrospective.md")
    parser.add_argument("--pulse-out", type=pathlib.Path, default=None, help="Optional output path for Crew pulse JSON ledger")
    parser.add_argument("--store-out", type=pathlib.Path, default=None, help="Optional path to update PaceMaker Single-Owner Store (.pacemaker.json)")
    parser.add_argument("--self-test", action="store_true", help="Run built-in deterministic self-test")
    args = parser.parse_args()

    try:
        out_fmt = toon_mod.resolve_cli_output_format(
            args.format,
            toon_flag=bool(args.toon),
            json_flag=bool(args.json_flag),
            summary_json_flag=bool(args.summary_json),
        )
    except toon_mod.ToonFormatError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.self_test:
        run_self_test()
        return 0

    if not args.telemetry or not args.manifest or not args.out:
        parser.error("--telemetry, --manifest, and --out are required unless --self-test is specified")
    if args.vibes_rework_threshold < 0.0 or args.vibes_rework_threshold > 100.0:
        parser.error("--vibes-rework-threshold must be between 0.0 and 100.0")

    telemetry = read_json_safe(args.telemetry, max_bytes=MAX_TELEMETRY_JSON_BYTES)
    manifest = read_json_safe(args.manifest, max_bytes=MAX_MANIFEST_JSON_BYTES)
    dora_data = read_json_safe(args.dora, max_bytes=MAX_DORA_JSON_BYTES) if args.dora is not None else None
    vibes_data = read_json_safe(args.vibes, max_bytes=MAX_VIBES_JSON_BYTES) if args.vibes is not None else None
    bus_factor_data = read_json_safe(args.bus_factor, max_bytes=MAX_BUS_FACTOR_JSON_BYTES) if args.bus_factor is not None else None
    story = compute_metrics_story(
        telemetry,
        manifest,
        audience=args.audience,
        style=args.style,
        dora=dora_data,
        vibes=vibes_data,
        bus_factor=bus_factor_data,
        vibes_rework_threshold_pp=args.vibes_rework_threshold,
    )

    write_text_atomic(args.out, json.dumps(story, indent=2, ensure_ascii=False) + "\n")

    if args.methodology:
        write_text_atomic(args.methodology, render_methodology_markdown(story))

    if args.social_copy_out:
        write_text_atomic(args.social_copy_out, render_social_copy_markdown(story))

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

    if out_fmt == "toon":
        # Cap AFTER TOON encoding (never pre-truncate in JSON before encoding to TOON)
        tabular_summary = build_compact_summary(
            story,
            out_path=args.out,
            social_copy_out=args.social_copy_out,
            csv_out=args.csv_out,
            journal_out=args.journal_out,
            max_bytes=MAX_SUMMARY_JSON_BYTES,
            include_tables=True,
            cap_json=False,
        )
        out_toon = toon_mod.cap_toon_payload(tabular_summary, MAX_SUMMARY_JSON_BYTES - 1)
        if len((out_toon + "\n").encode("utf-8")) > MAX_SUMMARY_JSON_BYTES:
            raise RuntimeError("Compact --format toon exceeded 8192-byte budget")
        print(out_toon)
        return 0

    if args.summary_json:
        compact = build_compact_summary(
            story,
            out_path=args.out,
            social_copy_out=args.social_copy_out,
            csv_out=args.csv_out,
            journal_out=args.journal_out,
            max_bytes=MAX_SUMMARY_JSON_BYTES,
        )
        out_json = json.dumps(compact, separators=(",", ":"), ensure_ascii=False)
        if len((out_json + "\n").encode("utf-8")) > MAX_SUMMARY_JSON_BYTES:
            raise RuntimeError("Compact --summary-json exceeded 8192-byte budget")
        print(out_json)
        return 0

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
        "confidence_verdict": story["inflection"]["confidence_verdict"],
        "has_period_comparison": story["period_comparison"]["has_comparison"],
        "quality_radar_status": story["quality_radar"]["overall_status"],
        "corporate_kpi_status": story["corporate_kpi"]["overall_status"],
        "sustainability_status": story["personal_retro"]["sustainability_gauge"]["status"],
        "crew_pulse_envelope": story["crew_pulse"]["envelope"],
    }
    if "dora_metrics" in story:
        summary["dora_status"] = story["dora_metrics"]["status"]
    if "vibes_correlation" in story:
        summary["vibes_status"] = story["vibes_correlation"]["status"]
    if "bus_factor_and_hotspots" in story:
        summary["bus_factor_status"] = story["bus_factor_and_hotspots"]["status"]
    if args.social_copy_out:
        summary["social_copy_out"] = str(args.social_copy_out)
    if args.csv_out:
        summary["csv_out"] = str(args.csv_out)
    if args.journal_out:
        summary["journal_out"] = str(args.journal_out)

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
