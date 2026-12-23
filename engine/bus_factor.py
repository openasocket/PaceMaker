#!/usr/bin/env python3
"""
PaceMaker — Deterministic Git Bus-Factor, Knowledge-Silo & Churn x Complexity Hotspot Analyzer.

Zero-dependency Python 3 module analyzing commit ownership concentration and surviving production
file churn x structural complexity across 1..N git repositories (and/or `raw_telemetry.json`):
  1. Subsystem Bus Factor (Truck Factor):
     - In `--all-authors` / `--team` mode, computes per-subsystem minimum contributor count
       holding >= 80% of window commits and overall `knowledge_silo_pct` (% of active
       subsystems with `bus_factor == 1` and >= 5 window commits).
     - In solo mode (default), reports honestly as `status: "solo_mode_na"` without
       fabricating knowledge-silo alerts.
  2. Churn x Complexity Hotspots ("Burning Files"):
     - Ranks top-10 production source files combining normalized commit touch frequency,
       line churn (insertions + deletions), and structural complexity from live HEAD
       snapshot (oversized LOC > 800, deep nesting >= 20%, decision density, avg LOC/fn).
  3. Privacy-Closed & Bounded (<= 8 KiB):
     - In `--privacy strict` (and for private/unverified repos in `auto`), redacts private
       repo names, author identities, raw subsystem paths, and raw file paths, emitting
       only aggregate counts, silo ratios, and anonymized buckets.
     - Writes full analysis JSON atomically only when `--out <path>` is passed and emits a
       compact JSON summary strictly <= 8192 UTF-8 bytes (including trailing newline) to
       stdout by default.

Usage:
  python3 engine/bus_factor.py --root <repo-or-dir> [--root <dir2>] \\
    [--roots <p1,p2>] [--telemetry raw_telemetry.json] [--manifest repo_manifest.json] \\
    [--all-authors | --team | --authors "Name,email@example.com"] \\
    [--exclude "sandbox,archive"] [--since YYYY-MM-DD] [--until YYYY-MM-DD] \\
    [--privacy auto|strict|internal|local] [--top-k 10] \\
    [--out bus_factor.json] [--verify]
  python3 engine/bus_factor.py --self-test
"""

from __future__ import annotations

import argparse
import collections
import datetime
import errno
import hashlib
import json
import math
import os
import pathlib
import re
import secrets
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

import toon_format as toon_mod  # noqa: E402

SCHEMA_VERSION = "1.0.0"
ENGINE_NAME = "pacemaker.bus_factor"

DEFAULT_MAX_SUMMARY_BYTES = 8192
MIN_SUMMARY_BYTES = 512
MAX_SUMMARY_BYTES_HARD_CAP = 8192

DEFAULT_OWNERSHIP_THRESHOLD_PCT = 80
DEFAULT_SILO_MIN_COMMITS = 5
DEFAULT_TOP_K = 10

MAX_SCAN_DEPTH = 4
GIT_TIMEOUT_SECONDS = 120
MAX_TELEMETRY_BYTES = 134_217_728     # 128 MiB
MAX_MANIFEST_BYTES = 16_777_216       # 16 MiB
MAX_LIVE_BLOB_READ_BYTES = 10_000_000 # 10 MiB
MAX_COMPLEXITY_BLOB_BYTES = 2_000_000 # 2 MiB
MAX_COMPLEXITY_LINE_LENGTH = 4096
MAX_SCAN_DIRS = 50_000
MAX_DISCOVERED_REPOS = 2_000
SCAN_DEADLINE_SECONDS = 120.0
MAX_WALK_NODES = 2_000_000

OVERSIZED_FILE_LINE_THRESHOLD = 800
DEEP_NESTING_ALERT_PCT = 20.0
AVG_FN_LOC_ALERT = 50.0
DATA_DUMP_LINE_THRESHOLD = 5000

PRIVACY_MODES = ("auto", "strict", "internal", "local")
PRIVACY_CLI_CHOICES = ("auto", "strict", "internal", "local", "open")

# macOS OS-level root symlinks (/var -> /private/var, /tmp -> /private/tmp, /etc -> /private/etc)
DARWIN_SYSTEM_ROOT_SYMLINKS = frozenset({"/var", "/tmp", "/etc"})

ALLOWED_SUBPROCESS_ENV_BASE = frozenset({
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TEMP",
    "TMP",
})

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

MINIFIED_SUFFIXES = (
    ".min.js",
    ".min.mjs",
    ".min.cjs",
    ".min.css",
    ".bundle.js",
    ".bundle.css",
    ".map",
)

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

EXT_TO_LANGUAGE: dict[str, str] = {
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

EXTERNAL_BOT_RE = re.compile(
    r"(?:dependabot|renovate|github-actions|snyk-bot|codecov|greenkeeper)",
    re.I,
)
AGENT_AUTHOR_HINT_RE = re.compile(
    r"(?:claude|codex|cursor|copilot|gemini|grok|antigravity|maestro|vibes|agent|auto-run|pipeline-bot)",
    re.I,
)
TEST_PATH_RE = re.compile(
    r"(?:^|/)(?:tests?|__tests__|spec|specs|e2e|integration|unit)/"
    r"|(?:_test\.|\.test\.|\.spec\.|(?<![A-Za-z0-9_])test_[^/]+\.(?:py|js|ts|rs|go|rb)$)",
    re.I,
)
DECISION_TOKEN_RE = re.compile(r"\b(?:if|elif|for|while|match|switch|case|catch)\b|&&|\|\|")
FUNC_DEF_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:def|fn|func|function)\s+[A-Za-z_][A-Za-z0-9_]*"
    r"|^\s*(?:const|let|var)\s+[A-Za-z_][A-Za-z0-9_]*\s*=\s*(?:async\s+)?\([^)]*\)\s*=>"
)
SHELL_TRUE_RE = re.compile(r"\bshell\s*[:=]\s*(?:true|True)\b")
UNSAFE_UNWRAP_RE = re.compile(r"\bunsafe\s*\{|\.unwrap\s*\(")
RUST_CFG_TEST_RE = re.compile(r"^\s*#\[\s*cfg\s*\(\s*test\s*\)\s*\]")
HEX_SHA_RE = re.compile(r"\b[0-9a-f]{40}\b")

# Sanitization & secret scrubbing patterns
ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:\][^\x07\x1b]{0,4096}(?:\x07|\x1b\\)|\[[0-?]{0,64}[ -/]{0,16}[@-~]|[@-Z\\-_])"
)
BIDI_AND_INVISIBLE_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2060-\u2069\u061c\ufeff\U000e0000-\U000e007f]"
)
CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
WIRE_TAG_RE = re.compile(
    r"\[\s{0,16}(?:PACEMAKER|CREW)(?:(?=[\s_\->])[^\]]{0,512})?\]",
    re.I,
)
EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}(?![A-Za-z0-9-])"
)
URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)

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

SCHEMA_VOCAB = frozenset({
    "auto", "strict", "internal", "local", "open", "solo", "team", "high", "medium",
    "low", "watch", "healthy", "analyzed", "solo_mode_na", "no_commits", "no_files",
    "telemetry_fallback", "pass", "fail", "ok", "true", "false", "code", "repo",
    "repos", "subsystem", "hotspot", "contributor", "project", "private", "public",
    "python", "rust", "typescript", "javascript", "go", "shell", "sql", "css", "other",
    "pacemaker", "crew", "maestro", "vibes", "engine", "bus_factor", "hotspots",
    "test", "tests", "docs", "scripts", "skills", "agents", "rules", "hooks", "src",
    "api", "cli", "web", "app", "apps", "core", "lib", "libs", "pkg", "cmd",
})


class BusFactorError(RuntimeError):
    """Base error for bus-factor and hotspot analysis failures."""


class SymlinkRefusalError(BusFactorError):
    """Raised when a symlink is encountered on a guarded path."""


class PrivacyGateError(BusFactorError):
    """Raised when the fail-closed privacy gate detects a leak."""


def normalize_privacy_mode(mode: str | None) -> str:
    m = (mode or "auto").strip().lower()
    if m == "open":
        return "local"
    if m not in PRIVACY_MODES:
        raise ValueError(f"Invalid --privacy mode {mode!r}; expected one of {PRIVACY_CLI_CHOICES}")
    return m


def canonical_sha256(obj: Any) -> str:
    encoded = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def scrub_secrets(text: str) -> str:
    out = text
    for _label, pat in SECRET_PATTERNS:
        out = pat.sub("[REDACTED_SECRET]", out)
    return out


def scrub_text(raw: Any, *, default: str = "", max_chars: int = 120) -> str:
    if raw is None:
        return default
    text = str(raw)
    text = ANSI_ESCAPE_RE.sub("", text)
    text = BIDI_AND_INVISIBLE_RE.sub("", text)
    text = CONTROL_CHARS_RE.sub(" ", text)
    text = WIRE_TAG_RE.sub("[REDACTED_TAG]", text)
    text = EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    text = URL_RE.sub("[REDACTED_URL]", text)
    text = scrub_secrets(text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return default
    return text[:max_chars]


def _is_darwin_system_root_symlink(path: pathlib.Path) -> bool:
    if sys.platform != "darwin":
        return False
    p_str = os.path.abspath(str(path))
    if p_str not in DARWIN_SYSTEM_ROOT_SYMLINKS:
        return False
    try:
        resolved = os.path.realpath(p_str)
    except OSError:
        return False
    return resolved == f"/private{p_str}"


def assert_no_symlink_path(
    path: pathlib.Path,
    *,
    base_dir: pathlib.Path | None = None,
    check_all_ancestors: bool = True,
) -> None:
    """Refuse symlinks on target path and ancestors (allowing only macOS system /var,/tmp,/etc)."""
    if path.is_symlink():
        raise SymlinkRefusalError(f"Refused symlink path: {path.name}")
    if base_dir is not None:
        if base_dir.is_symlink() and not _is_darwin_system_root_symlink(base_dir):
            raise SymlinkRefusalError(f"Refused symlink base directory: {base_dir.name}")
        base_abs = os.path.abspath(str(base_dir))
        cur = path.parent
        while True:
            cur_abs = os.path.abspath(str(cur))
            if cur.is_symlink() and not _is_darwin_system_root_symlink(cur):
                raise SymlinkRefusalError(f"Refused symlink directory component: {cur.name}")
            if cur_abs == base_abs or cur == cur.parent:
                break
            cur = cur.parent
        base_real = os.path.realpath(base_abs)
        target_real = os.path.realpath(os.path.abspath(str(path)))
        try:
            common = os.path.commonpath([base_real, target_real])
        except ValueError as exc:
            raise SymlinkRefusalError(f"Path escaped base directory: {path.name}") from exc
        if common != base_real:
            raise SymlinkRefusalError(f"Path escaped base directory: {path.name}")
    elif check_all_ancestors:
        cur = path.parent
        while True:
            if cur.is_symlink() and not _is_darwin_system_root_symlink(cur):
                raise SymlinkRefusalError(f"Refused symlink ancestor directory: {cur.name}")
            if cur == cur.parent:
                break
            cur = cur.parent


def _read_bounded_regular_bytes(
    path: pathlib.Path,
    *,
    max_bytes: int,
    base_dir: pathlib.Path | None = None,
) -> bytes:
    """Read a regular non-symlink file with O_NOFOLLOW, stat.S_ISREG, and strict byte limit."""
    assert_no_symlink_path(path, base_dir=base_dir)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        if getattr(exc, "errno", None) == errno.ELOOP or path.is_symlink():
            raise SymlinkRefusalError(f"Refused symlink via O_NOFOLLOW: {path.name}") from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise BusFactorError(f"Refused non-regular file: {path.name}")
        if st.st_size > max_bytes:
            raise BusFactorError(
                f"File exceeds bounded size limit ({st.st_size} > {max_bytes} bytes): {path.name}"
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise BusFactorError(
                    f"File read exceeded bounded size limit ({max_bytes} bytes): {path.name}"
                )
            chunks.append(chunk)
    finally:
        os.close(fd)
    return b"".join(chunks)


def read_json_safe(
    path: pathlib.Path,
    *,
    max_bytes: int = MAX_TELEMETRY_BYTES,
    base_dir: pathlib.Path | None = None,
) -> Any:
    raw = _read_bounded_regular_bytes(path, max_bytes=max_bytes, base_dir=base_dir)
    return json.loads(raw.decode("utf-8"))


def write_text_atomic(
    target_path: pathlib.Path,
    content: str,
    *,
    base_dir: pathlib.Path | None = None,
    mode: int = 0o600,
) -> None:
    """Atomically write UTF-8 text while refusing symlinks (is_symlink + O_NOFOLLOW + O_EXCL)."""
    assert_no_symlink_path(target_path, base_dir=base_dir)
    if target_path.parent.exists() and target_path.parent.is_symlink():
        raise SymlinkRefusalError(f"Refused writing inside symlink directory: {target_path.parent.name}")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.parent.is_symlink():
        raise SymlinkRefusalError(f"Refused writing inside symlink directory: {target_path.parent.name}")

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
            raise SymlinkRefusalError(f"Refused replacing symlink target: {target_path.name}")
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


def _git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in ALLOWED_SUBPROCESS_ENV_BASE}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    return env


def _run_git(
    repo_path: pathlib.Path,
    args: list[str],
    *,
    timeout: int = GIT_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess[str]:
    cmd = [
        "git",
        "-c", "core.fsmonitor=false",
        "-c", "core.untrackedCache=false",
        "-c", "core.quotePath=false",
        "-C", str(repo_path),
        *args,
    ]
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=_git_env(),
        shell=False,
    )


def parse_timestamp_utc(raw: Any) -> datetime.datetime | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if len(text) == 10 and re.match(r"^\d{4}-\d{2}-\d{2}$", text):
        try:
            d = datetime.date.fromisoformat(text)
            return datetime.datetime(d.year, d.month, d.day, tzinfo=datetime.timezone.utc)
        except ValueError:
            return None
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def parse_window_bound(raw: str | None, *, end_of_day: bool = False) -> datetime.datetime | None:
    if not raw:
        return None
    text = raw.strip()
    if len(text) == 10 and re.match(r"^\d{4}-\d{2}-\d{2}$", text):
        d = datetime.date.fromisoformat(text)
        if end_of_day:
            return datetime.datetime(d.year, d.month, d.day, 23, 59, 59, 999999, tzinfo=datetime.timezone.utc)
        return datetime.datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=datetime.timezone.utc)
    dt = parse_timestamp_utc(text)
    if dt is None:
        raise ValueError(f"Invalid ISO date/timestamp: {raw!r}")
    return dt


