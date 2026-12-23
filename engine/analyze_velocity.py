#!/usr/bin/env python3
"""
PaceMaker — Portable, Deterministic 4-Layer Git Velocity Telemetry Analyzer.

Scans any local directory of git repositories (up to depth 4, including linked worktrees,
duplicate clones, and upstream forks), deduplicates commits by exact SHA, separates 4
transparency layers, filters lockfiles/binaries/minified/vendored/oversized dumps, separates
strict programming-language LOC from broad LOC, detects AI Co-Authored-By trailers and
orchestration/harness markers, enforces a fail-closed privacy leak gate, and emits canonical
SHA-256 verification digests.

Usage:
  python3 engine/analyze_velocity.py --root <repo-or-dir> [--root <dir2>] \
    [--roots <p1,p2>] --out <output-dir> \
    [--authors "Name,email@example.com" | --all-authors] \
    [--exclude "sandbox,archive"] [--privacy auto|strict|internal|local] \
    [--window all-time|annual|quarterly|monthly|sprint|custom] \
    [--year YYYY] [--quarter YYYY-Q1..Q4] \
    [--since YYYY-MM-DD] [--until YYYY-MM-DD] \
    [--baseline-since YYYY-MM-DD] [--baseline-until YYYY-MM-DD] \
    [--cutoff 2026-12-31T23:59:59Z] [--no-vibes] \
    [--backend auto|duckdb|json] [--duckdb-out <path>] \
    [--summary-json] [--verify]
  python3 engine/analyze_velocity.py --self-test
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import datetime
import hashlib
import json
import os
import pathlib
import re
import stat
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

_ENGINE_DIR = pathlib.Path(__file__).resolve().parent
if str(_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(_ENGINE_DIR))

import bus_factor as bus_factor_mod  # noqa: E402
import duckdb_store as duckdb_mod  # noqa: E402
import toon_format as toon_mod  # noqa: E402
import vibes_correlate as vibes_mod  # noqa: E402

SCHEMA_VERSION = "3.0.0"
MAX_SCAN_DEPTH = 4
GIT_TIMEOUT_SECONDS = 180
MAX_WORKERS = min(8, max(2, (os.cpu_count() or 4)))
WINDOW_PRESETS = ("all-time", "annual", "quarterly", "monthly", "sprint", "custom")
PRIVACY_MODES = ("auto", "strict", "internal", "local")
PRIVACY_CLI_CHOICES = ("auto", "strict", "internal", "local", "open")
ANALYTICS_BACKENDS = ("auto", "duckdb", "json")
MAX_SUMMARY_JSON_BYTES = 8192
OVERSIZED_FILE_LINE_THRESHOLD = 800
OVERSIZED_FILES_TOP_N = 10
MAX_LIVE_BLOB_READ_BYTES = 10_000_000
MAX_COMPLEXITY_BLOB_BYTES = 2_000_000
MAX_COMPLEXITY_LINE_LENGTH = 4096
MAX_NECKBEARD_JSON_BYTES = 4 * 1024 * 1024
MAX_GRAPH_JSON_BYTES = 32 * 1024 * 1024
MAX_SCAN_DIRS = 50_000
MAX_DISCOVERED_REPOS = 2_000
SCAN_DEADLINE_SECONDS = 120.0
MAX_WALK_NODES = 2_000_000
DOC_SPRAWL_MIN_MD_FILES = 20

SUBSYSTEM_CONTAINERS = frozenset({
    "src",
    "crates",
    "packages",
    "apps",
    "services",
    "libs",
    "lib",
    "modules",
    "cmd",
    "internal",
    "pkg",
    "components",
    "features",
    "engine",
    "skills",
    "agents",
    "hooks",
    "scripts",
    "tests",
    "test",
})

SKIP_DIRS = frozenset({
    ".git",
    ".ai-audit",
    ".propellerhead-graph",
    "rustygraphify-out",
    "node_modules",
    ".venv",
    "venv",
    "target",
    "dist",
    "build",
    "__pycache__",
    ".next",
    ".nuxt",
    ".svelte-kit",
    "coverage",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
})

LOCKFILE_NAMES = frozenset({
    "package-lock.json",
    "cargo.lock",
    "pnpm-lock.yaml",
    "yarn.lock",
    "uv.lock",
    "poetry.lock",
    "composer.lock",
    "gemfile.lock",
    "flake.lock",
    "bun.lock",
    "bun.lockb",
    "podfile.lock",
    "go.sum",
    "pipfile.lock",
    "shrinkwrap.yaml",
    "npm-shrinkwrap.json",
    "mix.lock",
    "pubspec.lock",
    "pdm.lock",
    "gradle.lockfile",
})

VENDORED_PATH_SEGMENTS = frozenset({
    "node_modules",
    "dist",
    "build",
    "vendor",
    "target",
    "__pycache__",
    ".next",
    "coverage",
    "out",
    ".nuxt",
    ".svelte-kit",
    "third_party",
    "vendored",
    ".ai-audit",
})

PROGRAMMING_LANGUAGES = frozenset({
    "Rust",
    "TypeScript",
    "JavaScript",
    "Python",
    "Go",
    "C/C++",
    "Swift",
    "Kotlin",
    "Java",
    "Ruby",
    "PHP",
    "Shell",
    "SQL",
    "CSS",
    "Vue",
    "Svelte",
    "Astro",
    "Zig",
    "Lua",
    "Solidity",
    "Protobuf",
    "GraphQL",
    "Docker",
    "Terraform",
    "Nix",
    "Makefile",
    "CMake",
})

DATA_DUMP_EXTENSIONS = frozenset({
    ".json",
    ".jsonl",
    ".ndjson",
    ".csv",
    ".tsv",
    ".sql",
    ".xml",
    ".txt",
    ".log",
    ".har",
    ".svg",
})
DATA_DUMP_LINE_THRESHOLD = 5000

MINIFIED_SUFFIXES = (
    ".min.js",
    ".min.mjs",
    ".min.cjs",
    ".min.css",
    ".bundle.js",
    ".bundle.css",
    ".map",
)

EXT_TO_LANGUAGE = {
    ".rs": "Rust",
    ".py": "Python",
    ".pyi": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".mts": "TypeScript",
    ".cts": "TypeScript",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".go": "Go",
    ".c": "C/C++",
    ".h": "C/C++",
    ".cc": "C/C++",
    ".cpp": "C/C++",
    ".hpp": "C/C++",
    ".swift": "Swift",
    ".java": "Java",
    ".rb": "Ruby",
    ".php": "PHP",
    ".sh": "Shell",
    ".bash": "Shell",
    ".zsh": "Shell",
    ".fish": "Shell",
    ".ps1": "Shell",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "CSS",
    ".sass": "CSS",
    ".less": "CSS",
    ".md": "Markdown",
    ".mdx": "Markdown",
    ".rst": "Docs",
    ".toml": "TOML",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".json": "JSON",
    ".jsonc": "JSON",
    ".sql": "SQL",
    ".dockerfile": "Docker",
    ".tf": "Terraform",
    ".nix": "Nix",
    ".lua": "Lua",
    ".zig": "Zig",
    ".sol": "Solidity",
    ".proto": "Protobuf",
    ".graphql": "GraphQL",
    ".gql": "GraphQL",
    ".vue": "Vue",
    ".svelte": "Svelte",
    ".astro": "Astro",
    ".xml": "XML",
    ".ini": "Config",
    ".cfg": "Config",
    ".conf": "Config",
}

DOC_EXTENSIONS = frozenset({".md", ".mdx", ".rst", ".adoc", ".txt"})

CO_AUTHOR_RE = re.compile(r"(?im)^Co-Authored-By:[ \t]*([^\r\n]+)$")
AI_TRAILER_HINT_RE = re.compile(
    r"(?:claude|anthropic|openai|codex|copilot|cursor|gemini|grok|antigravity|windsurf|aider|devin|bot|agent|ai)",
    re.I,
)
ORCHESTRATION_SUBJECT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("maestro", re.compile(r"\bMAESTRO:|Auto-Run\b", re.I)),
    ("crew", re.compile(r"\bCrew\b|\[CREW-|\bflashmob\b", re.I)),
    ("cursor", re.compile(r"\bcursor(?:-cli|-agent)?\b", re.I)),
    ("claude", re.compile(r"\bclaude(?:-code)?\b", re.I)),
    ("codex", re.compile(r"\bcodex\b", re.I)),
    ("harness", re.compile(r"\bharness\b|\borchestrat(?:or|ion)\b|\bplaybook\b", re.I)),
)
ORCHESTRATION_PATH_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("maestro_playbooks", re.compile(r"(?:^|/)\.maestro/playbooks/", re.I)),
    ("maestro_docs", re.compile(r"(?:^|/)(?:\.maestro/|Auto Run Docs/)", re.I)),
    ("cursor_config", re.compile(r"(?:^|/)(?:\.cursor(?:-plugin)?/|\.cursorrules$)", re.I)),
    ("claude_config", re.compile(r"(?:^|/)(?:CLAUDE\.md$|\.claude(?:-plugin)?/)", re.I)),
    ("crew_config", re.compile(r"(?:^|/)(?:\.crew/|crew-persona\.json$|AGENTS\.md$)", re.I)),
    ("codex_config", re.compile(r"(?:^|/)\.codex(?:-plugin)?/", re.I)),
    ("harness_skills", re.compile(r"(?:^|/)skills/[^/]+/SKILL\.md$", re.I)),
)
AGENT_AUTHOR_HINT_RE = re.compile(
    r"(?:claude|codex|cursor|copilot|gemini|grok|antigravity|maestro|vibes|agent|auto-run|pipeline-bot)",
    re.I,
)
EXTERNAL_BOT_RE = re.compile(r"(?:dependabot|renovate|github-actions|snyk-bot|codecov|greenkeeper)", re.I)
REVERT_RE = re.compile(r"^\s*revert\b", re.I)
REVERT_COMMIT_REF_RE = re.compile(r"reverts\s+commit\s+([0-9a-f]{7,40})\b", re.I)
TEST_PATH_RE = re.compile(
    r"(?:^|/)(?:tests?|__tests__|spec|specs)/|(?:_test\.|\.test\.|\.spec\.|(?<![A-Za-z0-9_])test_[^/]+\.(?:py|js|ts|rs|go|rb)$)",
    re.I,
)
DECISION_TOKEN_RE = re.compile(r"\b(?:if|elif|for|while|match|switch|case|catch)\b|&&|\|\|")
FUNC_DEF_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:def|fn|func|function)\s+[A-Za-z_][A-Za-z0-9_]*|^\s*(?:const|let|var)\s+[A-Za-z_][A-Za-z0-9_]*\s*=\s*(?:async\s+)?\([^)]*\)\s*=>"
)
SYSTEMS_OPS_RE = re.compile(
    r"\b(?:async|await|Mutex|RwLock|Semaphore|ThreadPool|spawn|spawnSync|execFile|execFileSync|subprocess|lstat|lstatSync|realpath|realpathSync|symlink|is_symlink|atomic|writeFileAtomic|tokio::|Arc<)\b"
)
SHELL_FALSE_RE = re.compile(r"\bshell\s*[:=]\s*(?:false|False)\b")
SHELL_TRUE_RE = re.compile(r"\bshell\s*[:=]\s*(?:true|True)\b")
UNSAFE_UNWRAP_RE = re.compile(r"\bunsafe\s*\{|\.unwrap\s*\(")
CI_CONTRACT_PATH_RE = re.compile(r"(?:^|/)(?:\.github/workflows/|SPEC\.md$|AGENTS\.md$|SECURITY\.md$|CONTRACT\.md$)", re.I)
CI_WORKFLOW_PATH_RE = re.compile(
    r"(?:^|/)(?:\.github/workflows/.+|\.gitlab-ci\.ya?ml$|Jenkinsfile(?:\.[^/]+)?$|\.circleci/config\.ya?ml$)",
    re.I,
)
MAESTRO_TRACKED_PATH_RE = re.compile(r"(?:^|/)(?:\.maestro/|Auto Run Docs/)", re.I)
QUARTER_RE = re.compile(r"^(\d{4})-Q([1-4])$", re.I)
BARE_QUARTER_RE = re.compile(r"^Q([1-4])$", re.I)
RUST_CFG_TEST_RE = re.compile(r"^\s*#\[\s*cfg\s*\(\s*test\s*\)\s*\]")
WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    return env


def run_git(repo_path: pathlib.Path, args: list[str], timeout: int = GIT_TIMEOUT_SECONDS) -> subprocess.CompletedProcess[str]:
    cmd = [
        "git",
        "-c", "core.fsmonitor=false",
        "-c", "core.untrackedCache=false",
        "-c", "core.quotePath=false",
        "-C", str(repo_path),
    ] + args
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=git_env(),
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return subprocess.CompletedProcess(cmd, returncode=128, stdout="", stderr=str(exc))


def canonical_sha256(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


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


def _parse_iso_date(value: str, flag_name: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(value.strip())
    except Exception as exc:
        raise ValueError(f"Invalid {flag_name} date {value!r}; expected YYYY-MM-DD") from exc


def _parse_year(value: int | str) -> int:
    try:
        yr = int(str(value).strip())
    except ValueError as exc:
        raise ValueError(f"Invalid --year {value!r}; expected 4-digit year YYYY") from exc
    if yr < 1970 or yr > 2100:
        raise ValueError(f"Out-of-range --year {yr}; expected 1970..2100")
    return yr


def normalize_privacy_mode(privacy_mode: str) -> str:
    """Normalize privacy mode, mapping legacy v0.2.0 --privacy open silently to local."""
    if privacy_mode == "open":
        return "local"
    if privacy_mode not in PRIVACY_MODES:
        raise ValueError(f"Invalid --privacy mode {privacy_mode!r}; expected one of {PRIVACY_MODES}")
    return privacy_mode


def resolve_window_config(
    window_preset: str = "all-time",
    year: int | str | None = None,
    quarter: str | None = None,
    since: str | None = None,
    until: str | None = None,
    baseline_since: str | None = None,
    baseline_until: str | None = None,
    cutoff_iso: str | None = None,
) -> dict[str, Any]:
    """Resolve and validate the review timeline window and its prior/baseline comparison window."""
    if window_preset not in WINDOW_PRESETS:
        raise ValueError(f"Invalid --window preset {window_preset!r}; expected one of {WINDOW_PRESETS}")

    has_quarter = quarter is not None and bool(str(quarter).strip())
    has_year = year is not None and bool(str(year).strip())

    preset = window_preset
    if preset == "all-time":
        if has_quarter:
            preset = "quarterly"
        elif has_year:
            preset = "annual"
        elif since is not None and str(since).strip():
            preset = "custom"

    if has_quarter and preset != "quarterly":
        raise ValueError("--quarter can only be used with --window quarterly")
    if has_year and preset not in ("annual", "quarterly"):
        raise ValueError("--year can only be used with --window annual or --window quarterly")

    since_d = _parse_iso_date(since, "--since") if since and str(since).strip() else None
    until_d = _parse_iso_date(until, "--until") if until and str(until).strip() else None

    if until_d is not None:
        anchor_date = until_d
    elif cutoff_iso and len(cutoff_iso.strip()) >= 10:
        try:
            anchor_date = datetime.date.fromisoformat(cutoff_iso.strip()[:10])
        except ValueError:
            anchor_date = datetime.datetime.now(datetime.timezone.utc).date()
    else:
        anchor_date = datetime.datetime.now(datetime.timezone.utc).date()

    win_since: datetime.date | None = None
    win_until: datetime.date | None = None

    if preset == "all-time":
        win_since = since_d
        win_until = until_d
    elif preset == "annual":
        if has_year:
            yr = _parse_year(year)  # type: ignore[arg-type]
            win_since = since_d or datetime.date(yr, 1, 1)
            win_until = until_d or datetime.date(yr, 12, 31)
        else:
            win_until = until_d or anchor_date
            win_since = since_d or (win_until - datetime.timedelta(days=364))
    elif preset == "quarterly":
        if has_quarter:
            q_raw = str(quarter).strip()
            m = QUARTER_RE.match(q_raw)
            bm = BARE_QUARTER_RE.match(q_raw) if not m else None
            if m:
                qy = int(m.group(1))
                qn = int(m.group(2))
                if qy < 1970 or qy > 2100:
                    raise ValueError(f"Out-of-range year in --quarter {quarter!r}")
                if has_year:
                    yr = _parse_year(year)  # type: ignore[arg-type]
                    if yr != qy:
                        raise ValueError(f"Conflicting --year {yr} and --quarter {q_raw!r}")
            elif bm:
                qn = int(bm.group(1))
                qy = _parse_year(year) if has_year else anchor_date.year  # type: ignore[arg-type]
            else:
                raise ValueError(f"Invalid --quarter {quarter!r}; expected YYYY-Q1..Q4 or Q1..Q4 with --year YYYY")
            sm = (qn - 1) * 3 + 1
            em = sm + 2
            q_start = datetime.date(qy, sm, 1)
            next_m_start = datetime.date(qy + 1, 1, 1) if em == 12 else datetime.date(qy, em + 1, 1)
            q_end = next_m_start - datetime.timedelta(days=1)
            win_since = since_d or q_start
            win_until = until_d or q_end
        elif has_year:
            raise ValueError("--year with --window quarterly requires --quarter Q1..Q4")
        else:
            win_until = until_d or anchor_date
            win_since = since_d or (win_until - datetime.timedelta(days=89))
    elif preset == "monthly":
        win_until = until_d or anchor_date
        win_since = since_d or (win_until - datetime.timedelta(days=29))
    elif preset == "sprint":
        win_until = until_d or anchor_date
        win_since = since_d or (win_until - datetime.timedelta(days=13))
    elif preset == "custom":
        if since_d is None:
            raise ValueError("--window custom requires --since YYYY-MM-DD")
        win_since = since_d
        win_until = until_d or anchor_date

    if win_since is not None and win_until is not None and win_since > win_until:
        raise ValueError(f"Review window start ({win_since.isoformat()}) must be <= end ({win_until.isoformat()})")

    win_calendar_days = (win_until - win_since).days + 1 if (win_since is not None and win_until is not None) else 0

    b_since_raw = baseline_since.strip() if isinstance(baseline_since, str) and baseline_since.strip() else None
    b_until_raw = baseline_until.strip() if isinstance(baseline_until, str) and baseline_until.strip() else None

    comp_since: datetime.date | None = None
    comp_until: datetime.date | None = None
    comp_calendar_days = 0

    if b_since_raw or b_until_raw:
        if not b_since_raw:
            raise ValueError("--baseline-until requires --baseline-since YYYY-MM-DD")
        comp_since = _parse_iso_date(b_since_raw, "--baseline-since")
        if b_until_raw:
            comp_until = _parse_iso_date(b_until_raw, "--baseline-until")
        elif win_since is not None:
            comp_until = win_since - datetime.timedelta(days=1)
        else:
            raise ValueError("--baseline-until is required when --window is all-time")
        if comp_since > comp_until:
            raise ValueError(
                f"Baseline window start ({comp_since.isoformat()}) must be <= end ({comp_until.isoformat()})"
            )
        comparison_mode = "explicit_baseline"
        comp_calendar_days = (comp_until - comp_since).days + 1
    elif win_since is not None and win_until is not None:
        comparison_mode = "prior_period"
        comp_until = win_since - datetime.timedelta(days=1)
        comp_since = comp_until - datetime.timedelta(days=win_calendar_days - 1)
        comp_calendar_days = win_calendar_days
    else:
        comparison_mode = "intra_window_era"

    return {
        "preset": preset,
        "since": win_since.isoformat() if win_since is not None else None,
        "until": win_until.isoformat() if win_until is not None else None,
        "calendar_days": win_calendar_days,
        "comparison_mode": comparison_mode,
        "comparison_since": comp_since.isoformat() if comp_since is not None else None,
        "comparison_until": comp_until.isoformat() if comp_until is not None else None,
        "comparison_calendar_days": comp_calendar_days,
    }


def _date_in_bounds(date_str: str, since_iso: str | None, until_iso: str | None) -> bool:
    if not date_str:
        return False
    if since_iso and date_str < since_iso:
        return False
    if until_iso and date_str > until_iso:
        return False
    return True


def normalize_roots(
    root_dir: pathlib.Path | str | None = None,
    roots: list[pathlib.Path | str] | None = None,
) -> list[pathlib.Path]:
    """Resolve and deduplicate one or more user-supplied workspace folders or direct git repo paths."""
    raw: list[pathlib.Path] = []
    if root_dir is not None:
        raw.append(pathlib.Path(root_dir))
    if roots:
        for r in roots:
            if r is not None and str(r).strip():
                raw.append(pathlib.Path(r))
    if not raw:
        raise ValueError("At least one --root or --roots path is required")

    resolved: list[pathlib.Path] = []
    seen_real: set[str] = set()
    for r in raw:
        rr = r.expanduser().resolve()
        if not rr.exists() or not rr.is_dir():
            raise FileNotFoundError(f"Workspace root does not exist or is not a directory: {rr}")
        real = os.path.realpath(rr)
        if real not in seen_real:
            seen_real.add(real)
            resolved.append(rr)
    return resolved


def parse_exclude_names(raw_excludes: list[str] | str | None) -> set[str]:
    out: set[str] = set()
    if not raw_excludes:
        return out
    items = [raw_excludes] if isinstance(raw_excludes, str) else list(raw_excludes)
    for item in items:
        for tok in str(item).split(","):
            clean = tok.strip().strip("/").lower()
            if clean:
                out.add(clean)
    return out


def detect_default_authors(root_dirs: pathlib.Path | list[pathlib.Path]) -> list[str]:
    """Read local/global git user.name and user.email when --authors is omitted."""
    dirs = [root_dirs] if isinstance(root_dirs, pathlib.Path) else list(root_dirs)
    tokens: list[str] = []
    for search_dir in dirs[:4]:
        for key in ("user.name", "user.email"):
            try:
                proc = subprocess.run(
                    ["git", "config", "--get", key],
                    cwd=str(search_dir),
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=10,
                    env=git_env(),
                    check=False,
                )
            except (subprocess.TimeoutExpired, OSError):
                continue
            val = proc.stdout.strip()
            if val and val.lower() not in [t.lower() for t in tokens]:
                tokens.append(val)
        if tokens:
            break
    return tokens


def parse_author_tokens(raw_authors: str | None, root_dirs: pathlib.Path | list[pathlib.Path]) -> list[str]:
    if raw_authors and raw_authors.strip():
        return [tok.strip().lower() for tok in raw_authors.split(",") if tok.strip()]
    detected = detect_default_authors(root_dirs)
    return [tok.lower() for tok in detected if tok.strip()]


def detect_github_owner_hint(author_tokens: list[str]) -> set[str]:
    """Infer GitHub owner handles from noreply emails or explicit tokens."""
    owners: set[str] = set()
    for tok in author_tokens:
        m = re.match(r"^(?:\d+\+)?([a-z0-9-]+)@users\.noreply\.github\.com$", tok)
        if m:
            owners.add(m.group(1).lower())
        elif "@" in tok:
            local = tok.split("@", 1)[0].strip().lower()
            if re.match(r"^[a-z0-9][a-z0-9-]{1,38}$", local):
                owners.add(local)
    return owners


def probe_gh_visibility(privacy_mode: str) -> dict[str, Any]:
    """Probe GitHub visibility via gh CLI when in auto mode; fail closed cleanly if unavailable."""
    if privacy_mode != "auto":
        return {
            "attempted": False,
            "available": False,
            "repo_map": {},
            "reason": f"skipped gh probe in --privacy {privacy_mode} mode",
        }
    try:
        proc = subprocess.run(
            ["gh", "repo", "list", "--limit", "200", "--json", "name,nameWithOwner,isPrivate,visibility"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=10,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return {
            "attempted": True,
            "available": False,
            "repo_map": {},
            "reason": "gh CLI unavailable; applied fail-closed conservative local classification",
        }

    if proc.returncode != 0:
        return {
            "attempted": True,
            "available": False,
            "repo_map": {},
            "reason": "gh CLI unauthenticated or offline; applied fail-closed conservative local classification",
        }

    try:
        rows = json.loads(proc.stdout)
        repo_map: dict[str, dict[str, Any]] = {}
        for row in rows:
            nwo = str(row.get("nameWithOwner", "")).lower()
            if nwo:
                repo_map[nwo] = {
                    "isPrivate": bool(row.get("isPrivate", True)),
                    "visibility": str(row.get("visibility", "PRIVATE")).upper(),
                }
        return {
            "attempted": True,
            "available": True,
            "repo_map": repo_map,
            "reason": f"verified {len(repo_map)} GitHub repositories via gh CLI",
        }
    except Exception:
        return {
            "attempted": True,
            "available": False,
            "repo_map": {},
            "reason": "failed to parse gh output; applied fail-closed conservative local classification",
        }


def is_within_root(path: pathlib.Path, resolved_root: pathlib.Path) -> bool:
    try:
        real = pathlib.Path(os.path.realpath(path))
        return real.is_relative_to(resolved_root)
    except Exception:
        return False


def discover_git_checkouts_multi(
    resolved_roots: list[pathlib.Path],
    exclude_names: set[str] | None = None,
    *,
    max_dirs: int = MAX_SCAN_DIRS,
    max_repos: int = MAX_DISCOVERED_REPOS,
    deadline_seconds: float = SCAN_DEADLINE_SECONDS,
) -> tuple[list[dict[str, Any]], list[dict[str, str]], int, list[dict[str, str]]]:
    """Discover git checkouts across 1..N roots (single repos or parent folders) with overlap, cycle, and deadline guardrails."""
    excludes = exclude_names or set()
    checkouts: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    seen_realpaths: set[str] = set()
    overlapping_deduped = 0
    dirs_visited = 0
    deadline = time.monotonic() + max(1.0, float(deadline_seconds))
    limit_hit = False

    for root_idx, resolved_root in enumerate(resolved_roots):
        if limit_hit:
            break
        seen_dir_inodes: set[tuple[int, int]] = set()

        def _on_walk_error(_err: OSError) -> None:
            warnings.append({
                "code": "unreadable_directory",
                "root_index": str(root_idx),
                "message": "Skipped unreadable directory during workspace traversal.",
            })

        for dirpath, dirnames, filenames in os.walk(resolved_root, followlinks=False, onerror=_on_walk_error):
            dirs_visited += 1
            if dirs_visited > max_dirs:
                warnings.append({
                    "code": "scan_dir_limit_reached",
                    "root_index": str(root_idx),
                    "message": f"Stopped workspace scan after visiting {max_dirs} directories.",
                })
                limit_hit = True
                dirnames[:] = []
                break
            if time.monotonic() > deadline:
                warnings.append({
                    "code": "scan_deadline_reached",
                    "root_index": str(root_idx),
                    "message": f"Stopped workspace scan after {deadline_seconds:.0f}s deadline.",
                })
                limit_hit = True
                dirnames[:] = []
                break

            cur = pathlib.Path(dirpath)
            try:
                cur_st = os.lstat(cur)
                if cur_st.st_ino != 0:
                    inode_key = (cur_st.st_dev, cur_st.st_ino)
                    if inode_key in seen_dir_inodes:
                        dirnames[:] = []
                        continue
                    seen_dir_inodes.add(inode_key)
            except OSError:
                dirnames[:] = []
                continue

            rel = cur.relative_to(resolved_root)
            depth = len(rel.parts)

            if depth > MAX_SCAN_DEPTH:
                dirnames[:] = []
                continue

            if not is_within_root(cur, resolved_root):
                skipped.append({"path": f"root[{root_idx}]:symlink", "reason": "symlink_escape_outside_root"})
                dirnames[:] = []
                continue

            if depth > 0 and cur.name.lower() in excludes:
                skipped.append({"path": f"root[{root_idx}]:excluded", "reason": "excluded_by_user"})
                dirnames[:] = []
                continue

            has_git_dir = ".git" in dirnames
            has_git_file = ".git" in filenames
            if has_git_dir or has_git_file:
                git_entry = cur / ".git"
                if git_entry.is_symlink() or not is_within_root(git_entry, resolved_root):
                    skipped.append({"path": f"root[{root_idx}]:git_symlink", "reason": "git_symlink_escape_outside_root"})
                else:
                    real_cur = os.path.realpath(cur)
                    if real_cur in seen_realpaths:
                        overlapping_deduped += 1
                    elif len(checkouts) >= max_repos:
                        warnings.append({
                            "code": "scan_repo_limit_reached",
                            "root_index": str(root_idx),
                            "message": f"Stopped repository discovery at cap ({max_repos} repositories).",
                        })
                        limit_hit = True
                        dirnames[:] = []
                        break
                    else:
                        seen_realpaths.add(real_cur)
                        checkouts.append({
                            "abs_path": cur,
                            "real_path": real_cur,
                            "root_dir": resolved_root,
                            "root_index": root_idx,
                            "rel_path": "." if str(rel) == "." else str(rel),
                            "depth": depth,
                            "git_kind": "worktree_file" if has_git_file else "git_dir",
                        })

            next_dirs = []
            for d in sorted(dirnames):
                if d in SKIP_DIRS:
                    continue
                if d.lower() in excludes:
                    skipped.append({"path": f"root[{root_idx}]:excluded", "reason": "excluded_by_user"})
                    continue
                cand = cur / d
                if cand.is_symlink():
                    skipped.append({"path": f"root[{root_idx}]:symlink", "reason": "symlink_dir_refused"})
                    continue
                next_dirs.append(d)
            dirnames[:] = next_dirs

    checkouts.sort(key=lambda r: (r["root_index"], r["rel_path"]))
    return checkouts, skipped, overlapping_deduped, warnings


def discover_git_checkouts(root_dir: pathlib.Path) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    checkouts, skipped, _, _ = discover_git_checkouts_multi([root_dir.resolve()])
    return checkouts, skipped


def extract_subsystem(norm_path: str) -> str:
    """Extract top-level code subsystem/module path (e.g., src/auth, crates/core, packages/api)."""
    p = norm_path.replace("\\", "/").strip("/")
    parts = [seg for seg in p.split("/") if seg and seg != "."]
    if len(parts) >= 3 and parts[0].lower() in SUBSYSTEM_CONTAINERS:
        return f"{parts[0]}/{parts[1]}"
    if len(parts) >= 2:
        return parts[0]
    return "(root)"


def parse_github_nwo(url: str) -> str | None:
    m = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?$", url.strip(), re.I)
    return m.group(1) if m else None


def _normalize_brace_rename(raw_path: str) -> str:
    """Replace git numstat `{old => new}` rename segments in strictly O(N) time."""
    if "{" not in raw_path or " => " not in raw_path:
        return raw_path
    out: list[str] = []
    pos = 0
    n = len(raw_path)
    while pos < n:
        open_idx = raw_path.find("{", pos)
        if open_idx == -1:
            out.append(raw_path[pos:])
            break
        close_idx = raw_path.find("}", open_idx + 1)
        if close_idx == -1:
            out.append(raw_path[pos:])
            break
        next_open = raw_path.find("{", open_idx + 1, close_idx)
        if next_open != -1:
            out.append(raw_path[pos:next_open])
            pos = next_open
            continue
        inner = raw_path[open_idx + 1 : close_idx]
        arrow_idx = inner.find(" => ")
        if arrow_idx == -1:
            out.append(raw_path[pos : close_idx + 1])
        else:
            out.append(raw_path[pos:open_idx])
            out.append(inner[arrow_idx + 4 :])
        pos = close_idx + 1
    return "".join(out)


def normalize_numstat_path(raw_path: str) -> str:
    p = raw_path.strip()
    if " => " in p:
        if "{" in p and "}" in p:
            p = _normalize_brace_rename(p)
        else:
            _, rhs = p.split(" => ", 1)
            if rhs:
                p = rhs
    return p.strip()


def classify_file_path(file_path: str, line_delta: int = 0) -> dict[str, Any]:
    norm = normalize_numstat_path(file_path).replace("\\", "/")
    parts = [seg for seg in norm.split("/") if seg]
    lower_parts = [seg.lower() for seg in parts]
    base = parts[-1] if parts else norm
    lower_base = base.lower()
    ext = pathlib.Path(lower_base).suffix

    is_lockfile = lower_base in LOCKFILE_NAMES
    is_minified = any(lower_base.endswith(suf) for suf in MINIFIED_SUFFIXES)
    is_vendored = any(seg in VENDORED_PATH_SEGMENTS for seg in lower_parts[:-1])
    is_data_dump = ext in DATA_DUMP_EXTENSIONS and line_delta > DATA_DUMP_LINE_THRESHOLD

    if lower_base == "dockerfile" or lower_base.startswith("dockerfile."):
        lang = "Docker"
    elif lower_base == "makefile" or lower_base.endswith(".mk"):
        lang = "Makefile"
    elif lower_base == "cmakelists.txt":
        lang = "CMake"
    else:
        lang = EXT_TO_LANGUAGE.get(ext, "Other")

    is_doc = ext in DOC_EXTENSIONS or lower_base in ("readme", "changelog", "license")
    is_test = bool(TEST_PATH_RE.search(norm))
    is_excluded = is_lockfile or is_minified or is_vendored or is_data_dump
    is_code = not is_excluded
    is_programming = is_code and lang in PROGRAMMING_LANGUAGES

    return {
        "path": norm,
        "language": lang,
        "is_code": is_code,
        "is_programming": is_programming,
        "is_doc": is_doc,
        "is_test": is_test,
        "is_excluded": is_excluded,
        "is_data_dump": is_data_dump,
    }


def detect_orchestration_markers(subject: str, body: str, paths: list[str]) -> list[str]:
    markers: set[str] = set()
    combined = f"{subject}\n{body}"
    for tag, pat in ORCHESTRATION_SUBJECT_PATTERNS:
        if pat.search(combined):
            markers.add(tag)
    for p in paths:
        for tag, pat in ORCHESTRATION_PATH_PATTERNS:
            if pat.search(p):
                markers.add(tag)
    return sorted(markers)


def inspect_repo_metadata(
    entry: dict[str, Any],
    resolved_root: pathlib.Path,
    gh_info: dict[str, Any],
    owner_hints: set[str],
    privacy_mode: str,
) -> dict[str, Any]:
    repo_path: pathlib.Path = entry["abs_path"]
    rel_path: str = entry["rel_path"]
    root_index: int = int(entry.get("root_index", 0))
    leaf_name = resolved_root.name if rel_path == "." else pathlib.Path(rel_path).name

    # Validate readable/non-corrupted git repository first (fail gracefully instead of crashing!)
    git_dir_res = run_git(repo_path, ["rev-parse", "--git-dir"], timeout=15)
    if git_dir_res.returncode != 0 or not git_dir_res.stdout.strip():
        return {
            "corrupted": True,
            "error_reason": "corrupted_or_unreadable_git_dir",
            "root_index": root_index,
            "rel_path": rel_path,
            "abs_path": str(repo_path),
            "repo_name": leaf_name,
        }

    common_res = run_git(repo_path, ["rev-parse", "--path-format=absolute", "--git-common-dir"], timeout=15)
    if common_res.returncode == 0 and common_res.stdout.strip():
        common_dir = os.path.realpath(common_res.stdout.strip())
    else:
        common_dir = os.path.realpath(repo_path / ".git")
    common_dir_hash = hashlib.sha256(common_dir.encode("utf-8")).hexdigest()[:12]

    shallow_res = run_git(repo_path, ["rev-parse", "--is-shallow-repository"], timeout=10)
    is_shallow = shallow_res.returncode == 0 and shallow_res.stdout.strip().lower() == "true"

    head_exists_res = run_git(repo_path, ["rev-parse", "--verify", "HEAD"], timeout=10)
    has_head = head_exists_res.returncode == 0
    is_detached_head = False
    if has_head:
        sym_res = run_git(repo_path, ["symbolic-ref", "-q", "HEAD"], timeout=10)
        is_detached_head = sym_res.returncode != 0

    rem_res = run_git(repo_path, ["remote", "-v"], timeout=15)
    remotes: dict[str, str] = {}
    if rem_res.returncode == 0:
        for line in rem_res.stdout.splitlines():
            toks = line.split()
            if len(toks) >= 2 and toks[0] not in remotes:
                remotes[toks[0]] = toks[1]

    origin_url = remotes.get("origin", "")
    upstream_url = remotes.get("upstream", "")
    origin_nwo = parse_github_nwo(origin_url) if origin_url else None
    upstream_nwo = parse_github_nwo(upstream_url) if upstream_url else None

    is_worktree = entry["git_kind"] == "worktree_file"
    canonical_repo = leaf_name
    if is_worktree:
        cpath = pathlib.Path(common_dir)
        if cpath.name == ".git":
            try:
                crel = cpath.parent.relative_to(resolved_root)
                canonical_repo = resolved_root.name if str(crel) == "." else str(crel)
            except ValueError:
                canonical_repo = cpath.parent.name
    elif rel_path != ".":
        canonical_repo = rel_path

    has_license = any((repo_path / fn).is_file() for fn in ("LICENSE", "LICENSE.md", "LICENSE.txt"))

    origin_owner = origin_nwo.split("/")[0].lower() if origin_nwo and "/" in origin_nwo else None
    is_upstream_fork = bool(upstream_nwo) or (
        bool(origin_owner) and bool(owner_hints) and origin_owner not in owner_hints
    )

    # Determine visibility (fail-closed!)
    if is_upstream_fork:
        visibility = "upstream_oss"
        visibility_reason = f"upstream_fork:{upstream_nwo or origin_nwo or 'third_party'}"
        is_owned_repo = False
    else:
        is_owned_repo = True
        if privacy_mode == "strict":
            visibility = "private_or_unverified"
            visibility_reason = "strict_privacy_mode"
        elif privacy_mode == "internal":
            visibility = "internal_unredacted"
            visibility_reason = "internal_privacy_mode"
        elif privacy_mode == "local":
            visibility = "local_unredacted"
            visibility_reason = "local_privacy_mode"
        else:
            gh_map = gh_info.get("repo_map", {})
            if gh_info.get("available") and origin_nwo and origin_nwo.lower() in gh_map:
                if not gh_map[origin_nwo.lower()]["isPrivate"]:
                    visibility = "public_verified"
                    visibility_reason = f"gh_verified_public:{origin_nwo}"
                else:
                    visibility = "private_or_unverified"
                    visibility_reason = f"gh_verified_private:{origin_nwo}"
            elif origin_nwo and has_license:
                visibility = "public_local_evidence"
                visibility_reason = f"remote_with_license:{origin_nwo}"
            else:
                visibility = "private_or_unverified"
                visibility_reason = "unverified_fail_closed"

    base_name = pathlib.Path(canonical_repo).name
    return {
        "corrupted": False,
        "root_index": root_index,
        "repo_name": leaf_name,
        "canonical_key": common_dir_hash,
        "canonical_repo": canonical_repo,
        "base_name": base_name,
        "rel_path": rel_path,
        "abs_path": str(repo_path),
        "common_dir_hash": common_dir_hash,
        "is_worktree": is_worktree,
        "is_shallow": is_shallow,
        "is_detached_head": is_detached_head,
        "has_head": has_head,
        "origin_nwo": origin_nwo,
        "upstream_nwo": upstream_nwo,
        "has_license": has_license,
        "is_owned_repo": is_owned_repo,
        "visibility": visibility,
        "visibility_reason": visibility_reason,
    }


def strip_rust_inline_tests(text: str) -> str:
    """Exclude inline #[cfg(test)] modules from production code-level complexity metrics."""
    lines = text.splitlines()
    out: list[str] = []
    skipping = False
    brace_depth = 0
    saw_open = False
    for line in lines:
        if not skipping and RUST_CFG_TEST_RE.match(line):
            skipping = True
            brace_depth = 0
            saw_open = False
            continue
        if skipping:
            opens = line.count("{")
            closes = line.count("}")
            if opens > 0:
                saw_open = True
            brace_depth += opens - closes
            if saw_open and brace_depth <= 0:
                skipping = False
            continue
        out.append(line)
    return "\n".join(out)


