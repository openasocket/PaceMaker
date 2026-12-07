#!/usr/bin/env python3
"""
PaceMaker — Optional DuckDB 100+ Repo Analytics Backend with Pure-Python JSON Fallback.

Provides fast, deterministic multi-repo analytics across 1..100+ git repositories with zero
hard dependencies:
  - Backend Auto-Detection: Prefers Python `duckdb` module first, then `duckdb` CLI binary
    (`shell=False`, scrubbed env, `-no-init -bail -batch`), and seamlessly falls back to a
    pure-Python deterministic aggregator (`backend_used: "json_fallback"`) when neither is
    installed.
  - Core Schema Tables: `repos`, `commits`, `daily_activity`, `vibes_provenance`, `dora_runs`
    supporting fast 100+ repo ingestion, windowed QoQ/YoY/MoM/SoS rollups, subsystem
    concurrency aggregation, and top-K hotspot queries.
  - Enclave / Security Invariants (INV-31, INV-34):
      * Rejects any SQL containing `INSTALL`, `LOAD`, `http://`, `https://`, `s3://` (and
        other remote URI schemes), `ATTACH`/`DETACH`, `CREATE SECRET`, `PRAGMA`, file-reader
        functions (`read_csv*`, `read_json*`, `read_parquet*`, `glob`, `getenv`), `COPY FROM`,
        or `COPY ... TO` targeting outside an explicit non-symlink allowed output directory.
      * Locks down DuckDB sessions with `SET autoinstall_known_extensions = false`,
        `SET autoload_known_extensions = false`, and `SET enable_external_access = false`.
      * Refuses symlinked DB paths, DB parent directories, WAL files, input JSON files, and
        output paths (`is_symlink()` + `O_NOFOLLOW` + `stat.S_ISREG` + realpath containment).
      * Executes ONLY parameterized / strictly typed static SQL query templates.
  - Bounded LLM Context Output: All compact CLI query JSON responses (`--query summary |
    hotspots | window-delta | vibes-split`) are strictly capped at <= 8192 UTF-8 bytes
    (including trailing newline); full untruncated query outputs write atomically only when
    `--out <path>` is passed.

Usage:
  python3 engine/duckdb_store.py --telemetry raw_telemetry.json [--vibes vibes.json] \\
    [--dora dora.json] [--backend auto|duckdb|json] [--db .local/pacemaker.duckdb | :memory:] \\
    [--materialize] [--query summary|hotspots|window-delta|vibes-split] \\
    [--top-k 10] [--period auto|qoq|yoy|mom|sos] [--since YYYY-MM-DD] [--until YYYY-MM-DD] \\
    [--privacy auto|strict|internal|local] [--out full_query.json]
  python3 engine/duckdb_store.py --validate-sql "SELECT COUNT(*) FROM repos"
  python3 engine/duckdb_store.py --self-test
"""

from __future__ import annotations

import argparse
import calendar
import collections
import datetime
import errno
import hashlib
import importlib
import json
import os
import pathlib
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import Any

SCHEMA_VERSION = "1.0.0"
ENGINE_NAME = "pacemaker.duckdb_store"

DEFAULT_DB_PATH = ".local/pacemaker.duckdb"
DEFAULT_MAX_SUMMARY_BYTES = 8192
MIN_SUMMARY_BYTES = 512
MAX_SUMMARY_BYTES_HARD_CAP = 8192

MAX_INPUT_JSON_BYTES = 134_217_728    # 128 MiB for 100+ repo raw_telemetry.json
MAX_SQL_QUERY_BYTES = 65_536          # 64 KiB for validated ad-hoc SQL check
MAX_SQL_BATCH_BYTES = 33_554_432      # 32 MiB for batched CLI ingest script
DUCKDB_CLI_TIMEOUT_SECONDS = 60
CLI_INSERT_BATCH_SIZE = 250

BACKENDS = ("auto", "duckdb", "json")
QUERY_TYPES = ("summary", "hotspots", "window-delta", "vibes-split")
PERIOD_MODES = ("auto", "qoq", "yoy", "mom", "sos")
PRIVACY_MODES = ("auto", "strict", "internal", "local")
PRIVACY_CLI_CHOICES = ("auto", "strict", "internal", "local", "open")

ALLOWED_CLI_ENV_KEYS = frozenset({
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

ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]{0,64}[a-zA-Z]")
CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
BIDI_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069\u200e\u200f\ufeff]")

# Enclave SQL guard patterns (INV-31, INV-34)
REMOTE_SCHEME_RE = re.compile(
    r"(?:https?|s3a?|s3n|gs|gcs|az|abfs|abfss|r2|hf|ftps?|file|duckdb)://|\bmd:",
    re.I,
)
DOLLAR_QUOTE_AT_RE = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")
CLI_DOT_CMD_RE = re.compile(r"(?:^|\r|\n)[ \t]*\.[A-Za-z]")
FORBIDDEN_SQL_KEYWORD_RE = re.compile(
    r"\b(?:INSTALL|LOAD|ATTACH|DETACH|PRAGMA|CALL|RESET)\b"
    r"|\b(?:EXPORT|IMPORT)\s+DATABASE\b"
    r"|\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:PERSISTENT\s+|TEMPORARY\s+)?SECRET\b",
    re.I,
)
FORBIDDEN_REPLACEMENT_SCAN_RE = re.compile(
    r"\b(?:FROM|JOIN)\s*'[^']*'",
    re.I,
)
FORBIDDEN_EXTERNAL_FUNC_RE = re.compile(
    r"\b(?:read_[a-z0-9_]+|sniff_[a-z0-9_]+"
    r"|parquet_scan|csv_scan|sqlite_scan|sqlite_attach"
    r"|postgres_scan|postgres_attach|mysql_scan|mysql_attach|iceberg_scan|delta_scan"
    r"|glob|getenv|parquet_metadata|parquet_schema|st_read"
    r"|duckdb_secrets|duckdb_extensions|duckdb_settings|duckdb_databases"
    r"|current_setting|which_secret)\s*\(",
    re.I,
)
SET_ANY_KW_RE = re.compile(r"\bSET\b", re.I)
SET_ALLOWLIST_AT_RE = re.compile(
    r"SET\s+(?:GLOBAL\s+|SESSION\s+|LOCAL\s+)?"
    r"(autoinstall_known_extensions|autoload_known_extensions|enable_external_access)"
    r"\s*=\s*false(?=\s*(?:;|$))",
    re.I,
)
COPY_ANY_RE = re.compile(r"\bCOPY\b", re.I)
MUTATING_SQL_RE = re.compile(
    r"\b(?:DROP|DELETE|UPDATE|ALTER|TRUNCATE|CREATE|INSERT|MERGE|REPLACE|VACUUM|CHECKPOINT)\b",
    re.I,
)

# macOS OS-level root symlinks (/var -> /private/var, /tmp -> /private/tmp, /etc -> /private/etc)
DARWIN_SYSTEM_ROOT_SYMLINKS = frozenset({"/var", "/tmp", "/etc"})

ENCLAVE_SESSION_PREAMBLE = (
    "SET autoinstall_known_extensions = false;\n"
    "SET autoload_known_extensions = false;\n"
    "SET enable_external_access = false;\n"
)

SCHEMA_DDL_STATEMENTS: tuple[str, ...] = (
    """
    CREATE OR REPLACE TABLE repos (
        repo_name VARCHAR PRIMARY KEY,
        visibility VARCHAR,
        is_owned BOOLEAN,
        commits BIGINT,
        prog_ins BIGINT,
        prog_del BIGINT,
        code_ins BIGINT,
        ai_co_authored BIGINT,
        orch_commits BIGINT,
        test_commits BIGINT,
        is_harness_repo BOOLEAN,
        first_date VARCHAR,
        last_date VARCHAR
    );
    """.strip(),
    """
    CREATE OR REPLACE TABLE commits (
        commit_idx BIGINT PRIMARY KEY,
        commit_date VARCHAR,
        week VARCHAR,
        month VARCHAR,
        quarter VARCHAR,
        year INTEGER,
        repo_name VARCHAR,
        is_owned BOOLEAN,
        is_merge BOOLEAN,
        has_ai BOOLEAN,
        has_orch BOOLEAN,
        orch_markers VARCHAR,
        prog_ins BIGINT,
        prog_del BIGINT,
        diff_lines BIGINT,
        files_touched BIGINT,
        distinct_dirs BIGINT,
        subsystems_count BIGINT,
        is_vertical_slice BOOLEAN,
        touches_test BOOLEAN,
        touches_doc BOOLEAN,
        is_revert BOOLEAN
    );
    """.strip(),
    """
    CREATE OR REPLACE TABLE daily_activity (
        activity_date VARCHAR PRIMARY KEY,
        week VARCHAR,
        month VARCHAR,
        quarter VARCHAR,
        year INTEGER,
        commits BIGINT,
        prog_ins BIGINT,
        prog_del BIGINT,
        code_ins BIGINT,
        ai_co_authored BIGINT,
        orch_commits BIGINT,
        test_commits BIGINT,
        doc_commits BIGINT,
        reverts BIGINT,
        active_repos_count BIGINT,
        active_subsystems_count BIGINT,
        median_diff_lines DOUBLE
    );
    """.strip(),
    """
    CREATE OR REPLACE TABLE vibes_provenance (
        row_id BIGINT PRIMARY KEY,
        repo_name VARCHAR,
        status VARCHAR,
        total_commits BIGINT,
        vibes_attested_commits BIGINT,
        trailer_only_commits BIGINT,
        human_only_commits BIGINT,
        vibes_attested_line_spans BIGINT,
        vibes_attested_unique_lines BIGINT,
        vibes_rework_7d_pct DOUBLE,
        human_rework_7d_pct DOUBLE,
        vibes_rework_14d_pct DOUBLE,
        human_rework_14d_pct DOUBLE,
        vibes_rework_30d_pct DOUBLE,
        human_rework_30d_pct DOUBLE,
        vibes_test_co_commit_pct DOUBLE,
        human_test_co_commit_pct DOUBLE,
        primary_tool VARCHAR,
        primary_model VARCHAR,
        sessions BIGINT
    );
    """.strip(),
    """
    CREATE OR REPLACE TABLE dora_runs (
        row_id BIGINT PRIMARY KEY,
        repo_name VARCHAR,
        provider VARCHAR,
        status VARCHAR,
        dora_band VARCHAR,
        total_deployments BIGINT,
        deployments_per_active_week DOUBLE,
        failed_incidents BIGINT,
        cfr_pct DOUBLE,
        pr_count BIGINT,
        review_turnaround_median_h DOUBLE,
        time_to_merge_median_h DOUBLE,
        lead_time_median_h DOUBLE,
        ci_runs_total BIGINT,
        retried_runs BIGINT,
        flake_rate_pct DOUBLE,
        rerun_rate_pct DOUBLE
    );
    """.strip(),
)

SCHEMA_TABLE_NAMES: tuple[str, ...] = (
    "repos",
    "commits",
    "daily_activity",
    "vibes_provenance",
    "dora_runs",
)


class DuckDBStoreError(RuntimeError):
    """Base error for PaceMaker DuckDB analytics backend."""


class EnclaveSecurityError(DuckDBStoreError):
    """Raised when SQL or path validation violates INV-31 / INV-34 enclave safety."""


class SymlinkRefusalError(DuckDBStoreError):
    """Raised when a symlink is encountered on a guarded DB, input, or output path."""


class BackendUnavailableError(DuckDBStoreError):
    """Raised when --strict-backend requires DuckDB and neither Python module nor CLI exists."""


# ---------------------------------------------------------------------------
# Basic Helpers: Canonicalization, Dates, Sanitizers & Safe File I/O
# ---------------------------------------------------------------------------


def canonical_sha256(obj: Any) -> str:
    encoded = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def normalize_privacy_mode(mode: str | None) -> str:
    m = (mode or "auto").strip().lower()
    if m == "open":
        return "local"
    if m not in PRIVACY_MODES:
        raise ValueError(f"Invalid --privacy mode {mode!r}; expected one of {PRIVACY_CLI_CHOICES}")
    return m


def _clean_text(val: Any, *, default: str = "", max_chars: int = 160) -> str:
    if val is None:
        return default
    text = str(val)
    text = ANSI_ESCAPE_RE.sub("", text)
    text = BIDI_RE.sub("", text)
    text = CONTROL_CHARS_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return default
    return text[:max_chars]


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return int(val) if isinstance(val, bool) else default
    try:
        return int(val)
    except (TypeError, ValueError):
        try:
            return int(float(val))
        except (TypeError, ValueError):
            return default