def date_in_window(
    date_str: str,
    since_iso: str | None,
    until_iso: str | None,
) -> bool:
    if not date_str:
        return since_iso is None and until_iso is None
    if since_iso is not None and date_str < since_iso:
        return False
    if until_iso is not None and date_str > until_iso:
        return False
    return True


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
    p = p.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/")


def extract_subsystem(norm_path: str) -> str:
    """Extract top-level code subsystem/module path (matching analyze_velocity.py)."""
    p = norm_path.replace("\\", "/").strip("/")
    parts = [seg for seg in p.split("/") if seg and seg != "."]
    if len(parts) >= 3 and parts[0].lower() in SUBSYSTEM_CONTAINERS:
        return f"{parts[0]}/{parts[1]}"
    if len(parts) >= 2:
        return parts[0]
    return "(root)"


def classify_file_path(file_path: str, line_delta: int = 0) -> dict[str, Any]:
    norm = normalize_numstat_path(file_path)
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
        "is_prod_source": is_programming and not is_test and not is_doc,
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


def analyze_production_file_complexity(text: str, lang: str) -> dict[str, Any]:
    """Compute lightweight deterministic structural complexity metrics on a production file."""
    body = strip_rust_inline_tests(text) if lang == "Rust" else text
    lines = body.splitlines()
    non_empty = 0
    decisions = 0
    functions = 0
    deep_nested = 0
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
        shell_true += len(SHELL_TRUE_RE.findall(stripped))
        unsafe_unwrap += len(UNSAFE_UNWRAP_RE.findall(stripped))

    deep_nesting_rate_pct = round(100.0 * deep_nested / max(1, non_empty), 2) if non_empty > 0 else 0.0
    decision_density_per_kloc = round(1000.0 * decisions / max(1, non_empty), 2) if non_empty > 0 else 0.0
    avg_lines_per_function = round(non_empty / max(1, functions), 2) if functions > 0 else float(non_empty)

    return {
        "prod_lines": non_empty,
        "decisions": decisions,
        "functions": functions,
        "deep_nested_lines": deep_nested,
        "deep_nesting_rate_pct": deep_nesting_rate_pct,
        "decision_density_per_kloc": decision_density_per_kloc,
        "avg_lines_per_function": avg_lines_per_function,
        "shell_true_calls": shell_true,
        "unsafe_or_unwrap_hits": unsafe_unwrap,
    }


def _read_exact(stream: Any, nbytes: int) -> bytes:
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


def snapshot_live_head_files(repo_path: pathlib.Path) -> dict[str, dict[str, Any]]:
    """Snapshot tracked production source blobs at HEAD via git cat-file --batch."""
    ls_res = _run_git(repo_path, ["ls-tree", "-r", "-l", "-z", "HEAD"], timeout=30)
    if ls_res.returncode != 0 or not ls_res.stdout:
        return {}

    readable_entries: list[tuple[str, int, str, str]] = []
    for rec in ls_res.stdout.split("\x00"):
        if not rec or "\t" not in rec:
            continue
        meta_part, rel = rec.split("\t", 1)
        toks = meta_part.split()
        if len(toks) < 4:
            continue
        mode, obj_type, oid, size_str = toks[0], toks[1], toks[2], toks[3]
        if obj_type != "blob" or mode not in ("100644", "100755"):
            continue
        blob_size = int(size_str) if size_str.isdigit() else 0
        if blob_size > MAX_LIVE_BLOB_READ_BYTES or blob_size > MAX_COMPLEXITY_BLOB_BYTES:
            continue
        norm_rel = normalize_numstat_path(rel)
        finfo = classify_file_path(norm_rel, 0)
        if not finfo["is_prod_source"]:
            continue
        readable_entries.append((oid, blob_size, norm_rel, finfo["language"]))

    if not readable_entries:
        return {}

    file_complexity: dict[str, dict[str, Any]] = {}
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
            env=_git_env(),
            shell=False,
        )
        assert proc.stdin is not None and proc.stdout is not None

        def _feed_oids(pipe: Any, entries: list[tuple[str, int, str, str]]) -> None:
            try:
                for oid_val, _, _, _ in entries:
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

        for _, _, norm_rel, lang in readable_entries:
            header = proc.stdout.readline()
            if not header:
                break
            hparts = header.decode("ascii", errors="replace").strip().split()
            if len(hparts) < 3 or hparts[1] == "missing" or not hparts[2].isdigit():
                continue
            size = int(hparts[2])
            raw = _read_exact(proc.stdout, size)
            _read_exact(proc.stdout, 1)  # trailing LF

            if b"\x00" in raw[:4096]:
                continue
            line_count = raw.count(b"\n") + (1 if raw and not raw.endswith(b"\n") else 0)
            finfo = classify_file_path(norm_rel, line_count)
            if not finfo["is_prod_source"]:
                continue
            cx = analyze_production_file_complexity(raw.decode("utf-8", errors="replace"), lang)
            cx["language"] = lang
            cx["subsystem"] = extract_subsystem(norm_rel)
            file_complexity[norm_rel] = cx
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

    return file_complexity


def _is_within_root(path: pathlib.Path, resolved_root: pathlib.Path) -> bool:
    try:
        path.resolve().relative_to(resolved_root)
        return True
    except ValueError:
        return False