def _read_bounded_json_file(target: pathlib.Path, max_bytes: int) -> Any | None:
    """Safely read a bounded regular non-symlink JSON file with O_NOFOLLOW."""
    if target.is_symlink():
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(target), flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            return None
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                return None
            chunks.append(chunk)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        return json.loads(b"".join(chunks).decode("utf-8", errors="replace"))
    except Exception:
        return None


MAX_GRAPH_OWNER_JSON_BYTES = 16 * 1024
CODE_GRAPH_CANDIDATES = (
    (".crew", "graph.json", "crew-graph"),
    (".propellerhead-graph", "graph.json", "propeller-graph"),
    ("rustygraphify-out", "graph.json", "rustygraphify"),
)
GRAPH_OWNER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def read_crew_graph_owner(env: dict[str, str] | None = None) -> dict[str, Any]:
    """Fail-closed reader for $CREW_CONFIG_DIR/graph-owner.json (Option A ownership contract)."""
    eff_env = env if env is not None else os.environ
    raw_cfg = (eff_env.get("CREW_CONFIG_DIR") or "").strip()
    if raw_cfg:
        cfg_dir = pathlib.Path(raw_cfg)
    else:
        home_str = (eff_env.get("HOME") or eff_env.get("USERPROFILE") or "").strip()
        cfg_dir = (pathlib.Path(home_str) if home_str else pathlib.Path.home()) / ".config" / "crew"

    owner_path = cfg_dir / "graph-owner.json"
    default_res: dict[str, Any] = {
        "exists": False,
        "owner": None,
        "owned_by_flashmob": False,
        "owner_file": "$CREW_CONFIG_DIR/graph-owner.json",
        "delegate_command": "crew-graph build --json --owner pacemaker --respect-owner",
    }

    # Refuse symlinked config directory or graph-owner.json leaf
    if cfg_dir.is_symlink() or cfg_dir.parent.is_symlink() or owner_path.is_symlink():
        return {**default_res, "refused_symlink": True}

    parsed = _read_bounded_json_file(owner_path, MAX_GRAPH_OWNER_JSON_BYTES)
    if not isinstance(parsed, dict):
        return default_res

    raw_owner = parsed.get("owner")
    owner = raw_owner.strip() if isinstance(raw_owner, str) and GRAPH_OWNER_ID_RE.match(raw_owner.strip()) else None
    owned_by_flashmob = owner == "crew-flashmob"
    return {
        "exists": True,
        "owner": owner,
        "owned_by_flashmob": owned_by_flashmob,
        "owner_file": "$CREW_CONFIG_DIR/graph-owner.json",
        "delegate_command": (
            "crew-flashmob graph build"
            if owned_by_flashmob
            else "crew-graph build --json --owner pacemaker --respect-owner"
        ),
    }


def _safe_int_metric(val: Any) -> int:
    if isinstance(val, bool):
        return 0
    if isinstance(val, int):
        return max(0, val)
    if isinstance(val, float) and math.isfinite(val):
        return max(0, int(val))
    return 0


