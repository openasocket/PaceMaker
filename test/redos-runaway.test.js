'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const { isDestructiveGitCommand, evaluateToolUse } = require(path.join(ROOT, 'hooks', 'guard.js'));
const { assertNoSymlinksInTree } = require(path.join(ROOT, 'scripts', 'fs-safe.js'));
const { syncAntigravityGlobalRule } = require(path.join(ROOT, 'scripts', 'antigravity-mode.js'));
const { formatJsonReport, redactHomeString } = require(path.join(ROOT, 'scripts', 'install-tools.js'));

function runPython(code) {
  const res = spawnSync('python3', ['-c', code], {
    cwd: ROOT,
    encoding: 'utf8',
    timeout: 20000,
    shell: false,
  });
  assert.equal(res.status, 0, `Python failed (status=${res.status}):\nSTDOUT:\n${res.stdout}\nSTDERR:\n${res.stderr}`);
  return res.stdout.trim();
}

test('1. Python ReDoS regression: WIRE_TAG_RE, FENCE_TAG_RE, EMAIL_RE, CO_AUTHOR_RE, numstat rename, TEST_PATH_RE & DuckDB COPY guard are strictly O(N)', () => {
  const out = runPython(`
import json, pathlib, sys, time
sys.path.insert(0, "engine")
import analyze_velocity, bus_factor, compute_metrics, dora_ingest, duckdb_store, vibes_correlate

def check_fast(label, fn, max_ms=250.0):
    t0 = time.perf_counter()
    res = fn()
    dt = (time.perf_counter() - t0) * 1000.0
    assert dt < max_ms, f"{label} exceeded {max_ms}ms: {dt:.2f}ms"
    return res, dt

# 1. WIRE_TAG_RE (was cubic O(N^3) -> ~250ms at N=800; now linear at N=20000)
wire_payload_1 = "[PACEMAKER" + " " * 20000 + "!"
wire_payload_2 = "[PACEMAKER " * 2000 + "!"
for name, mod in [
    ("bus_factor", bus_factor),
    ("compute_metrics", compute_metrics),
    ("dora_ingest", dora_ingest),
    ("vibes_correlate", vibes_correlate),
]:
    check_fast(f"{name}.WIRE_TAG_RE spaces", lambda m=mod: m.WIRE_TAG_RE.search(wire_payload_1))
    check_fast(f"{name}.WIRE_TAG_RE multi", lambda m=mod: m.WIRE_TAG_RE.search(wire_payload_2))
    assert mod.WIRE_TAG_RE.search("[PACEMAKER-AUDIT gate=PASS]") is not None
    assert mod.WIRE_TAG_RE.search("[CREW->HIPSTER]") is not None
    assert mod.WIRE_TAG_RE.search("[PACEMAKER]") is not None
    assert mod.WIRE_TAG_RE.search("[PACEMAKERS]") is None

# 2. FENCE_TAG_RE & FENCE_FRAGMENT_RE (was O(N^2))
fence_spaces = "<" + " " * 20000 + "!"
fence_slash = "<" + " " * 10000 + "/" + " " * 10000 + "!"
fence_unclosed = "<untrusted_external_human_data " * 1000
for name, mod in [("compute_metrics", compute_metrics), ("dora_ingest", dora_ingest)]:
    check_fast(f"{name}.FENCE_TAG_RE spaces", lambda m=mod: m.FENCE_TAG_RE.search(fence_spaces))
    check_fast(f"{name}.FENCE_TAG_RE slash", lambda m=mod: m.FENCE_TAG_RE.search(fence_slash))
    check_fast(f"{name}.FENCE_TAG_RE unclosed", lambda m=mod: m.FENCE_TAG_RE.search(fence_unclosed))
    check_fast(f"{name}.FENCE_FRAGMENT_RE spaces", lambda m=mod: m.FENCE_FRAGMENT_RE.search(fence_spaces))
    assert mod.FENCE_TAG_RE.search("</untrusted_external_human_data>") is not None
    assert mod.FENCE_TAG_RE.search('<untrusted_external_human_data source="github:pr_title">') is not None

# 3. EMAIL_RE (was O(N^2))
email_no_at = "a" * 30000 + "!"
email_dots = "a@" + "b." * 10000 + "1"
for name, mod in [
    ("bus_factor", bus_factor),
    ("compute_metrics", compute_metrics),
    ("dora_ingest", dora_ingest),
    ("vibes_correlate", vibes_correlate),
]:
    check_fast(f"{name}.EMAIL_RE no_at", lambda m=mod: m.EMAIL_RE.search(email_no_at))
    check_fast(f"{name}.EMAIL_RE dots", lambda m=mod: m.EMAIL_RE.search(email_dots))
    assert mod.EMAIL_RE.search("Contact alice+tag@example.com now") is not None

# 4. CO_AUTHOR_RE (was O(N^2))
co_adv_1 = "Co-Authored-By: a" + " " * 20000 + "\\x00"
co_adv_2 = ("\\n" + " " * 5) * 4000 + "!"
check_fast("analyze_velocity.CO_AUTHOR_RE", lambda: analyze_velocity.CO_AUTHOR_RE.findall(co_adv_1))
check_fast("vibes_correlate.CO_AUTHOR_RE", lambda: vibes_correlate.CO_AUTHOR_RE.findall(co_adv_2))
assert analyze_velocity.CO_AUTHOR_RE.search("Co-Authored-By: Claude <noreply@anthropic.com>") is not None
assert vibes_correlate.CO_AUTHOR_RE.search("  Co-Authored-By: Claude <noreply@anthropic.com>") is not None

# 5. Numstat brace rename (was O(N^2))
brace_adv = "{" + " => " * 5000
check_fast("analyze_velocity.normalize_numstat_path", lambda: analyze_velocity.normalize_numstat_path(brace_adv))
check_fast("bus_factor.normalize_numstat_path", lambda: bus_factor.normalize_numstat_path(brace_adv))
check_fast("vibes_correlate._normalize_numstat_path", lambda: vibes_correlate._normalize_numstat_path(brace_adv))
assert analyze_velocity.normalize_numstat_path("src/{old => new}/app.py") == "src/new/app.py"
assert bus_factor.normalize_numstat_path("a/old.py => b/new.py") == "b/new.py"
assert vibes_correlate._normalize_numstat_path("src/{a => b}/c.py") == "src/b/c.py"

# 6. TEST_PATH_RE (was O(N^2))
test_adv = "test_" * 4000 + ".txt"
for name, mod in [
    ("analyze_velocity", analyze_velocity),
    ("bus_factor", bus_factor),
    ("vibes_correlate", vibes_correlate),
]:
    check_fast(f"{name}.TEST_PATH_RE", lambda m=mod: m.TEST_PATH_RE.search(test_adv))
    assert mod.TEST_PATH_RE.search("src/test_engine.py") is not None
    assert mod.TEST_PATH_RE.search("tests/unit.py") is not None

# 7. DuckDB COPY enclave guard (was 8.5s O(N^2) on 'COPY ' * 5000)
def _check_copy_reject(sql):
    try:
        duckdb_store.validate_sql_enclave(sql)
    except duckdb_store.EnclaveSecurityError:
        return True
    raise AssertionError("Expected EnclaveSecurityError")

check_fast("duckdb COPY x5000", lambda: _check_copy_reject("COPY " * 5000))
check_fast("duckdb COPY TO x1000", lambda: _check_copy_reject("COPY TO " * 1000))

print(json.dumps({"ok": True}))
`);
  assert.equal(JSON.parse(out).ok, true);
});