def _safe_float_or_none(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def _safe_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        return val.strip().lower() in ("1", "true", "yes", "t")
    return False


def _validate_iso_date(date_str: str | None, *, label: str = "date") -> str | None:
    if date_str is None:
        return None
    text = str(date_str).strip()
    if not text:
        return None
    if not ISO_DATE_RE.match(text):
        raise ValueError(f"Invalid ISO date for {label}: {date_str!r} (expected YYYY-MM-DD)")
    datetime.date.fromisoformat(text)
    return text


def _derive_date_parts(date_str: str) -> tuple[str, str, str, int]:
    """Return (week, month, quarter, year) deterministically from YYYY-MM-DD."""
    if not ISO_DATE_RE.match(date_str):
        return ("", "", "", 0)
    try:
        d = datetime.date.fromisoformat(date_str)
    except ValueError:
        return ("", "", "", 0)
    iso = d.isocalendar()
    week = f"{iso.year:04d}-W{iso.week:02d}"
    month = f"{d.year:04d}-{d.month:02d}"
    q = ((d.month - 1) // 3) + 1
    quarter = f"{d.year:04d}-Q{q}"
    return (week, month, quarter, d.year)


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


def assert_safe_db_path(db_path: str | pathlib.Path) -> str:
    """Validate --db path: allow ':memory:', refuse symlinks, flag-like paths, and WAL sidecars."""
    raw = str(db_path).strip()
    if not raw or raw == ":memory:":
        return ":memory:"
    if "\x00" in raw or "\r" in raw or "\n" in raw:
        raise EnclaveSecurityError("DB path contains forbidden control byte")
    if raw.startswith("-"):
        raise EnclaveSecurityError(f"DB path must not start with '-' (CLI flag injection guard): {raw!r}")
    if REMOTE_SCHEME_RE.search(raw):
        raise EnclaveSecurityError(f"Remote URI scheme forbidden for DB path: {raw}")
    p = pathlib.Path(raw)
    if p.name.startswith("-"):
        raise EnclaveSecurityError(f"DB filename must not start with '-': {p.name!r}")
    assert_no_symlink_path(p, check_all_ancestors=True)
    if p.exists() and not p.is_file():
        raise EnclaveSecurityError(f"DB path exists but is not a regular file: {p.name}")
    # Also refuse symlinked WAL or tmp sidecar files
    for suffix in (".wal", ".tmp"):
        sidecar = pathlib.Path(str(p) + suffix)
        if sidecar.is_symlink():
            raise SymlinkRefusalError(f"Refused symlink DB sidecar: {sidecar.name}")
    return str(p)


def read_json_safe(path: pathlib.Path, *, max_bytes: int = MAX_INPUT_JSON_BYTES) -> Any:
    """Read a regular non-symlink JSON file using O_NOFOLLOW + stat.S_ISREG + bounded byte cap."""
    assert_no_symlink_path(path, check_all_ancestors=True)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        if getattr(exc, "errno", None) == errno.ELOOP or path.is_symlink():
            raise SymlinkRefusalError(f"Refused symlink input file via O_NOFOLLOW: {path.name}") from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise DuckDBStoreError(f"Refused non-regular input file: {path.name}")
        if st.st_size > max_bytes:
            raise DuckDBStoreError(
                f"Input JSON exceeds bounded size limit ({st.st_size} > {max_bytes} bytes): {path.name}"
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise DuckDBStoreError(f"Input JSON read exceeded {max_bytes} bytes: {path.name}")
            chunks.append(chunk)
    finally:
        os.close(fd)
    return json.loads(b"".join(chunks).decode("utf-8"))


def write_text_atomic(
    target_path: pathlib.Path,
    content: str,
    *,
    base_dir: pathlib.Path | None = None,
    mode: int = 0o600,
) -> None:
    """Atomically write UTF-8 text while refusing symlinks (is_symlink + O_NOFOLLOW + O_EXCL)."""
    assert_no_symlink_path(target_path, base_dir=base_dir, check_all_ancestors=True)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    assert_no_symlink_path(target_path, base_dir=base_dir, check_all_ancestors=True)

    nonce = secrets.token_hex(6)
    tmp_path = target_path.parent / f".{target_path.name}.{os.getpid()}.{nonce}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(tmp_path), flags, mode)
    try:
        data = content.encode("utf-8")
        view = memoryview(data)
        written = 0
        while written < len(data):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError("Short write during atomic output")
            written += n
        os.fsync(fd)
    except Exception:
        os.close(fd)
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    else:
        os.close(fd)

    if target_path.is_symlink():
        tmp_path.unlink(missing_ok=True)
        raise SymlinkRefusalError(f"Refused replacing symlink target: {target_path.name}")
    os.replace(str(tmp_path), str(target_path))


# ---------------------------------------------------------------------------
# Enclave SQL Security Validator (INV-31, INV-34)
# ---------------------------------------------------------------------------


_SQL_COMMENT_LEX_RE = re.compile(
    r"'[^']*(?:''[^']*)*'|\"[^\"]*(?:\"\"[^\"]*)*\"|--[^\n]*|/\*|\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$|['\"]"
)
_SQL_QUOTE_LEX_RE = re.compile(
    r"'[^']*(?:''[^']*)*'|\"[^\"]*(?:\"\"[^\"]*)*\"|['\"]"
)


def _check_pg_escape_prefix(sql: str, quote_start: int) -> None:
    if (
        quote_start > 0
        and sql[quote_start - 1] in ("e", "E")
        and (quote_start == 1 or not (sql[quote_start - 2].isalnum() or sql[quote_start - 2] == "_"))
    ):
        raise EnclaveSecurityError("Enclave SQL guard blocked PostgreSQL E'...' escape-string literal")


def _strip_sql_comments_quote_aware(sql: str, *, block_replacement: str) -> str:
    """
    Single-pass quote-aware SQL comment stripper.
    Preserves single-quoted literals ('...' with '' escapes) and double-quoted identifiers
    ("..." with "" escapes), strips -- line comments and nested /* ... */ block comments
    ONLY outside quotes, and rejects unclosed quotes/comments and dollar-quoted literals.
    """
    out: list[str] = []
    pos = 0
    n = len(sql)
    while pos < n:
        m = _SQL_COMMENT_LEX_RE.search(sql, pos)
        if m is None:
            out.append(sql[pos:])
            break
        start, end = m.span()
        tok = m.group(0)
        if start > pos:
            out.append(sql[pos:start])
        ch = tok[0]
        if ch == "'":
            _check_pg_escape_prefix(sql, start)
            if len(tok) == 1:
                raise EnclaveSecurityError("Enclave SQL guard blocked unclosed single-quoted literal")
            out.append(tok)
            pos = end
        elif ch == '"':
            if len(tok) == 1:
                raise EnclaveSecurityError("Enclave SQL guard blocked unclosed double-quoted identifier")
            out.append(tok)
            pos = end
        elif ch == "-":
            # Line comment: strip comment body (newline preserved on next slice)
            pos = end
        elif ch == "/":
            # Nested /* ... */ block comment
            depth = 1
            i = end
            while i < n and depth > 0:
                next_open = sql.find("/*", i)
                next_close = sql.find("*/", i)
                if next_close == -1:
                    raise EnclaveSecurityError("Enclave SQL guard blocked unclosed block comment")
                if next_open != -1 and next_open < next_close:
                    depth += 1
                    i = next_open + 2
                else:
                    depth -= 1
                    i = next_close + 2
            if depth != 0:
                raise EnclaveSecurityError("Enclave SQL guard blocked unclosed block comment")
            if block_replacement:
                out.append(block_replacement)
            pos = i
        elif ch == "$":
            raise EnclaveSecurityError("Enclave SQL guard blocked dollar-quoted SQL literal")
        else:
            out.append(tok)
            pos = end
    return "".join(out)


def _strip_single_quoted_literals(sql: str) -> str:
    """Replace single-quoted string literals with '' and double-quoted identifiers with \"\" for keyword/statement checks."""
    out: list[str] = []
    pos = 0
    n = len(sql)
    while pos < n:
        m = _SQL_QUOTE_LEX_RE.search(sql, pos)
        if m is None:
            out.append(sql[pos:])
            break
        start, end = m.span()
        tok = m.group(0)
        if start > pos:
            out.append(sql[pos:start])
        ch = tok[0]
        if ch == "'":
            _check_pg_escape_prefix(sql, start)
            if len(tok) == 1:
                raise EnclaveSecurityError("Enclave SQL guard blocked unclosed single-quoted literal")
            out.append("''")
            pos = end
        else:
            if len(tok) == 1:
                raise EnclaveSecurityError("Enclave SQL guard blocked unclosed double-quoted identifier")
            out.append('""')
            pos = end
    return "".join(out)


def _read_sql_single_quoted_literal_at(text: str, start_idx: int) -> tuple[str | None, int]:
    """Read a SQL single-quoted literal `'...'` (with `''` escapes) at `start_idx` in O(len)."""
    n = len(text)
    if start_idx >= n or text[start_idx] != "'":
        return None, start_idx
    chars: list[str] = []
    i = start_idx + 1
    while i < n:
        ch = text[i]
        if ch == "'":
            if i + 1 < n and text[i + 1] == "'":
                chars.append("'")
                i += 2
                continue
            return "".join(chars), i + 1
        chars.append(ch)
        i += 1
    return None, start_idx


def _extract_copy_direction_and_targets(sql_variant: str) -> tuple[bool, list[str]]:
    """
    Strictly O(N) single-pass inspector for top-level (paren depth 0) tokens in COPY statements.
    Returns (has_top_level_from, list_of_copy_to_targets).
    """
    has_from = False
    targets: list[str] = []
    n = len(sql_variant)

    # Pass 1: split sql_variant into top-level (depth 0) statement segments once in O(N).
    top_statements: list[str] = []
    cur_chars: list[str] = []
    depth = 0
    in_sq = False
    in_dq = False
    i = 0
    while i < n:
        ch = sql_variant[i]
        if in_sq:
            if depth == 0:
                cur_chars.append(ch)
            if ch == "'":
                if i + 1 < n and sql_variant[i + 1] == "'":
                    if depth == 0:
                        cur_chars.append("'")
                    i += 2
                    continue
                in_sq = False
            i += 1
            continue
        if in_dq:
            if ch == '"':
                if i + 1 < n and sql_variant[i + 1] == '"':
                    i += 2
                    continue
                if depth == 0:
                    cur_chars.append('"')
                in_dq = False
            i += 1
            continue
        if ch == "'":
            in_sq = True
            if depth == 0:
                cur_chars.append(ch)
        elif ch == '"':
            in_dq = True
            if depth == 0:
                cur_chars.append('"')
        elif ch == "(":
            depth += 1
            if depth == 1:
                cur_chars.append(" ")
        elif ch == ")":
            depth = max(0, depth - 1)
            if depth == 0:
                cur_chars.append(" ")
        elif ch == ";" and depth == 0:
            if cur_chars:
                top_statements.append("".join(cur_chars))
                cur_chars = []
        else:
            if depth == 0:
                cur_chars.append(ch)
        i += 1
    if cur_chars:
        top_statements.append("".join(cur_chars))

    # Pass 2: inspect each statement that has a top-level COPY at most once (total O(N)).
    to_kw_re = re.compile(r"\bTO\b[ \t\r\n]*", re.I)
    from_kw_re = re.compile(r"\bFROM\b", re.I)
    for stmt in top_statements:
        stmt_unquoted = _strip_single_quoted_literals(stmt)
        if not COPY_ANY_RE.search(stmt_unquoted):
            continue
        # Locate the first unquoted COPY keyword in `stmt`
        m_copy = COPY_ANY_RE.search(stmt)
        if not m_copy:
            continue
        after_copy = stmt[m_copy.end():]
        after_copy_unquoted = _strip_single_quoted_literals(after_copy)
        if from_kw_re.search(after_copy_unquoted):
            has_from = True
        # Walk TO tokens outside single quotes in strictly O(len(after_copy))
        pos = 0
        alen = len(after_copy)
        while pos < alen:
            c = after_copy[pos]
            if c == "'":
                _, next_pos = _read_sql_single_quoted_literal_at(after_copy, pos)
                pos = next_pos if next_pos > pos else pos + 1
                continue
            m_to = to_kw_re.search(after_copy, pos)
            if not m_to:
                break
            # Skip any single-quoted string starting before m_to.start()
            sq_before = after_copy.find("'", pos, m_to.start())
            if sq_before != -1:
                _, next_pos = _read_sql_single_quoted_literal_at(after_copy, sq_before)
                pos = next_pos if next_pos > sq_before else sq_before + 1
                continue
            dest, next_pos = _read_sql_single_quoted_literal_at(after_copy, m_to.end())
            if dest is None:
                raise EnclaveSecurityError(
                    "Enclave SQL guard requires COPY ... TO target to be a single-quoted string literal"
                )
            targets.append(dest.strip())
            pos = next_pos
    return has_from, targets


def _count_sql_statements(sql_no_comments: str) -> int:
    stripped = _strip_single_quoted_literals(sql_no_comments).strip()
    if not stripped:
        return 0
    parts = [p.strip() for p in stripped.split(";") if p.strip()]
    return len(parts)


def validate_sql_enclave(
    sql: str,
    *,
    allowed_out_dir: pathlib.Path | None = None,
    allow_ddl_dml: bool = False,
) -> None:
    """
    Enforce DuckDB Enclave Safety (INV-31, INV-34).

    Rejects:
      - Remote URI schemes (http://, https://, s3://, gs://, az://, r2://, hf://, ftp://, file://, md:)
      - Extension/database loading (INSTALL, LOAD, ATTACH, DETACH, PRAGMA, CREATE SECRET, EXPORT/IMPORT DATABASE)
      - Comment-obfuscated variants (e.g., IN/**/STALL, LO/**/AD)
      - External file reader functions (read_csv*, read_json*, read_parquet*, glob, getenv, etc.)
      - Disabling enclave guards (SET enable_external_access = true, autoinstall/autoload = true)
      - COPY ... FROM (always blocked)
      - COPY ... TO without explicit allowed_out_dir, or escaping/symlinking outside allowed_out_dir
      - Multi-statement injection and DDL/DML when allow_ddl_dml=False
    """
    if not isinstance(sql, str):
        raise EnclaveSecurityError("SQL must be a string")
    if "\x00" in sql:
        raise EnclaveSecurityError("SQL contains NUL byte")
    max_len = MAX_SQL_BATCH_BYTES if allow_ddl_dml else MAX_SQL_QUERY_BYTES
    encoded_len = len(sql.encode("utf-8"))
    if encoded_len == 0:
        raise EnclaveSecurityError("Empty SQL statement is not allowed")
    if encoded_len > max_len:
        raise EnclaveSecurityError(f"SQL exceeds bounded length limit ({encoded_len} > {max_len} bytes)")

    # Block DuckDB CLI dot-commands (.shell, .read, .open, .load, .output, etc.)
    if CLI_DOT_CMD_RE.search(sql):
        raise EnclaveSecurityError("Enclave SQL guard blocked DuckDB CLI dot-command")

    # Build two quote-aware comment-stripped forms:
    # 1) collapsed ("") catches IN/**/STALL obfuscation
    # 2) spaced (" ") catches COPY/*x*/TO obfuscation
    # Also rejects unclosed quotes/comments and dollar-quoted literals ($tag$...$tag$).
    collapsed = _strip_sql_comments_quote_aware(sql, block_replacement="")
    spaced = _strip_sql_comments_quote_aware(sql, block_replacement=" ") if "/*" in sql else collapsed

    if CLI_DOT_CMD_RE.search(collapsed) or (spaced is not collapsed and CLI_DOT_CMD_RE.search(spaced)):
        raise EnclaveSecurityError("Enclave SQL guard blocked comment-obfuscated DuckDB CLI dot-command")

    # Check remote URI schemes everywhere (including raw string literals!)
    uri_variants = (sql,) if (collapsed == sql and spaced == sql) else ((sql, collapsed) if spaced == collapsed else (sql, collapsed, spaced))
    for variant in uri_variants:
        if "://" in variant or "md:" in variant or "MD:" in variant or "Md:" in variant or "mD:" in variant:
            m_uri = REMOTE_SCHEME_RE.search(variant)
            if m_uri:
                raise EnclaveSecurityError(
                    f"Enclave SQL guard blocked forbidden remote URI scheme: {m_uri.group(0)!r}"
                )

    # Strip single-quoted string literals BEFORE keyword matching on valid SQL,
    # while STILL checking collapsed/spaced unquoted structures so string data
    # like a repo named 'loader' doesn't false-positive, yet INSTALL/LOAD/COPY
    # statements are always caught.
    check_variants = (collapsed,) if spaced == collapsed else (collapsed, spaced)
    for variant in check_variants:
        unquoted = _strip_single_quoted_literals(variant)
        m_kw = FORBIDDEN_SQL_KEYWORD_RE.search(unquoted)
        if m_kw:
            raise EnclaveSecurityError(
                f"Enclave SQL guard blocked forbidden statement/keyword: {m_kw.group(0).strip()!r}"
            )
        m_fn = FORBIDDEN_EXTERNAL_FUNC_RE.search(unquoted)
        if m_fn:
            raise EnclaveSecurityError(
                f"Enclave SQL guard blocked forbidden external function: {m_fn.group(0).strip()!r}"
            )
        m_rscan = FORBIDDEN_REPLACEMENT_SCAN_RE.search(unquoted)
        if m_rscan:
            raise EnclaveSecurityError(
                "Enclave SQL guard blocked string-literal replacement scan in FROM/JOIN"
            )
        for m_set in SET_ANY_KW_RE.finditer(unquoted):
            if SET_ALLOWLIST_AT_RE.match(unquoted, m_set.start()):
                continue
            raise EnclaveSecurityError(
                f"Enclave SQL guard blocked non-allowlisted DuckDB SET directive near offset {m_set.start()}"
            )

        # COPY guard (depth-0 aware so COPY (SELECT ... FROM ...) TO <allowed> works while COPY ... FROM is blocked)
        if COPY_ANY_RE.search(unquoted):
            has_top_from, copy_targets = _extract_copy_direction_and_targets(variant)
            if has_top_from:
                raise EnclaveSecurityError("Enclave SQL guard blocked COPY ... FROM")
            if not copy_targets:
                raise EnclaveSecurityError("Enclave SQL guard blocked unparseable COPY statement")
            for raw_dest in copy_targets:
                if not raw_dest:
                    raise EnclaveSecurityError("Enclave SQL guard blocked COPY TO with empty target")
                if allowed_out_dir is None:
                    raise EnclaveSecurityError(
                        "Enclave SQL guard blocked COPY ... TO without an explicit allowed output directory"
                    )
                if REMOTE_SCHEME_RE.search(raw_dest):
                    raise EnclaveSecurityError("Enclave SQL guard blocked COPY ... TO remote URI")
                dest_path = pathlib.Path(raw_dest)
                if ".." in dest_path.parts:
                    raise EnclaveSecurityError("Enclave SQL guard blocked path traversal ('..') in COPY ... TO")
                allowed_dir_path = pathlib.Path(allowed_out_dir)
                if not dest_path.is_absolute():
                    dest_path = allowed_dir_path / dest_path
                try:
                    assert_no_symlink_path(dest_path, base_dir=allowed_dir_path, check_all_ancestors=True)
                except SymlinkRefusalError as exc:
                    raise EnclaveSecurityError(
                        f"Enclave SQL guard blocked COPY ... TO target outside allowed output directory or symlinked: {exc}"
                    ) from exc

        if not allow_ddl_dml:
            if _count_sql_statements(variant) > 1:
                raise EnclaveSecurityError("Enclave SQL guard blocked multi-statement SQL query")
            m_mut = MUTATING_SQL_RE.search(unquoted)
            if m_mut:
                raise EnclaveSecurityError(
                    f"Enclave SQL guard blocked mutating SQL keyword in read-only query: {m_mut.group(0)!r}"
                )


def _sql_quote_str(value: str | None) -> str:
    """Safely encode a Python string as a DuckDB SQL single-quoted literal."""
    if value is None:
        return "NULL"
    cleaned = str(value).replace("\x00", "").replace("\r", " ").replace("\n", " ")
    # Neutralize remote URI schemes if somehow present in untrusted metadata text
    cleaned = REMOTE_SCHEME_RE.sub("[redacted-uri]/", cleaned)
    return "'" + cleaned.replace("'", "''") + "'"


def _sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return "NULL"
        return repr(value)
    return _sql_quote_str(str(value))


# ---------------------------------------------------------------------------
# Backend Detection & Scrubbed Subprocess Env
# ---------------------------------------------------------------------------


def _scrubbed_cli_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for key in ALLOWED_CLI_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env["DUCKDB_AGENT_MODE"] = "0"
    env.setdefault("LC_ALL", "C")
    return env


def detect_duckdb_backend(
    requested: str = "auto",
    *,
    strict: bool = False,
    _disable_python_module: bool = False,
    _disable_cli_binary: bool = False,
) -> dict[str, Any]:
    """
    Auto-detect available analytics backend:
      1. Python `duckdb` module (preferred when installed)
      2. `duckdb` CLI binary (`shell=False`, scrubbed env)
      3. Pure-Python `json_fallback` (zero hard dependency)
    """
    req = (requested or "auto").strip().lower()
    if req not in BACKENDS:
        raise ValueError(f"Invalid --backend {requested!r}; expected one of {BACKENDS}")

    if req == "json":
        return {
            "requested_backend": req,
            "backend_used": "json_fallback",
            "backend_family": "json",
            "duckdb_driver": None,
            "duckdb_version": None,
            "duckdb_cli_path": None,
            "fallback_reason": None,
        }

    # 1. Try Python `duckdb` module
    if not _disable_python_module:
        try:
            mod = importlib.import_module("duckdb")
            if hasattr(mod, "connect"):
                ver = str(getattr(mod, "__version__", "unknown"))
                return {
                    "requested_backend": req,
                    "backend_used": "duckdb_python",
                    "backend_family": "duckdb",
                    "duckdb_driver": "python",
                    "duckdb_version": ver,
                    "duckdb_cli_path": None,
                    "fallback_reason": None,
                }
        except Exception:
            pass

    # 2. Try `duckdb` CLI binary
    if not _disable_cli_binary:
        cli_path = shutil.which("duckdb", path=os.environ.get("PATH", ""))
        if cli_path:
            try:
                proc = subprocess.run(
                    [cli_path, "--version"],
                    capture_output=True,
                    text=True,
                    env=_scrubbed_cli_env(),
                    timeout=10,
                    check=False,
                    shell=False,
                )
                if proc.returncode == 0:
                    ver = _clean_text(proc.stdout or proc.stderr, default="unknown", max_chars=80)
                    return {
                        "requested_backend": req,
                        "backend_used": "duckdb_cli",
                        "backend_family": "duckdb",
                        "duckdb_driver": "cli",
                        "duckdb_version": ver,
                        "duckdb_cli_path": cli_path,
                        "fallback_reason": None,
                    }
            except (OSError, subprocess.SubprocessError):
                pass

    # 3. Graceful fallback to pure-Python aggregator
    if req == "duckdb" and strict:
        raise BackendUnavailableError(
            "Requested --backend duckdb with --strict-backend, but neither Python 'duckdb' module nor 'duckdb' CLI is installed."
        )

    return {
        "requested_backend": req,
        "backend_used": "json_fallback",
        "backend_family": "json",
        "duckdb_driver": None,
        "duckdb_version": None,
        "duckdb_cli_path": None,
        "fallback_reason": "duckdb_unavailable_fallback_to_json",
    }


# ---------------------------------------------------------------------------
# Telemetry / VIBES / DORA Row Normalization
# ---------------------------------------------------------------------------


def normalize_dataset(
    telemetry: dict[str, Any] | None = None,
    *,
    vibes_data: dict[str, Any] | None = None,
    dora_data: dict[str, Any] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """
    Normalize PaceMaker `raw_telemetry.json`, optional `vibes_correlate.py` payload,
    and optional `dora_ingest.py` payload into deterministic typed row lists matching
    the 5 canonical tables: `repos`, `commits`, `daily_activity`, `vibes_provenance`, `dora_runs`.
    """
    tel = telemetry if isinstance(telemetry, dict) else {}

    # 1. Normalize commits from commit_events
    raw_commits = tel.get("commit_events") if isinstance(tel.get("commit_events"), list) else []
    commits_rows: list[dict[str, Any]] = []
    for idx, ev in enumerate(raw_commits):
        if not isinstance(ev, dict):
            continue
        c_date = _clean_text(ev.get("date"), default="", max_chars=16)
        w_d, m_d, q_d, y_d = _derive_date_parts(c_date)
        week = _clean_text(ev.get("week"), default=w_d, max_chars=16) or w_d
        month = _clean_text(ev.get("month"), default=m_d, max_chars=16) or m_d
        prog_ins = max(0, _safe_int(ev.get("prog_ins"), 0))
        prog_del = max(0, _safe_int(ev.get("prog_del"), 0))
        orch_raw = ev.get("orch")
        if isinstance(orch_raw, list):
            orch_list = sorted({_clean_text(x, max_chars=32) for x in orch_raw if _clean_text(x, max_chars=32)})
        elif isinstance(orch_raw, str) and orch_raw.strip():
            orch_list = sorted({_clean_text(x, max_chars=32) for x in orch_raw.split(",") if _clean_text(x, max_chars=32)})
        else:
            orch_list = []
        commits_rows.append({
            "commit_idx": idx,
            "commit_date": c_date,
            "week": week,
            "month": month,
            "quarter": q_d,
            "year": y_d,
            "repo_name": _clean_text(ev.get("repo") or ev.get("repo_name"), default="unknown", max_chars=120),
            "is_owned": _safe_bool(ev.get("is_owned", True)),
            "is_merge": _safe_bool(ev.get("is_merge", False)),
            "has_ai": _safe_bool(ev.get("has_ai", False)),
            "has_orch": bool(orch_list) or _safe_bool(ev.get("has_orch", False)),
            "orch_markers": ",".join(orch_list),
            "prog_ins": prog_ins,
            "prog_del": prog_del,
            "diff_lines": prog_ins + prog_del,
            "files_touched": max(0, _safe_int(ev.get("files_touched"), 0)),
            "distinct_dirs": max(0, _safe_int(ev.get("distinct_dirs"), 0)),
            "subsystems_count": max(0, _safe_int(ev.get("subsystems_count"), 1 if _safe_int(ev.get("files_touched"), 0) > 0 else 0)),
            "is_vertical_slice": _safe_bool(ev.get("is_vertical_slice", False)),
            "touches_test": _safe_bool(ev.get("touches_test", False)),
            "touches_doc": _safe_bool(ev.get("touches_doc", False)),
            "is_revert": _safe_bool(ev.get("is_revert", False)),
        })

    # 2. Normalize repos (deduped by repo_name; synthesize from commits if missing)
    raw_repos = tel.get("repos") if isinstance(tel.get("repos"), list) else []
    repos_by_name: dict[str, dict[str, Any]] = {}
    for r in raw_repos:
        if not isinstance(r, dict):
            continue
        rname = _clean_text(r.get("display_name") or r.get("repo_name"), default="", max_chars=120)
        if not rname or rname in repos_by_name:
            continue
        repos_by_name[rname] = {
            "repo_name": rname,
            "visibility": _clean_text(r.get("visibility"), default="unknown", max_chars=32).lower(),
            "is_owned": _safe_bool(r.get("is_owned_repo", r.get("is_owned", True))),
            "commits": max(0, _safe_int(r.get("commits"), 0)),
            "prog_ins": max(0, _safe_int(r.get("prog_ins"), 0)),
            "prog_del": max(0, _safe_int(r.get("prog_del"), 0)),
            "code_ins": max(0, _safe_int(r.get("code_ins", r.get("prog_ins", 0)), 0)),
            "ai_co_authored": max(0, _safe_int(r.get("ai_co_authored"), 0)),
            "orch_commits": max(0, _safe_int(r.get("orch_commits"), 0)),
            "test_commits": max(0, _safe_int(r.get("test_commits"), 0)),
            "is_harness_repo": _safe_bool(r.get("is_harness_repo", False)),
            "first_date": _clean_text(r.get("first_date"), default="", max_chars=16),
            "last_date": _clean_text(r.get("last_date"), default="", max_chars=16),
        }

    if not repos_by_name and commits_rows:
        for c in commits_rows:
            rn = c["repo_name"]
            row = repos_by_name.setdefault(rn, {
                "repo_name": rn,
                "visibility": "unknown",
                "is_owned": c["is_owned"],
                "commits": 0,
                "prog_ins": 0,
                "prog_del": 0,
                "code_ins": 0,
                "ai_co_authored": 0,
                "orch_commits": 0,
                "test_commits": 0,
                "is_harness_repo": False,
                "first_date": c["commit_date"],
                "last_date": c["commit_date"],
            })
            row["commits"] += 1
            row["prog_ins"] += c["prog_ins"]
            row["prog_del"] += c["prog_del"]
            row["code_ins"] += c["prog_ins"]
            row["ai_co_authored"] += int(c["has_ai"])
            row["orch_commits"] += int(c["has_orch"])
            row["test_commits"] += int(c["touches_test"])
            if c["has_orch"]:
                row["is_harness_repo"] = True
            if c["commit_date"] and (not row["first_date"] or c["commit_date"] < row["first_date"]):
                row["first_date"] = c["commit_date"]
            if c["commit_date"] and (not row["last_date"] or c["commit_date"] > row["last_date"]):
                row["last_date"] = c["commit_date"]

    repos_rows = sorted(repos_by_name.values(), key=lambda r: (-r["commits"], r["repo_name"]))

    # 3. Normalize daily_activity (deduped by activity_date; synthesize from commits if missing)
    raw_daily = tel.get("daily_series") if isinstance(tel.get("daily_series"), list) else []
    daily_by_date: dict[str, dict[str, Any]] = {}
    for d in raw_daily:
        if not isinstance(d, dict):
            continue
        adate = _clean_text(d.get("date") or d.get("activity_date"), default="", max_chars=16)
        if not adate or adate in daily_by_date:
            continue
        w_d, m_d, q_d, y_d = _derive_date_parts(adate)
        daily_by_date[adate] = {
            "activity_date": adate,
            "week": w_d,
            "month": m_d,
            "quarter": q_d,
            "year": y_d,
            "commits": max(0, _safe_int(d.get("commits"), 0)),
            "prog_ins": max(0, _safe_int(d.get("programming_code_insertions", d.get("prog_ins")), 0)),
            "prog_del": max(0, _safe_int(d.get("programming_code_deletions", d.get("prog_del")), 0)),
            "code_ins": max(0, _safe_int(d.get("code_insertions", d.get("code_ins")), 0)),
            "ai_co_authored": max(0, _safe_int(d.get("ai_co_authored"), 0)),
            "orch_commits": max(0, _safe_int(d.get("orchestration_commits", d.get("orch_commits")), 0)),
            "test_commits": max(0, _safe_int(d.get("test_commits"), 0)),
            "doc_commits": max(0, _safe_int(d.get("doc_commits"), 0)),
            "reverts": max(0, _safe_int(d.get("reverts"), 0)),
            "active_repos_count": max(0, _safe_int(d.get("active_repos_count"), 0)),
            "active_subsystems_count": max(0, _safe_int(d.get("active_subsystems_count"), 0)),
            "median_diff_lines": float(_safe_float_or_none(d.get("median_diff_lines")) or 0.0),
        }

    if not daily_by_date and commits_rows:
        per_day_repos: dict[str, set[str]] = collections.defaultdict(set)
        per_day_diffs: dict[str, list[int]] = collections.defaultdict(list)
        per_day_subs: dict[str, int] = collections.defaultdict(int)
        for c in commits_rows:
            adate = c["commit_date"]
            if not adate:
                continue
            w_d, m_d, q_d, y_d = _derive_date_parts(adate)
            row = daily_by_date.setdefault(adate, {
                "activity_date": adate,
                "week": w_d,
                "month": m_d,
                "quarter": q_d,
                "year": y_d,
                "commits": 0,
                "prog_ins": 0,
                "prog_del": 0,
                "code_ins": 0,
                "ai_co_authored": 0,
                "orch_commits": 0,
                "test_commits": 0,
                "doc_commits": 0,
                "reverts": 0,
                "active_repos_count": 0,
                "active_subsystems_count": 0,
                "median_diff_lines": 0.0,
            })
            row["commits"] += 1
            row["prog_ins"] += c["prog_ins"]
            row["prog_del"] += c["prog_del"]
            row["code_ins"] += c["prog_ins"]
            row["ai_co_authored"] += int(c["has_ai"])
            row["orch_commits"] += int(c["has_orch"])
            row["test_commits"] += int(c["touches_test"])
            row["doc_commits"] += int(c["touches_doc"])
            row["reverts"] += int(c["is_revert"])
            per_day_repos[adate].add(c["repo_name"])
            per_day_subs[adate] = max(per_day_subs[adate], c["subsystems_count"])
            per_day_diffs[adate].append(c["diff_lines"])
        for adate, row in daily_by_date.items():
            row["active_repos_count"] = len(per_day_repos[adate])
            row["active_subsystems_count"] = max(len(per_day_repos[adate]), per_day_subs[adate])
            diffs = sorted(per_day_diffs[adate])
            if diffs:
                mid = len(diffs) // 2
                med = float(diffs[mid]) if len(diffs) % 2 == 1 else (diffs[mid - 1] + diffs[mid]) / 2.0
                row["median_diff_lines"] = round(med, 1)

    daily_rows = sorted(daily_by_date.values(), key=lambda r: r["activity_date"])

    # 4. Normalize vibes_provenance
    v_src = vibes_data
    if v_src is None:
        v_src = tel.get("vibes_provenance") or tel.get("vibes_correlation")
    vibes_rows: list[dict[str, Any]] = []
    if isinstance(v_src, dict):
        v_repos = v_src.get("repos") if isinstance(v_src.get("repos"), list) else []
        for idx, vr in enumerate(v_repos):
            if not isinstance(vr, dict):
                continue
            split = vr.get("ai_vs_human_split") if isinstance(vr.get("ai_vs_human_split"), dict) else {}
            rw = vr.get("rework_churn") if isinstance(vr.get("rework_churn"), dict) else {}
            vc = vr.get("velocity_and_craft") if isinstance(vr.get("velocity_and_craft"), dict) else {}
            models = vr.get("model_tool_breakdown") if isinstance(vr.get("model_tool_breakdown"), list) else []
            prov_counts = vr.get("provenance_counts") if isinstance(vr.get("provenance_counts"), dict) else {}

            top_tool = ""
            top_model = ""
            if models and isinstance(models[0], dict):
                top_tool = _clean_text(models[0].get("tool_name"), default="", max_chars=64)
                top_model = _clean_text(models[0].get("model_name"), default="", max_chars=64)
            else:
                top_tool = _clean_text(vr.get("primary_tool"), default="", max_chars=64)
                top_model = _clean_text(vr.get("primary_model"), default="", max_chars=64)

            def _rw_rate(win_key: str, cohort: str, fallback_key: str) -> float | None:
                wb = rw.get(win_key) if isinstance(rw.get(win_key), dict) else {}
                cb = wb.get(cohort) if isinstance(wb.get(cohort), dict) else {}
                val = cb.get("rework_rate_pct")
                if val is None:
                    val = vr.get(fallback_key)
                return _safe_float_or_none(val)

            v_vc = vc.get("vibes_attested") if isinstance(vc.get("vibes_attested"), dict) else {}
            h_vc = vc.get("human_only") if isinstance(vc.get("human_only"), dict) else {}

            vibes_rows.append({
                "row_id": idx,
                "repo_name": _clean_text(vr.get("display_name") or vr.get("repo_name"), default=f"repo-{idx}", max_chars=120),
                "status": _clean_text(vr.get("status"), default="not_present", max_chars=32).lower(),
                "total_commits": max(0, _safe_int(split.get("total_commits", vr.get("total_commits")), 0)),
                "vibes_attested_commits": max(0, _safe_int(split.get("vibes_attested_commits", vr.get("vibes_commits")), 0)),
                "trailer_only_commits": max(0, _safe_int(split.get("trailer_only_commits", vr.get("trailer_only_commits")), 0)),
                "human_only_commits": max(0, _safe_int(split.get("human_only_commits", vr.get("human_commits")), 0)),
                "vibes_attested_line_spans": max(0, _safe_int(split.get("vibes_attested_line_spans", vr.get("vibes_attested_line_spans")), 0)),
                "vibes_attested_unique_lines": max(0, _safe_int(split.get("vibes_attested_unique_lines", vr.get("vibes_lines")), 0)),
                "vibes_rework_7d_pct": _rw_rate("7d", "vibes_attested", "rework_7d_vibes_pct"),
                "human_rework_7d_pct": _rw_rate("7d", "human_only", "rework_7d_human_pct"),
                "vibes_rework_14d_pct": _rw_rate("14d", "vibes_attested", "rework_14d_vibes_pct"),
                "human_rework_14d_pct": _rw_rate("14d", "human_only", "rework_14d_human_pct"),
                "vibes_rework_30d_pct": _rw_rate("30d", "vibes_attested", "rework_30d_vibes_pct"),
                "human_rework_30d_pct": _rw_rate("30d", "human_only", "rework_30d_human_pct"),
                "vibes_test_co_commit_pct": _safe_float_or_none(v_vc.get("test_co_commit_pct", vr.get("vibes_test_co_commit_pct"))),
                "human_test_co_commit_pct": _safe_float_or_none(h_vc.get("test_co_commit_pct", vr.get("human_test_co_commit_pct"))),
                "primary_tool": top_tool,
                "primary_model": top_model,
                "sessions": max(0, _safe_int(prov_counts.get("sessions", vr.get("sessions")), 0)),
            })

    # 5. Normalize dora_runs
    d_src = dora_data
    if d_src is None:
        d_src = tel.get("dora_metrics") or tel.get("dora_runs")
    dora_rows: list[dict[str, Any]] = []
    if isinstance(d_src, dict):
        d_repos = d_src.get("repos") if isinstance(d_src.get("repos"), list) else []
        for idx, dr in enumerate(d_repos):
            if not isinstance(dr, dict):
                continue
            df = dr.get("deployment_frequency") if isinstance(dr.get("deployment_frequency"), dict) else {}
            cfr = dr.get("change_failure_rate") if isinstance(dr.get("change_failure_rate"), dict) else {}
            prm = dr.get("pr_metrics") if isinstance(dr.get("pr_metrics"), dict) else {}
            ci = dr.get("ci_reliability") if isinstance(dr.get("ci_reliability"), dict) else {}
            rt = prm.get("review_turnaround_hours") if isinstance(prm.get("review_turnaround_hours"), dict) else {}
            ttm = prm.get("time_to_merge_hours") if isinstance(prm.get("time_to_merge_hours"), dict) else {}
            lt = prm.get("lead_time_for_changes_hours") if isinstance(prm.get("lead_time_for_changes_hours"), dict) else {}

            dora_rows.append({
                "row_id": idx,
                "repo_name": _clean_text(dr.get("display_name") or dr.get("repo_name") or dr.get("repo"), default=f"repo-{idx}", max_chars=120),
                "provider": _clean_text(dr.get("provider"), default="unknown", max_chars=32).lower(),
                "status": _clean_text(dr.get("status"), default="ok", max_chars=32).lower(),
                "dora_band": _clean_text(df.get("dora_band", dr.get("dora_band")), default="insufficient_data", max_chars=32).lower(),
                "total_deployments": max(0, _safe_int(df.get("total_deployments", dr.get("total_deployments")), 0)),
                "deployments_per_active_week": float(_safe_float_or_none(df.get("deployments_per_active_week", dr.get("deployments_per_active_week"))) or 0.0),
                "failed_incidents": max(0, _safe_int(cfr.get("failed_incidents", dr.get("failed_incidents")), 0)),
                "cfr_pct": _safe_float_or_none(cfr.get("cfr_pct", dr.get("cfr_pct"))),
                "pr_count": max(0, _safe_int(prm.get("merged_prs", prm.get("total_prs", dr.get("pr_count"))), 0)),
                "review_turnaround_median_h": _safe_float_or_none(rt.get("median", dr.get("review_turnaround_median_h"))),
                "time_to_merge_median_h": _safe_float_or_none(ttm.get("median", dr.get("time_to_merge_median_h"))),
                "lead_time_median_h": _safe_float_or_none(lt.get("median", dr.get("lead_time_median_h"))),
                "ci_runs_total": max(0, _safe_int(ci.get("total_runs", dr.get("ci_runs_total")), 0)),
                "retried_runs": max(0, _safe_int(ci.get("retried_runs", dr.get("retried_runs")), 0)),
                "flake_rate_pct": _safe_float_or_none(ci.get("flake_rate_pct", dr.get("flake_rate_pct"))),
                "rerun_rate_pct": _safe_float_or_none(ci.get("rerun_rate_pct", dr.get("rerun_rate_pct"))),
            })

    return {
        "repos": repos_rows,
        "commits": commits_rows,
        "daily_activity": daily_rows,
        "vibes_provenance": vibes_rows,
        "dora_runs": dora_rows,
    }


# ---------------------------------------------------------------------------
# Window Resolution Helpers (QoQ / YoY / MoM / SoS)
# ---------------------------------------------------------------------------


def _quarter_bounds(year: int, q: int) -> tuple[datetime.date, datetime.date]:
    start_month = (q - 1) * 3 + 1
    end_month = start_month + 2
    last_day = calendar.monthrange(year, end_month)[1]
    return datetime.date(year, start_month, 1), datetime.date(year, end_month, last_day)


def _month_bounds(year: int, month: int) -> tuple[datetime.date, datetime.date]:
    last_day = calendar.monthrange(year, month)[1]
    return datetime.date(year, month, 1), datetime.date(year, month, last_day)


def _shift_year_safe(d: datetime.date, delta_years: int) -> datetime.date:
    target_year = d.year + delta_years
    max_day = calendar.monthrange(target_year, d.month)[1]
    return datetime.date(target_year, d.month, min(d.day, max_day))


def resolve_window_delta_bounds(
    min_date_str: str | None,
    max_date_str: str | None,
    *,
    period: str = "auto",
    since: str | None = None,
    until: str | None = None,
    prior_since: str | None = None,
    prior_until: str | None = None,
) -> dict[str, Any]:
    """Deterministically resolve (current_since, current_until) and (prior_since, prior_until)."""
    mode = (period or "auto").strip().lower()
    if mode not in PERIOD_MODES:
        raise ValueError(f"Invalid --period {period!r}; expected one of {PERIOD_MODES}")

    v_since = _validate_iso_date(since, label="--since")
    v_until = _validate_iso_date(until, label="--until")
    v_psince = _validate_iso_date(prior_since, label="--prior-since")
    v_puntil = _validate_iso_date(prior_until, label="--prior-until")

    if not max_date_str and not (v_since and v_until):
        return {
            "period_mode": mode,
            "current_since": None,
            "current_until": None,
            "prior_since": None,
            "prior_until": None,
            "has_bounds": False,
        }

    anchor_end = datetime.date.fromisoformat(v_until or max_date_str)
    anchor_start = datetime.date.fromisoformat(v_since or min_date_str or max_date_str)

    if v_since and v_until:
        cur_s = datetime.date.fromisoformat(v_since)
        cur_e = datetime.date.fromisoformat(v_until)
        if cur_s > cur_e:
            raise ValueError(f"--since ({v_since}) cannot be after --until ({v_until})")
        if v_psince and v_puntil:
            pri_s = datetime.date.fromisoformat(v_psince)
            pri_e = datetime.date.fromisoformat(v_puntil)
            if pri_s > pri_e:
                raise ValueError(f"--prior-since ({v_psince}) cannot be after --prior-until ({v_puntil})")
        elif mode == "yoy":
            pri_s = _shift_year_safe(cur_s, -1)
            pri_e = _shift_year_safe(cur_e, -1)
        else:
            span_days = (cur_e - cur_s).days + 1
            pri_e = cur_s - datetime.timedelta(days=1)
            pri_s = pri_e - datetime.timedelta(days=span_days - 1)
        eff_mode = mode if mode != "auto" else "custom"
    else:
        eff_mode = mode
        if eff_mode == "auto":
            span = (anchor_end - anchor_start).days + 1
            if span >= 365:
                eff_mode = "yoy"
            elif span >= 90:
                eff_mode = "qoq"
            elif span >= 28:
                eff_mode = "mom"
            else:
                eff_mode = "sos"

        if eff_mode == "qoq":
            q = ((anchor_end.month - 1) // 3) + 1
            cur_s, cur_e = _quarter_bounds(anchor_end.year, q)
            pq_y, pq = (anchor_end.year - 1, 4) if q == 1 else (anchor_end.year, q - 1)
            pri_s, pri_e = _quarter_bounds(pq_y, pq)
        elif eff_mode == "yoy":
            cur_s = datetime.date(anchor_end.year, 1, 1)
            cur_e = datetime.date(anchor_end.year, 12, 31)
            pri_s = datetime.date(anchor_end.year - 1, 1, 1)
            pri_e = datetime.date(anchor_end.year - 1, 12, 31)
        elif eff_mode == "mom":
            cur_s, cur_e = _month_bounds(anchor_end.year, anchor_end.month)
            pm_y, pm = (anchor_end.year - 1, 12) if anchor_end.month == 1 else (anchor_end.year, anchor_end.month - 1)
            pri_s, pri_e = _month_bounds(pm_y, pm)
        else:  # sos (14-day sprint-over-sprint)
            cur_e = anchor_end
            cur_s = cur_e - datetime.timedelta(days=13)
            pri_e = cur_s - datetime.timedelta(days=1)
            pri_s = pri_e - datetime.timedelta(days=13)

        if v_psince and v_puntil:
            pri_s = datetime.date.fromisoformat(v_psince)
            pri_e = datetime.date.fromisoformat(v_puntil)

    return {
        "period_mode": eff_mode,
        "current_since": cur_s.isoformat(),
        "current_until": cur_e.isoformat(),
        "prior_since": pri_s.isoformat(),
        "prior_until": pri_e.isoformat(),
        "has_bounds": True,
    }


# ---------------------------------------------------------------------------
# Shared Numeric Finalizers (Guarantees 100% Parity Across DuckDB & JSON)
# ---------------------------------------------------------------------------


def _pct(num: int | float, den: int | float) -> float:
    if not den:
        return 0.0
    return round(100.0 * float(num) / float(den), 2)


def _ratio_or_none(num: float, den: float) -> float | None:
    if den <= 0:
        return None
    return round(float(num) / float(den), 3)


def _delta_pct_or_none(cur: float, pri: float) -> float | None:
    if pri == 0:
        return None
    return round(100.0 * (float(cur) - float(pri)) / abs(float(pri)), 2)


def _weighted_avg_or_none(weighted_sum: float | None, weight_total: int) -> float | None:
    if weighted_sum is None or weight_total <= 0:
        return None
    return round(float(weighted_sum) / float(weight_total), 2)


def _finalize_summary(
    repo_agg: dict[str, Any],
    commit_agg: dict[str, Any],
    daily_agg: dict[str, Any],
    vibes_agg: dict[str, Any],
    dora_agg: dict[str, Any],
    top_repos: list[dict[str, Any]],
) -> dict[str, Any]:
    commits_total = _safe_int(commit_agg.get("commits_total"), 0)
    merge_commits = _safe_int(commit_agg.get("merge_commits"), 0)
    active_days = _safe_int(commit_agg.get("active_days"), 0)
    prog_ins = _safe_int(commit_agg.get("prog_ins"), 0)
    prog_del = _safe_int(commit_agg.get("prog_del"), 0)
    ai_commits = _safe_int(commit_agg.get("ai_commits"), 0)
    orch_commits = _safe_int(commit_agg.get("orch_commits"), 0)
    test_commits = _safe_int(commit_agg.get("test_commits"), 0)
    revert_commits = _safe_int(commit_agg.get("revert_commits"), 0)
    vslice_commits = _safe_int(commit_agg.get("vertical_slice_commits"), 0)
    sum_commit_subs = _safe_int(commit_agg.get("sum_subsystems_count"), 0)

    daily_days = _safe_int(daily_agg.get("days_count"), 0)
    sum_daily_repos = _safe_int(daily_agg.get("sum_active_repos"), 0)
    max_daily_repos = _safe_int(daily_agg.get("max_active_repos"), 0)
    sum_daily_subs = _safe_int(daily_agg.get("sum_active_subsystems"), 0)
    max_daily_subs = _safe_int(daily_agg.get("max_active_subsystems"), 0)

    formatted_top_repos = [
        {
            "repo_name": str(r.get("repo_name", "")),
            "visibility": str(r.get("visibility", "unknown")),
            "commits": _safe_int(r.get("commits"), 0),
            "prog_ins": _safe_int(r.get("prog_ins"), 0),
            "prog_del": _safe_int(r.get("prog_del"), 0),
            "test_commits": _safe_int(r.get("test_commits"), 0),
            "is_harness_repo": _safe_bool(r.get("is_harness_repo", False)),
        }
        for r in top_repos
    ]

    return {
        "repos_total": _safe_int(repo_agg.get("repos_total"), 0),
        "owned_repos": _safe_int(repo_agg.get("owned_repos"), 0),
        "harness_repos": _safe_int(repo_agg.get("harness_repos"), 0),
        "commits_total": commits_total,
        "non_merge_commits": commits_total - merge_commits,
        "merge_commits": merge_commits,
        "active_days": active_days,
        "commits_per_active_day": round(commits_total / active_days, 2) if active_days else 0.0,
        "prog_ins": prog_ins,
        "prog_del": prog_del,
        "prog_net_lines": prog_ins - prog_del,
        "ai_co_authored_commits": ai_commits,
        "ai_co_authored_pct": _pct(ai_commits, commits_total),
        "orch_commits": orch_commits,
        "test_commits": test_commits,
        "test_touching_pct": _pct(test_commits, commits_total),
        "revert_commits": revert_commits,
        "revert_rate_pct": _pct(revert_commits, commits_total),
        "vertical_slice_commits": vslice_commits,
        "vertical_slice_pct": _pct(vslice_commits, commits_total),
        "subsystem_concurrency": {
            "active_days_observed": daily_days,
            "avg_active_repos_per_day": round(sum_daily_repos / daily_days, 2) if daily_days else 0.0,
            "max_active_repos_per_day": max_daily_repos,
            "avg_active_subsystems_per_day": round(sum_daily_subs / daily_days, 2) if daily_days else 0.0,
            "max_active_subsystems_per_day": max_daily_subs,
            "avg_subsystems_per_commit": round(sum_commit_subs / commits_total, 2) if commits_total else 0.0,
        },
        "date_start": commit_agg.get("date_start") or None,
        "date_end": commit_agg.get("date_end") or None,
        "vibes": {
            "repos_total": _safe_int(vibes_agg.get("repos_total"), 0),
            "repos_correlated": _safe_int(vibes_agg.get("repos_correlated"), 0),
            "vibes_attested_commits": _safe_int(vibes_agg.get("vibes_attested_commits"), 0),
            "vibes_attested_unique_lines": _safe_int(vibes_agg.get("vibes_attested_unique_lines"), 0),
        },
        "dora": {
            "repos_count": _safe_int(dora_agg.get("repos_count"), 0),
            "total_deployments": _safe_int(dora_agg.get("total_deployments"), 0),
            "failed_incidents": _safe_int(dora_agg.get("failed_incidents"), 0),
            "ci_runs_total": _safe_int(dora_agg.get("ci_runs_total"), 0),
            "retried_runs": _safe_int(dora_agg.get("retried_runs"), 0),
        },
        "top_repos": formatted_top_repos,
    }


def _finalize_hotspot_repo_row(r: dict[str, Any]) -> dict[str, Any]:
    commits = _safe_int(r.get("commits"), 0)
    prog_ins = _safe_int(r.get("prog_ins"), 0)
    prog_del = _safe_int(r.get("prog_del"), 0)
    total_churn = prog_ins + prog_del
    test_commits = _safe_int(r.get("test_commits"), 0)
    revert_commits = _safe_int(r.get("revert_commits"), 0)
    sum_subs = _safe_int(r.get("sum_subsystems_count"), 0)
    return {
        "repo_name": str(r.get("repo_name", "")),
        "commits": commits,
        "active_days": _safe_int(r.get("active_days"), 0),
        "prog_ins": prog_ins,
        "prog_del": prog_del,
        "total_churn": total_churn,
        "avg_diff_lines": round(total_churn / commits, 2) if commits else 0.0,
        "test_touching_pct": _pct(test_commits, commits),
        "revert_commits": revert_commits,
        "revert_rate_pct": _pct(revert_commits, commits),
        "avg_subsystems_per_commit": round(sum_subs / commits, 2) if commits else 0.0,
    }


def _finalize_window_bucket(commit_agg: dict[str, Any], daily_agg: dict[str, Any]) -> dict[str, Any]:
    commits = _safe_int(commit_agg.get("commits"), 0)
    active_days = _safe_int(commit_agg.get("active_days"), 0)
    prog_ins = _safe_int(commit_agg.get("prog_ins"), 0)
    prog_del = _safe_int(commit_agg.get("prog_del"), 0)
    active_repos = _safe_int(commit_agg.get("active_repos"), 0)
    test_commits = _safe_int(commit_agg.get("test_commits"), 0)
    revert_commits = _safe_int(commit_agg.get("revert_commits"), 0)
    ai_commits = _safe_int(commit_agg.get("ai_commits"), 0)

    days_obs = _safe_int(daily_agg.get("days_count"), 0)
    sum_subs = _safe_int(daily_agg.get("sum_active_subsystems"), 0)
    return {
        "commits": commits,
        "active_days": active_days,
        "commits_per_active_day": round(commits / active_days, 2) if active_days else 0.0,
        "prog_ins": prog_ins,
        "prog_del": prog_del,
        "prog_net_lines": prog_ins - prog_del,
        "active_repos": active_repos,
        "avg_active_subsystems_per_day": round(sum_subs / days_obs, 2) if days_obs else 0.0,
        "test_touching_pct": _pct(test_commits, commits),
        "revert_rate_pct": _pct(revert_commits, commits),
        "ai_co_authored_pct": _pct(ai_commits, commits),
    }


def _finalize_window_delta(
    bounds: dict[str, Any],
    cur_commit_agg: dict[str, Any],
    cur_daily_agg: dict[str, Any],
    pri_commit_agg: dict[str, Any],
    pri_daily_agg: dict[str, Any],
) -> dict[str, Any]:
    current = _finalize_window_bucket(cur_commit_agg, cur_daily_agg)
    prior = _finalize_window_bucket(pri_commit_agg, pri_daily_agg)
    return {
        "period_mode": bounds["period_mode"],
        "current_window": {"since": bounds["current_since"], "until": bounds["current_until"]},
        "prior_window": {"since": bounds["prior_since"], "until": bounds["prior_until"]},
        "current": current,
        "prior": prior,
        "deltas": {
            "commits_delta": current["commits"] - prior["commits"],
            "commits_delta_pct": _delta_pct_or_none(current["commits"], prior["commits"]),
            "commits_per_active_day_ratio": _ratio_or_none(
                current["commits_per_active_day"], prior["commits_per_active_day"]
            ),
            "prog_ins_delta": current["prog_ins"] - prior["prog_ins"],
            "prog_ins_delta_pct": _delta_pct_or_none(current["prog_ins"], prior["prog_ins"]),
            "active_repos_delta": current["active_repos"] - prior["active_repos"],
            "test_touching_pts_delta": round(current["test_touching_pct"] - prior["test_touching_pct"], 2),
            "revert_rate_pts_delta": round(current["revert_rate_pct"] - prior["revert_rate_pct"], 2),
        },
    }


def _finalize_vibes_split(
    agg: dict[str, Any],
    tool_model_rows: list[dict[str, Any]],
    top_vibes_repos: list[dict[str, Any]],
) -> dict[str, Any]:
    total_commits = _safe_int(agg.get("total_commits"), 0)
    vibes_commits = _safe_int(agg.get("vibes_attested_commits"), 0)
    trailer_only = _safe_int(agg.get("trailer_only_commits"), 0)
    human_only = _safe_int(agg.get("human_only_commits"), 0)

    v_rw7 = _weighted_avg_or_none(_safe_float_or_none(agg.get("w_v_rw7")), _safe_int(agg.get("d_v_rw7"), 0))
    h_rw7 = _weighted_avg_or_none(_safe_float_or_none(agg.get("w_h_rw7")), _safe_int(agg.get("d_h_rw7"), 0))
    v_rw14 = _weighted_avg_or_none(_safe_float_or_none(agg.get("w_v_rw14")), _safe_int(agg.get("d_v_rw14"), 0))
    h_rw14 = _weighted_avg_or_none(_safe_float_or_none(agg.get("w_h_rw14")), _safe_int(agg.get("d_h_rw14"), 0))
    v_rw30 = _weighted_avg_or_none(_safe_float_or_none(agg.get("w_v_rw30")), _safe_int(agg.get("d_v_rw30"), 0))
    h_rw30 = _weighted_avg_or_none(_safe_float_or_none(agg.get("w_h_rw30")), _safe_int(agg.get("d_h_rw30"), 0))
    v_test = _weighted_avg_or_none(_safe_float_or_none(agg.get("w_v_test")), _safe_int(agg.get("d_v_test"), 0))
    h_test = _weighted_avg_or_none(_safe_float_or_none(agg.get("w_h_test")), _safe_int(agg.get("d_h_test"), 0))

    delta_14d = round(v_rw14 - h_rw14, 2) if (v_rw14 is not None and h_rw14 is not None) else None

    return {
        "repos_total": _safe_int(agg.get("repos_total"), 0),
        "repos_correlated": _safe_int(agg.get("repos_correlated"), 0),
        "total_commits": total_commits,
        "vibes_attested_commits": vibes_commits,
        "vibes_attested_commit_pct": _pct(vibes_commits, total_commits),
        "trailer_only_commits": trailer_only,
        "human_only_commits": human_only,
        "vibes_attested_line_spans": _safe_int(agg.get("vibes_attested_line_spans"), 0),
        "vibes_attested_unique_lines": _safe_int(agg.get("vibes_attested_unique_lines"), 0),
        "weighted_vibes_rework_7d_pct": v_rw7,
        "weighted_human_rework_7d_pct": h_rw7,
        "weighted_vibes_rework_14d_pct": v_rw14,
        "weighted_human_rework_14d_pct": h_rw14,
        "delta_rework_14d_pct": delta_14d,
        "weighted_vibes_rework_30d_pct": v_rw30,
        "weighted_human_rework_30d_pct": h_rw30,
        "weighted_vibes_test_co_commit_pct": v_test,
        "weighted_human_test_co_commit_pct": h_test,
        "by_tool_model": [
            {
                "primary_tool": str(r.get("primary_tool") or "unknown"),
                "primary_model": str(r.get("primary_model") or "unknown"),
                "repos": _safe_int(r.get("repos"), 0),
                "sessions": _safe_int(r.get("sessions"), 0),
                "vibes_attested_commits": _safe_int(r.get("vibes_attested_commits"), 0),
                "vibes_attested_unique_lines": _safe_int(r.get("vibes_attested_unique_lines"), 0),
            }
            for r in tool_model_rows
        ],
        "top_vibes_repos": [
            {
                "repo_name": str(r.get("repo_name", "")),
                "status": str(r.get("status", "not_present")),
                "total_commits": _safe_int(r.get("total_commits"), 0),
                "vibes_attested_commits": _safe_int(r.get("vibes_attested_commits"), 0),
                "human_only_commits": _safe_int(r.get("human_only_commits"), 0),
                "vibes_attested_unique_lines": _safe_int(r.get("vibes_attested_unique_lines"), 0),
                "vibes_rework_14d_pct": _safe_float_or_none(r.get("vibes_rework_14d_pct")),
                "human_rework_14d_pct": _safe_float_or_none(r.get("human_rework_14d_pct")),
            }
            for r in top_vibes_repos
        ],
    }


# ---------------------------------------------------------------------------
# Static Parameterized SQL Templates (DuckDB Python & CLI)
# ---------------------------------------------------------------------------

SQL_SUMMARY_REPOS = """
SELECT
    CAST(COUNT(*) AS BIGINT) AS repos_total,
    CAST(COALESCE(SUM(CASE WHEN is_owned THEN 1 ELSE 0 END), 0) AS BIGINT) AS owned_repos,
    CAST(COALESCE(SUM(CASE WHEN is_harness_repo THEN 1 ELSE 0 END), 0) AS BIGINT) AS harness_repos
FROM repos
""".strip()

SQL_SUMMARY_COMMITS = """
SELECT
    CAST(COUNT(*) AS BIGINT) AS commits_total,
    CAST(COALESCE(SUM(CASE WHEN is_merge THEN 1 ELSE 0 END), 0) AS BIGINT) AS merge_commits,
    CAST(COUNT(DISTINCT CASE WHEN commit_date <> '' THEN commit_date END) AS BIGINT) AS active_days,
    CAST(COALESCE(SUM(prog_ins), 0) AS BIGINT) AS prog_ins,
    CAST(COALESCE(SUM(prog_del), 0) AS BIGINT) AS prog_del,
    CAST(COALESCE(SUM(CASE WHEN has_ai THEN 1 ELSE 0 END), 0) AS BIGINT) AS ai_commits,
    CAST(COALESCE(SUM(CASE WHEN has_orch THEN 1 ELSE 0 END), 0) AS BIGINT) AS orch_commits,
    CAST(COALESCE(SUM(CASE WHEN touches_test THEN 1 ELSE 0 END), 0) AS BIGINT) AS test_commits,
    CAST(COALESCE(SUM(CASE WHEN is_revert THEN 1 ELSE 0 END), 0) AS BIGINT) AS revert_commits,
    CAST(COALESCE(SUM(CASE WHEN is_vertical_slice THEN 1 ELSE 0 END), 0) AS BIGINT) AS vertical_slice_commits,
    CAST(COALESCE(SUM(subsystems_count), 0) AS BIGINT) AS sum_subsystems_count,
    MIN(CASE WHEN commit_date <> '' THEN commit_date END) AS date_start,
    MAX(CASE WHEN commit_date <> '' THEN commit_date END) AS date_end
FROM commits
""".strip()

SQL_SUMMARY_DAILY = """
SELECT
    CAST(COUNT(*) AS BIGINT) AS days_count,
    CAST(COALESCE(SUM(active_repos_count), 0) AS BIGINT) AS sum_active_repos,
    CAST(COALESCE(MAX(active_repos_count), 0) AS BIGINT) AS max_active_repos,
    CAST(COALESCE(SUM(active_subsystems_count), 0) AS BIGINT) AS sum_active_subsystems,
    CAST(COALESCE(MAX(active_subsystems_count), 0) AS BIGINT) AS max_active_subsystems
FROM daily_activity
""".strip()

SQL_SUMMARY_VIBES = """
SELECT
    CAST(COUNT(*) AS BIGINT) AS repos_total,
    CAST(COALESCE(SUM(CASE WHEN status = 'correlated' THEN 1 ELSE 0 END), 0) AS BIGINT) AS repos_correlated,
    CAST(COALESCE(SUM(vibes_attested_commits), 0) AS BIGINT) AS vibes_attested_commits,
    CAST(COALESCE(SUM(vibes_attested_unique_lines), 0) AS BIGINT) AS vibes_attested_unique_lines
FROM vibes_provenance
""".strip()

SQL_SUMMARY_DORA = """
SELECT
    CAST(COUNT(*) AS BIGINT) AS repos_count,
    CAST(COALESCE(SUM(total_deployments), 0) AS BIGINT) AS total_deployments,
    CAST(COALESCE(SUM(failed_incidents), 0) AS BIGINT) AS failed_incidents,
    CAST(COALESCE(SUM(ci_runs_total), 0) AS BIGINT) AS ci_runs_total,
    CAST(COALESCE(SUM(retried_runs), 0) AS BIGINT) AS retried_runs
FROM dora_runs
""".strip()

SQL_TOP_REPOS_TEMPLATE = """
SELECT
    repo_name,
    visibility,
    CAST(commits AS BIGINT) AS commits,
    CAST(prog_ins AS BIGINT) AS prog_ins,
    CAST(prog_del AS BIGINT) AS prog_del,
    CAST(test_commits AS BIGINT) AS test_commits,
    is_harness_repo
FROM repos
ORDER BY commits DESC, prog_ins DESC, repo_name ASC
LIMIT {limit}
""".strip()

SQL_HOTSPOTS_BY_CHURN_TEMPLATE = """
SELECT
    repo_name,
    CAST(COUNT(*) AS BIGINT) AS commits,
    CAST(COUNT(DISTINCT CASE WHEN commit_date <> '' THEN commit_date END) AS BIGINT) AS active_days,
    CAST(COALESCE(SUM(prog_ins), 0) AS BIGINT) AS prog_ins,
    CAST(COALESCE(SUM(prog_del), 0) AS BIGINT) AS prog_del,
    CAST(COALESCE(SUM(CASE WHEN touches_test THEN 1 ELSE 0 END), 0) AS BIGINT) AS test_commits,
    CAST(COALESCE(SUM(CASE WHEN is_revert THEN 1 ELSE 0 END), 0) AS BIGINT) AS revert_commits,
    CAST(COALESCE(SUM(subsystems_count), 0) AS BIGINT) AS sum_subsystems_count
FROM commits
GROUP BY repo_name
ORDER BY (COALESCE(SUM(prog_ins), 0) + COALESCE(SUM(prog_del), 0)) DESC, COUNT(*) DESC, repo_name ASC
LIMIT {limit}
""".strip()

SQL_HOTSPOTS_BY_COMMITS_TEMPLATE = """
SELECT
    repo_name,
    CAST(COUNT(*) AS BIGINT) AS commits,
    CAST(COUNT(DISTINCT CASE WHEN commit_date <> '' THEN commit_date END) AS BIGINT) AS active_days,
    CAST(COALESCE(SUM(prog_ins), 0) AS BIGINT) AS prog_ins,
    CAST(COALESCE(SUM(prog_del), 0) AS BIGINT) AS prog_del,
    CAST(COALESCE(SUM(CASE WHEN touches_test THEN 1 ELSE 0 END), 0) AS BIGINT) AS test_commits,
    CAST(COALESCE(SUM(CASE WHEN is_revert THEN 1 ELSE 0 END), 0) AS BIGINT) AS revert_commits,
    CAST(COALESCE(SUM(subsystems_count), 0) AS BIGINT) AS sum_subsystems_count
FROM commits
GROUP BY repo_name
ORDER BY COUNT(*) DESC, (COALESCE(SUM(prog_ins), 0) + COALESCE(SUM(prog_del), 0)) DESC, repo_name ASC
LIMIT {limit}
""".strip()

SQL_PEAK_CONCURRENCY_DAYS_TEMPLATE = """
SELECT
    activity_date,
    CAST(commits AS BIGINT) AS commits,
    CAST(active_repos_count AS BIGINT) AS active_repos_count,
    CAST(active_subsystems_count AS BIGINT) AS active_subsystems_count,
    CAST(prog_ins AS BIGINT) AS prog_ins,
    CAST(prog_del AS BIGINT) AS prog_del
FROM daily_activity
ORDER BY active_subsystems_count DESC, active_repos_count DESC, commits DESC, activity_date ASC
LIMIT {limit}
""".strip()

SQL_DATE_BOUNDS = """
SELECT
    MIN(CASE WHEN commit_date <> '' THEN commit_date END) AS min_date,
    MAX(CASE WHEN commit_date <> '' THEN commit_date END) AS max_date
FROM commits
""".strip()

SQL_WINDOW_COMMITS_PARAM = """
SELECT
    CAST(COUNT(*) AS BIGINT) AS commits,
    CAST(COUNT(DISTINCT CASE WHEN commit_date <> '' THEN commit_date END) AS BIGINT) AS active_days,
    CAST(COALESCE(SUM(prog_ins), 0) AS BIGINT) AS prog_ins,
    CAST(COALESCE(SUM(prog_del), 0) AS BIGINT) AS prog_del,
    CAST(COUNT(DISTINCT repo_name) AS BIGINT) AS active_repos,
    CAST(COALESCE(SUM(CASE WHEN touches_test THEN 1 ELSE 0 END), 0) AS BIGINT) AS test_commits,
    CAST(COALESCE(SUM(CASE WHEN is_revert THEN 1 ELSE 0 END), 0) AS BIGINT) AS revert_commits,
    CAST(COALESCE(SUM(CASE WHEN has_ai THEN 1 ELSE 0 END), 0) AS BIGINT) AS ai_commits
FROM commits
WHERE commit_date >= {since_expr} AND commit_date <= {until_expr}
""".strip()

SQL_WINDOW_DAILY_PARAM = """
SELECT
    CAST(COUNT(*) AS BIGINT) AS days_count,
    CAST(COALESCE(SUM(active_subsystems_count), 0) AS BIGINT) AS sum_active_subsystems
FROM daily_activity
WHERE activity_date >= {since_expr} AND activity_date <= {until_expr}
""".strip()

SQL_VIBES_AGG = """
SELECT
    CAST(COUNT(*) AS BIGINT) AS repos_total,
    CAST(COALESCE(SUM(CASE WHEN status = 'correlated' THEN 1 ELSE 0 END), 0) AS BIGINT) AS repos_correlated,
    CAST(COALESCE(SUM(total_commits), 0) AS BIGINT) AS total_commits,
    CAST(COALESCE(SUM(vibes_attested_commits), 0) AS BIGINT) AS vibes_attested_commits,
    CAST(COALESCE(SUM(trailer_only_commits), 0) AS BIGINT) AS trailer_only_commits,
    CAST(COALESCE(SUM(human_only_commits), 0) AS BIGINT) AS human_only_commits,
    CAST(COALESCE(SUM(vibes_attested_line_spans), 0) AS BIGINT) AS vibes_attested_line_spans,
    CAST(COALESCE(SUM(vibes_attested_unique_lines), 0) AS BIGINT) AS vibes_attested_unique_lines,
    SUM(CASE WHEN vibes_rework_7d_pct IS NOT NULL AND vibes_attested_commits > 0 THEN vibes_rework_7d_pct * vibes_attested_commits ELSE 0.0 END) AS w_v_rw7,
    CAST(COALESCE(SUM(CASE WHEN vibes_rework_7d_pct IS NOT NULL AND vibes_attested_commits > 0 THEN vibes_attested_commits ELSE 0 END), 0) AS BIGINT) AS d_v_rw7,
    SUM(CASE WHEN human_rework_7d_pct IS NOT NULL AND human_only_commits > 0 THEN human_rework_7d_pct * human_only_commits ELSE 0.0 END) AS w_h_rw7,
    CAST(COALESCE(SUM(CASE WHEN human_rework_7d_pct IS NOT NULL AND human_only_commits > 0 THEN human_only_commits ELSE 0 END), 0) AS BIGINT) AS d_h_rw7,
    SUM(CASE WHEN vibes_rework_14d_pct IS NOT NULL AND vibes_attested_commits > 0 THEN vibes_rework_14d_pct * vibes_attested_commits ELSE 0.0 END) AS w_v_rw14,
    CAST(COALESCE(SUM(CASE WHEN vibes_rework_14d_pct IS NOT NULL AND vibes_attested_commits > 0 THEN vibes_attested_commits ELSE 0 END), 0) AS BIGINT) AS d_v_rw14,
    SUM(CASE WHEN human_rework_14d_pct IS NOT NULL AND human_only_commits > 0 THEN human_rework_14d_pct * human_only_commits ELSE 0.0 END) AS w_h_rw14,
    CAST(COALESCE(SUM(CASE WHEN human_rework_14d_pct IS NOT NULL AND human_only_commits > 0 THEN human_only_commits ELSE 0 END), 0) AS BIGINT) AS d_h_rw14,
    SUM(CASE WHEN vibes_rework_30d_pct IS NOT NULL AND vibes_attested_commits > 0 THEN vibes_rework_30d_pct * vibes_attested_commits ELSE 0.0 END) AS w_v_rw30,
    CAST(COALESCE(SUM(CASE WHEN vibes_rework_30d_pct IS NOT NULL AND vibes_attested_commits > 0 THEN vibes_attested_commits ELSE 0 END), 0) AS BIGINT) AS d_v_rw30,
    SUM(CASE WHEN human_rework_30d_pct IS NOT NULL AND human_only_commits > 0 THEN human_rework_30d_pct * human_only_commits ELSE 0.0 END) AS w_h_rw30,
    CAST(COALESCE(SUM(CASE WHEN human_rework_30d_pct IS NOT NULL AND human_only_commits > 0 THEN human_only_commits ELSE 0 END), 0) AS BIGINT) AS d_h_rw30,
    SUM(CASE WHEN vibes_test_co_commit_pct IS NOT NULL AND vibes_attested_commits > 0 THEN vibes_test_co_commit_pct * vibes_attested_commits ELSE 0.0 END) AS w_v_test,
    CAST(COALESCE(SUM(CASE WHEN vibes_test_co_commit_pct IS NOT NULL AND vibes_attested_commits > 0 THEN vibes_attested_commits ELSE 0 END), 0) AS BIGINT) AS d_v_test,
    SUM(CASE WHEN human_test_co_commit_pct IS NOT NULL AND human_only_commits > 0 THEN human_test_co_commit_pct * human_only_commits ELSE 0.0 END) AS w_h_test,
    CAST(COALESCE(SUM(CASE WHEN human_test_co_commit_pct IS NOT NULL AND human_only_commits > 0 THEN human_only_commits ELSE 0 END), 0) AS BIGINT) AS d_h_test
FROM vibes_provenance
""".strip()

SQL_VIBES_BY_TOOL_MODEL = """
SELECT
    CASE WHEN primary_tool <> '' THEN primary_tool ELSE 'unknown' END AS primary_tool,
    CASE WHEN primary_model <> '' THEN primary_model ELSE 'unknown' END AS primary_model,
    CAST(COUNT(*) AS BIGINT) AS repos,
    CAST(COALESCE(SUM(sessions), 0) AS BIGINT) AS sessions,
    CAST(COALESCE(SUM(vibes_attested_commits), 0) AS BIGINT) AS vibes_attested_commits,
    CAST(COALESCE(SUM(vibes_attested_unique_lines), 0) AS BIGINT) AS vibes_attested_unique_lines
FROM vibes_provenance
WHERE status = 'correlated' OR vibes_attested_commits > 0
GROUP BY 1, 2
ORDER BY vibes_attested_commits DESC, vibes_attested_unique_lines DESC, primary_tool ASC, primary_model ASC
LIMIT {limit}
""".strip()

SQL_VIBES_TOP_REPOS = """
SELECT
    repo_name,
    status,
    CAST(total_commits AS BIGINT) AS total_commits,
    CAST(vibes_attested_commits AS BIGINT) AS vibes_attested_commits,
    CAST(human_only_commits AS BIGINT) AS human_only_commits,
    CAST(vibes_attested_unique_lines AS BIGINT) AS vibes_attested_unique_lines,
    vibes_rework_14d_pct,
    human_rework_14d_pct
FROM vibes_provenance
ORDER BY vibes_attested_commits DESC, vibes_attested_unique_lines DESC, repo_name ASC
LIMIT {limit}
""".strip()

TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "repos": (
        "repo_name", "visibility", "is_owned", "commits", "prog_ins", "prog_del",
        "code_ins", "ai_co_authored", "orch_commits", "test_commits",
        "is_harness_repo", "first_date", "last_date",
    ),
    "commits": (
        "commit_idx", "commit_date", "week", "month", "quarter", "year", "repo_name",
        "is_owned", "is_merge", "has_ai", "has_orch", "orch_markers",
        "prog_ins", "prog_del", "diff_lines", "files_touched", "distinct_dirs",
        "subsystems_count", "is_vertical_slice", "touches_test", "touches_doc", "is_revert",
    ),
    "daily_activity": (
        "activity_date", "week", "month", "quarter", "year", "commits",
        "prog_ins", "prog_del", "code_ins", "ai_co_authored", "orch_commits",
        "test_commits", "doc_commits", "reverts", "active_repos_count",
        "active_subsystems_count", "median_diff_lines",
    ),
    "vibes_provenance": (
        "row_id", "repo_name", "status", "total_commits", "vibes_attested_commits",
        "trailer_only_commits", "human_only_commits", "vibes_attested_line_spans",
        "vibes_attested_unique_lines", "vibes_rework_7d_pct", "human_rework_7d_pct",
        "vibes_rework_14d_pct", "human_rework_14d_pct", "vibes_rework_30d_pct",
        "human_rework_30d_pct", "vibes_test_co_commit_pct", "human_test_co_commit_pct",
        "primary_tool", "primary_model", "sessions",
    ),
    "dora_runs": (
        "row_id", "repo_name", "provider", "status", "dora_band", "total_deployments",
        "deployments_per_active_week", "failed_incidents", "cfr_pct", "pr_count",
        "review_turnaround_median_h", "time_to_merge_median_h", "lead_time_median_h",
        "ci_runs_total", "retried_runs", "flake_rate_pct", "rerun_rate_pct",
    ),
}


def _parse_multi_json_arrays(stdout: str) -> list[list[dict[str, Any]]]:
    """Parse one or more JSON arrays emitted by `duckdb -json`."""
    decoder = json.JSONDecoder()
    results: list[list[dict[str, Any]]] = []
    idx = 0
    n = len(stdout)
    while idx < n:
        while idx < n and stdout[idx].isspace():
            idx += 1
        if idx >= n:
            break
        obj, end_idx = decoder.raw_decode(stdout, idx)
        if isinstance(obj, list):
            results.append(obj)
        else:
            raise DuckDBStoreError(f"Unexpected non-list DuckDB CLI JSON result: {type(obj).__name__}")
        idx = end_idx
    return results


TABLE_COLUMN_TYPES: dict[str, dict[str, str]] = {
    "repos": {
        "repo_name": "VARCHAR", "visibility": "VARCHAR", "is_owned": "BOOLEAN",
        "commits": "BIGINT", "prog_ins": "BIGINT", "prog_del": "BIGINT",
        "code_ins": "BIGINT", "ai_co_authored": "BIGINT", "orch_commits": "BIGINT",
        "test_commits": "BIGINT", "is_harness_repo": "BOOLEAN",
        "first_date": "VARCHAR", "last_date": "VARCHAR",
    },
    "commits": {
        "commit_idx": "BIGINT", "commit_date": "VARCHAR", "week": "VARCHAR",
        "month": "VARCHAR", "quarter": "VARCHAR", "year": "INTEGER",
        "repo_name": "VARCHAR", "is_owned": "BOOLEAN", "is_merge": "BOOLEAN",
        "has_ai": "BOOLEAN", "has_orch": "BOOLEAN", "orch_markers": "VARCHAR",
        "prog_ins": "BIGINT", "prog_del": "BIGINT", "diff_lines": "BIGINT",
        "files_touched": "BIGINT", "distinct_dirs": "BIGINT", "subsystems_count": "BIGINT",
        "is_vertical_slice": "BOOLEAN", "touches_test": "BOOLEAN",
        "touches_doc": "BOOLEAN", "is_revert": "BOOLEAN",
    },
    "daily_activity": {
        "activity_date": "VARCHAR", "week": "VARCHAR", "month": "VARCHAR",
        "quarter": "VARCHAR", "year": "INTEGER", "commits": "BIGINT",
        "prog_ins": "BIGINT", "prog_del": "BIGINT", "code_ins": "BIGINT",
        "ai_co_authored": "BIGINT", "orch_commits": "BIGINT", "test_commits": "BIGINT",
        "doc_commits": "BIGINT", "reverts": "BIGINT", "active_repos_count": "BIGINT",
        "active_subsystems_count": "BIGINT", "median_diff_lines": "DOUBLE",
    },
    "vibes_provenance": {
        "row_id": "BIGINT", "repo_name": "VARCHAR", "status": "VARCHAR",
        "total_commits": "BIGINT", "vibes_attested_commits": "BIGINT",
        "trailer_only_commits": "BIGINT", "human_only_commits": "BIGINT",
        "vibes_attested_line_spans": "BIGINT", "vibes_attested_unique_lines": "BIGINT",
        "vibes_rework_7d_pct": "DOUBLE", "human_rework_7d_pct": "DOUBLE",
        "vibes_rework_14d_pct": "DOUBLE", "human_rework_14d_pct": "DOUBLE",
        "vibes_rework_30d_pct": "DOUBLE", "human_rework_30d_pct": "DOUBLE",
        "vibes_test_co_commit_pct": "DOUBLE", "human_test_co_commit_pct": "DOUBLE",
        "primary_tool": "VARCHAR", "primary_model": "VARCHAR", "sessions": "BIGINT",
    },
    "dora_runs": {
        "row_id": "BIGINT", "repo_name": "VARCHAR", "provider": "VARCHAR",
        "status": "VARCHAR", "dora_band": "VARCHAR", "total_deployments": "BIGINT",
        "deployments_per_active_week": "DOUBLE", "failed_incidents": "BIGINT",
        "cfr_pct": "DOUBLE", "pr_count": "BIGINT",
        "review_turnaround_median_h": "DOUBLE", "time_to_merge_median_h": "DOUBLE",
        "lead_time_median_h": "DOUBLE", "ci_runs_total": "BIGINT",
        "retried_runs": "BIGINT", "flake_rate_pct": "DOUBLE", "rerun_rate_pct": "DOUBLE",
    },
}

CLI_JSON_BATCH_SIZE = 10000


def _build_ingest_sql_script(dataset: dict[str, list[dict[str, Any]]]) -> str:
    """Build deterministic DDL + vectorized batched INSERT SQL script for DuckDB CLI."""
    parts: list[str] = [ENCLAVE_SESSION_PREAMBLE, "BEGIN TRANSACTION;\n"]
    for ddl in SCHEMA_DDL_STATEMENTS:
        parts.append(ddl + "\n")
    for table in SCHEMA_TABLE_NAMES:
        cols = TABLE_COLUMNS[table]
        rows = dataset.get(table) or []
        if not rows:
            continue
        col_list = ", ".join(cols)
        if len(rows) <= CLI_INSERT_BATCH_SIZE:
            values_sql = ",\n".join(
                "(" + ", ".join(_sql_literal(row.get(c)) for c in cols) + ")"
                for row in rows
            )
            parts.append(f"INSERT INTO {table} ({col_list}) VALUES\n{values_sql};\n")
        else:
            schema_json = json.dumps(
                {c: TABLE_COLUMN_TYPES[table][c] for c in cols},
                separators=(",", ":"),
            )
            for start in range(0, len(rows), CLI_JSON_BATCH_SIZE):
                batch = rows[start : start + CLI_JSON_BATCH_SIZE]
                clean_batch = [
                    {
                        c: (
                            row.get(c).replace("\r", " ").replace("\n", " ").replace("\x00", "")
                            if isinstance(row.get(c), str)
                            else row.get(c)
                        )
                        for c in cols
                    }
                    for row in batch
                ]
                json_lit = json.dumps(clean_batch, separators=(",", ":"), ensure_ascii=False).replace("'", "''")
                parts.append(
                    f"INSERT INTO {table} ({col_list}) "
                    f"SELECT {', '.join('r.' + c for c in cols)} "
                    f"FROM (SELECT UNNEST(from_json('{json_lit}', '[{schema_json}]')) AS r);\n"
                )
    parts.append("COMMIT;\n")
    return "".join(parts)


# ---------------------------------------------------------------------------
# Pure-Python Deterministic Aggregator (`json_fallback`)
# ---------------------------------------------------------------------------


class _JsonFallbackEngine:
    """Zero-dependency pure-Python relational aggregator with exact DuckDB parity."""

    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {t: [] for t in SCHEMA_TABLE_NAMES}

    def ingest(self, dataset: dict[str, list[dict[str, Any]]]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for t in SCHEMA_TABLE_NAMES:
            rows = list(dataset.get(t) or [])
            self.tables[t] = rows
            counts[t] = len(rows)
        return counts

    def query_summary(self, *, top_k: int = 10) -> dict[str, Any]:
        repos = self.tables["repos"]
        commits = self.tables["commits"]
        daily = self.tables["daily_activity"]
        vibes = self.tables["vibes_provenance"]
        dora = self.tables["dora_runs"]

        repo_agg = {
            "repos_total": len(repos),
            "owned_repos": sum(1 for r in repos if r["is_owned"]),
            "harness_repos": sum(1 for r in repos if r["is_harness_repo"]),
        }
        commit_dates = sorted({c["commit_date"] for c in commits if c["commit_date"]})
        commit_agg = {
            "commits_total": len(commits),
            "merge_commits": sum(1 for c in commits if c["is_merge"]),
            "active_days": len(commit_dates),
            "prog_ins": sum(c["prog_ins"] for c in commits),
            "prog_del": sum(c["prog_del"] for c in commits),
            "ai_commits": sum(1 for c in commits if c["has_ai"]),
            "orch_commits": sum(1 for c in commits if c["has_orch"]),
            "test_commits": sum(1 for c in commits if c["touches_test"]),
            "revert_commits": sum(1 for c in commits if c["is_revert"]),
            "vertical_slice_commits": sum(1 for c in commits if c["is_vertical_slice"]),
            "sum_subsystems_count": sum(c["subsystems_count"] for c in commits),
            "date_start": commit_dates[0] if commit_dates else None,
            "date_end": commit_dates[-1] if commit_dates else None,
        }
        daily_agg = {
            "days_count": len(daily),
            "sum_active_repos": sum(d["active_repos_count"] for d in daily),
            "max_active_repos": max((d["active_repos_count"] for d in daily), default=0),
            "sum_active_subsystems": sum(d["active_subsystems_count"] for d in daily),
            "max_active_subsystems": max((d["active_subsystems_count"] for d in daily), default=0),
        }
        vibes_agg = {
            "repos_total": len(vibes),
            "repos_correlated": sum(1 for v in vibes if v["status"] == "correlated"),
            "vibes_attested_commits": sum(v["vibes_attested_commits"] for v in vibes),
            "vibes_attested_unique_lines": sum(v["vibes_attested_unique_lines"] for v in vibes),
        }
        dora_agg = {
            "repos_count": len(dora),
            "total_deployments": sum(d["total_deployments"] for d in dora),
            "failed_incidents": sum(d["failed_incidents"] for d in dora),
            "ci_runs_total": sum(d["ci_runs_total"] for d in dora),
            "retried_runs": sum(d["retried_runs"] for d in dora),
        }
        top_repos = sorted(
            repos,
            key=lambda r: (-r["commits"], -r["prog_ins"], r["repo_name"]),
        )[:top_k]
        return _finalize_summary(repo_agg, commit_agg, daily_agg, vibes_agg, dora_agg, top_repos)

    def query_hotspots(self, *, top_k: int = 10) -> dict[str, Any]:
        by_repo: dict[str, dict[str, Any]] = {}
        for c in self.tables["commits"]:
            rn = c["repo_name"]
            b = by_repo.setdefault(rn, {
                "repo_name": rn,
                "commits": 0,
                "days": set(),
                "prog_ins": 0,
                "prog_del": 0,
                "test_commits": 0,
                "revert_commits": 0,
                "sum_subsystems_count": 0,
            })
            b["commits"] += 1
            if c["commit_date"]:
                b["days"].add(c["commit_date"])
            b["prog_ins"] += c["prog_ins"]
            b["prog_del"] += c["prog_del"]
            b["test_commits"] += int(c["touches_test"])
            b["revert_commits"] += int(c["is_revert"])
            b["sum_subsystems_count"] += c["subsystems_count"]

        rows = [
            {
                "repo_name": b["repo_name"],
                "commits": b["commits"],
                "active_days": len(b["days"]),
                "prog_ins": b["prog_ins"],
                "prog_del": b["prog_del"],
                "test_commits": b["test_commits"],
                "revert_commits": b["revert_commits"],
                "sum_subsystems_count": b["sum_subsystems_count"],
            }
            for b in by_repo.values()
        ]
        by_churn = sorted(
            rows,
            key=lambda r: (-(r["prog_ins"] + r["prog_del"]), -r["commits"], r["repo_name"]),
        )[:top_k]
        by_commits = sorted(
            rows,
            key=lambda r: (-r["commits"], -(r["prog_ins"] + r["prog_del"]), r["repo_name"]),
        )[:top_k]
        peak_days = sorted(
            self.tables["daily_activity"],
            key=lambda d: (-d["active_subsystems_count"], -d["active_repos_count"], -d["commits"], d["activity_date"]),
        )[: min(top_k, 5)]

        return {
            "top_k": top_k,
            "top_repos_by_churn": [_finalize_hotspot_repo_row(r) for r in by_churn],
            "top_repos_by_commits": [_finalize_hotspot_repo_row(r) for r in by_commits],
            "peak_concurrency_days": [
                {
                    "activity_date": d["activity_date"],
                    "commits": d["commits"],
                    "active_repos_count": d["active_repos_count"],
                    "active_subsystems_count": d["active_subsystems_count"],
                    "prog_ins": d["prog_ins"],
                    "prog_del": d["prog_del"],
                }
                for d in peak_days
            ],
        }

    def query_window_delta(
        self,
        *,
        period: str = "auto",
        since: str | None = None,
        until: str | None = None,
        prior_since: str | None = None,
        prior_until: str | None = None,
    ) -> dict[str, Any]:
        dates = [c["commit_date"] for c in self.tables["commits"] if c["commit_date"]]
        min_d = min(dates) if dates else None
        max_d = max(dates) if dates else None
        bounds = resolve_window_delta_bounds(
            min_d,
            max_d,
            period=period,
            since=since,
            until=until,
            prior_since=prior_since,
            prior_until=prior_until,
        )
        if not bounds["has_bounds"]:
            empty_c = {"commits": 0, "active_days": 0, "prog_ins": 0, "prog_del": 0, "active_repos": 0, "test_commits": 0, "revert_commits": 0, "ai_commits": 0}
            empty_d = {"days_count": 0, "sum_active_subsystems": 0}
            return _finalize_window_delta(bounds, empty_c, empty_d, empty_c, empty_d)

        def _agg_window(s_iso: str, u_iso: str) -> tuple[dict[str, Any], dict[str, Any]]:
            c_rows = [c for c in self.tables["commits"] if s_iso <= c["commit_date"] <= u_iso]
            d_rows = [d for d in self.tables["daily_activity"] if s_iso <= d["activity_date"] <= u_iso]
            c_agg = {
                "commits": len(c_rows),
                "active_days": len({c["commit_date"] for c in c_rows if c["commit_date"]}),
                "prog_ins": sum(c["prog_ins"] for c in c_rows),
                "prog_del": sum(c["prog_del"] for c in c_rows),
                "active_repos": len({c["repo_name"] for c in c_rows}),
                "test_commits": sum(1 for c in c_rows if c["touches_test"]),
                "revert_commits": sum(1 for c in c_rows if c["is_revert"]),
                "ai_commits": sum(1 for c in c_rows if c["has_ai"]),
            }
            d_agg = {
                "days_count": len(d_rows),
                "sum_active_subsystems": sum(d["active_subsystems_count"] for d in d_rows),
            }
            return c_agg, d_agg

        cur_c, cur_d = _agg_window(bounds["current_since"], bounds["current_until"])
        pri_c, pri_d = _agg_window(bounds["prior_since"], bounds["prior_until"])
        return _finalize_window_delta(bounds, cur_c, cur_d, pri_c, pri_d)

    def query_vibes_split(self, *, top_k: int = 10) -> dict[str, Any]:
        vibes = self.tables["vibes_provenance"]
        agg: dict[str, Any] = {
            "repos_total": len(vibes),
            "repos_correlated": sum(1 for v in vibes if v["status"] == "correlated"),
            "total_commits": sum(v["total_commits"] for v in vibes),
            "vibes_attested_commits": sum(v["vibes_attested_commits"] for v in vibes),
            "trailer_only_commits": sum(v["trailer_only_commits"] for v in vibes),
            "human_only_commits": sum(v["human_only_commits"] for v in vibes),
            "vibes_attested_line_spans": sum(v["vibes_attested_line_spans"] for v in vibes),
            "vibes_attested_unique_lines": sum(v["vibes_attested_unique_lines"] for v in vibes),
            "w_v_rw7": 0.0, "d_v_rw7": 0,
            "w_h_rw7": 0.0, "d_h_rw7": 0,
            "w_v_rw14": 0.0, "d_v_rw14": 0,
            "w_h_rw14": 0.0, "d_h_rw14": 0,
            "w_v_rw30": 0.0, "d_v_rw30": 0,
            "w_h_rw30": 0.0, "d_h_rw30": 0,
            "w_v_test": 0.0, "d_v_test": 0,
            "w_h_test": 0.0, "d_h_test": 0,
        }
        tm_map: dict[tuple[str, str], dict[str, Any]] = {}
        for v in vibes:
            vc = v["vibes_attested_commits"]
            hc = v["human_only_commits"]
            for w_key, f_key, weight, d_key in (
                ("w_v_rw7", "vibes_rework_7d_pct", vc, "d_v_rw7"),
                ("w_h_rw7", "human_rework_7d_pct", hc, "d_h_rw7"),
                ("w_v_rw14", "vibes_rework_14d_pct", vc, "d_v_rw14"),
                ("w_h_rw14", "human_rework_14d_pct", hc, "d_h_rw14"),
                ("w_v_rw30", "vibes_rework_30d_pct", vc, "d_v_rw30"),
                ("w_h_rw30", "human_rework_30d_pct", hc, "d_h_rw30"),
                ("w_v_test", "vibes_test_co_commit_pct", vc, "d_v_test"),
                ("w_h_test", "human_test_co_commit_pct", hc, "d_h_test"),
            ):
                if v[f_key] is not None and weight > 0:
                    agg[w_key] += float(v[f_key]) * weight
                    agg[d_key] += weight

            if v["status"] == "correlated" or vc > 0:
                pt = v["primary_tool"] or "unknown"
                pm = v["primary_model"] or "unknown"
                b = tm_map.setdefault((pt, pm), {
                    "primary_tool": pt,
                    "primary_model": pm,
                    "repos": 0,
                    "sessions": 0,
                    "vibes_attested_commits": 0,
                    "vibes_attested_unique_lines": 0,
                })
                b["repos"] += 1
                b["sessions"] += v["sessions"]
                b["vibes_attested_commits"] += vc
                b["vibes_attested_unique_lines"] += v["vibes_attested_unique_lines"]

        tm_rows = sorted(
            tm_map.values(),
            key=lambda r: (-r["vibes_attested_commits"], -r["vibes_attested_unique_lines"], r["primary_tool"], r["primary_model"]),
        )[:top_k]
        top_vibes = sorted(
            vibes,
            key=lambda r: (-r["vibes_attested_commits"], -r["vibes_attested_unique_lines"], r["repo_name"]),
        )[:top_k]
        return _finalize_vibes_split(agg, tm_rows, top_vibes)


# ---------------------------------------------------------------------------
# Unified PaceMakerAnalyticsStore (Python DuckDB / CLI DuckDB / JSON Fallback)
# ---------------------------------------------------------------------------


class PaceMakerAnalyticsStore:
    """
    Unified multi-repo analytics store supporting:
      - `duckdb_python` (Python `duckdb` module, parameterized `?` queries)
      - `duckdb_cli` (`duckdb` binary via `shell=False`, scrubbed env, `-no-init -bail -batch -json`)
      - `json_fallback` (pure-Python deterministic aggregator, zero external deps)
    """

    def __init__(
        self,
        *,
        backend: str = "auto",
        db_path: str | pathlib.Path = ":memory:",
        strict_backend: bool = False,
        privacy_mode: str = "auto",
        _disable_python_module: bool = False,
        _disable_cli_binary: bool = False,
    ) -> None:
        self.privacy_mode = normalize_privacy_mode(privacy_mode)
        self.db_path = assert_safe_db_path(db_path)
        self.backend_info = detect_duckdb_backend(
            backend,
            strict=strict_backend,
            _disable_python_module=_disable_python_module,
            _disable_cli_binary=_disable_cli_binary,
        )
        self.backend_used: str = self.backend_info["backend_used"]
        self.backend_family: str = self.backend_info["backend_family"]
        self._conn: Any = None
        self._json_engine: _JsonFallbackEngine | None = None
        self._ephemeral_ingest_sql: str | None = None
        self._ingested_counts: dict[str, int] = {t: 0 for t in SCHEMA_TABLE_NAMES}
        self._warnings: list[str] = []
        if self.backend_info.get("fallback_reason"):
            self._warnings.append(str(self.backend_info["fallback_reason"]))

        if self.backend_used == "json_fallback":
            self._json_engine = _JsonFallbackEngine()
        elif self.backend_used == "duckdb_python":
            self._open_python_conn()
        elif self.backend_used == "duckdb_cli":
            if self.db_path != ":memory:":
                p = pathlib.Path(self.db_path)
                assert_no_symlink_path(p, check_all_ancestors=True)
                p.parent.mkdir(parents=True, exist_ok=True)
                assert_no_symlink_path(p, check_all_ancestors=True)

    def __enter__(self) -> "PaceMakerAnalyticsStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def _open_python_conn(self) -> None:
        duckdb_mod = importlib.import_module("duckdb")
        if self.db_path != ":memory:":
            p = pathlib.Path(self.db_path)
            assert_no_symlink_path(p, check_all_ancestors=True)
            p.parent.mkdir(parents=True, exist_ok=True)
            assert_no_symlink_path(p, check_all_ancestors=True)
        conn = duckdb_mod.connect(self.db_path)
        for stmt in ENCLAVE_SESSION_PREAMBLE.strip().splitlines():
            conn.execute(stmt)
        self._conn = conn

    def _run_cli_sql(
        self,
        sql_script: str,
        *,
        readonly: bool = False,
        allow_ddl_dml: bool = False,
    ) -> list[list[dict[str, Any]]]:
        validate_sql_enclave(sql_script, allow_ddl_dml=allow_ddl_dml)
        cli_path = self.backend_info.get("duckdb_cli_path")
        if not cli_path:
            raise BackendUnavailableError("DuckDB CLI binary path is unavailable")
        if self.db_path != ":memory:":
            assert_safe_db_path(self.db_path)

        cmd = [cli_path, self.db_path, "-no-init", "-bail", "-batch", "-json"]
        if readonly and self.db_path != ":memory:":
            cmd.append("-readonly")

        proc = subprocess.run(
            cmd,
            input=sql_script,
            capture_output=True,
            text=True,
            env=_scrubbed_cli_env(),
            timeout=DUCKDB_CLI_TIMEOUT_SECONDS,
            check=False,
            shell=False,
        )
        if proc.returncode != 0:
            err = _clean_text(proc.stderr or proc.stdout, default="DuckDB CLI query failed", max_chars=400)
            raise DuckDBStoreError(f"DuckDB CLI exited with code {proc.returncode}: {err}")
        return _parse_multi_json_arrays(proc.stdout)

    def _py_query_dicts(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        validate_sql_enclave(sql, allow_ddl_dml=False)
        assert self._conn is not None
        cur = self._conn.execute(sql, params or [])
        cols = [desc[0] for desc in (cur.description or [])]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def ingest_dataset(self, dataset: dict[str, list[dict[str, Any]]]) -> dict[str, int]:
        """Ingest normalized 5-table dataset into the active backend."""
        counts = {t: len(dataset.get(t) or []) for t in SCHEMA_TABLE_NAMES}
        self._ingested_counts = counts

        if self.backend_used == "json_fallback":
            assert self._json_engine is not None
            return self._json_engine.ingest(dataset)

        if self.backend_used == "duckdb_python":
            assert self._conn is not None
            self._conn.execute("BEGIN TRANSACTION;")
            try:
                for ddl in SCHEMA_DDL_STATEMENTS:
                    self._conn.execute(ddl)
                for table in SCHEMA_TABLE_NAMES:
                    rows = dataset.get(table) or []
                    if not rows:
                        continue
                    cols = TABLE_COLUMNS[table]
                    placeholders = ", ".join(["?"] * len(cols))
                    sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders})"
                    tuples = [tuple(row.get(c) for c in cols) for row in rows]
                    self._conn.executemany(sql, tuples)
                self._conn.execute("COMMIT;")
            except Exception:
                try:
                    self._conn.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            return counts

        # duckdb_cli
        script = _build_ingest_sql_script(dataset)
        if self.db_path == ":memory:":
            # Validate script immediately and hold in memory for ephemeral query sessions
            validate_sql_enclave(script, allow_ddl_dml=True)
            self._ephemeral_ingest_sql = script
        else:
            self._run_cli_sql(script, readonly=False, allow_ddl_dml=True)
        return counts

    def ingest_telemetry(
        self,
        telemetry: dict[str, Any] | None = None,
        *,
        vibes_data: dict[str, Any] | None = None,
        dora_data: dict[str, Any] | None = None,
    ) -> dict[str, int]:
        dataset = normalize_dataset(telemetry, vibes_data=vibes_data, dora_data=dora_data)
        return self.ingest_dataset(dataset)

    def _run_cli_select_bundle(self, statements: list[str]) -> list[list[dict[str, Any]]]:
        for s in statements:
            validate_sql_enclave(s, allow_ddl_dml=False)
        if self.db_path == ":memory:":
            if self._ephemeral_ingest_sql is None:
                # Create empty schema in memory so queries return clean zeros
                empty_ds = {t: [] for t in SCHEMA_TABLE_NAMES}
                preamble = _build_ingest_sql_script(empty_ds)
            else:
                preamble = self._ephemeral_ingest_sql
            bundle = preamble + "\n".join(s.rstrip(";") + ";" for s in statements) + "\n"
            return self._run_cli_sql(bundle, readonly=False, allow_ddl_dml=True)
        if self.db_path != ":memory:":
            if not pathlib.Path(self.db_path).exists():
                raise DuckDBStoreError(
                    f"DuckDB database file does not exist yet: {pathlib.Path(self.db_path).name}"
                )
        bundle = ENCLAVE_SESSION_PREAMBLE + "\n".join(s.rstrip(";") + ";" for s in statements) + "\n"
        return self._run_cli_sql(bundle, readonly=True, allow_ddl_dml=True)

    def query(
        self,
        query_name: str = "summary",
        *,
        top_k: int = 10,
        period: str = "auto",
        since: str | None = None,
        until: str | None = None,
        prior_since: str | None = None,
        prior_until: str | None = None,
    ) -> dict[str, Any]:
        qname = (query_name or "summary").strip().lower()
        if qname not in QUERY_TYPES:
            raise ValueError(f"Invalid --query {query_name!r}; expected one of {QUERY_TYPES}")
        k = max(1, min(100, int(top_k)))

        if self.backend_used == "json_fallback":
            assert self._json_engine is not None
            if qname == "summary":
                result = self._json_engine.query_summary(top_k=k)
            elif qname == "hotspots":
                result = self._json_engine.query_hotspots(top_k=k)
            elif qname == "window-delta":
                result = self._json_engine.query_window_delta(
                    period=period, since=since, until=until, prior_since=prior_since, prior_until=prior_until
                )
            else:
                result = self._json_engine.query_vibes_split(top_k=k)
        elif self.backend_used == "duckdb_python":
            result = self._query_duckdb_python(
                qname, top_k=k, period=period, since=since, until=until, prior_since=prior_since, prior_until=prior_until
            )
        else:
            result = self._query_duckdb_cli(
                qname, top_k=k, period=period, since=since, until=until, prior_since=prior_since, prior_until=prior_until
            )

        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "engine": ENGINE_NAME,
            "query": qname,
            "backend_used": self.backend_used,
            "backend_family": self.backend_family,
            "requested_backend": self.backend_info["requested_backend"],
            "duckdb_driver": self.backend_info["duckdb_driver"],
            "duckdb_version": self.backend_info["duckdb_version"],
            "privacy_mode": self.privacy_mode,
            "public_share_safe": self.privacy_mode in ("auto", "strict"),
            "db_mode": "memory" if self.db_path == ":memory:" else "file",
            "table_counts": dict(self._ingested_counts),
            "result": result,
            "warnings": list(self._warnings),
        }
        payload["verification"] = {
            "result_sha256": canonical_sha256(result),
            "enclave_guard": "PASS",
        }
        return payload

    def _query_duckdb_python(
        self,
        qname: str,
        *,
        top_k: int,
        period: str,
        since: str | None,
        until: str | None,
        prior_since: str | None,
        prior_until: str | None,
    ) -> dict[str, Any]:
        if qname == "summary":
            repo_agg = (self._py_query_dicts(SQL_SUMMARY_REPOS) or [{}])[0]
            commit_agg = (self._py_query_dicts(SQL_SUMMARY_COMMITS) or [{}])[0]
            daily_agg = (self._py_query_dicts(SQL_SUMMARY_DAILY) or [{}])[0]
            vibes_agg = (self._py_query_dicts(SQL_SUMMARY_VIBES) or [{}])[0]
            dora_agg = (self._py_query_dicts(SQL_SUMMARY_DORA) or [{}])[0]
            top_repos = self._py_query_dicts(SQL_TOP_REPOS_TEMPLATE.format(limit=top_k))
            return _finalize_summary(repo_agg, commit_agg, daily_agg, vibes_agg, dora_agg, top_repos)

        if qname == "hotspots":
            by_churn = self._py_query_dicts(SQL_HOTSPOTS_BY_CHURN_TEMPLATE.format(limit=top_k))
            by_commits = self._py_query_dicts(SQL_HOTSPOTS_BY_COMMITS_TEMPLATE.format(limit=top_k))
            peak_days = self._py_query_dicts(SQL_PEAK_CONCURRENCY_DAYS_TEMPLATE.format(limit=min(top_k, 5)))
            return {
                "top_k": top_k,
                "top_repos_by_churn": [_finalize_hotspot_repo_row(r) for r in by_churn],
                "top_repos_by_commits": [_finalize_hotspot_repo_row(r) for r in by_commits],
                "peak_concurrency_days": [
                    {
                        "activity_date": str(d.get("activity_date", "")),
                        "commits": _safe_int(d.get("commits"), 0),
                        "active_repos_count": _safe_int(d.get("active_repos_count"), 0),
                        "active_subsystems_count": _safe_int(d.get("active_subsystems_count"), 0),
                        "prog_ins": _safe_int(d.get("prog_ins"), 0),
                        "prog_del": _safe_int(d.get("prog_del"), 0),
                    }
                    for d in peak_days
                ],
            }

        if qname == "window-delta":
            b_row = (self._py_query_dicts(SQL_DATE_BOUNDS) or [{}])[0]
            bounds = resolve_window_delta_bounds(
                b_row.get("min_date"),
                b_row.get("max_date"),
                period=period,
                since=since,
                until=until,
                prior_since=prior_since,
                prior_until=prior_until,
            )
            if not bounds["has_bounds"]:
                empty_c = {"commits": 0, "active_days": 0, "prog_ins": 0, "prog_del": 0, "active_repos": 0, "test_commits": 0, "revert_commits": 0, "ai_commits": 0}
                empty_d = {"days_count": 0, "sum_active_subsystems": 0}
                return _finalize_window_delta(bounds, empty_c, empty_d, empty_c, empty_d)

            c_sql = SQL_WINDOW_COMMITS_PARAM.format(since_expr="?", until_expr="?")
            d_sql = SQL_WINDOW_DAILY_PARAM.format(since_expr="?", until_expr="?")
            cur_c = (self._py_query_dicts(c_sql, [bounds["current_since"], bounds["current_until"]]) or [{}])[0]
            cur_d = (self._py_query_dicts(d_sql, [bounds["current_since"], bounds["current_until"]]) or [{}])[0]
            pri_c = (self._py_query_dicts(c_sql, [bounds["prior_since"], bounds["prior_until"]]) or [{}])[0]
            pri_d = (self._py_query_dicts(d_sql, [bounds["prior_since"], bounds["prior_until"]]) or [{}])[0]
            return _finalize_window_delta(bounds, cur_c, cur_d, pri_c, pri_d)

        # vibes-split
        agg = (self._py_query_dicts(SQL_VIBES_AGG) or [{}])[0]
        tm_rows = self._py_query_dicts(SQL_VIBES_BY_TOOL_MODEL.format(limit=top_k))
        top_vibes = self._py_query_dicts(SQL_VIBES_TOP_REPOS.format(limit=top_k))
        return _finalize_vibes_split(agg, tm_rows, top_vibes)

    def _query_duckdb_cli(
        self,
        qname: str,
        *,
        top_k: int,
        period: str,
        since: str | None,
        until: str | None,
        prior_since: str | None,
        prior_until: str | None,
    ) -> dict[str, Any]:
        if qname == "summary":
            res = self._run_cli_select_bundle([
                SQL_SUMMARY_REPOS,
                SQL_SUMMARY_COMMITS,
                SQL_SUMMARY_DAILY,
                SQL_SUMMARY_VIBES,
                SQL_SUMMARY_DORA,
                SQL_TOP_REPOS_TEMPLATE.format(limit=top_k),
            ])
            repo_agg = res[0][0] if len(res) > 0 and res[0] else {}
            commit_agg = res[1][0] if len(res) > 1 and res[1] else {}
            daily_agg = res[2][0] if len(res) > 2 and res[2] else {}
            vibes_agg = res[3][0] if len(res) > 3 and res[3] else {}
            dora_agg = res[4][0] if len(res) > 4 and res[4] else {}
            top_repos = res[5] if len(res) > 5 else []
            return _finalize_summary(repo_agg, commit_agg, daily_agg, vibes_agg, dora_agg, top_repos)

        if qname == "hotspots":
            res = self._run_cli_select_bundle([
                SQL_HOTSPOTS_BY_CHURN_TEMPLATE.format(limit=top_k),
                SQL_HOTSPOTS_BY_COMMITS_TEMPLATE.format(limit=top_k),
                SQL_PEAK_CONCURRENCY_DAYS_TEMPLATE.format(limit=min(top_k, 5)),
            ])
            by_churn = res[0] if len(res) > 0 else []
            by_commits = res[1] if len(res) > 1 else []
            peak_days = res[2] if len(res) > 2 else []
            return {
                "top_k": top_k,
                "top_repos_by_churn": [_finalize_hotspot_repo_row(r) for r in by_churn],
                "top_repos_by_commits": [_finalize_hotspot_repo_row(r) for r in by_commits],
                "peak_concurrency_days": [
                    {
                        "activity_date": str(d.get("activity_date", "")),
                        "commits": _safe_int(d.get("commits"), 0),
                        "active_repos_count": _safe_int(d.get("active_repos_count"), 0),
                        "active_subsystems_count": _safe_int(d.get("active_subsystems_count"), 0),
                        "prog_ins": _safe_int(d.get("prog_ins"), 0),
                        "prog_del": _safe_int(d.get("prog_del"), 0),
                    }
                    for d in peak_days
                ],
            }

        if qname == "window-delta":
            if since and until and prior_since and prior_until:
                bounds = resolve_window_delta_bounds(
                    since,
                    until,
                    period=period,
                    since=since,
                    until=until,
                    prior_since=prior_since,
                    prior_until=prior_until,
                )
            else:
                b_res = self._run_cli_select_bundle([SQL_DATE_BOUNDS])
                b_row = b_res[0][0] if b_res and b_res[0] else {}
                bounds = resolve_window_delta_bounds(
                    b_row.get("min_date"),
                    b_row.get("max_date"),
                    period=period,
                    since=since,
                    until=until,
                    prior_since=prior_since,
                    prior_until=prior_until,
                )
            if not bounds["has_bounds"]:
                empty_c = {"commits": 0, "active_days": 0, "prog_ins": 0, "prog_del": 0, "active_repos": 0, "test_commits": 0, "revert_commits": 0, "ai_commits": 0}
                empty_d = {"days_count": 0, "sum_active_subsystems": 0}
                return _finalize_window_delta(bounds, empty_c, empty_d, empty_c, empty_d)

            cs = _sql_quote_str(_validate_iso_date(bounds["current_since"], label="current_since"))
            cu = _sql_quote_str(_validate_iso_date(bounds["current_until"], label="current_until"))
            ps = _sql_quote_str(_validate_iso_date(bounds["prior_since"], label="prior_since"))
            pu = _sql_quote_str(_validate_iso_date(bounds["prior_until"], label="prior_until"))
            res = self._run_cli_select_bundle([
                SQL_WINDOW_COMMITS_PARAM.format(since_expr=cs, until_expr=cu),
                SQL_WINDOW_DAILY_PARAM.format(since_expr=cs, until_expr=cu),
                SQL_WINDOW_COMMITS_PARAM.format(since_expr=ps, until_expr=pu),
                SQL_WINDOW_DAILY_PARAM.format(since_expr=ps, until_expr=pu),
            ])
            cur_c = res[0][0] if len(res) > 0 and res[0] else {}
            cur_d = res[1][0] if len(res) > 1 and res[1] else {}
            pri_c = res[2][0] if len(res) > 2 and res[2] else {}
            pri_d = res[3][0] if len(res) > 3 and res[3] else {}
            return _finalize_window_delta(bounds, cur_c, cur_d, pri_c, pri_d)

        # vibes-split
        res = self._run_cli_select_bundle([
            SQL_VIBES_AGG,
            SQL_VIBES_BY_TOOL_MODEL.format(limit=top_k),
            SQL_VIBES_TOP_REPOS.format(limit=top_k),
        ])
        agg = res[0][0] if len(res) > 0 and res[0] else {}
        tm_rows = res[1] if len(res) > 1 else []
        top_vibes = res[2] if len(res) > 2 else []
        return _finalize_vibes_split(agg, tm_rows, top_vibes)


# ---------------------------------------------------------------------------
# Bounded <= 8192 UTF-8 Byte Response Builder & Convenience API
# ---------------------------------------------------------------------------


def _redact_path_for_summary(raw_path: str | None, privacy_mode: str) -> str | None:
    if not raw_path or raw_path == ":memory:":
        return raw_path
    if privacy_mode in ("auto", "strict"):
        return pathlib.Path(raw_path).name
    home_str = str(pathlib.Path.home())
    if privacy_mode == "internal" and len(home_str) > 3 and home_str in raw_path:
        return pathlib.Path(raw_path).name
    return raw_path


def build_bounded_response(
    full_payload: dict[str, Any],
    *,
    out_path: str | None = None,
    db_path: str | None = None,
    max_bytes: int = DEFAULT_MAX_SUMMARY_BYTES,
) -> dict[str, Any]:
    """
    Build a compact JSON response guaranteed <= min(max_bytes, 8192) UTF-8 bytes
    (including trailing newline) by progressively trimming top-K lists while recording
    omission counters.
    """
    cap = min(MAX_SUMMARY_BYTES_HARD_CAP, max(MIN_SUMMARY_BYTES, int(max_bytes)))
    privacy_mode = str(full_payload.get("privacy_mode") or "auto")
    summary: dict[str, Any] = json.loads(json.dumps(full_payload, ensure_ascii=False))

    if out_path is not None:
        summary["out_path"] = _redact_path_for_summary(out_path, privacy_mode)
    if db_path is not None and db_path != ":memory:":
        summary["db_path"] = _redact_path_for_summary(db_path, privacy_mode)

    def _byte_len(obj: dict[str, Any]) -> int:
        return len(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) + 1

    def _trim_list_binary(container: dict[str, Any], key: str, omitted_key: str) -> None:
        items = container.get(key)
        if not isinstance(items, list) or not items or _byte_len(summary) <= cap:
            return
        orig = list(items)
        orig_len = len(orig)
        lo, hi = 0, orig_len - 1
        best = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            container[key] = orig[:mid]
            container[omitted_key] = orig_len - mid
            if _byte_len(summary) <= cap:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        container[key] = orig[:best]
        omitted = orig_len - best
        if omitted:
            container[omitted_key] = omitted
        else:
            container.pop(omitted_key, None)

    result = summary.get("result")
    if isinstance(result, dict):
        trimmable_lists = (
            "top_repos",
            "top_repos_by_churn",
            "top_repos_by_commits",
            "peak_concurrency_days",
            "top_vibes_repos",
            "by_tool_model",
        )
        for key in trimmable_lists:
            _trim_list_binary(result, key, f"{key}_omitted_for_budget")

    _trim_list_binary(summary, "warnings", "warnings_omitted_for_budget")

    if _byte_len(summary) > cap:
        for drop_key in ("out_path", "db_path", "duckdb_version", "verification", "table_counts"):
            summary.pop(drop_key, None)
            if _byte_len(summary) <= cap:
                break

    if _byte_len(summary) > cap:
        # Final fallback: retain core scalar metrics only
        res_src = full_payload.get("result") if isinstance(full_payload.get("result"), dict) else {}
        scalar_res = {
            k: v for k, v in res_src.items()
            if isinstance(v, (int, float, str, bool)) or v is None
        }
        scalar_res["compacted_for_budget"] = True
        summary["result"] = scalar_res

    final_len = _byte_len(summary)
    if final_len > cap:
        raise DuckDBStoreError(f"Summary JSON still exceeds {cap} byte cap ({final_len} bytes)")
    return summary


def materialize_and_summarize(
    telemetry: dict[str, Any],
    *,
    vibes_data: dict[str, Any] | None = None,
    dora_data: dict[str, Any] | None = None,
    backend: str = "auto",
    db_path: str | pathlib.Path = ":memory:",
    strict_backend: bool = False,
    privacy_mode: str = "auto",
    query_name: str = "summary",
    top_k: int = 10,
    period: str = "auto",
    since: str | None = None,
    until: str | None = None,
    prior_since: str | None = None,
    prior_until: str | None = None,
    max_summary_bytes: int = DEFAULT_MAX_SUMMARY_BYTES,
) -> dict[str, Any]:
    """Convenience helper for engine/analyze_velocity.py & engine/compute_metrics.py integration."""
    with PaceMakerAnalyticsStore(
        backend=backend,
        db_path=db_path,
        strict_backend=strict_backend,
        privacy_mode=privacy_mode,
    ) as store:
        store.ingest_telemetry(telemetry, vibes_data=vibes_data, dora_data=dora_data)
        full = store.query(
            query_name,
            top_k=top_k,
            period=period,
            since=since,
            until=until,
            prior_since=prior_since,
            prior_until=prior_until,
        )
        return build_bounded_response(
            full,
            db_path=store.db_path,
            max_bytes=max_summary_bytes,
        )


# ---------------------------------------------------------------------------
# Hermetic Self-Test (Parity + Enclave Guards + Symlinks + 120-Repo Scale)
# ---------------------------------------------------------------------------


def _build_synthetic_dataset(num_repos: int = 6, commits_per_repo: int = 12) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Build deterministic multi-quarter synthetic telemetry + VIBES + DORA payloads."""
    base_date = datetime.date(2026, 1, 5)
    commit_events: list[dict[str, Any]] = []
    repos_list: list[dict[str, Any]] = []
    vibes_repos: list[dict[str, Any]] = []
    dora_repos: list[dict[str, Any]] = []

    tools_models = [
        ("Antigravity CLI", "gemini-4-neon"),
        ("Claude Code", "claude-opus-4"),
        ("Codex CLI", "gpt-5-codex"),
    ]

    for r_idx in range(num_repos):
        rname = f"Project-{r_idx + 1:03d}"
        vis = "public" if r_idx % 3 == 0 else "private"
        is_owned = (r_idx % 5 != 4)
        r_prog_ins = 0
        r_prog_del = 0
        r_ai = 0
        r_orch = 0
        r_test = 0
        first_d = ""
        last_d = ""

        for c_idx in range(commits_per_repo):
            # Spread deterministically across Q1 & Q2 2026 (Jan..Jun 2026)
            day_offset = (c_idx * 14 + r_idx * 3) % 165
            d = base_date + datetime.timedelta(days=day_offset)
            d_iso = d.isoformat()
            w_d, m_d, _q_d, _y_d = _derive_date_parts(d_iso)
            prog_ins = 30 + ((r_idx * 7 + c_idx * 13) % 240)
            prog_del = 5 + ((r_idx * 3 + c_idx * 11) % 60)
            has_ai = ((r_idx + c_idx) % 2 == 0)
            has_orch = ((r_idx + c_idx) % 3 == 0)
            touches_test = ((r_idx + c_idx) % 4 != 3)
            is_revert = ((r_idx * 17 + c_idx) % 19 == 0)
            is_vslice = touches_test and ((c_idx % 2) == 0)
            subs = 1 + ((r_idx + c_idx) % 4)

            commit_events.append({
                "date": d_iso,
                "week": w_d,
                "month": m_d,
                "repo": rname,
                "is_owned": is_owned,
                "is_merge": (c_idx % 11 == 10),
                "has_ai": has_ai,
                "orch": ["crew", "maestro"] if has_orch else [],
                "prog_ins": prog_ins,
                "prog_del": prog_del,
                "files_touched": 1 + (c_idx % 6),
                "distinct_dirs": 1 + (c_idx % 3),
                "subsystems_count": subs,
                "is_vertical_slice": is_vslice,
                "touches_test": touches_test,
                "touches_doc": (c_idx % 5 == 0),
                "is_revert": is_revert,
            })

            r_prog_ins += prog_ins
            r_prog_del += prog_del
            r_ai += int(has_ai)
            r_orch += int(has_orch)
            r_test += int(touches_test)
            if not first_d or d_iso < first_d:
                first_d = d_iso
            if not last_d or d_iso > last_d:
                last_d = d_iso

        repos_list.append({
            "display_name": rname,
            "visibility": vis,
            "is_owned_repo": is_owned,
            "commits": commits_per_repo,
            "prog_ins": r_prog_ins,
            "prog_del": r_prog_del,
            "code_ins": r_prog_ins,
            "ai_co_authored": r_ai,
            "orch_commits": r_orch,
            "test_commits": r_test,
            "is_harness_repo": r_orch > 0,
            "first_date": first_d,
            "last_date": last_d,
        })

        # VIBES provenance row
        v_commits = commits_per_repo // 2 if r_idx % 4 != 3 else 0
        t_only = 1 if (commits_per_repo - v_commits) >= 2 else 0
        h_only = commits_per_repo - v_commits - t_only
        tool_name, model_name = tools_models[r_idx % len(tools_models)]
        vibes_repos.append({
            "display_name": rname,
            "status": "correlated" if v_commits > 0 else "not_present",
            "ai_vs_human_split": {
                "total_commits": commits_per_repo,
                "vibes_attested_commits": v_commits,
                "trailer_only_commits": t_only,
                "human_only_commits": h_only,
                "vibes_attested_line_spans": v_commits * 3,
                "vibes_attested_unique_lines": v_commits * 42,
            },
            "rework_churn": {
                "7d": {
                    "vibes_attested": {"rework_rate_pct": 12.5 if v_commits else None},
                    "human_only": {"rework_rate_pct": 10.0 if h_only else None},
                },
                "14d": {
                    "vibes_attested": {"rework_rate_pct": round(18.0 + (r_idx % 5) * 2.5, 2) if v_commits else None},
                    "human_only": {"rework_rate_pct": round(14.0 + (r_idx % 3) * 1.5, 2) if h_only else None},
                },
                "30d": {
                    "vibes_attested": {"rework_rate_pct": 25.0 if v_commits else None},
                    "human_only": {"rework_rate_pct": 20.0 if h_only else None},
                },
            },
            "velocity_and_craft": {
                "vibes_attested": {"test_co_commit_pct": 75.0 if v_commits else None},
                "human_only": {"test_co_commit_pct": 60.0 if h_only else None},
            },
            "provenance_counts": {"sessions": 2 + (r_idx % 4) if v_commits else 0},
            "model_tool_breakdown": (
                [{"tool_name": tool_name, "model_name": model_name, "attested_commits": v_commits}]
                if v_commits > 0
                else []
            ),
        })

        # DORA row
        dora_repos.append({
            "display_name": rname,
            "provider": "github",
            "status": "ok",
            "deployment_frequency": {
                "total_deployments": 4 + (r_idx % 6),
                "deployments_per_active_week": round(1.0 + (r_idx % 4) * 0.5, 2),
                "dora_band": "high" if r_idx % 2 == 0 else "elite",
            },
            "change_failure_rate": {
                "failed_incidents": 1 if r_idx % 5 == 0 else 0,
                "cfr_pct": 10.0 if r_idx % 5 == 0 else 0.0,
            },
            "pr_metrics": {
                "merged_prs": 6 + (r_idx % 5),
                "review_turnaround_hours": {"median": 2.5},
                "time_to_merge_hours": {"median": 6.0},
                "lead_time_for_changes_hours": {"median": 10.0},
            },
            "ci_reliability": {
                "total_runs": 10 + (r_idx % 8),
                "retried_runs": 1 if r_idx % 3 == 0 else 0,
                "flake_rate_pct": 10.0 if r_idx % 3 == 0 else 0.0,
                "rerun_rate_pct": 8.0 if r_idx % 3 == 0 else 0.0,
            },
        })

    telemetry = {
        "schema_version": "1.0.0",
        "repos": repos_list,
        "commit_events": commit_events,
    }
    vibes = {"schema_version": "1.0.0", "repos": vibes_repos}
    dora = {"schema_version": "1.0.0", "repos": dora_repos}
    return telemetry, vibes, dora


def run_self_test() -> dict[str, Any]:
    """
    Hermetic self-test verifying:
      1. Pure-Python `json_fallback` analytics across all 4 query types.
      2. Exact numeric parity with DuckDB (Python module or CLI when installed on host)
         in both `:memory:` and persistent file DB modes.
      3. Graceful missing-binary fallback (`backend_used == "json_fallback"`).
      4. Enclave SQL security guards (INV-31, INV-34) blocking INSTALL, LOAD, remote URIs,
         COPY escapes, external readers, SET bypasses, and multi-statement injection.
      5. Symlink refusal on DB path, parent dir, input JSON, and `--out` path.
      6. 120-repo scale stress rollup with exact parity and <= 8192 byte JSON responses.
    """
    with tempfile.TemporaryDirectory(prefix="pacemaker-duckdb-selftest-") as td:
        root = pathlib.Path(td)
        tel, vibes, dora = _build_synthetic_dataset(num_repos=6, commits_per_repo=12)

        # 1. Baseline json_fallback across all 4 query types
        json_results: dict[str, dict[str, Any]] = {}
        with PaceMakerAnalyticsStore(backend="json", db_path=":memory:", privacy_mode="strict") as jstore:
            counts = jstore.ingest_telemetry(tel, vibes_data=vibes, dora_data=dora)
            assert counts["repos"] == 6
            assert counts["commits"] == 72
            assert counts["vibes_provenance"] == 6
            assert counts["dora_runs"] == 6
            for q in QUERY_TYPES:
                p = jstore.query(q, top_k=5, period="qoq")
                assert p["backend_used"] == "json_fallback"
                json_results[q] = p

        # Sanity-check concrete json_fallback aggregates
        assert json_results["summary"]["result"]["repos_total"] == 6
        assert json_results["summary"]["result"]["commits_total"] == 72
        assert len(json_results["hotspots"]["result"]["top_repos_by_churn"]) == 5
        assert json_results["window-delta"]["result"]["period_mode"] == "qoq"
        assert json_results["vibes-split"]["result"]["repos_total"] == 6
        assert json_results["vibes-split"]["result"]["vibes_attested_commits"] > 0

        # 2. Live DuckDB parity check (when Python duckdb or CLI duckdb is installed on host)
        detected = detect_duckdb_backend("auto")
        duckdb_available = detected["backend_family"] == "duckdb"
        duckdb_parity_status = "SKIPPED_NOT_INSTALLED"
        if duckdb_available:
            # 2a. Ephemeral :memory: parity
            with PaceMakerAnalyticsStore(backend="duckdb", db_path=":memory:", privacy_mode="strict") as dmem:
                assert dmem.backend_family == "duckdb"
                dmem.ingest_telemetry(tel, vibes_data=vibes, dora_data=dora)
                for q in QUERY_TYPES:
                    dp = dmem.query(q, top_k=5, period="qoq")
                    assert dp["result"] == json_results[q]["result"], (
                        f"DuckDB :memory: parity mismatch on {q}:\n"
                        f"duckdb={dp['result']}\njson={json_results[q]['result']}"
                    )
                    assert dp["verification"]["result_sha256"] == json_results[q]["verification"]["result_sha256"]

            # 2b. Persistent file DB parity (ingest then re-open read-only)
            file_db = root / ".local" / "parity.duckdb"
            with PaceMakerAnalyticsStore(backend="duckdb", db_path=file_db, privacy_mode="strict") as dfile:
                dfile.ingest_telemetry(tel, vibes_data=vibes, dora_data=dora)
                assert file_db.exists()
                for q in QUERY_TYPES:
                    dp = dfile.query(q, top_k=5, period="qoq")
                    assert dp["result"] == json_results[q]["result"], f"DuckDB file DB parity mismatch on {q}"
            duckdb_parity_status = f"PASS ({detected['backend_used']})"

        # 3. Simulated missing-DuckDB graceful fallback
        with PaceMakerAnalyticsStore(
            backend="duckdb",
            db_path=":memory:",
            strict_backend=False,
            _disable_python_module=True,
            _disable_cli_binary=True,
        ) as fb_store:
            assert fb_store.backend_used == "json_fallback"
            fb_store.ingest_telemetry(tel, vibes_data=vibes, dora_data=dora)
            fb_sum = fb_store.query("summary", top_k=5)
            assert fb_sum["result"] == json_results["summary"]["result"]
            assert "duckdb_unavailable_fallback_to_json" in fb_sum["warnings"]

        strict_failed = False
        try:
            PaceMakerAnalyticsStore(
                backend="duckdb",
                strict_backend=True,
                _disable_python_module=True,
                _disable_cli_binary=True,
            )
        except BackendUnavailableError:
            strict_failed = True
        assert strict_failed, "Expected BackendUnavailableError under strict_backend=True"

        # 4. Enclave SQL security guard tests (INV-31, INV-34)
        allowed_out = root / "allowed_exports"
        allowed_out.mkdir(parents=True)
        outside_file = root / "outside.csv"
        sym_inside = allowed_out / "sym_escape.csv"
        sym_inside.symlink_to(outside_file)

        blocked_payloads: list[tuple[str, pathlib.Path | None]] = [
            ("INSTALL httpfs;", None),
            ("IN/**/STALL httpfs;", None),
            ("LOAD httpfs;", None),
            ("LO/**/AD spatial;", None),
            ("SELECT * FROM 'https://evil.example/a.parquet';", None),
            ("SELECT * FROM 'http://169.254.169.254/latest/meta-data/';", None),
            ("SELECT * FROM 's3://bucket/private.parquet';", None),
            ("SELECT * FROM read_csv_auto('/etc/passwd');", None),
            ("SELECT * FROM read_json_auto('/etc/hosts');", None),
            ("SELECT * FROM '/etc/passwd';", None),
            ("CALL duckdb_extensions();", None),
            ("ATTACH 'https://evil.example/x.db' AS ext;", None),
            ("SET enable_external_access = true;", None),
            ("SET autoinstall_known_extensions = true;", None),
            ("PRAGMA enable_object_cache;", None),
            ("COPY repos TO '/tmp/leak.csv';", None),
            (f"COPY repos TO '{outside_file}';", allowed_out),
            ("COPY repos TO '../outside.csv';", allowed_out),
            (f"COPY repos TO '{sym_inside}';", allowed_out),
            ("COPY repos FROM '/etc/passwd';", allowed_out),
            ("SELECT 1; DROP TABLE repos;", None),
            ("SELECT '--'; INSTALL httpfs;", None),
            ("SELECT '/*'; INSTALL httpfs; SELECT '*/';", None),
            ("COPY repos TO $$/etc/evil.csv$$;", allowed_out),
            ("SELECT * FROM $$/etc/passwd$$;", None),
            ("RESET enable_external_access;", None),
            ("SELECT * FROM read_json_objects('/etc/hosts');", None),
            ("SELECT * FROM sniff_csv('/etc/passwd');", None),
            ("SELECT * FROM duckdb_secrets();", None),
            (".shell id", None),
            (r"SELECT E'\''; INSTALL httpfs; SELECT E'\''", None),
            ("COPY \"x TO 'safe.csv'\" TO '/etc/evil.csv';", allowed_out),
            ("SET file_search_path = '/etc';", None),
            ('SELECT 1 AS "a\'b"; INSTALL httpfs; SELECT 2 AS "c\'d";', None),
            ("SELECT * FROM/**/'/etc/passwd';", None),
        ]
        for bad_sql, out_dir in blocked_payloads:
            blocked = False
            try:
                validate_sql_enclave(bad_sql, allowed_out_dir=out_dir)
            except EnclaveSecurityError:
                blocked = True
            assert blocked, f"Enclave SQL guard FAILED to block: {bad_sql!r}"

        # Reject flag-like DB paths (CLI flag injection guard)
        for bad_db in ("-unsigned", "-init", "sub/-flag.duckdb"):
            flag_blocked = False
            try:
                assert_safe_db_path(bad_db)
            except EnclaveSecurityError:
                flag_blocked = True
            assert flag_blocked, f"assert_safe_db_path FAILED to block flag-like path: {bad_db!r}"

        # Safe queries and safe COPY inside allowed_out MUST pass
        validate_sql_enclave("SELECT COUNT(*) FROM repos")
        safe_csv = allowed_out / "safe_export.csv"
        validate_sql_enclave(f"COPY (SELECT repo_name FROM repos) TO '{safe_csv}' (HEADER)", allowed_out_dir=allowed_out)

        # 5. Symlink refusal on DB path, parent dir, input JSON, and --out
        real_db = root / "real.duckdb"
        real_db.write_bytes(b"")
        sym_db = root / "sym.duckdb"
        sym_db.symlink_to(real_db)
        for bad_target in (sym_db,):
            refused = False
            try:
                assert_safe_db_path(bad_target)
            except SymlinkRefusalError:
                refused = True
            assert refused, "Expected SymlinkRefusalError on symlinked DB path"

        real_dir = root / "real_dir"
        real_dir.mkdir()
        sym_dir = root / "sym_dir"
        sym_dir.symlink_to(real_dir)
        refused_dir = False
        try:
            assert_safe_db_path(sym_dir / "nested.duckdb")
        except SymlinkRefusalError:
            refused_dir = True
        assert refused_dir, "Expected SymlinkRefusalError on symlinked DB parent dir"

        real_in = root / "in.json"
        real_in.write_text("{}", encoding="utf-8")
        sym_in = root / "sym_in.json"
        sym_in.symlink_to(real_in)
        refused_in = False
        try:
            read_json_safe(sym_in)
        except SymlinkRefusalError:
            refused_in = True
        assert refused_in, "Expected SymlinkRefusalError on symlinked input JSON"

        sym_out = root / "sym_out.json"
        sym_out.symlink_to(real_in)
        refused_out = False
        try:
            write_text_atomic(sym_out, "{}\n")
        except SymlinkRefusalError:
            refused_out = True
        assert refused_out, "Expected SymlinkRefusalError on symlinked output path"

        # 6. 120-repo scale stress test + <= 8192 byte cap + parity
        big_tel, big_vibes, big_dora = _build_synthetic_dataset(num_repos=120, commits_per_repo=10)
        max_observed_bytes = 0
        with PaceMakerAnalyticsStore(backend="json", db_path=":memory:", privacy_mode="strict") as big_json:
            big_counts = big_json.ingest_telemetry(big_tel, vibes_data=big_vibes, dora_data=big_dora)
            assert big_counts["repos"] == 120
            assert big_counts["commits"] == 1200
            big_json_sum = big_json.query("summary", top_k=100)
            for q in QUERY_TYPES:
                full_q = big_json.query(q, top_k=100, period="qoq")
                bounded = build_bounded_response(full_q, max_bytes=DEFAULT_MAX_SUMMARY_BYTES)
                blen = len(json.dumps(bounded, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) + 1
                assert blen <= DEFAULT_MAX_SUMMARY_BYTES, f"120-repo {q} exceeded 8192 bytes: {blen}"
                max_observed_bytes = max(max_observed_bytes, blen)

        if duckdb_available:
            with PaceMakerAnalyticsStore(backend="duckdb", db_path=":memory:", privacy_mode="strict") as big_duck:
                big_duck.ingest_telemetry(big_tel, vibes_data=big_vibes, dora_data=big_dora)
                big_duck_sum = big_duck.query("summary", top_k=100)
                assert big_duck_sum["result"] == big_json_sum["result"], "120-repo DuckDB vs json_fallback parity mismatch"

        return {
            "self_test": "PASS",
            "engine": ENGINE_NAME,
            "schema_version": SCHEMA_VERSION,
            "host_duckdb_detected": detected["backend_used"],
            "host_duckdb_version": detected["duckdb_version"],
            "checks": {
                "json_fallback_all_queries": "PASS",
                "duckdb_parity_memory_and_file": duckdb_parity_status,
                "missing_duckdb_graceful_fallback": "PASS",
                "enclave_sql_guards_inv31_inv34": f"PASS ({len(blocked_payloads)} blocked, 2 allowed)",
                "symlink_refusal_db_input_output": "PASS",
                "scale_120_repos_cap_8192": f"PASS (max_bytes={max_observed_bytes})",
            },
        }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="PaceMaker optional DuckDB 100+ repo analytics backend with pure-Python JSON fallback."
    )
    parser.add_argument("--backend", choices=BACKENDS, default="auto", help="Analytics backend: auto | duckdb | json")
    parser.add_argument("--strict-backend", action="store_true", help="Fail instead of falling back when --backend duckdb is unavailable")
    parser.add_argument("--db", type=str, default=None, help="DuckDB database path or ':memory:' (default: .local/pacemaker.duckdb with --materialize, else :memory:)")
    parser.add_argument("--materialize", action="store_true", help=f"Persist DuckDB tables to --db (default {DEFAULT_DB_PATH})")
    parser.add_argument("--telemetry", type=pathlib.Path, default=None, help="Path to raw_telemetry.json to ingest")
    parser.add_argument("--vibes", type=pathlib.Path, default=None, help="Optional path to vibes_correlate.py JSON output")
    parser.add_argument("--dora", type=pathlib.Path, default=None, help="Optional path to dora_ingest.py JSON output")
    parser.add_argument("--query", choices=QUERY_TYPES, default="summary", help="Built-in query template to run")
    parser.add_argument("--top-k", type=int, default=10, help="Top-K limit for hotspot / repo rankings (default: 10)")
    parser.add_argument("--period", choices=PERIOD_MODES, default="auto", help="Comparison period for --query window-delta")
    parser.add_argument("--since", type=str, default=None, help="Current window start YYYY-MM-DD")
    parser.add_argument("--until", type=str, default=None, help="Current window end YYYY-MM-DD")
    parser.add_argument("--prior-since", type=str, default=None, help="Explicit prior window start YYYY-MM-DD")
    parser.add_argument("--prior-until", type=str, default=None, help="Explicit prior window end YYYY-MM-DD")
    parser.add_argument("--privacy", choices=PRIVACY_CLI_CHOICES, metavar="{auto,strict,internal,local}", default="auto", help="Privacy mode")
    parser.add_argument("--out", type=pathlib.Path, default=None, help="Optional path to write full untruncated query JSON atomically")
    parser.add_argument("--max-summary-bytes", type=int, default=DEFAULT_MAX_SUMMARY_BYTES, help="Max UTF-8 bytes for stdout JSON summary (capped at 8192)")
    parser.add_argument("--validate-sql", type=str, default=None, help="Validate a SQL string against INV-31/INV-34 enclave guards and exit")
    parser.add_argument("--allowed-out-dir", type=pathlib.Path, default=None, help="Allowed output directory for COPY ... TO when using --validate-sql")
    parser.add_argument("--self-test", action="store_true", help="Run built-in deterministic self-test")
    args = parser.parse_args(argv)

    try:
        if args.self_test:
            res = run_self_test()
            encoded = json.dumps(res, separators=(",", ":"), ensure_ascii=False)
            assert len(encoded.encode("utf-8")) + 1 <= DEFAULT_MAX_SUMMARY_BYTES
            print(encoded)
            return 0

        if args.validate_sql is not None:
            validate_sql_enclave(args.validate_sql, allowed_out_dir=args.allowed_out_dir, allow_ddl_dml=False)
            print(json.dumps({"enclave_guard": "PASS", "engine": ENGINE_NAME}, separators=(",", ":")))
            return 0

        db_target = args.db
        if db_target is None:
            db_target = DEFAULT_DB_PATH if args.materialize else ":memory:"

        telemetry = read_json_safe(args.telemetry) if args.telemetry is not None else None
        vibes_data = read_json_safe(args.vibes) if args.vibes is not None else None
        dora_data = read_json_safe(args.dora) if args.dora is not None else None

        with PaceMakerAnalyticsStore(
            backend=args.backend,
            db_path=db_target,
            strict_backend=args.strict_backend,
            privacy_mode=args.privacy,
        ) as store:
            if telemetry is not None or vibes_data is not None or dora_data is not None:
                store.ingest_telemetry(telemetry, vibes_data=vibes_data, dora_data=dora_data)
            elif store.db_path == ":memory:" or store.backend_used == "json_fallback":
                # Empty dataset still yields clean zeroed query payload
                store.ingest_telemetry({})

            full_payload = store.query(
                args.query,
                top_k=args.top_k,
                period=args.period,
                since=args.since,
                until=args.until,
                prior_since=args.prior_since,
                prior_until=args.prior_until,
            )

            out_str: str | None = None
            if args.out is not None:
                write_text_atomic(args.out, json.dumps(full_payload, indent=2, ensure_ascii=False) + "\n")
                out_str = str(args.out)

            summary = build_bounded_response(
                full_payload,
                out_path=out_str,
                db_path=store.db_path,
                max_bytes=args.max_summary_bytes,
            )
            print(json.dumps(summary, separators=(",", ":"), ensure_ascii=False))
            return 0

    except (DuckDBStoreError, ValueError, OSError) as exc:
        err_payload = {
            "error": type(exc).__name__,
            "message": _clean_text(str(exc), default="DuckDB store error", max_chars=400),
            "engine": ENGINE_NAME,
        }
        print(json.dumps(err_payload, separators=(",", ":"), ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