def ingest_existing_trust_artifacts(repo_path: pathlib.Path) -> dict[str, Any]:
    """Read-only bounded ingestion of .neckbeard.json and code-graph JSON artifacts (never mutates).

    Graph discovery precedence (Option A):
      1. .crew/graph.json                (crew.code-graph.v1)
      2. .propellerhead-graph/graph.json (propellerhead.code-graph.v1, read-only legacy fallback)
      3. rustygraphify-out/graph.json    (read-only legacy fallback)
    """
    result: dict[str, Any] = {
        "neckbeard_ledger_ingested": False,
        "neckbeard_trust_boundaries": 0,
        "neckbeard_invariants": 0,
        "graph_artifact_ingested": False,
        "graph_nodes": 0,
        "graph_edges": 0,
        "graph_directed_edges": 0,
        "graph_source": None,
        "graph_schema": None,
        "graph_owner": None,
        "graph_path_rel": None,
    }
    nb_path = repo_path / ".neckbeard.json"
    nb = _read_bounded_json_file(nb_path, MAX_NECKBEARD_JSON_BYTES)
    if isinstance(nb, dict):
        result["neckbeard_ledger_ingested"] = True
        tb = nb.get("trustBoundaries") or nb.get("trust_boundaries") or nb.get("boundaries") or []
        inv = nb.get("invariants") or nb.get("checks") or nb.get("rules") or []
        result["neckbeard_trust_boundaries"] = len(tb) if isinstance(tb, list) else (int(tb) if isinstance(tb, int) else 0)
        result["neckbeard_invariants"] = len(inv) if isinstance(inv, list) else (int(inv) if isinstance(inv, int) else 0)

    for dir_name, file_name, default_source in CODE_GRAPH_CANDIDATES:
        g_dir = repo_path / dir_name
        if g_dir.is_symlink():
            continue
        g_path = g_dir / file_name
        g = _read_bounded_json_file(g_path, MAX_GRAPH_JSON_BYTES)
        if not isinstance(g, dict):
            continue

        schema = g.get("schema") if isinstance(g.get("schema"), str) else None
        raw_owner = g.get("owner")
        owner = raw_owner.strip() if isinstance(raw_owner, str) and GRAPH_OWNER_ID_RE.match(raw_owner.strip()) else None

        if (schema and schema.startswith("crew.")) or dir_name == ".crew":
            source = "crew-graph"
        elif (schema and schema.startswith("propellerhead.")) or dir_name == ".propellerhead-graph":
            source = "propeller-graph"
        else:
            source = default_source

        nodes = g.get("nodes")
        edges = g.get("edges") if g.get("edges") is not None else g.get("links")
        summary = g.get("summary") if isinstance(g.get("summary"), dict) else {}
        stats = g.get("stats") if isinstance(g.get("stats"), dict) else {}

        if isinstance(nodes, list):
            node_count = len(nodes)
        else:
            node_count = _safe_int_metric(
                summary.get("nodeCount")
                if summary.get("nodeCount") is not None
                else summary.get("node_count")
                if summary.get("node_count") is not None
                else stats.get("nodeCount")
                if stats.get("nodeCount") is not None
                else stats.get("node_count")
                if stats.get("node_count") is not None
                else g.get("nodeCount")
                if g.get("nodeCount") is not None
                else g.get("node_count", 0)
            )

        if isinstance(edges, list):
            edge_count = len(edges)
            directed_edges = sum(
                1
                for e in edges
                if isinstance(e, dict)
                and (
                    (isinstance(e.get("from"), str) and bool(e.get("from").strip()) and isinstance(e.get("to"), str) and bool(e.get("to").strip()))
                    or (isinstance(e.get("source"), str) and bool(e.get("source").strip()) and isinstance(e.get("target"), str) and bool(e.get("target").strip()))
                )
            )
        else:
            edge_count = _safe_int_metric(
                summary.get("edgeCount")
                if summary.get("edgeCount") is not None
                else summary.get("edge_count")
                if summary.get("edge_count") is not None
                else stats.get("edgeCount")
                if stats.get("edgeCount") is not None
                else stats.get("edge_count")
                if stats.get("edge_count") is not None
                else g.get("edgeCount")
                if g.get("edgeCount") is not None
                else g.get("edge_count", 0)
            )
            directed_edges = 0

        result["graph_artifact_ingested"] = True
        result["graph_nodes"] = node_count
        result["graph_edges"] = edge_count
        result["graph_directed_edges"] = directed_edges
        result["graph_source"] = source
        result["graph_schema"] = schema
        result["graph_owner"] = owner
        result["graph_path_rel"] = f"{dir_name}/{file_name}"
        break

    return result


def analyze_production_file_complexity(text: str, lang: str) -> dict[str, int]:
    """Compute lightweight deterministic structural complexity & trust-boundary proxy metrics on a single production file."""
    body = strip_rust_inline_tests(text) if lang == "Rust" else text
    lines = body.splitlines()
    non_empty = 0
    decisions = 0
    functions = 0
    deep_nested = 0
    systems_ops = 0
    shell_false = 0
    shell_true = 0
    unsafe_unwrap = 0

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        non_empty += 1
        if len(line) > MAX_COMPLEXITY_LINE_LENGTH:
            continue
        leading_spaces = len(line) - len(line.lstrip(" "))
        leading_tabs = len(line) - len(line.lstrip("\t"))
        if leading_spaces >= 16 or leading_tabs >= 4:
            deep_nested += 1
        if FUNC_DEF_RE.search(line):
            functions += 1
        decisions += len(DECISION_TOKEN_RE.findall(stripped))
        systems_ops += len(SYSTEMS_OPS_RE.findall(stripped))
        shell_false += len(SHELL_FALSE_RE.findall(stripped))
        shell_true += len(SHELL_TRUE_RE.findall(stripped))
        unsafe_unwrap += len(UNSAFE_UNWRAP_RE.findall(stripped))

    return {
        "prod_lines": non_empty,
        "decisions": decisions,
        "functions": functions,
        "deep_nested_lines": deep_nested,
        "systems_ops": systems_ops,
        "shell_false_guards": shell_false,
        "shell_true_calls": shell_true,
        "unsafe_or_unwrap_hits": unsafe_unwrap,
    }


def _read_exact(stream: Any, nbytes: int) -> bytes:
    """Read exact byte count from a binary stream without short-read truncation."""
    if nbytes <= 0:
        return b""
    chunks: list[bytes] = []
    remaining = nbytes
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def snapshot_live_head(repo_path: pathlib.Path) -> dict[str, Any]:
    """Snapshot committed tracked blobs at HEAD via git cat-file --batch for surviving LOC, complexity, and debt hotspots."""
    ls_res = run_git(repo_path, ["ls-tree", "-r", "-l", "-z", "HEAD"], timeout=30)
    empty_cx = {
        "prod_files_analyzed": 0,
        "prod_non_empty_lines": 0,
        "decisions": 0,
        "functions": 0,
        "deep_nested_lines": 0,
        "systems_ops": 0,
        "shell_false_guards": 0,
        "shell_true_calls": 0,
        "unsafe_or_unwrap_hits": 0,
        "ci_or_contract_files": 0,
    }
    trust_artifacts = ingest_existing_trust_artifacts(repo_path)
    if ls_res.returncode != 0 or not ls_res.stdout:
        return {
            "tracked_files": 0,
            "binary_files": 0,
            "programming_code_lines": 0,
            "code_lines": 0,
            "total_lines": 0,
            "by_language": {},
            "code_complexity": empty_cx,
            "trust_artifacts": trust_artifacts,
            "ci_workflow_files": 0,
            "md_files": 0,
            "prod_source_files": 0,
            "oversized_candidates": [],
            "live_prod_files": {},
            "has_maestro_files": False,
        }

    tracked_files = 0
    binary_files = 0
    programming_code_lines = 0
    code_lines = 0
    total_lines = 0
    ci_workflow_files = 0
    md_files = 0
    prod_source_files = 0
    has_maestro_files = False
    oversized_candidates: list[dict[str, Any]] = []
    live_prod_files: dict[str, dict[str, Any]] = {}
    by_lang: dict[str, dict[str, int]] = {}
    cx = dict(empty_cx)

    readable_entries: list[tuple[str, int, str]] = []
    for rec in ls_res.stdout.split("\x00"):
        if not rec or "\t" not in rec:
            continue
        meta_part, rel = rec.split("\t", 1)
        toks = meta_part.split()
        if len(toks) < 4:
            continue
        mode, obj_type, oid, size_str = toks[0], toks[1], toks[2], toks[3]
        # Only inspect regular file blobs (skip symlinks 120000 and submodules 160000)
        if obj_type != "blob" or mode not in ("100644", "100755"):
            continue
        # Never read raw bytes from .ai-audit/ (especially .ai-audit/blobs/) even if committed
        rel_parts_lower = [seg.lower() for seg in rel.replace("\\", "/").split("/") if seg]
        if ".ai-audit" in rel_parts_lower:
            continue
        blob_size = int(size_str) if size_str.isdigit() else 0
        if MAESTRO_TRACKED_PATH_RE.search(rel):
            has_maestro_files = True
        if CI_WORKFLOW_PATH_RE.search(rel):
            ci_workflow_files += 1
        if blob_size > MAX_LIVE_BLOB_READ_BYTES:
            tracked_files += 1
            binary_files += 1
            continue
        readable_entries.append((oid, blob_size, rel))

    if readable_entries:
        cmd = [
            "git",
            "-c", "core.fsmonitor=false",
            "-c", "core.untrackedCache=false",
            "-c", "core.quotePath=false",
            "-C", str(repo_path),
            "cat-file", "--batch",
        ]
        proc: subprocess.Popen[bytes] | None = None
        feeder: threading.Thread | None = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=git_env(),
            )
            assert proc.stdin is not None and proc.stdout is not None

            def _feed_oids(pipe: Any, entries: list[tuple[str, int, str]]) -> None:
                try:
                    for oid_val, _, _ in entries:
                        pipe.write(f"{oid_val}\n".encode("ascii"))
                    pipe.flush()
                except OSError:
                    pass
                finally:
                    try:
                        pipe.close()
                    except OSError:
                        pass

            feeder = threading.Thread(target=_feed_oids, args=(proc.stdin, readable_entries), daemon=True)
            feeder.start()

            for _, _, rel in readable_entries:
                header = proc.stdout.readline()
                if not header:
                    break
                hparts = header.decode("ascii", errors="replace").strip().split()
                if len(hparts) < 2 or hparts[1] == "missing":
                    continue
                if len(hparts) < 3 or not hparts[2].isdigit():
                    continue
                size = int(hparts[2])
                raw = _read_exact(proc.stdout, size)
                # Consume trailing LF emitted by git cat-file --batch after each object
                _read_exact(proc.stdout, 1)

                tracked_files += 1
                if b"\x00" in raw[:4096]:
                    binary_files += 1
                    continue
                line_count = raw.count(b"\n") + (1 if raw and not raw.endswith(b"\n") else 0)
                total_lines += line_count
                info = classify_file_path(rel, line_count)
                if CI_CONTRACT_PATH_RE.search(rel):
                    cx["ci_or_contract_files"] += 1
                if info["is_code"]:
                    code_lines += line_count
                    if pathlib.Path(rel.lower()).suffix == ".md":
                        md_files += 1
                    lang = info["language"]
                    bucket = by_lang.setdefault(lang, {"files": 0, "code_lines": 0, "programming": int(info["is_programming"])})
                    bucket["files"] += 1
                    bucket["code_lines"] += line_count
                    if info["is_programming"]:
                        programming_code_lines += line_count
                        if not info["is_test"]:
                            prod_source_files += 1
                            if len(raw) <= MAX_COMPLEXITY_BLOB_BYTES:
                                fcx = analyze_production_file_complexity(raw.decode("utf-8", errors="replace"), lang)
                                cx["prod_files_analyzed"] += 1
                                cx["prod_non_empty_lines"] += fcx["prod_lines"]
                                cx["decisions"] += fcx["decisions"]
                                cx["functions"] += fcx["functions"]
                                cx["deep_nested_lines"] += fcx["deep_nested_lines"]
                                cx["systems_ops"] += fcx["systems_ops"]
                                cx["shell_false_guards"] += fcx["shell_false_guards"]
                                cx["shell_true_calls"] += fcx["shell_true_calls"]
                                cx["unsafe_or_unwrap_hits"] += fcx["unsafe_or_unwrap_hits"]
                                prod_lines_n = int(fcx["prod_lines"])
                                fns_n = int(fcx["functions"])
                                deep_n = int(fcx["deep_nested_lines"])
                                dec_n = int(fcx["decisions"])
                                live_prod_files[info["path"]] = {
                                    "language": lang,
                                    "subsystem": extract_subsystem(info["path"]),
                                    "prod_lines": prod_lines_n,
                                    "decisions": dec_n,
                                    "functions": fns_n,
                                    "deep_nested_lines": deep_n,
                                    "deep_nesting_rate_pct": round(100.0 * deep_n / max(1, prod_lines_n), 2) if prod_lines_n > 0 else 0.0,
                                    "decision_density_per_kloc": round(1000.0 * dec_n / max(1, prod_lines_n), 2) if prod_lines_n > 0 else 0.0,
                                    "avg_lines_per_function": round(prod_lines_n / max(1, fns_n), 2) if fns_n > 0 else float(prod_lines_n),
                                    "shell_true_calls": int(fcx["shell_true_calls"]),
                                    "unsafe_or_unwrap_hits": int(fcx["unsafe_or_unwrap_hits"]),
                                }
                                if prod_lines_n > OVERSIZED_FILE_LINE_THRESHOLD:
                                    oversized_candidates.append({
                                        "file": rel,
                                        "prod_lines": prod_lines_n,
                                        "language": lang,
                                    })
        except OSError:
            pass
        finally:
            if feeder is not None:
                feeder.join(timeout=5)
            if proc is not None:
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)

    return {
        "tracked_files": tracked_files,
        "binary_files": binary_files,
        "programming_code_lines": programming_code_lines,
        "code_lines": code_lines,
        "total_lines": total_lines,
        "by_language": by_lang,
        "code_complexity": cx,
        "trust_artifacts": trust_artifacts,
        "ci_workflow_files": ci_workflow_files,
        "md_files": md_files,
        "prod_source_files": prod_source_files,
        "oversized_candidates": oversized_candidates,
        "live_prod_files": live_prod_files,
        "has_maestro_files": has_maestro_files,
    }


def parse_repo_commits(
    meta: dict[str, Any],
    cutoff_iso: str | None,
) -> dict[str, Any]:
    repo_path = pathlib.Path(meta["abs_path"])
    # Check if repo has any commits (handles empty repos / unborn HEAD gracefully)
    head_check = run_git(repo_path, ["rev-parse", "--verify", "HEAD"], timeout=15)
    if head_check.returncode != 0:
        return {"meta": meta, "commits": [], "live": snapshot_live_head(repo_path), "empty": True}

    fmt = "%x1e%H%x1f%P%x1f%an%x1f%ae%x1f%aI%x1f%s%x1f%b%x1d"
    # Include both --all and HEAD so detached-HEAD commits not on a named branch are captured cleanly
    cmd = ["log", "--all", "HEAD", f"--format={fmt}", "--numstat"]
    if cutoff_iso:
        cmd.append(f"--before={cutoff_iso}")

    res = run_git(repo_path, cmd, timeout=GIT_TIMEOUT_SECONDS)
    if res.returncode != 0:
        return {
            "meta": meta,
            "commits": [],
            "live": snapshot_live_head(repo_path),
            "empty": True,
            "warning": "git_log_failed_gracefully_skipped",
        }

    commits: list[dict[str, Any]] = []
    records = res.stdout.split("\x1e")
    for rec in records:
        if not rec.strip():
            continue
        if "\x1d" not in rec:
            continue
        header_part, numstat_part = rec.split("\x1d", 1)
        fields = header_part.split("\x1f")
        if len(fields) < 7:
            continue
        sha, parents_str, author_name, author_email, author_iso, subject, body = fields[:7]
        sha = sha.strip()
        if not sha:
            continue
        parents = [p for p in parents_str.strip().split() if p]
        is_merge = len(parents) > 1

        # Parse local date, ISO week & hour from author ISO string (e.g., 2026-03-14T15:22:01-05:00)
        date_str = author_iso[:10]
        month_str = author_iso[:7]
        week_str = ""
        hour_int = 0
        weekday_int = 0
        try:
            dt = datetime.datetime.fromisoformat(author_iso.replace("Z", "+00:00"))
            hour_int = dt.hour
            weekday_int = dt.weekday()
            date_str = dt.strftime("%Y-%m-%d")
            month_str = dt.strftime("%Y-%m")
            iso_year, iso_week, _ = dt.isocalendar()
            week_str = f"{iso_year}-W{iso_week:02d}"
        except Exception:
            try:
                d_fallback = datetime.date.fromisoformat(date_str)
                iso_year, iso_week, _ = d_fallback.isocalendar()
                week_str = f"{iso_year}-W{iso_week:02d}"
            except Exception:
                week_str = f"{month_str}-W00"

        co_authors = [m.group(1).strip() for m in CO_AUTHOR_RE.finditer(body)]
        has_ai_co_author = any(AI_TRAILER_HINT_RE.search(ca) for ca in co_authors)
        reverted_shas = [m.group(1).lower() for m in REVERT_COMMIT_REF_RE.finditer(body)]

        prog_ins = 0
        prog_del = 0
        code_ins = 0
        code_del = 0
        tot_ins = 0
        tot_del = 0
        excluded_ins = 0
        excluded_del = 0
        data_dumps = 0
        files_touched = 0
        test_files_touched = 0
        doc_files_touched = 0
        prod_source_files_touched = 0
        touched_dirs: set[str] = set()
        touched_paths: list[str] = []
        touched_files: list[dict[str, Any]] = []
        prod_file_deltas: dict[str, dict[str, int]] = {}
        code_subsystems: set[str] = set()
        all_subsystems: set[str] = set()
        lang_ins: dict[str, int] = collections.defaultdict(int)

        for line in numstat_part.splitlines():
            if not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            raw_ins, raw_del, raw_path = parts[0], parts[1], "\t".join(parts[2:])
            files_touched += 1
            norm_path = normalize_numstat_path(raw_path)
            touched_paths.append(norm_path)
            parent_dir = str(pathlib.PurePosixPath(norm_path).parent)
            touched_dirs.add(parent_dir)
            sub = extract_subsystem(norm_path)
            all_subsystems.add(sub)
            if raw_ins == "-" or raw_del == "-":
                # binary file
                touched_files.append({
                    "path": norm_path,
                    "ins": 0,
                    "del": 0,
                    "is_programming": False,
                    "is_test": bool(TEST_PATH_RE.search(norm_path)),
                    "is_excluded": True,
                })
                continue
            try:
                ins_n = int(raw_ins)
                del_n = int(raw_del)
            except ValueError:
                continue
            tot_ins += ins_n
            tot_del += del_n
            finfo = classify_file_path(norm_path, ins_n + del_n)
            if finfo["is_test"]:
                test_files_touched += 1
            if finfo["is_doc"]:
                doc_files_touched += 1
            if finfo["is_data_dump"]:
                data_dumps += 1
            if finfo["is_excluded"]:
                excluded_ins += ins_n
                excluded_del += del_n
            else:
                code_ins += ins_n
                code_del += del_n
                code_subsystems.add(sub)
                if finfo["is_programming"]:
                    prog_ins += ins_n
                    prog_del += del_n
                    lang_ins[finfo["language"]] += ins_n
                    if not finfo["is_test"]:
                        prod_source_files_touched += 1
                        if not finfo["is_doc"]:
                            pfd = prod_file_deltas.setdefault(finfo["path"], {"ins": 0, "del": 0})
                            pfd["ins"] += ins_n
                            pfd["del"] += del_n
            touched_files.append({
                "path": finfo["path"],
                "ins": ins_n,
                "del": del_n,
                "is_programming": finfo["is_programming"],
                "is_test": finfo["is_test"],
                "is_excluded": finfo["is_excluded"],
            })

        orch_markers = detect_orchestration_markers(subject, body, touched_paths)
        commit_subsystems = sorted(code_subsystems or all_subsystems)

        commits.append({
            "sha": sha,
            "is_merge": is_merge,
            "author_name": author_name.strip(),
            "author_email": author_email.strip().lower(),
            "author_iso": author_iso.strip(),
            "date": date_str,
            "week": week_str,
            "month": month_str,
            "hour": hour_int,
            "weekday": weekday_int,
            "is_revert": bool(REVERT_RE.search(subject)),
            "reverted_shas": reverted_shas,
            "has_ai_co_author": has_ai_co_author,
            "orchestration_markers": orch_markers,
            "prog_ins": prog_ins,
            "prog_del": prog_del,
            "code_ins": code_ins,
            "code_del": code_del,
            "tot_ins": tot_ins,
            "tot_del": tot_del,
            "excluded_ins": excluded_ins,
            "excluded_del": excluded_del,
            "data_dumps": data_dumps,
            "files_touched": files_touched,
            "test_files_touched": test_files_touched,
            "doc_files_touched": doc_files_touched,
            "prod_source_files_touched": prod_source_files_touched,
            "distinct_dirs": len(touched_dirs),
            "subsystems": commit_subsystems,
            "is_vertical_slice": (prod_source_files_touched > 0 and test_files_touched > 0),
            "lang_ins": dict(lang_ins),
            "touched_files": touched_files,
            "prod_file_deltas": prod_file_deltas,
        })

    live = snapshot_live_head(repo_path) if not meta["is_worktree"] else None
    return {"meta": meta, "commits": commits, "live": live, "empty": len(commits) == 0}


