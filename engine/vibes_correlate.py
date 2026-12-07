#!/usr/bin/env python3
"""
PaceMaker — Privacy-Safe .ai-audit/ VIBES Provenance & Git Velocity Correlation Engine.

Discovers and parses read-only `.ai-audit/` VIBES provenance directories across 1..N git
repositories and correlates VIBES-attested commits and line spans against git commit
telemetry (`raw_telemetry.json` and/or local git history):
  1. AI-vs-Human Commit & LOC Split (VIBES-attested vs. human-only vs. Co-Authored-By trailer lower bound)
  2. Rework / Churn Rate (7d / 14d / 30d file-unit & line-weighted modification/revert rates)
  3. Velocity & Craft Comparison (commits/active-day, median diff LOC, test co-commit %, vertical slices)
  4. Model / Tool Breakdown (scrubbed aggregate counts by tool_name / model_name)

Security & Privacy Invariants:
  - Hard-Blocks `.ai-audit/blobs/`: NEVER lists, stats, or reads `.ai-audit/blobs/`.
    Only an explicit allowlist of metadata files (`config.json`, `manifest.json`,
    `annotations.jsonl`) may ever be opened.
  - Strips Sensitive Raw Contents Across ALL Privacy Modes: Ignores `description`,
    `prompt_*`, `reasoning_*`, `command_*`, `decision_*`, `blob_*`, `task_*`, `result_*`,
    `network_*`, and `mcp_*` raw contents (retaining only integer counts, boolean presence,
    `environment_hash -> tool_name/model_name` lookup, `assurance_level`, and line-span counts).
  - Symlink Refusal & Bounded Reads: Refuses symlinked `.ai-audit/` directories, metadata
    files, ancestors, telemetry/manifest inputs, and output targets (`is_symlink()` +
    `O_NOFOLLOW` + `stat.S_ISREG` + realpath containment), enforcing strict byte & line caps.
  - Fail-Closed Privacy Gate: In `strict` / `auto` modes, redacts private repo names,
    suppresses all file paths and commit/session hashes, and blocks any secret/email/URL/
    home-path/wire-tag leak before emitting output.
  - Bounded LLM Context Output: Writes full correlation JSON only to `--out <path>` and
    emits a compact JSON summary strictly <= 8192 UTF-8 bytes (including trailing newline)
    to stdout by default.

Usage:
  python3 engine/vibes_correlate.py --root <repo-or-dir> [--root <dir2>] \\
    [--roots <p1,p2>] [--telemetry raw_telemetry.json] [--manifest repo_manifest.json] \\
    [--exclude "sandbox,archive"] [--since YYYY-MM-DD] [--until YYYY-MM-DD] \\
    [--privacy auto|strict|internal|local] [--out vibes_correlation.json] [--verify]
  python3 engine/vibes_correlate.py --self-test
"""

from __future__ import annotations

import argparse
import collections
import datetime
import errno
import hashlib
import json
import os
import pathlib
import re
import secrets
import stat
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Any

SCHEMA_VERSION = "1.0.0"
ENGINE_NAME = "pacemaker.vibes_correlate"

DEFAULT_MAX_SUMMARY_BYTES = 8192
MIN_SUMMARY_BYTES = 512
MAX_SUMMARY_BYTES_HARD_CAP = 8192

MAX_SCAN_DEPTH = 4
MAX_SCAN_DIRS = 50_000
MAX_DISCOVERED_REPOS = 2_000
SCAN_DEADLINE_SECONDS = 120.0
GIT_TIMEOUT_SECONDS = 120
MAX_CONFIG_BYTES = 1_048_576          # 1 MiB
MAX_MANIFEST_BYTES = 33_554_432       # 32 MiB
MAX_ANNOTATIONS_BYTES = 67_108_864    # 64 MiB
MAX_ANNOTATION_LINES = 500_000
MAX_TELEMETRY_BYTES = 67_108_864      # 64 MiB
MAX_MANIFEST_INPUT_BYTES = 16_777_216 # 16 MiB

ALLOWED_AUDIT_FILES = frozenset({"config.json", "manifest.json", "annotations.jsonl"})
REWORK_WINDOWS_DAYS: tuple[int, ...] = (7, 14, 30)

PRIVACY_MODES = ("auto", "strict", "internal", "local")
PRIVACY_CLI_CHOICES = ("auto", "strict", "internal", "local", "open")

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
DATA_DUMP_LINE_THRESHOLD = 5000

PROGRAMMING_EXTENSIONS = frozenset({
    ".rs", ".py", ".pyi", ".ts", ".tsx", ".mts", ".cts",
    ".js", ".jsx", ".mjs", ".cjs", ".kt", ".kts", ".go",
    ".c", ".h", ".cc", ".cpp", ".hpp", ".swift", ".java",
    ".rb", ".php", ".sh", ".bash", ".zsh", ".fish", ".ps1",
    ".css", ".scss", ".sass", ".less", ".sql", ".dockerfile",
    ".tf", ".nix", ".lua", ".zig", ".sol", ".proto",
    ".graphql", ".gql", ".vue", ".svelte", ".astro",
    ".cs", ".dart", ".m", ".ex", ".exs", ".scala",
})

TEST_PATH_RE = re.compile(
    r"(?:^|/)(?:__tests__|tests?|spec|specs|e2e|integration|unit)(?:/|$)"
    r"|(?:_test\.|\.test\.|\.spec\.|(?<![A-Za-z0-9_])test_[^/]+$)",
    re.I,
)
CO_AUTHOR_RE = re.compile(r"^[ \t]*Co-Authored-By:[ \t]*([^\r\n]+)$", re.I | re.M)
AI_TRAILER_HINT_RE = re.compile(
    r"\b(?:claude|anthropic|copilot|github-copilot|cursor|codex|openai|gemini|"
    r"antigravity|windsurf|codeium|aider|devin|swe-agent|grok|xai|opencode|"
    r"maestro|noreply@anthropic\.com)\b",
    re.I,
)
REVERT_RE = re.compile(r"^(?:revert\b|reverts\b|rollback\b)", re.I)
REVERT_COMMIT_REF_RE = re.compile(r"reverts\s+commit\s+([0-9a-f]{7,40})\b", re.I)
HEX_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
SHORT_TOKEN_RE = re.compile(r"^[a-z0-9._:/+-]{1,48}$", re.I)

# Blocked raw-content field rules (defense-in-depth alongside strict allowlist)
BLOCKED_FIELD_EXACT = frozenset({
    "description",
    "prompt",
    "reasoning",
    "command",
    "decision",
    "rationale",
    "reason",
    "metadata",
    "options",
    "selected",
    "args",
    "cwd",
    "target_path",
    "error",
    "prompt_context_files",
    "tool_extensions",
    "model_parameters",
    "source_ref",
    "target_ref",
    "delegated_files",
})
BLOCKED_FIELD_PREFIXES = (
    "prompt_",
    "reasoning_",
    "command_",
    "decision_",
    "blob_",
    "task_",
    "result_",
    "network_",
    "mcp_",
)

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

SCHEMA_AND_TOOL_VOCAB = frozenset({
    "crew", "maestro", "pacemaker", "vibes", "auto", "strict", "internal", "local",
    "open", "high", "medium", "low", "none", "unknown", "ok", "pass", "fail",
    "true", "false", "code", "repo", "repos", "api", "cli", "web", "app", "apps",
    "core", "docs", "test", "tests", "line", "session", "edge", "delegation",
    "modify", "create", "delete", "add", "edit", "replace", "insert", "refactor",
})


class VibesCorrelateError(RuntimeError):
    """Base error for VIBES provenance correlation failures."""


class SymlinkRefusalError(VibesCorrelateError):
    """Raised when a symlink is encountered on a guarded path."""


class VibesBlobAccessBlockedError(VibesCorrelateError):
    """Raised when any attempt is made to access `.ai-audit/blobs/` or non-allowlisted audit files."""


class PrivacyGateError(VibesCorrelateError):
    """Raised when the fail-closed privacy gate detects a leak."""


def normalize_privacy_mode(mode: str | None) -> str:
    m = (mode or "auto").strip().lower()
    if m == "open":
        return "local"
    if m not in PRIVACY_MODES:
        raise ValueError(f"Invalid --privacy mode '{mode}'; expected one of {PRIVACY_CLI_CHOICES}")
    return m