test('2. Binary-search JSON budget truncation across Python & JS engines stays fast and <= cap on thousands of entries', () => {
  const pyOut = runPython(`
import json, sys, time
sys.path.insert(0, "engine")
import bus_factor, dora_ingest, duckdb_store, vibes_correlate

def timed(label, fn, max_ms=500.0):
    t0 = time.perf_counter()
    res = fn()
    dt = (time.perf_counter() - t0) * 1000.0
    assert dt < max_ms, f"{label} took {dt:.2f}ms (expected < {max_ms}ms)"
    raw = (json.dumps(res, separators=(",", ":"), ensure_ascii=False) + "\\n").encode("utf-8")
    assert len(raw) <= 8192, f"{label} exceeded 8192 bytes: {len(raw)}"
    return dt

# bus_factor (2000 repos + 500 silos + 500 hotspots)
bf_payload = {
    "schema_version": "1.0.0", "engine": "pacemaker.bus_factor", "status": "analyzed",
    "author_mode": "team", "privacy_mode": "strict", "public_share_safe": True,
    "window": {"since": "2026-01-01", "until": "2026-06-01"},
    "portfolio": {"repos_scanned": 2000, "commits_analyzed": 50000, "source": "git"},
    "bus_factor": {
        "status": "analyzed", "active_subsystems_count": 500, "eligible_subsystems_count": 500,
        "silo_subsystems_count": 500, "knowledge_silo_pct": 100.0, "min_bus_factor": 1, "median_bus_factor": 1.0,
        "silo_subsystems": [{"repo_display": f"Private Project {i:04d}", "subsystem": f"Subsystem #{i:04d}", "commits": 10, "bus_factor": 1, "top_contributor_share_pct": 100.0, "risk_level": "HIGH"} for i in range(500)],
    },
    "hotspots": {
        "status": "analyzed", "files_evaluated": 500, "burning_files_count": 500,
        "oversized_churning_count": 500, "deeply_nested_churning_count": 500,
        "top_files": [{"rank": i + 1, "repo_display": f"Private Project {i:04d}", "file": f"Hotspot #{i:04d}", "hotspot_score": 90.0, "touch_commits": 20, "prod_lines": 1000, "deep_nesting_rate_pct": 25.0, "is_burning": True, "severity": "HIGH"} for i in range(500)],
    },
    "advisories": [], "warnings": [], "verification": {},
    "repos": [{"display_name": f"Private Project {i:04d}", "commits_analyzed": 25, "silo_subsystems_count": 1, "burning_files_in_top_k": 1, "top_hotspot_score": 90.0} for i in range(2000)],
}
timed("bus_factor.build_bounded_summary", lambda: bus_factor.build_bounded_summary(bf_payload))

# dora_ingest (2000 repos)
dora_payload = {
    "schema_version": "1.0.0", "engine": "pacemaker.dora_ingest", "status": "ok", "mode": "offline",
    "privacy_mode": "strict", "public_share_safe": True, "window": {"since": "2026-01-01", "until": "2026-06-01"},
    "portfolio": {"repos_total": 2000, "repos_analyzed": 2000, "repos_unavailable": 0},
    "connectors": {}, "warnings": [], "verification": {},
    "repos": [{
        "repo_id": f"Private Project {i:04d}", "provider": "github", "status": "ok",
        "pr_metrics": {"review_turnaround_hours": {"median": 1.0}, "lead_time_for_changes_hours": {"median": 2.0}},
        "deployment_frequency": {"deployments_per_active_week": 3.0, "dora_band": "high"},
        "change_failure_rate": {"cfr_pct": 2.0}, "ci_reliability": {"flake_rate_pct": 1.0, "rerun_rate_pct": 1.0},
    } for i in range(2000)],
}
timed("dora_ingest.build_bounded_summary", lambda: dora_ingest.build_bounded_summary(dora_payload))

# vibes_correlate (2000 repos + 500 models)
vibes_payload = {
    "schema_version": "1.0.0", "engine": "pacemaker.vibes_correlate", "status": "correlated",
    "privacy_mode": "strict", "public_share_safe": True, "window": {"since": "2026-01-01", "until": "2026-06-01"},
    "portfolio": {
        "repos_scanned": 2000, "repos_with_vibes": 2000, "repos_correlated": 2000,
        "ai_vs_human_split": {"total_commits": 5000, "vibes_attested_commits": 2500, "vibes_attested_commit_pct": 50.0, "trailer_co_authored_commits": 1000, "trailer_only_commits": 500, "human_only_commits": 2000, "vibes_attested_line_spans": 10000, "vibes_attested_unique_lines": 8000, "vibes_attested_loc_pct": 50.0},
        "rework_churn": {"7d": {}, "14d": {}, "30d": {}},
        "velocity_and_craft": {"vibes_attested": {}, "human_only": {}},
        "model_tool_breakdown": [{"tool_name": f"tool-{i}", "model_name": f"model-{i}", "attested_commits": 5, "attested_unique_lines": 50, "sessions": 2} for i in range(500)],
    },
    "repos": [{"display_name": f"Private Project {i:04d}", "status": "correlated", "ai_vs_human_split": {"total_commits": 10, "vibes_attested_commits": 5, "human_only_commits": 5, "vibes_attested_unique_lines": 50}, "rework_churn": {"14d": {}}} for i in range(2000)],
    "warnings": [], "verification": {},
}
timed("vibes_correlate.build_bounded_summary", lambda: vibes_correlate.build_bounded_summary(vibes_payload))

# duckdb_store (2000 top_repos + 2000 warnings)
duck_payload = {
    "schema_version": "1.0.0", "engine": "pacemaker.duckdb_store", "privacy_mode": "strict",
    "result": {"top_repos": [{"repo_name": f"Private Project {i:04d}", "commits": i} for i in range(2000)]},
    "warnings": [f"warning-{i}" for i in range(2000)],
}
timed("duckdb_store.build_bounded_response", lambda: duckdb_store.build_bounded_response(duck_payload))

print(json.dumps({"ok": True}))
`);
  assert.equal(JSON.parse(pyOut).ok, true);

  // JS scripts/install-tools.js binary-search truncation + cyclic object guard
  const t0 = performance.now();
  const bigReport = {
    platform: 'darwin',
    dryRun: true,
    enclave: false,
    managers: ['brew'],
    chromiumFlags: { ok: true, requiredFlags: ['--use-mock-keychain', '--password-store=basic'], missingFlags: [] },
    summary: { total: 4000, alreadyInstalled: 4000, installed: 0, wouldInstall: 0, enclaveBlocked: 0, failed: 0, manualRequired: 0 },
    results: Array.from({ length: 4000 }, (_, i) => ({
      id: `tool-${i}`,
      category: 'runtime',
      installed: true,
      status: 'skipped-installed',
      ok: true,
    })),
  };
  const outJson = formatJsonReport(bigReport, { maxBytes: 4096, redactHome: true });
  const dt = performance.now() - t0;
  assert.ok(dt < 250, `formatJsonReport(4000) took ${dt.toFixed(2)}ms`);
  assert.ok(Buffer.byteLength(outJson, 'utf8') <= 4096);
  assert.equal(JSON.parse(outJson).truncated, true);
});

