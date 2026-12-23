#!/usr/bin/env python3
"""Zero-dependency encode-only TOON (Token-Oriented Object Notation) serializer
and Axis A payload capper (`engine/toon_format.py`).

Pure Python 3.9+ stdlib only (zero external dependencies). Implements
`CrewFlashMob/docs/TOON-FORMAT-CONTRACT.md` with exact quoting, sanitization,
depth/cycle guard, and 3-stage capping parity against `lib/toon-format.js`.
"""

from __future__ import annotations

import json
import math
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

MAX_TOON_OUTPUT_BYTES = 8192
DEFAULT_FEED_TOON_MAX_BYTES = 4096
MAX_TOON_DEPTH = 16
MIN_CAP_TOON_BYTES = 64
MAX_INDENT_SPACES = 8

VALID_OUTPUT_FORMATS = ("json", "toon")
VALID_OUTPUT_FORMAT_SET = frozenset(VALID_OUTPUT_FORMATS)

VALID_TOON_DELIMITERS = (",", "\t", "|")
VALID_DELIMITER_SET = frozenset(VALID_TOON_DELIMITERS)

FORBIDDEN_PROTO_KEYS = frozenset({"__proto__", "constructor", "prototype"})
RESERVED_SCALAR_LITERALS = frozenset({
    "true",
    "false",
    "null",
    "NaN",
    "Infinity",
    "-Infinity",
    "+Infinity",
})

CORE_ENVELOPE_IDENTITY_KEYS = (
    "schema",
    "schemaVersion",
    "ok",
    "name",
    "stage",
    "slice",
    "handle",
    "id",
)

MIN_SAFE_INT = -(2**53 - 1)
MAX_SAFE_INT = 2**53 - 1

HTML_COMMENT_OPEN = "<!" + "--"
HTML_COMMENT_CLOSE = "--" + ">"
HTML_COMMENT_OPEN_SAFE = "<!- -"
HTML_COMMENT_CLOSE_SAFE = "- ->"

_UNICODE_WS_EXTRA = frozenset({0x1680, 0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF})
_SCALAR_QUOTE_CHARS = frozenset({58, 34, 92, 91, 93, 123, 125, 10, 13, 9})


class ToonFormatError(ValueError):
    """Fail-closed TOON serialization or CLI format validation error."""

    def __init__(self, code: str, message: str, details: Optional[Dict[str, Any]] = None) -> None:
        prefix = f"[{code}]"
        msg = str(message or "")
        super().__init__(msg if msg.startswith(prefix) else f"{prefix} {msg}")
        self.code = code
        self.details = details or {}


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _utf8_len(s: str) -> int:
    return len(s.encode("utf-8", "replace"))


def _validate_min_tabular_rows(raw: Any) -> int:
    val = 2 if raw is None else raw
    if not _is_strict_int(val) or val < 1:
        raise ToonFormatError("INVALID_MIN_TABULAR_ROWS", f"minTabularRows must be an integer >= 1, got '{val}'")
    return val