def canonical_sha256(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def scrub_secrets(text: str) -> str:
    out = text
    for _label, pat in SECRET_PATTERNS:
        out = pat.sub("[REDACTED_SECRET]", out)
    return out


def scrub_identifier(raw: Any, *, default: str = "unknown", max_chars: int = 64) -> str:
    """Scrub tool/model/version/action identifiers: zero secrets, ANSI, BiDi, emails, URLs, wire tags."""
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


def _normalize_short_token(raw: Any, *, default: str = "unknown", max_chars: int = 32) -> str:
    cleaned = scrub_identifier(raw, default=default, max_chars=max_chars).lower()
    cleaned = re.sub(r"[^a-z0-9._:-]+", "_", cleaned).strip("_")
    return cleaned[:max_chars] if cleaned else default


def _normalize_rel_path(raw: Any) -> str:
    if raw is None:
        return ""
    text = str(raw).strip().replace("\\", "/")
    text = ANSI_ESCAPE_RE.sub("", text)
    text = BIDI_AND_INVISIBLE_RE.sub("", text)
    text = CONTROL_CHARS_RE.sub("", text)
    while text.startswith("./"):
        text = text[2:]
    text = text.lstrip("/")
    text = re.sub(r"/+", "/", text)
    return text


def _is_blocked_field(key: str) -> bool:
    lk = key.lower()
    if lk in BLOCKED_FIELD_EXACT:
        return True
    return any(lk.startswith(pref) for pref in BLOCKED_FIELD_PREFIXES)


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


def ts_in_window(
    dt: datetime.datetime | None,
    since_dt: datetime.datetime | None,
    until_dt: datetime.datetime | None,
) -> bool:
    if since_dt is None and until_dt is None:
        return True
    if dt is None:
        return False
    if since_dt is not None and dt < since_dt:
        return False
    if until_dt is not None and dt > until_dt:
        return False
    return True


DARWIN_SYSTEM_ROOT_SYMLINKS = frozenset({"/var", "/tmp", "/etc"})


def _is_darwin_system_root_symlink(path: pathlib.Path) -> bool:
    return sys.platform == "darwin" and os.path.abspath(str(path)) in DARWIN_SYSTEM_ROOT_SYMLINKS


def _assert_not_symlink_path(
    path: pathlib.Path,
    *,
    check_ancestors_under: pathlib.Path | None = None,
    check_all_ancestors: bool = True,
) -> None:
    """Refuse symlinks on the target path and any ancestor component (bounded under base_dir or full ancestor walk)."""
    if path.is_symlink():
        raise SymlinkRefusalError(f"Refused symlink path: {path.name}")
    if check_ancestors_under is not None:
        if check_ancestors_under.is_symlink():
            raise SymlinkRefusalError(f"Refused symlink base directory: {check_ancestors_under.name}")
        base_abs = os.path.abspath(str(check_ancestors_under))
        cur = path.parent
        while True:
            cur_abs = os.path.abspath(str(cur))
            if cur.is_symlink():
                raise SymlinkRefusalError(f"Refused symlink directory component: {cur.name}")
            if cur_abs == base_abs or cur == cur.parent:
                break
            cur = cur.parent
        # Verify resolved target stays within resolved base_dir (blocks traversal/escapes)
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
        seen: set[str] = set()
        while True:
            cur_abs = os.path.abspath(str(cur))
            if cur_abs in seen:
                break
            seen.add(cur_abs)
            if cur.is_symlink() and not _is_darwin_system_root_symlink(cur):
                raise SymlinkRefusalError(f"Refused symlink ancestor directory: {cur.name}")
            if cur == cur.parent:
                break
            cur = cur.parent


def assert_not_blobs_path(path: pathlib.Path) -> None:
    """Hard-block any path pointing inside `.ai-audit/blobs/`."""
    parts = [p.lower() for p in path.parts]
    for i, seg in enumerate(parts):
        if seg == ".ai-audit" and i + 1 < len(parts) and parts[i + 1] == "blobs":
            raise VibesBlobAccessBlockedError("Hard-blocked access to .ai-audit/blobs/")
        if seg == "blobs" and i > 0 and parts[i - 1] == ".ai-audit":
            raise VibesBlobAccessBlockedError("Hard-blocked access to .ai-audit/blobs/")


def _read_bounded_regular_bytes(
    path: pathlib.Path,
    *,
    max_bytes: int,
    base_dir: pathlib.Path | None = None,
) -> bytes:
    """Read a regular non-symlink file with O_NOFOLLOW, stat.S_ISREG, and bounded byte limit."""
    assert_not_blobs_path(path)
    _assert_not_symlink_path(path, check_ancestors_under=base_dir)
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
            raise VibesCorrelateError(f"Refused non-regular file: {path.name}")
        if st.st_size > max_bytes:
            raise VibesCorrelateError(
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
                raise VibesCorrelateError(
                    f"File read exceeded bounded size limit ({max_bytes} bytes): {path.name}"
                )
            chunks.append(chunk)
    finally:
        os.close(fd)
    return b"".join(chunks)


def read_json_safe(
    path: pathlib.Path,
    *,
    max_bytes: int = MAX_MANIFEST_INPUT_BYTES,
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
    _assert_not_symlink_path(target_path, check_ancestors_under=base_dir)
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


def _open_allowed_audit_bytes(
    audit_dir: pathlib.Path,
    filename: str,
    *,
    repo_root: pathlib.Path,
    max_bytes: int,
) -> bytes | None:
    """Read ONLY allowlisted VIBES metadata files inside `.ai-audit/`; hard-blocks `.ai-audit/blobs/`."""
    if filename not in ALLOWED_AUDIT_FILES or "/" in filename or "\\" in filename or "blobs" in filename.lower():
        raise VibesBlobAccessBlockedError(f"Blocked non-allowlisted .ai-audit file access: {filename!r}")
    target = audit_dir / filename
    assert_not_blobs_path(target)
    if not target.exists() and not target.is_symlink():
        return None
    return _read_bounded_regular_bytes(target, max_bytes=max_bytes, base_dir=repo_root)


def parse_vibes_audit_dir(
    repo_path: pathlib.Path,
    *,
    since_dt: datetime.datetime | None = None,
    until_dt: datetime.datetime | None = None,
    max_config_bytes: int = MAX_CONFIG_BYTES,
    max_manifest_bytes: int = MAX_MANIFEST_BYTES,
    max_annotations_bytes: int = MAX_ANNOTATIONS_BYTES,
    max_annotation_lines: int = MAX_ANNOTATION_LINES,
) -> dict[str, Any]:
    """
    Safely discover and parse read-only `.ai-audit/` VIBES metadata in `repo_path`.

    Security invariants:
      - NEVER accesses `.ai-audit/blobs/`.
      - Refuses symlinked `.ai-audit/` directory or any symlinked metadata file (`SymlinkRefusalError`).
      - Strips/ignores `description`, `prompt_*`, `reasoning_*`, `command_*`, `decision_*` raw contents.
      - Enforces bounded file sizes and line limits.
    """
    if repo_path.is_symlink():
        raise SymlinkRefusalError(f"Refused symlink repository path: {repo_path.name}")
    audit_dir = repo_path / ".ai-audit"
    if audit_dir.is_symlink():
        raise SymlinkRefusalError("Refused symlink .ai-audit directory")
    if not audit_dir.exists():
        return {
            "present": False,
            "standard": None,
            "standard_version": None,
            "default_assurance_level": None,
            "environments": {},
            "manifest_entry_counts": {},
            "line_annotations": [],
            "sessions_count": 0,
            "session_envs": {},
            "edges_count": 0,
            "edge_types": {},
            "delegations_count": 0,
            "delegation_statuses": {},
            "assurance_counts": {},
            "action_counts": {},
            "provenance_ref_counts": {
                "with_prompt_ref": 0,
                "with_reasoning_ref": 0,
                "with_command_ref": 0,
                "with_decision_ref": 0,
            },
            "malformed_lines_skipped": 0,
            "warnings": [],
        }

    _assert_not_symlink_path(audit_dir, check_ancestors_under=repo_path)
    if not audit_dir.is_dir():
        raise VibesCorrelateError(".ai-audit exists but is not a directory")

    warnings: list[str] = []
    standard: str | None = None
    standard_version: str | None = None
    default_assurance: str | None = None

    # 1. config.json (allowlisted fields only)
    cfg_bytes = _open_allowed_audit_bytes(
        audit_dir, "config.json", repo_root=repo_path, max_bytes=max_config_bytes
    )
    if cfg_bytes is not None:
        try:
            cfg = json.loads(cfg_bytes.decode("utf-8"))
            if isinstance(cfg, dict):
                if cfg.get("standard") is not None:
                    standard = scrub_identifier(cfg.get("standard"), default="VIBES", max_chars=32)
                if cfg.get("standard_version") is not None:
                    standard_version = scrub_identifier(cfg.get("standard_version"), default="unknown", max_chars=24)
                elif cfg.get("version") is not None:
                    standard_version = scrub_identifier(cfg.get("version"), default="unknown", max_chars=24)
                if cfg.get("assurance_level") is not None:
                    default_assurance = _normalize_short_token(cfg.get("assurance_level"), default="unknown")
        except (UnicodeDecodeError, json.JSONDecodeError):
            warnings.append("config_json_parse_error")

    # 2. manifest.json (ONLY environment tool/model metadata + aggregate type counts; zero raw text/blobs)
    environments: dict[str, dict[str, str]] = {}
    manifest_entry_counts: dict[str, int] = collections.defaultdict(int)
    manifest_bytes = _open_allowed_audit_bytes(
        audit_dir, "manifest.json", repo_root=repo_path, max_bytes=max_manifest_bytes
    )
    if manifest_bytes is not None:
        try:
            manifest = json.loads(manifest_bytes.decode("utf-8"))
            if isinstance(manifest, dict):
                if standard is None and manifest.get("standard") is not None:
                    standard = scrub_identifier(manifest.get("standard"), default="VIBES", max_chars=32)
                if standard_version is None and manifest.get("version") is not None:
                    standard_version = scrub_identifier(manifest.get("version"), default="unknown", max_chars=24)

                raw_entries = manifest.get("entries")
                items_iter: list[tuple[str, Any]] = []
                if isinstance(raw_entries, dict):
                    items_iter = [(str(k), v) for k, v in raw_entries.items()]
                elif isinstance(raw_entries, list):
                    for idx, item in enumerate(raw_entries):
                        if isinstance(item, dict):
                            ek = str(item.get("hash") or item.get("environment_hash") or item.get("id") or idx)
                            items_iter.append((ek, item))

                for env_hash, entry in items_iter:
                    if not isinstance(entry, dict):
                        continue
                    etype = _normalize_short_token(entry.get("type"), default="unknown")
                    manifest_entry_counts[etype] += 1
                    if etype != "environment":
                        # Strictly ignore prompt/reasoning/command/tool_result/decision payloads
                        continue
                    safe_env_key = re.sub(r"[^A-Za-z0-9_-]+", "", env_hash)[:128]
                    if not safe_env_key:
                        continue
                    environments[safe_env_key] = {
                        "tool_name": scrub_identifier(
                            entry.get("tool_name") or entry.get("tool"), default="unknown", max_chars=64
                        ),
                        "tool_version": scrub_identifier(
                            entry.get("tool_version"), default="unknown", max_chars=32
                        ),
                        "model_name": scrub_identifier(
                            entry.get("model_name") or entry.get("model"), default="unknown", max_chars=64
                        ),
                        "model_version": scrub_identifier(
                            entry.get("model_version"), default="unknown", max_chars=32
                        ),
                        "assurance_level": _normalize_short_token(
                            entry.get("assurance_level") or default_assurance, default="unknown"
                        ),
                    }
        except (UnicodeDecodeError, json.JSONDecodeError):
            warnings.append("manifest_json_parse_error")

    # 3. annotations.jsonl (structural fields ONLY; zero description/prompt_*/reasoning_*/command_*/decision_* text)
    line_annotations: list[dict[str, Any]] = []
    session_hashes: set[str] = set()
    session_envs: dict[str, set[str]] = collections.defaultdict(set)
    edges_count = 0
    edge_types: dict[str, int] = collections.defaultdict(int)
    delegations_count = 0
    delegation_statuses: dict[str, int] = collections.defaultdict(int)
    assurance_counts: dict[str, int] = collections.defaultdict(int)
    action_counts: dict[str, int] = collections.defaultdict(int)
    provenance_ref_counts = {
        "with_prompt_ref": 0,
        "with_reasoning_ref": 0,
        "with_command_ref": 0,
        "with_decision_ref": 0,
    }
    malformed_lines_skipped = 0

    ann_bytes = _open_allowed_audit_bytes(
        audit_dir, "annotations.jsonl", repo_root=repo_path, max_bytes=max_annotations_bytes
    )
    if ann_bytes is not None:
        raw_lines = ann_bytes.splitlines()
        if len(raw_lines) > max_annotation_lines:
            warnings.append(f"annotations_truncated_at_{max_annotation_lines}_lines")
            raw_lines = raw_lines[:max_annotation_lines]

        for line_no, raw_line in enumerate(raw_lines, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                malformed_lines_skipped += 1
                continue
            if not isinstance(obj, dict):
                malformed_lines_skipped += 1
                continue

            rec_type = _normalize_short_token(obj.get("type"), default="unknown")
            ts_dt = parse_timestamp_utc(obj.get("timestamp"))
            if until_dt is not None and ts_dt is not None and ts_dt > until_dt:
                continue
            pre_since = bool(since_dt is not None and ts_dt is not None and ts_dt < since_dt)
            if pre_since and rec_type != "line":
                continue

            env_hash_raw = obj.get("environment_hash")
            env_key = re.sub(r"[^A-Za-z0-9_-]+", "", str(env_hash_raw or ""))[:128]
            assurance = _normalize_short_token(
                obj.get("assurance_level") or default_assurance, default="unknown"
            )

            # Boolean presence checks ONLY for blocked families (never retain raw strings)
            has_prompt = any(
                (k == "prompt" or k.startswith("prompt_")) and bool(obj.get(k))
                for k in obj.keys()
            )
            has_reasoning = any(
                (k == "reasoning" or k.startswith("reasoning_")) and bool(obj.get(k))
                for k in obj.keys()
            )
            has_command = any(
                (k == "command" or k.startswith("command_")) and bool(obj.get(k))
                for k in obj.keys()
            )
            has_decision = any(
                (k == "decision" or k.startswith("decision_")) and bool(obj.get(k))
                for k in obj.keys()
            )

            if rec_type == "line":
                file_path = _normalize_rel_path(obj.get("file_path"))
                try:
                    ls = int(obj.get("line_start", 0))
                    le = int(obj.get("line_end", ls))
                except (TypeError, ValueError):
                    ls, le = 0, 0
                if ls < 0:
                    ls = 0
                if le < ls:
                    le = ls
                line_span = (le - ls + 1) if ls > 0 else (le if le > 0 else 0)

                raw_commit = str(obj.get("commit_hash") or "").strip().lower()
                commit_hash = raw_commit if HEX_SHA_RE.match(raw_commit) else None
                if pre_since and commit_hash is None:
                    continue
                action = _normalize_short_token(obj.get("action"), default="unknown")

                if not pre_since:
                    assurance_counts[assurance] += 1
                    action_counts[action] += 1
                    if has_prompt:
                        provenance_ref_counts["with_prompt_ref"] += 1
                    if has_reasoning:
                        provenance_ref_counts["with_reasoning_ref"] += 1
                    if has_command:
                        provenance_ref_counts["with_command_ref"] += 1
                    if has_decision:
                        provenance_ref_counts["with_decision_ref"] += 1

                line_annotations.append({
                    "file_path": file_path,
                    "line_start": ls,
                    "line_end": le,
                    "line_span": line_span,
                    "commit_hash": commit_hash,
                    "environment_hash": env_key,
                    "action": action,
                    "timestamp_utc": ts_dt.isoformat().replace("+00:00", "Z") if ts_dt else None,
                    "timestamp_ts": ts_dt.timestamp() if ts_dt else None,
                    "assurance_level": assurance,
                    "has_prompt_ref": has_prompt,
                    "has_reasoning_ref": has_reasoning,
                    "has_command_ref": has_command,
                    "has_decision_ref": has_decision,
                    "pre_since": pre_since,
                })

            elif rec_type == "session":
                sid_raw = str(obj.get("session_id") or f"line-{line_no}")
                sid_digest = hashlib.sha256(sid_raw.encode("utf-8")).hexdigest()[:16]
                session_hashes.add(sid_digest)
                if env_key:
                    session_envs[env_key].add(sid_digest)

            elif rec_type == "edge":
                edges_count += 1
                etype = _normalize_short_token(
                    obj.get("edge_type") or obj.get("relationship_type"), default="unknown"
                )
                edge_types[etype] += 1

            elif rec_type == "delegation":
                delegations_count += 1
                dstatus = _normalize_short_token(obj.get("status"), default="unknown")
                delegation_statuses[dstatus] += 1

    return {
        "present": True,
        "standard": standard or "VIBES",
        "standard_version": standard_version or "unknown",
        "default_assurance_level": default_assurance or "unknown",
        "environments": environments,
        "manifest_entry_counts": dict(sorted(manifest_entry_counts.items())),
        "line_annotations": line_annotations,
        "sessions_count": len(session_hashes),
        "session_envs": {k: len(v) for k, v in sorted(session_envs.items())},
        "edges_count": edges_count,
        "edge_types": dict(sorted(edge_types.items())),
        "delegations_count": delegations_count,
        "delegation_statuses": dict(sorted(delegation_statuses.items())),
        "assurance_counts": dict(sorted(assurance_counts.items())),
        "action_counts": dict(sorted(action_counts.items())),
        "provenance_ref_counts": provenance_ref_counts,
        "malformed_lines_skipped": malformed_lines_skipped,
        "warnings": warnings,
    }


def _git_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for k in ALLOWED_SUBPROCESS_ENV_BASE:
        if k in os.environ:
            env[k] = os.environ[k]
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ASKPASS"] = "true"
    env["LC_ALL"] = "C"
    return env


def _run_git(repo_path: pathlib.Path, args: list[str], *, timeout: int = GIT_TIMEOUT_SECONDS) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-c", "core.quotePath=false", "-C", str(repo_path), *args]
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_git_env(),
        timeout=timeout,
        check=False,
        shell=False,
    )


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


def _normalize_numstat_path(raw_path: str) -> str:
    p = raw_path.strip()
    if " => " in p:
        if "{" in p and "}" in p:
            p = _normalize_brace_rename(p)
        else:
            p = p.split(" => ", 1)[1]
    return _normalize_rel_path(p)


def _classify_file(path_str: str, churn_lines: int) -> dict[str, Any]:
    norm = _normalize_rel_path(path_str)
    lower = norm.lower()
    parts = [seg for seg in lower.split("/") if seg]
    fname = parts[-1] if parts else ""
    ext = os.path.splitext(fname)[1]

    is_lockfile = fname in LOCKFILE_NAMES
    is_vendored = any(seg in VENDORED_PATH_SEGMENTS for seg in parts[:-1])
    is_minified = any(lower.endswith(suf) for suf in MINIFIED_SUFFIXES)
    is_data_dump = (ext in DATA_DUMP_EXTENSIONS and churn_lines > DATA_DUMP_LINE_THRESHOLD)
    is_excluded = is_lockfile or is_vendored or is_minified or is_data_dump
    is_test = bool(TEST_PATH_RE.search(norm))
    is_programming = (
        not is_excluded
        and (ext in PROGRAMMING_EXTENSIONS or fname in ("dockerfile", "makefile", "cmakelists.txt"))
    )
    return {
        "is_excluded": is_excluded,
        "is_programming": is_programming,
        "is_test": is_test,
    }


def extract_git_commits(
    repo_path: pathlib.Path,
    *,
    since_dt: datetime.datetime | None = None,
    until_dt: datetime.datetime | None = None,
) -> list[dict[str, Any]]:
    """Extract per-commit git telemetry (SHA, timestamp, diff LOC, touched files, revert & AI trailer flags)."""
    head_check = _run_git(repo_path, ["rev-parse", "--verify", "HEAD"], timeout=15)
    if head_check.returncode != 0:
        return []

    fmt = "%x1e%H%x1f%P%x1f%aI%x1f%s%x1f%b%x1d"
    cmd = ["log", "--all", "HEAD", f"--format={fmt}", "--numstat"]
    if until_dt is not None:
        cmd.append(f"--before={until_dt.isoformat()}")
    res = _run_git(repo_path, cmd, timeout=GIT_TIMEOUT_SECONDS)
    if res.returncode != 0:
        return []

    commits: list[dict[str, Any]] = []
    seen_shas: set[str] = set()

    for rec in res.stdout.split("\x1e"):
        if not rec.strip() or "\x1d" not in rec:
            continue
        header_part, numstat_part = rec.split("\x1d", 1)
        fields = header_part.split("\x1f")
        if len(fields) < 5:
            continue
        sha, parents_str, author_iso, subject, body = fields[:5]
        sha = sha.strip().lower()
        if not sha or sha in seen_shas or not HEX_SHA_RE.match(sha):
            continue
        seen_shas.add(sha)

        dt = parse_timestamp_utc(author_iso)
        if not ts_in_window(dt, since_dt, until_dt):
            continue

        parents = [p for p in parents_str.strip().split() if p]
        is_merge = len(parents) > 1
        co_authors = [m.group(1).strip() for m in CO_AUTHOR_RE.finditer(body)]
        has_ai_co_author = any(AI_TRAILER_HINT_RE.search(ca) for ca in co_authors)
        is_revert = bool(REVERT_RE.search(subject.strip()))
        reverted_shas = [m.group(1).lower() for m in REVERT_COMMIT_REF_RE.finditer(body)]

        prog_ins = 0
        prog_del = 0
        code_ins = 0
        code_del = 0
        tot_ins = 0
        tot_del = 0
        files_touched = 0
        test_files_touched = 0
        prod_source_files_touched = 0
        touched_files: list[dict[str, Any]] = []

        for line in numstat_part.splitlines():
            if not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            raw_ins, raw_del, raw_path = parts[0], parts[1], "\t".join(parts[2:])
            norm_path = _normalize_numstat_path(raw_path)
            if not norm_path:
                continue
            files_touched += 1
            if raw_ins == "-" or raw_del == "-":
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
            finfo = _classify_file(norm_path, ins_n + del_n)
            if finfo["is_test"]:
                test_files_touched += 1
            if not finfo["is_excluded"]:
                code_ins += ins_n
                code_del += del_n
                if finfo["is_programming"]:
                    prog_ins += ins_n
                    prog_del += del_n
                    if not finfo["is_test"]:
                        prod_source_files_touched += 1
            touched_files.append({
                "path": norm_path,
                "ins": ins_n,
                "del": del_n,
                "is_programming": finfo["is_programming"],
                "is_test": finfo["is_test"],
                "is_excluded": finfo["is_excluded"],
            })

        commits.append({
            "sha": sha,
            "is_merge": is_merge,
            "author_iso": author_iso.strip(),
            "date": dt.strftime("%Y-%m-%d") if dt else author_iso[:10],
            "timestamp_ts": dt.timestamp() if dt else 0.0,
            "is_revert": is_revert,
            "reverted_shas": reverted_shas,
            "has_ai_co_author": has_ai_co_author,
            "prog_ins": prog_ins,
            "prog_del": prog_del,
            "code_ins": code_ins,
            "code_del": code_del,
            "tot_ins": tot_ins,
            "tot_del": tot_del,
            "files_touched": files_touched,
            "test_files_touched": test_files_touched,
            "prod_source_files_touched": prod_source_files_touched,
            "is_vertical_slice": (prod_source_files_touched > 0 and test_files_touched > 0),
            "touched_files": touched_files,
        })

    commits.sort(key=lambda c: (c["timestamp_ts"], c["sha"]))
    return commits


def _merge_line_intervals(intervals: list[tuple[int, int]]) -> int:
    """Return total unique line count across merged inclusive [start, end] intervals."""
    valid = sorted((s, e) for s, e in intervals if s > 0 and e >= s)
    if not valid:
        return 0
    merged_total = 0
    cur_s, cur_e = valid[0]
    for s, e in valid[1:]:
        if s <= cur_e + 1:
            if e > cur_e:
                cur_e = e
        else:
            merged_total += (cur_e - cur_s + 1)
            cur_s, cur_e = s, e
    merged_total += (cur_e - cur_s + 1)
    return merged_total


def _resolve_commit_sha(raw_hash: str | None, full_shas: set[str]) -> str | None:
    if not raw_hash:
        return None
    lh = raw_hash.strip().lower()
    if lh in full_shas:
        return lh
    if len(lh) >= 7:
        matches = [s for s in full_shas if s.startswith(lh)]
        if len(matches) == 1:
            return matches[0]
    return None


def _normalize_input_commit(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize a pre-extracted commit dict (from analyze_velocity.py or telemetry JSON)."""
    sha = str(raw.get("sha") or "").strip().lower()
    if not sha or not HEX_SHA_RE.match(sha):
        return None
    dt = parse_timestamp_utc(raw.get("author_iso") or raw.get("timestamp_utc") or raw.get("date"))
    date_str = str(raw.get("date") or (dt.strftime("%Y-%m-%d") if dt else ""))
    ts_val = raw.get("timestamp_ts")
    if ts_val is None:
        ts_val = dt.timestamp() if dt else 0.0

    touched_files: list[dict[str, Any]] = []
    if isinstance(raw.get("touched_files"), list):
        for tf in raw["touched_files"]:
            if isinstance(tf, dict) and tf.get("path"):
                norm_p = _normalize_rel_path(tf["path"])
                ins_n = int(tf.get("ins", 0) or 0)
                del_n = int(tf.get("del", 0) or 0)
                finfo = _classify_file(norm_p, ins_n + del_n)
                touched_files.append({
                    "path": norm_p,
                    "ins": ins_n,
                    "del": del_n,
                    "is_programming": bool(tf.get("is_programming", finfo["is_programming"])),
                    "is_test": bool(tf.get("is_test", finfo["is_test"])),
                    "is_excluded": bool(tf.get("is_excluded", finfo["is_excluded"])),
                })
    elif isinstance(raw.get("touched_paths"), list):
        for tp in raw["touched_paths"]:
            norm_p = _normalize_rel_path(tp)
            if not norm_p:
                continue
            finfo = _classify_file(norm_p, 1)
            touched_files.append({
                "path": norm_p,
                "ins": 1,
                "del": 0,
                "is_programming": finfo["is_programming"],
                "is_test": finfo["is_test"],
                "is_excluded": finfo["is_excluded"],
            })

    prog_ins = int(raw.get("prog_ins", 0) or 0)
    prog_del = int(raw.get("prog_del", 0) or 0)
    code_ins = int(raw.get("code_ins", prog_ins) or 0)
    code_del = int(raw.get("code_del", prog_del) or 0)
    test_files_touched = int(
        raw.get("test_files_touched", 1 if raw.get("touches_test") else 0) or 0
    )
    prod_files = int(raw.get("prod_source_files_touched", 0) or 0)
    if prod_files == 0 and touched_files:
        prod_files = sum(1 for tf in touched_files if tf["is_programming"] and not tf["is_test"])

    return {
        "sha": sha,
        "is_merge": bool(raw.get("is_merge", False)),
        "date": date_str,
        "timestamp_ts": float(ts_val),
        "is_revert": bool(raw.get("is_revert", False)),
        "reverted_shas": [
            str(s).strip().lower() for s in (raw.get("reverted_shas") or []) if HEX_SHA_RE.match(str(s).strip().lower())
        ],
        "has_ai_co_author": bool(raw.get("has_ai_co_author", raw.get("has_ai", False))),
        "prog_ins": prog_ins,
        "prog_del": prog_del,
        "code_ins": code_ins,
        "code_del": code_del,
        "files_touched": int(raw.get("files_touched", len(touched_files)) or 0),
        "test_files_touched": test_files_touched,
        "prod_source_files_touched": prod_files,
        "is_vertical_slice": bool(
            raw.get("is_vertical_slice", prod_files > 0 and test_files_touched > 0)
        ),
        "touched_files": touched_files,
    }


def _compute_cohort_velocity_craft(commits: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(commits)
    if n == 0:
        return {
            "commits": 0,
            "active_days": 0,
            "commits_per_active_day": 0.0,
            "median_diff_loc": 0.0,
            "mean_diff_loc": 0.0,
            "test_co_commit_count": 0,
            "test_co_commit_pct": None,
            "vertical_slice_count": 0,
            "vertical_slice_pct": None,
            "revert_count": 0,
            "revert_rate_pct": None,
        }
    active_days = len({c["date"] for c in commits if c.get("date")})
    diff_locs = [int(c["prog_ins"]) + int(c["prog_del"]) for c in commits]
    test_co = sum(1 for c in commits if int(c.get("test_files_touched", 0)) > 0)
    vert = sum(1 for c in commits if bool(c.get("is_vertical_slice", False)))
    reverts = sum(1 for c in commits if bool(c.get("is_revert", False)))
    return {
        "commits": n,
        "active_days": active_days,
        "commits_per_active_day": round(n / max(1, active_days), 2) if active_days > 0 else 0.0,
        "median_diff_loc": round(float(statistics.median(diff_locs)), 2),
        "mean_diff_loc": round(sum(diff_locs) / n, 2),
        "test_co_commit_count": test_co,
        "test_co_commit_pct": round(100.0 * test_co / n, 2),
        "vertical_slice_count": vert,
        "vertical_slice_pct": round(100.0 * vert / n, 2),
        "revert_count": reverts,
        "revert_rate_pct": round(100.0 * reverts / n, 2),
    }


def _build_rework_bucket_summary(units: list[dict[str, Any]], window_days: int) -> dict[str, Any]:
    total_units = len(units)
    if total_units == 0:
        return {
            "units_total": 0,
            "units_reworked": 0,
            "units_reverted": 0,
            "rework_rate_pct": None,
            "revert_rate_pct": None,
            "lines_total": 0,
            "lines_reworked": 0,
            "line_rework_rate_pct": None,
        }
    reworked_key = f"reworked_{window_days}d"
    reverted_key = f"reverted_{window_days}d"
    reworked_u = sum(1 for u in units if u[reworked_key])
    reverted_u = sum(1 for u in units if u[reverted_key])
    lines_total = sum(int(u["lines"]) for u in units)
    lines_reworked = sum(int(u["lines"]) for u in units if u[reworked_key])
    return {
        "units_total": total_units,
        "units_reworked": reworked_u,
        "units_reverted": reverted_u,
        "rework_rate_pct": round(100.0 * reworked_u / total_units, 2),
        "revert_rate_pct": round(100.0 * reverted_u / total_units, 2),
        "lines_total": lines_total,
        "lines_reworked": lines_reworked,
        "line_rework_rate_pct": round(100.0 * lines_reworked / lines_total, 2) if lines_total > 0 else None,
    }


def correlate_repo_vibes(
    repo_commits: list[dict[str, Any]],
    vibes_data: dict[str, Any],
    *,
    display_name: str,
    visibility: str = "private",
) -> dict[str, Any]:
    """
    Correlate one repository's git commits against its parsed `.ai-audit/` VIBES provenance.
    Returns both sanitized repo metrics and internal aggregation intermediates (never raw paths in output).
    """
    normalized = [nc for nc in (_normalize_input_commit(c) for c in repo_commits) if nc is not None]
    # Exclude pure merge commits from craft/rework distortion while retaining non-merge history
    non_merge = [c for c in normalized if not c["is_merge"]]
    commits = non_merge if non_merge else normalized
    commits.sort(key=lambda c: (c["timestamp_ts"], c["sha"]))

    full_shas = {c["sha"] for c in commits}
    sha_to_idx = {c["sha"]: idx for idx, c in enumerate(commits)}
    sha_to_commit = {c["sha"]: c for c in commits}

    vibes_present = bool(vibes_data.get("present", False))
    environments: dict[str, dict[str, str]] = vibes_data.get("environments") or {}
    raw_line_anns: list[dict[str, Any]] = vibes_data.get("line_annotations") or []

    # Map annotations -> resolved commits, intervals, and tool/model breakdown
    vibes_commit_shas: set[str] = set()
    vibes_unit_intervals: dict[tuple[str, str], list[tuple[int, int]]] = collections.defaultdict(list)
    vibes_unit_raw_spans: dict[tuple[str, str], int] = collections.defaultdict(int)
    unmatched_line_annotations = 0
    matched_line_annotations = 0
    total_line_spans = 0

    model_tool_stats: dict[tuple[str, str], dict[str, Any]] = {}

    def _mt_bucket(tool_name: str, model_name: str) -> dict[str, Any]:
        key = (tool_name, model_name)
        if key not in model_tool_stats:
            model_tool_stats[key] = {
                "tool_name": tool_name,
                "model_name": model_name,
                "sessions": 0,
                "annotation_events": 0,
                "attested_commits_set": set(),
                "attested_line_spans": 0,
                "intervals_by_key": collections.defaultdict(list),
                "assurance_levels": collections.defaultdict(int),
                "actions": collections.defaultdict(int),
            }
        return model_tool_stats[key]

    # Seed session counts per tool/model
    for env_key, sess_cnt in (vibes_data.get("session_envs") or {}).items():
        env_info = environments.get(env_key) or {}
        b = _mt_bucket(
            env_info.get("tool_name", "unknown"),
            env_info.get("model_name", "unknown"),
        )
        b["sessions"] += int(sess_cnt)

    all_intervals_by_unit: dict[tuple[str, str], list[tuple[int, int]]] = collections.defaultdict(list)

    included_line_anns = 0
    for ann in raw_line_anns:
        resolved_sha = _resolve_commit_sha(ann.get("commit_hash"), full_shas)
        if ann.get("pre_since") and resolved_sha is None:
            continue
        included_line_anns += 1
        env_key = str(ann.get("environment_hash") or "")
        env_info = environments.get(env_key) or {}
        tool_name = env_info.get("tool_name", "unknown")
        model_name = env_info.get("model_name", "unknown")
        span = max(0, int(ann.get("line_span", 0) or 0))
        ls = int(ann.get("line_start", 0) or 0)
        le = int(ann.get("line_end", ls) or ls)
        fpath = _normalize_rel_path(ann.get("file_path"))
        action = str(ann.get("action") or "unknown")
        assurance = str(ann.get("assurance_level") or "unknown")

        total_line_spans += span
        b = _mt_bucket(tool_name, model_name)
        b["annotation_events"] += 1
        b["attested_line_spans"] += span
        b["assurance_levels"][assurance] += 1
        b["actions"][action] += 1

        unit_key_for_dedup = (resolved_sha or str(ann.get("commit_hash") or "uncommitted"), fpath)
        if ls > 0 and le >= ls:
            all_intervals_by_unit[unit_key_for_dedup].append((ls, le))
            b["intervals_by_key"][unit_key_for_dedup].append((ls, le))

        if resolved_sha is not None:
            matched_line_annotations += 1
            vibes_commit_shas.add(resolved_sha)
            b["attested_commits_set"].add(resolved_sha)
            if fpath:
                vibes_unit_raw_spans[(resolved_sha, fpath)] += span
                if ls > 0 and le >= ls:
                    vibes_unit_intervals[(resolved_sha, fpath)].append((ls, le))
        else:
            unmatched_line_annotations += 1

    unique_attested_lines = sum(_merge_line_intervals(ivs) for ivs in all_intervals_by_unit.values())

    # Partition commits
    vibes_commits: list[dict[str, Any]] = []
    trailer_only_commits: list[dict[str, Any]] = []
    human_only_commits: list[dict[str, Any]] = []
    vibes_and_trailer_overlap = 0
    trailer_co_authored_total = 0

    for c in commits:
        is_vibes = c["sha"] in vibes_commit_shas
        has_trailer = bool(c["has_ai_co_author"])
        if has_trailer:
            trailer_co_authored_total += 1
        if is_vibes:
            vibes_commits.append(c)
            if has_trailer:
                vibes_and_trailer_overlap += 1
        elif has_trailer:
            trailer_only_commits.append(c)
        else:
            human_only_commits.append(c)

    # Index file touches across chronological commits for O(M) rework lookup
    file_touch_events: dict[str, list[tuple[int, float, bool]]] = collections.defaultdict(list)
    revert_target_events: dict[str, list[tuple[int, float]]] = collections.defaultdict(list)

    for idx, c in enumerate(commits):
        ts = float(c["timestamp_ts"])
        is_rev = bool(c["is_revert"])
        for tf in c["touched_files"]:
            p = tf["path"]
            if p:
                file_touch_events[p].append((idx, ts, is_rev))
        if is_rev:
            for rsha in c.get("reverted_shas") or []:
                resolved_r = _resolve_commit_sha(rsha, full_shas)
                if resolved_r:
                    revert_target_events[resolved_r].append((idx, ts))

    def _evaluate_unit_rework(commit_sha: str, file_path: str, lines_weight: int) -> dict[str, Any]:
        c_idx = sha_to_idx[commit_sha]
        c_ts = float(sha_to_commit[commit_sha]["timestamp_ts"])
        unit: dict[str, Any] = {"lines": max(1, int(lines_weight))}
        for w in REWORK_WINDOWS_DAYS:
            unit[f"reworked_{w}d"] = False
            unit[f"reverted_{w}d"] = False

        max_horizon_sec = max(REWORK_WINDOWS_DAYS) * 86400.0
        # Check subsequent commits touching the same file
        for nxt_idx, nxt_ts, nxt_is_rev in file_touch_events.get(file_path, []):
            if nxt_idx <= c_idx:
                continue
            delta_sec = nxt_ts - c_ts
            if delta_sec < 0:
                continue
            if delta_sec > max_horizon_sec:
                break
            for w in REWORK_WINDOWS_DAYS:
                if delta_sec <= w * 86400.0:
                    unit[f"reworked_{w}d"] = True
                    if nxt_is_rev:
                        unit[f"reverted_{w}d"] = True

        # Check explicit revert commits referencing this commit SHA
        for nxt_idx, nxt_ts in revert_target_events.get(commit_sha, []):
            if nxt_idx <= c_idx:
                continue
            delta_sec = nxt_ts - c_ts
            if delta_sec < 0:
                continue
            for w in REWORK_WINDOWS_DAYS:
                if delta_sec <= w * 86400.0:
                    unit[f"reworked_{w}d"] = True
                    unit[f"reverted_{w}d"] = True
        return unit

    # Build VIBES cohort rework units
    vibes_rework_units: list[dict[str, Any]] = []
    vibes_unit_keys_seen: set[tuple[str, str]] = set()
    for (csha, fpath), raw_span in sorted(vibes_unit_raw_spans.items()):
        if csha not in sha_to_idx or not fpath:
            continue
        vibes_unit_keys_seen.add((csha, fpath))
        merged_lines = _merge_line_intervals(vibes_unit_intervals.get((csha, fpath), []))
        weight = merged_lines if merged_lines > 0 else max(1, raw_span)
        vibes_rework_units.append(_evaluate_unit_rework(csha, fpath, weight))

    # Build Human-only cohort rework units (non-excluded files in human-only commits)
    human_rework_units: list[dict[str, Any]] = []
    for c in human_only_commits:
        csha = c["sha"]
        for tf in c["touched_files"]:
            if tf.get("is_excluded"):
                continue
            fpath = tf["path"]
            if not fpath:
                continue
            weight = max(1, int(tf.get("ins", 0)) + int(tf.get("del", 0)))
            human_rework_units.append(_evaluate_unit_rework(csha, fpath, weight))

    # Summarize rework windows
    rework_summary: dict[str, Any] = {}
    for w in REWORK_WINDOWS_DAYS:
        vb = _build_rework_bucket_summary(vibes_rework_units, w)
        hb = _build_rework_bucket_summary(human_rework_units, w)
        v_rate = vb["rework_rate_pct"]
        h_rate = hb["rework_rate_pct"]
        delta = round(v_rate - h_rate, 2) if (v_rate is not None and h_rate is not None) else None
        ratio = round(v_rate / h_rate, 3) if (v_rate is not None and h_rate is not None and h_rate > 0) else None
        rework_summary[f"{w}d"] = {
            "vibes_attested": vb,
            "human_only": hb,
            "delta_rework_pct": delta,
            "rework_ratio": ratio,
        }

    # Commit & LOC split
    total_commits = len(commits)
    v_cnt = len(vibes_commits)
    t_only_cnt = len(trailer_only_commits)
    h_cnt = len(human_only_commits)

    v_prog_ins = sum(c["prog_ins"] for c in vibes_commits)
    v_prog_del = sum(c["prog_del"] for c in vibes_commits)
    t_prog_ins = sum(c["prog_ins"] for c in trailer_only_commits)
    t_prog_del = sum(c["prog_del"] for c in trailer_only_commits)
    h_prog_ins = sum(c["prog_ins"] for c in human_only_commits)
    h_prog_del = sum(c["prog_del"] for c in human_only_commits)
    tot_prog_ins = v_prog_ins + t_prog_ins + h_prog_ins
    tot_prog_del = v_prog_del + t_prog_del + h_prog_del

    split_summary = {
        "total_commits": total_commits,
        "vibes_attested_commits": v_cnt,
        "vibes_attested_commit_pct": round(100.0 * v_cnt / total_commits, 2) if total_commits > 0 else 0.0,
        "trailer_co_authored_commits": trailer_co_authored_total,
        "trailer_co_authored_commit_pct": round(100.0 * trailer_co_authored_total / total_commits, 2) if total_commits > 0 else 0.0,
        "trailer_only_commits": t_only_cnt,
        "vibes_and_trailer_overlap_commits": vibes_and_trailer_overlap,
        "human_only_commits": h_cnt,
        "human_only_commit_pct": round(100.0 * h_cnt / total_commits, 2) if total_commits > 0 else 0.0,
        "vibes_annotation_events": included_line_anns,
        "vibes_matched_line_annotations": matched_line_annotations,
        "vibes_unmatched_line_annotations": unmatched_line_annotations,
        "vibes_attested_line_spans": total_line_spans,
        "vibes_attested_unique_lines": unique_attested_lines,
        "vibes_attested_commit_prog_ins": v_prog_ins,
        "vibes_attested_commit_prog_del": v_prog_del,
        "trailer_only_commit_prog_ins": t_prog_ins,
        "trailer_only_commit_prog_del": t_prog_del,
        "human_only_commit_prog_ins": h_prog_ins,
        "human_only_commit_prog_del": h_prog_del,
        "total_prog_ins": tot_prog_ins,
        "total_prog_del": tot_prog_del,
        "vibes_attested_loc_pct": round(100.0 * v_prog_ins / tot_prog_ins, 2) if tot_prog_ins > 0 else 0.0,
        "vibes_span_to_prog_ins_ratio": round(unique_attested_lines / tot_prog_ins, 4) if tot_prog_ins > 0 else None,
    }

    vc_vibes = _compute_cohort_velocity_craft(vibes_commits)
    vc_human = _compute_cohort_velocity_craft(human_only_commits)
    vc_trailer = _compute_cohort_velocity_craft(trailer_only_commits)

    v_vs_h = {
        "commits_per_active_day_ratio": (
            round(vc_vibes["commits_per_active_day"] / vc_human["commits_per_active_day"], 3)
            if vc_human["commits_per_active_day"] > 0 and vc_vibes["commits"] > 0
            else None
        ),
        "median_diff_loc_delta": (
            round(vc_vibes["median_diff_loc"] - vc_human["median_diff_loc"], 2)
            if vc_vibes["commits"] > 0 and vc_human["commits"] > 0
            else None
        ),
        "test_co_commit_pct_delta": (
            round(vc_vibes["test_co_commit_pct"] - vc_human["test_co_commit_pct"], 2)
            if vc_vibes["test_co_commit_pct"] is not None and vc_human["test_co_commit_pct"] is not None
            else None
        ),
    }

    mt_list: list[dict[str, Any]] = []
    for (_tname, _mname), b in model_tool_stats.items():
        u_lines = sum(_merge_line_intervals(ivs) for ivs in b["intervals_by_key"].values())
        mt_list.append({
            "tool_name": b["tool_name"],
            "model_name": b["model_name"],
            "sessions": b["sessions"],
            "annotation_events": b["annotation_events"],
            "attested_commits": len(b["attested_commits_set"]),
            "attested_line_spans": b["attested_line_spans"],
            "attested_unique_lines": u_lines,
            "assurance_levels": dict(sorted(b["assurance_levels"].items())),
            "actions": dict(sorted(b["actions"].items())),
        })
    mt_list.sort(key=lambda r: (-r["attested_commits"], -r["attested_line_spans"], r["tool_name"], r["model_name"]))

    status = "correlated" if (vibes_present and (included_line_anns > 0 or vibes_data.get("sessions_count", 0) > 0)) else (
        "present_empty" if vibes_present else "not_present"
    )

    repo_report = {
        "display_name": display_name,
        "visibility": visibility,
        "status": status,
        "vibes_present": vibes_present,
        "standard": vibes_data.get("standard"),
        "standard_version": vibes_data.get("standard_version"),
        "default_assurance_level": vibes_data.get("default_assurance_level"),
        "provenance_counts": {
            "sessions": int(vibes_data.get("sessions_count", 0)),
            "edges": int(vibes_data.get("edges_count", 0)),
            "delegations": int(vibes_data.get("delegations_count", 0)),
            "manifest_entries": vibes_data.get("manifest_entry_counts") or {},
            "assurance_levels": vibes_data.get("assurance_counts") or {},
            "actions": vibes_data.get("action_counts") or {},
            "provenance_refs": vibes_data.get("provenance_ref_counts") or {},
            "malformed_lines_skipped": int(vibes_data.get("malformed_lines_skipped", 0)),
        },
        "ai_vs_human_split": split_summary,
        "rework_churn": rework_summary,
        "velocity_and_craft": {
            "vibes_attested": vc_vibes,
            "human_only": vc_human,
            "trailer_only": vc_trailer,
            "vibes_vs_human": v_vs_h,
        },
        "model_tool_breakdown": mt_list,
        "warnings": list(vibes_data.get("warnings") or []),
    }

    return {
        "repo_report": repo_report,
        "_internal": {
            "vibes_commits": vibes_commits,
            "trailer_only_commits": trailer_only_commits,
            "human_only_commits": human_only_commits,
            "vibes_rework_units": vibes_rework_units,
            "human_rework_units": human_rework_units,
            "model_tool_stats": model_tool_stats,
        },
    }


def _detect_repo_visibility(repo_path: pathlib.Path) -> str:
    """Fail-closed visibility check: public ONLY with verified public host + LICENSE, else private."""
    res = _run_git(repo_path, ["remote", "get-url", "origin"], timeout=10)
    if res.returncode != 0 or not res.stdout.strip():
        return "private"
    url = res.stdout.strip().lower()
    has_public_host = any(h in url for h in ("github.com", "gitlab.com", "codeberg.org"))
    if not has_public_host:
        return "private"
    for lic in ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING"):
        p = repo_path / lic
        if p.exists() and not p.is_symlink():
            return "public"
    return "private"


def _git_common_key(repo_path: pathlib.Path) -> str:
    res = _run_git(repo_path, ["rev-parse", "--git-common-dir"], timeout=10)
    if res.returncode == 0 and res.stdout.strip():
        raw = res.stdout.strip()
        p = pathlib.Path(raw)
        if not p.is_absolute():
            p = (repo_path / p).resolve()
        else:
            p = p.resolve()
        return str(p)
    return str(repo_path.resolve())


def discover_git_repos(
    roots: list[pathlib.Path],
    *,
    exclude_names: set[str] | None = None,
    max_depth: int = MAX_SCAN_DEPTH,
    max_dirs: int = MAX_SCAN_DIRS,
    max_repos: int = MAX_DISCOVERED_REPOS,
    deadline_seconds: float = SCAN_DEADLINE_SECONDS,
) -> list[dict[str, Any]]:
    """Discover git repos across 1..N roots (up to depth 4) with symlink refusal, inode cycle guard, and bounds."""
    excludes = {e.strip().lower() for e in (exclude_names or set()) if e.strip()}
    discovered: list[dict[str, Any]] = []
    seen_common_keys: set[str] = set()
    seen_dir_inodes: set[tuple[int, int]] = set()
    dirs_visited = 0
    deadline = time.monotonic() + max(1.0, float(deadline_seconds))
    limit_hit = False

    def _is_excluded_name(name: str) -> bool:
        return name.lower() in excludes

    def _register_repo(repo_dir: pathlib.Path, root_idx: int) -> None:
        nonlocal limit_hit
        if repo_dir.is_symlink():
            raise SymlinkRefusalError(f"Refused symlink repository directory: {repo_dir.name}")
        if len(discovered) >= max_repos:
            limit_hit = True
            return
        real_name = repo_dir.resolve().name or repo_dir.name
        if _is_excluded_name(real_name):
            return
        ckey = _git_common_key(repo_dir)
        if ckey in seen_common_keys:
            return
        seen_common_keys.add(ckey)
        discovered.append({
            "path": repo_dir,
            "real_name": real_name,
            "canonical_key": ckey,
            "root_index": root_idx,
            "visibility": _detect_repo_visibility(repo_dir),
        })

    for root_idx, root in enumerate(roots):
        if limit_hit:
            break
        if root.is_symlink():
            raise SymlinkRefusalError(f"Refused symlink root directory: {root.name}")
        if not root.exists() or not root.is_dir():
            raise VibesCorrelateError(f"Root path does not exist or is not a directory: {root.name}")

        # Direct single-repo check
        git_marker = root / ".git"
        if git_marker.exists() or git_marker.is_symlink():
            if git_marker.is_symlink():
                raise SymlinkRefusalError("Refused symlink .git entry")
            _register_repo(root, root_idx)
            continue

        # Breadth-first bounded directory walk (never follows symlinks; tracks (dev, ino) cycles)
        queue: collections.deque[tuple[pathlib.Path, int]] = collections.deque([(root, 0)])
        while queue and not limit_hit:
            cur, depth = queue.popleft()
            dirs_visited += 1
            if dirs_visited > max_dirs or time.monotonic() > deadline:
                limit_hit = True
                break
            try:
                cur_st = os.lstat(cur)
                if cur_st.st_ino != 0:
                    inode_key = (cur_st.st_dev, cur_st.st_ino)
                    if inode_key in seen_dir_inodes:
                        continue
                    seen_dir_inodes.add(inode_key)
            except OSError:
                continue
            if depth >= max_depth:
                continue
            try:
                entries = sorted(cur.iterdir(), key=lambda p: p.name)
            except OSError:
                continue
            for child in entries:
                if limit_hit:
                    break
                if child.is_symlink():
                    continue
                if not child.is_dir():
                    continue
                cname = child.name
                if cname in SKIP_DIRS or cname.startswith(".") or _is_excluded_name(cname):
                    continue
                gm = child / ".git"
                if gm.exists() and not gm.is_symlink():
                    _register_repo(child, root_idx)
                else:
                    queue.append((child, depth + 1))

    discovered.sort(key=lambda r: (r["root_index"], r["real_name"].lower(), r["canonical_key"]))
    return discovered


def _load_manifest_display_map(manifest_path: pathlib.Path | None) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    if manifest_path is None:
        return {}, {}
    mdata = read_json_safe(manifest_path, max_bytes=MAX_MANIFEST_INPUT_BYTES)
    if not isinstance(mdata, dict):
        raise VibesCorrelateError("Manifest JSON must be an object")
    by_name: dict[str, dict[str, Any]] = {}
    for entry in (mdata.get("repos") or []):
        if not isinstance(entry, dict):
            continue
        cname = str(entry.get("canonical_repo") or "").strip()
        if cname:
            by_name[cname.lower()] = {
                "display_name": str(entry.get("display_name") or cname),
                "visibility": str(entry.get("visibility") or "private"),
            }
    meta = {
        "privacy_mode": mdata.get("privacy_mode"),
        "window_config": mdata.get("window_config") or {},
    }
    return by_name, meta


def _load_telemetry_context(telemetry_path: pathlib.Path | None) -> dict[str, Any]:
    if telemetry_path is None:
        return {}
    tdata = read_json_safe(telemetry_path, max_bytes=MAX_TELEMETRY_BYTES)
    if not isinstance(tdata, dict):
        raise VibesCorrelateError("Telemetry JSON must be an object")
    l3 = (tdata.get("layers") or {}).get("layer_3_solo_and_agent_deduped") or {}
    win_cfg = tdata.get("window_config") or {}
    verif = tdata.get("verification") or {}
    return {
        "window_config": win_cfg,
        "layer_3_total_commits": int(l3.get("commits", 0) or 0),
        "layer_3_ai_co_authored_commits": int(l3.get("ai_co_authored_commits", 0) or 0),
        "layer_3_prog_ins": int(l3.get("programming_code_insertions", 0) or 0),
        "telemetry_sha256": verif.get("telemetry_sha256"),
        "privacy_mode": tdata.get("meta", {}).get("privacy_mode") if isinstance(tdata.get("meta"), dict) else None,
        "commits": tdata.get("commits") if isinstance(tdata.get("commits"), list) else None,
    }


def assert_zero_vibes_leaks(
    payload: dict[str, Any],
    *,
    private_real_names: set[str],
    supplied_roots: list[str],
    privacy_mode: str,
    forbidden_substrings: list[str] | None = None,
) -> list[str]:
    """Fail-closed privacy & secret leak audit over the serialized correlation payload."""
    leaks: list[str] = []
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    blob_lower = blob.lower()

    # 1. Home path check (always blocked in auto/strict/internal)
    home_str = str(pathlib.Path.home())
    if privacy_mode in ("auto", "strict", "internal") and len(home_str) > 3:
        if home_str in blob:
            leaks.append("home_path_leak")

    # 2. Supplied root path check (always blocked in auto/strict/internal)
    if privacy_mode in ("auto", "strict", "internal"):
        for rpath in supplied_roots:
            if rpath and len(rpath) > 3 and rpath in blob:
                leaks.append("supplied_root_path_leak")
                break

    # 3. Secret patterns (ALWAYS blocked across all modes)
    for label, pat in SECRET_PATTERNS:
        if pat.search(blob):
            leaks.append(f"secret_pattern_leak:{label}")

    # 4. ANSI / BiDi / Wire tag check (ALWAYS blocked)
    if ANSI_ESCAPE_RE.search(blob):
        leaks.append("ansi_escape_leak")
    if BIDI_AND_INVISIBLE_RE.search(blob):
        leaks.append("bidi_control_leak")
    if WIRE_TAG_RE.search(blob):
        leaks.append("wire_tag_leak")

    # 5. Strict/Auto checks: emails, URLs, private real repo names
    if privacy_mode in ("auto", "strict"):
        if EMAIL_RE.search(blob):
            leaks.append("email_leak_in_strict_mode")
        if URL_RE.search(blob):
            leaks.append("url_leak_in_strict_mode")
        for pname in sorted(private_real_names):
            pl = pname.strip().lower()
            if len(pl) >= 4 and pl not in SCHEMA_AND_TOOL_VOCAB:
                if re.search(rf"(?<![a-z0-9]){re.escape(pl)}(?![a-z0-9])", blob_lower):
                    leaks.append(f"private_repo_name_leak:{len(pl)}chars")
                    break

    # 6. Optional explicit forbidden substrings (used in self-tests)
    for sub in forbidden_substrings or []:
        if sub and sub in blob:
            leaks.append("forbidden_substring_leak")
            break

    return leaks


def aggregate_repo_correlations(
    repo_results: list[dict[str, Any]],
    *,
    privacy_mode: str,
    window_meta: dict[str, Any],
    telemetry_ref: dict[str, Any] | None = None,
    private_real_names: set[str] | None = None,
    supplied_roots: list[str] | None = None,
) -> dict[str, Any]:
    """Aggregate per-repo VIBES correlation results into a portfolio payload with SHA-256 verification."""
    norm_privacy = normalize_privacy_mode(privacy_mode)
    public_share_safe = norm_privacy in ("auto", "strict")

    repos_out: list[dict[str, Any]] = []
    # Deduplicate commits across repos by exact SHA for portfolio velocity/split rollups
    dedup_vibes_commits: dict[str, dict[str, Any]] = {}
    dedup_trailer_only_commits: dict[str, dict[str, Any]] = {}
    dedup_human_only_commits: dict[str, dict[str, Any]] = {}

    all_vibes_rework_units: list[dict[str, Any]] = []
    all_human_rework_units: list[dict[str, Any]] = []

    portfolio_mt: dict[tuple[str, str], dict[str, Any]] = {}

    repos_with_vibes = 0
    repos_correlated = 0
    total_sessions = 0
    total_edges = 0
    total_delegations = 0
    total_annotation_events = 0
    total_matched_anns = 0
    total_unmatched_anns = 0
    total_line_spans = 0
    total_unique_lines = 0
    total_vibes_trailer_overlap = 0
    total_trailer_co_authored = 0
    agg_manifest_entries: dict[str, int] = collections.defaultdict(int)
    agg_assurance: dict[str, int] = collections.defaultdict(int)
    agg_actions: dict[str, int] = collections.defaultdict(int)
    agg_refs = {
        "with_prompt_ref": 0,
        "with_reasoning_ref": 0,
        "with_command_ref": 0,
        "with_decision_ref": 0,
    }
    warnings: list[str] = []

    for item in repo_results:
        rr = item["repo_report"]
        internal = item["_internal"]
        repos_out.append(rr)

        if rr["vibes_present"]:
            repos_with_vibes += 1
        if rr["status"] == "correlated":
            repos_correlated += 1

        pc = rr["provenance_counts"]
        total_sessions += int(pc["sessions"])
        total_edges += int(pc["edges"])
        total_delegations += int(pc["delegations"])
        for k, v in (pc.get("manifest_entries") or {}).items():
            agg_manifest_entries[k] += int(v)
        for k, v in (pc.get("assurance_levels") or {}).items():
            agg_assurance[k] += int(v)
        for k, v in (pc.get("actions") or {}).items():
            agg_actions[k] += int(v)
        for k in agg_refs:
            agg_refs[k] += int((pc.get("provenance_refs") or {}).get(k, 0))

        sp = rr["ai_vs_human_split"]
        total_annotation_events += int(sp["vibes_annotation_events"])
        total_matched_anns += int(sp["vibes_matched_line_annotations"])
        total_unmatched_anns += int(sp["vibes_unmatched_line_annotations"])
        total_line_spans += int(sp["vibes_attested_line_spans"])
        total_unique_lines += int(sp["vibes_attested_unique_lines"])

        for c in internal["vibes_commits"]:
            dedup_vibes_commits[c["sha"]] = c
        for c in internal["trailer_only_commits"]:
            if c["sha"] not in dedup_vibes_commits:
                dedup_trailer_only_commits[c["sha"]] = c
        for c in internal["human_only_commits"]:
            if c["sha"] not in dedup_vibes_commits and c["sha"] not in dedup_trailer_only_commits:
                dedup_human_only_commits[c["sha"]] = c

        all_vibes_rework_units.extend(internal["vibes_rework_units"])
        all_human_rework_units.extend(internal["human_rework_units"])

        for key, b in (internal.get("model_tool_stats") or {}).items():
            if key not in portfolio_mt:
                portfolio_mt[key] = {
                    "tool_name": b["tool_name"],
                    "model_name": b["model_name"],
                    "sessions": 0,
                    "annotation_events": 0,
                    "attested_commits_set": set(),
                    "attested_line_spans": 0,
                    "attested_unique_lines": 0,
                    "assurance_levels": collections.defaultdict(int),
                    "actions": collections.defaultdict(int),
                }
            dst = portfolio_mt[key]
            dst["sessions"] += int(b["sessions"])
            dst["annotation_events"] += int(b["annotation_events"])
            dst["attested_commits_set"].update(b["attested_commits_set"])
            dst["attested_line_spans"] += int(b["attested_line_spans"])
            dst["attested_unique_lines"] += sum(
                _merge_line_intervals(ivs) for ivs in b["intervals_by_key"].values()
            )
            for ak, av in b["assurance_levels"].items():
                dst["assurance_levels"][ak] += int(av)
            for ak, av in b["actions"].items():
                dst["actions"][ak] += int(av)

        for w in rr.get("warnings") or []:
            warnings.append(f"{rr['display_name']}:{w}")

    # Reconcile cross-repo dedup sets (VIBES takes precedence over trailer_only and human_only)
    for sha in list(dedup_trailer_only_commits.keys()):
        if sha in dedup_vibes_commits:
            dedup_trailer_only_commits.pop(sha, None)
    for sha in list(dedup_human_only_commits.keys()):
        if sha in dedup_vibes_commits or sha in dedup_trailer_only_commits:
            dedup_human_only_commits.pop(sha, None)

    v_list = list(dedup_vibes_commits.values())
    t_list = list(dedup_trailer_only_commits.values())
    h_list = list(dedup_human_only_commits.values())

    total_vibes_trailer_overlap = sum(1 for c in v_list if c.get("has_ai_co_author"))
    total_trailer_co_authored = total_vibes_trailer_overlap + len(t_list)

    total_commits = len(v_list) + len(t_list) + len(h_list)
    v_prog_ins = sum(c["prog_ins"] for c in v_list)
    v_prog_del = sum(c["prog_del"] for c in v_list)
    t_prog_ins = sum(c["prog_ins"] for c in t_list)
    t_prog_del = sum(c["prog_del"] for c in t_list)
    h_prog_ins = sum(c["prog_ins"] for c in h_list)
    h_prog_del = sum(c["prog_del"] for c in h_list)
    tot_prog_ins = v_prog_ins + t_prog_ins + h_prog_ins
    tot_prog_del = v_prog_del + t_prog_del + h_prog_del

    portfolio_split = {
        "total_commits": total_commits,
        "vibes_attested_commits": len(v_list),
        "vibes_attested_commit_pct": round(100.0 * len(v_list) / total_commits, 2) if total_commits > 0 else 0.0,
        "trailer_co_authored_commits": total_trailer_co_authored,
        "trailer_co_authored_commit_pct": round(100.0 * total_trailer_co_authored / total_commits, 2) if total_commits > 0 else 0.0,
        "trailer_only_commits": len(t_list),
        "vibes_and_trailer_overlap_commits": total_vibes_trailer_overlap,
        "human_only_commits": len(h_list),
        "human_only_commit_pct": round(100.0 * len(h_list) / total_commits, 2) if total_commits > 0 else 0.0,
        "vibes_annotation_events": total_annotation_events,
        "vibes_matched_line_annotations": total_matched_anns,
        "vibes_unmatched_line_annotations": total_unmatched_anns,
        "vibes_attested_line_spans": total_line_spans,
        "vibes_attested_unique_lines": total_unique_lines,
        "vibes_attested_commit_prog_ins": v_prog_ins,
        "vibes_attested_commit_prog_del": v_prog_del,
        "trailer_only_commit_prog_ins": t_prog_ins,
        "trailer_only_commit_prog_del": t_prog_del,
        "human_only_commit_prog_ins": h_prog_ins,
        "human_only_commit_prog_del": h_prog_del,
        "total_prog_ins": tot_prog_ins,
        "total_prog_del": tot_prog_del,
        "vibes_attested_loc_pct": round(100.0 * v_prog_ins / tot_prog_ins, 2) if tot_prog_ins > 0 else 0.0,
        "vibes_span_to_prog_ins_ratio": round(total_unique_lines / tot_prog_ins, 4) if tot_prog_ins > 0 else None,
    }

    if telemetry_ref and telemetry_ref.get("layer_3_total_commits", 0) > 0:
        portfolio_split["telemetry_layer_3_reference"] = {
            "total_commits": telemetry_ref["layer_3_total_commits"],
            "trailer_co_authored_commits": telemetry_ref["layer_3_ai_co_authored_commits"],
            "programming_code_insertions": telemetry_ref["layer_3_prog_ins"],
        }

    portfolio_rework: dict[str, Any] = {}
    for w in REWORK_WINDOWS_DAYS:
        vb = _build_rework_bucket_summary(all_vibes_rework_units, w)
        hb = _build_rework_bucket_summary(all_human_rework_units, w)
        v_rate = vb["rework_rate_pct"]
        h_rate = hb["rework_rate_pct"]
        delta = round(v_rate - h_rate, 2) if (v_rate is not None and h_rate is not None) else None
        ratio = round(v_rate / h_rate, 3) if (v_rate is not None and h_rate is not None and h_rate > 0) else None
        portfolio_rework[f"{w}d"] = {
            "vibes_attested": vb,
            "human_only": hb,
            "delta_rework_pct": delta,
            "rework_ratio": ratio,
        }

    vc_vibes = _compute_cohort_velocity_craft(v_list)
    vc_human = _compute_cohort_velocity_craft(h_list)
    vc_trailer = _compute_cohort_velocity_craft(t_list)
    vc_delta = {
        "commits_per_active_day_ratio": (
            round(vc_vibes["commits_per_active_day"] / vc_human["commits_per_active_day"], 3)
            if vc_human["commits_per_active_day"] > 0 and vc_vibes["commits"] > 0
            else None
        ),
        "median_diff_loc_delta": (
            round(vc_vibes["median_diff_loc"] - vc_human["median_diff_loc"], 2)
            if vc_vibes["commits"] > 0 and vc_human["commits"] > 0
            else None
        ),
        "test_co_commit_pct_delta": (
            round(vc_vibes["test_co_commit_pct"] - vc_human["test_co_commit_pct"], 2)
            if vc_vibes["test_co_commit_pct"] is not None and vc_human["test_co_commit_pct"] is not None
            else None
        ),
    }

    mt_out: list[dict[str, Any]] = []
    for (_tn, _mn), b in portfolio_mt.items():
        mt_out.append({
            "tool_name": b["tool_name"],
            "model_name": b["model_name"],
            "sessions": b["sessions"],
            "annotation_events": b["annotation_events"],
            "attested_commits": len(b["attested_commits_set"]),
            "attested_line_spans": b["attested_line_spans"],
            "attested_unique_lines": b["attested_unique_lines"],
            "assurance_levels": dict(sorted(b["assurance_levels"].items())),
            "actions": dict(sorted(b["actions"].items())),
        })
    mt_out.sort(key=lambda r: (-r["attested_commits"], -r["attested_line_spans"], r["tool_name"], r["model_name"]))

    if repos_correlated > 0:
        overall_status = "correlated"
    elif repos_with_vibes > 0:
        overall_status = "present_empty"
    else:
        overall_status = "not_present"

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "engine": ENGINE_NAME,
        "status": overall_status,
        "privacy_mode": norm_privacy,
        "public_share_safe": public_share_safe,
        "window": window_meta,
        "privacy_guarantees": {
            "blobs_directory_blocked": True,
            "sensitive_raw_fields_stripped": True,
            "file_paths_omitted": True,
            "commit_hashes_omitted": True,
        },
        "portfolio": {
            "repos_scanned": len(repos_out),
            "repos_with_vibes": repos_with_vibes,
            "repos_correlated": repos_correlated,
            "provenance_counts": {
                "sessions": total_sessions,
                "edges": total_edges,
                "delegations": total_delegations,
                "manifest_entries": dict(sorted(agg_manifest_entries.items())),
                "assurance_levels": dict(sorted(agg_assurance.items())),
                "actions": dict(sorted(agg_actions.items())),
                "provenance_refs": agg_refs,
            },
            "ai_vs_human_split": portfolio_split,
            "rework_churn": portfolio_rework,
            "velocity_and_craft": {
                "vibes_attested": vc_vibes,
                "human_only": vc_human,
                "trailer_only": vc_trailer,
                "vibes_vs_human": vc_delta,
            },
            "model_tool_breakdown": mt_out,
        },
        "repos": repos_out,
        "warnings": sorted(set(warnings)),
    }

    leaks = assert_zero_vibes_leaks(
        payload,
        private_real_names=private_real_names or set(),
        supplied_roots=supplied_roots or [],
        privacy_mode=norm_privacy,
    )
    if leaks:
        raise PrivacyGateError(f"Privacy-Closed Gate BLOCKED VIBES correlation output: {leaks}")

    vibes_sha = canonical_sha256(payload)
    payload["verification"] = {
        "vibes_sha256": vibes_sha,
        "privacy_leak_check": "PASS",
        "leaks_found": 0,
        "public_share_safe": public_share_safe,
    }
    return payload


def correlate_workspace(
    roots: list[pathlib.Path],
    *,
    telemetry_path: pathlib.Path | None = None,
    manifest_path: pathlib.Path | None = None,
    since: str | None = None,
    until: str | None = None,
    exclude_names: set[str] | None = None,
    privacy_mode: str = "auto",
) -> dict[str, Any]:
    """Discover repos across 1..N roots, parse `.ai-audit/`, and correlate against git telemetry."""
    norm_privacy = normalize_privacy_mode(privacy_mode)
    manifest_map, manifest_meta = _load_manifest_display_map(manifest_path)
    telemetry_ctx = _load_telemetry_context(telemetry_path)

    eff_since = since or (telemetry_ctx.get("window_config") or {}).get("since") or (manifest_meta.get("window_config") or {}).get("since")
    eff_until = until or (telemetry_ctx.get("window_config") or {}).get("until") or (manifest_meta.get("window_config") or {}).get("until")
    since_dt = parse_window_bound(eff_since, end_of_day=False) if eff_since else None
    until_dt = parse_window_bound(eff_until, end_of_day=True) if eff_until else None

    repos = discover_git_repos(roots, exclude_names=exclude_names)
    supplied_roots_str = [str(r) for r in roots] + [str(r.resolve()) for r in roots]

    private_real_names: set[str] = set()
    used_aliases: set[str] = set()
    private_counter = 0

    def _assign_display_name(real_name: str, vis: str) -> tuple[str, str]:
        nonlocal private_counter
        m_info = manifest_map.get(real_name.lower())
        eff_vis = m_info["visibility"] if m_info else vis
        is_verified_public = eff_vis in ("public", "public_verified", "public_local_evidence", "upstream_oss")
        if norm_privacy == "strict" or (norm_privacy == "auto" and not is_verified_public):
            private_real_names.add(real_name)
            if m_info and m_info["display_name"].lower() != real_name.lower() and m_info["display_name"] not in used_aliases:
                alias = m_info["display_name"]
                used_aliases.add(alias)
                return alias, "private" if norm_privacy == "strict" else eff_vis
            while True:
                private_counter += 1
                alias = f"Private Project {private_counter:02d}"
                if alias not in used_aliases:
                    used_aliases.add(alias)
                    return alias, "private" if norm_privacy == "strict" else eff_vis
        disp = m_info["display_name"] if m_info else real_name
        return scrub_identifier(disp, default="repo", max_chars=80), eff_vis

    repo_results: list[dict[str, Any]] = []
    for rinfo in repos:
        rpath: pathlib.Path = rinfo["path"]
        disp, eff_vis = _assign_display_name(rinfo["real_name"], rinfo["visibility"])
        vibes_data = parse_vibes_audit_dir(rpath, since_dt=since_dt, until_dt=until_dt)
        commits = extract_git_commits(rpath, since_dt=since_dt, until_dt=until_dt)
        corr = correlate_repo_vibes(commits, vibes_data, display_name=disp, visibility=eff_vis)
        repo_results.append(corr)

    window_meta = {
        "since": eff_since,
        "until": eff_until,
    }
    return aggregate_repo_correlations(
        repo_results,
        privacy_mode=norm_privacy,
        window_meta=window_meta,
        telemetry_ref=telemetry_ctx,
        private_real_names=private_real_names,
        supplied_roots=supplied_roots_str,
    )


def build_bounded_summary(
    full_payload: dict[str, Any],
    *,
    out_path: str | None = None,
    max_bytes: int = DEFAULT_MAX_SUMMARY_BYTES,
) -> dict[str, Any]:
    """Build a compact LLM-facing JSON summary strictly <= max_bytes (capped at 8192 UTF-8 bytes incl. newline)."""
    cap = min(MAX_SUMMARY_BYTES_HARD_CAP, max(MIN_SUMMARY_BYTES, int(max_bytes)))
    port = full_payload.get("portfolio") or {}
    split = port.get("ai_vs_human_split") or {}
    rework = port.get("rework_churn") or {}
    vc = port.get("velocity_and_craft") or {}

    compact_rework = {}
    for w_key in ("7d", "14d", "30d"):
        wb = rework.get(w_key) or {}
        compact_rework[w_key] = {
            "vibes_rework_pct": (wb.get("vibes_attested") or {}).get("rework_rate_pct"),
            "vibes_line_rework_pct": (wb.get("vibes_attested") or {}).get("line_rework_rate_pct"),
            "human_rework_pct": (wb.get("human_only") or {}).get("rework_rate_pct"),
            "delta_rework_pct": wb.get("delta_rework_pct"),
        }

    compact_repos = []
    for r in (full_payload.get("repos") or []):
        rsp = r.get("ai_vs_human_split") or {}
        rrw14 = (r.get("rework_churn") or {}).get("14d") or {}
        compact_repos.append({
            "display_name": r.get("display_name"),
            "status": r.get("status"),
            "total_commits": rsp.get("total_commits", 0),
            "vibes_commits": rsp.get("vibes_attested_commits", 0),
            "human_commits": rsp.get("human_only_commits", 0),
            "vibes_lines": rsp.get("vibes_attested_unique_lines", 0),
            "rework_14d_vibes_pct": (rrw14.get("vibes_attested") or {}).get("rework_rate_pct"),
            "rework_14d_human_pct": (rrw14.get("human_only") or {}).get("rework_rate_pct"),
        })

    compact_models = [
        {
            "tool_name": m.get("tool_name"),
            "model_name": m.get("model_name"),
            "attested_commits": m.get("attested_commits", 0),
            "attested_unique_lines": m.get("attested_unique_lines", 0),
            "sessions": m.get("sessions", 0),
        }
        for m in (port.get("model_tool_breakdown") or [])
    ]

    summary: dict[str, Any] = {
        "schema_version": full_payload.get("schema_version"),
        "engine": full_payload.get("engine"),
        "status": full_payload.get("status"),
        "privacy_mode": full_payload.get("privacy_mode"),
        "public_share_safe": full_payload.get("public_share_safe"),
        "window": full_payload.get("window"),
        "portfolio": {
            "repos_scanned": port.get("repos_scanned", 0),
            "repos_with_vibes": port.get("repos_with_vibes", 0),
            "repos_correlated": port.get("repos_correlated", 0),
            "ai_vs_human_split": {
                "total_commits": split.get("total_commits", 0),
                "vibes_attested_commits": split.get("vibes_attested_commits", 0),
                "vibes_attested_commit_pct": split.get("vibes_attested_commit_pct", 0.0),
                "trailer_co_authored_commits": split.get("trailer_co_authored_commits", 0),
                "trailer_only_commits": split.get("trailer_only_commits", 0),
                "human_only_commits": split.get("human_only_commits", 0),
                "vibes_attested_line_spans": split.get("vibes_attested_line_spans", 0),
                "vibes_attested_unique_lines": split.get("vibes_attested_unique_lines", 0),
                "vibes_attested_loc_pct": split.get("vibes_attested_loc_pct", 0.0),
            },
            "rework_churn": compact_rework,
            "velocity_and_craft": {
                "vibes_commits_per_day": (vc.get("vibes_attested") or {}).get("commits_per_active_day"),
                "human_commits_per_day": (vc.get("human_only") or {}).get("commits_per_active_day"),
                "vibes_median_diff_loc": (vc.get("vibes_attested") or {}).get("median_diff_loc"),
                "human_median_diff_loc": (vc.get("human_only") or {}).get("median_diff_loc"),
                "vibes_test_co_commit_pct": (vc.get("vibes_attested") or {}).get("test_co_commit_pct"),
                "human_test_co_commit_pct": (vc.get("human_only") or {}).get("test_co_commit_pct"),
            },
            "model_tool_breakdown": compact_models,
            "models_omitted_for_budget": 0,
        },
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

    # Progressive compaction via O(N log N) binary search until strictly <= cap UTF-8 bytes
    _trim_list_binary(summary, "repos", "repos_omitted_for_budget")
    _trim_list_binary(summary["portfolio"], "model_tool_breakdown", "models_omitted_for_budget")

    if _byte_len(summary) > cap:
        for drop_key in ("out_path", "window", "verification"):
            summary.pop(drop_key, None)
            if _byte_len(summary) <= cap:
                break

    if _byte_len(summary) > cap:
        summary["portfolio"] = {
            "repos_scanned": port.get("repos_scanned", 0),
            "repos_with_vibes": port.get("repos_with_vibes", 0),
            "vibes_commits": split.get("vibes_attested_commits", 0),
            "human_commits": split.get("human_only_commits", 0),
            "rework_14d_delta_pct": (rework.get("14d") or {}).get("delta_rework_pct"),
            "compacted_for_budget": True,
        }

    if _byte_len(summary) > cap:
        raise VibesCorrelateError(f"Summary JSON still exceeds {cap} byte cap ({_byte_len(summary)} bytes)")
    return summary


def _git_commit_synthetic(
    repo: pathlib.Path,
    files: dict[str, str],
    msg: str,
    date_iso: str,
    author_name: str = "Alex Dev",
    author_email: str = "alex@example.com",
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
        capture_output=True,
        text=True,
        env=env,
        check=False,
        shell=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Synthetic git commit failed: {proc.stderr}")
    sha_res = _run_git(repo, ["rev-parse", "HEAD"], timeout=15)
    return sha_res.stdout.strip().lower()


def run_self_test() -> dict[str, Any]:
    """Hermetic self-test covering VIBES blob/secret non-read, exact math, symlink refusal, privacy gate, and <=8 KiB cap."""
    with tempfile.TemporaryDirectory(prefix="pacemaker-vibes-selftest-") as td:
        root = pathlib.Path(td)

        # Dynamically constructed decoy secrets (never literal secret prefixes in source)
        decoy_gh_tok = "ghp_" + ("A" * 24)
        decoy_sk_tok = "sk-ant-" + ("B" * 24)
        decoy_blob_secret = "DECOY_BLOB_SECRET_NEVER_READ_9941"
        decoy_prompt_secret = "DECOY_PROMPT_SECRET_NEVER_EMIT_8832"
        decoy_reasoning_secret = "DECOY_REASONING_SECRET_NEVER_EMIT_7723"
        decoy_command_secret = "DECOY_COMMAND_SECRET_NEVER_EMIT_6614"
        decoy_decision_secret = "DECOY_DECISION_SECRET_NEVER_EMIT_5505"
        decoy_desc_secret = "DECOY_DESCRIPTION_SECRET_NEVER_EMIT_4496"

        # 1. Synthetic private repo with git history + .ai-audit/ VIBES v1.3
        repo = root / "SecretStealthBilling"
        repo.mkdir(parents=True)
        _run_git(repo, ["init", "-b", "main"], timeout=15)

        # C1 (Day 1): VIBES-attested prod + test commit (src/billing.py + tests/test_billing.py)
        c1 = _git_commit_synthetic(
            repo,
            {
                "src/billing.py": "\n".join(f"def calc_{i}(x): return x + {i}" for i in range(1, 21)) + "\n",
                "tests/test_billing.py": "def test_calc():\n    assert True\n",
            },
            "feat: initial billing engine",
            "2026-06-01T10:00:00Z",
        )
        # C2 (Day 4, +3d): Human-only rework of src/billing.py (reworks C1 within 7d/14d/30d)
        c2 = _git_commit_synthetic(
            repo,
            {
                "src/billing.py": "\n".join(f"def calc_{i}(x): return x + {i} + 1" for i in range(1, 21)) + "\n",
            },
            "fix: adjust billing rounding",
            "2026-06-04T10:00:00Z",
        )
        # C3 (Day 6): VIBES-attested commit on src/ledger.py (no test)
        c3 = _git_commit_synthetic(
            repo,
            {
                "src/ledger.py": "\n".join(f"LEDGER_{i} = {i}" for i in range(1, 11)) + "\n",
            },
            "feat: ledger constants",
            "2026-06-06T12:00:00Z",
        )
        # C4 (Day 18, +12d after C3): Human-only commit modifying src/ledger.py + src/stable.py (reworks C3 within 14d/30d, NOT 7d)
        c4 = _git_commit_synthetic(
            repo,
            {
                "src/ledger.py": "\n".join(f"LEDGER_{i} = {i * 2}" for i in range(1, 11)) + "\n",
                "src/stable.py": "def stable():\n    return 42\n",
            },
            "fix: update ledger scaling and add stable helper",
            "2026-06-18T12:00:00Z",
        )
        # C5 (Day 20): Trailer-only AI commit (Co-Authored-By: Claude, NOT in VIBES annotations)
        c5 = _git_commit_synthetic(
            repo,
            {
                "src/helper.py": "def helper():\n    return 'ok'\n",
            },
            "feat: helper util\n\nCo-Authored-By: Claude <noreply@anthropic.com>",
            "2026-06-20T09:00:00Z",
        )
        # C6 (Day 21, +1d): VIBES-attested commit on src/exp.py, reverted at Day 23 (+2d)
        c6 = _git_commit_synthetic(
            repo,
            {
                "src/exp.py": "def exp():\n    return 1\n",
            },
            "feat: experimental feature",
            "2026-06-21T10:00:00Z",
        )
        _git_commit_synthetic(
            repo,
            {
                "src/exp.py": "def exp():\n    return 0\n",
            },
            f'Revert "feat: experimental feature"\n\nThis reverts commit {c6}.',
            "2026-06-23T10:00:00Z",
        )

        # Create .ai-audit/ with decoy blobs and decoy sensitive fields
        audit_dir = repo / ".ai-audit"
        blobs_dir = audit_dir / "blobs"
        blobs_dir.mkdir(parents=True)
        blob_file = blobs_dir / "secret_prompt_blob.txt"
        blob_file.write_text(f"{decoy_blob_secret} {decoy_gh_tok} {decoy_sk_tok}\n", encoding="utf-8")

        (audit_dir / "config.json").write_text(
            json.dumps({
                "standard": "VIBES",
                "standard_version": "1.3",
                "assurance_level": "high",
                "project_name": "SecretStealthBilling",
            }),
            encoding="utf-8",
        )

        env_hash_a = "a" * 64
        env_hash_b = "b" * 64
        (audit_dir / "manifest.json").write_text(
            json.dumps({
                "standard": "VIBES",
                "version": "1.3",
                "entries": {
                    env_hash_a: {
                        "type": "environment",
                        "tool_name": "Antigravity CLI",
                        "tool_version": "1.5.25",
                        "model_name": "gemini-4-neon",
                        "model_version": "1.0",
                    },
                    env_hash_b: {
                        "type": "environment",
                        "tool_name": "Claude Code",
                        "tool_version": "2.1.0",
                        "model_name": "claude-opus-4",
                        "model_version": "2026",
                    },
                    "p" * 64: {
                        "type": "prompt",
                        "prompt_text": f"{decoy_prompt_secret} {decoy_gh_tok}",
                        "blob_path": "blobs/secret_prompt_blob.txt",
                    },
                    "r" * 64: {
                        "type": "reasoning",
                        "reasoning_text": f"{decoy_reasoning_secret} {decoy_sk_tok}",
                        "blob_path": "blobs/secret_prompt_blob.txt",
                    },
                    "c" * 64: {
                        "type": "command",
                        "command_text": decoy_command_secret,
                    },
                    "d" * 64: {
                        "type": "decision",
                        "decision_point": decoy_decision_secret,
                        "rationale": decoy_decision_secret,
                    },
                },
            }),
            encoding="utf-8",
        )

        ann_records = [
            {
                "type": "session",
                "session_id": "sess-1",
                "environment_hash": env_hash_a,
                "assurance_level": "high",
                "timestamp": "2026-06-01T09:55:00Z",
                "description": decoy_desc_secret,
            },
            {
                "type": "line",
                "file_path": "src/billing.py",
                "line_start": 1,
                "line_end": 15,
                "commit_hash": c1,
                "environment_hash": env_hash_a,
                "action": "create",
                "timestamp": "2026-06-01T09:58:00Z",
                "assurance_level": "high",
                "prompt_hash": "p" * 64,
                "prompt_text": decoy_prompt_secret,
                "reasoning_text": decoy_reasoning_secret,
                "command_text": decoy_command_secret,
                "decision_rationale": decoy_decision_secret,
                "description": decoy_desc_secret,
            },
            {
                # Overlapping span on same file/commit: lines 10..20 -> merged unique = 1..20 = 20 lines (raw spans = 15 + 11 = 26)
                "type": "line",
                "file_path": "src/billing.py",
                "line_start": 10,
                "line_end": 20,
                "commit_hash": c1,
                "environment_hash": env_hash_a,
                "action": "modify",
                "timestamp": "2026-06-01T09:59:00Z",
                "assurance_level": "high",
                "reasoning_hash": "r" * 64,
            },
            {
                "type": "line",
                "file_path": "src/ledger.py",
                "line_start": 1,
                "line_end": 10,
                "commit_hash": c3,
                "environment_hash": env_hash_b,
                "action": "create",
                "timestamp": "2026-06-06T11:55:00Z",
                "assurance_level": "high",
                "command_hash": "c" * 64,
                "decision_hash": "d" * 64,
            },
            {
                "type": "line",
                "file_path": "src/exp.py",
                "line_start": 1,
                "line_end": 2,
                "commit_hash": c6,
                "environment_hash": env_hash_b,
                "action": "create",
                "timestamp": "2026-06-21T09:55:00Z",
                "assurance_level": "high",
            },
            {
                "type": "edge",
                "edge_type": "caused_by",
                "timestamp": "2026-06-01T09:59:30Z",
                "reason": decoy_desc_secret,
            },
        ]
        (audit_dir / "annotations.jsonl").write_text(
            "\n".join(json.dumps(r) for r in ann_records) + "\n",
            encoding="utf-8",
        )

        # Also create a second repo with NO .ai-audit/ to test graceful not_present handling
        no_vibes_repo = root / "PlainHumanRepo"
        no_vibes_repo.mkdir(parents=True)
        _run_git(no_vibes_repo, ["init", "-b", "main"], timeout=15)
        _git_commit_synthetic(
            no_vibes_repo,
            {"app.py": "print('hi')\n"},
            "feat: plain commit",
            "2026-06-05T10:00:00Z",
        )

        # Verify hard-block on .ai-audit/blobs/
        blobs_blocked = False
        try:
            _open_allowed_audit_bytes(audit_dir, "blobs/secret_prompt_blob.txt", repo_root=repo, max_bytes=1024)
        except VibesBlobAccessBlockedError:
            blobs_blocked = True
        assert blobs_blocked, "Expected VibesBlobAccessBlockedError for .ai-audit/blobs/"

        # Run strict correlation
        res = correlate_workspace([repo, no_vibes_repo], privacy_mode="strict")
        assert res["status"] == "correlated"
        assert res["public_share_safe"] is True

        port = res["portfolio"]
        assert port["repos_scanned"] == 2
        assert port["repos_with_vibes"] == 1
        assert port["repos_correlated"] == 1

        split = port["ai_vs_human_split"]
        assert split["total_commits"] == 8, f"Expected 8 commits, got {split['total_commits']}"
        assert split["vibes_attested_commits"] == 3
        assert split["trailer_only_commits"] == 1
        assert split["trailer_co_authored_commits"] == 1
        assert split["human_only_commits"] == 4
        assert split["vibes_attested_line_spans"] == 38  # 15 + 11 + 10 + 2
        assert split["vibes_attested_unique_lines"] == 32  # 20 + 10 + 2

        # Exact rework & revert rates:
        # VIBES units:
        #   (C1, src/billing.py) [20 lines, reworked at +3d]
        #   (C3, src/ledger.py)  [10 lines, reworked at +12d]
        #   (C6, src/exp.py)     [2 lines, reverted at +2d]
        rw7 = port["rework_churn"]["7d"]
        rw14 = port["rework_churn"]["14d"]
        rw30 = port["rework_churn"]["30d"]
        assert rw7["vibes_attested"]["units_total"] == 3
        assert rw7["vibes_attested"]["units_reworked"] == 2
        assert rw7["vibes_attested"]["units_reverted"] == 1
        assert rw7["vibes_attested"]["rework_rate_pct"] == 66.67
        assert rw7["vibes_attested"]["revert_rate_pct"] == 33.33
        assert rw7["vibes_attested"]["line_rework_rate_pct"] == 68.75  # 22 / 32
        assert rw14["vibes_attested"]["units_reworked"] == 3
        assert rw14["vibes_attested"]["units_reverted"] == 1
        assert rw14["vibes_attested"]["rework_rate_pct"] == 100.0
        assert rw30["vibes_attested"]["rework_rate_pct"] == 100.0
        assert rw14["human_only"]["units_reworked"] == 0
        assert rw14["human_only"]["rework_rate_pct"] == 0.0

        # Velocity & craft: VIBES has 3 commits across 3 active days (1.0/day), 1/3 test co-commit (33.33%)
        vc = port["velocity_and_craft"]
        assert vc["vibes_attested"]["commits_per_active_day"] == 1.0
        assert vc["vibes_attested"]["test_co_commit_pct"] == 33.33
        assert vc["human_only"]["commits"] == 4

        # Model/tool breakdown
        mt = port["model_tool_breakdown"]
        assert len(mt) == 2
        assert {m["model_name"] for m in mt} == {"gemini-4-neon", "claude-opus-4"}

        # Zero decoy secret / prompt / blob / private repo name / file path leaks
        serialized = json.dumps(res, ensure_ascii=False)
        for forbidden in (
            decoy_gh_tok,
            decoy_sk_tok,
            decoy_blob_secret,
            decoy_prompt_secret,
            decoy_reasoning_secret,
            decoy_command_secret,
            decoy_decision_secret,
            decoy_desc_secret,
            "SecretStealthBilling",
            "PlainHumanRepo",
            "src/billing.py",
            "src/ledger.py",
            c1,
            c3,
        ):
            assert forbidden not in serialized, f"Leak detected in strict output: {forbidden[:24]}"

        # Symlink refusal: (a) symlinked .ai-audit/ directory, (b) symlinked annotations.jsonl
        sym_dir_repo = root / "SymAuditDirRepo"
        sym_dir_repo.mkdir(parents=True)
        (sym_dir_repo / ".ai-audit").symlink_to(audit_dir)
        sym_dir_blocked = False
        try:
            parse_vibes_audit_dir(sym_dir_repo)
        except SymlinkRefusalError:
            sym_dir_blocked = True
        assert sym_dir_blocked, "Expected SymlinkRefusalError for symlinked .ai-audit directory"

        sym_file_repo = root / "SymAnnFileRepo"
        (sym_file_repo / ".ai-audit").mkdir(parents=True)
        (sym_file_repo / ".ai-audit" / "annotations.jsonl").symlink_to(audit_dir / "annotations.jsonl")
        sym_file_blocked = False
        try:
            parse_vibes_audit_dir(sym_file_repo)
        except SymlinkRefusalError:
            sym_file_blocked = True
        assert sym_file_blocked, "Expected SymlinkRefusalError for symlinked annotations.jsonl"

        # Determinism check
        res_repeat = correlate_workspace([repo, no_vibes_repo], privacy_mode="strict")
        assert res_repeat["verification"]["vibes_sha256"] == res["verification"]["vibes_sha256"]

        # Bounded summary <= 8192 bytes (including 120-repo stress compaction)
        out_file = root / "vibes_out.json"
        write_text_atomic(out_file, json.dumps(res, indent=2, ensure_ascii=False) + "\n")
        summary = build_bounded_summary(res, out_path=str(out_file), max_bytes=DEFAULT_MAX_SUMMARY_BYTES)
        summary_bytes = len((json.dumps(summary, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8"))
        assert summary_bytes <= DEFAULT_MAX_SUMMARY_BYTES

        stress_payload = dict(res)
        stress_payload["repos"] = [
            {**res["repos"][0], "display_name": f"Private Project {i:03d}"} for i in range(1, 125)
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
                "blobs_hard_blocked": "PASS",
                "sensitive_fields_stripped": "PASS",
                "ai_vs_human_split_math": "PASS",
                "rework_7d_14d_30d_math": "PASS",
                "velocity_and_craft_math": "PASS",
                "strict_privacy_redaction": "PASS",
                "symlink_refusal": "PASS",
                "deterministic_sha256": "PASS",
                "bounded_summary_bytes": summary_bytes,
                "stress_124_repos_summary_bytes": stress_bytes,
                "bounded_summary_cap": DEFAULT_MAX_SUMMARY_BYTES,
            },
            "sample_vibes_sha256": res["verification"]["vibes_sha256"],
        }


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="PaceMaker Privacy-Safe .ai-audit/ VIBES Provenance & Git Velocity Correlation Engine"
    )
    p.add_argument("--root", action="append", default=[], help="Git repo or parent folder to scan (repeatable)")
    p.add_argument("--roots", type=str, default=None, help="Comma-separated list of repo/folder roots")
    p.add_argument("--telemetry", type=str, default=None, help="Optional path to raw_telemetry.json")
    p.add_argument("--manifest", type=str, default=None, help="Optional path to repo_manifest.json")
    p.add_argument("--exclude", type=str, default=None, help="Comma-separated repo/folder names to exclude")
    p.add_argument("--since", type=str, default=None, help="Window start date (YYYY-MM-DD or ISO-8601)")
    p.add_argument("--until", type=str, default=None, help="Window end date (YYYY-MM-DD or ISO-8601)")
    p.add_argument("--privacy", choices=PRIVACY_CLI_CHOICES, default="auto", help="Privacy mode")
    p.add_argument("--out", type=str, default=None, help="Optional path to write full correlation JSON artifact")
    p.add_argument("--verify", action="store_true", help="Verify canonical vibes_sha256 after writing --out")
    p.add_argument(
        "--max-summary-bytes",
        type=int,
        default=DEFAULT_MAX_SUMMARY_BYTES,
        help="Max UTF-8 bytes for stdout JSON summary (capped at 8192)",
    )
    p.add_argument("--self-test", action="store_true", help="Run hermetic self-test suite")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.self_test:
        result = run_self_test()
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
        if not roots:
            raise VibesCorrelateError("At least one --root or --roots path is required (or pass --self-test)")

        excludes = {e.strip() for e in (args.exclude or "").split(",") if e.strip()}
        telemetry_path = pathlib.Path(args.telemetry) if args.telemetry else None
        manifest_path = pathlib.Path(args.manifest) if args.manifest else None

        payload = correlate_workspace(
            roots,
            telemetry_path=telemetry_path,
            manifest_path=manifest_path,
            since=args.since,
            until=args.until,
            exclude_names=excludes,
            privacy_mode=args.privacy,
        )

        out_path_str: str | None = None
        if args.out:
            out_path = pathlib.Path(args.out)
            write_text_atomic(out_path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
            out_path_str = str(out_path)
            if args.verify:
                reloaded = read_json_safe(out_path, max_bytes=MAX_TELEMETRY_BYTES)
                saved_sha = reloaded.pop("verification")["vibes_sha256"]
                if canonical_sha256(reloaded) != saved_sha:
                    raise VibesCorrelateError("vibes_sha256 verification failed after write")

        summary = build_bounded_summary(
            payload,
            out_path=out_path_str,
            max_bytes=args.max_summary_bytes,
        )
        out_json = json.dumps(summary, separators=(",", ":"), ensure_ascii=False)
        eff_cap = min(MAX_SUMMARY_BYTES_HARD_CAP, max(MIN_SUMMARY_BYTES, args.max_summary_bytes))
        if len((out_json + "\n").encode("utf-8")) > eff_cap:
            raise VibesCorrelateError("Stdout summary exceeded byte budget")
        print(out_json)
        return 0
    except (VibesCorrelateError, ValueError, OSError) as exc:
        safe_err = scrub_secrets(str(exc))
        err_obj = {"status": "error", "error_type": type(exc).__name__, "message": safe_err}
        print(json.dumps(err_obj, separators=(",", ":"), ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
