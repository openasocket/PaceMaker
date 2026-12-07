'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const ENGINE_DIR = path.join(ROOT, 'engine');
const MAX_BUDGET_BYTES = 8192;

function makeTempDir(prefix = 'pacemaker-ctx-budget-') {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function runCmd(cmd, args, options = {}) {
  const res = spawnSync(cmd, args, {
    encoding: 'utf8',
    shell: false,
    ...options,
  });
  return res;
}

function createSyntheticRepo(repoDir, repoName) {
  fs.mkdirSync(path.join(repoDir, 'src', 'core'), { recursive: true });
  fs.mkdirSync(path.join(repoDir, 'tests'), { recursive: true });

  const gitEnv = {
    ...process.env,
    GIT_AUTHOR_NAME: 'Budget Tester',
    GIT_AUTHOR_EMAIL: 'budget@example.com',
    GIT_COMMITTER_NAME: 'Budget Tester',
    GIT_COMMITTER_EMAIL: 'budget@example.com',
  };
  const git = (args, extraEnv = {}) => {
    const r = runCmd('git', ['-c', 'commit.gpgsign=false', ...args], {
      cwd: repoDir,
      env: { ...gitEnv, ...extraEnv },
    });
    assert.equal(r.status, 0, `git ${args.join(' ')} failed: ${r.stderr}`);
    return r.stdout.trim();
  };

  git(['init', '-b', 'main']);
  git(['config', 'user.name', 'Budget Tester']);
  git(['config', 'user.email', 'budget@example.com']);

  const shas = [];
  for (let i = 0; i < 6; i += 1) {
    const day = String(2 + i * 2).padStart(2, '0');
    const iso = `2026-02-${day}T12:00:00Z`;
    fs.writeFileSync(
      path.join(repoDir, 'src', 'core', `mod_${i}.py`),
      `def fn_${i}(x):\n    return x + ${i}\n`
    );
    fs.writeFileSync(
      path.join(repoDir, 'tests', `test_mod_${i}.py`),
      `def test_fn_${i}():\n    assert ${i} == ${i}\n`
    );
    git(['add', '.']);
    git(
      ['commit', '-m', `feat(${repoName}): module ${i}`],
      { GIT_AUTHOR_DATE: iso, GIT_COMMITTER_DATE: iso }
    );
    shas.push(git(['rev-parse', 'HEAD']));
  }
  return shas;
}

test('1. Zero-standby-cost hook context budget: session-start, prompt, and tooling emit 0 bytes on ordinary inactive turns', () => {
  const tmpDir = makeTempDir('pacemaker-standby-');
  try {
    const cleanEnv = {
      ...process.env,
      HOME: tmpDir,
      XDG_STATE_HOME: path.join(tmpDir, 'state'),
    };
    delete cleanEnv.PACEMAKER_LEVEL;

    // SessionStart hook dormant by default -> 0 bytes
    const ss = runCmd(process.execPath, [path.join(ROOT, 'hooks', 'session-start.js')], {
      cwd: tmpDir,
      env: cleanEnv,
      input: JSON.stringify({ session_id: 'standby-1', cwd: tmpDir }),
    });
    assert.equal(ss.status, 0);
    assert.equal(Buffer.byteLength(ss.stdout, 'utf8'), 0, 'SessionStart must emit 0 bytes when dormant');

    // UserPromptSubmit hook on ordinary user prompt -> 0 bytes
    const pr = runCmd(process.execPath, [path.join(ROOT, 'hooks', 'prompt.js')], {
      cwd: tmpDir,
      env: cleanEnv,
      input: JSON.stringify({ session_id: 'standby-1', cwd: tmpDir, prompt: 'Fix the unit tests in src/core' }),
    });
    assert.equal(pr.status, 0);
    assert.equal(Buffer.byteLength(pr.stdout, 'utf8'), 0, 'UserPromptSubmit must emit 0 bytes on non-command prompts');

    // Tooling readiness hook on ordinary user prompt -> 0 bytes
    const tl = runCmd(process.execPath, [path.join(ROOT, 'hooks', 'tooling.js')], {
      cwd: tmpDir,
      env: cleanEnv,
      input: JSON.stringify({ session_id: 'standby-1', cwd: tmpDir, prompt: 'Fix the unit tests in src/core' }),
    });
    assert.equal(tl.status, 0);
    assert.equal(Buffer.byteLength(tl.stdout, 'utf8'), 0, 'hooks/tooling.js must emit 0 bytes on ordinary prompts');

    // Active /pacemaker status & /pacemaker tools outputs remain strictly <= 8192 UTF-8 bytes
    const activeStatus = runCmd(process.execPath, [path.join(ROOT, 'hooks', 'prompt.js')], {
      cwd: tmpDir,
      env: cleanEnv,
      input: JSON.stringify({ session_id: 'standby-1', cwd: tmpDir, prompt: '/pacemaker status' }),
    });
    assert.equal(activeStatus.status, 0);
    const statusBytes = Buffer.byteLength(activeStatus.stdout, 'utf8');
    assert.ok(statusBytes > 0 && statusBytes <= MAX_BUDGET_BYTES, `/pacemaker status bytes (${statusBytes}) out of budget`);

    const activeTools = runCmd(process.execPath, [path.join(ROOT, 'hooks', 'tooling.js'), '--check', '--json'], {
      cwd: tmpDir,
      env: cleanEnv,
    });
    assert.equal(activeTools.status, 0);
    const toolsBytes = Buffer.byteLength(activeTools.stdout, 'utf8');
    assert.ok(toolsBytes > 0 && toolsBytes <= MAX_BUDGET_BYTES, `tooling --check --json (${toolsBytes}) exceeds 8192B`);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('2. Every PaceMaker CLI summary JSON stays strictly <= 8192 UTF-8 bytes with zero home-path leakage in strict mode', () => {
  const tmpDir = makeTempDir('pacemaker-cli-budget-');
  try {
    const wsDir = path.join(tmpDir, 'workspace');
    const outDir = path.join(tmpDir, 'out');
    const cacheDir = path.join(tmpDir, 'dora-cache');
    fs.mkdirSync(wsDir, { recursive: true });
    fs.mkdirSync(outDir, { recursive: true });
    fs.mkdirSync(cacheDir, { recursive: true });

    const repoDir = path.join(wsDir, 'PrivateBudgetApp');
    createSyntheticRepo(repoDir, 'PrivateBudgetApp');

    const rawOut = path.join(outDir, 'raw_telemetry.json');
    const manifestOut = path.join(outDir, 'repo_manifest.json');
    const metricsOut = path.join(outDir, 'metrics_story.json');
    const doraOut = path.join(outDir, 'dora_metrics.json');
    const vibesOut = path.join(outDir, 'vibes_correlation.json');
    const bfOut = path.join(outDir, 'bus_factor.json');

    const homeDir = os.homedir();

    // 1. analyze_velocity.py --summary-json (writes raw_telemetry.json + repo_manifest.json into --out dir)
    const av = runCmd('python3', [
      path.join(ENGINE_DIR, 'analyze_velocity.py'),
      '--root', wsDir,
      '--privacy', 'strict',
      '--all-authors',
      '--out', outDir,
      '--summary-json',
    ]);
    assert.equal(av.status, 0, `analyze_velocity failed: ${av.stderr}`);
    assert.ok(Buffer.byteLength(av.stdout, 'utf8') <= MAX_BUDGET_BYTES, 'analyze_velocity --summary-json > 8192B');
    JSON.parse(av.stdout);
    assert.ok(!av.stdout.includes(homeDir), 'analyze_velocity --summary-json leaked homeDir');
    assert.ok(!av.stdout.includes('PrivateBudgetApp'), 'analyze_velocity --summary-json leaked private repo name');

    // 2. dora_ingest.py --offline --enclave
    const di = runCmd('python3', [
      path.join(ENGINE_DIR, 'dora_ingest.py'),
      '--manifest', manifestOut,
      '--privacy', 'strict',
      '--offline',
      '--enclave',
      '--cache-dir', cacheDir,
      '--out', doraOut,
    ]);
    assert.equal(di.status, 0, `dora_ingest failed: ${di.stderr}`);
    assert.ok(Buffer.byteLength(di.stdout, 'utf8') <= MAX_BUDGET_BYTES, 'dora_ingest stdout > 8192B');
    JSON.parse(di.stdout);
    assert.ok(!di.stdout.includes(homeDir), 'dora_ingest stdout leaked homeDir');

    // 3. vibes_correlate.py
    const vc = runCmd('python3', [
      path.join(ENGINE_DIR, 'vibes_correlate.py'),
      '--root', wsDir,
      '--privacy', 'strict',
      '--out', vibesOut,
    ]);
    assert.equal(vc.status, 0, `vibes_correlate failed: ${vc.stderr}`);
    assert.ok(Buffer.byteLength(vc.stdout, 'utf8') <= MAX_BUDGET_BYTES, 'vibes_correlate stdout > 8192B');
    JSON.parse(vc.stdout);
    assert.ok(!vc.stdout.includes(homeDir), 'vibes_correlate stdout leaked homeDir');

    // 4. bus_factor.py
    const bf = runCmd('python3', [
      path.join(ENGINE_DIR, 'bus_factor.py'),
      '--telemetry', rawOut,
      '--manifest', manifestOut,
      '--privacy', 'strict',
      '--all-authors',
      '--out', bfOut,
    ]);
    assert.equal(bf.status, 0, `bus_factor failed: ${bf.stderr}`);
    assert.ok(Buffer.byteLength(bf.stdout, 'utf8') <= MAX_BUDGET_BYTES, 'bus_factor stdout > 8192B');
    JSON.parse(bf.stdout);
    assert.ok(!bf.stdout.includes(homeDir), 'bus_factor stdout leaked homeDir');

    // 5. duckdb_store.py across all 4 query types
    for (const q of ['summary', 'hotspots', 'window-delta', 'vibes-split']) {
      const dq = runCmd('python3', [
        path.join(ENGINE_DIR, 'duckdb_store.py'),
        '--telemetry', rawOut,
        '--vibes', vibesOut,
        '--dora', doraOut,
        '--backend', 'auto',
        '--privacy', 'strict',
        '--query', q,
      ]);
      assert.equal(dq.status, 0, `duckdb_store --query ${q} failed: ${dq.stderr}`);
      assert.ok(Buffer.byteLength(dq.stdout, 'utf8') <= MAX_BUDGET_BYTES, `duckdb_store ${q} stdout > 8192B`);
      JSON.parse(dq.stdout);
      assert.ok(!dq.stdout.includes(homeDir), `duckdb_store ${q} stdout leaked homeDir`);
    }

    // 6. compute_metrics.py --summary-json
    const cm = runCmd('python3', [
      path.join(ENGINE_DIR, 'compute_metrics.py'),
      '--telemetry', rawOut,
      '--manifest', manifestOut,
      '--dora', doraOut,
      '--vibes', vibesOut,
      '--bus-factor', bfOut,
      '--style', 'social',
      '--out', metricsOut,
      '--summary-json',
    ]);
    assert.equal(cm.status, 0, `compute_metrics failed: ${cm.stderr}`);
    assert.ok(Buffer.byteLength(cm.stdout, 'utf8') <= MAX_BUDGET_BYTES, 'compute_metrics --summary-json > 8192B');
    JSON.parse(cm.stdout);
    assert.ok(!cm.stdout.includes(homeDir), 'compute_metrics --summary-json leaked homeDir');
    assert.ok(!cm.stdout.includes('PrivateBudgetApp'), 'compute_metrics --summary-json leaked private repo name');

    // 7. scripts/install-tools.js --check --json --redact-home & --dry-run --enclave --json --redact-home
    for (const extra of [['--check'], ['--dry-run', '--enclave']]) {
      const it = runCmd(process.execPath, [
        path.join(ROOT, 'scripts', 'install-tools.js'),
        ...extra,
        '--json',
        '--redact-home',
      ]);
      assert.equal(it.status, 0, `install-tools ${extra.join(' ')} failed: ${it.stderr}`);
      assert.ok(Buffer.byteLength(it.stdout, 'utf8') <= MAX_BUDGET_BYTES, `install-tools ${extra.join(' ')} > 8192B`);
      JSON.parse(it.stdout);
      assert.ok(!it.stdout.includes(homeDir), `install-tools ${extra.join(' ')} leaked homeDir`);
    }
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
