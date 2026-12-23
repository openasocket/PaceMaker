#!/usr/bin/env python3
"""Hermetic unit & CLI integration tests for PaceMaker TOON encode-only adoption."""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT / "engine"
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

import analyze_velocity as av_mod  # noqa: E402
import bus_factor as bf_mod  # noqa: E402
import compute_metrics as cm_mod  # noqa: E402
import dora_ingest as dora_mod  # noqa: E402
import toon_format as tf  # noqa: E402


def _git(repo: pathlib.Path, args: list[str], extra_env: dict[str, str] | None = None) -> str:
    env = dict(os.environ)
    env.update({
        "GIT_AUTHOR_NAME": "Toon Tester",
        "GIT_AUTHOR_EMAIL": "toon@example.com",
        "GIT_COMMITTER_NAME": "Toon Tester",
        "GIT_COMMITTER_EMAIL": "toon@example.com",
    })
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgSign=false", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {args} failed: {proc.stderr}")
    return proc.stdout.strip()


def _make_synthetic_repo(repo_dir: pathlib.Path, name: str, author_pair: bool = False) -> None:
    (repo_dir / "src" / "core").mkdir(parents=True, exist_ok=True)
    (repo_dir / "src" / "billing").mkdir(parents=True, exist_ok=True)
    (repo_dir / "tests").mkdir(parents=True, exist_ok=True)
    _git(repo_dir, ["init", "-b", "main"])
    _git(repo_dir, ["config", "user.name", "Toon Tester"])
    _git(repo_dir, ["config", "user.email", "toon@example.com"])

    for i in range(6):
        day = f"2026-03-{2 + i * 2:02d}T12:00:00Z"
        (repo_dir / "src" / "core" / f"mod_{i}.py").write_text(
            f"def fn_{i}(x):\n    return x + {i}\n", encoding="utf-8"
        )
        (repo_dir / "src" / "billing" / "ledger.py").write_text(
            f"def bill(v):\n    return v * {i + 1}\n", encoding="utf-8"
        )
        (repo_dir / "tests" / f"test_mod_{i}.py").write_text(
            f"def test_{i}():\n    assert {i} == {i}\n", encoding="utf-8"
        )
        _git(repo_dir, ["add", "."])
        extra = {"GIT_AUTHOR_DATE": day, "GIT_COMMITTER_DATE": day}
        if author_pair and i % 2 == 1:
            extra.update({
                "GIT_AUTHOR_NAME": "Second Dev",
                "GIT_AUTHOR_EMAIL": "second@example.com",
                "GIT_COMMITTER_NAME": "Second Dev",
                "GIT_COMMITTER_EMAIL": "second@example.com",
            })
        _git(repo_dir, ["commit", "-m", f"feat({name}): step {i}"], extra_env=extra)