def discover_git_repos(
    roots: list[pathlib.Path],
    *,
    exclude_names: set[str] | None = None,
    max_dirs: int = MAX_SCAN_DIRS,
    max_repos: int = MAX_DISCOVERED_REPOS,
    deadline_seconds: float = SCAN_DEADLINE_SECONDS,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Discover 1..N git repos safely (iterative walk with symlink refusal, inode cycle detection, and bounds)."""
    excludes = {e.strip().lower() for e in (exclude_names or set()) if e.strip()}
    discovered: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    seen_realpaths: set[str] = set()
    seen_dir_inodes: set[tuple[int, int]] = set()
    dirs_visited = 0
    deadline = time.monotonic() + max(1.0, float(deadline_seconds))
    limit_hit = False

    for root_idx, raw_root in enumerate(roots):
        if limit_hit:
            break
        root_path = raw_root.expanduser()
        if not root_path.exists():
            skipped.append({"reason": "root_not_found", "item": root_path.name})
            continue
        if root_path.is_symlink() and not _is_darwin_system_root_symlink(root_path):
            skipped.append({"reason": "symlink_root_refused", "item": root_path.name})
            continue
        resolved_root = root_path.resolve()

        stack: list[tuple[pathlib.Path, int]] = [(resolved_root, 0)]
        while stack:
            cur, depth = stack.pop()
            dirs_visited += 1
            if dirs_visited > max_dirs:
                skipped.append({"reason": "scan_dir_limit_reached", "item": cur.name})
                limit_hit = True
                break
            if time.monotonic() > deadline:
                skipped.append({"reason": "scan_deadline_reached", "item": cur.name})
                limit_hit = True
                break
            if depth > MAX_SCAN_DEPTH:
                continue
            if cur.is_symlink() and not _is_darwin_system_root_symlink(cur):
                skipped.append({"reason": "symlink_dir_refused", "item": cur.name})
                continue
            if not _is_within_root(cur, resolved_root):
                skipped.append({"reason": "symlink_escape_refused", "item": cur.name})
                continue
            try:
                cur_st = os.lstat(cur)
                if cur_st.st_ino != 0:
                    inode_key = (cur_st.st_dev, cur_st.st_ino)
                    if inode_key in seen_dir_inodes:
                        continue
                    seen_dir_inodes.add(inode_key)
            except OSError:
                skipped.append({"reason": "unreadable_dir", "item": cur.name})
                continue

            git_marker = cur / ".git"
            if git_marker.exists() or git_marker.is_symlink():
                if git_marker.is_symlink():
                    skipped.append({"reason": "symlink_git_dir_refused", "item": cur.name})
                    continue
                real_cur = os.path.realpath(str(cur))
                if real_cur in seen_realpaths:
                    continue
                if len(discovered) >= max_repos:
                    skipped.append({"reason": "scan_repo_limit_reached", "item": cur.name})
                    limit_hit = True
                    break
                seen_realpaths.add(real_cur)
                try:
                    rel = str(cur.resolve().relative_to(resolved_root))
                except ValueError:
                    rel = "."
                leaf = resolved_root.name if rel == "." else cur.name
                if leaf.lower() in excludes:
                    skipped.append({"reason": "excluded", "item": leaf})
                    continue
                discovered.append({
                    "root_index": root_idx,
                    "abs_path": cur.resolve(),
                    "rel_path": rel,
                    "leaf_name": leaf,
                    "git_kind": "worktree_file" if git_marker.is_file() else "git_dir",
                })
                continue

            try:
                entries = sorted(cur.iterdir(), key=lambda p: p.name)
            except OSError:
                skipped.append({"reason": "unreadable_dir", "item": cur.name})
                continue

            child_dirs: list[pathlib.Path] = []
            for child in entries:
                if child.name in SKIP_DIRS or child.name.lower() in excludes:
                    continue
                if child.is_symlink():
                    skipped.append({"reason": "symlink_child_refused", "item": child.name})
                    continue
                if child.is_dir():
                    child_dirs.append(child)
            for child in reversed(child_dirs):
                stack.append((child, depth + 1))

    return discovered, skipped


def parse_github_nwo(url: str) -> str | None:
    m = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?$", url.strip(), re.I)
    return m.group(1) if m else None


def inspect_repo_meta(
    entry: dict[str, Any],
    *,
    privacy_mode: str,
    manifest_by_key: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    repo_path: pathlib.Path = entry["abs_path"]
    leaf_name: str = entry["leaf_name"]

    git_dir_res = _run_git(repo_path, ["rev-parse", "--git-dir"], timeout=15)
    if git_dir_res.returncode != 0 or not git_dir_res.stdout.strip():
        return {"corrupted": True, "repo_name": leaf_name}

    common_res = _run_git(repo_path, ["rev-parse", "--path-format=absolute", "--git-common-dir"], timeout=15)
    if common_res.returncode == 0 and common_res.stdout.strip():
        common_dir = os.path.realpath(common_res.stdout.strip())
    else:
        common_dir = os.path.realpath(str(repo_path / ".git"))
    canonical_key = hashlib.sha256(common_dir.encode("utf-8")).hexdigest()[:12]

    rem_res = _run_git(repo_path, ["remote", "-v"], timeout=15)
    origin_url = ""
    if rem_res.returncode == 0:
        for line in rem_res.stdout.splitlines():
            toks = line.split()
            if len(toks) >= 2 and toks[0] == "origin":
                origin_url = toks[1]
                break
    origin_nwo = parse_github_nwo(origin_url) if origin_url else None
    has_license = any((repo_path / fn).is_file() for fn in ("LICENSE", "LICENSE.md", "LICENSE.txt"))

    manifest_entry = manifest_by_key.get(canonical_key)
    if manifest_entry and privacy_mode != "strict":
        visibility = str(manifest_entry.get("visibility") or "private_or_unverified")
        canonical_repo = str(manifest_entry.get("canonical_repo") or leaf_name)
        manifest_display = str(manifest_entry.get("display_name") or "")
    else:
        canonical_repo = leaf_name if entry["rel_path"] == "." else entry["rel_path"]
        manifest_display = ""
        if privacy_mode == "strict":
            visibility = "private_or_unverified"
        elif privacy_mode == "internal":
            visibility = "internal_unredacted"
        elif privacy_mode == "local":
            visibility = "local_unredacted"
        else:
            # auto: fail-closed unless public evidence exists
            if origin_nwo and has_license:
                visibility = "public_local_evidence"
            else:
                visibility = "private_or_unverified"

    return {
        "corrupted": False,
        "canonical_key": canonical_key,
        "canonical_repo": canonical_repo,
        "base_name": pathlib.Path(canonical_repo).name,
        "repo_name": leaf_name,
        "abs_path": repo_path,
        "is_worktree": entry["git_kind"] == "worktree_file",
        "visibility": visibility,
        "manifest_display": manifest_display,
        "root_index": entry["root_index"],
    }


def assign_display_names(
    repos_by_key: dict[str, dict[str, Any]],
    *,
    privacy_mode: str,
) -> tuple[dict[str, str], set[str]]:
    """Assign deterministic leak-free display names; collect private real names for leak checks."""
    display_names: dict[str, str] = {}
    private_real_names: set[str] = set()
    priv_counter = 0

    ordered_keys = sorted(
        repos_by_key.keys(),
        key=lambda k: (repos_by_key[k]["root_index"], repos_by_key[k]["canonical_repo"], k),
    )
    used_public: set[str] = set()
    for ckey in ordered_keys:
        meta = repos_by_key[ckey]
        vis = meta["visibility"]
        is_private = (privacy_mode == "strict") or (vis == "private_or_unverified")
        if is_private:
            priv_counter += 1
            display_names[ckey] = f"Private Project {priv_counter:02d}"
            for nm in (meta["repo_name"], meta["base_name"], meta["canonical_repo"]):
                if nm and nm != ".":
                    private_real_names.add(nm)
        else:
            cand = meta.get("manifest_display") or meta["base_name"] or meta["repo_name"]
            if cand in used_public:
                cand = f"{cand} ({meta['canonical_repo']})"
            used_public.add(cand)
            display_names[ckey] = cand

    return display_names, private_real_names


def extract_repo_commits_and_files(
    repo_path: pathlib.Path,
    *,
    since_iso: str | None = None,
    until_iso: str | None = None,
) -> list[dict[str, Any]]:
    """Extract per-commit author, subsystems, and per-file churn stats from git log."""
    head_check = _run_git(repo_path, ["rev-parse", "--verify", "HEAD"], timeout=15)
    if head_check.returncode != 0:
        return []

    fmt = "%x1e%H%x1f%P%x1f%an%x1f%ae%x1f%aI%x1d"
    cmd = ["log", "--all", "HEAD", f"--format={fmt}", "--numstat"]
    res = _run_git(repo_path, cmd, timeout=GIT_TIMEOUT_SECONDS)
    if res.returncode != 0 or not res.stdout:
        return []

    commits: list[dict[str, Any]] = []
    for rec in res.stdout.split("\x1e"):
        if not rec.strip() or "\x1d" not in rec:
            continue
        header_part, numstat_part = rec.split("\x1d", 1)
        fields = header_part.split("\x1f")
        if len(fields) < 5:
            continue
        sha, parents_str, author_name, author_email, author_iso = fields[:5]
        sha = sha.strip()
        if not sha:
            continue
        date_str = author_iso.strip()[:10]
        dt = parse_timestamp_utc(author_iso.strip())
        if dt is not None:
            date_str = dt.strftime("%Y-%m-%d")
        if not date_in_window(date_str, since_iso, until_iso):
            continue

        parents = [p for p in parents_str.strip().split() if p]
        is_merge = len(parents) > 1

        code_subsystems: set[str] = set()
        all_subsystems: set[str] = set()
        prod_file_deltas: dict[str, dict[str, int]] = {}

        for line in numstat_part.splitlines():
            if not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            raw_ins, raw_del, raw_path = parts[0], parts[1], "\t".join(parts[2:])
            norm_path = normalize_numstat_path(raw_path)
            if not norm_path:
                continue
            sub = extract_subsystem(norm_path)
            all_subsystems.add(sub)
            if raw_ins == "-" or raw_del == "-":
                continue
            try:
                ins_n = int(raw_ins)
                del_n = int(raw_del)
            except ValueError:
                continue
            finfo = classify_file_path(norm_path, ins_n + del_n)
            if not finfo["is_excluded"]:
                code_subsystems.add(sub)
                if finfo["is_prod_source"]:
                    entry = prod_file_deltas.setdefault(norm_path, {"ins": 0, "del": 0})
                    entry["ins"] += ins_n
                    entry["del"] += del_n

        commits.append({
            "sha": sha,
            "date": date_str,
            "is_merge": is_merge,
            "author_name": author_name.strip(),
            "author_email": author_email.strip().lower(),
            "subsystems": sorted(code_subsystems or all_subsystems),
            "prod_file_deltas": prod_file_deltas,
        })

    return commits


def _is_external_bot(author_name: str, author_email: str) -> bool:
    return bool(EXTERNAL_BOT_RE.search(author_name) or EXTERNAL_BOT_RE.search(author_email))


def _matches_author_tokens(author_name: str, author_email: str, author_tokens: list[str]) -> bool:
    an = author_name.lower()
    ae = author_email.lower()
    for tok in author_tokens:
        t = tok.strip().lower()
        if t and (t == an or t == ae or t in ae or t in an):
            return True
    if AGENT_AUTHOR_HINT_RE.search(an) or AGENT_AUTHOR_HINT_RE.search(ae):
        return True
    return False


def _canonical_author_id(author_name: str, author_email: str) -> str:
    ae = author_email.strip().lower()
    if ae:
        return ae
    an = author_name.strip().lower()
    return an or "unknown"


def compute_bus_factor_count(
    author_commit_counts: dict[str, int],
    *,
    ownership_threshold_pct: int = DEFAULT_OWNERSHIP_THRESHOLD_PCT,
) -> tuple[int, int, float, str | None]:
    """Compute minimum contributor count holding >= ownership_threshold_pct% of commits."""
    if not author_commit_counts:
        return (0, 0, 0.0, None)
    ranked = sorted(author_commit_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    total = sum(cnt for _, cnt in ranked)
    if total <= 0:
        return (0, 0, 0.0, None)
    cum = 0
    bf = 0
    for _aid, cnt in ranked:
        cum += cnt
        bf += 1
        if cum * 100 >= total * ownership_threshold_pct:
            break
    top_share = round(100.0 * ranked[0][1] / total, 2)
    return (bf, total, top_share, ranked[0][0])


def compute_subsystem_bus_factor(
    deduped_commits: list[dict[str, Any]],
    *,
    team_mode: bool,
    display_names: dict[str, str],
    repo_is_private: dict[str, bool],
    privacy_mode: str,
    ownership_threshold_pct: int = DEFAULT_OWNERSHIP_THRESHOLD_PCT,
    silo_min_commits: int = DEFAULT_SILO_MIN_COMMITS,
) -> tuple[dict[str, Any], dict[tuple[str, str], str], set[str], set[str]]:
    """Compute subsystem bus-factor & knowledge-silo metrics, returning anonymized subsystem map & leak tokens."""
    raw_subsystem_names: set[str] = set()
    raw_author_tokens: set[str] = set()
    subsystem_bucket_map: dict[tuple[str, str], str] = {}

    if not team_mode:
        # Solo mode: never fabricate silo alerts! Still build deterministic anonymized bucket map if needed.
        seen_subs: set[tuple[str, str]] = set()
        for c in deduped_commits:
            ckey = c["canonical_key"]
            if c["author_name"]:
                raw_author_tokens.add(c["author_name"])
            if c["author_email"]:
                raw_author_tokens.add(c["author_email"])
            for sub in c.get("subsystems") or []:
                seen_subs.add((ckey, sub))
                if privacy_mode == "strict" or repo_is_private.get(ckey, True):
                    raw_subsystem_names.add(sub)
        for idx, key in enumerate(sorted(seen_subs), start=1):
            subsystem_bucket_map[key] = f"Subsystem #{idx:02d}"
        return (
            {
                "status": "solo_mode_na",
                "reason": "Solo author mode active; subsystem bus-factor and knowledge-silo analysis requires --all-authors or --team.",
                "author_mode": "solo",
                "ownership_threshold_pct": ownership_threshold_pct,
                "silo_min_commits": silo_min_commits,
                "unique_contributors_count": None,
                "active_subsystems_count": len(seen_subs),
                "eligible_subsystems_count": 0,
                "silo_subsystems_count": 0,
                "knowledge_silo_pct": None,
                "eligible_silo_pct": None,
                "min_bus_factor": None,
                "median_bus_factor": None,
                "silo_subsystems": [],
                "subsystems": [],
            },
            subsystem_bucket_map,
            raw_subsystem_names,
            raw_author_tokens,
        )

    # Team mode: aggregate contributor commit counts per (canonical_key, subsystem)
    sub_author_counts: dict[tuple[str, str], dict[str, int]] = collections.defaultdict(
        lambda: collections.defaultdict(int)
    )
    author_display_by_id: dict[str, str] = {}
    all_contributors: set[str] = set()

    for c in deduped_commits:
        ckey = c["canonical_key"]
        aname = c["author_name"]
        aemail = c["author_email"]
        if aname:
            raw_author_tokens.add(aname)
        if aemail:
            raw_author_tokens.add(aemail)
        aid = _canonical_author_id(aname, aemail)
        all_contributors.add(aid)
        if aid not in author_display_by_id:
            clean_name = scrub_text(aname, default="", max_chars=48)
            author_display_by_id[aid] = clean_name if clean_name else "Contributor"
        for sub in c.get("subsystems") or ["(root)"]:
            sub_author_counts[(ckey, sub)][aid] += 1
            if privacy_mode == "strict" or repo_is_private.get(ckey, True):
                raw_subsystem_names.add(sub)

    if not sub_author_counts:
        return (
            {
                "status": "no_commits",
                "reason": "No non-bot commits found in the selected window.",
                "author_mode": "team",
                "ownership_threshold_pct": ownership_threshold_pct,
                "silo_min_commits": silo_min_commits,
                "unique_contributors_count": 0,
                "active_subsystems_count": 0,
                "eligible_subsystems_count": 0,
                "silo_subsystems_count": 0,
                "knowledge_silo_pct": 0.0,
                "eligible_silo_pct": 0.0,
                "min_bus_factor": 0,
                "median_bus_factor": 0.0,
                "silo_subsystems": [],
                "subsystems": [],
            },
            subsystem_bucket_map,
            raw_subsystem_names,
            raw_author_tokens,
        )

    # Build deterministic contributor anonymization map (never leak author names in strict/auto)
    sorted_contributors = sorted(all_contributors)
    contrib_bucket = {aid: f"Contributor #{i:02d}" for i, aid in enumerate(sorted_contributors, start=1)}

    # Build deterministic subsystem bucket map
    ordered_sub_keys = sorted(
        sub_author_counts.keys(),
        key=lambda k: (display_names.get(k[0], k[0]), k[1]),
    )
    for idx, skey in enumerate(ordered_sub_keys, start=1):
        subsystem_bucket_map[skey] = f"Subsystem #{idx:02d}"

    rows: list[dict[str, Any]] = []
    for skey in ordered_sub_keys:
        ckey, raw_sub = skey
        acounts = sub_author_counts[skey]
        bf, total_commits, top_share, top_aid = compute_bus_factor_count(
            acounts,
            ownership_threshold_pct=ownership_threshold_pct,
        )
        is_eligible = total_commits >= silo_min_commits
        is_silo = (bf == 1) and is_eligible
        if is_silo:
            risk_level = "HIGH" if (total_commits >= 10 or top_share >= 90.0) else "MEDIUM"
        elif is_eligible and bf == 2:
            risk_level = "WATCH"
        else:
            risk_level = "HEALTHY"

        redact_paths = (privacy_mode == "strict") or (
            privacy_mode == "auto" and repo_is_private.get(ckey, True)
        )
        redact_authors = privacy_mode in ("strict", "auto")

        sub_label = subsystem_bucket_map[skey] if redact_paths else raw_sub
        if redact_authors or not top_aid:
            primary_owner = contrib_bucket.get(top_aid or "", "Contributor #01")
        else:
            primary_owner = author_display_by_id.get(top_aid, contrib_bucket.get(top_aid, "Contributor"))

        rows.append({
            "repo_display": display_names.get(ckey, "Repository"),
            "subsystem": sub_label,
            "subsystem_bucket": subsystem_bucket_map[skey],
            "commits": total_commits,
            "contributors_count": len(acounts),
            "bus_factor": bf,
            "top_contributor_share_pct": top_share,
            "primary_owner": primary_owner,
            "is_eligible": is_eligible,
            "is_silo": is_silo,
            "risk_level": risk_level,
        })

    rows.sort(
        key=lambda r: (
            0 if r["is_silo"] else 1,
            r["bus_factor"],
            -r["commits"],
            -r["top_contributor_share_pct"],
            r["repo_display"],
            r["subsystem_bucket"],
        )
    )

    active_count = len(rows)
    eligible_rows = [r for r in rows if r["is_eligible"]]
    silo_rows = [r for r in rows if r["is_silo"]]
    eligible_count = len(eligible_rows)
    silo_count = len(silo_rows)

    knowledge_silo_pct = round(100.0 * silo_count / active_count, 2) if active_count > 0 else 0.0
    eligible_silo_pct = round(100.0 * silo_count / eligible_count, 2) if eligible_count > 0 else 0.0
    min_bf_pool = [r["bus_factor"] for r in (eligible_rows or rows)]
    min_bf = min(min_bf_pool) if min_bf_pool else 0
    med_bf = round(float(statistics.median([r["bus_factor"] for r in rows])), 2) if rows else 0.0

    return (
        {
            "status": "analyzed",
            "reason": None,
            "author_mode": "team",
            "ownership_threshold_pct": ownership_threshold_pct,
            "silo_min_commits": silo_min_commits,
            "unique_contributors_count": len(all_contributors),
            "active_subsystems_count": active_count,
            "eligible_subsystems_count": eligible_count,
            "silo_subsystems_count": silo_count,
            "knowledge_silo_pct": knowledge_silo_pct,
            "eligible_silo_pct": eligible_silo_pct,
            "min_bus_factor": min_bf,
            "median_bus_factor": med_bf,
            "silo_subsystems": silo_rows,
            "subsystems": rows,
        },
        subsystem_bucket_map,
        raw_subsystem_names,
        raw_author_tokens,
    )


def compute_churn_complexity_hotspots(
    deduped_commits: list[dict[str, Any]],
    live_head_by_repo: dict[str, dict[str, dict[str, Any]]],
    *,
    display_names: dict[str, str],
    repo_is_private: dict[str, bool],
    subsystem_bucket_map: dict[tuple[str, str], str],
    privacy_mode: str,
    top_k: int = DEFAULT_TOP_K,
) -> tuple[dict[str, Any], set[str]]:
    """Rank top-K production source files combining commit touch frequency, churn, and HEAD complexity."""
    raw_file_paths: set[str] = set()

    # Aggregate window churn per (canonical_key, file_path)
    file_stats: dict[tuple[str, str], dict[str, Any]] = {}
    for c in deduped_commits:
        ckey = c["canonical_key"]
        aid = _canonical_author_id(c["author_name"], c["author_email"])
        cdate = c["date"]
        for fpath, deltas in (c.get("prod_file_deltas") or {}).items():
            if privacy_mode == "strict" or repo_is_private.get(ckey, True):
                raw_file_paths.add(fpath)
            st = file_stats.setdefault(
                (ckey, fpath),
                {
                    "touch_commits": 0,
                    "lines_added": 0,
                    "lines_deleted": 0,
                    "authors": set(),
                    "last_touched_date": cdate,
                },
            )
            st["touch_commits"] += 1
            st["lines_added"] += int(deltas.get("ins", 0))
            st["lines_deleted"] += int(deltas.get("del", 0))
            st["authors"].add(aid)
            if cdate > st["last_touched_date"]:
                st["last_touched_date"] = cdate

    # Join with surviving live HEAD production files
    candidates: list[dict[str, Any]] = []
    for (ckey, fpath), st in file_stats.items():
        head_map = live_head_by_repo.get(ckey) or {}
        cx = head_map.get(fpath)
        if cx is None:
            continue
        line_churn = st["lines_added"] + st["lines_deleted"]
        candidates.append({
            "canonical_key": ckey,
            "raw_file_path": fpath,
            "raw_subsystem": cx.get("subsystem") or extract_subsystem(fpath),
            "language": cx.get("language") or "Other",
            "touch_commits": st["touch_commits"],
            "lines_added": st["lines_added"],
            "lines_deleted": st["lines_deleted"],
            "line_churn": line_churn,
            "contributors_count": len(st["authors"]),
            "last_touched_date": st["last_touched_date"],
            "prod_lines": int(cx["prod_lines"]),
            "deep_nested_lines": int(cx["deep_nested_lines"]),
            "deep_nesting_rate_pct": float(cx["deep_nesting_rate_pct"]),
            "decisions": int(cx["decisions"]),
            "decision_density_per_kloc": float(cx["decision_density_per_kloc"]),
            "functions": int(cx["functions"]),
            "avg_lines_per_function": float(cx["avg_lines_per_function"]),
            "shell_true_calls": int(cx["shell_true_calls"]),
            "unsafe_or_unwrap_hits": int(cx["unsafe_or_unwrap_hits"]),
        })

    if not candidates:
        return (
            {
                "status": "no_files",
                "complexity_source": "live_head",
                "files_evaluated": 0,
                "burning_files_count": 0,
                "oversized_churning_count": 0,
                "deeply_nested_churning_count": 0,
                "top_k": top_k,
                "top_files": [],
            },
            raw_file_paths,
        )

    max_touches = max(c["touch_commits"] for c in candidates)
    max_churn = max(c["line_churn"] for c in candidates)
    log_max_churn = max(math.log1p(max_churn), 1e-9)
    log_anchor_churn = math.log1p(500.0)

    scored: list[dict[str, Any]] = []
    for c in candidates:
        touch_norm = 0.5 * (c["touch_commits"] / max(1, max_touches)) + 0.5 * min(1.0, c["touch_commits"] / 10.0)
        churn_norm = 0.5 * (math.log1p(c["line_churn"]) / log_max_churn) + 0.5 * min(
            1.0, math.log1p(c["line_churn"]) / log_anchor_churn
        )
        churn_index = 0.5 * touch_norm + 0.5 * churn_norm

        loc_comp = min(1.0, c["prod_lines"] / float(OVERSIZED_FILE_LINE_THRESHOLD))
        nest_comp = min(1.0, c["deep_nesting_rate_pct"] / float(DEEP_NESTING_ALERT_PCT))
        dec_comp = min(1.0, c["decision_density_per_kloc"] / 150.0)
        fn_comp = min(1.0, c["avg_lines_per_function"] / float(AVG_FN_LOC_ALERT))
        complexity_index = 0.40 * loc_comp + 0.30 * nest_comp + 0.15 * dec_comp + 0.15 * fn_comp

        hotspot_score = round(100.0 * math.sqrt(max(0.0, churn_index) * max(0.0, complexity_index)), 2)
        is_oversized = c["prod_lines"] > OVERSIZED_FILE_LINE_THRESHOLD
        is_deeply_nested = c["deep_nesting_rate_pct"] >= DEEP_NESTING_ALERT_PCT
        is_burning = (hotspot_score >= 50.0) or (
            c["touch_commits"] >= 3 and (is_oversized or is_deeply_nested)
        )
        if hotspot_score >= 65.0 or (is_burning and is_oversized and is_deeply_nested):
            severity = "HIGH"
        elif hotspot_score >= 35.0 or is_burning:
            severity = "MEDIUM"
        else:
            severity = "LOW"

        c["touch_norm"] = round(touch_norm, 4)
        c["churn_norm"] = round(churn_norm, 4)
        c["churn_index"] = round(churn_index, 4)
        c["complexity_index"] = round(complexity_index, 4)
        c["hotspot_score"] = hotspot_score
        c["is_oversized"] = is_oversized
        c["is_deeply_nested"] = is_deeply_nested
        c["is_burning"] = is_burning
        c["severity"] = severity
        scored.append(c)

    scored.sort(
        key=lambda r: (
            -r["hotspot_score"],
            -r["line_churn"],
            -r["touch_commits"],
            -r["prod_lines"],
            display_names.get(r["canonical_key"], ""),
            r["raw_file_path"],
        )
    )

    burning_count = sum(1 for r in scored if r["is_burning"])
    oversized_churning_count = sum(1 for r in scored if r["is_oversized"])
    deep_nested_churning_count = sum(1 for r in scored if r["is_deeply_nested"])

    top_files: list[dict[str, Any]] = []
    for rank, r in enumerate(scored[: max(1, top_k)], start=1):
        ckey = r["canonical_key"]
        redact_paths = (privacy_mode == "strict") or (
            privacy_mode == "auto" and repo_is_private.get(ckey, True)
        )
        file_bucket = f"Hotspot #{rank:02d}"
        sub_bucket = subsystem_bucket_map.get((ckey, r["raw_subsystem"]), f"Subsystem #{rank:02d}")
        top_files.append({
            "rank": rank,
            "repo_display": display_names.get(ckey, "Repository"),
            "file": file_bucket if redact_paths else r["raw_file_path"],
            "file_bucket": file_bucket,
            "subsystem": sub_bucket if redact_paths else r["raw_subsystem"],
            "subsystem_bucket": sub_bucket,
            "language": r["language"],
            "touch_commits": r["touch_commits"],
            "lines_added": r["lines_added"],
            "lines_deleted": r["lines_deleted"],
            "line_churn": r["line_churn"],
            "contributors_count": r["contributors_count"],
            "prod_lines": r["prod_lines"],
            "deep_nested_lines": r["deep_nested_lines"],
            "deep_nesting_rate_pct": r["deep_nesting_rate_pct"],
            "decision_density_per_kloc": r["decision_density_per_kloc"],
            "avg_lines_per_function": r["avg_lines_per_function"],
            "churn_index": r["churn_index"],
            "complexity_index": r["complexity_index"],
            "hotspot_score": r["hotspot_score"],
            "is_oversized": r["is_oversized"],
            "is_deeply_nested": r["is_deeply_nested"],
            "is_burning": r["is_burning"],
            "severity": r["severity"],
        })

    return (
        {
            "status": "analyzed",
            "complexity_source": "live_head",
            "files_evaluated": len(scored),
            "burning_files_count": burning_count,
            "oversized_churning_count": oversized_churning_count,
            "deeply_nested_churning_count": deep_nested_churning_count,
            "top_k": top_k,
            "top_files": top_files,
        },
        raw_file_paths,
    )


def build_risk_advisories(
    bus_factor: dict[str, Any],
    hotspots: dict[str, Any],
) -> list[dict[str, str]]:
    """Build privacy-already-redacted corporate Risk Register & Quality Radar advisory items."""
    advisories: list[dict[str, str]] = []

    if bus_factor.get("status") == "analyzed":
        for silo in (bus_factor.get("silo_subsystems") or [])[:5]:
            commits_n = int(silo.get("commits", 0))
            share = float(silo.get("top_contributor_share_pct", 100.0))
            rdisp = str(silo.get("repo_display", "Repository"))
            sub = str(silo.get("subsystem", "Subsystem"))
            advisories.append({
                "severity": str(silo.get("risk_level", "MEDIUM")),
                "category": "Knowledge Silo / Bus Factor",
                "finding": (
                    f"Bus factor = 1 across {commits_n} window commits "
                    f"({share:.1f}% single-contributor ownership)."
                ),
                "target": f"{rdisp}: {sub}",
                "recommended_action": "Pair-review upcoming changes and rotate ownership across >= 2 contributors.",
            })

    for item in (hotspots.get("top_files") or [])[:5]:
        if not item.get("is_burning") and item.get("severity") != "HIGH":
            continue
        rdisp = str(item.get("repo_display", "Repository"))
        fpath = str(item.get("file", "Hotspot"))
        score = float(item.get("hotspot_score", 0.0))
        touches = int(item.get("touch_commits", 0))
        plines = int(item.get("prod_lines", 0))
        deep = float(item.get("deep_nesting_rate_pct", 0.0))
        advisories.append({
            "severity": str(item.get("severity", "MEDIUM")),
            "category": "Churn x Complexity Hotspot",
            "finding": (
                f"Burning file score {score:.1f}/100 ({touches} touches, "
                f"{plines:,} prod LOC, {deep:.1f}% deep nesting)."
            ),
            "target": f"{rdisp}: {fpath}",
            "recommended_action": "Split high-churn responsibilities into smaller cohesive modules with targeted tests.",
        })

    sev_rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    advisories.sort(key=lambda a: (sev_rank.get(a["severity"], 9), a["category"], a["target"]))
    return advisories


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
    payload: dict[str, Any],
    *,
    privacy_mode: str,
    private_real_names: set[str],
    raw_author_tokens: set[str],
    raw_file_paths: set[str],
    raw_subsystem_names: set[str],
    supplied_roots: list[str],
) -> list[str]:
    """Fail-closed privacy leak detector across targeted identity fields and all emitted string values."""
    leaks: list[str] = []
    all_values = _iter_string_values(payload)
    joined_lower = "\n".join(s.lower() for s in all_values)
    home_str = str(pathlib.Path.home()).lower()

    # Secrets are NEVER permitted in any privacy mode
    for s in all_values:
        for label, pat in SECRET_PATTERNS:
            if pat.search(s):
                leaks.append(f"secret_pattern:{label}")

    if privacy_mode in ("auto", "strict", "internal"):
        # Emails, supplied root paths, and Path.home() are blocked in strict/auto/internal
        for s in all_values:
            if EMAIL_RE.search(s):
                leaks.append("email_address_leaked")
                break
        if len(home_str) > 3 and home_str in joined_lower:
            leaks.append("home_path_leaked")
        for root_str in supplied_roots:
            rl = root_str.lower()
            if len(rl) > 3 and rl in joined_lower:
                leaks.append("supplied_root_path_leaked")
                break

    if privacy_mode in ("auto", "strict"):
        # 1. Exact check on every repo/subsystem/file/owner/target field (catches even short/generic names like "PaceMaker" or "engine")
        private_lower = {p.strip().lower() for p in private_real_names if p and p.strip()}
        author_lower = {a.strip().lower() for a in raw_author_tokens if a and a.strip()}
        file_lower = {f.strip().lower() for f in raw_file_paths if f and f.strip()}
        sub_lower = {s.strip().lower() for s in raw_subsystem_names if s and s.strip() and s.strip() != "(root)"}

        repo_field_vals: list[str] = []
        sub_field_vals: list[str] = []
        file_field_vals: list[str] = []
        owner_field_vals: list[str] = []

        for r in (payload.get("repos") or []):
            if isinstance(r, dict) and r.get("display_name"):
                repo_field_vals.append(str(r["display_name"]))
        bf = payload.get("bus_factor") or {}
        for row in (bf.get("subsystems") or []) + (bf.get("silo_subsystems") or []):
            if isinstance(row, dict):
                if row.get("repo_display"):
                    repo_field_vals.append(str(row["repo_display"]))
                if row.get("subsystem"):
                    sub_field_vals.append(str(row["subsystem"]))
                if row.get("primary_owner"):
                    owner_field_vals.append(str(row["primary_owner"]))
        hs = payload.get("hotspots") or {}
        for item in (hs.get("top_files") or []):
            if isinstance(item, dict):
                if item.get("repo_display"):
                    repo_field_vals.append(str(item["repo_display"]))
                if item.get("file"):
                    file_field_vals.append(str(item["file"]))
                if item.get("subsystem"):
                    sub_field_vals.append(str(item["subsystem"]))
        for adv in (payload.get("advisories") or []):
            if isinstance(adv, dict) and adv.get("target"):
                t_val = str(adv["target"])
                for seg in t_val.split(":"):
                    seg_l = seg.strip().lower()
                    if seg_l in private_lower:
                        leaks.append("private_repo_field_leaked")
                    if seg_l in sub_lower:
                        leaks.append("raw_subsystem_field_leaked")
                    if seg_l in file_lower:
                        leaks.append("raw_file_field_leaked")

        for val in repo_field_vals:
            if val.strip().lower() in private_lower:
                leaks.append("private_repo_field_leaked")
                break
        for val in sub_field_vals:
            if val.strip().lower() in sub_lower:
                leaks.append("raw_subsystem_field_leaked")
                break
        for val in file_field_vals:
            if val.strip().lower() in file_lower:
                leaks.append("raw_file_field_leaked")
                break
        for val in owner_field_vals:
            if val.strip().lower() in author_lower:
                leaks.append("author_identity_field_leaked")
                break

        # 2. Full string-value scan (excludes fixed engine identifier and domain schema vocab)
        for s in all_values:
            if HEX_SHA_RE.search(s):
                if len(s) != 64 or not re.fullmatch(r"[0-9a-f]{64}", s):
                    leaks.append("commit_sha_leaked")
                    break
            if WIRE_TAG_RE.search(s):
                leaks.append("wire_tag_leaked")
                break

        scan_values = [s.lower() for s in all_values if s != ENGINE_NAME]
        scan_blob = "\n".join(scan_values)

        for name in sorted(private_real_names):
            nl = name.strip().lower()
            if len(nl) < 4 or nl in SCHEMA_VOCAB:
                continue
            pat = re.compile(r"(?<![a-z0-9_])" + re.escape(nl) + r"(?![a-z0-9_])")
            if pat.search(scan_blob):
                leaks.append("private_repo_name_leaked")
                break

        for author in sorted(raw_author_tokens):
            al = author.strip().lower()
            if len(al) < 3 or al in SCHEMA_VOCAB:
                continue
            pat = re.compile(r"(?<![a-z0-9_])" + re.escape(al) + r"(?![a-z0-9_])")
            if pat.search(scan_blob):
                leaks.append("author_identity_leaked")
                break

        for fp in sorted(raw_file_paths):
            fl = fp.strip().lower()
            if len(fl) >= 4 and fl in scan_blob:
                leaks.append("raw_file_path_leaked")
                break

        for sub in sorted(raw_subsystem_names):
            sl = sub.strip().lower()
            if sl == "(root)" or len(sl) < 3 or sl in SCHEMA_VOCAB:
                continue
            if "/" in sl:
                if sl in scan_blob:
                    leaks.append("raw_subsystem_path_leaked")
                    break
            else:
                pat = re.compile(r"(?<![a-z0-9_])" + re.escape(sl) + r"(?![a-z0-9_])")
                if pat.search(scan_blob):
                    leaks.append("raw_subsystem_name_leaked")
                    break

    return sorted(set(leaks))


def _analyze_from_telemetry_fallback(
    telemetry: dict[str, Any],
    *,
    team_mode: bool,
    privacy_mode: str,
    top_k: int,
    ownership_threshold_pct: int,
    silo_min_commits: int,
    supplied_roots: list[str],
) -> dict[str, Any]:
    """Graceful fallback when invoked with raw_telemetry.json only (no live git checkout)."""
    public_share_safe = privacy_mode in ("auto", "strict")
    win_cfg = telemetry.get("window_config") or {}
    layers = telemetry.get("layers") or {}
    l3 = layers.get("solo_and_agent_deduped") or {}
    live_snap = (layers.get("solo_ownership_split") or {}).get("owned_live_codebase_snapshot") or {}
    debt = live_snap.get("debt_hotspots") or {}
    oversized = debt.get("oversized_files") or []
    repos_in = telemetry.get("repos") or []

    # Check if telemetry already embeds pre-computed bus_factor_and_hotspots;
    # ALWAYS re-enforce requested solo/team mode, privacy redaction, and privacy gate.
    embedded = telemetry.get("bus_factor_and_hotspots")
    if isinstance(embedded, dict) and isinstance(embedded.get("bus_factor"), dict) and isinstance(embedded.get("hotspots"), dict):
        emb_copy = json.loads(json.dumps(embedded, ensure_ascii=False))
        emb_team = emb_copy.get("author_mode") == "team"
        # Fast-path ONLY for non-public-share-safe modes where author_mode matches;
        # in public_share_safe (auto/strict) ALWAYS re-normalize buckets/aliases and re-verify.
        if team_mode == emb_team and not public_share_safe:
            leaks_emb = assert_zero_privacy_leaks(
                emb_copy,
                privacy_mode=privacy_mode,
                private_real_names=set(),
                raw_author_tokens=set(),
                raw_file_paths=set(),
                raw_subsystem_names=set(),
                supplied_roots=supplied_roots,
            )
            if leaks_emb:
                raise PrivacyGateError(f"Privacy-Closed Gate blocked embedded bus_factor output: {leaks_emb}")
            return emb_copy

        # Re-redact / re-scope embedded payload to match requested privacy_mode and author_mode
        raw_repo_names: set[str] = set()
        raw_authors: set[str] = set()
        raw_paths: set[str] = set()
        raw_subs: set[str] = set()
        repo_alias_map: dict[str, str] = {}
        repo_counter = 0
        owner_alias_map: dict[str, str] = {}
        owner_counter = 0

        def _redact_repo(name: str) -> str:
            nonlocal repo_counter
            clean = str(name or "Repository").strip()
            if not public_share_safe:
                return clean
            if re.fullmatch(r"Private Project \d+", clean):
                return clean
            if clean:
                raw_repo_names.add(clean)
            lk = clean.lower()
            if lk not in repo_alias_map:
                repo_counter += 1
                repo_alias_map[lk] = f"Private Project {repo_counter:02d}"
            return repo_alias_map[lk]

        def _redact_owner(owner: str) -> str:
            nonlocal owner_counter
            clean = str(owner or "").strip()
            if not public_share_safe:
                return clean or "Contributor"
            if re.fullmatch(r"Contributor #\d+", clean):
                return clean
            if clean:
                raw_authors.add(clean)
            lk = clean.lower()
            if lk not in owner_alias_map:
                owner_counter += 1
                owner_alias_map[lk] = f"Contributor #{owner_counter:02d}"
            return owner_alias_map[lk]

        emb_bf = emb_copy["bus_factor"]
        if not team_mode:
            emb_bf = {
                "status": "solo_mode_na",
                "reason": "Solo author mode active; subsystem bus-factor and knowledge-silo analysis requires --all-authors or --team.",
                "author_mode": "solo",
                "ownership_threshold_pct": ownership_threshold_pct,
                "silo_min_commits": silo_min_commits,
                "unique_contributors_count": None,
                "active_subsystems_count": int(emb_bf.get("active_subsystems_count") or l3.get("active_subsystems_count", 0)),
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
            new_subs: list[dict[str, Any]] = []
            for idx, row in enumerate(emb_bf.get("subsystems") or [], start=1):
                if not isinstance(row, dict):
                    continue
                rcopy = dict(row)
                raw_sub_val = str(rcopy.get("subsystem") or "")
                raw_sb = str(rcopy.get("subsystem_bucket") or "")
                sbucket = raw_sb if re.fullmatch(r"Subsystem #\d+", raw_sb) else f"Subsystem #{idx:02d}"
                rcopy["repo_display"] = _redact_repo(str(rcopy.get("repo_display") or "Repository"))
                rcopy["subsystem_bucket"] = sbucket
                if public_share_safe:
                    if raw_sub_val and not re.fullmatch(r"Subsystem #\d+", raw_sub_val):
                        raw_subs.add(raw_sub_val)
                    rcopy["subsystem"] = sbucket
                rcopy["primary_owner"] = _redact_owner(str(rcopy.get("primary_owner") or ""))
                new_subs.append(rcopy)
            emb_bf["subsystems"] = new_subs
            emb_bf["silo_subsystems"] = [r for r in new_subs if r.get("is_silo")]

        emb_hs = emb_copy["hotspots"]
        new_top: list[dict[str, Any]] = []
        for idx, item in enumerate((emb_hs.get("top_files") or [])[: max(1, top_k)], start=1):
            if not isinstance(item, dict):
                continue
            icopy = dict(item)
            raw_fp_val = str(icopy.get("file") or "")
            raw_sub_val = str(icopy.get("subsystem") or "")
            raw_fb = str(icopy.get("file_bucket") or "")
            raw_sb = str(icopy.get("subsystem_bucket") or "")
            fbucket = raw_fb if re.fullmatch(r"Hotspot #\d+", raw_fb) else f"Hotspot #{idx:02d}"
            sbucket = raw_sb if re.fullmatch(r"Subsystem #\d+", raw_sb) else f"Subsystem #{idx:02d}"
            icopy["repo_display"] = _redact_repo(str(icopy.get("repo_display") or "Repository"))
            icopy["file_bucket"] = fbucket
            icopy["subsystem_bucket"] = sbucket
            if public_share_safe:
                if raw_fp_val and not re.fullmatch(r"Hotspot #\d+", raw_fp_val):
                    raw_paths.add(raw_fp_val)
                if raw_sub_val and not re.fullmatch(r"Subsystem #\d+", raw_sub_val):
                    raw_subs.add(raw_sub_val)
                icopy["file"] = fbucket
                icopy["subsystem"] = sbucket
            new_top.append(icopy)
        emb_hs["top_files"] = new_top

        new_repos: list[dict[str, Any]] = []
        for rrow in emb_copy.get("repos") or []:
            if not isinstance(rrow, dict):
                continue
            rc = dict(rrow)
            rc["display_name"] = _redact_repo(str(rc.get("display_name") or "Repository"))
            if public_share_safe:
                rc["visibility"] = "private"
            new_repos.append(rc)

        emb_copy["status"] = "solo_mode_na" if not team_mode else str(emb_bf.get("status") or "analyzed")
        emb_copy["author_mode"] = "team" if team_mode else "solo"
        emb_copy["privacy_mode"] = privacy_mode
        emb_copy["public_share_safe"] = public_share_safe
        emb_copy["bus_factor"] = emb_bf
        emb_copy["hotspots"] = emb_hs
        emb_copy["advisories"] = build_risk_advisories(emb_bf, emb_hs)
        emb_copy["repos"] = new_repos
        emb_copy.pop("verification", None)

        leaks_re = assert_zero_privacy_leaks(
            emb_copy,
            privacy_mode=privacy_mode,
            private_real_names=raw_repo_names,
            raw_author_tokens=raw_authors,
            raw_file_paths=raw_paths,
            raw_subsystem_names=raw_subs,
            supplied_roots=supplied_roots,
        )
        if leaks_re:
            raise PrivacyGateError(f"Privacy-Closed Gate blocked re-redacted bus_factor output: {leaks_re}")
        emb_digest = canonical_sha256(emb_copy)
        emb_copy["verification"] = {
            "bus_factor_sha256": emb_digest,
            "privacy_leak_check": "PASS",
            "leaks_found": 0,
            "public_share_safe": public_share_safe,
        }
        return emb_copy

    if not team_mode:
        bus_factor: dict[str, Any] = {
            "status": "solo_mode_na",
            "reason": "Solo author mode active; subsystem bus-factor and knowledge-silo analysis requires --all-authors or --team.",
            "author_mode": "solo",
            "ownership_threshold_pct": ownership_threshold_pct,
            "silo_min_commits": silo_min_commits,
            "unique_contributors_count": None,
            "active_subsystems_count": int(l3.get("active_subsystems_count", 0)),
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
        bus_factor = {
            "status": "insufficient_author_granularity",
            "reason": "Telemetry-only fallback lacks per-author subsystem history; pass --root <repo> for full git bus-factor analysis.",
            "author_mode": "team",
            "ownership_threshold_pct": ownership_threshold_pct,
            "silo_min_commits": silo_min_commits,
            "unique_contributors_count": int(l3.get("unique_authors_count", 0)),
            "active_subsystems_count": int(l3.get("active_subsystems_count", 0)),
            "eligible_subsystems_count": 0,
            "silo_subsystems_count": 0,
            "knowledge_silo_pct": None,
            "eligible_silo_pct": None,
            "min_bus_factor": None,
            "median_bus_factor": None,
            "silo_subsystems": [],
            "subsystems": [],
        }

    top_files: list[dict[str, Any]] = []
    raw_file_paths: set[str] = set()
    private_real_names: set[str] = set()
    for idx, item in enumerate(oversized[: max(1, top_k)], start=1):
        plines = int(item.get("prod_lines", 0))
        rdisp = str(item.get("repo_display", "Repository"))
        raw_fp = str(item.get("file", f"module_{idx}"))
        if public_share_safe:
            raw_file_paths.add(raw_fp)
        loc_comp = min(1.0, plines / float(OVERSIZED_FILE_LINE_THRESHOLD))
        score = round(50.0 * loc_comp, 2)
        is_oversized = plines > OVERSIZED_FILE_LINE_THRESHOLD
        file_bucket = f"Hotspot #{idx:02d}"
        sub_bucket = f"Subsystem #{idx:02d}"
        top_files.append({
            "rank": idx,
            "repo_display": f"Private Project {idx:02d}" if privacy_mode == "strict" and not rdisp.startswith("Private Project") else rdisp,
            "file": file_bucket if public_share_safe else raw_fp,
            "file_bucket": file_bucket,
            "subsystem": sub_bucket if public_share_safe else extract_subsystem(raw_fp),
            "subsystem_bucket": sub_bucket,
            "language": str(item.get("language", "Other")),
            "touch_commits": 0,
            "lines_added": 0,
            "lines_deleted": 0,
            "line_churn": 0,
            "contributors_count": 0,
            "prod_lines": plines,
            "deep_nested_lines": 0,
            "deep_nesting_rate_pct": 0.0,
            "decision_density_per_kloc": 0.0,
            "avg_lines_per_function": 0.0,
            "churn_index": 0.0,
            "complexity_index": round(0.40 * loc_comp, 4),
            "hotspot_score": score,
            "is_oversized": is_oversized,
            "is_deeply_nested": False,
            "is_burning": False,
            "severity": "MEDIUM" if is_oversized else "LOW",
        })

    hotspots: dict[str, Any] = {
        "status": "telemetry_fallback" if top_files else "no_files",
        "complexity_source": "telemetry_fallback",
        "files_evaluated": len(oversized),
        "burning_files_count": 0,
        "oversized_churning_count": len(top_files),
        "deeply_nested_churning_count": 0,
        "top_k": top_k,
        "top_files": top_files,
    }

    advisories = build_risk_advisories(bus_factor, hotspots)
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "engine": ENGINE_NAME,
        "status": "solo_mode_na" if not team_mode else bus_factor["status"],
        "author_mode": "team" if team_mode else "solo",
        "privacy_mode": privacy_mode,
        "public_share_safe": public_share_safe,
        "window": {
            "since": win_cfg.get("since"),
            "until": win_cfg.get("until"),
        },
        "portfolio": {
            "repos_scanned": len(repos_in),
            "commits_analyzed": int(l3.get("commits", 0)),
            "source": "telemetry_fallback",
        },
        "bus_factor": bus_factor,
        "hotspots": hotspots,
        "advisories": advisories,
        "repos": [],
        "warnings": ["telemetry_only_fallback_used"],
    }

    leaks = assert_zero_privacy_leaks(
        payload,
        privacy_mode=privacy_mode,
        private_real_names=private_real_names,
        raw_author_tokens=set(),
        raw_file_paths=raw_file_paths,
        raw_subsystem_names=set(),
        supplied_roots=supplied_roots,
    )
    if leaks:
        raise PrivacyGateError(f"Privacy-Closed Gate blocked bus_factor output: {leaks}")

    digest = canonical_sha256(payload)
    payload["verification"] = {
        "bus_factor_sha256": digest,
        "privacy_leak_check": "PASS",
        "leaks_found": 0,
        "public_share_safe": public_share_safe,
    }
    return payload


def analyze_bus_factor_and_hotspots(
    roots: list[pathlib.Path] | None = None,
    *,
    telemetry_path: pathlib.Path | None = None,
    telemetry_data: dict[str, Any] | None = None,
    manifest_path: pathlib.Path | None = None,
    manifest_data: dict[str, Any] | None = None,
    team_mode: bool | None = None,
    authors: list[str] | None = None,
    since: str | None = None,
    until: str | None = None,
    exclude_names: set[str] | None = None,
    privacy_mode: str = "auto",
    top_k: int = DEFAULT_TOP_K,
    ownership_threshold_pct: int = DEFAULT_OWNERSHIP_THRESHOLD_PCT,
    silo_min_commits: int = DEFAULT_SILO_MIN_COMMITS,
) -> dict[str, Any]:
    """Run deterministic bus-factor, knowledge-silo, and churn x complexity hotspot analysis."""
    norm_privacy = normalize_privacy_mode(privacy_mode)
    public_share_safe = norm_privacy in ("auto", "strict")
    top_k = max(1, min(50, int(top_k)))
    ownership_threshold_pct = max(50, min(100, int(ownership_threshold_pct)))
    silo_min_commits = max(1, int(silo_min_commits))

    telemetry: dict[str, Any] | None = telemetry_data
    if telemetry is None and telemetry_path is not None:
        loaded = read_json_safe(telemetry_path, max_bytes=MAX_TELEMETRY_BYTES)
        if not isinstance(loaded, dict):
            raise BusFactorError("Telemetry JSON must be an object")
        telemetry = loaded

    manifest: dict[str, Any] | None = manifest_data
    if manifest is None and manifest_path is not None:
        loaded_m = read_json_safe(manifest_path, max_bytes=MAX_MANIFEST_BYTES)
        if not isinstance(loaded_m, dict):
            raise BusFactorError("Manifest JSON must be an object")
        manifest = loaded_m

    # Resolve team_mode: explicit flag wins, else inherit from telemetry if present, else solo (False)
    eff_team_mode: bool
    if team_mode is not None:
        eff_team_mode = bool(team_mode)
    elif telemetry is not None:
        t_mode = (
            (telemetry.get("workspace_inventory") or {}).get("author_mode")
            or ((telemetry.get("layers") or {}).get("solo_and_agent_deduped") or {}).get("author_mode")
            or "solo"
        )
        eff_team_mode = str(t_mode).lower() == "team"
    else:
        eff_team_mode = False

    # Resolve window bounds
    eff_since_raw = since or ((telemetry.get("window_config") or {}).get("since") if telemetry else None)
    eff_until_raw = until or ((telemetry.get("window_config") or {}).get("until") if telemetry else None)
    since_dt = parse_window_bound(eff_since_raw, end_of_day=False) if eff_since_raw else None
    until_dt = parse_window_bound(eff_until_raw, end_of_day=True) if eff_until_raw else None
    since_iso = since_dt.strftime("%Y-%m-%d") if since_dt else None
    until_iso = until_dt.strftime("%Y-%m-%d") if until_dt else None

    supplied_roots_list = [str(r) for r in (roots or [])] + [
        str(r.expanduser().resolve()) for r in (roots or []) if r.expanduser().exists()
    ]

    if not roots:
        if telemetry is not None:
            return _analyze_from_telemetry_fallback(
                telemetry,
                team_mode=eff_team_mode,
                privacy_mode=norm_privacy,
                top_k=top_k,
                ownership_threshold_pct=ownership_threshold_pct,
                silo_min_commits=silo_min_commits,
                supplied_roots=supplied_roots_list,
            )
        raise BusFactorError("At least one --root/--roots path or --telemetry file is required")

    manifest_by_key: dict[str, dict[str, Any]] = {}
    if manifest and isinstance(manifest.get("repos"), list):
        for r in manifest["repos"]:
            if isinstance(r, dict) and r.get("canonical_key"):
                manifest_by_key[str(r["canonical_key"])] = r

    discovered, skipped = discover_git_repos(roots, exclude_names=exclude_names)
    warnings: list[str] = [f"skipped:{s['reason']}" for s in skipped]

    # Deduplicate by canonical git object store (handles worktrees & overlapping roots)
    canonical_repos: dict[str, dict[str, Any]] = {}
    all_entries_by_key: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for entry in discovered:
        meta = inspect_repo_meta(entry, privacy_mode=norm_privacy, manifest_by_key=manifest_by_key)
        if meta.get("corrupted"):
            warnings.append("corrupted_git_repo_skipped")
            continue
        ckey = meta["canonical_key"]
        all_entries_by_key[ckey].append(meta)
        if ckey not in canonical_repos or (canonical_repos[ckey]["is_worktree"] and not meta["is_worktree"]):
            canonical_repos[ckey] = meta

    display_names, private_real_names = assign_display_names(canonical_repos, privacy_mode=norm_privacy)
    repo_is_private = {
        ckey: (norm_privacy == "strict") or (meta["visibility"] == "private_or_unverified")
        for ckey, meta in canonical_repos.items()
    }

    # Extract commits deduplicated by exact SHA across checkouts/worktrees, plus live HEAD snapshots
    deduped_by_sha: dict[str, dict[str, Any]] = {}
    live_head_by_repo: dict[str, dict[str, dict[str, Any]]] = {}
    per_repo_commit_counts: dict[str, int] = collections.defaultdict(int)
    author_tokens = [a.strip().lower() for a in (authors or []) if a.strip()]

    for ckey in sorted(canonical_repos.keys()):
        primary_meta = canonical_repos[ckey]
        live_head_by_repo[ckey] = snapshot_live_head_files(primary_meta["abs_path"])
        for meta in all_entries_by_key[ckey]:
            raw_commits = extract_repo_commits_and_files(
                meta["abs_path"],
                since_iso=since_iso,
                until_iso=until_iso,
            )
            for c in raw_commits:
                if _is_external_bot(c["author_name"], c["author_email"]):
                    continue
                if not eff_team_mode and author_tokens:
                    if not _matches_author_tokens(c["author_name"], c["author_email"], author_tokens):
                        continue
                sha = c["sha"]
                if sha not in deduped_by_sha:
                    rec = dict(c)
                    rec["canonical_key"] = ckey
                    deduped_by_sha[sha] = rec
                    per_repo_commit_counts[ckey] += 1

    deduped_commits = sorted(
        deduped_by_sha.values(),
        key=lambda c: (c["date"], c["canonical_key"], c["sha"]),
    )

    bus_factor, subsystem_bucket_map, raw_subsystem_names, raw_author_tokens = compute_subsystem_bus_factor(
        deduped_commits,
        team_mode=eff_team_mode,
        display_names=display_names,
        repo_is_private=repo_is_private,
        privacy_mode=norm_privacy,
        ownership_threshold_pct=ownership_threshold_pct,
        silo_min_commits=silo_min_commits,
    )

    hotspots, raw_file_paths = compute_churn_complexity_hotspots(
        deduped_commits,
        live_head_by_repo,
        display_names=display_names,
        repo_is_private=repo_is_private,
        subsystem_bucket_map=subsystem_bucket_map,
        privacy_mode=norm_privacy,
        top_k=top_k,
    )

    # Per-repo rollups (keyed strictly by display_name)
    silos_by_repo: dict[str, int] = collections.defaultdict(int)
    subs_by_repo: dict[str, int] = collections.defaultdict(int)
    for row in bus_factor.get("subsystems") or []:
        rdisp = row["repo_display"]
        subs_by_repo[rdisp] += 1
        if row["is_silo"]:
            silos_by_repo[rdisp] += 1

    burning_by_repo: dict[str, int] = collections.defaultdict(int)
    top_score_by_repo: dict[str, float] = collections.defaultdict(float)
    for item in hotspots.get("top_files") or []:
        rdisp = item["repo_display"]
        if item["is_burning"]:
            burning_by_repo[rdisp] += 1
        if item["hotspot_score"] > top_score_by_repo[rdisp]:
            top_score_by_repo[rdisp] = item["hotspot_score"]

    repo_rollups: list[dict[str, Any]] = []
    for ckey in sorted(canonical_repos.keys(), key=lambda k: (-per_repo_commit_counts.get(k, 0), display_names[k])):
        rdisp = display_names[ckey]
        repo_rollups.append({
            "display_name": rdisp,
            "visibility": canonical_repos[ckey]["visibility"],
            "commits_analyzed": per_repo_commit_counts.get(ckey, 0),
            "active_subsystems_count": subs_by_repo.get(rdisp, 0) if eff_team_mode else None,
            "silo_subsystems_count": silos_by_repo.get(rdisp, 0) if eff_team_mode else None,
            "burning_files_in_top_k": burning_by_repo.get(rdisp, 0),
            "top_hotspot_score": round(top_score_by_repo.get(rdisp, 0.0), 2),
        })

    advisories = build_risk_advisories(bus_factor, hotspots)

    top_status = "solo_mode_na" if not eff_team_mode else bus_factor["status"]
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "engine": ENGINE_NAME,
        "status": top_status,
        "author_mode": "team" if eff_team_mode else "solo",
        "privacy_mode": norm_privacy,
        "public_share_safe": public_share_safe,
        "window": {
            "since": since_iso,
            "until": until_iso,
        },
        "portfolio": {
            "repos_scanned": len(canonical_repos),
            "commits_analyzed": len(deduped_commits),
            "source": "git_history_and_live_head",
        },
        "bus_factor": bus_factor,
        "hotspots": hotspots,
        "advisories": advisories,
        "repos": repo_rollups,
        "warnings": warnings,
    }

    leaks = assert_zero_privacy_leaks(
        payload,
        privacy_mode=norm_privacy,
        private_real_names=private_real_names,
        raw_author_tokens=raw_author_tokens,
        raw_file_paths=raw_file_paths,
        raw_subsystem_names=raw_subsystem_names,
        supplied_roots=supplied_roots_list,
    )
    if leaks:
        raise PrivacyGateError(f"Privacy-Closed Gate blocked bus_factor output due to leaks: {leaks}")

    digest = canonical_sha256(payload)
    payload["verification"] = {
        "bus_factor_sha256": digest,
        "privacy_leak_check": "PASS",
        "leaks_found": 0,
        "public_share_safe": public_share_safe,
    }
    return payload


def build_bounded_summary(
    full_payload: dict[str, Any],
    *,
    out_path: str | None = None,
    max_bytes: int = DEFAULT_MAX_SUMMARY_BYTES,
    cap_json: bool = True,
) -> dict[str, Any]:
    """Build a compact LLM-facing summary (JSON-capped <= max_bytes unless cap_json=False for post-TOON capping)."""
    cap = min(MAX_SUMMARY_BYTES_HARD_CAP, max(MIN_SUMMARY_BYTES, int(max_bytes)))
    port = full_payload.get("portfolio") or {}
    bf = full_payload.get("bus_factor") or {}
    hs = full_payload.get("hotspots") or {}

    compact_silos = [
        {
            "repo_display": s.get("repo_display"),
            "subsystem": s.get("subsystem"),
            "commits": s.get("commits", 0),
            "bus_factor": s.get("bus_factor", 1),
            "top_share_pct": s.get("top_contributor_share_pct", 100.0),
            "risk_level": s.get("risk_level", "MEDIUM"),
        }
        for s in (bf.get("silo_subsystems") or [])
    ]

    compact_hotspots = [
        {
            "rank": f.get("rank"),
            "repo_display": f.get("repo_display"),
            "file": f.get("file"),
            "language": f.get("language"),
            "touches": f.get("touch_commits", 0),
            "churn": f.get("line_churn", 0),
            "prod_lines": f.get("prod_lines", 0),
            "deep_pct": f.get("deep_nesting_rate_pct", 0.0),
            "score": f.get("hotspot_score", 0.0),
            "severity": f.get("severity", "LOW"),
            "burning": bool(f.get("is_burning")),
        }
        for f in (hs.get("top_files") or [])
    ]

    compact_repos = [
        {
            "display_name": r.get("display_name"),
            "commits": r.get("commits_analyzed", 0),
            "silos": r.get("silo_subsystems_count"),
            "burning": r.get("burning_files_in_top_k", 0),
            "top_score": r.get("top_hotspot_score", 0.0),
        }
        for r in (full_payload.get("repos") or [])
    ]

    summary: dict[str, Any] = {
        "schema_version": full_payload.get("schema_version"),
        "engine": full_payload.get("engine"),
        "status": full_payload.get("status"),
        "author_mode": full_payload.get("author_mode"),
        "privacy_mode": full_payload.get("privacy_mode"),
        "public_share_safe": full_payload.get("public_share_safe"),
        "window": full_payload.get("window"),
        "portfolio": {
            "repos_scanned": port.get("repos_scanned", 0),
            "commits_analyzed": port.get("commits_analyzed", 0),
            "source": port.get("source"),
        },
        "bus_factor": {
            "status": bf.get("status"),
            "unique_contributors_count": bf.get("unique_contributors_count"),
            "active_subsystems_count": bf.get("active_subsystems_count", 0),
            "eligible_subsystems_count": bf.get("eligible_subsystems_count", 0),
            "silo_subsystems_count": bf.get("silo_subsystems_count", 0),
            "knowledge_silo_pct": bf.get("knowledge_silo_pct"),
            "eligible_silo_pct": bf.get("eligible_silo_pct"),
            "min_bus_factor": bf.get("min_bus_factor"),
            "median_bus_factor": bf.get("median_bus_factor"),
            "silo_subsystems": compact_silos,
            "silos_omitted_for_budget": 0,
        },
        "hotspots": {
            "status": hs.get("status"),
            "files_evaluated": hs.get("files_evaluated", 0),
            "burning_files_count": hs.get("burning_files_count", 0),
            "oversized_churning_count": hs.get("oversized_churning_count", 0),
            "deeply_nested_churning_count": hs.get("deeply_nested_churning_count", 0),
            "top_files": compact_hotspots,
            "hotspots_omitted_for_budget": 0,
        },
        "advisories_count": len(full_payload.get("advisories") or []),
        "repos": compact_repos,
        "repos_omitted_for_budget": 0,
        "warnings_count": len(full_payload.get("warnings") or []),
        "verification": full_payload.get("verification") or {},
    }

    if out_path is not None:
        safe_out = out_path
        pm = full_payload.get("privacy_mode")
        home_str = str(pathlib.Path.home())
        if pm in ("auto", "strict") or (pm == "internal" and len(home_str) > 3 and home_str in safe_out):
            safe_out = pathlib.Path(out_path).name
        summary["out_path"] = safe_out

    if not cap_json:
        return summary

    def _byte_len(obj: dict[str, Any]) -> int:
        return len(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) + 1

    def _trim_list_binary(container: dict[str, Any], list_key: str, omitted_key: str) -> None:
        items = container.get(list_key)
        if not isinstance(items, list) or not items or _byte_len(summary) <= cap:
            return
        orig = list(items)
        orig_len = len(orig)
        base_omitted = int(container.get(omitted_key, 0) or 0)
        lo, hi = 0, orig_len - 1
        best = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            container[list_key] = orig[:mid]
            container[omitted_key] = base_omitted + (orig_len - mid)
            if _byte_len(summary) <= cap:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        container[list_key] = orig[:best]
        container[omitted_key] = base_omitted + (orig_len - best)

    _trim_list_binary(summary, "repos", "repos_omitted_for_budget")
    _trim_list_binary(summary["bus_factor"], "silo_subsystems", "silos_omitted_for_budget")
    _trim_list_binary(summary["hotspots"], "top_files", "hotspots_omitted_for_budget")

    if _byte_len(summary) > cap:
        for drop_key in ("out_path", "window", "verification"):
            summary.pop(drop_key, None)
            if _byte_len(summary) <= cap:
                break

    if _byte_len(summary) > cap:
        top_score = compact_hotspots[0]["score"] if compact_hotspots else 0.0
        summary = {
            "schema_version": full_payload.get("schema_version"),
            "engine": full_payload.get("engine"),
            "status": full_payload.get("status"),
            "author_mode": full_payload.get("author_mode"),
            "privacy_mode": full_payload.get("privacy_mode"),
            "public_share_safe": full_payload.get("public_share_safe"),
            "repos_scanned": port.get("repos_scanned", 0),
            "bus_factor_status": bf.get("status"),
            "knowledge_silo_pct": bf.get("knowledge_silo_pct"),
            "silo_subsystems_count": bf.get("silo_subsystems_count", 0),
            "burning_files_count": hs.get("burning_files_count", 0),
            "top_hotspot_score": top_score,
            "compacted_for_budget": True,
        }

    if _byte_len(summary) > cap:
        raise BusFactorError(f"Summary JSON still exceeds {cap} byte cap ({_byte_len(summary)} bytes)")
    return summary


def _git_commit_synthetic(
    repo: pathlib.Path,
    files: dict[str, str],
    msg: str,
    date_iso: str,
    author_name: str,
    author_email: str,
) -> str:
    for rel_file, content in files.items():
        target = repo / rel_file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        add_res = _run_git(repo, ["add", rel_file], timeout=15)
        if add_res.returncode != 0:
            raise RuntimeError(f"git add failed: {add_res.stderr}")
    env = _git_env()
    env["GIT_AUTHOR_NAME"] = author_name
    env["GIT_AUTHOR_EMAIL"] = author_email
    env["GIT_COMMITTER_NAME"] = author_name
    env["GIT_COMMITTER_EMAIL"] = author_email
    env["GIT_AUTHOR_DATE"] = date_iso
    env["GIT_COMMITTER_DATE"] = date_iso
    proc = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgSign=false", "-C", str(repo), "commit", "-m", msg],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
        env=env,
        shell=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git commit failed: {proc.stderr}")
    sha_res = _run_git(repo, ["rev-parse", "HEAD"], timeout=10)
    return sha_res.stdout.strip()


def _build_complex_python_module(extra_blocks: int = 0) -> str:
    """Generate a deterministic >800 prod LOC Python module with >= 20% deep nesting."""
    lines: list[str] = ["def process_ledger_batch(items, mode, flags):"]
    lines.append("    total = 0")
    lines.append("    for idx, item in enumerate(items):")
    lines.append("        if item is not None:")
    lines.append("            if mode == 'strict':")
    lines.append("                if flags.get('verify'):")
    # 250+ deeply nested lines (>= 16 leading spaces)
    for i in range(260):
        lines.append(f"                    if item > {i} and idx >= 0:")
        lines.append(f"                        total += ({i} + 1)")
    lines.append("    return total")
    lines.append("")
    # Add additional production lines to exceed 800 non-empty LOC cleanly
    lines.append("def evaluate_rules(records):")
    lines.append("    score = 0")
    for i in range(320 + extra_blocks * 15):
        lines.append(f"    if len(records) > {i}:")
        lines.append(f"        score += {i % 7 + 1}")
    lines.append("    return score")
    return "\n".join(lines) + "\n"


def run_self_test() -> dict[str, Any]:
    """Run hermetic self-test covering team bus-factor, solo_mode_na, burning files, strict privacy, symlinks, and <= 8 KiB cap."""
    with tempfile.TemporaryDirectory(prefix="pacemaker_bus_factor_test_") as td:
        root = pathlib.Path(td).resolve()
        repo = root / "SecretStealthCore"
        repo.mkdir(parents=True)
        init_res = _run_git(repo, ["init", "-b", "main"], timeout=15)
        if init_res.returncode != 0:
            raise RuntimeError(f"git init failed: {init_res.stderr}")

        alice = ("Alice SecretOwner", "alice.secret@example.com")
        bob = ("Bob Engineer", "bob.eng@example.com")
        carol = ("Carol Architect", "carol.arch@example.com")
        bot = ("dependabot[bot]", "dependabot[bot]@users.noreply.github.com")

        # 1. Silo + Burning File: src/billing/ledger.py (6 commits, Alice only, >800 LOC, >=20% deep nesting)
        shas: list[str] = []
        for i in range(6):
            shas.append(
                _git_commit_synthetic(
                    repo,
                    {"src/billing/ledger.py": _build_complex_python_module(extra_blocks=i)},
                    f"feat(billing): ledger revision {i + 1}",
                    f"2026-06-{1 + i:02d}T10:00:00Z",
                    alice[0],
                    alice[1],
                )
            )

        # 2. Shared healthy subsystem: src/api/routes.py (6 commits across 3 authors -> bus_factor == 3, small clean file)
        for idx, person in enumerate([alice, bob, carol, alice, bob, carol]):
            shas.append(
                _git_commit_synthetic(
                    repo,
                    {
                        "src/api/routes.py": (
                            f"def route_{idx}(req):\n"
                            f"    return {{'ok': True, 'step': {idx}}}\n"
                        )
                    },
                    f"feat(api): route step {idx + 1}",
                    f"2026-06-{10 + idx:02d}T11:00:00Z",
                    person[0],
                    person[1],
                )
            )

        # 3. Low-volume subsystem (< 5 commits): src/small/util.py (2 commits by Alice -> not a silo)
        for i in range(2):
            shas.append(
                _git_commit_synthetic(
                    repo,
                    {"src/small/util.py": f"def helper():\n    return {i + 1}\n"},
                    f"chore(small): tweak {i + 1}",
                    f"2026-06-{20 + i:02d}T12:00:00Z",
                    alice[0],
                    alice[1],
                )
            )

        # 4. External bot commit (must be ignored)
        _git_commit_synthetic(
            repo,
            {"src/billing/ledger.py": _build_complex_python_module(extra_blocks=6)},
            "chore(deps): bump lock",
            "2026-06-22T12:00:00Z",
            bot[0],
            bot[1],
        )

        # (A) Team mode in internal privacy -> verify exact bus-factor & burning file metrics
        team_internal = analyze_bus_factor_and_hotspots(
            [repo],
            team_mode=True,
            privacy_mode="internal",
        )
        assert team_internal["status"] == "analyzed"
        bf_int = team_internal["bus_factor"]
        assert bf_int["status"] == "analyzed"
        assert bf_int["unique_contributors_count"] == 3
        assert bf_int["active_subsystems_count"] == 3
        assert bf_int["eligible_subsystems_count"] == 2
        assert bf_int["silo_subsystems_count"] == 1
        assert bf_int["knowledge_silo_pct"] == 33.33
        assert bf_int["eligible_silo_pct"] == 50.0
        assert bf_int["min_bus_factor"] == 1
        assert len(bf_int["silo_subsystems"]) == 1
        silo0 = bf_int["silo_subsystems"][0]
        assert silo0["subsystem"] == "src/billing"
        assert silo0["bus_factor"] == 1
        assert silo0["commits"] == 6
        assert silo0["top_contributor_share_pct"] == 100.0
        assert silo0["is_silo"] is True

        api_sub = [s for s in bf_int["subsystems"] if s["subsystem"] == "src/api"][0]
        assert api_sub["bus_factor"] == 3
        assert api_sub["is_silo"] is False

        small_sub = [s for s in bf_int["subsystems"] if s["subsystem"] == "src/small"][0]
        assert small_sub["bus_factor"] == 1
        assert small_sub["is_eligible"] is False
        assert small_sub["is_silo"] is False

        hs_int = team_internal["hotspots"]
        assert hs_int["status"] == "analyzed"
        assert hs_int["burning_files_count"] >= 1
        top0 = hs_int["top_files"][0]
        assert top0["file"] == "src/billing/ledger.py"
        assert top0["is_oversized"] is True
        assert top0["is_deeply_nested"] is True
        assert top0["is_burning"] is True
        assert top0["severity"] == "HIGH"
        assert top0["hotspot_score"] >= 65.0
        assert len(team_internal["advisories"]) >= 2

        # (B) Solo mode -> honest solo_mode_na (no fabricated silos), hotspots still computed
        solo_res = analyze_bus_factor_and_hotspots(
            [repo],
            team_mode=False,
            privacy_mode="internal",
        )
        assert solo_res["status"] == "solo_mode_na"
        assert solo_res["bus_factor"]["status"] == "solo_mode_na"
        assert solo_res["bus_factor"]["knowledge_silo_pct"] is None
        assert solo_res["bus_factor"]["silo_subsystems_count"] == 0
        assert solo_res["bus_factor"]["silo_subsystems"] == []
        assert solo_res["hotspots"]["status"] == "analyzed"
        assert solo_res["hotspots"]["top_files"][0]["file"] == "src/billing/ledger.py"
        assert all(a["category"] != "Knowledge Silo / Bus Factor" for a in solo_res["advisories"])

        # (C) Strict privacy mode -> zero leaks of repo name, authors, emails, raw paths, SHAs, root paths
        team_strict = analyze_bus_factor_and_hotspots(
            [repo],
            team_mode=True,
            privacy_mode="strict",
        )
        assert team_strict["public_share_safe"] is True
        assert team_strict["bus_factor"]["silo_subsystems_count"] == 1
        assert team_strict["hotspots"]["top_files"][0]["file"].startswith("Hotspot #")
        assert team_strict["bus_factor"]["silo_subsystems"][0]["subsystem"].startswith("Subsystem #")
        strict_json = json.dumps(team_strict, ensure_ascii=False)
        for forbidden in (
            "SecretStealthCore",
            "Alice SecretOwner",
            "alice.secret@example.com",
            "Bob Engineer",
            "bob.eng@example.com",
            "Carol Architect",
            "carol.arch@example.com",
            "src/billing/ledger.py",
            "src/api/routes.py",
            "src/small/util.py",
            "src/billing",
            "src/api",
            "src/small",
            str(root),
            shas[0],
        ):
            assert forbidden not in strict_json, f"Leak detected in strict output: {forbidden!r}"

        # (D) Determinism check
        team_strict_repeat = analyze_bus_factor_and_hotspots(
            [repo],
            team_mode=True,
            privacy_mode="strict",
        )
        assert team_strict_repeat["verification"]["bus_factor_sha256"] == team_strict["verification"]["bus_factor_sha256"]

        # (E) Symlink refusal on --out and --telemetry
        real_target = root / "real_target.json"
        real_target.write_text("{}", encoding="utf-8")
        sym_out = root / "sym_out.json"
        sym_out.symlink_to(real_target)
        out_refused = False
        try:
            write_text_atomic(sym_out, "{}\n")
        except SymlinkRefusalError:
            out_refused = True
        assert out_refused, "Expected SymlinkRefusalError on symlinked --out target"

        sym_tel = root / "sym_telemetry.json"
        sym_tel.symlink_to(real_target)
        tel_refused = False
        try:
            read_json_safe(sym_tel)
        except SymlinkRefusalError:
            tel_refused = True
        assert tel_refused, "Expected SymlinkRefusalError on symlinked --telemetry input"

        # (F) Telemetry-only fallback (no --root)
        tel_fallback_data = {
            "window_config": {"since": "2026-06-01", "until": "2026-06-30"},
            "workspace_inventory": {"author_mode": "solo"},
            "layers": {
                "solo_and_agent_deduped": {"commits": 14, "active_subsystems_count": 3, "author_mode": "solo"},
                "solo_ownership_split": {
                    "owned_live_codebase_snapshot": {
                        "debt_hotspots": {
                            "oversized_files": [
                                {"repo_display": "SecretRepo", "file": "src/big.py", "prod_lines": 1200, "language": "Python"}
                            ]
                        }
                    }
                },
            },
            "repos": [{"display_name": "SecretRepo"}],
        }
        fb = analyze_bus_factor_and_hotspots(telemetry_data=tel_fallback_data, privacy_mode="strict")
        assert fb["bus_factor"]["status"] == "solo_mode_na"
        assert fb["hotspots"]["status"] == "telemetry_fallback"
        assert "src/big.py" not in json.dumps(fb)

        # (G) Bounded <= 8192 byte summary (normal + 124-repo stress payload)
        out_file = root / "bus_factor_out.json"
        write_text_atomic(out_file, json.dumps(team_strict, indent=2, ensure_ascii=False) + "\n")
        summary = build_bounded_summary(team_strict, out_path=str(out_file), max_bytes=DEFAULT_MAX_SUMMARY_BYTES)
        summary_bytes = len((json.dumps(summary, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8"))
        assert summary_bytes <= DEFAULT_MAX_SUMMARY_BYTES

        stress_payload = dict(team_strict)
        stress_payload["repos"] = [
            {
                "display_name": f"Private Project {i:03d}",
                "visibility": "private_or_unverified",
                "commits_analyzed": 25 + i,
                "active_subsystems_count": 4,
                "silo_subsystems_count": 2,
                "burning_files_in_top_k": 1,
                "top_hotspot_score": 78.5,
            }
            for i in range(1, 125)
        ]
        stress_summary = build_bounded_summary(stress_payload, max_bytes=DEFAULT_MAX_SUMMARY_BYTES)
        stress_bytes = len((json.dumps(stress_summary, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8"))
        assert stress_bytes <= DEFAULT_MAX_SUMMARY_BYTES
        assert stress_summary["repos_omitted_for_budget"] > 0

        return {
            "self_test": "PASS",
            "engine": ENGINE_NAME,
            "schema_version": SCHEMA_VERSION,
            "checks": {
                "team_bus_factor_and_silo_math": "PASS",
                "churn_x_complexity_burning_files": "PASS",
                "solo_mode_na_honesty": "PASS",
                "strict_privacy_redaction": "PASS",
                "symlink_refusal": "PASS",
                "telemetry_only_fallback": "PASS",
                "deterministic_sha256": "PASS",
                "bounded_summary_bytes": summary_bytes,
                "stress_124_repos_summary_bytes": stress_bytes,
                "bounded_summary_cap": DEFAULT_MAX_SUMMARY_BYTES,
            },
            "sample_bus_factor_sha256": team_strict["verification"]["bus_factor_sha256"],
        }


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="PaceMaker Git Bus-Factor, Knowledge-Silo & Churn x Complexity Hotspot Analyzer"
    )
    p.add_argument("--root", action="append", default=[], help="Git repo or parent folder to scan (repeatable)")
    p.add_argument("--roots", type=str, default=None, help="Comma-separated list of repo/folder roots")
    p.add_argument("--telemetry", type=str, default=None, help="Optional path to raw_telemetry.json")
    p.add_argument("--manifest", type=str, default=None, help="Optional path to repo_manifest.json")
    p.add_argument("--all-authors", action="store_true", help="Enable team mode (compute subsystem bus factor & knowledge silos)")
    p.add_argument("--team", action="store_true", help="Alias for --all-authors (team mode)")
    p.add_argument("--solo", action="store_true", help="Explicitly force solo mode (bus_factor.status = solo_mode_na)")
    p.add_argument("--authors", type=str, default=None, help="Optional comma-separated author names/emails for solo filtering")
    p.add_argument("--exclude", type=str, default=None, help="Comma-separated repo/folder names to exclude")
    p.add_argument("--since", type=str, default=None, help="Window start date (YYYY-MM-DD or ISO-8601)")
    p.add_argument("--until", type=str, default=None, help="Window end date (YYYY-MM-DD or ISO-8601)")
    p.add_argument("--privacy", choices=PRIVACY_CLI_CHOICES, default="auto", help="Privacy mode")
    p.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, help="Max top burning files to emit (default 10)")
    p.add_argument(
        "--ownership-threshold",
        type=int,
        default=DEFAULT_OWNERSHIP_THRESHOLD_PCT,
        help="Cumulative commit ownership %% threshold for bus factor (default 80)",
    )
    p.add_argument(
        "--silo-min-commits",
        type=int,
        default=DEFAULT_SILO_MIN_COMMITS,
        help="Minimum subsystem commits required to flag bus_factor == 1 as a silo (default 5)",
    )
    p.add_argument("--out", type=str, default=None, help="Optional path to write full JSON artifact")
    p.add_argument("--verify", action="store_true", help="Verify canonical bus_factor_sha256 after writing --out")
    p.add_argument(
        "--max-summary-bytes",
        type=int,
        default=DEFAULT_MAX_SUMMARY_BYTES,
        help="Max UTF-8 bytes for stdout summary (capped at 8192)",
    )
    p.add_argument(
        "--format",
        type=str,
        default=None,
        help="Stdout summary format: json (default) or toon (encode-only tabular TOON <= 8192 B)",
    )
    p.add_argument(
        "--toon",
        action="store_true",
        help="Shorthand for --format toon (encode-only tabular TOON stdout)",
    )
    p.add_argument(
        "--json",
        action="store_true",
        dest="json_flag",
        help="Explicitly emit JSON stdout summary (default; conflicts with --format toon / --toon)",
    )
    p.add_argument("--self-test", action="store_true", help="Run hermetic self-test suite")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        out_fmt = toon_mod.resolve_cli_output_format(
            args.format,
            toon_flag=bool(args.toon),
            json_flag=bool(args.json_flag),
        )
    except toon_mod.ToonFormatError as exc:
        err_obj = {"status": "error", "error_type": type(exc).__name__, "message": str(exc)}
        print(json.dumps(err_obj, separators=(",", ":"), ensure_ascii=False), file=sys.stderr)
        return 2

    if args.self_test:
        result = run_self_test()
        if out_fmt == "toon":
            out_str = toon_mod.cap_toon_payload(result, DEFAULT_MAX_SUMMARY_BYTES - 1)
            assert len((out_str + "\n").encode("utf-8")) <= DEFAULT_MAX_SUMMARY_BYTES
            print(out_str)
            return 0
        out_str = json.dumps(result, separators=(",", ":"), ensure_ascii=False)
        assert len((out_str + "\n").encode("utf-8")) <= DEFAULT_MAX_SUMMARY_BYTES
        print(out_str)
        return 0

    try:
        roots: list[pathlib.Path] = [pathlib.Path(r) for r in (args.root or []) if r]
        if args.roots:
            for item in args.roots.split(","):
                item = item.strip()
                if item:
                    roots.append(pathlib.Path(item))

        telemetry_path = pathlib.Path(args.telemetry) if args.telemetry else None
        manifest_path = pathlib.Path(args.manifest) if args.manifest else None
        if not roots and telemetry_path is None:
            raise BusFactorError("At least one --root/--roots or --telemetry path is required (or pass --self-test)")

        team_mode_arg: bool | None = None
        if args.all_authors or args.team:
            team_mode_arg = True
        elif args.solo:
            team_mode_arg = False

        authors_list = [a.strip() for a in (args.authors or "").split(",") if a.strip()] or None
        excludes = {e.strip() for e in (args.exclude or "").split(",") if e.strip()}

        payload = analyze_bus_factor_and_hotspots(
            roots or None,
            telemetry_path=telemetry_path,
            manifest_path=manifest_path,
            team_mode=team_mode_arg,
            authors=authors_list,
            since=args.since,
            until=args.until,
            exclude_names=excludes,
            privacy_mode=args.privacy,
            top_k=args.top_k,
            ownership_threshold_pct=args.ownership_threshold,
            silo_min_commits=args.silo_min_commits,
        )

        out_path_str: str | None = None
        if args.out:
            out_path = pathlib.Path(args.out)
            write_text_atomic(out_path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
            out_path_str = str(out_path)
            if args.verify:
                reloaded = read_json_safe(out_path, max_bytes=MAX_TELEMETRY_BYTES)
                saved_sha = reloaded.pop("verification")["bus_factor_sha256"]
                if canonical_sha256(reloaded) != saved_sha:
                    raise BusFactorError("bus_factor_sha256 verification failed after write")

        eff_cap = min(MAX_SUMMARY_BYTES_HARD_CAP, max(MIN_SUMMARY_BYTES, args.max_summary_bytes))
        if out_fmt == "toon":
            # Cap AFTER TOON encoding (never pre-truncate in JSON before encoding to TOON)
            summary = build_bounded_summary(
                payload,
                out_path=out_path_str,
                max_bytes=eff_cap,
                cap_json=False,
            )
            out_toon = toon_mod.cap_toon_payload(summary, eff_cap - 1)
            if len((out_toon + "\n").encode("utf-8")) > eff_cap:
                raise BusFactorError("Stdout TOON summary exceeded byte budget")
            print(out_toon)
            return 0

        summary = build_bounded_summary(
            payload,
            out_path=out_path_str,
            max_bytes=args.max_summary_bytes,
        )
        out_json = json.dumps(summary, separators=(",", ":"), ensure_ascii=False)
        if len((out_json + "\n").encode("utf-8")) > eff_cap:
            raise BusFactorError("Stdout summary exceeded byte budget")
        print(out_json)
        return 0
    except (BusFactorError, ValueError, OSError) as exc:
        safe_err = scrub_secrets(str(exc))
        err_obj = {"status": "error", "error_type": type(exc).__name__, "message": safe_err}
        print(json.dumps(err_obj, separators=(",", ":"), ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