def classify_commit_author(
    commit: dict[str, Any],
    author_tokens: list[str],
    is_owned_repo: bool,
    all_authors: bool = False,
) -> str:
    """Return 'solo_human', 'owned_agent', or 'third_party'."""
    aname = commit["author_name"].lower()
    aemail = commit["author_email"].lower()

    if EXTERNAL_BOT_RE.search(aname) or EXTERNAL_BOT_RE.search(aemail):
        return "third_party"

    if all_authors:
        if is_owned_repo and (AGENT_AUTHOR_HINT_RE.search(aname) or AGENT_AUTHOR_HINT_RE.search(aemail)):
            return "owned_agent"
        return "solo_human"

    for tok in author_tokens:
        if tok and (tok == aname or tok == aemail or tok in aemail or tok in aname):
            return "solo_human"

    if is_owned_repo and (AGENT_AUTHOR_HINT_RE.search(aname) or AGENT_AUTHOR_HINT_RE.search(aemail)):
        return "owned_agent"

    return "third_party"


def assign_public_display_names(
    repo_results: list[dict[str, Any]],
) -> tuple[dict[str, str], list[str]]:
    """Assign deterministic leak-free public display names keyed by canonical_key (git object store)."""
    canonical_map: dict[str, dict[str, Any]] = {}
    for res in repo_results:
        meta = res["meta"]
        ckey = meta["canonical_key"]
        if ckey not in canonical_map or (canonical_map[ckey]["meta"]["is_worktree"] and not meta["is_worktree"]):
            canonical_map[ckey] = res

    display_names: dict[str, str] = {}
    private_real_names: list[str] = []
    used_public_names: collections.Counter[str] = collections.Counter()
    private_idx = 0

    ordered_keys = sorted(
        canonical_map.keys(),
        key=lambda k: (canonical_map[k]["meta"]["root_index"], canonical_map[k]["meta"]["canonical_repo"], k),
    )

    for ckey in ordered_keys:
        res = canonical_map[ckey]
        meta = res["meta"]
        if meta["visibility"] in (
            "public_verified",
            "public_local_evidence",
            "internal_unredacted",
            "local_unredacted",
            "upstream_oss",
        ):
            base = meta["base_name"]
            used_public_names[base.lower()] += 1
            if used_public_names[base.lower()] > 1:
                display_names[ckey] = f"{base} ({used_public_names[base.lower()]})"
            else:
                display_names[ckey] = base
        else:
            private_idx += 1
            live = res.get("live") or {}
            by_lang = live.get("by_language") or {}
            prog_langs = [
                (lang, info["code_lines"])
                for lang, info in by_lang.items()
                if info.get("programming")
            ]
            prog_langs.sort(key=lambda kv: (-kv[1], kv[0]))
            primary_lang = prog_langs[0][0] if prog_langs else "Code"
            display_names[ckey] = f"Private Project {private_idx:02d} ({primary_lang})"
            if meta["base_name"] and len(meta["base_name"]) >= 3:
                private_real_names.append(meta["base_name"])
            if meta["repo_name"] and len(meta["repo_name"]) >= 3 and meta["repo_name"] not in private_real_names:
                private_real_names.append(meta["repo_name"])

    return display_names, sorted(set(private_real_names))


SCHEMA_AND_TOOL_VOCAB = frozenset({
    "crew", "maestro", "pacemaker", "cursor", "claude", "codex", "copilot", "aider", "antigravity",
    "gemini", "grok", "opencode", "vibes", "data", "core", "docs", "test", "tests",
    "code", "repo", "repos", "app", "apps", "api", "cli", "web", "tool", "tools",
    "agent", "agents", "work", "time", "line", "lines", "file", "files", "meta",
    "auto", "open", "strict", "internal", "rust", "python", "node", "json", "html", "local",
    "pass", "fail", "none", "true", "false", "solo", "fork", "forks", "owned",
})


def _iter_string_values(obj: Any, *, max_nodes: int = MAX_WALK_NODES) -> list[str]:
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


def assert_zero_privacy_leaks(
    telemetry: dict[str, Any],
    private_real_names: list[str],
    root_dirs: pathlib.Path | list[pathlib.Path],
    privacy_mode: str = "auto",
) -> list[str]:
    """Fail-closed leak check: enforce zero private repo names/paths in auto|strict, and zero $HOME/root paths in internal."""
    serialized = json.dumps(telemetry, ensure_ascii=False)
    leaks: list[str] = []

    if privacy_mode in ("auto", "strict", "internal"):
        roots_list = [root_dirs] if isinstance(root_dirs, pathlib.Path) else list(root_dirs)
        for rdir in roots_list:
            for cand in {str(rdir.resolve()), os.path.realpath(rdir)}:
                if len(cand) > 3 and cand in serialized:
                    leaks.append(f"workspace_root_path:{cand}")

        home_str = str(pathlib.Path.home())
        if len(home_str) > 3 and home_str in serialized:
            leaks.append("home_directory_path")

    # Secret-pattern check applies across ALL privacy modes (consistent with vibes_correlate & bus_factor)
    all_str_values = _iter_string_values(telemetry)
    for sval in all_str_values:
        for label, pat in vibes_mod.SECRET_PATTERNS:
            if pat.search(sval):
                leaks.append(f"secret_pattern:{label}")

    if privacy_mode not in ("auto", "strict"):
        return sorted(set(leaks))

    # 1. Exact check on every repository-identifying field (catches even short/generic private repo names like "Crew" or "api")
    private_lower = {p.lower(): p for p in private_real_names if p}
    repo_fields: list[str] = []
    for r in telemetry.get("repos", []) or []:
        if isinstance(r, dict) and r.get("display_name"):
            repo_fields.append(str(r["display_name"]))
    split = telemetry.get("layers", {}).get("solo_ownership_split", {}) or {}
    fork_names = split.get("solo_in_upstream_oss_forks", {}).get("fork_display_names", []) or []
    repo_fields.extend(str(x) for x in fork_names)
    hotspots = split.get("owned_live_codebase_snapshot", {}).get("debt_hotspots", {}) or {}
    for item in hotspots.get("oversized_files", []) or []:
        if isinstance(item, dict):
            if item.get("repo_display"):
                repo_fields.append(str(item["repo_display"]))
            if item.get("file"):
                repo_fields.append(str(item["file"]))
    for rname in hotspots.get("repos_missing_ci", []) or []:
        repo_fields.append(str(rname))
    for item in hotspots.get("doc_to_code_sprawl_repos", []) or []:
        if isinstance(item, dict) and item.get("repo_display"):
            repo_fields.append(str(item["repo_display"]))
    for ev in telemetry.get("commit_events", []) or []:
        if isinstance(ev, dict) and ev.get("repo"):
            repo_fields.append(str(ev["repo"]))
    vp = telemetry.get("vibes_provenance")
    if isinstance(vp, dict):
        for vr in vp.get("repos", []) or []:
            if isinstance(vr, dict) and vr.get("display_name"):
                repo_fields.append(str(vr["display_name"]))
    bfh = telemetry.get("bus_factor_and_hotspots")
    if isinstance(bfh, dict):
        for br in bfh.get("repos", []) or []:
            if isinstance(br, dict) and br.get("display_name"):
                repo_fields.append(str(br["display_name"]))
        bf_inner = bfh.get("bus_factor") or {}
        for row in (bf_inner.get("subsystems") or []) + (bf_inner.get("silo_subsystems") or []):
            if isinstance(row, dict) and row.get("repo_display"):
                repo_fields.append(str(row["repo_display"]))
        hs_inner = bfh.get("hotspots") or {}
        for item in hs_inner.get("top_files") or []:
            if isinstance(item, dict) and item.get("repo_display"):
                repo_fields.append(str(item["repo_display"]))
    for val in repo_fields:
        vl = val.strip().lower()
        if vl in private_lower:
            leaks.append(f"private_repo_field:{private_lower[vl]}")

    # 2. Full string-value scan for distinctive private repo names (excludes JSON schema keys & fixed tool/domain vocab)
    all_str_blob = "\n".join(all_str_values)
    for pname in private_real_names:
        if not pname or pname.lower() in SCHEMA_AND_TOOL_VOCAB or len(pname) < 4:
            continue
        pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(pname)}(?![A-Za-z0-9])", re.I)
        if pat.search(all_str_blob):
            leaks.append(f"private_repo_name:{pname}")

    return sorted(set(leaks))


def compute_comparison_summary(
    comp_deduped: dict[str, tuple[dict[str, Any], dict[str, Any]]],
    display_names: dict[str, str],
    author_tokens: list[str],
    all_authors: bool,
    comp_calendar_days: int,
    enabled: bool,
) -> dict[str, Any]:
    """Compute apples-to-apples prior/baseline period summary using identical dedup, author, and strict LOC rules."""
    empty = {
        "has_data": False,
        "commits": 0,
        "active_days": 0,
        "commits_per_active_day": 0.0,
        "commits_per_calendar_week": 0.0,
        "programming_code_insertions": 0,
        "programming_code_deletions": 0,
        "test_touching_pct": 0.0,
        "vertical_slice_pct": 0.0,
        "median_diff_lines": 0.0,
        "p90_diff_lines": 0.0,
        "revert_rate_pct": 0.0,
        "active_repos_count": 0,
        "active_subsystems_count": 0,
        "cross_subsystem_2plus_pct": 0.0,
        "doc_touching_pct": 0.0,
    }
    if not enabled or not comp_deduped:
        return empty

    commits = 0
    non_merge = 0
    prog_ins = 0
    prog_del = 0
    test_commits = 0
    doc_commits = 0
    reverts = 0
    vslice_non_merge = 0
    cross2_non_merge = 0
    days: set[str] = set()
    active_repos: set[str] = set()
    active_subsystems: set[tuple[str, str]] = set()
    diff_sizes: list[int] = []

    for sha in sorted(comp_deduped.keys()):
        c, meta = comp_deduped[sha]
        role = classify_commit_author(c, author_tokens, meta["is_owned_repo"], all_authors=all_authors)
        if role == "third_party":
            continue
        disp = display_names[meta["canonical_key"]]
        commits += 1
        prog_ins += c["prog_ins"]
        prog_del += c["prog_del"]
        if c["test_files_touched"] > 0:
            test_commits += 1
        if c["doc_files_touched"] > 0:
            doc_commits += 1
        if c["is_revert"]:
            reverts += 1
        diff_sizes.append(c["prog_ins"] + c["prog_del"])
        days.add(c["date"])
        active_repos.add(disp)
        sub_list = c.get("subsystems") or ["(root)"]
        for s in sub_list:
            active_subsystems.add((disp, s))
        if not c["is_merge"]:
            non_merge += 1
            if c["is_vertical_slice"]:
                vslice_non_merge += 1
            if int(c.get("distinct_dirs", 1)) >= 2 or len(sub_list) >= 2:
                cross2_non_merge += 1

    if commits == 0:
        return empty

    ad = len(days)
    cal_weeks = comp_calendar_days / 7.0 if comp_calendar_days > 0 else 0.0
    return {
        "has_data": True,
        "commits": commits,
        "active_days": ad,
        "commits_per_active_day": round(commits / ad, 2) if ad else 0.0,
        "commits_per_calendar_week": round(commits / cal_weeks, 2) if cal_weeks > 0 else 0.0,
        "programming_code_insertions": prog_ins,
        "programming_code_deletions": prog_del,
        "test_touching_pct": round(100.0 * test_commits / commits, 2),
        "vertical_slice_pct": round(100.0 * vslice_non_merge / non_merge, 2) if non_merge else 0.0,
        "median_diff_lines": round(statistics.median(diff_sizes), 1) if diff_sizes else 0.0,
        "p90_diff_lines": compute_percentile(diff_sizes, 90.0),
        "revert_rate_pct": round(100.0 * reverts / commits, 2),
        "active_repos_count": len(active_repos),
        "active_subsystems_count": len(active_subsystems),
        "cross_subsystem_2plus_pct": round(100.0 * cross2_non_merge / non_merge, 2) if non_merge else 0.0,
        "doc_touching_pct": round(100.0 * doc_commits / commits, 2),
    }