def _normalize_options(
    *,
    indent: int = 2,
    delimiter: str = ",",
    safe_board_markers: bool = True,
    max_depth: int = MAX_TOON_DEPTH,
    min_tabular_rows: int = 2,
    options: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if options is not None:
        if not isinstance(options, dict):
            raise ToonFormatError("INVALID_OPTIONS", "TOON options must be a dict")
        if "indent" in options:
            indent = options["indent"]
        if "delimiter" in options:
            delimiter = options["delimiter"]
        if "safeBoardMarkers" in options:
            safe_board_markers = options["safeBoardMarkers"]
        elif "safe_board_markers" in options:
            safe_board_markers = options["safe_board_markers"]
        if "maxDepth" in options:
            max_depth = options["maxDepth"]
        elif "max_depth" in options:
            max_depth = options["max_depth"]
        if "minTabularRows" in options:
            min_tabular_rows = options["minTabularRows"]
        elif "min_tabular_rows" in options:
            min_tabular_rows = options["min_tabular_rows"]

    if not _is_strict_int(indent) or indent < 1 or indent > MAX_INDENT_SPACES:
        raise ToonFormatError("INVALID_INDENT", f"indent must be an integer between 1 and {MAX_INDENT_SPACES}, got '{indent}'")
    if not isinstance(delimiter, str) or delimiter not in VALID_DELIMITER_SET:
        raise ToonFormatError("INVALID_DELIMITER", f"delimiter must be one of ',', '\\t', or '|', got '{delimiter}'")
    if not isinstance(safe_board_markers, bool):
        raise ToonFormatError("INVALID_OPTIONS", "safe_board_markers must be a bool")
    if not _is_strict_int(max_depth) or max_depth < 1:
        raise ToonFormatError("INVALID_MAX_DEPTH", f"max_depth must be a positive integer, got '{max_depth}'")
    if max_depth > MAX_TOON_DEPTH:
        raise ToonFormatError("MAX_DEPTH_EXCEEDED", f"max_depth ({max_depth}) exceeds MAX_TOON_DEPTH ({MAX_TOON_DEPTH})")
    min_rows = _validate_min_tabular_rows(min_tabular_rows)
    return {
        "indent": indent,
        "delimiter": delimiter,
        "safe_board_markers": safe_board_markers,
        "max_depth": max_depth,
        "min_tabular_rows": min_rows,
    }


def _is_whitespace_code_unit(code: int) -> bool:
    if code <= 0x20 or code == 0xA0:
        return True
    if code < 0x1680:
        return False
    return (0x2000 <= code <= 0x200A) or (code in _UNICODE_WS_EXTRA)


def _is_disallowed_control_byte(code: int) -> bool:
    return code not in (0x09, 0x0A, 0x0D) and (code <= 0x1F or code == 0x7F)


def sanitize_toon_string(raw: Any, safe_board_markers: bool = True) -> str:
    """Strip disallowed C0/DEL control bytes, replace lone surrogates, and neutralize HTML comment markers in O(N)."""
    s = str(raw)
    needs_strip = False
    for ch in s:
        code = ord(ch)
        if (0xD800 <= code <= 0xDFFF) or _is_disallowed_control_byte(code):
            needs_strip = True
            break
    if needs_strip:
        out: List[str] = []
        for ch in s:
            code = ord(ch)
            if 0xD800 <= code <= 0xDFFF:
                out.append("\uFFFD")
            elif not _is_disallowed_control_byte(code):
                out.append(ch)
        clean = "".join(out)
    else:
        clean = s
    if safe_board_markers:
        if HTML_COMMENT_OPEN in clean:
            clean = clean.replace(HTML_COMMENT_OPEN, HTML_COMMENT_OPEN_SAFE)
        if HTML_COMMENT_CLOSE in clean:
            clean = clean.replace(HTML_COMMENT_CLOSE, HTML_COMMENT_CLOSE_SAFE)
    return clean


def is_numeric_like_string_linear(s: str) -> bool:
    """Strict O(N) character-code numeric-like predicate matching lib/toon-format.js."""
    n = len(s)
    if n == 0:
        return False
    first = ord(s[0])
    start = 1 if (first == 43 or first == 45) else 0
    if start >= n:
        return False
    c_start = ord(s[start])
    starts_digit = 48 <= c_start <= 57
    starts_dot_digit = c_start == 46 and start + 1 < n and 48 <= ord(s[start + 1]) <= 57
    if not (starts_digit or starts_dot_digit):
        return False
    for i in range(start, n):
        c = ord(s[i])
        if not (
            (48 <= c <= 57)
            or (65 <= c <= 70)
            or (97 <= c <= 102)
            or c in (46, 95, 120, 88, 111, 79, 98, 66, 43, 45)
        ):
            return False
    return True


def _is_unquoted_key_linear(s: str) -> bool:
    if not s:
        return False
    c0 = ord(s[0])
    if not ((65 <= c0 <= 90) or (97 <= c0 <= 122) or c0 == 95):
        return False
    for ch in s[1:]:
        c = ord(ch)
        if not ((65 <= c <= 90) or (97 <= c <= 122) or (48 <= c <= 57) or c == 95 or c == 46):
            return False
    return True


def _quote_and_escape_linear(s: str) -> str:
    chunks = ['"']
    start = 0
    for i, ch in enumerate(s):
        c = ord(ch)
        esc: Optional[str] = None
        if c == 92:
            esc = "\\\\"
        elif c == 34:
            esc = '\\"'
        elif c == 10:
            esc = "\\n"
        elif c == 13:
            esc = "\\r"
        elif c == 9:
            esc = "\\t"
        if esc is not None:
            if i > start:
                chunks.append(s[start:i])
            chunks.append(esc)
            start = i + 1
    if start < len(s):
        chunks.append(s[start:])
    chunks.append('"')
    return "".join(chunks)


def _needs_scalar_quoting_linear(s: str, delimiter_code: int) -> bool:
    if not s:
        return True
    first = ord(s[0])
    if _is_whitespace_code_unit(first) or _is_whitespace_code_unit(ord(s[-1])):
        return True
    if first == 45 or first == 35:
        return True
    if s in RESERVED_SCALAR_LITERALS or is_numeric_like_string_linear(s):
        return True
    for ch in s:
        c = ord(ch)
        if c == delimiter_code or c in _SCALAR_QUOTE_CHARS:
            return True
    return False


def _format_key(raw_key: Any, safe_board_markers: bool) -> str:
    clean = sanitize_toon_string(raw_key, safe_board_markers)
    return clean if _is_unquoted_key_linear(clean) else _quote_and_escape_linear(clean)


def _format_primitive(val: Any, delimiter_code: int, safe_board_markers: bool) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    clean = sanitize_toon_string(val, safe_board_markers)
    return _quote_and_escape_linear(clean) if _needs_scalar_quoting_linear(clean, delimiter_code) else clean


def _classify_primitive(raw: Any) -> Optional[Tuple[str, Any]]:
    if raw is None:
        return ("primitive", None)
    if isinstance(raw, bool):
        return ("primitive", raw)
    if isinstance(raw, int):
        return ("primitive", raw if (MIN_SAFE_INT <= raw <= MAX_SAFE_INT) else str(raw))
    if isinstance(raw, float):
        if not math.isfinite(raw):
            return ("primitive", None)
        return ("primitive", 0 if raw == 0.0 else raw)
    if isinstance(raw, str):
        return ("primitive", raw)
    if callable(raw):
        return ("omit", None)
    return None


def _classify_node(raw: Any, ancestors: Optional[Set[int]]) -> Tuple[str, Any, Optional[int]]:
    direct = _classify_primitive(raw)
    if direct is not None:
        return (direct[0], direct[1], None)

    raw_id = id(raw)
    if ancestors is not None and raw_id in ancestors:
        raise ToonFormatError("CIRCULAR_REFERENCE", "Circular reference detected during TOON encoding")

    current = raw
    outer_id: Optional[int] = None
    to_json = getattr(current, "toJSON", None)
    if callable(to_json):
        if ancestors is not None:
            ancestors.add(raw_id)
        try:
            converted = to_json()
        finally:
            if ancestors is not None:
                ancestors.discard(raw_id)
        if converted is not raw:
            conv_direct = _classify_primitive(converted)
            if conv_direct is not None:
                return (conv_direct[0], conv_direct[1], None)
            if ancestors is not None and id(converted) in ancestors:
                raise ToonFormatError("CIRCULAR_REFERENCE", "Circular reference detected via toJSON()")
            outer_id = raw_id
            current = converted

    if isinstance(current, (list, tuple)):
        return ("array", current, outer_id)
    if isinstance(current, dict):
        return ("object", current, outer_id)
    return ("primitive", str(current), None)


def _extract_uniform_rows(
    el_nodes: Sequence[Tuple[str, Any, Optional[int]]],
    ancestors: Optional[Set[int]],
) -> Optional[Tuple[List[str], List[Dict[str, Any]]]]:
    columns: List[str] = []
    col_set: Set[str] = set()
    rows: List[Dict[str, Any]] = []
    for row_idx, (_, obj, outer_id) in enumerate(el_nodes):
        obj_id = id(obj)
        if ancestors is not None and (obj_id in ancestors or (outer_id is not None and outer_id in ancestors)):
            raise ToonFormatError("CIRCULAR_REFERENCE", "Circular reference detected inside array row")
        if ancestors is not None:
            ancestors.add(obj_id)
            if outer_id is not None:
                ancestors.add(outer_id)
        try:
            row_map: Dict[str, Any] = {}
            count = 0
            for raw_k, raw_v in obj.items():
                k = str(raw_k)
                if k in FORBIDDEN_PROTO_KEYS:
                    continue
                f_kind, f_val, _ = _classify_node(raw_v, ancestors)
                if f_kind == "omit":
                    continue
                if f_kind != "primitive":
                    return None
                if row_idx == 0:
                    if k not in col_set:
                        columns.append(k)
                        col_set.add(k)
                elif k not in col_set:
                    return None
                row_map[k] = f_val
                count += 1
            if (row_idx == 0 and not columns) or (row_idx > 0 and count != len(columns)):
                return None
            rows.append(row_map)
        finally:
            if ancestors is not None:
                if outer_id is not None:
                    ancestors.discard(outer_id)
                ancestors.discard(obj_id)
    return (columns, rows)


def is_uniform_primitive_object_array(
    arr: Any,
    options: Optional[Dict[str, Any]] = None,
    *,
    min_tabular_rows: Optional[int] = None,
) -> Dict[str, Any]:
    """Return {'uniform': bool, 'columns': list[str]} per TOON-FORMAT-CONTRACT.md §2.3(3)."""
    if options is not None and not isinstance(options, dict):
        raise ToonFormatError("INVALID_OPTIONS", "options must be a dict")
    raw_min = min_tabular_rows
    if raw_min is None and options is not None:
        raw_min = options.get("minTabularRows", options.get("min_tabular_rows"))
    min_rows = _validate_min_tabular_rows(raw_min)
    if not isinstance(arr, (list, tuple)) or len(arr) < min_rows:
        return {"uniform": False, "columns": []}
    el_nodes: List[Tuple[str, Any, Optional[int]]] = []
    for item in arr:
        node = _classify_node(item, None)
        if node[0] != "object":
            return {"uniform": False, "columns": []}
        el_nodes.append(node)
    extracted = _extract_uniform_rows(el_nodes, None)
    if extracted is None:
        return {"uniform": False, "columns": []}
    return {"uniform": True, "columns": extracted[0]}


class _Encoder:
    __slots__ = ("opts", "delim", "delim_code", "delim_marker", "safe", "max_depth", "ancestors", "lines", "_pads")

    def __init__(self, opts: Dict[str, Any]) -> None:
        self.opts = opts
        self.delim: str = opts["delimiter"]
        self.delim_code: int = ord(self.delim)
        self.delim_marker: str = "" if self.delim == "," else self.delim
        self.safe: bool = opts["safe_board_markers"]
        self.max_depth: int = opts["max_depth"]
        self.ancestors: Set[int] = set()
        self.lines: List[str] = []
        self._pads: List[str] = [""]

    def pad(self, level: int) -> str:
        indent = self.opts["indent"]
        while len(self._pads) <= level:
            self._pads.append(" " * (len(self._pads) * indent))
        return self._pads[level]

    def check_depth(self, depth: int) -> None:
        if depth > self.max_depth:
            raise ToonFormatError("MAX_DEPTH_EXCEEDED", f"TOON nesting depth ({depth}) exceeds max_depth ({self.max_depth})")

    def _enter(self, obj: Any, outer_id: Optional[int]) -> int:
        oid = id(obj)
        if oid in self.ancestors or (outer_id is not None and outer_id in self.ancestors):
            raise ToonFormatError("CIRCULAR_REFERENCE", "Circular reference detected during TOON encoding")
        self.ancestors.add(oid)
        if outer_id is not None:
            self.ancestors.add(outer_id)
        return oid

    def _leave(self, oid: int, outer_id: Optional[int]) -> None:
        if outer_id is not None:
            self.ancestors.discard(outer_id)
        self.ancestors.discard(oid)

    def extract_entries(self, obj: Dict[Any, Any]) -> List[Tuple[str, Tuple[str, Any, Optional[int]]]]:
        entries: List[Tuple[str, Tuple[str, Any, Optional[int]]]] = []
        for raw_k, raw_v in obj.items():
            k = str(raw_k)
            if k in FORBIDDEN_PROTO_KEYS:
                continue
            child = _classify_node(raw_v, self.ancestors)
            if child[0] == "omit":
                continue
            entries.append((k, child))
        return entries

    def emit_array(self, node: Tuple[str, Any, Optional[int]], header_prefix: str, pad_level: int, depth: int) -> None:
        self.check_depth(depth)
        arr = node[1]
        oid = self._enter(arr, node[2])
        try:
            n = len(arr)
            len_tag = f"[{n}{self.delim_marker}]"
            if n == 0:
                self.lines.append(f"{header_prefix}{len_tag}:")
                return
            self.check_depth(depth + 1)
            elements: List[Tuple[str, Any, Optional[int]]] = []
            all_prim = True
            all_obj = n >= self.opts["min_tabular_rows"]
            for el in arr:
                raw_n = _classify_node(el, self.ancestors)
                el_n = ("primitive", None, None) if raw_n[0] == "omit" else raw_n
                elements.append(el_n)
                if el_n[0] != "primitive":
                    all_prim = False
                if el_n[0] != "object":
                    all_obj = False
            if all_prim:
                joined = self.delim.join(_format_primitive(e[1], self.delim_code, self.safe) for e in elements)
                self.lines.append(f"{header_prefix}{len_tag}: {joined}")
                return
            if all_obj:
                self.check_depth(depth + 2)
                tabular = _extract_uniform_rows(elements, self.ancestors)
                if tabular is not None:
                    cols, rows = tabular
                    cols_hdr = self.delim.join(_format_key(c, self.safe) for c in cols)
                    self.lines.append(f"{header_prefix}{len_tag}{{{cols_hdr}}}:")
                    row_pad = self.pad(pad_level + 1)
                    for row in rows:
                        cells = [_format_primitive(row[c], self.delim_code, self.safe) for c in cols]
                        self.lines.append(f"{row_pad}{self.delim.join(cells)}")
                    return
            self.lines.append(f"{header_prefix}{len_tag}:")
            for el_n in elements:
                self.emit_list_item(el_n, pad_level + 1, depth + 1)
        finally:
            self._leave(oid, node[2])

    def emit_prop(self, key: str, val_node: Tuple[str, Any, Optional[int]], prefix: str, pad_level: int, depth: int) -> None:
        self.check_depth(depth)
        f_key = _format_key(key, self.safe)
        kind = val_node[0]
        if kind == "primitive":
            self.lines.append(f"{prefix}{f_key}: {_format_primitive(val_node[1], self.delim_code, self.safe)}")
            return
        if kind == "array":
            self.emit_array(val_node, f"{prefix}{f_key}", pad_level, depth)
            return
        oid = self._enter(val_node[1], val_node[2])
        try:
            entries = self.extract_entries(val_node[1])
            self.lines.append(f"{prefix}{f_key}:")
            sub_pad = self.pad(pad_level + 1)
            for ck, cv in entries:
                self.emit_prop(ck, cv, sub_pad, pad_level + 1, depth + 1)
        finally:
            self._leave(oid, val_node[2])

    def emit_list_item(self, el_node: Tuple[str, Any, Optional[int]], pad_level: int, depth: int) -> None:
        self.check_depth(depth)
        item_pad = self.pad(pad_level)
        kind = el_node[0]
        if kind == "primitive":
            self.lines.append(f"{item_pad}- {_format_primitive(el_node[1], self.delim_code, self.safe)}")
            return
        if kind == "array":
            self.emit_array(el_node, f"{item_pad}- ", pad_level, depth)
            return
        oid = self._enter(el_node[1], el_node[2])
        try:
            entries = self.extract_entries(el_node[1])
            if not entries:
                self.lines.append(f"{item_pad}-")
                return
            cont_pad = self.pad(pad_level + 1)
            self.emit_prop(entries[0][0], entries[0][1], f"{item_pad}- ", pad_level + 1, depth + 1)
            for ck, cv in entries[1:]:
                self.emit_prop(ck, cv, cont_pad, pad_level + 1, depth + 1)
        finally:
            self._leave(oid, el_node[2])


def encode_toon(
    value: Any,
    options: Optional[Dict[str, Any]] = None,
    *,
    indent: int = 2,
    delimiter: str = ",",
    safe_board_markers: bool = True,
    max_depth: int = MAX_TOON_DEPTH,
    min_tabular_rows: int = 2,
) -> str:
    """Deterministic O(N) encode-only TOON serializer (no trailing newline)."""
    opts = _normalize_options(
        indent=indent,
        delimiter=delimiter,
        safe_board_markers=safe_board_markers,
        max_depth=max_depth,
        min_tabular_rows=min_tabular_rows,
        options=options,
    )
    enc = _Encoder(opts)
    root = _classify_node(value, enc.ancestors)
    if root[0] == "omit":
        return "null"
    if root[0] == "primitive":
        return _format_primitive(root[1], enc.delim_code, enc.safe)
    if root[0] == "array":
        enc.emit_array(root, "", 0, 0)
        return "\n".join(enc.lines)
    oid = enc._enter(root[1], root[2])
    try:
        for k, v in enc.extract_entries(root[1]):
            enc.emit_prop(k, v, "", 0, 1)
    finally:
        enc._leave(oid, root[2])
    return "\n".join(enc.lines)


def _slice_utf8_clean(s: str, max_bytes: int) -> str:
    clean = sanitize_toon_string(s, safe_board_markers=False)
    if max_bytes <= 0:
        return ""
    if _utf8_len(clean) <= max_bytes:
        return clean
    lo, hi = 0, len(clean)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _utf8_len(clean[:mid]) <= max_bytes:
            lo = mid
        else:
            hi = mid - 1
    return clean[:lo]


def _clone_json_model(raw: Any, max_depth: int, depth: int = 0, ancestors: Optional[Set[int]] = None) -> Any:
    if ancestors is None:
        ancestors = set()
    if depth > max_depth:
        raise ToonFormatError("MAX_DEPTH_EXCEEDED", f"TOON nesting depth ({depth}) exceeds max_depth ({max_depth})")
    node = _classify_node(raw, ancestors)
    if node[0] == "omit":
        return None
    if node[0] == "primitive":
        return node[1]
    ref = node[1]
    oid, outer_id = id(ref), node[2]
    if oid in ancestors or (outer_id is not None and outer_id in ancestors):
        raise ToonFormatError("CIRCULAR_REFERENCE", "Circular reference detected during TOON capping")
    ancestors.add(oid)
    if outer_id is not None:
        ancestors.add(outer_id)
    try:
        if node[0] == "array":
            return [_clone_json_model(el, max_depth, depth + 1, ancestors) for el in ref]
        out: Dict[str, Any] = {}
        for rk, rv in ref.items():
            k = str(rk)
            if k in FORBIDDEN_PROTO_KEYS:
                continue
            cn = _classify_node(rv, ancestors)
            if cn[0] == "omit":
                continue
            out[k] = _clone_json_model(rv, max_depth, depth + 1, ancestors)
        return out
    finally:
        if outer_id is not None:
            ancestors.discard(outer_id)
        ancestors.discard(oid)


def _collect_arrays(node: Any, depth: int = 0, out: Optional[List[Tuple[Any, Any, List[Any], int]]] = None) -> List[Tuple[Any, Any, List[Any], int]]:
    if out is None:
        out = []
    if isinstance(node, list):
        for el in node:
            _collect_arrays(el, depth + 1, out)
    elif isinstance(node, dict):
        for k, v in node.items():
            if k in FORBIDDEN_PROTO_KEYS:
                continue
            if isinstance(v, list):
                out.append((node, k, v, depth))
                _collect_arrays(v, depth + 1, out)
            elif isinstance(v, dict):
                _collect_arrays(v, depth + 1, out)
    return out


def _collect_strings(node: Any, out: Optional[List[Tuple[Any, Any, int]]] = None) -> List[Tuple[Any, Any, int]]:
    if out is None:
        out = []
    if isinstance(node, list):
        for i, v in enumerate(node):
            if isinstance(v, str):
                out.append((node, i, _utf8_len(v)))
            elif isinstance(v, (dict, list)):
                _collect_strings(v, out)
    elif isinstance(node, dict):
        for k, v in node.items():
            if k in FORBIDDEN_PROTO_KEYS:
                continue
            if isinstance(v, str):
                out.append((node, k, _utf8_len(v)))
            elif isinstance(v, (dict, list)):
                _collect_strings(v, out)
    return out


def _cap_root_string(s: str, max_bytes: int, opts: Dict[str, Any]) -> str:
    lo, hi = 0, _utf8_len(s)
    best = encode_toon("...", opts)
    if _utf8_len(best) > max_bytes:
        best = encode_toon("", opts)
    while lo <= hi:
        mid = (lo + hi) // 2
        prefix = _slice_utf8_clean(s, mid)
        cand = encode_toon(f"{prefix}..." if len(prefix) < len(s) else prefix, opts)
        if _utf8_len(cand) <= max_bytes:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def cap_toon_payload(
    value: Any,
    max_bytes: int = MAX_TOON_OUTPUT_BYTES,
    options: Optional[Dict[str, Any]] = None,
    **kwargs: Any,
) -> str:
    """3-stage structural TOON capper enforcing <= max_bytes UTF-8 bytes without mid-line slicing."""
    if not _is_strict_int(max_bytes) or max_bytes < MIN_CAP_TOON_BYTES:
        raise ToonFormatError("INVALID_MAX_BYTES", f"cap_toon_payload max_bytes must be >= {MIN_CAP_TOON_BYTES}, got '{max_bytes}'")
    opts = _normalize_options(options=options, **kwargs)
    full_toon = encode_toon(value, opts)
    full_bytes = _utf8_len(full_toon)
    if full_bytes <= max_bytes:
        return full_toon

    cloned = _clone_json_model(value, opts["max_depth"])
    if not isinstance(cloned, (dict, list)):
        return _cap_root_string(str(cloned), max_bytes, opts)

    base_omitted = 0
    if isinstance(cloned, dict):
        om = cloned.get("omittedRows")
        if _is_strict_int(om) and om > 0:
            base_omitted = om
        working: Dict[str, Any] = cloned
    else:
        working = {"items": cloned, "truncated": True, "omittedRows": 0}

    # Stage A: binary-search trim largest arrays first
    dropped = 0
    cur_bytes = full_bytes
    while cur_bytes > max_bytes:
        targets = [t for t in _collect_arrays(working) if len(t[2]) > 0]
        if not targets:
            break
        targets.sort(key=lambda t: (-len(t[2]), -t[3]))
        holder, key, full_arr, _ = targets[0]
        orig_len = len(full_arr)
        prior_dropped = dropped
        holder[key] = []
        dropped += orig_len
        working["truncated"] = True
        working["omittedRows"] = base_omitted + dropped
        zero_enc = encode_toon(working, opts)
        zero_bytes = _utf8_len(zero_enc)
        if zero_bytes > max_bytes:
            cur_bytes = zero_bytes
            continue
        lo, hi = 0, orig_len - 1
        if orig_len > 512 and cur_bytes > max_bytes:
            est = min(orig_len - 1, max(16, math.ceil(orig_len * (max_bytes / cur_bytes) * 1.5)))
            holder[key] = full_arr[:est]
            working["omittedRows"] = base_omitted + prior_dropped + (orig_len - est)
            if _utf8_len(encode_toon(working, opts)) > max_bytes:
                hi = est - 1
        best_enc = zero_enc
        best_keep = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            holder[key] = full_arr[:mid]
            working["truncated"] = True
            working["omittedRows"] = base_omitted + prior_dropped + (orig_len - mid)
            cand = encode_toon(working, opts)
            if _utf8_len(cand) <= max_bytes:
                best_enc = cand
                best_keep = mid
                lo = mid + 1
            else:
                hi = mid - 1
        holder[key] = full_arr[:best_keep]
        working["omittedRows"] = base_omitted + prior_dropped + (orig_len - best_keep)
        return best_enc

    total_omitted = base_omitted + dropped
    working["truncated"] = True
    working["omittedRows"] = total_omitted

    # Stage B: clamp oversized string scalars (>128 B, then >16 B) on UTF-8 boundaries
    for threshold in (128, 16):
        str_targets = [t for t in _collect_strings(working) if t[2] > threshold]
        str_targets.sort(key=lambda t: -t[2])
        for holder, key, blen in str_targets:
            full_str = holder[key]
            holder[key] = "..."
            min_enc = encode_toon(working, opts)
            if _utf8_len(min_enc) > max_bytes:
                continue
            lo, hi = 0, blen
            best_enc = min_enc
            while lo <= hi:
                mid = (lo + hi) // 2
                prefix = _slice_utf8_clean(full_str, mid)
                holder[key] = f"{prefix}..." if len(prefix) < len(full_str) else prefix
                cand = encode_toon(working, opts)
                if _utf8_len(cand) <= max_bytes:
                    best_enc = cand
                    lo = mid + 1
                else:
                    hi = mid - 1
            return best_enc

    stage_c = encode_toon(working, opts)
    if _utf8_len(stage_c) <= max_bytes:
        return stage_c

    # Stage C: minimal valid TOON truncation envelope
    preserved: List[Tuple[str, Any]] = []
    for k in CORE_ENVELOPE_IDENTITY_KEYS:
        if k not in working:
            continue
        v = working[k]
        if v is None or isinstance(v, (bool, int, float)):
            preserved.append((k, v))
        elif isinstance(v, str):
            preserved.append((k, f"{_slice_utf8_clean(v, 45)}..." if len(v) > 48 else v))
    for keep in range(len(preserved), -1, -1):
        env_obj = {k: v for k, v in preserved[:keep]}
        env_obj["truncated"] = True
        env_obj["omittedRows"] = total_omitted
        cand = encode_toon(env_obj, opts)
        if _utf8_len(cand) <= max_bytes:
            return cand
    return encode_toon({"truncated": True}, opts)


def estimate_toon_savings(
    value: Any,
    options: Optional[Dict[str, Any]] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    """Compute compact JSON vs TOON UTF-8 byte & token savings ($0.00 cost; savedPct on 0..100 scale)."""
    opts = _normalize_options(options=options, **kwargs)
    toon_str = encode_toon(value, opts)
    normalized = _clone_json_model(value, opts["max_depth"])
    json_str = json.dumps(normalized, separators=(",", ":"), ensure_ascii=False)
    json_bytes = _utf8_len(json_str)
    toon_bytes = _utf8_len(toon_str)
    saved_bytes = json_bytes - toon_bytes
    raw_pct = round(((saved_bytes / json_bytes) * 100.0), 2) if json_bytes > 0 else 0.0
    saved_pct: Any = 0 if raw_pct == 0.0 else raw_pct
    return {
        "jsonBytes": json_bytes,
        "toonBytes": toon_bytes,
        "savedBytes": saved_bytes,
        "savedPct": saved_pct,
        "estJsonTokens": math.ceil(json_bytes / 4),
        "estToonTokens": math.ceil(toon_bytes / 4),
    }


def parse_output_format_flag(raw: Any, default_fmt: str = "json") -> str:
    """Fail-closed validator returning 'json' or 'toon'."""
    if not isinstance(default_fmt, str) or default_fmt not in VALID_OUTPUT_FORMAT_SET:
        raise ToonFormatError("INVALID_OUTPUT_FORMAT", f"Invalid default format '{default_fmt}': expected 'json' or 'toon'")
    if raw is None:
        return default_fmt
    if not isinstance(raw, str):
        raise ToonFormatError("INVALID_OUTPUT_FORMAT", f"Invalid --format value '{raw}': expected 'json' or 'toon'")
    norm = raw.strip().lower()
    if norm not in VALID_OUTPUT_FORMAT_SET:
        raise ToonFormatError("INVALID_OUTPUT_FORMAT", f"Invalid --format value '{raw}': expected 'json' or 'toon'")
    return norm


def resolve_cli_output_format(
    fmt_arg: Optional[str],
    *,
    toon_flag: bool = False,
    json_flag: bool = False,
    summary_json_flag: bool = False,
    default_fmt: str = "json",
) -> str:
    """Resolve and fail-closed validate CLI --format / --toon / --json / --summary-json flags."""
    parsed = parse_output_format_flag(fmt_arg, default_fmt=default_fmt) if fmt_arg is not None else None
    if fmt_arg is not None and parsed == "json" and toon_flag:
        raise ToonFormatError("CONFLICTING_OUTPUT_FORMAT", "Conflicting flags: --format json cannot be combined with --toon")
    wants_toon = bool(toon_flag or parsed == "toon")
    if wants_toon and json_flag:
        raise ToonFormatError("CONFLICTING_OUTPUT_FORMAT", "Conflicting flags: --json cannot be combined with --format toon or --toon")
    if wants_toon and summary_json_flag:
        raise ToonFormatError("CONFLICTING_OUTPUT_FORMAT", "Conflicting flags: --summary-json cannot be combined with --format toon or --toon")
    return "toon" if wants_toon else (parsed or default_fmt)


# Spec-aligned camelCase aliases matching lib/toon-format.js
isNumericLikeStringLinear = is_numeric_like_string_linear
isUniformPrimitiveObjectArray = is_uniform_primitive_object_array
encodeToon = encode_toon
capToonPayload = cap_toon_payload
estimateToonSavings = estimate_toon_savings
parseOutputFormatFlag = parse_output_format_flag
