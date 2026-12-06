'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const VIBES_ENGINE = path.join(ROOT, 'engine', 'vibes_correlate.py');
const BUS_FACTOR_ENGINE = path.join(ROOT, 'engine', 'bus_factor.py');
const DUCKDB_ENGINE = path.join(ROOT, 'engine', 'duckdb_store.py');
const ANALYZE_VELOCITY = path.join(ROOT, 'engine', 'analyze_velocity.py');
const COMPUTE_METRICS = path.join(ROOT, 'engine', 'compute_metrics.py');

const MAX_SUMMARY_BYTES = 8192;

const PYTHON_BIN = (() => {
  const probe = spawnSync('python3', ['-c', 'import sys; print(sys.executable)'], { encoding: 'utf8' });
  return probe.status === 0 && probe.stdout.trim() ? probe.stdout.trim() : 'python3';
})();

function withTempDir(prefix, fn) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  try {
    return fn(dir);
  } finally {
    // Restore permissions on any intentionally chmod-000 test fixtures before removal.
    const restoreWalk = (target) => {
      let st;
      try {
        st = fs.lstatSync(target);
      } catch (_) {
        return;
      }
      if (st.isSymbolicLink()) return;
      if (st.isDirectory()) {
        try {
          fs.chmodSync(target, 0o700);
        } catch (_) {
          // ignore
        }
        let entries = [];
        try {
          entries = fs.readdirSync(target);
        } catch (_) {
          return;
        }
        for (const entry of entries) {
          restoreWalk(path.join(target, entry));
        }
      } else {
        try {
          fs.chmodSync(target, 0o600);
        } catch (_) {
          // ignore
        }
      }
    };
    restoreWalk(dir);
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

function runPython(scriptPath, args, opts = {}) {
  return spawnSync(PYTHON_BIN, [scriptPath, ...args], {
    cwd: opts.cwd || ROOT,
    encoding: 'utf8',
    env: opts.env || process.env,
    timeout: opts.timeout || 60000,
    maxBuffer: 16 * 1024 * 1024,
  });
}

function runPythonInline(code, args = [], opts = {}) {
  return spawnSync(PYTHON_BIN, ['-c', code, ...args], {
    cwd: opts.cwd || ROOT,
    encoding: 'utf8',
    env: opts.env || process.env,
    timeout: opts.timeout || 60000,
    maxBuffer: 16 * 1024 * 1024,
  });
}

function runGit(repoDir, args, extraEnv = {}) {
  const env = {
    ...process.env,
    GIT_TERMINAL_PROMPT: '0',
    LC_ALL: 'C',
    ...extraEnv,
  };
  const res = spawnSync('git', ['-C', repoDir, ...args], {
    encoding: 'utf8',
    env,
    timeout: 20000,
  });
  if (res.status !== 0) {
    throw new Error(`git ${args.join(' ')} failed (${res.status}): ${res.stderr || res.stdout}`);
  }
  return res.stdout.trim();
}

function initSyntheticRepo(repoDir) {
  fs.mkdirSync(repoDir, { recursive: true });
  runGit(repoDir, ['init', '-b', 'main']);
  runGit(repoDir, ['config', 'user.name', 'Test Builder']);
  runGit(repoDir, ['config', 'user.email', 'builder@example.com']);
  runGit(repoDir, ['config', 'commit.gpgsign', 'false']);
}

function gitCommitSynthetic(repoDir, filesMap, message, isoTimestamp, authorName = 'Test Builder', authorEmail = 'builder@example.com') {
  for (const [relPath, content] of Object.entries(filesMap)) {
    const absPath = path.join(repoDir, relPath);
    fs.mkdirSync(path.dirname(absPath), { recursive: true });
    fs.writeFileSync(absPath, content, 'utf8');
  }
  runGit(repoDir, ['add', '-A']);
  runGit(
    repoDir,
    ['-c', 'commit.gpgsign=false', 'commit', '--no-verify', '-m', message],
    {
      GIT_AUTHOR_NAME: authorName,
      GIT_AUTHOR_EMAIL: authorEmail,
      GIT_AUTHOR_DATE: isoTimestamp,
      GIT_COMMITTER_NAME: authorName,
      GIT_COMMITTER_EMAIL: authorEmail,
      GIT_COMMITTER_DATE: isoTimestamp,
    }
  );
  return runGit(repoDir, ['rev-parse', 'HEAD']).toLowerCase();
}

/**
 * Dynamically build synthetic secret-like strings at runtime so this test file
 * stays 100% clean under PaceMaker's OPSEC / secret-hygiene scanner.
 */
function buildSyntheticDecoySecrets() {
  return {
    ghClassic: ['ghp', 'A1B2C3D4E5F6G7H8I9J0K1L2'].join('_'),
    anthropicKey: ['sk', 'ant', 'api03', 'Z9Y8X7W6V5U4T3S2R1Q0P9O8'].join('-'),
    awsKey: ['AKIA', 'IOSFODNN7EXAMPLE'].join(''),
    blobSecret: ['DECOY', 'BLOB', 'SECRET', 'NEVER', 'READ', '9941'].join('_'),
    promptSecret: ['DECOY', 'PROMPT', 'SECRET', 'NEVER', 'EMIT', '8832'].join('_'),
    reasoningSecret: ['DECOY', 'REASONING', 'SECRET', 'NEVER', 'EMIT', '7723'].join('_'),
    commandSecret: ['DECOY', 'COMMAND', 'SECRET', 'NEVER', 'EMIT', '6614'].join('_'),
    decisionSecret: ['DECOY', 'DECISION', 'SECRET', 'NEVER', 'EMIT', '5505'].join('_'),
    descriptionSecret: ['DECOY', 'DESCRIPTION', 'SECRET', 'NEVER', 'EMIT', '4496'].join('_'),
  };
}

/**
 * Build a >800 prod LOC Python module with >=20% deep nesting (>=4 indent levels)
 * to deterministically trigger PaceMaker's Churn x Complexity Burning File detector.
 */
function buildComplexPythonModule(extraBlocks = 0) {
  const lines = ['def process_ledger_batch(records, rules, flags):', '    total = 0'];
  const totalBlocks = 140 + extraBlocks;
  for (let i = 0; i < totalBlocks; i += 1) {
    lines.push(
      `    if flags.get("r_${i}", True):`,
      '        for item in records:',
      `            if item.get("kind") == "k_${i}":`,
      '                for sub in item.get("items", []):',
      `                    if sub.get("val", 0) > ${i % 7}:`,
      `                        total += sub.get("val", 0) + ${i}`,
      '    return_val = total'
    );
  }
  lines.push('    return total', '');
  return lines.join('\n');
}

/**
 * Detect whether DuckDB (Python module or CLI binary) is installed on the host.
 */
function detectHostDuckDB() {
  const res = runPythonInline(
    'import json, sys; sys.path.insert(0, "engine"); import duckdb_store as d; print(json.dumps(d.detect_duckdb_backend("auto")))'
  );
  assert.equal(res.status, 0, `detect_duckdb_backend failed: ${res.stderr}`);
  return JSON.parse(res.stdout.trim());
}

/**
 * Build a multi-repo synthetic telemetry + VIBES + DORA dataset spanning Q1 & Q2 2026
 * for DuckDB parity and 120-repo scale benchmarks.
 */
function buildSyntheticMultiRepoDataset(numRepos = 6, commitsPerRepo = 12) {
  const reposList = [];
  const commitEvents = [];
  const dailyMap = new Map();
  const vibesRepos = [];
  const doraRepos = [];

  const q1StartMs = Date.parse('2026-01-10T10:00:00Z');
  const q2StartMs = Date.parse('2026-04-10T10:00:00Z');

  for (let rIdx = 0; rIdx < numRepos; rIdx += 1) {
    const isPublic = rIdx % 4 === 0;
    const displayName = isPublic
      ? `open-service-${String(rIdx + 1).padStart(3, '0')}`
      : `Private Project ${String(rIdx + 1).padStart(3, '0')} (Python)`;
    const visibility = isPublic ? 'public_verified' : 'private_or_unverified';
    let repoProgIns = 0;
    let repoProgDel = 0;
    let repoVibesCommits = 0;

    for (let cIdx = 0; cIdx < commitsPerRepo; cIdx += 1) {
      const inQ2 = cIdx >= Math.floor(commitsPerRepo / 2);
      const baseMs = inQ2 ? q2StartMs : q1StartMs;
      const offsetDays = (cIdx * 3 + rIdx) % 45;
      const dt = new Date(baseMs + offsetDays * 86400 * 1000);
      const dateStr = dt.toISOString().slice(0, 10);
      const monthStr = dateStr.slice(0, 7);
      const weekNum = Math.min(52, Math.max(1, Math.floor((dt.getUTCMonth() * 30 + dt.getUTCDate()) / 7) + 1));
      const weekStr = `2026-W${String(weekNum).padStart(2, '0')}`;

      const progIns = 30 + ((rIdx * 7 + cIdx * 13) % 140);
      const progDel = 8 + ((rIdx * 3 + cIdx * 5) % 40);
      const hasAi = inQ2 && cIdx % 2 === 0;
      const isVertical = cIdx % 3 === 0;
      const touchesTest = cIdx % 2 === 0;
      const isRevert = cIdx === commitsPerRepo - 1 && rIdx % 5 === 0;

      repoProgIns += progIns;
      repoProgDel += progDel;
      if (hasAi) repoVibesCommits += 1;

      commitEvents.push({
        date: dateStr,
        week: weekStr,
        month: monthStr,
        repo: displayName,
        is_owned: true,
        is_merge: false,
        has_ai: hasAi,
        orch: hasAi ? ['crew', 'maestro'] : [],
        prog_ins: progIns,
        prog_del: progDel,
        files_touched: 2 + (cIdx % 4),
        distinct_dirs: 1 + (cIdx % 3),
        is_vertical_slice: isVertical,
        touches_test: touchesTest,
        touches_doc: cIdx % 4 === 0,
        is_revert: isRevert,
      });

      if (!dailyMap.has(dateStr)) {
        dailyMap.set(dateStr, {
          date: dateStr,
          commits: 0,
          programming_code_insertions: 0,
          programming_code_deletions: 0,
          reposSet: new Set(),
          subsystems: 0,
        });
      }
      const drow = dailyMap.get(dateStr);
      drow.commits += 1;
      drow.programming_code_insertions += progIns;
      drow.programming_code_deletions += progDel;
      drow.reposSet.add(displayName);
      drow.subsystems = Math.max(drow.subsystems, drow.reposSet.size + (cIdx % 3));
    }

    reposList.push({
      display_name: displayName,
      visibility,
      is_owned_repo: true,
      commits: commitsPerRepo,
      prog_ins: repoProgIns,
      prog_del: repoProgDel,
      primary_language: rIdx % 2 === 0 ? 'Python' : 'TypeScript',
    });

    const hasVibes = rIdx % 2 === 0;
    const humanCommits = commitsPerRepo - (hasVibes ? repoVibesCommits : 0);
    vibesRepos.push({
      display_name: displayName,
      visibility: isPublic ? 'public' : 'private',
      status: hasVibes ? 'correlated' : 'not_present',
      ai_vs_human_split: {
        total_commits: commitsPerRepo,
        vibes_attested_commits: hasVibes ? repoVibesCommits : 0,
        trailer_only_commits: hasVibes ? 0 : 1,
        human_only_commits: hasVibes ? humanCommits : Math.max(0, commitsPerRepo - 1),
        vibes_attested_unique_lines: hasVibes ? repoVibesCommits * 28 : 0,
      },
      rework_churn: {
        '7d': {
          vibes_attested: { rework_rate_pct: hasVibes ? 20.0 : null },
          human_only: { rework_rate_pct: 10.0 },
        },
        '14d': {
          vibes_attested: { rework_rate_pct: hasVibes ? 30.0 : null },
          human_only: { rework_rate_pct: 12.5 },
        },
        '30d': {
          vibes_attested: { rework_rate_pct: hasVibes ? 35.0 : null },
          human_only: { rework_rate_pct: 15.0 },
        },
      },
      model_tool_breakdown: hasVibes
        ? [
            {
              tool_name: rIdx % 4 === 0 ? 'Antigravity CLI' : 'Claude Code',
              model_name: rIdx % 4 === 0 ? 'gemini-4-neon' : 'claude-opus-4',
              attested_commits: repoVibesCommits,
              attested_unique_lines: repoVibesCommits * 28,
            },
          ]
        : [],
    });

    doraRepos.push({
      display_name: displayName,
      provider: 'github',
      status: 'ok',
      dora_band: 'high',
      total_deployments: 4 + (rIdx % 5),
      deployments_per_active_week: 2.0 + (rIdx % 3),
      failed_incidents: rIdx % 6 === 0 ? 1 : 0,
      pr_count: 6 + (rIdx % 4),
      review_turnaround_median_h: 3.5 + (rIdx % 3),
      lead_time_median_h: 10.0 + (rIdx % 6),
      ci_runs_total: 12,
      retried_runs: rIdx % 3 === 0 ? 2 : 1,
      flake_rate_pct: rIdx % 4 === 0 ? 8.3 : 0.0,
    });
  }

  const dailySeries = Array.from(dailyMap.values())
    .sort((a, b) => a.date.localeCompare(b.date))
    .map((d) => ({
      date: d.date,
      commits: d.commits,
      programming_code_insertions: d.programming_code_insertions,
      programming_code_deletions: d.programming_code_deletions,
      active_repos_count: d.reposSet.size,
      active_subsystems_count: d.subsystems,
    }));

  const telemetry = {
    schema_version: '3.0.0',
    meta: { privacy_mode: 'strict', public_share_safe: true },
    privacy_policy: { mode: 'strict', privacy_mode: 'strict', public_share_safe: true },
    window_config: {
      preset: 'quarterly',
      since: '2026-04-01',
      until: '2026-06-30',
      comparison_since: '2026-01-01',
      comparison_until: '2026-03-31',
    },
    layers: {
      solo_and_agent_deduped: {
        commits: commitEvents.length,
        active_days: dailySeries.length,
        active_repos_count: numRepos,
      },
    },
    daily_series: dailySeries,
    repos: reposList,
    commit_events: commitEvents,
  };

  const vibes = { schema_version: '1.0.0', repos: vibesRepos };
  const dora = { schema_version: '1.0.0', repos: doraRepos };
  return { telemetry, vibes, dora };
}

test('1. VIBES v1.3 privacy & secret-leak invariant: .ai-audit/blobs/ never read and decoy secrets/prompts never emitted across vibes_correlate, analyze_velocity, and compute_metrics', () => {
  withTempDir('pacemaker-vibes-privacy-', (tmp) => {
    const decoys = buildSyntheticDecoySecrets();
    const repoDir = path.join(tmp, 'SecretStealthVault');
    initSyntheticRepo(repoDir);

    const c1 = gitCommitSynthetic(
      repoDir,
      {
        'src/vault.py': 'def seal(data):\n    return len(data)\n',
        'tests/test_vault.py': 'def test_seal():\n    assert True\n',
      },
      'feat: initial vault module',
      '2026-06-01T10:00:00Z'
    );
    const c2 = gitCommitSynthetic(
      repoDir,
      {
        'src/vault.py': 'def seal(data):\n    return len(data) + 1\n',
      },
      'fix: refine vault sealing',
      '2026-06-03T10:00:00Z'
    );

    const auditDir = path.join(repoDir, '.ai-audit');
    const blobsDir = path.join(auditDir, 'blobs');
    fs.mkdirSync(blobsDir, { recursive: true });

    const blobPath = path.join(blobsDir, 'secret_prompt_blob.txt');
    fs.writeFileSync(
      blobPath,
      `${decoys.blobSecret}\n${decoys.ghClassic}\n${decoys.anthropicKey}\n${decoys.awsKey}\n`,
      'utf8'
    );
    // Strip read permissions so any accidental open() on .ai-audit/blobs/ fails at OS level too.
    fs.chmodSync(blobPath, 0o000);

    fs.writeFileSync(
      path.join(auditDir, 'config.json'),
      JSON.stringify({
        standard: 'VIBES',
        standard_version: '1.3',
        assurance_level: 'high',
        project_name: 'SecretStealthVault',
        description: decoys.descriptionSecret,
      }),
      'utf8'
    );

    const envHash = 'a'.repeat(64);
    fs.writeFileSync(
      path.join(auditDir, 'manifest.json'),
      JSON.stringify({
        standard: 'VIBES',
        version: '1.3',
        entries: {
          [envHash]: {
            type: 'environment',
            tool_name: 'Antigravity CLI',
            tool_version: '1.5.25',
            model_name: 'gemini-4-neon',
            model_version: '1.0',
          },
          ['p'.repeat(64)]: {
            type: 'prompt',
            prompt_text: `${decoys.promptSecret} ${decoys.ghClassic}`,
            blob_path: 'blobs/secret_prompt_blob.txt',
          },
          ['r'.repeat(64)]: {
            type: 'reasoning',
            reasoning_text: `${decoys.reasoningSecret} ${decoys.anthropicKey}`,
            blob_path: 'blobs/secret_prompt_blob.txt',
          },
          ['c'.repeat(64)]: {
            type: 'command',
            command_text: `${decoys.commandSecret} ${decoys.awsKey}`,
          },
          ['d'.repeat(64)]: {
            type: 'decision',
            decision_point: decoys.decisionSecret,
            rationale: decoys.decisionSecret,
          },
        },
      }),
      'utf8'
    );

    const annotations = [
      {
        type: 'session',
        session_id: 'sess-vault-1',
        environment_hash: envHash,
        assurance_level: 'high',
        timestamp: '2026-06-01T09:50:00Z',
        description: decoys.descriptionSecret,
        prompt_text: decoys.promptSecret,
      },
      {
        type: 'line',
        file_path: 'src/vault.py',
        line_start: 1,
        line_end: 2,
        commit_hash: c1,
        environment_hash: envHash,
        action: 'create',
        timestamp: '2026-06-01T09:55:00Z',
        assurance_level: 'high',
        prompt_hash: 'p'.repeat(64),
        prompt_text: decoys.promptSecret,
        reasoning_hash: 'r'.repeat(64),
        reasoning_text: decoys.reasoningSecret,
        command_hash: 'c'.repeat(64),
        command_text: decoys.commandSecret,
        decision_hash: 'd'.repeat(64),
        decision_rationale: decoys.decisionSecret,
        description: decoys.descriptionSecret,
        blob_content: decoys.blobSecret,
      },
    ];
    fs.writeFileSync(
      path.join(auditDir, 'annotations.jsonl'),
      annotations.map((r) => JSON.stringify(r)).join('\n') + '\n',
      'utf8'
    );

    // 1a. Python sys.addaudithook proof: ZERO open/listdir/scandir calls touch .ai-audit/blobs/
    //     in BOTH vibes_correlate.py and analyze_velocity.py, plus direct block assertion.
    const auditOutDir = path.join(tmp, 'audit_hook_out');
    const hookScript = `
import json, pathlib, sys
sys.path.insert(0, "engine")
import vibes_correlate as vc
import analyze_velocity as av

phase = ["init"]
vibes_blob_touches = []
analyze_blob_reads = []
def hook(event, args):
    if not args:
        return
    s = str(args[0])
    if ".ai-audit/blobs" not in s and "secret_prompt_blob" not in s:
        return
    if phase[0] == "vibes" and event in ("open", "os.open", "os.listdir", "os.scandir", "os.stat"):
        vibes_blob_touches.append((event, s))
    elif phase[0] == "analyze" and event in ("open", "os.open", "os.listdir", "os.scandir", "os.stat"):
        analyze_blob_reads.append((event, s))

sys.addaudithook(hook)
repo = pathlib.Path(sys.argv[1])
out_dir = pathlib.Path(sys.argv[2])

# Direct guard check: _open_allowed_audit_bytes must refuse .ai-audit/blobs/
blocked = False
try:
    vc._open_allowed_audit_bytes(repo / ".ai-audit", "blobs/secret_prompt_blob.txt", repo_root=repo, max_bytes=1024)
except vc.VibesBlobAccessBlockedError:
    blocked = True
assert blocked, "VibesBlobAccessBlockedError was not raised for blobs path"

phase[0] = "vibes"
v_res = vc.correlate_workspace([repo], privacy_mode="strict")
assert v_res["status"] == "correlated"

phase[0] = "analyze"
a_res = av.analyze_workspace(root_dir=repo, out_dir=out_dir, authors_arg="Test Builder", privacy_mode="strict")
assert a_res["vibes_provenance"]["status"] == "correlated"
assert vibes_blob_touches == [], f"Unexpected vibes_correlate blobs access: {vibes_blob_touches}"
assert analyze_blob_reads == [], f"Unexpected analyze_velocity blobs file reads: {analyze_blob_reads}"
print(json.dumps({"audit_hook_pass": True, "vibes_blob_touches": 0, "analyze_blob_reads": 0}))
`;
    const hookRes = runPythonInline(hookScript, [repoDir, auditOutDir]);
    assert.equal(hookRes.status, 0, `Audit hook failed:\nstdout=${hookRes.stdout}\nstderr=${hookRes.stderr}`);
    assert.deepEqual(JSON.parse(hookRes.stdout.trim()), {
      audit_hook_pass: true,
      vibes_blob_touches: 0,
      analyze_blob_reads: 0,
    });

    // 1b. CLI run: vibes_correlate.py --privacy strict --out --verify
    const vibesOut = path.join(tmp, 'vibes_out.json');
    const vcRes = runPython(VIBES_ENGINE, [
      '--root',
      repoDir,
      '--privacy',
      'strict',
      '--out',
      vibesOut,
      '--verify',
    ]);
    assert.equal(vcRes.status, 0, `vibes_correlate.py failed: ${vcRes.stderr}`);
    assert.ok(
      Buffer.byteLength(vcRes.stdout, 'utf8') <= MAX_SUMMARY_BYTES,
      `vibes_correlate stdout exceeded ${MAX_SUMMARY_BYTES} bytes`
    );
    const vcSummary = JSON.parse(vcRes.stdout.trim());
    assert.equal(vcSummary.status, 'correlated');
    assert.equal(vcSummary.public_share_safe, true);

    // 1c. CLI run: analyze_velocity.py --privacy strict --summary-json --verify
    const velOutDir = path.join(tmp, 'vel_out');
    const avRes = runPython(ANALYZE_VELOCITY, [
      '--root',
      repoDir,
      '--out',
      velOutDir,
      '--authors',
      'Test Builder',
      '--privacy',
      'strict',
      '--summary-json',
      '--verify',
    ]);
    assert.equal(avRes.status, 0, `analyze_velocity.py failed: ${avRes.stderr}`);
    assert.ok(
      Buffer.byteLength(avRes.stdout, 'utf8') <= MAX_SUMMARY_BYTES,
      `analyze_velocity stdout exceeded ${MAX_SUMMARY_BYTES} bytes`
    );
    const avSummary = JSON.parse(avRes.stdout.trim());
    assert.equal(avSummary.vibes.status, 'correlated');

    // 1d. CLI run: compute_metrics.py --style social --summary-json
    const storyOut = path.join(tmp, 'metrics_story.json');
    const cmRes = runPython(COMPUTE_METRICS, [
      '--telemetry',
      path.join(velOutDir, 'raw_telemetry.json'),
      '--manifest',
      path.join(velOutDir, 'repo_manifest.json'),
      '--out',
      storyOut,
      '--style',
      'social',
      '--summary-json',
    ]);
    assert.equal(cmRes.status, 0, `compute_metrics.py failed: ${cmRes.stderr}`);
    assert.ok(
      Buffer.byteLength(cmRes.stdout, 'utf8') <= MAX_SUMMARY_BYTES,
      `compute_metrics stdout exceeded ${MAX_SUMMARY_BYTES} bytes`
    );
    const cmSummary = JSON.parse(cmRes.stdout.trim());
    assert.equal(cmSummary.vibes.status, 'correlated');

    // 1e. Verify ZERO leakage across EVERY stdout and EVERY output file!
    const artifacts = [
      ['vibes_correlate stdout', vcRes.stdout],
      ['vibes_out.json', fs.readFileSync(vibesOut, 'utf8')],
      ['analyze_velocity stdout', avRes.stdout],
      ['raw_telemetry.json', fs.readFileSync(path.join(velOutDir, 'raw_telemetry.json'), 'utf8')],
      ['repo_manifest.json', fs.readFileSync(path.join(velOutDir, 'repo_manifest.json'), 'utf8')],
      ['compute_metrics stdout', cmRes.stdout],
      ['metrics_story.json', fs.readFileSync(storyOut, 'utf8')],
    ];

    const secretAndPromptForbidden = [
      decoys.blobSecret,
      decoys.promptSecret,
      decoys.reasoningSecret,
      decoys.commandSecret,
      decoys.decisionSecret,
      decoys.descriptionSecret,
      decoys.ghClassic,
      decoys.anthropicKey,
      decoys.awsKey,
    ];
    const strictPrivacyForbidden = [
      ...secretAndPromptForbidden,
      'SecretStealthVault',
      'src/vault.py',
      'tests/test_vault.py',
      c1,
      c2,
    ];

    for (const [label, content] of artifacts) {
      // repo_manifest.json is local-only metadata that maps canonical_repo -> display_name,
      // so secrets/prompts must NEVER appear in it, and all shareable artifacts must also omit private names/paths/SHAs.
      const forbiddenList = label === 'repo_manifest.json' ? secretAndPromptForbidden : strictPrivacyForbidden;
      for (const forbidden of forbiddenList) {
        assert.equal(
          content.includes(forbidden),
          false,
          `Leak detected in ${label}: found forbidden token ${forbidden.slice(0, 24)}`
        );
      }
    }
  });
});

test('2. Exact AI-vs-Human velocity, 7d/14d/30d rework/churn, and test co-commit math verified against synthetic git commits', () => {
  withTempDir('pacemaker-vibes-math-', (tmp) => {
    const repo = path.join(tmp, 'VibesMathRepo');
    initSyntheticRepo(repo);

    // C1 (2026-06-01): VIBES-attested prod + test commit (20 lines in src/billing.py + test)
    const c1 = gitCommitSynthetic(
      repo,
      {
        'src/billing.py': Array.from({ length: 20 }, (_, i) => `def calc_${i + 1}(x): return x + ${i + 1}`).join('\n') + '\n',
        'tests/test_billing.py': 'def test_calc():\n    assert True\n',
      },
      'feat: initial billing engine',
      '2026-06-01T10:00:00Z'
    );
    // C2 (2026-06-04, +3d): Human-only rework of src/billing.py -> reworks C1 in 7d/14d/30d
    gitCommitSynthetic(
      repo,
      {
        'src/billing.py': Array.from({ length: 20 }, (_, i) => `def calc_${i + 1}(x): return x + ${i + 2}`).join('\n') + '\n',
      },
      'fix: adjust billing rounding',
      '2026-06-04T10:00:00Z'
    );
    // C3 (2026-06-06): VIBES-attested src/ledger.py (10 lines, no test)
    const c3 = gitCommitSynthetic(
      repo,
      {
        'src/ledger.py': Array.from({ length: 10 }, (_, i) => `LEDGER_${i + 1} = ${i + 1}`).join('\n') + '\n',
      },
      'feat: ledger constants',
      '2026-06-06T12:00:00Z'
    );
    // C4 (2026-06-18, +12d after C3): Human-only mod of src/ledger.py + src/stable.py -> reworks C3 in 14d/30d ONLY (NOT 7d)
    gitCommitSynthetic(
      repo,
      {
        'src/ledger.py': Array.from({ length: 10 }, (_, i) => `LEDGER_${i + 1} = ${(i + 1) * 2}`).join('\n') + '\n',
        'src/stable.py': 'def stable():\n    return 42\n',
      },
      'fix: update ledger scaling and add stable helper',
      '2026-06-18T12:00:00Z'
    );
    // C5 (2026-06-19): VIBES-attested src/pricing.py (8 lines, no test)
    const c5 = gitCommitSynthetic(
      repo,
      {
        'src/pricing.py': Array.from({ length: 8 }, (_, i) => `TIER_${i + 1} = ${(i + 1) * 10}`).join('\n') + '\n',
      },
      'feat: pricing tiers',
      '2026-06-19T09:00:00Z'
    );
    // C6 (2026-06-20): Trailer-only AI commit (Co-Authored-By: Claude, NOT in VIBES annotations)
    gitCommitSynthetic(
      repo,
      {
        'src/helper.py': 'def helper():\n    return "ok"\n',
      },
      'feat: helper util\n\nCo-Authored-By: Claude <noreply@anthropic.com>',
      '2026-06-20T09:00:00Z'
    );
    // C7 (2026-06-21): VIBES-attested src/exp.py (2 lines, no test)
    const c7 = gitCommitSynthetic(
      repo,
      {
        'src/exp.py': 'def exp():\n    return 1\n',
      },
      'feat: experimental feature',
      '2026-06-21T10:00:00Z'
    );
    // C8 (2026-06-23, +2d after C7): Human revert of C7 -> reworks AND reverts C7 in 7d/14d/30d
    gitCommitSynthetic(
      repo,
      {
        'src/exp.py': 'def exp():\n    return 0\n',
      },
      `Revert "feat: experimental feature"\n\nThis reverts commit ${c7}.`,
      '2026-06-23T10:00:00Z'
    );
    // C9 (2026-07-10, +21d after C5): Human-only mod of src/pricing.py -> reworks C5 in 30d ONLY (NOT 7d or 14d)
    gitCommitSynthetic(
      repo,
      {
        'src/pricing.py': Array.from({ length: 8 }, (_, i) => `TIER_${i + 1} = ${(i + 1) * 15}`).join('\n') + '\n',
      },
      'fix: adjust pricing tier weights',
      '2026-07-10T09:00:00Z'
    );

    const auditDir = path.join(repo, '.ai-audit');
    fs.mkdirSync(auditDir, { recursive: true });
    const envHashA = 'a'.repeat(64);
    const envHashB = 'b'.repeat(64);

    fs.writeFileSync(
      path.join(auditDir, 'config.json'),
      JSON.stringify({ standard: 'VIBES', standard_version: '1.3', assurance_level: 'high' }),
      'utf8'
    );
    fs.writeFileSync(
      path.join(auditDir, 'manifest.json'),
      JSON.stringify({
        standard: 'VIBES',
        version: '1.3',
        entries: {
          [envHashA]: {
            type: 'environment',
            tool_name: 'Antigravity CLI',
            tool_version: '1.5.25',
            model_name: 'gemini-4-neon',
            model_version: '1.0',
          },
          [envHashB]: {
            type: 'environment',
            tool_name: 'Claude Code',
            tool_version: '2.1.0',
            model_name: 'claude-opus-4',
            model_version: '2026',
          },
        },
      }),
      'utf8'
    );

    const annRecords = [
      // Overlapping line spans on C1 src/billing.py: 1..15 (15) + 10..20 (11) => raw 26, merged unique 20
      {
        type: 'line',
        file_path: 'src/billing.py',
        line_start: 1,
        line_end: 15,
        commit_hash: c1,
        environment_hash: envHashA,
        action: 'create',
        timestamp: '2026-06-01T09:58:00Z',
        assurance_level: 'high',
      },
      {
        type: 'line',
        file_path: 'src/billing.py',
        line_start: 10,
        line_end: 20,
        commit_hash: c1,
        environment_hash: envHashA,
        action: 'modify',
        timestamp: '2026-06-01T09:59:00Z',
        assurance_level: 'high',
      },
      {
        type: 'line',
        file_path: 'src/ledger.py',
        line_start: 1,
        line_end: 10,
        commit_hash: c3,
        environment_hash: envHashB,
        action: 'create',
        timestamp: '2026-06-06T11:55:00Z',
        assurance_level: 'high',
      },
      {
        type: 'line',
        file_path: 'src/pricing.py',
        line_start: 1,
        line_end: 8,
        commit_hash: c5,
        environment_hash: envHashA,
        action: 'create',
        timestamp: '2026-06-19T08:55:00Z',
        assurance_level: 'high',
      },
      {
        type: 'line',
        file_path: 'src/exp.py',
        line_start: 1,
        line_end: 2,
        commit_hash: c7,
        environment_hash: envHashB,
        action: 'create',
        timestamp: '2026-06-21T09:55:00Z',
        assurance_level: 'high',
      },
    ];
    fs.writeFileSync(
      path.join(auditDir, 'annotations.jsonl'),
      annRecords.map((r) => JSON.stringify(r)).join('\n') + '\n',
      'utf8'
    );

    // Second repo with NO .ai-audit/ to confirm multi-repo portfolio accounting
    const plainRepo = path.join(tmp, 'PlainHumanRepo');
    initSyntheticRepo(plainRepo);
    gitCommitSynthetic(
      plainRepo,
      { 'app.py': 'print("hello")\n' },
      'feat: plain human commit',
      '2026-06-05T10:00:00Z'
    );

    const vibesOut = path.join(tmp, 'vibes_math.json');
    const vcRes = runPython(VIBES_ENGINE, [
      '--root',
      repo,
      '--root',
      plainRepo,
      '--privacy',
      'strict',
      '--out',
      vibesOut,
      '--verify',
    ]);
    assert.equal(vcRes.status, 0, `vibes_correlate.py failed: ${vcRes.stderr}`);
    assert.ok(Buffer.byteLength(vcRes.stdout, 'utf8') <= MAX_SUMMARY_BYTES);

    const full = JSON.parse(fs.readFileSync(vibesOut, 'utf8'));
    assert.equal(full.status, 'correlated');
    const port = full.portfolio;
    assert.equal(port.repos_scanned, 2);
    assert.equal(port.repos_with_vibes, 1);
    assert.equal(port.repos_correlated, 1);

    // AI-vs-Human split exact counts
    const split = port.ai_vs_human_split;
    assert.equal(split.total_commits, 10);
    assert.equal(split.vibes_attested_commits, 4);
    assert.equal(split.trailer_only_commits, 1);
    assert.equal(split.trailer_co_authored_commits, 1);
    assert.equal(split.human_only_commits, 5);
    assert.equal(split.vibes_attested_line_spans, 46); // 15 + 11 + 10 + 8 + 2
    assert.equal(split.vibes_attested_unique_lines, 40); // 20 + 10 + 8 + 2

    // Exact 7d / 14d / 30d rework & revert rates
    // Units: (C1, 20L, +3d rework), (C3, 10L, +12d rework), (C5, 8L, +21d rework), (C7, 2L, +2d revert)
    const rw7 = port.rework_churn['7d'];
    const rw14 = port.rework_churn['14d'];
    const rw30 = port.rework_churn['30d'];

    assert.equal(rw7.vibes_attested.units_total, 4);
    assert.equal(rw7.vibes_attested.units_reworked, 2);
    assert.equal(rw7.vibes_attested.units_reverted, 1);
    assert.equal(rw7.vibes_attested.rework_rate_pct, 50.0);
    assert.equal(rw7.vibes_attested.revert_rate_pct, 25.0);
    assert.equal(rw7.vibes_attested.line_rework_rate_pct, 55.0); // 22 / 40

    assert.equal(rw14.vibes_attested.units_reworked, 3);
    assert.equal(rw14.vibes_attested.units_reverted, 1);
    assert.equal(rw14.vibes_attested.rework_rate_pct, 75.0);
    assert.equal(rw14.vibes_attested.line_rework_rate_pct, 80.0); // 32 / 40
    assert.equal(rw14.human_only.units_reworked, 0);
    assert.equal(rw14.human_only.rework_rate_pct, 0.0);
    assert.equal(rw14.delta_rework_pct, 75.0);

    assert.equal(rw30.vibes_attested.units_reworked, 4);
    assert.equal(rw30.vibes_attested.rework_rate_pct, 100.0);
    assert.equal(rw30.vibes_attested.line_rework_rate_pct, 100.0); // 40 / 40

    // Velocity & craft comparison
    const vc = port.velocity_and_craft;
    assert.equal(vc.vibes_attested.commits, 4);
    assert.equal(vc.vibes_attested.commits_per_active_day, 1.0);
    assert.equal(vc.vibes_attested.test_co_commit_pct, 25.0); // 1 of 4 commits touched tests/
    assert.equal(vc.human_only.commits, 5);
    assert.equal(vc.human_only.test_co_commit_pct, 0.0);

    // Model / tool breakdown
    const models = new Set(port.model_tool_breakdown.map((m) => m.model_name));
    assert.deepEqual(models, new Set(['gemini-4-neon', 'claude-opus-4']));

    // End-to-end wiring into analyze_velocity.py -> compute_metrics.py (--style corporate)
    const velOut = path.join(tmp, 'vel_with_vibes');
    const avRes = runPython(ANALYZE_VELOCITY, [
      '--root',
      repo,
      '--root',
      plainRepo,
      '--out',
      velOut,
      '--authors',
      'Test Builder',
      '--privacy',
      'internal',
      '--summary-json',
    ]);
    assert.equal(avRes.status, 0, `analyze_velocity.py failed: ${avRes.stderr}`);

    const storyOut = path.join(tmp, 'corp_story.json');
    const cmRes = runPython(COMPUTE_METRICS, [
      '--telemetry',
      path.join(velOut, 'raw_telemetry.json'),
      '--manifest',
      path.join(velOut, 'repo_manifest.json'),
      '--out',
      storyOut,
      '--style',
      'corporate',
      '--vibes-rework-threshold',
      '10.0',
      '--summary-json',
    ]);
    assert.equal(cmRes.status, 0, `compute_metrics.py failed: ${cmRes.stderr}`);
    const story = JSON.parse(fs.readFileSync(storyOut, 'utf8'));
    assert.equal(story.vibes_correlation.status, 'correlated');
    assert.equal(story.quality_radar.signals.vibes_rework_delta.status, 'watch');
    assert.equal(story.quality_radar.signals.vibes_rework_delta.delta_rework_pct, 75.0);
    assert.ok(
      story.corporate_kpi.risk_and_debt_register.some((r) => r.category === 'AI-Assisted Rework / Churn'),
      'Expected AI-Assisted Rework / Churn in corporate risk_and_debt_register'
    );

    // Verify --no-vibes disables extraction cleanly with zero vibes_rework_delta verdict drift
    const velNoVibes = path.join(tmp, 'vel_no_vibes');
    const avNoVibes = runPython(ANALYZE_VELOCITY, [
      '--root',
      repo,
      '--out',
      velNoVibes,
      '--authors',
      'Test Builder',
      '--privacy',
      'internal',
      '--no-vibes',
      '--summary-json',
    ]);
    assert.equal(avNoVibes.status, 0, `analyze_velocity.py --no-vibes failed: ${avNoVibes.stderr}`);
    const rawNoVibes = JSON.parse(fs.readFileSync(path.join(velNoVibes, 'raw_telemetry.json'), 'utf8'));
    assert.equal(rawNoVibes.vibes_provenance.status, 'disabled');

    const storyNoVibesOut = path.join(tmp, 'story_no_vibes.json');
    const cmNoVibes = runPython(COMPUTE_METRICS, [
      '--telemetry',
      path.join(velNoVibes, 'raw_telemetry.json'),
      '--manifest',
      path.join(velNoVibes, 'repo_manifest.json'),
      '--out',
      storyNoVibesOut,
      '--style',
      'corporate',
      '--summary-json',
    ]);
    assert.equal(cmNoVibes.status, 0, `compute_metrics.py (--no-vibes) failed: ${cmNoVibes.stderr}`);
    const storyNoVibes = JSON.parse(fs.readFileSync(storyNoVibesOut, 'utf8'));
    assert.equal(storyNoVibes.vibes_correlation.status, 'not_present');
    assert.equal('vibes_rework_delta' in storyNoVibes.quality_radar.signals, false);
  });
});

test('3. Symlinked .ai-audit/ directory, annotations.jsonl, manifest.json, and --out targets are refused fail-closed', () => {
  withTempDir('pacemaker-vibes-symlink-', (tmp) => {
    // Source real .ai-audit/ directory outside target repos
    const realAuditDir = path.join(tmp, 'external_audit');
    fs.mkdirSync(realAuditDir, { recursive: true });
    fs.writeFileSync(
      path.join(realAuditDir, 'config.json'),
      JSON.stringify({ standard: 'VIBES', standard_version: '1.3' }),
      'utf8'
    );
    fs.writeFileSync(
      path.join(realAuditDir, 'manifest.json'),
      JSON.stringify({ standard: 'VIBES', version: '1.3', entries: {} }),
      'utf8'
    );
    fs.writeFileSync(path.join(realAuditDir, 'annotations.jsonl'), '', 'utf8');

    // (a) Repo with symlinked .ai-audit/ directory
    const symDirRepo = path.join(tmp, 'SymAuditDirRepo');
    initSyntheticRepo(symDirRepo);
    gitCommitSynthetic(symDirRepo, { 'a.py': 'x = 1\n' }, 'feat: base', '2026-06-01T10:00:00Z');
    fs.symlinkSync(realAuditDir, path.join(symDirRepo, '.ai-audit'));

    const vcDirRes = runPython(VIBES_ENGINE, ['--root', symDirRepo, '--privacy', 'strict']);
    assert.notEqual(vcDirRes.status, 0, 'Expected vibes_correlate.py to fail closed on symlinked .ai-audit/');
    assert.match(vcDirRes.stderr, /SymlinkRefusalError|symlink/i);

    const avDirRes = runPython(ANALYZE_VELOCITY, [
      '--root',
      symDirRepo,
      '--out',
      path.join(tmp, 'out_sym_dir'),
      '--authors',
      'Test Builder',
      '--privacy',
      'strict',
    ]);
    assert.notEqual(avDirRes.status, 0, 'Expected analyze_velocity.py to fail closed on symlinked .ai-audit/');
    assert.match(avDirRes.stderr, /SymlinkRefusalError|symlink/i);

    // (b) Repo with symlinked .ai-audit/annotations.jsonl
    const symAnnRepo = path.join(tmp, 'SymAnnFileRepo');
    initSyntheticRepo(symAnnRepo);
    gitCommitSynthetic(symAnnRepo, { 'b.py': 'y = 2\n' }, 'feat: base', '2026-06-01T10:00:00Z');
    const symAnnAudit = path.join(symAnnRepo, '.ai-audit');
    fs.mkdirSync(symAnnAudit, { recursive: true });
    fs.writeFileSync(path.join(symAnnAudit, 'config.json'), '{}', 'utf8');
    fs.symlinkSync(path.join(realAuditDir, 'annotations.jsonl'), path.join(symAnnAudit, 'annotations.jsonl'));

    const vcAnnRes = runPython(VIBES_ENGINE, ['--root', symAnnRepo, '--privacy', 'strict']);
    assert.notEqual(vcAnnRes.status, 0, 'Expected vibes_correlate.py to fail closed on symlinked annotations.jsonl');
    assert.match(vcAnnRes.stderr, /SymlinkRefusalError|symlink/i);

    const avAnnRes = runPython(ANALYZE_VELOCITY, [
      '--root',
      symAnnRepo,
      '--out',
      path.join(tmp, 'out_sym_ann'),
      '--authors',
      'Test Builder',
      '--privacy',
      'strict',
    ]);
    assert.notEqual(avAnnRes.status, 0, 'Expected analyze_velocity.py to fail closed on symlinked annotations.jsonl');
    assert.match(avAnnRes.stderr, /SymlinkRefusalError|symlink/i);

    // (c) Repo with symlinked .ai-audit/manifest.json
    const symManRepo = path.join(tmp, 'SymManFileRepo');
    initSyntheticRepo(symManRepo);
    gitCommitSynthetic(symManRepo, { 'c.py': 'z = 3\n' }, 'feat: base', '2026-06-01T10:00:00Z');
    const symManAudit = path.join(symManRepo, '.ai-audit');
    fs.mkdirSync(symManAudit, { recursive: true });
    fs.symlinkSync(path.join(realAuditDir, 'manifest.json'), path.join(symManAudit, 'manifest.json'));

    const vcManRes = runPython(VIBES_ENGINE, ['--root', symManRepo, '--privacy', 'strict']);
    assert.notEqual(vcManRes.status, 0, 'Expected vibes_correlate.py to fail closed on symlinked manifest.json');
    assert.match(vcManRes.stderr, /SymlinkRefusalError|symlink/i);

    // (d) Symlinked --out target is refused fail-closed
    const cleanRepo = path.join(tmp, 'CleanRepo');
    initSyntheticRepo(cleanRepo);
    gitCommitSynthetic(cleanRepo, { 'd.py': 'w = 4\n' }, 'feat: clean', '2026-06-01T10:00:00Z');
    const realTarget = path.join(tmp, 'real_out.json');
    fs.writeFileSync(realTarget, '{}', 'utf8');
    const symOut = path.join(tmp, 'sym_out.json');
    fs.symlinkSync(realTarget, symOut);

    const vcOutSym = runPython(VIBES_ENGINE, ['--root', cleanRepo, '--out', symOut]);
    assert.notEqual(vcOutSym.status, 0, 'Expected vibes_correlate.py to refuse symlinked --out target');
    assert.match(vcOutSym.stderr, /SymlinkRefusalError|symlink/i);
  });
});

test('4. Bus-Factor & Churn x Complexity Hotspots: team silo + burning file in corporate Risk Register, solo_mode_na honesty, and strict privacy redaction', () => {
  withTempDir('pacemaker-bus-factor-', (tmp) => {
    const workspaceRoot = path.join(tmp, 'private_workspace_root');
    const repo = path.join(workspaceRoot, 'SecretPaymentsMonolith');
    initSyntheticRepo(repo);

    const alice = ['Alice SecretOwner', 'alice.secret@example.com'];
    const bob = ['Bob Engineer', 'bob.eng@example.com'];
    const carol = ['Carol Architect', 'carol.arch@example.com'];
    const bot = ['dependabot[bot]', 'dependabot[bot]@users.noreply.github.com'];

    const shas = [];

    // 1. Single-author silo (bus_factor == 1, 6 commits) + burning file (>800 prod LOC, >=20% deep nesting)
    for (let i = 0; i < 6; i += 1) {
      shas.push(
        gitCommitSynthetic(
          repo,
          { 'src/billing/ledger_monolith.py': buildComplexPythonModule(i) },
          `feat(billing): ledger revision ${i + 1}`,
          `2026-06-${String(1 + i).padStart(2, '0')}T10:00:00Z`,
          alice[0],
          alice[1]
        )
      );
    }

    // 2. Shared healthy subsystem: src/api/routes.py (6 commits evenly across 3 authors -> bus_factor == 3)
    const teamCycle = [alice, bob, carol, alice, bob, carol];
    for (let idx = 0; idx < teamCycle.length; idx += 1) {
      const [name, email] = teamCycle[idx];
      shas.push(
        gitCommitSynthetic(
          repo,
          {
            'src/api/routes.py': `def route_${idx}(req):\n    return {"ok": True, "step": ${idx}}\n`,
          },
          `feat(api): route step ${idx + 1}`,
          `2026-06-${String(10 + idx).padStart(2, '0')}T11:00:00Z`,
          name,
          email
        )
      );
    }

    // 3. Low-volume subsystem (<5 commits): src/small/util.py (2 commits by Alice -> not eligible for silo alert)
    for (let i = 0; i < 2; i += 1) {
      shas.push(
        gitCommitSynthetic(
          repo,
          { 'src/small/util.py': `def helper():\n    return ${i + 1}\n` },
          `chore(small): tweak ${i + 1}`,
          `2026-06-${String(20 + i).padStart(2, '0')}T12:00:00Z`,
          alice[0],
          alice[1]
        )
      );
    }

    // 4. External bot commit (must be ignored by bus-factor attribution)
    gitCommitSynthetic(
      repo,
      { 'src/billing/ledger_monolith.py': buildComplexPythonModule(6) },
      'chore(deps): automated bump',
      '2026-06-22T12:00:00Z',
      bot[0],
      bot[1]
    );

    // 4a. Direct CLI bus_factor.py in team + internal mode
    const bfTeamOut = path.join(tmp, 'bf_team_internal.json');
    const bfTeamRes = runPython(BUS_FACTOR_ENGINE, [
      '--root',
      repo,
      '--all-authors',
      '--privacy',
      'internal',
      '--out',
      bfTeamOut,
      '--verify',
    ]);
    assert.equal(bfTeamRes.status, 0, `bus_factor.py team failed: ${bfTeamRes.stderr}`);
    assert.ok(Buffer.byteLength(bfTeamRes.stdout, 'utf8') <= MAX_SUMMARY_BYTES);

    const bfTeam = JSON.parse(fs.readFileSync(bfTeamOut, 'utf8'));
    assert.equal(bfTeam.status, 'analyzed');
    assert.equal(bfTeam.bus_factor.status, 'analyzed');
    assert.equal(bfTeam.bus_factor.unique_contributors_count, 3);
    assert.equal(bfTeam.bus_factor.active_subsystems_count, 3);
    assert.equal(bfTeam.bus_factor.eligible_subsystems_count, 2);
    assert.equal(bfTeam.bus_factor.silo_subsystems_count, 1);
    assert.equal(bfTeam.bus_factor.knowledge_silo_pct, 33.33);
    assert.equal(bfTeam.bus_factor.eligible_silo_pct, 50.0);
    assert.equal(bfTeam.bus_factor.min_bus_factor, 1);
    assert.equal(bfTeam.bus_factor.silo_subsystems[0].subsystem, 'src/billing');
    assert.equal(bfTeam.bus_factor.silo_subsystems[0].bus_factor, 1);
    assert.equal(bfTeam.bus_factor.silo_subsystems[0].commits, 6);

    const topFile = bfTeam.hotspots.top_files[0];
    assert.equal(topFile.file, 'src/billing/ledger_monolith.py');
    assert.equal(topFile.is_oversized, true);
    assert.equal(topFile.is_deeply_nested, true);
    assert.equal(topFile.is_burning, true);
    assert.equal(topFile.severity, 'HIGH');

    // 4b. Full corporate pipeline: analyze_velocity --all-authors --privacy internal -> compute_metrics --style corporate
    const corpVelOut = path.join(tmp, 'corp_vel_out');
    const corpAvRes = runPython(ANALYZE_VELOCITY, [
      '--root',
      repo,
      '--out',
      corpVelOut,
      '--all-authors',
      '--privacy',
      'internal',
      '--summary-json',
    ]);
    assert.equal(corpAvRes.status, 0, `analyze_velocity.py corporate team failed: ${corpAvRes.stderr}`);
    assert.ok(Buffer.byteLength(corpAvRes.stdout, 'utf8') <= MAX_SUMMARY_BYTES);

    const corpStoryOut = path.join(tmp, 'corp_story.json');
    const corpCmRes = runPython(COMPUTE_METRICS, [
      '--telemetry',
      path.join(corpVelOut, 'raw_telemetry.json'),
      '--manifest',
      path.join(corpVelOut, 'repo_manifest.json'),
      '--out',
      corpStoryOut,
      '--style',
      'corporate',
      '--summary-json',
    ]);
    assert.equal(corpCmRes.status, 0, `compute_metrics.py corporate failed: ${corpCmRes.stderr}`);
    assert.ok(Buffer.byteLength(corpCmRes.stdout, 'utf8') <= MAX_SUMMARY_BYTES);

    const corpStory = JSON.parse(fs.readFileSync(corpStoryOut, 'utf8'));
    const register = corpStory.corporate_kpi.risk_and_debt_register;
    const siloEntry = register.find((r) => r.category === 'Knowledge Silo / Bus Factor');
    const hotspotEntry = register.find((r) => r.category === 'Churn x Complexity Hotspot');
    assert.ok(siloEntry, 'Expected Knowledge Silo / Bus Factor entry in corporate risk_and_debt_register');
    assert.match(siloEntry.target, /src\/billing/);
    assert.ok(hotspotEntry, 'Expected Churn x Complexity Hotspot entry in corporate risk_and_debt_register');
    assert.match(hotspotEntry.target, /src\/billing\/ledger_monolith\.py/);

    const advisoryIds = new Set(corpStory.quality_radar.advisory_notes.map((n) => n.id));
    assert.ok(advisoryIds.has('bus_factor_knowledge_silos'));
    assert.ok(advisoryIds.has('churn_complexity_hotspots'));

    // 4c. Solo mode returns honest solo_mode_na (no fabricated silo alerts), while hotspots still work
    const bfSoloOut = path.join(tmp, 'bf_solo.json');
    const bfSoloRes = runPython(BUS_FACTOR_ENGINE, [
      '--root',
      repo,
      '--solo',
      '--authors',
      'Alice SecretOwner',
      '--privacy',
      'internal',
      '--out',
      bfSoloOut,
    ]);
    assert.equal(bfSoloRes.status, 0, `bus_factor.py solo failed: ${bfSoloRes.stderr}`);
    const bfSolo = JSON.parse(fs.readFileSync(bfSoloOut, 'utf8'));
    assert.equal(bfSolo.status, 'solo_mode_na');
    assert.equal(bfSolo.bus_factor.status, 'solo_mode_na');
    assert.equal(bfSolo.bus_factor.knowledge_silo_pct, null);
    assert.equal(bfSolo.bus_factor.silo_subsystems_count, 0);
    assert.deepEqual(bfSolo.bus_factor.silo_subsystems, []);
    assert.equal(bfSolo.hotspots.status, 'analyzed');
    assert.equal(bfSolo.hotspots.top_files[0].file, 'src/billing/ledger_monolith.py');

    const soloVelOut = path.join(tmp, 'solo_vel_out');
    const soloAvRes = runPython(ANALYZE_VELOCITY, [
      '--root',
      repo,
      '--out',
      soloVelOut,
      '--authors',
      'Alice SecretOwner',
      '--privacy',
      'internal',
      '--summary-json',
    ]);
    assert.equal(soloAvRes.status, 0, `analyze_velocity.py solo failed: ${soloAvRes.stderr}`);
    const soloStoryOut = path.join(tmp, 'solo_story.json');
    const soloCmRes = runPython(COMPUTE_METRICS, [
      '--telemetry',
      path.join(soloVelOut, 'raw_telemetry.json'),
      '--manifest',
      path.join(soloVelOut, 'repo_manifest.json'),
      '--out',
      soloStoryOut,
      '--style',
      'corporate',
      '--summary-json',
    ]);
    assert.equal(soloCmRes.status, 0, `compute_metrics.py solo failed: ${soloCmRes.stderr}`);
    const soloStory = JSON.parse(fs.readFileSync(soloStoryOut, 'utf8'));
    assert.equal(soloStory.bus_factor_and_hotspots.status, 'solo_mode_na');
    assert.equal(soloStory.bus_factor_and_hotspots.bus_factor.silo_subsystems_count, 0);
    assert.equal(
      soloStory.corporate_kpi.risk_and_debt_register.some((r) => r.category === 'Knowledge Silo / Bus Factor'),
      false,
      'Solo mode must never fabricate Knowledge Silo / Bus Factor entries'
    );

    // 4d. --privacy strict redacts private repo names, author names, emails, raw paths, and SHAs
    const bfStrictOut = path.join(tmp, 'bf_strict.json');
    const bfStrictRes = runPython(BUS_FACTOR_ENGINE, [
      '--root',
      repo,
      '--all-authors',
      '--privacy',
      'strict',
      '--out',
      bfStrictOut,
      '--verify',
    ]);
    assert.equal(bfStrictRes.status, 0, `bus_factor.py strict failed: ${bfStrictRes.stderr}`);
    assert.ok(Buffer.byteLength(bfStrictRes.stdout, 'utf8') <= MAX_SUMMARY_BYTES);
    const bfStrict = JSON.parse(fs.readFileSync(bfStrictOut, 'utf8'));
    assert.equal(bfStrict.public_share_safe, true);
    assert.equal(bfStrict.bus_factor.silo_subsystems_count, 1);
    assert.ok(bfStrict.bus_factor.silo_subsystems[0].subsystem.startsWith('Subsystem #'));
    assert.ok(bfStrict.hotspots.top_files[0].file.startsWith('Hotspot #'));

    const strictVelOut = path.join(tmp, 'strict_vel_out');
    const strictAvRes = runPython(ANALYZE_VELOCITY, [
      '--root',
      repo,
      '--out',
      strictVelOut,
      '--all-authors',
      '--privacy',
      'strict',
      '--summary-json',
    ]);
    assert.equal(strictAvRes.status, 0, `analyze_velocity.py strict failed: ${strictAvRes.stderr}`);
    const strictStoryOut = path.join(tmp, 'strict_social_story.json');
    const strictCmRes = runPython(COMPUTE_METRICS, [
      '--telemetry',
      path.join(strictVelOut, 'raw_telemetry.json'),
      '--manifest',
      path.join(strictVelOut, 'repo_manifest.json'),
      '--out',
      strictStoryOut,
      '--style',
      'social',
      '--summary-json',
    ]);
    assert.equal(strictCmRes.status, 0, `compute_metrics.py strict social failed: ${strictCmRes.stderr}`);

    const strictArtifacts = [
      ['bus_factor strict stdout', bfStrictRes.stdout],
      ['bf_strict.json', fs.readFileSync(bfStrictOut, 'utf8')],
      ['analyze_velocity strict stdout', strictAvRes.stdout],
      ['raw_telemetry strict', fs.readFileSync(path.join(strictVelOut, 'raw_telemetry.json'), 'utf8')],
      ['compute_metrics strict stdout', strictCmRes.stdout],
      ['strict_social_story.json', fs.readFileSync(strictStoryOut, 'utf8')],
    ];
    const forbiddenStrict = [
      'SecretPaymentsMonolith',
      'private_workspace_root',
      'Alice SecretOwner',
      'alice.secret@example.com',
      'Bob Engineer',
      'bob.eng@example.com',
      'Carol Architect',
      'carol.arch@example.com',
      'src/billing/ledger_monolith.py',
      'src/api/routes.py',
      'src/small/util.py',
      'src/billing',
      'src/api',
      'src/small',
      shas[0],
      workspaceRoot,
    ];
    for (const [label, blob] of strictArtifacts) {
      for (const token of forbiddenStrict) {
        assert.equal(
          blob.includes(token),
          false,
          `Strict privacy leak in ${label}: found ${token}`
        );
      }
    }
    // Shareable JSON artifacts must also never embed the temp directory path at all
    for (const [label, blob] of [
      ['bf_strict.json', fs.readFileSync(bfStrictOut, 'utf8')],
      ['raw_telemetry strict', fs.readFileSync(path.join(strictVelOut, 'raw_telemetry.json'), 'utf8')],
      ['strict_social_story.json', fs.readFileSync(strictStoryOut, 'utf8')],
    ]) {
      assert.equal(blob.includes(tmp), false, `Temp path leaked into shareable artifact ${label}`);
    }
  });
});

test('5. DuckDB backend: json_fallback parity, live DuckDB parity, missing-binary fallback, INV-31/INV-34 enclave SQL & symlink rejection, and 120-repo <= 8192 byte rollup', () => {
  withTempDir('pacemaker-duckdb-suite-', (tmp) => {
    const { telemetry, vibes, dora } = buildSyntheticMultiRepoDataset(6, 12);
    const telPath = path.join(tmp, 'telemetry_6.json');
    const vibesPath = path.join(tmp, 'vibes_6.json');
    const doraPath = path.join(tmp, 'dora_6.json');
    fs.writeFileSync(telPath, JSON.stringify(telemetry), 'utf8');
    fs.writeFileSync(vibesPath, JSON.stringify(vibes), 'utf8');
    fs.writeFileSync(doraPath, JSON.stringify(dora), 'utf8');

    const queryTypes = ['summary', 'hotspots', 'window-delta', 'vibes-split'];
    const jsonResults = {};

    // 5a. json_fallback across all 4 query templates
    for (const q of queryTypes) {
      const outPath = path.join(tmp, `json_${q}.json`);
      const res = runPython(DUCKDB_ENGINE, [
        '--backend',
        'json',
        '--telemetry',
        telPath,
        '--vibes',
        vibesPath,
        '--dora',
        doraPath,
        '--query',
        q,
        '--top-k',
        '5',
        '--period',
        'qoq',
        '--privacy',
        'strict',
        '--out',
        outPath,
      ]);
      assert.equal(res.status, 0, `duckdb_store.py json ${q} failed: ${res.stderr}`);
      assert.ok(Buffer.byteLength(res.stdout, 'utf8') <= MAX_SUMMARY_BYTES);
      const payload = JSON.parse(fs.readFileSync(outPath, 'utf8'));
      assert.equal(payload.backend_used, 'json_fallback');
      jsonResults[q] = payload;
    }

    assert.equal(jsonResults.summary.result.repos_total, 6);
    assert.equal(jsonResults.summary.result.commits_total, 72);
    assert.equal(jsonResults.hotspots.result.top_repos_by_churn.length, 5);
    assert.equal(jsonResults['window-delta'].result.period_mode, 'qoq');
    assert.equal(jsonResults['vibes-split'].result.repos_total, 6);
    assert.ok(jsonResults['vibes-split'].result.vibes_attested_commits > 0);

    // 5b. Live --backend duckdb parity (when installed on host: both :memory: and materialized file DB)
    const detected = detectHostDuckDB();
    if (detected.backend_family === 'duckdb') {
      // Ephemeral :memory: parity
      for (const q of queryTypes) {
        const outPath = path.join(tmp, `duck_mem_${q}.json`);
        const res = runPython(DUCKDB_ENGINE, [
          '--backend',
          'duckdb',
          '--db',
          ':memory:',
          '--telemetry',
          telPath,
          '--vibes',
          vibesPath,
          '--dora',
          doraPath,
          '--query',
          q,
          '--top-k',
          '5',
          '--period',
          'qoq',
          '--privacy',
          'strict',
          '--out',
          outPath,
        ]);
        assert.equal(res.status, 0, `duckdb_store.py duckdb :memory: ${q} failed: ${res.stderr}`);
        assert.ok(Buffer.byteLength(res.stdout, 'utf8') <= MAX_SUMMARY_BYTES);
        const payload = JSON.parse(fs.readFileSync(outPath, 'utf8'));
        assert.equal(payload.backend_family, 'duckdb');
        assert.deepEqual(payload.result, jsonResults[q].result, `DuckDB :memory: parity mismatch on ${q}`);
        assert.equal(payload.verification.result_sha256, jsonResults[q].verification.result_sha256);
      }

      // Persistent materialized file DB parity
      const dbFile = path.join(tmp, '.local', 'parity.duckdb');
      const matRes = runPython(DUCKDB_ENGINE, [
        '--backend',
        'duckdb',
        '--materialize',
        '--db',
        dbFile,
        '--telemetry',
        telPath,
        '--vibes',
        vibesPath,
        '--dora',
        doraPath,
        '--query',
        'summary',
        '--top-k',
        '5',
        '--privacy',
        'strict',
      ]);
      assert.equal(matRes.status, 0, `duckdb_store.py materialize failed: ${matRes.stderr}`);
      assert.equal(fs.existsSync(dbFile), true, 'Expected materialized .duckdb file on disk');
      const matSummary = JSON.parse(matRes.stdout.trim());
      assert.deepEqual(matSummary.result, jsonResults.summary.result);

      // Re-query materialized file DB read-only (no --telemetry passed)
      const roRes = runPython(DUCKDB_ENGINE, [
        '--backend',
        'duckdb',
        '--db',
        dbFile,
        '--query',
        'window-delta',
        '--period',
        'qoq',
        '--privacy',
        'strict',
      ]);
      assert.equal(roRes.status, 0, `duckdb_store.py read-only DB query failed: ${roRes.stderr}`);
      const roPayload = JSON.parse(roRes.stdout.trim());
      assert.deepEqual(roPayload.result, jsonResults['window-delta'].result);
    }

    // 5c. Mocked missing-binary graceful fallback (works on ANY host regardless of installed DuckDB)
    const fallbackHarness = `
import json, pathlib, sys
sys.path.insert(0, "engine")
import duckdb_store as ds

tel = ds.read_json_safe(pathlib.Path(sys.argv[1]))
vibes = ds.read_json_safe(pathlib.Path(sys.argv[2]))
dora = ds.read_json_safe(pathlib.Path(sys.argv[3]))

with ds.PaceMakerAnalyticsStore(
    backend="duckdb",
    db_path=":memory:",
    strict_backend=False,
    privacy_mode="strict",
    _disable_python_module=True,
    _disable_cli_binary=True,
) as store:
    store.ingest_telemetry(tel, vibes_data=vibes, dora_data=dora)
    res = store.query("summary", top_k=5)

strict_raised = False
try:
    ds.PaceMakerAnalyticsStore(
        backend="duckdb",
        db_path=":memory:",
        strict_backend=True,
        _disable_python_module=True,
        _disable_cli_binary=True,
    )
except ds.BackendUnavailableError:
    strict_raised = True

print(json.dumps({"payload": res, "strict_raised": strict_raised}))
`;
    const fbRes = runPythonInline(fallbackHarness, [telPath, vibesPath, doraPath]);
    assert.equal(fbRes.status, 0, `Missing-binary fallback harness failed: ${fbRes.stderr}`);
    const fbParsed = JSON.parse(fbRes.stdout.trim());
    assert.equal(fbParsed.payload.backend_used, 'json_fallback');
    assert.ok(fbParsed.payload.warnings.includes('duckdb_unavailable_fallback_to_json'));
    assert.deepEqual(fbParsed.payload.result, jsonResults.summary.result);
    assert.equal(fbParsed.strict_raised, true);

    // Also test CLI with an empty PATH (no duckdb binary) when python duckdb module is absent
    if (detected.backend_used !== 'duckdb_python') {
      const emptyBinDir = path.join(tmp, 'empty_bin');
      fs.mkdirSync(emptyBinDir, { recursive: true });
      const cliFallback = runPython(
        DUCKDB_ENGINE,
        [
          '--backend',
          'duckdb',
          '--telemetry',
          telPath,
          '--vibes',
          vibesPath,
          '--dora',
          doraPath,
          '--query',
          'summary',
          '--top-k',
          '5',
          '--privacy',
          'strict',
        ],
        { env: { ...process.env, PATH: emptyBinDir } }
      );
      assert.equal(cliFallback.status, 0, `CLI missing-binary fallback failed: ${cliFallback.stderr}`);
      const cliFbPayload = JSON.parse(cliFallback.stdout.trim());
      assert.equal(cliFbPayload.backend_used, 'json_fallback');
      assert.ok(cliFbPayload.warnings.includes('duckdb_unavailable_fallback_to_json'));
      assert.deepEqual(cliFbPayload.result, jsonResults.summary.result);

      const cliStrictFail = runPython(
        DUCKDB_ENGINE,
        ['--backend', 'duckdb', '--strict-backend', '--telemetry', telPath],
        { env: { ...process.env, PATH: emptyBinDir } }
      );
      assert.notEqual(cliStrictFail.status, 0, 'Expected --strict-backend to fail closed when duckdb is missing');
      assert.match(cliStrictFail.stderr, /BackendUnavailableError/);
    }

    // 5d. Enclave SQL security guard tests (INV-31 / INV-34) via --validate-sql CLI
    const allowedOutDir = path.join(tmp, 'allowed_exports');
    fs.mkdirSync(allowedOutDir, { recursive: true });
    const outsideCsv = path.join(tmp, 'outside_leak.csv');
    const symEscapeCsv = path.join(allowedOutDir, 'sym_escape.csv');
    fs.symlinkSync(outsideCsv, symEscapeCsv);

    const blockedSqlPayloads = [
      ['INSTALL httpfs;', null],
      ['IN/**/STALL httpfs;', null],
      ['LOAD httpfs;', null],
      ['LO/**/AD spatial;', null],
      ["SELECT * FROM 'https://evil.example/data.parquet';", null],
      ["SELECT * FROM 'http://169.254.169.254/latest/meta-data/';", null],
      ["SELECT * FROM 's3://private-bucket/secrets.parquet';", null],
      ["SELECT * FROM read_csv_auto('/etc/passwd');", null],
      ["SELECT * FROM read_json_auto('/etc/hosts');", null],
      ["ATTACH 'https://evil.example/ext.db' AS ext;", null],
      ['SET enable_external_access = true;', null],
      ['SET autoinstall_known_extensions = true;', null],
      ['PRAGMA enable_object_cache;', null],
      ['CALL duckdb_extensions();', null],
      ["COPY repos TO '/tmp/leak.csv';", null],
      [`COPY repos TO '${outsideCsv}';`, allowedOutDir],
      ["COPY repos TO '../outside_leak.csv';", allowedOutDir],
      [`COPY repos TO '${symEscapeCsv}';`, allowedOutDir],
      ["COPY repos FROM '/etc/passwd';", allowedOutDir],
      ['SELECT 1; DROP TABLE repos;', null],
      ["SELECT '--'; INSTALL httpfs;", null],
      ["SELECT '/*'; INSTALL httpfs; SELECT '*/';", null],
      ['COPY repos TO $$/etc/evil.csv$$;', allowedOutDir],
      ['SELECT * FROM $$/etc/passwd$$;', null],
      ['RESET enable_external_access;', null],
      ["SELECT * FROM read_json_objects('/etc/hosts');", null],
      ["SELECT * FROM sniff_csv('/etc/passwd');", null],
      ['SELECT * FROM duckdb_secrets();', null],
      ['.shell id', null],
      ["SELECT E'\\''; INSTALL httpfs; SELECT E'\\''", null],
      [`COPY "x TO 'safe.csv'" TO '/etc/evil.csv';`, allowedOutDir],
      ["SET file_search_path = '/etc';", null],
      ['SELECT 1 AS "a\'b"; INSTALL httpfs; SELECT 2 AS "c\'d";', null],
      ["SELECT * FROM/**/'/etc/passwd';", null],
    ];

    for (const [sql, outDir] of blockedSqlPayloads) {
      const cliArgs = ['--validate-sql', sql];
      if (outDir) cliArgs.push('--allowed-out-dir', outDir);
      const vRes = runPython(DUCKDB_ENGINE, cliArgs);
      assert.notEqual(vRes.status, 0, `Enclave SQL guard FAILED to reject: ${sql}`);
      assert.match(vRes.stderr, /EnclaveSecurityError/);
    }

    // Also verify bus_factor.py --help exits cleanly (no argparse % formatting crash)
    // and --db flag-like paths (CLI flag injection) are rejected fail-closed
    const bfHelp = runPython(BUS_FACTOR_ENGINE, ['--help']);
    assert.equal(bfHelp.status, 0, `bus_factor.py --help crashed: ${bfHelp.stderr}`);
    const flagDbRes = runPython(DUCKDB_ENGINE, ['--backend', 'json', '--db=-unsigned', '--telemetry', telPath]);
    assert.notEqual(flagDbRes.status, 0, 'Expected duckdb_store.py to reject leading-hyphen --db path');
    assert.match(flagDbRes.stderr, /EnclaveSecurityError/);

    // Safe SELECT and safe COPY inside allowed_out_dir MUST pass
    const safeSelect = runPython(DUCKDB_ENGINE, ['--validate-sql', 'SELECT COUNT(*) FROM repos']);
    assert.equal(safeSelect.status, 0, `Safe SELECT was wrongly rejected: ${safeSelect.stderr}`);
    assert.equal(JSON.parse(safeSelect.stdout.trim()).enclave_guard, 'PASS');

    const safeCsv = path.join(allowedOutDir, 'safe_export.csv');
    const safeCopy = runPython(DUCKDB_ENGINE, [
      '--validate-sql',
      `COPY (SELECT repo_name FROM repos) TO '${safeCsv}' (HEADER)`,
      '--allowed-out-dir',
      allowedOutDir,
    ]);
    assert.equal(safeCopy.status, 0, `Safe COPY inside allowed_out_dir was wrongly rejected: ${safeCopy.stderr}`);
    assert.equal(JSON.parse(safeCopy.stdout.trim()).enclave_guard, 'PASS');

    // Symlinked DB path refusal in duckdb_store.py AND analyze_velocity.py --duckdb-out
    const realDb = path.join(tmp, 'real_target.duckdb');
    fs.writeFileSync(realDb, '', 'utf8');
    const symDb = path.join(tmp, 'sym_target.duckdb');
    fs.symlinkSync(realDb, symDb);

    const symDbRes = runPython(DUCKDB_ENGINE, ['--backend', 'json', '--db', symDb, '--telemetry', telPath]);
    assert.notEqual(symDbRes.status, 0, 'Expected duckdb_store.py to refuse symlinked --db path');
    assert.match(symDbRes.stderr, /SymlinkRefusalError|symlink/i);

    const dummyRepo = path.join(tmp, 'DummyRepo');
    initSyntheticRepo(dummyRepo);
    gitCommitSynthetic(dummyRepo, { 'x.py': 'x = 1\n' }, 'feat: x', '2026-06-01T10:00:00Z');
    const avSymDb = runPython(ANALYZE_VELOCITY, [
      '--root',
      dummyRepo,
      '--out',
      path.join(tmp, 'av_sym_db_out'),
      '--authors',
      'Test Builder',
      '--duckdb-out',
      symDb,
    ]);
    assert.notEqual(avSymDb.status, 0, 'Expected analyze_velocity.py to refuse symlinked --duckdb-out path');
    assert.match(avSymDb.stderr, /SymlinkRefusalError|symlink/i);

    // 5e. 120-repo synthetic rollup completing cleanly with <= 8192 byte JSON stdout summary
    const scale = buildSyntheticMultiRepoDataset(120, 10);
    const tel120 = path.join(tmp, 'telemetry_120.json');
    const vibes120 = path.join(tmp, 'vibes_120.json');
    const dora120 = path.join(tmp, 'dora_120.json');
    fs.writeFileSync(tel120, JSON.stringify(scale.telemetry), 'utf8');
    fs.writeFileSync(vibes120, JSON.stringify(scale.vibes), 'utf8');
    fs.writeFileSync(dora120, JSON.stringify(scale.dora), 'utf8');

    const scaleJsonSummaries = {};
    for (const q of queryTypes) {
      const fullOut = path.join(tmp, `scale120_json_${q}.json`);
      const res = runPython(DUCKDB_ENGINE, [
        '--backend',
        'json',
        '--telemetry',
        tel120,
        '--vibes',
        vibes120,
        '--dora',
        dora120,
        '--query',
        q,
        '--top-k',
        '100',
        '--period',
        'qoq',
        '--privacy',
        'strict',
        '--out',
        fullOut,
      ]);
      assert.equal(res.status, 0, `120-repo json_fallback ${q} failed: ${res.stderr}`);
      const byteLen = Buffer.byteLength(res.stdout, 'utf8');
      assert.ok(
        byteLen <= MAX_SUMMARY_BYTES,
        `120-repo ${q} stdout summary exceeded ${MAX_SUMMARY_BYTES} bytes (got ${byteLen})`
      );
      const bounded = JSON.parse(res.stdout.trim());
      const full = JSON.parse(fs.readFileSync(fullOut, 'utf8'));
      scaleJsonSummaries[q] = { bounded, full };
    }

    assert.equal(scaleJsonSummaries.summary.full.result.repos_total, 120);
    assert.equal(scaleJsonSummaries.summary.full.result.commits_total, 1200);
    assert.ok(
      scaleJsonSummaries.summary.full.result.dora.total_deployments > 0,
      'Expected non-zero DORA deployments in 120-repo synthetic dataset'
    );
    assert.ok(
      scaleJsonSummaries.summary.full.result.top_repos[0].prog_ins > 0,
      'Expected non-zero summary.top_repos[0].prog_ins in 120-repo synthetic dataset'
    );
    assert.ok(
      scaleJsonSummaries.hotspots.full.result.top_repos_by_churn[0].prog_ins > 0,
      'Expected non-zero hotspots.top_repos_by_churn[0].prog_ins in 120-repo synthetic dataset'
    );
    assert.equal(scaleJsonSummaries.summary.bounded.result.repos_total, 120);
    assert.equal(scaleJsonSummaries.summary.bounded.result.commits_total, 1200);
    assert.equal(scaleJsonSummaries['vibes-split'].full.result.repos_total, 120);

    // If DuckDB is installed on host, also verify 120-repo scale parity & <= 8192 byte cap via live DuckDB!
    if (detected.backend_family === 'duckdb') {
      const fullOutDuck = path.join(tmp, 'scale120_duck_summary.json');
      const resDuck = runPython(DUCKDB_ENGINE, [
        '--backend',
        'duckdb',
        '--db',
        ':memory:',
        '--telemetry',
        tel120,
        '--vibes',
        vibes120,
        '--dora',
        dora120,
        '--query',
        'summary',
        '--top-k',
        '100',
        '--period',
        'qoq',
        '--privacy',
        'strict',
        '--out',
        fullOutDuck,
      ]);
      assert.equal(resDuck.status, 0, `120-repo duckdb summary failed: ${resDuck.stderr}`);
      const duckByteLen = Buffer.byteLength(resDuck.stdout, 'utf8');
      assert.ok(
        duckByteLen <= MAX_SUMMARY_BYTES,
        `120-repo duckdb summary stdout exceeded ${MAX_SUMMARY_BYTES} bytes (got ${duckByteLen})`
      );
      const duckFull = JSON.parse(fs.readFileSync(fullOutDuck, 'utf8'));
      assert.equal(duckFull.backend_family, 'duckdb');
      assert.deepEqual(duckFull.result, scaleJsonSummaries.summary.full.result);
      assert.equal(
        duckFull.verification.result_sha256,
        scaleJsonSummaries.summary.full.verification.result_sha256
      );
    }
  });
});