def analyze_workspace(
    root_dir: pathlib.Path | None = None,
    out_dir: pathlib.Path | None = None,
    authors_arg: str | None = None,
    privacy_mode: str = "auto",
    cutoff_iso: str | None = None,
    verify: bool = False,
    roots: list[pathlib.Path | str] | None = None,
    all_authors: bool = False,
    exclude_names: list[str] | str | None = None,
    window: str = "all-time",
    year: int | str | None = None,
    quarter: str | None = None,
    since: str | None = None,
    until: str | None = None,
    baseline_since: str | None = None,
    baseline_until: str | None = None,
    include_vibes: bool = True,
    backend: str = "auto",
    duckdb_out: pathlib.Path | str | None = None,
) -> dict[str, Any]:
    if out_dir is None:
        raise ValueError("out_dir is required")
    privacy_mode = normalize_privacy_mode(privacy_mode)
    public_share_safe = privacy_mode in ("auto", "strict")
    norm_backend = (backend or "auto").strip().lower()
    if norm_backend not in ANALYTICS_BACKENDS:
        raise ValueError(f"Invalid --backend {backend!r}; expected one of {ANALYTICS_BACKENDS}")
    validated_duckdb_out: str | None = None
    if duckdb_out is not None:
        validated_duckdb_out = duckdb_mod.assert_safe_db_path(duckdb_out)

    win_cfg = resolve_window_config(
        window_preset=window,
        year=year,
        quarter=quarter,
        since=since,
        until=until,
        baseline_since=baseline_since,
        baseline_until=baseline_until,
        cutoff_iso=cutoff_iso,
    )
    win_since = win_cfg["since"]
    win_until = win_cfg["until"]
    comp_enabled = win_cfg["comparison_mode"] in ("prior_period", "explicit_baseline")
    comp_since = win_cfg["comparison_since"]
    comp_until = win_cfg["comparison_until"]

    resolved_roots = normalize_roots(root_dir=root_dir, roots=roots)
    excludes = parse_exclude_names(exclude_names)

    author_tokens = [] if all_authors else parse_author_tokens(authors_arg, resolved_roots)
    owner_hints = detect_github_owner_hint(author_tokens)
    gh_info = probe_gh_visibility(privacy_mode)
    snapshot_cutoff = cutoff_iso or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    checkouts, skipped, overlapping_deduped, warnings = discover_git_checkouts_multi(resolved_roots, excludes)

    # Fallback: if solo mode and global git config wasn't set, try repo-local config from first checkout
    if not all_authors and not author_tokens and checkouts:
        author_tokens = detect_default_authors([c["abs_path"] for c in checkouts[:3]])
        owner_hints = detect_github_owner_hint(author_tokens)
    if not all_authors and not author_tokens:
        raise ValueError("Could not detect git user.name/user.email; supply --authors \"Name,email@example.com\" or pass --all-authors")

    raw_metas = [
        inspect_repo_metadata(entry, entry["root_dir"], gh_info, owner_hints, privacy_mode)
        for entry in checkouts
    ]
    metas: list[dict[str, Any]] = []
    corrupted_count = 0
    shallow_count = 0
    detached_count = 0
    for m in raw_metas:
        if m.get("corrupted"):
            corrupted_count += 1
            warnings.append({
                "code": m.get("error_reason", "corrupted_or_unreadable_git_dir"),
                "root_index": str(m.get("root_index", 0)),
                "message": "Skipped corrupted or unreadable .git checkout gracefully.",
            })
            continue
        if m.get("is_shallow"):
            shallow_count += 1
            warnings.append({
                "code": "shallow_clone_detected",
                "root_index": str(m.get("root_index", 0)),
                "message": "Shallow git repository detected; commit history may be truncated.",
            })
        if m.get("is_detached_head"):
            detached_count += 1
        metas.append(m)

    repo_results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = [pool.submit(parse_repo_commits, m, cutoff_iso) for m in metas]
        for fut in futures:
            res = fut.result()
            if res.get("warning"):
                warnings.append({
                    "code": str(res["warning"]),
                    "root_index": str(res["meta"].get("root_index", 0)),
                    "message": "Skipped unreadable git log history cleanly.",
                })
            repo_results.append(res)

    repo_results.sort(key=lambda r: (r["meta"]["root_index"], r["meta"]["rel_path"]))
    display_names, private_real_names = assign_public_display_names(repo_results)

    # Layer 1: Raw all repos (every commit in every discovered checkout)
    raw_commits = 0
    raw_merges = 0
    raw_code_ins = 0
    raw_code_del = 0
    raw_tot_ins = 0
    raw_files = 0
    unique_stores: set[str] = set()
    worktree_count = 0
    empty_count = 0

    # Layer 2 & 3 deduped by SHA (prefer non-worktree owned repo on collision)
    deduped_commits: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    comp_deduped_commits: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}

    for res in repo_results:
        meta = res["meta"]
        unique_stores.add(meta["common_dir_hash"])
        if meta["is_worktree"]:
            worktree_count += 1
        if res["empty"]:
            empty_count += 1

        for c in res["commits"]:
            sha = c["sha"]
            c_date = c["date"]
            if _date_in_bounds(c_date, win_since, win_until):
                raw_commits += 1
                if c["is_merge"]:
                    raw_merges += 1
                raw_code_ins += c["code_ins"]
                raw_code_del += c["code_del"]
                raw_tot_ins += c["tot_ins"]
                raw_files += c["files_touched"]

                if sha not in deduped_commits:
                    deduped_commits[sha] = (c, meta)
                else:
                    _, prev_meta = deduped_commits[sha]
                    if (prev_meta["is_worktree"] and not meta["is_worktree"]) or (
                        not prev_meta["is_owned_repo"] and meta["is_owned_repo"]
                    ):
                        deduped_commits[sha] = (c, meta)

            if comp_enabled and _date_in_bounds(c_date, comp_since, comp_until):
                if sha not in comp_deduped_commits:
                    comp_deduped_commits[sha] = (c, meta)
                else:
                    _, prev_meta = comp_deduped_commits[sha]
                    if (prev_meta["is_worktree"] and not meta["is_worktree"]) or (
                        not prev_meta["is_owned_repo"] and meta["is_owned_repo"]
                    ):
                        comp_deduped_commits[sha] = (c, meta)

    # Canonical repo inventory & live HEAD snapshot (keyed by unique git object store common_dir_hash)
    canonical_repos: dict[str, dict[str, Any]] = {}
    for res in repo_results:
        meta = res["meta"]
        ckey = meta["canonical_key"]
        if ckey not in canonical_repos or (canonical_repos[ckey]["meta"]["is_worktree"] and not meta["is_worktree"]):
            canonical_repos[ckey] = res

    vis_counts = collections.Counter(r["meta"]["visibility"] for r in canonical_repos.values())
    owned_canonical_count = sum(1 for r in canonical_repos.values() if r["meta"]["is_owned_repo"])
    upstream_canonical_count = len(canonical_repos) - owned_canonical_count

    live_tracked = 0
    live_binary = 0
    live_prog_lines = 0
    live_code_lines = 0
    live_total_lines = 0
    live_by_lang: dict[str, dict[str, int]] = {}
    live_cx = {
        "prod_files_analyzed": 0,
        "prod_non_empty_lines": 0,
        "decisions": 0,
        "functions": 0,
        "deep_nested_lines": 0,
        "systems_ops": 0,
        "shell_false_guards": 0,
        "shell_true_calls": 0,
        "unsafe_or_unwrap_hits": 0,
        "ci_or_contract_files": 0,
    }
    trust_reuse = {
        "neckbeard_ledgers_ingested": 0,
        "neckbeard_trust_boundaries": 0,
        "neckbeard_invariants": 0,
        "graph_artifacts_ingested": 0,
        "graph_nodes": 0,
        "graph_edges": 0,
        "graph_sources": {},
    }
    maestro_live_tracked = False
    all_oversized_files: list[dict[str, Any]] = []
    repos_missing_ci: list[str] = []
    doc_to_code_sprawl_repos: list[dict[str, Any]] = []
    for ckey, r in canonical_repos.items():
        if not r["meta"]["is_owned_repo"] or not r.get("live"):
            continue
        lv = r["live"]
        disp = display_names[ckey]
        live_tracked += lv["tracked_files"]
        live_binary += lv["binary_files"]
        live_prog_lines += lv["programming_code_lines"]
        live_code_lines += lv["code_lines"]
        live_total_lines += lv["total_lines"]
        if lv.get("has_maestro_files"):
            maestro_live_tracked = True
        if lv["tracked_files"] > 0 and int(lv.get("ci_workflow_files", 0)) == 0:
            repos_missing_ci.append(disp)
        md_count = int(lv.get("md_files", 0))
        prod_count = int(lv.get("prod_source_files", 0))
        if md_count > prod_count and md_count >= DOC_SPRAWL_MIN_MD_FILES:
            doc_to_code_sprawl_repos.append({
                "repo_display": disp,
                "md_files": md_count,
                "prod_files": prod_count,
                "ratio": round(md_count / max(1, prod_count), 2),
            })
        is_private_redacted = public_share_safe and r["meta"]["visibility"] == "private_or_unverified"
        for cand in lv.get("oversized_candidates", []) or []:
            if is_private_redacted:
                ext = pathlib.Path(cand["file"]).suffix.lstrip(".") or "src"
                file_display = f"<private-repo>/module.{ext}"
            else:
                file_display = cand["file"]
            all_oversized_files.append({
                "repo_display": disp,
                "file": file_display,
                "prod_lines": int(cand["prod_lines"]),
                "language": cand["language"],
            })
        for k in live_cx:
            live_cx[k] += int(lv.get("code_complexity", {}).get(k, 0))
        ta = lv.get("trust_artifacts", {})
        if ta.get("neckbeard_ledger_ingested"):
            trust_reuse["neckbeard_ledgers_ingested"] += 1
            trust_reuse["neckbeard_trust_boundaries"] += int(ta.get("neckbeard_trust_boundaries", 0))
            trust_reuse["neckbeard_invariants"] += int(ta.get("neckbeard_invariants", 0))
        if ta.get("graph_artifact_ingested"):
            trust_reuse["graph_artifacts_ingested"] += 1
            trust_reuse["graph_nodes"] += int(ta.get("graph_nodes", 0))
            trust_reuse["graph_edges"] += int(ta.get("graph_edges", 0))
            gsrc = ta.get("graph_source")
            if isinstance(gsrc, str) and gsrc:
                trust_reuse["graph_sources"][gsrc] = int(trust_reuse["graph_sources"].get(gsrc, 0)) + 1
        for lang, linfo in lv["by_language"].items():
            b = live_by_lang.setdefault(lang, {"files": 0, "code_lines": 0, "programming": linfo["programming"]})
            b["files"] += linfo["files"]
            b["code_lines"] += linfo["code_lines"]

    all_oversized_files.sort(key=lambda x: (-x["prod_lines"], x["repo_display"], x["file"]))
    repos_missing_ci.sort()
    doc_to_code_sprawl_repos.sort(key=lambda x: (-x["md_files"], x["repo_display"]))
    debt_hotspots = {
        "oversized_files": all_oversized_files[:OVERSIZED_FILES_TOP_N],
        "oversized_files_total_count": len(all_oversized_files),
        "repos_missing_ci": repos_missing_ci,
        "doc_to_code_sprawl_repos": doc_to_code_sprawl_repos,
    }

    # Aggregate Layer 2, Layer 3, Layer 4, monthly/daily series, orchestration, quality, repos
    l2_commits = 0
    l2_merges = 0
    l2_prog_ins = 0
    l2_prog_del = 0
    l2_code_ins = 0
    l2_code_del = 0
    l2_days: set[str] = set()

    l3_commits = 0
    l3_solo_human = 0
    l3_owned_agent = 0
    l3_merges = 0
    l3_ai_co_authored = 0
    l3_orch_commits = 0
    l3_prog_ins = 0
    l3_prog_del = 0
    l3_code_ins = 0
    l3_code_del = 0
    l3_tot_ins = 0
    l3_tot_del = 0
    l3_excl_ins = 0
    l3_excl_del = 0
    l3_data_dumps = 0
    l3_files = 0
    l3_test_files = 0
    l3_doc_files = 0
    l3_test_commits = 0
    l3_doc_commits = 0
    l3_reverts = 0
    l3_days: set[str] = set()
    l3_active_repos: set[str] = set()
    l3_active_subsystems: set[tuple[str, str]] = set()
    l3_unique_authors: set[str] = set()
    l3_diff_sizes: list[int] = []
    l3_orch_counts: collections.Counter[str] = collections.Counter()
    l3_hours: collections.Counter[int] = collections.Counter()
    l3_weekdays: collections.Counter[int] = collections.Counter()

    # Ownership split
    owned_split = {
        "commits": 0,
        "solo_human_commits": 0,
        "agent_authored_commits": 0,
        "days": set(),
        "prog_ins": 0,
        "prog_del": 0,
        "code_ins": 0,
        "code_del": 0,
        "files_touched": 0,
        "test_files_touched": 0,
        "doc_files_touched": 0,
    }
    fork_split = {
        "commits": 0,
        "solo_human_commits": 0,
        "agent_authored_commits": 0,
        "days": set(),
        "fork_names": set(),
        "prog_ins": 0,
        "prog_del": 0,
        "code_ins": 0,
        "code_del": 0,
        "files_touched": 0,
        "test_files_touched": 0,
        "doc_files_touched": 0,
    }

    daily_map: dict[str, dict[str, Any]] = {}
    weekly_map: dict[str, dict[str, Any]] = {}
    monthly_map: dict[str, dict[str, Any]] = {}
    repo_summary_map: dict[str, dict[str, Any]] = {}
    commit_events: list[dict[str, Any]] = []
    l3_commits_by_ckey: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    l3_bf_commits: list[dict[str, Any]] = []

    for sha in sorted(deduped_commits.keys()):
        c, meta = deduped_commits[sha]
        l2_commits += 1
        if c["is_merge"]:
            l2_merges += 1
        l2_prog_ins += c["prog_ins"]
        l2_prog_del += c["prog_del"]
        l2_code_ins += c["code_ins"]
        l2_code_del += c["code_del"]
        l2_days.add(c["date"])

        role = classify_commit_author(c, author_tokens, meta["is_owned_repo"], all_authors=all_authors)
        if role == "third_party":
            continue

        disp = display_names[meta["canonical_key"]]
        ckey = meta["canonical_key"]
        l3_commits_by_ckey[ckey].append(c)
        l3_bf_commits.append({
            "sha": c["sha"],
            "date": c["date"],
            "author_name": c["author_name"],
            "author_email": c["author_email"],
            "canonical_key": ckey,
            "subsystems": c.get("subsystems") or ["(root)"],
            "prod_file_deltas": c.get("prod_file_deltas") or {},
        })
        l3_commits += 1
        author_key = (c["author_email"] or c["author_name"] or "unknown").lower()
        l3_unique_authors.add(author_key)
        if role == "solo_human":
            l3_solo_human += 1
        else:
            l3_owned_agent += 1
        if c["is_merge"]:
            l3_merges += 1
        if c["has_ai_co_author"]:
            l3_ai_co_authored += 1
        if c["orchestration_markers"]:
            l3_orch_commits += 1
            for mtag in c["orchestration_markers"]:
                l3_orch_counts[mtag] += 1

        l3_prog_ins += c["prog_ins"]
        l3_prog_del += c["prog_del"]
        l3_code_ins += c["code_ins"]
        l3_code_del += c["code_del"]
        l3_tot_ins += c["tot_ins"]
        l3_tot_del += c["tot_del"]
        l3_excl_ins += c["excluded_ins"]
        l3_excl_del += c["excluded_del"]
        l3_data_dumps += c["data_dumps"]
        l3_files += c["files_touched"]
        l3_test_files += c["test_files_touched"]
        l3_doc_files += c["doc_files_touched"]
        if c["test_files_touched"] > 0:
            l3_test_commits += 1
        if c["doc_files_touched"] > 0:
            l3_doc_commits += 1
        if c["is_revert"]:
            l3_reverts += 1

        diff_size = c["prog_ins"] + c["prog_del"]
        l3_diff_sizes.append(diff_size)
        l3_days.add(c["date"])
        l3_active_repos.add(disp)
        commit_sub_keys = [(disp, s) for s in (c.get("subsystems") or ["(root)"])]
        for sk in commit_sub_keys:
            l3_active_subsystems.add(sk)
        l3_hours[c["hour"]] += 1
        l3_weekdays[c["weekday"]] += 1

        target_split = owned_split if meta["is_owned_repo"] else fork_split
        target_split["commits"] += 1
        if role == "solo_human":
            target_split["solo_human_commits"] += 1
        else:
            target_split["agent_authored_commits"] += 1
        target_split["days"].add(c["date"])
        target_split["prog_ins"] += c["prog_ins"]
        target_split["prog_del"] += c["prog_del"]
        target_split["code_ins"] += c["code_ins"]
        target_split["code_del"] += c["code_del"]
        target_split["files_touched"] += c["files_touched"]
        target_split["test_files_touched"] += c["test_files_touched"]
        target_split["doc_files_touched"] += c["doc_files_touched"]
        if not meta["is_owned_repo"]:
            fork_split["fork_names"].add(disp)

        # Daily series
        drow = daily_map.setdefault(c["date"], {
            "date": c["date"],
            "commits": 0,
            "prog_ins": 0,
            "prog_del": 0,
            "code_ins": 0,
            "ai_co_authored": 0,
            "orch_commits": 0,
            "test_commits": 0,
            "doc_commits": 0,
            "reverts": 0,
            "repos": set(),
            "subsystems": set(),
            "diff_sizes": [],
        })
        drow["commits"] += 1
        drow["prog_ins"] += c["prog_ins"]
        drow["prog_del"] += c["prog_del"]
        drow["code_ins"] += c["code_ins"]
        drow["ai_co_authored"] += int(c["has_ai_co_author"])
        drow["orch_commits"] += int(bool(c["orchestration_markers"]))
        drow["test_commits"] += int(c["test_files_touched"] > 0)
        drow["doc_commits"] += int(c["doc_files_touched"] > 0)
        drow["reverts"] += int(c["is_revert"])
        drow["repos"].add(disp)
        for sk in commit_sub_keys:
            drow["subsystems"].add(sk)
        drow["diff_sizes"].append(diff_size)

        # Weekly series (essential for single-repo & monorepo subsystem concurrency!)
        wrow = weekly_map.setdefault(c["week"], {
            "week": c["week"],
            "commits": 0,
            "active_days": set(),
            "prog_ins": 0,
            "prog_del": 0,
            "code_ins": 0,
            "ai_co_authored": 0,
            "orch_commits": 0,
            "test_commits": 0,
            "doc_commits": 0,
            "reverts": 0,
            "repos": set(),
            "subsystems": set(),
        })
        wrow["commits"] += 1
        wrow["active_days"].add(c["date"])
        wrow["prog_ins"] += c["prog_ins"]
        wrow["prog_del"] += c["prog_del"]
        wrow["code_ins"] += c["code_ins"]
        wrow["ai_co_authored"] += int(c["has_ai_co_author"])
        wrow["orch_commits"] += int(bool(c["orchestration_markers"]))
        wrow["test_commits"] += int(c["test_files_touched"] > 0)
        wrow["doc_commits"] += int(c["doc_files_touched"] > 0)
        wrow["reverts"] += int(c["is_revert"])
        wrow["repos"].add(disp)
        for sk in commit_sub_keys:
            wrow["subsystems"].add(sk)

        # Monthly series
        mrow = monthly_map.setdefault(c["month"], {
            "month": c["month"],
            "commits": 0,
            "active_days": set(),
            "prog_ins": 0,
            "prog_del": 0,
            "code_ins": 0,
            "ai_co_authored": 0,
            "orch_commits": 0,
            "test_commits": 0,
            "doc_commits": 0,
            "reverts": 0,
            "repos": set(),
            "subsystems": set(),
        })
        mrow["commits"] += 1
        mrow["active_days"].add(c["date"])
        mrow["prog_ins"] += c["prog_ins"]
        mrow["prog_del"] += c["prog_del"]
        mrow["code_ins"] += c["code_ins"]
        mrow["ai_co_authored"] += int(c["has_ai_co_author"])
        mrow["orch_commits"] += int(bool(c["orchestration_markers"]))
        mrow["test_commits"] += int(c["test_files_touched"] > 0)
        mrow["doc_commits"] += int(c["doc_files_touched"] > 0)
        mrow["reverts"] += int(c["is_revert"])
        mrow["repos"].add(disp)
        for sk in commit_sub_keys:
            mrow["subsystems"].add(sk)

        # Repo summary (strictly keyed by public display_name!)
        rrow = repo_summary_map.setdefault(disp, {
            "display_name": disp,
            "visibility": meta["visibility"],
            "is_owned_repo": meta["is_owned_repo"],
            "commits": 0,
            "prog_ins": 0,
            "prog_del": 0,
            "code_ins": 0,
            "ai_co_authored": 0,
            "orch_commits": 0,
            "test_commits": 0,
            "first_date": c["date"],
            "last_date": c["date"],
            "is_harness_repo": False,
        })
        rrow["commits"] += 1
        rrow["prog_ins"] += c["prog_ins"]
        rrow["prog_del"] += c["prog_del"]
        rrow["code_ins"] += c["code_ins"]
        rrow["ai_co_authored"] += int(c["has_ai_co_author"])
        rrow["orch_commits"] += int(bool(c["orchestration_markers"]))
        rrow["test_commits"] += int(c["test_files_touched"] > 0)
        if c["date"] < rrow["first_date"]:
            rrow["first_date"] = c["date"]
        if c["date"] > rrow["last_date"]:
            rrow["last_date"] = c["date"]
        if c["orchestration_markers"]:
            rrow["is_harness_repo"] = True

        # Compact sanitized per-commit event for exact inflection/window/complexity math
        commit_events.append({
            "date": c["date"],
            "week": c["week"],
            "month": c["month"],
            "repo": disp,
            "is_owned": meta["is_owned_repo"],
            "is_merge": c["is_merge"],
            "has_ai": c["has_ai_co_author"],
            "orch": c["orchestration_markers"],
            "prog_ins": c["prog_ins"],
            "prog_del": c["prog_del"],
            "files_touched": c["files_touched"],
            "distinct_dirs": c["distinct_dirs"],
            "subsystems_count": len(commit_sub_keys),
            "is_vertical_slice": c["is_vertical_slice"],
            "touches_test": c["test_files_touched"] > 0,
            "touches_doc": c["doc_files_touched"] > 0,
            "is_revert": c["is_revert"],
        })

    commit_events.sort(key=lambda e: (e["date"], e["repo"]))
    sorted_l3_days = sorted(l3_days)
    date_start = sorted_l3_days[0] if sorted_l3_days else None
    date_end = sorted_l3_days[-1] if sorted_l3_days else None
    if win_since is not None and win_until is not None:
        calendar_days = win_cfg["calendar_days"]
    elif date_start and date_end:
        d0 = datetime.date.fromisoformat(date_start)
        d1 = datetime.date.fromisoformat(date_end)
        calendar_days = max(1, (d1 - d0).days + 1)
    else:
        calendar_days = 0

    if win_cfg["since"] is None:
        win_cfg["since"] = date_start
    if win_cfg["until"] is None:
        win_cfg["until"] = date_end
    if win_cfg["calendar_days"] == 0:
        win_cfg["calendar_days"] = calendar_days

    comparison_summary = compute_comparison_summary(
        comp_deduped=comp_deduped_commits,
        display_names=display_names,
        author_tokens=author_tokens,
        all_authors=all_authors,
        comp_calendar_days=win_cfg["comparison_calendar_days"],
        enabled=comp_enabled,
    )
    maestro_detected = bool(
        maestro_live_tracked
        or any(k == "maestro" or k.startswith("maestro_") for k in l3_orch_counts)
    )

    daily_series = []
    for dkey in sorted(daily_map.keys()):
        row = daily_map[dkey]
        daily_series.append({
            "date": row["date"],
            "commits": row["commits"],
            "programming_code_insertions": row["prog_ins"],
            "programming_code_deletions": row["prog_del"],
            "code_insertions": row["code_ins"],
            "ai_co_authored": row["ai_co_authored"],
            "orchestration_commits": row["orch_commits"],
            "test_commits": row["test_commits"],
            "doc_commits": row["doc_commits"],
            "reverts": row["reverts"],
            "active_repos_count": len(row["repos"]),
            "active_subsystems_count": len(row["subsystems"]),
            "median_diff_lines": round(statistics.median(row["diff_sizes"]), 1) if row["diff_sizes"] else 0.0,
        })

    weekly_series = []
    for wkey in sorted(weekly_map.keys()):
        row = weekly_map[wkey]
        ad = len(row["active_days"])
        weekly_series.append({
            "week": row["week"],
            "commits": row["commits"],
            "active_days": ad,
            "commits_per_active_day": round(row["commits"] / ad, 2) if ad else 0.0,
            "programming_code_insertions": row["prog_ins"],
            "programming_code_deletions": row["prog_del"],
            "code_insertions": row["code_ins"],
            "ai_co_authored": row["ai_co_authored"],
            "orchestration_commits": row["orch_commits"],
            "test_commits": row["test_commits"],
            "doc_commits": row["doc_commits"],
            "reverts": row["reverts"],
            "active_repos_count": len(row["repos"]),
            "active_subsystems_count": len(row["subsystems"]),
        })

    monthly_series = []
    for mkey in sorted(monthly_map.keys()):
        row = monthly_map[mkey]
        ad = len(row["active_days"])
        monthly_series.append({
            "month": row["month"],
            "solo_commits": row["commits"],
            "active_days": ad,
            "commits_per_active_day": round(row["commits"] / ad, 2) if ad else 0.0,
            "programming_code_insertions": row["prog_ins"],
            "programming_code_deletions": row["prog_del"],
            "code_insertions": row["code_ins"],
            "ai_co_authored": row["ai_co_authored"],
            "ai_co_authored_pct": round(100.0 * row["ai_co_authored"] / row["commits"], 2) if row["commits"] else 0.0,
            "orchestration_commits": row["orch_commits"],
            "test_commits": row["test_commits"],
            "doc_commits": row["doc_commits"],
            "reverts": row["reverts"],
            "active_repos_count": len(row["repos"]),
            "active_subsystems_count": len(row["subsystems"]),
        })

    repos_public = sorted(
        repo_summary_map.values(),
        key=lambda r: (-r["commits"], r["display_name"]),
    )

    by_language_sorted = [
        {
            "language": lang,
            "files": info["files"],
            "code_lines": info["code_lines"],
            "is_programming": bool(info["programming"]),
        }
        for lang, info in sorted(live_by_lang.items(), key=lambda kv: (-kv[1]["code_lines"], kv[0]))
    ]

    # Automatic read-only .ai-audit/ VIBES provenance correlation (never reads .ai-audit/blobs/; --no-vibes opts out)
    supplied_roots_strs = [str(rr) for rr in resolved_roots] + [os.path.realpath(rr) for rr in resolved_roots]
    if include_vibes:
        vibes_since_dt = vibes_mod.parse_window_bound(win_cfg["since"], end_of_day=False) if win_cfg.get("since") else None
        vibes_until_dt = vibes_mod.parse_window_bound(win_cfg["until"], end_of_day=True) if win_cfg.get("until") else None
        vibes_repo_results: list[dict[str, Any]] = []
        for ckey in sorted(
            canonical_repos.keys(),
            key=lambda k: (canonical_repos[k]["meta"]["root_index"], canonical_repos[k]["meta"]["canonical_repo"], k),
        ):
            r = canonical_repos[ckey]
            rmeta = r["meta"]
            rpath = pathlib.Path(rmeta["abs_path"])
            vibes_data = vibes_mod.parse_vibes_audit_dir(
                rpath,
                since_dt=vibes_since_dt,
                until_dt=vibes_until_dt,
            )
            v_vis = (
                "public"
                if rmeta["visibility"] in ("public_verified", "public_local_evidence", "upstream_oss")
                else "private"
            )
            vibes_repo_results.append(
                vibes_mod.correlate_repo_vibes(
                    l3_commits_by_ckey.get(ckey, []),
                    vibes_data,
                    display_name=display_names[ckey],
                    visibility=v_vis,
                )
            )
        vibes_provenance: dict[str, Any] = vibes_mod.aggregate_repo_correlations(
            vibes_repo_results,
            privacy_mode=privacy_mode,
            window_meta={"since": win_cfg.get("since"), "until": win_cfg.get("until")},
            telemetry_ref={
                "layer_3_total_commits": l3_commits,
                "layer_3_ai_co_authored_commits": l3_ai_co_authored,
                "layer_3_prog_ins": l3_prog_ins,
            },
            private_real_names=set(private_real_names),
            supplied_roots=supplied_roots_strs,
        )
        trust_reuse["vibes_repos_detected"] = int(
            (vibes_provenance.get("portfolio") or {}).get("repos_with_vibes", 0)
        )
    else:
        vibes_provenance = {
            "schema_version": vibes_mod.SCHEMA_VERSION,
            "engine": vibes_mod.ENGINE_NAME,
            "status": "disabled",
            "reason": "Disabled via --no-vibes",
            "privacy_mode": privacy_mode,
            "public_share_safe": public_share_safe,
            "window": {"since": win_cfg.get("since"), "until": win_cfg.get("until")},
            "privacy_guarantees": {
                "blobs_directory_blocked": True,
                "sensitive_raw_fields_stripped": True,
                "file_paths_omitted": True,
                "commit_hashes_omitted": True,
            },
            "portfolio": {
                "repos_scanned": len(canonical_repos),
                "repos_with_vibes": 0,
                "repos_correlated": 0,
                "ai_vs_human_split": {
                    "total_commits": l3_commits,
                    "vibes_attested_commits": 0,
                    "vibes_attested_commit_pct": 0.0,
                    "trailer_co_authored_commits": l3_ai_co_authored,
                    "trailer_co_authored_commit_pct": round(100.0 * l3_ai_co_authored / l3_commits, 2) if l3_commits else 0.0,
                    "trailer_only_commits": l3_ai_co_authored,
                    "vibes_and_trailer_overlap_commits": 0,
                    "human_only_commits": max(0, l3_commits - l3_ai_co_authored),
                    "human_only_commit_pct": round(100.0 * max(0, l3_commits - l3_ai_co_authored) / l3_commits, 2) if l3_commits else 0.0,
                    "vibes_attested_line_spans": 0,
                    "vibes_attested_unique_lines": 0,
                },
                "rework_churn": {},
                "velocity_and_craft": {},
                "model_tool_breakdown": [],
            },
            "repos": [],
            "warnings": [],
        }
        trust_reuse["vibes_repos_detected"] = 0

    # Deterministic Bus-Factor & Churn x Complexity Hotspots via engine/bus_factor.py (zero extra git calls)
    bf_repo_is_private = {
        ckey: (privacy_mode == "strict") or (r["meta"]["visibility"] == "private_or_unverified")
        for ckey, r in canonical_repos.items()
    }
    bf_live_head_by_repo = {
        ckey: ((r.get("live") or {}).get("live_prod_files") or {})
        for ckey, r in canonical_repos.items()
    }
    l3_bf_commits.sort(key=lambda c: (c["date"], c["canonical_key"], c["sha"]))
    bf_block, bf_sub_bucket_map, bf_raw_subs, bf_raw_authors = bus_factor_mod.compute_subsystem_bus_factor(
        l3_bf_commits,
        team_mode=all_authors,
        display_names=display_names,
        repo_is_private=bf_repo_is_private,
        privacy_mode=privacy_mode,
    )
    hs_block, bf_raw_files = bus_factor_mod.compute_churn_complexity_hotspots(
        l3_bf_commits,
        bf_live_head_by_repo,
        display_names=display_names,
        repo_is_private=bf_repo_is_private,
        subsystem_bucket_map=bf_sub_bucket_map,
        privacy_mode=privacy_mode,
    )
    bf_advisories = bus_factor_mod.build_risk_advisories(bf_block, hs_block)

    bf_silos_by_repo: dict[str, int] = collections.defaultdict(int)
    bf_subs_by_repo: dict[str, int] = collections.defaultdict(int)
    for row in bf_block.get("subsystems") or []:
        rdisp = row["repo_display"]
        bf_subs_by_repo[rdisp] += 1
        if row["is_silo"]:
            bf_silos_by_repo[rdisp] += 1
    bf_burning_by_repo: dict[str, int] = collections.defaultdict(int)
    bf_top_score_by_repo: dict[str, float] = collections.defaultdict(float)
    for item in hs_block.get("top_files") or []:
        rdisp = item["repo_display"]
        if item["is_burning"]:
            bf_burning_by_repo[rdisp] += 1
        if item["hotspot_score"] > bf_top_score_by_repo[rdisp]:
            bf_top_score_by_repo[rdisp] = item["hotspot_score"]
    bf_repo_rollups: list[dict[str, Any]] = []
    for ckey in sorted(
        canonical_repos.keys(),
        key=lambda k: (-len(l3_commits_by_ckey.get(k, [])), display_names[k]),
    ):
        rdisp = display_names[ckey]
        bf_repo_rollups.append({
            "display_name": rdisp,
            "visibility": canonical_repos[ckey]["meta"]["visibility"],
            "commits_analyzed": len(l3_commits_by_ckey.get(ckey, [])),
            "active_subsystems_count": bf_subs_by_repo.get(rdisp, 0) if all_authors else None,
            "silo_subsystems_count": bf_silos_by_repo.get(rdisp, 0) if all_authors else None,
            "burning_files_in_top_k": bf_burning_by_repo.get(rdisp, 0),
            "top_hotspot_score": round(bf_top_score_by_repo.get(rdisp, 0.0), 2),
        })

    bus_factor_payload: dict[str, Any] = {
        "schema_version": bus_factor_mod.SCHEMA_VERSION,
        "engine": bus_factor_mod.ENGINE_NAME,
        "status": "solo_mode_na" if not all_authors else bf_block["status"],
        "author_mode": "team" if all_authors else "solo",
        "privacy_mode": privacy_mode,
        "public_share_safe": public_share_safe,
        "window": {"since": win_cfg.get("since"), "until": win_cfg.get("until")},
        "portfolio": {
            "repos_scanned": len(canonical_repos),
            "commits_analyzed": len(l3_bf_commits),
            "source": "git_history_and_live_head",
        },
        "bus_factor": bf_block,
        "hotspots": hs_block,
        "advisories": bf_advisories,
        "repos": bf_repo_rollups,
        "warnings": [],
    }
    bf_public_subs: set[str] = set()
    bf_public_files: set[str] = set()
    if privacy_mode != "strict":
        for c_item in l3_bf_commits:
            if not bf_repo_is_private.get(c_item["canonical_key"], True):
                for s_name in c_item.get("subsystems") or []:
                    bf_public_subs.add(s_name)
                for f_name in (c_item.get("prod_file_deltas") or {}).keys():
                    bf_public_files.add(f_name)
    bf_leaks = bus_factor_mod.assert_zero_privacy_leaks(
        bus_factor_payload,
        privacy_mode=privacy_mode,
        private_real_names=set(private_real_names),
        raw_author_tokens=bf_raw_authors,
        raw_file_paths=bf_raw_files - bf_public_files,
        raw_subsystem_names=bf_raw_subs - bf_public_subs,
        supplied_roots=supplied_roots_strs,
    )
    if bf_leaks:
        raise RuntimeError(f"Privacy-Closed Gate BLOCKED bus_factor telemetry due to leaks: {bf_leaks}")
    bf_sha = bus_factor_mod.canonical_sha256(bus_factor_payload)
    bus_factor_payload["verification"] = {
        "bus_factor_sha256": bf_sha,
        "privacy_leak_check": "PASS",
        "leaks_found": 0,
        "public_share_safe": public_share_safe,
    }

    telemetry: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "snapshot_cutoff_utc": snapshot_cutoff,
        "meta": {
            "schema_version": SCHEMA_VERSION,
            "privacy_mode": privacy_mode,
            "public_share_safe": public_share_safe,
            "maestro_detected": maestro_detected,
        },
        "window_config": win_cfg,
        "comparison_summary": comparison_summary,
        "privacy_policy": {
            "mode": privacy_mode,
            "privacy_mode": privacy_mode,
            "public_share_safe": public_share_safe,
            "gh_probe_available": bool(gh_info.get("available")),
            "gh_probe_reason": gh_info.get("reason", ""),
            "private_repos_redacted": len(private_real_names),
        },
        "workspace_inventory": {
            "roots_scanned_count": len(resolved_roots),
            "author_mode": "team" if all_authors else "solo",
            "discovered_git_checkouts": len(checkouts),
            "overlapping_checkouts_deduped": overlapping_deduped,
            "unique_git_object_stores": len(unique_stores),
            "canonical_repos_total": len(canonical_repos),
            "canonical_owned_repos": owned_canonical_count,
            "canonical_upstream_oss_repos": upstream_canonical_count,
            "worktree_checkouts": worktree_count,
            "empty_checkouts": empty_count,
            "shallow_checkouts": shallow_count,
            "detached_head_checkouts": detached_count,
            "corrupted_or_unreadable_checkouts": corrupted_count,
            "skipped_paths_count": len(skipped),
            "canonical_visibility_breakdown": dict(sorted(vis_counts.items())),
        },
        "warnings": warnings,
        "layers": {
            "raw_all_repos": {
                "discovered_checkouts": len(checkouts),
                "unique_git_stores": len(unique_stores),
                "worktree_checkouts": worktree_count,
                "commits": raw_commits,
                "non_merge_commits": raw_commits - raw_merges,
                "merge_commits": raw_merges,
                "code_insertions": raw_code_ins,
                "code_deletions": raw_code_del,
                "total_insertions": raw_tot_ins,
                "files_touched": raw_files,
            },
            "deduped_all_commits": {
                "canonical_repos": len(canonical_repos),
                "commits": l2_commits,
                "non_merge_commits": l2_commits - l2_merges,
                "merge_commits": l2_merges,
                "active_days": len(l2_days),
                "date_start": min(l2_days) if l2_days else None,
                "date_end": max(l2_days) if l2_days else None,
                "programming_code_insertions": l2_prog_ins,
                "programming_code_deletions": l2_prog_del,
                "programming_code_net_lines": l2_prog_ins - l2_prog_del,
                "code_insertions": l2_code_ins,
                "code_deletions": l2_code_del,
                "code_net_lines": l2_code_ins - l2_code_del,
            },
            "solo_and_agent_deduped": {
                "commits": l3_commits,
                "solo_human_commits": l3_solo_human,
                "agent_authored_commits": l3_owned_agent,
                "non_merge_commits": l3_commits - l3_merges,
                "merge_commits": l3_merges,
                "co_authored_by_ai_commits": l3_ai_co_authored,
                "co_authored_by_ai_pct": round(100.0 * l3_ai_co_authored / l3_commits, 2) if l3_commits else 0.0,
                "orchestration_marked_commits": l3_orch_commits,
                "orchestration_marker_counts": dict(sorted(l3_orch_counts.items())),
                "active_days": len(l3_days),
                "calendar_days": calendar_days,
                "active_day_density_pct": round(100.0 * len(l3_days) / calendar_days, 2) if calendar_days else 0.0,
                "date_start": date_start,
                "date_end": date_end,
                "active_repos_count": len(l3_active_repos),
                "active_subsystems_count": len(l3_active_subsystems),
                "unique_authors_count": len(l3_unique_authors),
                "author_mode": "team" if all_authors else "solo",
                "programming_code_insertions": l3_prog_ins,
                "programming_code_deletions": l3_prog_del,
                "programming_code_net_lines": l3_prog_ins - l3_prog_del,
                "code_insertions": l3_code_ins,
                "code_deletions": l3_code_del,
                "code_net_lines": l3_code_ins - l3_code_del,
                "total_insertions": l3_tot_ins,
                "total_deletions": l3_tot_del,
                "excluded_non_code_insertions": l3_excl_ins,
                "excluded_non_code_deletions": l3_excl_del,
                "excluded_large_data_dumps": l3_data_dumps,
                "files_touched": l3_files,
                "test_files_touched": l3_test_files,
                "doc_files_touched": l3_doc_files,
                "test_touching_commits": l3_test_commits,
                "test_touching_pct": round(100.0 * l3_test_commits / l3_commits, 2) if l3_commits else 0.0,
                "doc_touching_commits": l3_doc_commits,
                "doc_touching_pct": round(100.0 * l3_doc_commits / l3_commits, 2) if l3_commits else 0.0,
                "revert_commits": l3_reverts,
                "revert_rate_pct": round(100.0 * l3_reverts / l3_commits, 2) if l3_commits else 0.0,
                "median_diff_lines": round(statistics.median(l3_diff_sizes), 1) if l3_diff_sizes else 0.0,
                "p90_diff_lines": compute_percentile(l3_diff_sizes, 90.0),
                "maestro_detected": maestro_detected,
            },
            "solo_ownership_split": {
                "solo_in_owned_repos": {
                    "commits": owned_split["commits"],
                    "solo_human_commits": owned_split["solo_human_commits"],
                    "agent_authored_commits": owned_split["agent_authored_commits"],
                    "active_days": len(owned_split["days"]),
                    "programming_code_insertions": owned_split["prog_ins"],
                    "programming_code_deletions": owned_split["prog_del"],
                    "programming_code_net_lines": owned_split["prog_ins"] - owned_split["prog_del"],
                    "code_insertions": owned_split["code_ins"],
                    "code_deletions": owned_split["code_del"],
                    "files_touched": owned_split["files_touched"],
                    "test_files_touched": owned_split["test_files_touched"],
                    "doc_files_touched": owned_split["doc_files_touched"],
                },
                "solo_in_upstream_oss_forks": {
                    "commits": fork_split["commits"],
                    "solo_human_commits": fork_split["solo_human_commits"],
                    "agent_authored_commits": fork_split["agent_authored_commits"],
                    "active_days": len(fork_split["days"]),
                    "fork_display_names": sorted(fork_split["fork_names"]),
                    "programming_code_insertions": fork_split["prog_ins"],
                    "programming_code_deletions": fork_split["prog_del"],
                    "programming_code_net_lines": fork_split["prog_ins"] - fork_split["prog_del"],
                    "code_insertions": fork_split["code_ins"],
                    "code_deletions": fork_split["code_del"],
                    "files_touched": fork_split["files_touched"],
                    "test_files_touched": fork_split["test_files_touched"],
                    "doc_files_touched": fork_split["doc_files_touched"],
                },
                "owned_live_codebase_snapshot": {
                    "canonical_repos": owned_canonical_count,
                    "tracked_files": live_tracked,
                    "binary_files": live_binary,
                    "programming_code_lines": live_prog_lines,
                    "code_lines": live_code_lines,
                    "total_lines": live_total_lines,
                    "by_language": by_language_sorted,
                    "code_complexity": {
                        **live_cx,
                        "decision_density_per_kloc": round(1000.0 * live_cx["decisions"] / max(1, live_cx["prod_non_empty_lines"]), 2),
                        "avg_lines_per_function": round(live_cx["prod_non_empty_lines"] / max(1, live_cx["functions"]), 2) if live_cx["functions"] else 0.0,
                        "deep_nesting_rate_pct": round(100.0 * live_cx["deep_nested_lines"] / max(1, live_cx["prod_non_empty_lines"]), 2),
                        "systems_ops_per_kloc": round(1000.0 * live_cx["systems_ops"] / max(1, live_cx["prod_non_empty_lines"]), 2),
                    },
                    "trust_boundary_reuse": trust_reuse,
                    "debt_hotspots": debt_hotspots,
                },
            },
        },
        "chronotype": {
            "by_hour": [{"hour": h, "commits": l3_hours.get(h, 0)} for h in range(24)],
            "by_weekday": [{"weekday": WEEKDAY_NAMES[i], "commits": l3_weekdays.get(i, 0)} for i in range(7)],
        },
        "monthly_series": monthly_series,
        "weekly_series": weekly_series,
        "daily_series": daily_series,
        "repos": repos_public,
        "commit_events": commit_events,
        "vibes_provenance": vibes_provenance,
        "bus_factor_and_hotspots": bus_factor_payload,
    }

    # Fail-closed privacy leak gate before writing anything!
    leaks = assert_zero_privacy_leaks(telemetry, private_real_names, resolved_roots, privacy_mode=privacy_mode)
    if leaks:
        raise RuntimeError(f"Privacy-Closed Gate BLOCKED write due to detected leaks: {leaks}")

    telemetry_sha = canonical_sha256(telemetry)
    telemetry["verification"] = {
        "telemetry_sha256": telemetry_sha,
        "privacy_leak_check": "PASS",
        "leaks_found": 0,
        "public_share_safe": public_share_safe,
    }

    manifest_repos = []
    for ckey in sorted(canonical_repos.keys(), key=lambda k: (canonical_repos[k]["meta"]["root_index"], canonical_repos[k]["meta"]["canonical_repo"], k)):
        meta = canonical_repos[ckey]["meta"]
        manifest_repos.append({
            "canonical_repo": meta["canonical_repo"],
            "canonical_key": ckey,
            "display_name": display_names[ckey],
            "visibility": meta["visibility"],
            "visibility_reason": meta["visibility_reason"],
            "is_owned_repo": meta["is_owned_repo"],
            "has_license": meta["has_license"],
            "origin_nwo": meta["origin_nwo"],
            "upstream_nwo": meta["upstream_nwo"],
        })

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "snapshot_cutoff_utc": snapshot_cutoff,
        "privacy_mode": privacy_mode,
        "public_share_safe": public_share_safe,
        "window_config": win_cfg,
        "private_real_names_count": len(private_real_names),
        "repos": manifest_repos,
    }
    manifest_sha = canonical_sha256(manifest)
    manifest["verification"] = {
        "manifest_sha256": manifest_sha,
        "telemetry_sha256": telemetry_sha,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    telemetry_path = out_dir / "raw_telemetry.json"
    manifest_path = out_dir / "repo_manifest.json"
    telemetry_path.write_text(json.dumps(telemetry, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if verify:
        loaded_t = json.loads(telemetry_path.read_text(encoding="utf-8"))
        saved_t_sha = loaded_t.pop("verification")["telemetry_sha256"]
        assert canonical_sha256(loaded_t) == saved_t_sha, "telemetry_sha256 verification failed"
        loaded_m = json.loads(manifest_path.read_text(encoding="utf-8"))
        saved_m_sha = loaded_m.pop("verification")["manifest_sha256"]
        assert canonical_sha256(loaded_m) == saved_m_sha, "manifest_sha256 verification failed"

    # Optional DuckDB analytics backend (defaulting to zero extra files unless --duckdb-out is requested)
    if validated_duckdb_out is not None or norm_backend == "duckdb":
        target_db = validated_duckdb_out if validated_duckdb_out is not None else ":memory:"
        duck_res = duckdb_mod.materialize_and_summarize(
            telemetry,
            vibes_data=vibes_provenance,
            backend=norm_backend,
            db_path=target_db,
            strict_backend=False,
            privacy_mode=privacy_mode,
            query_name="summary",
            max_summary_bytes=MAX_SUMMARY_JSON_BYTES,
        )
        analytics_backend: dict[str, Any] = {
            "requested_backend": norm_backend,
            "backend_used": duck_res.get("backend_used", "json_fallback"),
            "duckdb_version": duck_res.get("duckdb_version"),
            "materialized": bool(
                validated_duckdb_out is not None
                and duck_res.get("backend_used") != "json_fallback"
                and pathlib.Path(validated_duckdb_out).exists()
            ),
            "db_path": validated_duckdb_out,
            "table_counts": duck_res.get("table_counts") or {},
        }
    else:
        det = duckdb_mod.detect_duckdb_backend(norm_backend)
        analytics_backend = {
            "requested_backend": norm_backend,
            "backend_used": "json_fallback",
            "duckdb_available": det.get("backend_family") == "duckdb",
            "duckdb_version": det.get("duckdb_version"),
            "materialized": False,
            "db_path": None,
            "table_counts": {},
        }

    return {
        "telemetry_path": str(telemetry_path),
        "manifest_path": str(manifest_path),
        "telemetry_sha256": telemetry_sha,
        "manifest_sha256": manifest_sha,
        "meta": telemetry["meta"],
        "window_config": win_cfg,
        "comparison_summary": comparison_summary,
        "layers": telemetry["layers"],
        "repos": repos_public,
        "monthly_series": monthly_series,
        "vibes_provenance": vibes_provenance,
        "bus_factor_and_hotspots": bus_factor_payload,
        "analytics_backend": analytics_backend,
    }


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
    result: dict[str, Any],
    *,
    max_bytes: int = MAX_SUMMARY_JSON_BYTES,
    include_tables: bool = False,
    cap_json: bool = True,
) -> dict[str, Any]:
    """Build a compact structured stdout summary (JSON-capped <= 8192 B unless cap_json=False for post-TOON capping)."""
    cap = max(512, min(MAX_SUMMARY_JSON_BYTES, int(max_bytes)))
    meta = result.get("meta") or {}
    priv_mode = str(meta.get("privacy_mode") or "auto")
    strip_home = priv_mode in ("auto", "strict", "internal") or bool(meta.get("public_share_safe"))
    basename_only = priv_mode in ("auto", "strict")
    l3 = (result.get("layers") or {}).get("solo_and_agent_deduped") or {}
    live = ((result.get("layers") or {}).get("solo_ownership_split") or {}).get("owned_live_codebase_snapshot") or {}
    vp = result.get("vibes_provenance") or {}
    vp_port = vp.get("portfolio") or {}
    vp_split = vp_port.get("ai_vs_human_split") or {}
    vp_rw14 = (vp_port.get("rework_churn") or {}).get("14d") or {}
    bfh = result.get("bus_factor_and_hotspots") or {}
    bf = bfh.get("bus_factor") or {}
    hs = bfh.get("hotspots") or {}
    ab = result.get("analytics_backend") or {}

    summary: dict[str, Any] = {
        "status": "PASS",
        "schema_version": SCHEMA_VERSION,
        "telemetry_path": _safe_summary_path(result.get("telemetry_path"), strip_home=strip_home, basename_only=basename_only),
        "manifest_path": _safe_summary_path(result.get("manifest_path"), strip_home=strip_home, basename_only=basename_only),
        "telemetry_sha256": result.get("telemetry_sha256", ""),
        "manifest_sha256": result.get("manifest_sha256", ""),
        "window_config": result.get("window_config") or {},
        "comparison_has_data": bool((result.get("comparison_summary") or {}).get("has_data", False)),
        "public_share_safe": bool(meta.get("public_share_safe", False)),
        "maestro_detected": bool(meta.get("maestro_detected", False)),
        "primary_commits": int(l3.get("commits", 0)),
        "active_repos": int(l3.get("active_repos_count", 0)),
        "active_subsystems": int(l3.get("active_subsystems_count", 0)),
        "strict_programming_live_loc": int(live.get("programming_code_lines", 0)),
        "vibes": {
            "status": vp.get("status", "not_present"),
            "repos_with_vibes": int(vp_port.get("repos_with_vibes", 0)),
            "repos_correlated": int(vp_port.get("repos_correlated", 0)),
            "vibes_attested_commits": int(vp_split.get("vibes_attested_commits", 0)),
            "human_only_commits": int(vp_split.get("human_only_commits", 0)),
            "rework_14d_vibes_pct": (vp_rw14.get("vibes_attested") or {}).get("rework_rate_pct"),
            "rework_14d_human_pct": (vp_rw14.get("human_only") or {}).get("rework_rate_pct"),
            "rework_14d_delta_pct": vp_rw14.get("delta_rework_pct"),
        },
        "bus_factor": {
            "status": bfh.get("status", "solo_mode_na"),
            "author_mode": bfh.get("author_mode", l3.get("author_mode", "solo")),
            "silo_subsystems_count": int(bf.get("silo_subsystems_count", 0)),
            "knowledge_silo_pct": bf.get("knowledge_silo_pct"),
            "min_bus_factor": bf.get("min_bus_factor"),
            "burning_files_count": int(hs.get("burning_files_count", 0)),
            "top_hotspots_count": len(hs.get("top_files") or []),
        },
        "analytics_backend": {
            "requested_backend": ab.get("requested_backend", "auto"),
            "backend_used": ab.get("backend_used", "json_fallback"),
            "materialized": bool(ab.get("materialized", False)),
            "db_path": _safe_summary_path(ab.get("db_path"), strip_home=strip_home, basename_only=basename_only),
        },
    }

    if include_tables:
        summary["repos"] = [
            {
                "display_name": r.get("display_name"),
                "visibility": r.get("visibility"),
                "commits": int(r.get("commits", 0)),
                "prog_ins": int(r.get("prog_ins", 0)),
                "prog_del": int(r.get("prog_del", 0)),
                "ai_commits": int(r.get("ai_co_authored", 0)),
                "test_commits": int(r.get("test_commits", 0)),
                "first_date": r.get("first_date"),
                "last_date": r.get("last_date"),
            }
            for r in (result.get("repos") or [])
        ]
        summary["by_language"] = [
            {
                "language": row.get("language"),
                "files": int(row.get("files", 0)),
                "code_lines": int(row.get("code_lines", 0)),
                "is_programming": bool(row.get("is_programming", False)),
            }
            for row in (live.get("by_language") or [])
        ]
        summary["monthly_series"] = [
            {
                "month": m.get("month"),
                "commits": int(m.get("solo_commits", 0)),
                "active_days": int(m.get("active_days", 0)),
                "commits_per_day": m.get("commits_per_active_day", 0.0),
                "prog_ins": int(m.get("programming_code_insertions", 0)),
                "ai_pct": m.get("ai_co_authored_pct", 0.0),
                "repos": int(m.get("active_repos_count", 0)),
                "subsystems": int(m.get("active_subsystems_count", 0)),
            }
            for m in (result.get("monthly_series") or [])
        ]

    if not cap_json:
        return summary

    def _byte_len(obj: dict[str, Any]) -> int:
        return len(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) + 1

    if _byte_len(summary) > cap:
        for drop_key in ("window_config", "analytics_backend", "bus_factor", "vibes", "telemetry_path", "manifest_path"):
            summary.pop(drop_key, None)
            if _byte_len(summary) <= cap:
                break
    if _byte_len(summary) > cap:
        raise RuntimeError(f"Compact summary JSON exceeded {cap}-byte budget ({_byte_len(summary)} bytes)")
    return summary


def _git_commit_synthetic(repo: pathlib.Path, rel_file: str, content: str, msg: str, date_iso: str, author_name: str, author_email: str) -> None:
    target = repo / rel_file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    run_git(repo, ["add", rel_file])
    env = git_env()
    env["GIT_AUTHOR_NAME"] = author_name
    env["GIT_AUTHOR_EMAIL"] = author_email
    env["GIT_COMMITTER_NAME"] = author_name
    env["GIT_COMMITTER_EMAIL"] = author_email
    env["GIT_AUTHOR_DATE"] = date_iso
    env["GIT_COMMITTER_DATE"] = date_iso
    proc = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgSign=false", "-C", str(repo), "commit", "-m", msg],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Synthetic git commit failed: {proc.stderr}")


def run_self_test() -> None:
    """Self-test single-repo, multi-folder overlap dedup, empty/corrupted repos, team mode, worktree dedup, complexity, .neckbeard.json reuse, privacy leak gate, and SHA-256 verification."""
    with tempfile.TemporaryDirectory(prefix="pacemaker-audit-selftest-") as td:
        base = pathlib.Path(td)

        # --- Case 1: Single standalone repo passed directly as --root <repo> (0 remotes, 3 commits, multiple subsystems, non-ASCII filename) ---
        solo_repo = base / "SingleStealthApp"
        solo_repo.mkdir(parents=True)
        run_git(solo_repo, ["init", "-b", "main"])
        _git_commit_synthetic(
            solo_repo, "src/auth/login.py", "def login(u):\n    return bool(u)\n",
            "feat: auth module", "2026-02-02T10:00:00-05:00", "Alex Dev", "alex@example.com"
        )
        _git_commit_synthetic(
            solo_repo, "src/api/routes.py", "def handle():\n    return 200\n",
            "feat: api module", "2026-02-03T11:00:00-05:00", "Alex Dev", "alex@example.com"
        )
        _git_commit_synthetic(
            solo_repo, "tests/test_café.py", "def test_ok():\n    assert True\n",
            "test: non-ascii filename test", "2026-02-04T12:00:00-05:00", "Alex Dev", "alex@example.com"
        )
        out_single = base / "out-single"
        res_single = analyze_workspace(
            root_dir=solo_repo,
            out_dir=out_single,
            authors_arg="Alex Dev,alex@example.com",
            privacy_mode="auto",
            verify=True,
        )
        single_raw = json.loads((out_single / "raw_telemetry.json").read_text(encoding="utf-8"))
        assert "SingleStealthApp" not in json.dumps(single_raw), "Single private repo leaked!"
        assert single_raw["layers"]["solo_and_agent_deduped"]["commits"] == 3
        assert single_raw["layers"]["solo_and_agent_deduped"]["active_repos_count"] == 1
        assert single_raw["layers"]["solo_and_agent_deduped"]["active_subsystems_count"] >= 3, (
            f"Expected >= 3 subsystems (src/auth, src/api, tests), got {single_raw['layers']['solo_and_agent_deduped']['active_subsystems_count']}"
        )
        assert len(single_raw["weekly_series"]) >= 1
        assert single_raw["weekly_series"][0]["active_subsystems_count"] >= 3

        # --- Case 2 & 3 & 4: Multi-folder (--root dirA --root dirA/priv_repo --root dirB) + overlapping dedup + empty repo + corrupted .git + worktree + .neckbeard.json + --all-authors ---
        dir_a = base / "folderA"
        dir_b = base / "folderB"
        out = base / "out-multi"
        dir_a.mkdir(parents=True)
        dir_b.mkdir(parents=True)

        # Private local-only repo with .neckbeard.json
        priv_repo = dir_a / "TopSecretStealthEngine"
        priv_repo.mkdir()
        run_git(priv_repo, ["init", "-b", "main"])
        (priv_repo / ".neckbeard.json").write_text(
            json.dumps({"trustBoundaries": ["fs-read", "git-exec"], "invariants": ["no-symlink"]}),
            encoding="utf-8",
        )
        _git_commit_synthetic(
            priv_repo, "src/core.py", "def run():\n    return 42\n",
            "feat: initial baseline", "2026-01-10T10:00:00-05:00", "Alex Dev", "alex@example.com"
        )
        _git_commit_synthetic(
            priv_repo, "package-lock.json", "{\n" + '  "a": 1,\n' * 120 + '  "z": 2\n}\n',
            "chore: add lockfile", "2026-01-11T10:00:00-05:00", "Alex Dev", "alex@example.com"
        )
        _git_commit_synthetic(
            priv_repo, "tests/test_core.py", "def test_run():\n    assert True\n",
            "MAESTRO: add core tests\n\nCo-Authored-By: Claude <noreply@anthropic.com>",
            "2026-03-15T14:00:00-05:00", "Alex Dev", "alex@example.com"
        )
        _git_commit_synthetic(
            priv_repo, "README.md", "# Docs\n\nOverview\n",
            "Revert \"temp experiment\"",
            "2026-03-16T15:00:00-05:00", "Alex Dev", "alex@example.com"
        )

        # Linked worktree inside dir_b pointing to priv_repo in dir_a
        wt_path = dir_b / "TopSecretStealthEngine-wt"
        run_git(priv_repo, ["worktree", "add", "-b", "wt-branch", str(wt_path)])

        # Public-evidence repo in dir_b with a teammate commit
        pub_repo = dir_b / "open-toolkit"
        pub_repo.mkdir()
        run_git(pub_repo, ["init", "-b", "main"])
        run_git(pub_repo, ["remote", "add", "origin", "https://github.com/alex/open-toolkit.git"])
        _git_commit_synthetic(
            pub_repo, "LICENSE", "MIT License\n",
            "chore: add MIT license", "2026-02-01T09:00:00-05:00", "Alex Dev", "alex@example.com"
        )
        _git_commit_synthetic(
            pub_repo, "src/index.ts", "export const ok = true;\n",
            "feat: add ts entrypoint", "2026-03-20T11:00:00-05:00", "Alex Dev", "alex@example.com"
        )
        _git_commit_synthetic(
            pub_repo, "src/peer.ts", "export const peer = 1;\n",
            "feat: teammate commit", "2026-03-21T11:00:00-05:00", "Sam Peer", "sam@example.com"
        )

        # Empty repo (0 commits, unborn HEAD) in dir_b
        empty_repo = dir_b / "brand-new-empty"
        empty_repo.mkdir()
        run_git(empty_repo, ["init", "-b", "main"])

        # Corrupted .git checkout in dir_b (must be skipped gracefully with warning!)
        corrupt_repo = dir_b / "broken-git-checkout"
        corrupt_repo.mkdir()
        (corrupt_repo / ".git").write_text("gitdir: /nonexistent/corrupted/path\n", encoding="utf-8")

        # Excluded repo in dir_a
        excluded_repo = dir_a / "scratch-ignore"
        excluded_repo.mkdir()
        run_git(excluded_repo, ["init", "-b", "main"])
        _git_commit_synthetic(
            excluded_repo, "main.py", "print(1)\n",
            "chore: should be excluded", "2026-03-22T11:00:00-05:00", "Alex Dev", "alex@example.com"
        )

        # Pass overlapping roots: dir_a AND dir_a/TopSecretStealthEngine AND dir_b!
        res = analyze_workspace(
            roots=[dir_a, priv_repo, dir_b],
            out_dir=out,
            authors_arg="Alex Dev,alex@example.com",
            privacy_mode="auto",
            exclude_names="scratch-ignore",
            verify=True,
        )

        raw_text = (out / "raw_telemetry.json").read_text(encoding="utf-8")
        raw_obj = json.loads(raw_text)
        assert "TopSecretStealthEngine" not in raw_text, "Private repo name leaked into raw_telemetry.json!"
        assert "open-toolkit" in raw_text, "Verified public repo name should appear in raw_telemetry.json"
        assert raw_obj["workspace_inventory"]["roots_scanned_count"] == 3
        assert raw_obj["workspace_inventory"]["overlapping_checkouts_deduped"] == 1
        assert raw_obj["workspace_inventory"]["empty_checkouts"] >= 1
        assert raw_obj["workspace_inventory"]["corrupted_or_unreadable_checkouts"] == 1

        layers = res["layers"]
        # Raw sees 4 in priv_repo (deduped overlap!) + 4 in worktree + 3 in pub_repo = 11
        assert layers["raw_all_repos"]["commits"] == 11, f"Expected 11 raw commits, got {layers['raw_all_repos']['commits']}"
        # Deduped eliminates worktree double counting -> 7 unique commits (4 priv + 3 pub)
        assert layers["deduped_all_commits"]["commits"] == 7, f"Expected 7 deduped commits, got {layers['deduped_all_commits']['commits']}"
        # Solo mode excludes Sam Peer -> 6 solo commits
        assert layers["solo_and_agent_deduped"]["commits"] == 6
        assert layers["solo_and_agent_deduped"]["programming_code_insertions"] == 5, (
            f"Expected 5 strict programming lines, got {layers['solo_and_agent_deduped']['programming_code_insertions']}"
        )
        assert layers["solo_and_agent_deduped"]["co_authored_by_ai_commits"] == 1
        assert layers["solo_and_agent_deduped"]["orchestration_marked_commits"] == 1
        assert layers["solo_and_agent_deduped"]["test_touching_commits"] == 1
        assert layers["solo_and_agent_deduped"]["revert_commits"] == 1
        trust_reuse = layers["solo_ownership_split"]["owned_live_codebase_snapshot"]["trust_boundary_reuse"]
        assert trust_reuse["neckbeard_ledgers_ingested"] == 1
        assert trust_reuse["neckbeard_trust_boundaries"] == 2

        # Team mode (--all-authors) includes Sam Peer -> 7 commits & 2 unique authors
        out_team = base / "out-team"
        res_team = analyze_workspace(
            roots=[dir_a, dir_b],
            out_dir=out_team,
            all_authors=True,
            privacy_mode="auto",
            exclude_names="scratch-ignore",
            verify=True,
        )
        assert res_team["layers"]["solo_and_agent_deduped"]["commits"] == 7
        assert res_team["layers"]["solo_and_agent_deduped"]["unique_authors_count"] == 2
        assert res_team["layers"]["solo_and_agent_deduped"]["author_mode"] == "team"

        # Verify Rust inline #[cfg(test)] stripping & complexity metrics
        rust_sample = (
            "pub async fn fetch(ok: bool) -> i32 {\n"
            "    if ok && true {\n"
            "        return 1;\n"
            "    }\n"
            "    0\n"
            "}\n"
            "#[cfg(test)]\n"
            "mod tests {\n"
            "    fn huge_test() { if true { if true { } } }\n"
            "}\n"
        )
        rcx = analyze_production_file_complexity(rust_sample, "Rust")
        assert rcx["functions"] == 1, f"Inline #[cfg(test)] leaked into function count: {rcx}"
        assert rcx["decisions"] == 2, f"Expected 2 decisions (if, &&), got {rcx}"
        assert rcx["systems_ops"] >= 1, f"Expected async systems op, got {rcx}"

        live_cx = layers["solo_ownership_split"]["owned_live_codebase_snapshot"]["code_complexity"]
        assert live_cx["prod_files_analyzed"] >= 2
        assert live_cx["functions"] >= 1
        assert raw_obj["schema_version"] == "3.0.0"
        assert raw_obj["window_config"]["preset"] == "all-time"
        assert raw_obj["window_config"]["comparison_mode"] == "intra_window_era"
        assert raw_obj["comparison_summary"]["has_data"] is False
        assert raw_obj["meta"]["maestro_detected"] is True
        assert raw_obj["layers"]["solo_and_agent_deduped"]["maestro_detected"] is True
        assert single_raw["meta"]["maestro_detected"] is False

        # --- Case 5: Quarterly window (--window quarterly --quarter 2026-Q4) with Q3 & Q4 commits + debt_hotspots + Auto Run Docs Maestro detection ---
        q_ws = base / "quarterly-ws"
        q_ws.mkdir(parents=True)

        q_priv = q_ws / "QuarterlyStealthApp"
        q_priv.mkdir()
        run_git(q_priv, ["init", "-b", "main"])
        # Commit in 2026-Q1 (outside both Q4 and Q3 — must be excluded from both!)
        _git_commit_synthetic(
            q_priv, "src/legacy.py", "def old():\n    return 0\n",
            "feat: Q1 legacy", "2026-02-01T10:00:00-05:00", "Alex Dev", "alex@example.com"
        )
        # Commits in 2026-Q3 (comparison prior period: 2026-07-01..2026-09-30)
        _git_commit_synthetic(
            q_priv, "src/alpha/a.py", "def a():\n    return 1\n",
            "feat: Q3 alpha", "2026-07-10T10:00:00-05:00", "Alex Dev", "alex@example.com"
        )
        # Vertical slice + cross-subsystem commit in Q3 (two files in one commit)
        (q_priv / "src" / "beta").mkdir(parents=True, exist_ok=True)
        (q_priv / "tests").mkdir(parents=True, exist_ok=True)
        (q_priv / "src" / "beta" / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")
        (q_priv / "tests" / "test_b.py").write_text("def test_b():\n    assert True\n", encoding="utf-8")
        run_git(q_priv, ["add", "src/beta/b.py", "tests/test_b.py"])
        env_q3 = git_env()
        env_q3["GIT_AUTHOR_NAME"] = env_q3["GIT_COMMITTER_NAME"] = "Alex Dev"
        env_q3["GIT_AUTHOR_EMAIL"] = env_q3["GIT_COMMITTER_EMAIL"] = "alex@example.com"
        env_q3["GIT_AUTHOR_DATE"] = env_q3["GIT_COMMITTER_DATE"] = "2026-08-15T11:00:00-05:00"
        subprocess.run(
            ["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgSign=false", "-C", str(q_priv), "commit", "-m", "feat: Q3 vertical slice"],
            capture_output=True, text=True, env=env_q3, check=True,
        )
        _git_commit_synthetic(
            q_priv, "docs/notes.md", "# Q3 Notes\n",
            "Revert \"Q3 doc experiment\"", "2026-09-20T12:00:00-05:00", "Alex Dev", "alex@example.com"
        )

        # Commits in 2026-Q4 (selected review window: 2026-10-01..2026-12-31)
        big_py = "\n".join(f"def fn_{i}(x):\n    return x + {i}" for i in range(430)) + "\n"  # 860 non-empty prod lines
        _git_commit_synthetic(
            q_priv, "src/monolith.py", big_py,
            "feat: Q4 monolith", "2026-10-05T10:00:00-05:00", "Alex Dev", "alex@example.com"
        )
        # Rust file: 700 prod lines + 250 #[cfg(test)] lines -> MUST NOT trigger >800 oversized_files!
        rust_mixed = (
            "\n".join(f"pub fn r_{i}() -> i32 {{ {i} }}" for i in range(700))
            + "\n#[cfg(test)]\nmod tests {\n"
            + "\n".join(f"    fn t_{i}() {{ assert_eq!({i}, {i}); }}" for i in range(250))
            + "\n}\n"
        )
        _git_commit_synthetic(
            q_priv, "src/lib.rs", rust_mixed,
            "feat: Q4 rust with inline tests", "2026-11-11T10:00:00-05:00", "Alex Dev", "alex@example.com"
        )

        # Second owned repo with CI workflow + Auto Run Docs/ (triggers maestro_detected without MAESTRO commit msg) + doc sprawl (21 .md vs 1 .py)
        q_ci = q_ws / "ci-maestro-sprawl"
        q_ci.mkdir()
        run_git(q_ci, ["init", "-b", "main"])
        run_git(q_ci, ["remote", "add", "origin", "https://github.com/alex/ci-maestro-sprawl.git"])
        (q_ci / "LICENSE").write_text("MIT\n", encoding="utf-8")
        (q_ci / ".github" / "workflows").mkdir(parents=True, exist_ok=True)
        (q_ci / ".github" / "workflows" / "ci.yml").write_text("name: CI\non: push\n", encoding="utf-8")
        (q_ci / "Auto Run Docs").mkdir(parents=True, exist_ok=True)
        (q_ci / "Auto Run Docs" / "plan.md").write_text("# Plan\n", encoding="utf-8")
        for idx_md in range(20):
            (q_ci / "docs").mkdir(parents=True, exist_ok=True)
            (q_ci / "docs" / f"doc_{idx_md:02d}.md").write_text(f"# Doc {idx_md}\n", encoding="utf-8")
        (q_ci / "src").mkdir(parents=True, exist_ok=True)
        (q_ci / "src" / "app.py").write_text("def main():\n    return 1\n", encoding="utf-8")
        run_git(q_ci, ["add", "."])
        env_q4 = git_env()
        env_q4["GIT_AUTHOR_NAME"] = env_q4["GIT_COMMITTER_NAME"] = "Alex Dev"
        env_q4["GIT_AUTHOR_EMAIL"] = env_q4["GIT_COMMITTER_EMAIL"] = "alex@example.com"
        env_q4["GIT_AUTHOR_DATE"] = env_q4["GIT_COMMITTER_DATE"] = "2026-12-01T15:00:00-05:00"
        subprocess.run(
            ["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgSign=false", "-C", str(q_ci), "commit", "-m", "feat: Q4 ci and docs"],
            capture_output=True, text=True, env=env_q4, check=True,
        )

        # Strict privacy quarterly Q4 run
        out_q4_strict = base / "out-q4-strict"
        analyze_workspace(
            root_dir=q_ws,
            out_dir=out_q4_strict,
            authors_arg="Alex Dev,alex@example.com",
            privacy_mode="strict",
            window="quarterly",
            quarter="2026-Q4",
            verify=True,
        )
        q4_strict_text = (out_q4_strict / "raw_telemetry.json").read_text(encoding="utf-8")
        q4_strict = json.loads(q4_strict_text)
        assert "QuarterlyStealthApp" not in q4_strict_text, "Private repo leaked in strict quarterly mode!"
        assert "monolith.py" not in q4_strict_text, "Private oversized file path leaked in strict mode!"
        assert q4_strict["privacy_policy"]["privacy_mode"] == "strict"
        assert q4_strict["privacy_policy"]["public_share_safe"] is True
        assert q4_strict["meta"]["public_share_safe"] is True
        assert q4_strict["meta"]["maestro_detected"] is True
        assert q4_strict["layers"]["solo_and_agent_deduped"]["maestro_detected"] is True

        wc = q4_strict["window_config"]
        assert wc == {
            "preset": "quarterly",
            "since": "2026-10-01",
            "until": "2026-12-31",
            "calendar_days": 92,
            "comparison_mode": "prior_period",
            "comparison_since": "2026-07-01",
            "comparison_until": "2026-09-30",
            "comparison_calendar_days": 92,
        }, f"Unexpected window_config: {wc}"

        # Q4 has exactly 3 commits (2 in q_priv + 1 in q_ci); Q1 & Q3 excluded!
        assert q4_strict["layers"]["solo_and_agent_deduped"]["commits"] == 3, (
            f"Expected 3 Q4 commits, got {q4_strict['layers']['solo_and_agent_deduped']['commits']}"
        )
        cs = q4_strict["comparison_summary"]
        assert cs["has_data"] is True
        assert cs["commits"] == 3, f"Expected 3 Q3 comparison commits, got {cs['commits']}"
        assert cs["active_days"] == 3
        assert cs["commits_per_active_day"] == 1.0
        assert cs["programming_code_insertions"] == 6, f"Expected 6 Q3 programming lines (a.py + b.py + test_b.py), got {cs['programming_code_insertions']}"
        assert cs["test_touching_pct"] == 33.33
        assert cs["vertical_slice_pct"] == 33.33
        assert cs["cross_subsystem_2plus_pct"] == 33.33
        assert cs["revert_rate_pct"] == 33.33
        assert cs["doc_touching_pct"] == 33.33
        assert cs["active_repos_count"] == 1
        assert cs["active_subsystems_count"] >= 3
        assert cs["p90_diff_lines"] >= cs["median_diff_lines"]

        hotspots_strict = q4_strict["layers"]["solo_ownership_split"]["owned_live_codebase_snapshot"]["debt_hotspots"]
        assert len(hotspots_strict["oversized_files"]) == 1, f"Expected 1 oversized file (Rust inline tests excluded), got {hotspots_strict['oversized_files']}"
        assert hotspots_strict["oversized_files"][0]["file"] == "<private-repo>/module.py"
        assert hotspots_strict["oversized_files"][0]["prod_lines"] == 860
        assert len(hotspots_strict["repos_missing_ci"]) == 1
        assert len(hotspots_strict["doc_to_code_sprawl_repos"]) == 1
        assert hotspots_strict["doc_to_code_sprawl_repos"][0]["md_files"] == 21
        assert hotspots_strict["doc_to_code_sprawl_repos"][0]["prod_files"] == 1

        # --- Case 6: Custom window + explicit baseline ---
        out_custom = base / "out-custom"
        analyze_workspace(
            root_dir=q_ws,
            out_dir=out_custom,
            authors_arg="Alex Dev,alex@example.com",
            privacy_mode="local",
            window="custom",
            since="2026-10-01",
            until="2026-10-31",
            baseline_since="2026-07-01",
            baseline_until="2026-07-31",
            verify=True,
        )
        custom_raw = json.loads((out_custom / "raw_telemetry.json").read_text(encoding="utf-8"))
        assert custom_raw["window_config"]["preset"] == "custom"
        assert custom_raw["window_config"]["calendar_days"] == 31
        assert custom_raw["window_config"]["comparison_mode"] == "explicit_baseline"
        assert custom_raw["window_config"]["comparison_since"] == "2026-07-01"
        assert custom_raw["window_config"]["comparison_until"] == "2026-07-31"
        assert custom_raw["layers"]["solo_and_agent_deduped"]["commits"] == 1
        assert custom_raw["comparison_summary"]["has_data"] is True
        assert custom_raw["comparison_summary"]["commits"] == 1

        # --- Case 7: Privacy local vs internal vs strict ---
        assert custom_raw["privacy_policy"]["privacy_mode"] == "local"
        assert custom_raw["privacy_policy"]["public_share_safe"] is False
        assert custom_raw["meta"]["public_share_safe"] is False
        local_hotspots = custom_raw["layers"]["solo_ownership_split"]["owned_live_codebase_snapshot"]["debt_hotspots"]
        assert local_hotspots["oversized_files"][0]["repo_display"] == "QuarterlyStealthApp"
        assert local_hotspots["oversized_files"][0]["file"] == "src/monolith.py"
        assert "QuarterlyStealthApp" in local_hotspots["repos_missing_ci"]
        assert "ci-maestro-sprawl" not in local_hotspots["repos_missing_ci"]

        out_internal = base / "out-internal"
        analyze_workspace(
            root_dir=q_ws,
            out_dir=out_internal,
            authors_arg="Alex Dev,alex@example.com",
            privacy_mode="internal",
            window="quarterly",
            quarter="2026-Q4",
            verify=True,
        )
        internal_raw = json.loads((out_internal / "raw_telemetry.json").read_text(encoding="utf-8"))
        assert internal_raw["privacy_policy"]["privacy_mode"] == "internal"
        assert internal_raw["privacy_policy"]["public_share_safe"] is False
        assert any(r["display_name"] == "QuarterlyStealthApp" for r in internal_raw["repos"])

        # Hostile leak gate tests: $HOME leak blocked in internal mode; hotspot repo name leak blocked in strict mode
        injected_internal = json.loads(json.dumps(internal_raw))
        injected_internal["warnings"].append({"code": "test", "message": f"leaked {pathlib.Path.home()}/secret"})
        internal_leaks = assert_zero_privacy_leaks(injected_internal, ["QuarterlyStealthApp"], [q_ws], privacy_mode="internal")
        assert "home_directory_path" in internal_leaks, f"Expected $HOME leak catch in internal mode, got {internal_leaks}"

        injected_strict = json.loads(json.dumps(q4_strict))
        injected_strict["layers"]["solo_ownership_split"]["owned_live_codebase_snapshot"]["debt_hotspots"]["oversized_files"][0]["file"] = "QuarterlyStealthApp/monolith.py"
        strict_leaks = assert_zero_privacy_leaks(injected_strict, ["QuarterlyStealthApp"], [q_ws], privacy_mode="strict")
        assert strict_leaks, "Expected strict leak gate to catch injected private repo name in debt_hotspots"

        # Ergonomic --window quarterly --year 2026 --quarter Q1 normalization & legacy --privacy open -> local alias
        q1_cfg = resolve_window_config(window_preset="quarterly", year=2026, quarter="Q1")
        assert q1_cfg["preset"] == "quarterly"
        assert q1_cfg["since"] == "2026-01-01"
        assert q1_cfg["until"] == "2026-03-31"
        assert q1_cfg["calendar_days"] == 90
        assert q1_cfg["comparison_mode"] == "prior_period"

        out_open_alias = base / "out-open-alias"
        analyze_workspace(
            root_dir=q_ws,
            out_dir=out_open_alias,
            authors_arg="Alex Dev,alex@example.com",
            privacy_mode="open",
            window="quarterly",
            year=2026,
            quarter="Q1",
            verify=True,
        )
        open_alias_raw = json.loads((out_open_alias / "raw_telemetry.json").read_text(encoding="utf-8"))
        assert open_alias_raw["privacy_policy"]["privacy_mode"] == "local"
        assert open_alias_raw["privacy_policy"]["public_share_safe"] is False
        assert open_alias_raw["meta"]["privacy_mode"] == "local"
        assert open_alias_raw["meta"]["public_share_safe"] is False
        assert open_alias_raw["window_config"]["since"] == "2026-01-01"
        assert open_alias_raw["window_config"]["until"] == "2026-03-31"
        assert open_alias_raw["layers"]["solo_and_agent_deduped"]["commits"] == 1

        # Hostile CLI/window validation tests (fail-closed)
        for bad_kwargs in (
            {"window_preset": "quarterly", "quarter": "2026-Q5"},
            {"window_preset": "quarterly", "year": 2026, "quarter": "Q5"},
            {"window_preset": "quarterly", "year": 2025, "quarter": "2026-Q1"},
            {"window_preset": "quarterly", "year": 2026},
            {"window_preset": "custom", "since": "2026-12-01", "until": "2026-11-01"},
            {"window_preset": "custom"},
            {"window_preset": "annual", "quarter": "2026-Q4"},
        ):
            raised = False
            try:
                resolve_window_config(**bad_kwargs)
            except ValueError:
                raised = True
            assert raised, f"Expected ValueError for hostile window config: {bad_kwargs}"

        # --- Case 8: Automatic read-only .ai-audit/ VIBES extraction (blobs hard-blocked, prompts stripped), --no-vibes, symlink refusal, bus-factor + hotspots, DuckDB backend & <= 8192 byte --summary-json ---
        v_repo = base / "VibesPrivateApp"
        v_repo.mkdir()
        run_git(v_repo, ["init", "-b", "main"])
        _git_commit_synthetic(
            v_repo, "src/core/engine.py", "def run(x):\n    if x > 0:\n        return x + 1\n    return 0\n",
            "feat: vibes attested engine", "2026-04-01T10:00:00Z", "Alex Dev", "alex@example.com"
        )
        v_sha1 = run_git(v_repo, ["rev-parse", "HEAD"]).stdout.strip()
        _git_commit_synthetic(
            v_repo, "src/core/engine.py", "def run(x):\n    if x > 0:\n        return x + 2\n    return -1\n",
            "fix: rework engine within 7d", "2026-04-04T10:00:00Z", "Alex Dev", "alex@example.com"
        )
        _git_commit_synthetic(
            v_repo, "src/util/helpers.py", "def helper():\n    return 1\n",
            "feat: human util", "2026-04-10T10:00:00Z", "Sam Peer", "sam@example.com"
        )
        for idx_s in range(4):
            _git_commit_synthetic(
                v_repo, "src/core/engine.py", f"def run(x):\n    return x + {idx_s + 3}\n",
                f"feat: core silo commit {idx_s}", f"2026-04-1{idx_s + 1}T10:00:00Z", "Alex Dev", "alex@example.com"
            )

        decoy_blob_secret = "ghp" + "_DecoyBlobSecretToken998877665544332211"
        decoy_prompt_text = "ULTRA_SECRET_PROMPT_DO_NOT_LEAK_9911"
        audit_dir = v_repo / ".ai-audit"
        (audit_dir / "blobs").mkdir(parents=True, exist_ok=True)
        (audit_dir / "blobs" / "secret_blob.txt").write_text(decoy_blob_secret, encoding="utf-8")
        (audit_dir / "config.json").write_text(
            json.dumps({"standard": "VIBES", "standard_version": "1.3", "assurance_level": "medium"}),
            encoding="utf-8",
        )
        (audit_dir / "manifest.json").write_text(
            json.dumps({
                "entries": {
                    "env_alpha": {
                        "type": "environment",
                        "tool_name": "Antigravity CLI",
                        "model_name": "gemini-4-neon",
                        "assurance_level": "high",
                    },
                    "prompt_blob_1": {
                        "type": "prompt",
                        "description": decoy_prompt_text,
                    },
                }
            }),
            encoding="utf-8",
        )
        (audit_dir / "annotations.jsonl").write_text(
            "\n".join([
                json.dumps({
                    "type": "session",
                    "session_id": "sess-001",
                    "environment_hash": "env_alpha",
                    "timestamp": "2026-04-01T09:59:00Z",
                    "description": decoy_prompt_text,
                }),
                json.dumps({
                    "type": "line",
                    "file_path": "src/core/engine.py",
                    "line_start": 1,
                    "line_end": 4,
                    "commit_hash": v_sha1,
                    "environment_hash": "env_alpha",
                    "action": "create",
                    "timestamp": "2026-04-01T10:00:00Z",
                    "assurance_level": "high",
                    "prompt_text": decoy_prompt_text,
                    "reasoning_text": "SECRET_REASONING_NEVER_EMIT",
                }),
            ]) + "\n",
            encoding="utf-8",
        )

        # (a) Default auto-VIBES + team mode + strict privacy + DuckDB --duckdb-out + --summary-json <= 8192 bytes
        out_vibes = base / "out-vibes-team"
        duck_file = base / "out-vibes-db" / "pacemaker.duckdb"
        res_vibes = analyze_workspace(
            root_dir=v_repo,
            out_dir=out_vibes,
            all_authors=True,
            privacy_mode="strict",
            backend="auto",
            duckdb_out=duck_file,
            verify=True,
        )
        v_raw_text = (out_vibes / "raw_telemetry.json").read_text(encoding="utf-8")
        v_raw = json.loads(v_raw_text)
        assert decoy_blob_secret not in v_raw_text, "Decoy .ai-audit/blobs/ secret leaked!"
        assert decoy_prompt_text not in v_raw_text, "VIBES prompt_text leaked!"
        assert "SECRET_REASONING_NEVER_EMIT" not in v_raw_text, "VIBES reasoning_text leaked!"
        assert "VibesPrivateApp" not in v_raw_text, "Private repo leaked in strict mode!"
        assert "Alex Dev" not in v_raw_text and "Sam Peer" not in v_raw_text, "Author names leaked in strict mode!"
        assert "src/core/engine.py" not in v_raw_text, "Raw file path leaked in strict mode!"
        assert v_raw["vibes_provenance"]["status"] == "correlated"
        assert v_raw["vibes_provenance"]["portfolio"]["ai_vs_human_split"]["vibes_attested_commits"] == 1
        assert v_raw["vibes_provenance"]["portfolio"]["rework_churn"]["7d"]["vibes_attested"]["rework_rate_pct"] == 100.0
        assert v_raw["bus_factor_and_hotspots"]["status"] == "analyzed"
        assert v_raw["bus_factor_and_hotspots"]["bus_factor"]["silo_subsystems_count"] >= 1
        assert res_vibes["analytics_backend"]["backend_used"] in ("duckdb_python", "duckdb_cli", "json_fallback")

        compact_sum = build_compact_summary(res_vibes)
        compact_bytes = len((json.dumps(compact_sum, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8"))
        assert compact_bytes <= MAX_SUMMARY_JSON_BYTES, f"Compact summary exceeded 8192 bytes: {compact_bytes}"
        assert compact_sum["vibes"]["status"] == "correlated"
        assert compact_sum["bus_factor"]["silo_subsystems_count"] >= 1

        # (b) --no-vibes opt-out + zero extra DuckDB files when --duckdb-out omitted + solo mode honest solo_mode_na
        out_no_vibes = base / "out-no-vibes"
        res_no_vibes = analyze_workspace(
            root_dir=v_repo,
            out_dir=out_no_vibes,
            authors_arg="Alex Dev,alex@example.com",
            privacy_mode="strict",
            include_vibes=False,
            backend="json",
            verify=True,
        )
        assert res_no_vibes["vibes_provenance"]["status"] == "disabled"
        assert res_no_vibes["bus_factor_and_hotspots"]["status"] == "solo_mode_na"
        assert res_no_vibes["analytics_backend"]["backend_used"] == "json_fallback"
        assert res_no_vibes["analytics_backend"]["materialized"] is False
        assert sorted(p.name for p in out_no_vibes.iterdir()) == ["raw_telemetry.json", "repo_manifest.json"]

        # (c) Symlinked .ai-audit/ directory refused fail-closed
        sym_repo = base / "SymVibesRepo"
        sym_repo.mkdir()
        run_git(sym_repo, ["init", "-b", "main"])
        _git_commit_synthetic(
            sym_repo, "src/app.py", "def ok():\n    return 1\n",
            "feat: init", "2026-04-02T10:00:00Z", "Alex Dev", "alex@example.com"
        )
        outside_audit = base / "outside-audit"
        outside_audit.mkdir()
        (sym_repo / ".ai-audit").symlink_to(outside_audit)
        sym_refused = False
        try:
            analyze_workspace(
                root_dir=sym_repo,
                out_dir=base / "out-sym-refused",
                authors_arg="Alex Dev,alex@example.com",
                privacy_mode="strict",
            )
        except vibes_mod.SymlinkRefusalError:
            sym_refused = True
        assert sym_refused, "Expected fail-closed SymlinkRefusalError on symlinked .ai-audit/ directory!"

        print(
            "analyze_velocity.py --self-test PASS (schema 3.0.0: single-repo, multi-folder overlap dedup, "
            "empty/corrupted repos, team mode, worktree dedup, subsystem concurrency, strict LOC, complexity vector, "
            ".neckbeard.json & .ai-audit/ VIBES reuse, --no-vibes & symlink refusal, bus-factor & hotspots, "
            "optional DuckDB backend & <=8 KiB summary-json, quarterly QoQ & custom comparison windows, "
            "debt_hotspots, maestro_detected, style-aware privacy modes strict/internal/local, hostile fail-closed gates, SHA-256 verified)"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="PaceMaker armored 4-layer git velocity analyzer (1 repo to 100+ repos)")
    parser.add_argument("--root", action="append", dest="root_list", default=[], help="Workspace folder or direct git repo path (repeatable)")
    parser.add_argument("--roots", type=str, default=None, help="Comma-separated list of workspace folders or direct git repo paths")
    parser.add_argument("--out", type=pathlib.Path, help="Output directory for raw_telemetry.json and repo_manifest.json")
    parser.add_argument("--authors", type=str, default=None, help="Comma-separated author names/emails (default: auto-detect via git config)")
    parser.add_argument("--all-authors", "--team", action="store_true", dest="all_authors", help="Include all human & owned-agent contributors (team/repo-wide health mode)")
    parser.add_argument("--exclude", action="append", dest="exclude_list", default=[], help="Comma-separated folder/repo names to exclude (repeatable)")
    parser.add_argument("--privacy", choices=PRIVACY_CLI_CHOICES, metavar="{auto,strict,internal,local}", default="auto", help="Privacy mode: auto|strict (public-safe) or internal|local (unredacted names) (default: auto)")
    parser.add_argument("--window", choices=WINDOW_PRESETS, default="all-time", help="Review timeline window preset (default: all-time)")
    parser.add_argument("--year", type=int, default=None, help="Calendar year YYYY for --window annual or combined with --quarter Q1..Q4 (default: trailing 365 days)")
    parser.add_argument("--quarter", type=str, default=None, help="Calendar quarter YYYY-Q1..Q4 (or Q1..Q4 with --year YYYY) for --window quarterly (default: trailing 90 days)")
    parser.add_argument("--since", type=str, default=None, help="Start date YYYY-MM-DD (required for --window custom; optional bound for presets)")
    parser.add_argument("--until", type=str, default=None, help="End date YYYY-MM-DD (optional bound for any window preset)")
    parser.add_argument("--baseline-since", type=str, default=None, help="Optional explicit comparison baseline start date YYYY-MM-DD")
    parser.add_argument("--baseline-until", type=str, default=None, help="Optional explicit comparison baseline end date YYYY-MM-DD")
    parser.add_argument("--cutoff", type=str, default=None, help="Optional ISO-8601 UTC cutoff timestamp")
    parser.add_argument("--no-vibes", action="store_true", help="Disable automatic read-only .ai-audit/ VIBES provenance extraction")
    parser.add_argument("--backend", choices=ANALYTICS_BACKENDS, default="auto", help="Optional analytics backend: auto|duckdb|json (default: auto; writes zero extra files unless --duckdb-out is set)")
    parser.add_argument("--duckdb-out", type=pathlib.Path, default=None, help="Optional output path to materialize a DuckDB analytics database (e.g., .local/pacemaker.duckdb)")
    parser.add_argument("--summary-json", action="store_true", help="Emit compact <= 8192 UTF-8 byte JSON summary to stdout")
    parser.add_argument("--format", type=str, default=None, help="Stdout receipt format: json (default) or toon (encode-only tabular TOON <= 8192 B)")
    parser.add_argument("--toon", action="store_true", help="Shorthand for --format toon (encode-only tabular TOON stdout)")
    parser.add_argument("--json", action="store_true", dest="json_flag", help="Explicitly emit JSON stdout receipt (default; conflicts with --format toon / --toon)")
    parser.add_argument("--verify", action="store_true", help="Re-read and verify canonical SHA-256 digests after write")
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

    all_roots: list[str] = list(args.root_list or [])
    if args.roots:
        all_roots.extend(p.strip() for p in args.roots.split(",") if p.strip())

    if not all_roots or not args.out:
        parser.error("At least one --root/--roots path and --out are required unless --self-test is specified")

    result = analyze_workspace(
        roots=all_roots,
        out_dir=args.out,
        authors_arg=args.authors,
        privacy_mode=args.privacy,
        cutoff_iso=args.cutoff,
        verify=args.verify,
        all_authors=args.all_authors,
        exclude_names=args.exclude_list,
        window=args.window,
        year=args.year,
        quarter=args.quarter,
        since=args.since,
        until=args.until,
        baseline_since=args.baseline_since,
        baseline_until=args.baseline_until,
        include_vibes=not args.no_vibes,
        backend=args.backend,
        duckdb_out=args.duckdb_out,
    )
    if out_fmt == "toon":
        # Cap AFTER TOON encoding (never pre-truncate in JSON before encoding to TOON)
        tabular_summary = build_compact_summary(
            result,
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
        compact = build_compact_summary(result, max_bytes=MAX_SUMMARY_JSON_BYTES)
        out_json = json.dumps(compact, separators=(",", ":"), ensure_ascii=False)
        if len((out_json + "\n").encode("utf-8")) > MAX_SUMMARY_JSON_BYTES:
            raise RuntimeError("Compact --summary-json exceeded 8192-byte budget")
        print(out_json)
        return 0

    print(json.dumps({
        "status": "PASS",
        "schema_version": SCHEMA_VERSION,
        "telemetry_path": result["telemetry_path"],
        "manifest_path": result["manifest_path"],
        "telemetry_sha256": result["telemetry_sha256"],
        "manifest_sha256": result["manifest_sha256"],
        "window_config": result["window_config"],
        "comparison_has_data": result["comparison_summary"]["has_data"],
        "public_share_safe": result["meta"]["public_share_safe"],
        "maestro_detected": result["meta"]["maestro_detected"],
        "primary_commits": result["layers"]["solo_and_agent_deduped"]["commits"],
        "active_repos": result["layers"]["solo_and_agent_deduped"]["active_repos_count"],
        "active_subsystems": result["layers"]["solo_and_agent_deduped"]["active_subsystems_count"],
        "strict_programming_live_loc": result["layers"]["solo_ownership_split"]["owned_live_codebase_snapshot"]["programming_code_lines"],
        "vibes_status": result["vibes_provenance"]["status"],
        "bus_factor_status": result["bus_factor_and_hotspots"]["status"],
        "analytics_backend": result["analytics_backend"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