class TestToonFormatContract(unittest.TestCase):
    def test_numeric_like_string_linear_parity(self) -> None:
        must_quote = [
            "0", "42", "01", "0x1f", "0x10", "0o755", "0b1010",
            "3.14", "-3.14", "+1", ".5", "1e-6", "100_000", "2026-12-23",
        ]
        for s in must_quote:
            self.assertTrue(tf.isNumericLikeStringLinear(s), f"Expected numeric-like: {s!r}")
            self.assertEqual(tf.encode_toon(s), f'"{s}"')

        must_not_quote = ["F-01", "src/auth.js", "v1.2.0", "alpha_1", "foo.bar"]
        for s in must_not_quote:
            self.assertFalse(tf.isNumericLikeStringLinear(s), f"Expected non-numeric-like: {s!r}")
            self.assertEqual(tf.encode_toon(s), s)

        for non_num in ("", "+", "-", ".", "+.", "-."):
            self.assertFalse(tf.isNumericLikeStringLinear(non_num))

    def test_quoting_escaping_and_normalization(self) -> None:
        for lit in ("true", "false", "null", "NaN", "Infinity", "-Infinity", "+Infinity"):
            self.assertEqual(tf.encode_toon(lit), f'"{lit}"')
        self.assertEqual(tf.encode_toon(""), '""')
        self.assertEqual(tf.encode_toon(" lead"), '" lead"')
        self.assertEqual(tf.encode_toon("trail "), '"trail "')
        self.assertEqual(tf.encode_toon("\u00a0nbsp"), '"\u00a0nbsp"')
        self.assertEqual(tf.encode_toon("-dash"), '"-dash"')
        self.assertEqual(tf.encode_toon("#hash"), '"#hash"')
        self.assertEqual(tf.encode_toon("a,b"), '"a,b"')
        self.assertEqual(tf.encode_toon('a:b"c\\d\ne\rf\tg'), '"a:b\\"c\\\\d\\ne\\rf\\tg"')

        self.assertEqual(tf.encode_toon(None), "null")
        self.assertEqual(tf.encode_toon(True), "true")
        self.assertEqual(tf.encode_toon(False), "false")
        self.assertEqual(tf.encode_toon(-0.0), "0")
        self.assertEqual(tf.encode_toon(float("nan")), "null")
        self.assertEqual(tf.encode_toon(float("inf")), "null")
        self.assertEqual(tf.encode_toon(float("-inf")), "null")
        # Safe vs unsafe large int (BigInt parity)
        self.assertEqual(tf.encode_toon(9007199254740991), "9007199254740991")
        self.assertEqual(tf.encode_toon(9007199254740992), '"9007199254740992"')
        self.assertEqual(tf.encode_toon({}), "")

        # Forbidden prototype keys omitted
        out = tf.encode_toon({"__proto__": "bad", "constructor": "bad", "prototype": "bad", "ok": True})
        self.assertEqual(out, "ok: true")

    def test_control_bytes_surrogates_and_board_marker_neutralization(self) -> None:
        # NUL and C0/DEL stripped; lone surrogate replaced with U+FFFD
        cleaned = tf.sanitize_toon_string("hi\x00\x01\x07\x1f\x7f\ud800ok")
        self.assertEqual(cleaned, "hi\ufffdok")

        # Two-pass HTML comment neutralization across BOTH keys and values (incl. overlaps)
        adversarial = {
            "<!--spoof-->": "<!--->",
            "key<!---->": "<!---->",
            "end--->": "---> and --><!--->",
        }
        encoded = tf.encode_toon(adversarial)
        self.assertNotIn("<!--", encoded)
        self.assertNotIn("-->", encoded)
        self.assertIn("<!- -", encoded)
        self.assertIn("- ->", encoded)

    def test_cycle_detection_dag_sharing_and_max_depth(self) -> None:
        # Shared non-cyclic DAG object serializes cleanly
        shared = {"stage": "audit", "ok": True}
        dag = {"a": shared, "b": shared}
        encoded = tf.encode_toon(dag)
        self.assertIn("a:\n  stage: audit\n  ok: true", encoded)
        self.assertIn("b:\n  stage: audit\n  ok: true", encoded)

        # Direct dict cycle fails closed
        cyc: dict[str, object] = {"name": "loop"}
        cyc["self"] = cyc
        with self.assertRaises(tf.ToonFormatError) as ctx:
            tf.encode_toon(cyc)
        self.assertEqual(ctx.exception.code, "CIRCULAR_REFERENCE")

        # List cycle fails closed
        lcyc: list[object] = []
        lcyc.append(lcyc)
        with self.assertRaises(tf.ToonFormatError) as lctx:
            tf.encode_toon(lcyc)
        self.assertEqual(lctx.exception.code, "CIRCULAR_REFERENCE")

        # Depth limit MAX_TOON_DEPTH = 16
        node: dict[str, object] = {"leaf": 1}
        for _ in range(16):
            node = {"n": node}
        with self.assertRaises(tf.ToonFormatError) as dctx:
            tf.encode_toon(node)
        self.assertEqual(dctx.exception.code, "MAX_DEPTH_EXCEEDED")

        # Invalid delimiter fails closed
        with self.assertRaises(tf.ToonFormatError) as delctx:
            tf.encode_toon({"a": 1}, delimiter=";")
        self.assertEqual(delctx.exception.code, "INVALID_DELIMITER")

    def test_uniform_tabular_collapsing_and_yaml_fallback(self) -> None:
        payload = {
            "items": [
                {"id": "F-01", "file": "src/auth.js", "line": 42, "sev": "high"},
                {"sev": "med", "line": 108, "file": "src/db.js", "id": "F-02"},
            ],
            "tags": ["security", "graph", "toon"],
            "empty": [],
        }
        expected = (
            "items[2]{id,file,line,sev}:\n"
            "  F-01,src/auth.js,42,high\n"
            "  F-02,src/db.js,108,med\n"
            "tags[3]: security,graph,toon\n"
            "empty[0]:"
        )
        self.assertEqual(tf.encode_toon(payload), expected)

        # Pipe delimiter declares delimiter in header bracket
        pipe_out = tf.encode_toon(payload["items"], delimiter="|")
        self.assertTrue(pipe_out.startswith("[2|]{id|file|line|sev}:\n"))

        # Lossless YAML-style list fallback for heterogeneous / nested arrays
        irregular = {
            "events": [
                {"id": "E-01", "kind": "pushback", "paths": ["lib/a.js", "lib/b.js"]},
                {"id": "E-02", "kind": "note", "detail": {"round": 2}},
            ]
        }
        irr_out = tf.encode_toon(irregular)
        self.assertIn("events[2]:\n  - id: E-01\n    kind: pushback\n    paths[2]: lib/a.js,lib/b.js", irr_out)
        self.assertIn("  - id: E-02\n    kind: note\n    detail:\n      round: 2", irr_out)

    def test_cap_toon_payload_three_stages_and_no_stale_counts(self) -> None:
        # Stage A: trims whole rows cleanly with accurate [N] header and never mutates input
        big = {
            "schema": "pacemaker.test.v1",
            "ok": True,
            "repos": [
                {
                    "repo_id": f"org/service-{i:03d}",
                    "status": "analyzed",
                    "commits": 10 + i,
                    "cfr_pct": 2.5,
                    "flake_pct": 1.2,
                }
                for i in range(250)
            ],
        }
        orig_len = len(big["repos"])
        capped = tf.capToonPayload(big, 1024)
        self.assertEqual(len(big["repos"]), orig_len, "Caller payload must not be mutated")
        self.assertLessEqual(len(capped.encode("utf-8")), 1024)
        self.assertIn("truncated: true", capped)
        self.assertIn("omittedRows:", capped)
        m = re.search(r"repos\[(\d+)\]\{", capped)
        self.assertIsNotNone(m)
        declared_rows = int(m.group(1))
        # Count emitted data rows right after the header
        lines = capped.splitlines()
        hdr_idx = next(idx for idx, l in enumerate(lines) if l.startswith("repos["))
        data_rows = [l for l in lines[hdr_idx + 1:] if l.startswith("  ")]
        self.assertEqual(len(data_rows), declared_rows, "Header [N] must match emitted rows exactly")

        # Stage B: clamps oversized multi-byte UTF-8 string cleanly
        utf8_blob = {"schema": "utf8.v1", "ok": True, "notes": "€🚀" * 600}
        capped_b = tf.capToonPayload(utf8_blob, 256)
        self.assertLessEqual(len(capped_b.encode("utf-8")), 256)
        self.assertIn("truncated: true", capped_b)
        self.assertIn("...", capped_b)

        # Stage C: minimal fallback envelope on tight cap with many keys
        wide = {f"field_{i:03d}": f"value_{i:03d}" for i in range(100)}
        wide["schema"] = "wide.v1"
        wide["ok"] = True
        capped_c = tf.capToonPayload(wide, 96)
        self.assertLessEqual(len(capped_c.encode("utf-8")), 96)
        self.assertIn("truncated: true", capped_c)

        # Fail-closed on invalid max_bytes
        with self.assertRaises(tf.ToonFormatError) as mbctx:
            tf.capToonPayload({"ok": True}, 32)
        self.assertEqual(mbctx.exception.code, "INVALID_MAX_BYTES")

    def test_parse_and_resolve_output_format_flags(self) -> None:
        self.assertEqual(tf.parseOutputFormatFlag(None), "json")
        self.assertEqual(tf.parseOutputFormatFlag("json"), "json")
        self.assertEqual(tf.parseOutputFormatFlag(" TOON "), "toon")
        for bad in ("", "yaml", "csv", "bogus", 123):
            with self.assertRaises(tf.ToonFormatError):
                tf.parseOutputFormatFlag(bad)

        self.assertEqual(tf.resolve_cli_output_format(None, toon_flag=True), "toon")
        self.assertEqual(tf.resolve_cli_output_format("toon"), "toon")
        self.assertEqual(tf.resolve_cli_output_format("json", json_flag=True), "json")

        for kwargs in (
            {"fmt_arg": "toon", "json_flag": True},
            {"fmt_arg": None, "toon_flag": True, "json_flag": True},
            {"fmt_arg": "json", "toon_flag": True},
            {"fmt_arg": "toon", "summary_json_flag": True},
            {"fmt_arg": None, "toon_flag": True, "summary_json_flag": True},
        ):
            with self.assertRaises(tf.ToonFormatError):
                tf.resolve_cli_output_format(**kwargs)

    def test_empirical_savings_and_row_density_on_pacemaker_fixtures(self) -> None:
        # 1. Realistic 124-repo bus_factor payload (same shape as bus_factor --self-test stress fixture)
        bf_payload = {
            "schema_version": bf_mod.SCHEMA_VERSION,
            "engine": bf_mod.ENGINE_NAME,
            "status": "analyzed",
            "author_mode": "team",
            "privacy_mode": "strict",
            "public_share_safe": True,
            "window": {"since": "2026-01-01", "until": "2026-06-30"},
            "portfolio": {"repos_scanned": 124, "commits_analyzed": 10800, "source": "git"},
            "bus_factor": {
                "status": "analyzed",
                "unique_contributors_count": 12,
                "active_subsystems_count": 180,
                "eligible_subsystems_count": 140,
                "silo_subsystems_count": 20,
                "knowledge_silo_pct": 11.1,
                "eligible_silo_pct": 14.3,
                "min_bus_factor": 1,
                "median_bus_factor": 2,
                "silo_subsystems": [
                    {
                        "repo_display": f"Private Project {i:03d}",
                        "subsystem": f"subsystem-{i:02d}",
                        "commits": 12 + i,
                        "bus_factor": 1,
                        "top_contributor_share_pct": 92.5,
                        "risk_level": "HIGH",
                    }
                    for i in range(1, 21)
                ],
            },
            "hotspots": {
                "status": "analyzed",
                "files_evaluated": 640,
                "burning_files_count": 10,
                "oversized_churning_count": 6,
                "deeply_nested_churning_count": 4,
                "top_files": [
                    {
                        "rank": i,
                        "repo_display": f"Private Project {i:03d}",
                        "file": f"module_{i:02d}.py",
                        "language": "Python",
                        "touch_commits": 20 + i,
                        "line_churn": 450 + i * 25,
                        "prod_lines": 860 + i * 30,
                        "deep_nesting_rate_pct": 21.5,
                        "hotspot_score": 84.2 - i,
                        "severity": "HIGH",
                        "is_burning": True,
                    }
                    for i in range(1, 11)
                ],
            },
            "advisories": [],
            "repos": [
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
            ],
            "warnings": [],
            "verification": {"bus_factor_sha256": "a" * 64},
        }
        bf_uncapped = bf_mod.build_bounded_summary(bf_payload, cap_json=False)
        bf_savings = tf.estimateToonSavings(bf_uncapped)
        self.assertGreaterEqual(bf_savings["savedPct"], 30.0, f"Expected >=30% savings on bus_factor, got {bf_savings}")

        # Anti-double-truncation check: strictly more repos fit under 8192 B in TOON than compact JSON
        bf_json_capped = bf_mod.build_bounded_summary(bf_payload, max_bytes=8192, cap_json=True)
        bf_toon_capped = tf.capToonPayload(bf_uncapped, 8191)
        self.assertLessEqual(len((bf_toon_capped + "\n").encode("utf-8")), 8192)
        json_repo_count = len(bf_json_capped["repos"])
        m_repos = re.search(r"(?m)^repos\[(\d+)\]\{", bf_toon_capped)
        self.assertIsNotNone(m_repos)
        toon_repo_count = int(m_repos.group(1))
        self.assertGreater(
            toon_repo_count,
            json_repo_count,
            f"Expected TOON ({toon_repo_count}) > JSON ({json_repo_count}) repos under 8192 B",
        )

        # 2. Realistic 60-repo dora_ingest payload
        dora_payload = {
            "schema_version": dora_mod.SCHEMA_VERSION,
            "engine": dora_mod.ENGINE_NAME,
            "status": "analyzed",
            "mode": "offline_cache",
            "privacy_mode": "strict",
            "public_share_safe": True,
            "window": {"since": "2026-01-01", "until": "2026-06-30"},
            "portfolio": {
                "repos_total": 60,
                "repos_analyzed": 60,
                "deployment_frequency": {"deployments_per_active_week": 6.4, "dora_band": "high"},
                "change_failure_rate": {"cfr_pct": 4.2, "dora_band": "elite"},
                "ci_reliability": {"flake_rate_pct": 1.8, "rerun_rate_pct": 3.1},
            },
            "connectors": {},
            "repos": [
                {
                    "repo_id": f"private-repo-{i:03d}",
                    "provider": "github",
                    "status": "analyzed",
                    "pr_metrics": {
                        "review_turnaround_hours": {"median": 3.5},
                        "lead_time_for_changes_hours": {"median": 11.2},
                    },
                    "deployment_frequency": {"deployments_per_active_week": 5.0, "dora_band": "high"},
                    "change_failure_rate": {"cfr_pct": 4.0},
                    "ci_reliability": {"flake_rate_pct": 1.5, "rerun_rate_pct": 2.4},
                }
                for i in range(1, 61)
            ],
            "warnings": [],
            "verification": {"dora_sha256": "b" * 64},
        }
        dora_uncapped = dora_mod.build_bounded_summary(dora_payload, cap_json=False)
        dora_savings = tf.estimateToonSavings(dora_uncapped)
        self.assertGreaterEqual(dora_savings["savedPct"], 30.0, f"Expected >=30% savings on dora_ingest, got {dora_savings}")

        dora_json_capped = dora_mod.build_bounded_summary(dora_payload, max_bytes=8192, cap_json=True)
        dora_toon_capped = tf.capToonPayload(dora_uncapped, 8191)
        self.assertLessEqual(len((dora_toon_capped + "\n").encode("utf-8")), 8192)
        m_dora = re.search(r"(?m)^repos\[(\d+)\]\{", dora_toon_capped)
        self.assertIsNotNone(m_dora)
        self.assertGreater(int(m_dora.group(1)), len(dora_json_capped["repos"]))

    def test_end_to_end_four_engine_clis(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pacemaker-toon-cli-") as td:
            root = pathlib.Path(td)
            ws = root / "ws"
            out_dir = root / "out"
            cache_dir = root / "dora-cache"
            ws.mkdir()
            out_dir.mkdir()
            cache_dir.mkdir()

            _make_synthetic_repo(ws / "SecretAlphaApp", "SecretAlphaApp", author_pair=True)
            _make_synthetic_repo(ws / "SecretBetaSvc", "SecretBetaSvc", author_pair=True)

            home_str = str(pathlib.Path.home())

            # 1. analyze_velocity.py --format toon & --toon & fail-closed checks
            av_toon = subprocess.run(
                [
                    sys.executable, str(ENGINE_DIR / "analyze_velocity.py"),
                    "--root", str(ws), "--privacy", "strict", "--all-authors",
                    "--out", str(out_dir), "--format", "toon",
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(av_toon.returncode, 0, av_toon.stderr)
            self.assertLessEqual(len(av_toon.stdout.encode("utf-8")), 8192)
            self.assertIn("status: PASS", av_toon.stdout)
            self.assertIn("repos[2]{", av_toon.stdout)
            self.assertNotIn("SecretAlphaApp", av_toon.stdout)
            self.assertNotIn(home_str, av_toon.stdout)
            # On-disk JSON artifacts remain pure JSON
            raw_tel = json.loads((out_dir / "raw_telemetry.json").read_text(encoding="utf-8"))
            self.assertIn("layers", raw_tel)

            # Contradictory & invalid flags fail closed
            for bad_args in (
                ["--format", "yaml"],
                ["--json", "--format", "toon"],
                ["--summary-json", "--toon"],
            ):
                bad = subprocess.run(
                    [sys.executable, str(ENGINE_DIR / "analyze_velocity.py"), *bad_args],
                    capture_output=True, text=True, check=False,
                )
                self.assertNotEqual(bad.returncode, 0, f"Expected non-zero for analyze_velocity {bad_args}")

            # 2. dora_ingest.py --toon & --format json & fail-closed
            dora_out = out_dir / "dora.json"
            di_toon = subprocess.run(
                [
                    sys.executable, str(ENGINE_DIR / "dora_ingest.py"),
                    "--manifest", str(out_dir / "repo_manifest.json"),
                    "--privacy", "strict", "--offline", "--enclave",
                    "--cache-dir", str(cache_dir), "--out", str(dora_out), "--toon",
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(di_toon.returncode, 0, di_toon.stderr)
            self.assertLessEqual(len(di_toon.stdout.encode("utf-8")), 8192)
            self.assertIn("engine: pacemaker.dora_ingest", di_toon.stdout)
            self.assertNotIn(home_str, di_toon.stdout)
            self.assertIsInstance(json.loads(dora_out.read_text(encoding="utf-8")), dict)

            for bad_args in (["--format", "xml"], ["--json", "--toon"], ["--format", "json", "--toon"]):
                bad = subprocess.run(
                    [sys.executable, str(ENGINE_DIR / "dora_ingest.py"), *bad_args],
                    capture_output=True, text=True, check=False,
                )
                self.assertNotEqual(bad.returncode, 0, f"Expected non-zero for dora_ingest {bad_args}")

            # 3. bus_factor.py --format toon & fail-closed
            bf_out = out_dir / "bus_factor.json"
            bf_toon = subprocess.run(
                [
                    sys.executable, str(ENGINE_DIR / "bus_factor.py"),
                    "--root", str(ws), "--privacy", "strict", "--all-authors",
                    "--out", str(bf_out), "--format", "toon",
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(bf_toon.returncode, 0, bf_toon.stderr)
            self.assertLessEqual(len(bf_toon.stdout.encode("utf-8")), 8192)
            self.assertIn("engine: pacemaker.bus_factor", bf_toon.stdout)
            self.assertIn("repos[2]{", bf_toon.stdout)
            self.assertNotIn("SecretAlphaApp", bf_toon.stdout)
            self.assertNotIn(home_str, bf_toon.stdout)
            self.assertIsInstance(json.loads(bf_out.read_text(encoding="utf-8")), dict)

            for bad_args in (["--format", "csv"], ["--json", "--format", "toon"]):
                bad = subprocess.run(
                    [sys.executable, str(ENGINE_DIR / "bus_factor.py"), *bad_args],
                    capture_output=True, text=True, check=False,
                )
                self.assertNotEqual(bad.returncode, 0, f"Expected non-zero for bus_factor {bad_args}")

            # 4. compute_metrics.py --format toon & --toon & fail-closed
            metrics_out = out_dir / "metrics_story.json"
            cm_toon = subprocess.run(
                [
                    sys.executable, str(ENGINE_DIR / "compute_metrics.py"),
                    "--telemetry", str(out_dir / "raw_telemetry.json"),
                    "--manifest", str(out_dir / "repo_manifest.json"),
                    "--dora", str(dora_out), "--bus-factor", str(bf_out),
                    "--style", "social", "--out", str(metrics_out), "--format", "toon",
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(cm_toon.returncode, 0, cm_toon.stderr)
            self.assertLessEqual(len(cm_toon.stdout.encode("utf-8")), 8192)
            self.assertIn("status: PASS", cm_toon.stdout)
            self.assertIn("scorecard[7]{", cm_toon.stdout)
            self.assertNotIn("SecretAlphaApp", cm_toon.stdout)
            self.assertNotIn(home_str, cm_toon.stdout)
            self.assertIsInstance(json.loads(metrics_out.read_text(encoding="utf-8")), dict)

            for bad_args in (["--format", "bogus"], ["--json", "--toon"], ["--summary-json", "--format", "toon"]):
                bad = subprocess.run(
                    [sys.executable, str(ENGINE_DIR / "compute_metrics.py"), *bad_args],
                    capture_output=True, text=True, check=False,
                )
                self.assertNotEqual(bad.returncode, 0, f"Expected non-zero for compute_metrics {bad_args}")


if __name__ == "__main__":
    unittest.main()