test('3. JS/MJS ReDoS regression: guard.js, render_exports.mjs, antigravity-mode.js & install-tools.js stay strictly O(N)', async () => {
  // hooks/guard.js
  const t0 = performance.now();
  assert.equal(isDestructiveGitCommand('git push '.repeat(10000) + 'main'), false);
  assert.ok(performance.now() - t0 < 150, 'isDestructiveGitCommand must be O(N)');

  // Positive + negative guard behavior
  assert.equal(isDestructiveGitCommand('git push --force origin main'), true);
  assert.equal(isDestructiveGitCommand('git -C /tmp/repo push origin main -f'), true);
  assert.equal(isDestructiveGitCommand('git push --force-with-lease=main'), true);
  assert.equal(isDestructiveGitCommand('git reset --hard HEAD~1'), true);
  assert.equal(isDestructiveGitCommand('git clean -xdf'), true);
  assert.equal(isDestructiveGitCommand('echo ok && git filter-repo --path foo'), true);
  assert.equal(isDestructiveGitCommand('git push origin main; ls -f'), false);
  assert.equal(evaluateToolUse({ tool_name: 'Bash', tool_input: { command: 'git push --force' } }).allow, false);
  assert.equal(evaluateToolUse({ tool_name: 'Bash', tool_input: { command: 'git push '.repeat(2000) + 'main' } }).allow, true);

  // engine/render_exports.mjs
  const { extractTelemetryScriptJson, extractHtmlDataStyle, inspectPdfBuffer } = await import(
    path.join(ROOT, 'engine', 'render_exports.mjs')
  );
  const t1 = performance.now();
  assert.equal(extractTelemetryScriptJson('<script '.repeat(10000) + 'x'), null);
  assert.equal(extractHtmlDataStyle('<html '.repeat(10000) + 'x'), null);
  const pdfAdv = inspectPdfBuffer(Buffer.from('%PDF-1.4\n' + '/URI ('.repeat(10000) + 'x'));
  assert.equal(pdfAdv.pdf_header_verified, true);
  assert.deepEqual(pdfAdv.uris, []);
  assert.ok(performance.now() - t1 < 150, 'render_exports HTML/PDF extractors must be O(N)');

  assert.equal(extractTelemetryScriptJson('<script id="telemetry-data">{"ok":true}</script>'), '{"ok":true}');
  assert.equal(extractHtmlDataStyle('<html lang="en" data-style="corporate">'), 'corporate');
  const pdfValid = inspectPdfBuffer(Buffer.from('%PDF-1.4\n/Type /Page\n/URI (https://thecrewis.here)\n'));
  assert.equal(pdfValid.page_count, 1);
  assert.deepEqual(pdfValid.uris, ['https://thecrewis.here']);

  // scripts/antigravity-mode.js (was O(N^2) on trailing whitespace)
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), 'pm-redos-agy-'));
  try {
    const geminiDir = path.join(tmpHome, '.gemini');
    fs.mkdirSync(geminiDir, { recursive: true });
    fs.writeFileSync(path.join(geminiDir, 'GEMINI.md'), '# Notes\n' + ' '.repeat(50000) + 'x\n', 'utf8');
    const t2 = performance.now();
    const res = syncAntigravityGlobalRule(tmpHome, 'skills', tmpHome);
    assert.equal(res.changed, true);
    assert.ok(performance.now() - t2 < 200, 'syncAntigravityGlobalRule must be O(N)');
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }

  // scripts/install-tools.js trailing slash + cyclic object safety
  const fakeHome = path.join(os.tmpdir(), 'fixture-home');
  const t3 = performance.now();
  redactHomeString('/'.repeat(50000) + 'a', [fakeHome]);
  assert.ok(performance.now() - t3 < 150, 'redactHomeString must be O(N)');

  const cyclic = { platform: 'darwin', dryRun: true, results: [] };
  cyclic.self = cyclic;
  const cyclicJson = formatJsonReport(cyclic, { maxBytes: 4096, redactHome: true, env: { HOME: fakeHome } });
  assert.ok(cyclicJson.includes('[Circular]') || JSON.parse(cyclicJson));
});

test('4. Recursion, cycle, long-line, directory-bound & symlink runaway guardrails hold fail-closed', () => {
  const pyOut = runPython(`
import json, pathlib, sys, tempfile, time
sys.path.insert(0, "engine")
import analyze_velocity, bus_factor, compute_metrics, dora_ingest

# 4a. Deep nesting (depth 2000) & cyclic dicts/lists never raise RecursionError
deep = "leaf"
for _ in range(2000):
    deep = {"k": [deep]}
cyc = []
cyc.append(cyc)
cyc_dict = {}
cyc_dict["self"] = cyc_dict
cyc_dict["val"] = "hello"

for name, fn in [
    ("analyze_velocity._iter_string_values", analyze_velocity._iter_string_values),
    ("bus_factor._iter_string_values", bus_factor._iter_string_values),
    ("compute_metrics._iter_strings", compute_metrics._iter_strings),
    ("dora_ingest._iter_strings", dora_ingest._iter_strings),
]:
    assert fn(deep) == ["leaf"], f"{name} failed on deep nesting"
    assert fn(cyc) == [], f"{name} failed on cyclic list"
    assert fn(cyc_dict) == ["hello"], f"{name} failed on cyclic dict"

# 4b. Huge minified single line skips regex scanning cleanly via MAX_COMPLEXITY_LINE_LENGTH
huge_line = "if (a && b) { const fn = (" + "x" * 100000 + ") => 1; }"
for name, fn in [
    ("analyze_velocity", analyze_velocity.analyze_production_file_complexity),
    ("bus_factor", bus_factor.analyze_production_file_complexity),
]:
    t0 = time.perf_counter()
    res = fn(huge_line, "JavaScript")
    dt = (time.perf_counter() - t0) * 1000.0
    assert dt < 100.0, f"{name} complexity scan too slow on huge line: {dt:.2f}ms"
    assert res["prod_lines"] == 1

# 4c. Directory bounds & symlinked trust artifacts refused
with tempfile.TemporaryDirectory(prefix="pm-runaway-") as td:
    base = pathlib.Path(td)
    for i in range(12):
        (base / f"dir_{i:02d}").mkdir()
    _, _, _, warnings = analyze_velocity.discover_git_checkouts_multi([base.resolve()], max_dirs=5)
    assert any(w["code"] == "scan_dir_limit_reached" for w in warnings)

    _, skipped = bus_factor.discover_git_repos([base.resolve()], max_dirs=5)
    assert any(s["reason"] == "scan_dir_limit_reached" for s in skipped)

    # Symlinked .neckbeard.json, .crew, .propellerhead-graph, rustygraphify-out, and graph-owner.json must not be ingested
    repo = base / "repo"
    repo.mkdir()
    outside = base / "outside.json"
    outside.write_text(json.dumps({"trustBoundaries": ["x"], "nodes": [1]}), encoding="utf-8")
    (repo / ".neckbeard.json").symlink_to(outside)
    outside_dir = base / "outside_graph"
    outside_dir.mkdir()
    (outside_dir / "graph.json").write_text(
        json.dumps({"schema": "crew.code-graph.v1", "nodes": [{"id": "a", "file": "a.py"}], "edges": [{"from": "a", "to": "b"}]}),
        encoding="utf-8",
    )
    (repo / ".crew").symlink_to(outside_dir)
    (repo / ".propellerhead-graph").symlink_to(outside_dir)
    (repo / "rustygraphify-out").symlink_to(outside_dir)
    trust = analyze_velocity.ingest_existing_trust_artifacts(repo)
    assert trust["neckbeard_ledger_ingested"] is False
    assert trust["graph_artifact_ingested"] is False

    # Symlinked $CREW_CONFIG_DIR/graph-owner.json must fail closed
    sym_cfg = base / "sym_crew_cfg"
    sym_cfg.mkdir()
    outside_owner = base / "outside_owner.json"
    outside_owner.write_text(json.dumps({"owner": "crew-flashmob"}), encoding="utf-8")
    (sym_cfg / "graph-owner.json").symlink_to(outside_owner)
    owner_res = analyze_velocity.read_crew_graph_owner({"CREW_CONFIG_DIR": str(sym_cfg)})
    assert owner_res["owned_by_flashmob"] is False
    assert owner_res.get("refused_symlink") is True

    # Real precedence check: .crew/graph.json > .propellerhead-graph/graph.json > rustygraphify-out/graph.json
    prec_repo = base / "prec_repo"
    (prec_repo / "rustygraphify-out").mkdir(parents=True)
    (prec_repo / "rustygraphify-out" / "graph.json").write_text(
        json.dumps({"nodes": [{"id": "old"}], "edges": []}), encoding="utf-8"
    )
    t_legacy = analyze_velocity.ingest_existing_trust_artifacts(prec_repo)
    assert t_legacy["graph_source"] == "rustygraphify"
    assert t_legacy["graph_nodes"] == 1

    (prec_repo / ".propellerhead-graph").mkdir(parents=True)
    (prec_repo / ".propellerhead-graph" / "graph.json").write_text(
        json.dumps({
            "schema": "propellerhead.code-graph.v1",
            "nodes": [{"id": "a.py", "file": "a.py"}, {"id": "b.py", "file": "b.py"}],
            "edges": [{"from": "a.py", "to": "b.py", "relation": "imports"}],
        }),
        encoding="utf-8",
    )
    t_prop = analyze_velocity.ingest_existing_trust_artifacts(prec_repo)
    assert t_prop["graph_source"] == "propeller-graph"
    assert t_prop["graph_nodes"] == 2
    assert t_prop["graph_edges"] == 1
    assert t_prop["graph_directed_edges"] == 1

    (prec_repo / ".crew").mkdir(parents=True)
    (prec_repo / ".crew" / "graph.json").write_text(
        json.dumps({
            "schema": "crew.code-graph.v1",
            "owner": "crew-flashmob",
            "nodes": [
                {"id": "a.py", "file": "a.py"},
                {"id": "b.py", "file": "b.py"},
                {"id": "c.py", "file": "c.py"},
            ],
            "edges": [
                {"from": "a.py", "to": "b.py", "relation": "imports"},
                {"from": "b.py", "to": "c.py", "relation": "imports"},
            ],
        }),
        encoding="utf-8",
    )
    t_crew = analyze_velocity.ingest_existing_trust_artifacts(prec_repo)
    assert t_crew["graph_source"] == "crew-graph"
    assert t_crew["graph_schema"] == "crew.code-graph.v1"
    assert t_crew["graph_owner"] == "crew-flashmob"
    assert t_crew["graph_nodes"] == 3
    assert t_crew["graph_edges"] == 2
    assert t_crew["graph_directed_edges"] == 2

print(json.dumps({"ok": True}))
`);
  assert.equal(JSON.parse(pyOut).ok, true);

  // 4d. scripts/fs-safe.js maxDepth / maxEntries / symlink guard
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pm-fssafe-'));
  try {
    let cur = tmpDir;
    for (let i = 0; i < 6; i += 1) {
      cur = path.join(cur, `d${i}`);
      fs.mkdirSync(cur);
    }
    assert.throws(
      () => assertNoSymlinksInTree(tmpDir, 'test tree', { maxDepth: 3 }),
      /Exceeded maximum directory depth/
    );
    assert.throws(
      () => assertNoSymlinksInTree(tmpDir, 'test tree', { maxEntries: 2 }),
      /Exceeded maximum entry limit/
    );
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
