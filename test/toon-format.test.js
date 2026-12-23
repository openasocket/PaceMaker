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

function runCmd(cmd, args, options = {}) {
  return spawnSync(cmd, args, {
    encoding: 'utf8',
    shell: false,
    ...options,
  });
}

function makeTempDir(prefix = 'pacemaker-toon-') {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function createRepo(repoDir, name) {
  fs.mkdirSync(path.join(repoDir, 'src', 'core'), { recursive: true });
  fs.mkdirSync(path.join(repoDir, 'tests'), { recursive: true });
  const env = {
    ...process.env,
    GIT_AUTHOR_NAME: 'Toon Node',
    GIT_AUTHOR_EMAIL: 'toon-node@example.com',
    GIT_COMMITTER_NAME: 'Toon Node',
    GIT_COMMITTER_EMAIL: 'toon-node@example.com',
  };
  const git = (args, extra = {}) => {
    const r = runCmd('git', ['-c', 'commit.gpgsign=false', ...args], {
      cwd: repoDir,
      env: { ...env, ...extra },
    });
    assert.equal(r.status, 0, `git ${args.join(' ')} failed: ${r.stderr}`);
  };
  git(['init', '-b', 'main']);
  git(['config', 'user.name', 'Toon Node']);
  git(['config', 'user.email', 'toon-node@example.com']);
  for (let i = 0; i < 4; i += 1) {
    const iso = `2026-04-${String(2 + i * 2).padStart(2, '0')}T12:00:00Z`;
    fs.writeFileSync(path.join(repoDir, 'src', 'core', `m_${i}.py`), `def f_${i}(x):\n    return x + ${i}\n`);
    fs.writeFileSync(path.join(repoDir, 'tests', `test_m_${i}.py`), `def test_${i}():\n    assert ${i} == ${i}\n`);
    git(['add', '.']);
    git(['commit', '-m', `feat(${name}): add m_${i}`], { GIT_AUTHOR_DATE: iso, GIT_COMMITTER_DATE: iso });
  }
}

test('1. Python unittest suite for engine/toon_format.py and 4 engine CLIs passes 100%', () => {
  const res = runCmd('python3', ['-m', 'unittest', 'discover', '-s', path.join(ROOT, 'test'), '-p', 'test_toon_format.py', '-v'], {
    cwd: ROOT,
  });
  assert.equal(res.status, 0, `Python unittest failed:\nSTDOUT:\n${res.stdout}\nSTDERR:\n${res.stderr}`);
});

test('2. All 4 target PaceMaker CLIs emit <= 8192 B tabular TOON, preserve JSON on disk, and reject invalid/conflicting flags fail-closed', () => {
  const tmpDir = makeTempDir();
  try {
    const ws = path.join(tmpDir, 'ws');
    const outDir = path.join(tmpDir, 'out');
    const cacheDir = path.join(tmpDir, 'cache');
    fs.mkdirSync(ws, { recursive: true });
    fs.mkdirSync(outDir, { recursive: true });
    fs.mkdirSync(cacheDir, { recursive: true });

    createRepo(path.join(ws, 'StealthRepoOne'), 'StealthRepoOne');
    createRepo(path.join(ws, 'StealthRepoTwo'), 'StealthRepoTwo');

    const homeDir = os.homedir();
    const rawOut = path.join(outDir, 'raw_telemetry.json');
    const manifestOut = path.join(outDir, 'repo_manifest.json');
    const doraOut = path.join(outDir, 'dora.json');
    const bfOut = path.join(outDir, 'bus_factor.json');
    const metricsOut = path.join(outDir, 'metrics_story.json');

    // analyze_velocity.py --format toon
    const av = runCmd('python3', [
      path.join(ENGINE_DIR, 'analyze_velocity.py'),
      '--root', ws, '--privacy', 'strict', '--all-authors', '--out', outDir, '--format', 'toon',
    ]);
    assert.equal(av.status, 0, av.stderr);
    assert.ok(Buffer.byteLength(av.stdout, 'utf8') <= MAX_BUDGET_BYTES);
    assert.match(av.stdout, /^status: PASS/m);
    assert.match(av.stdout, /^repos\[2\]\{/m);
    assert.ok(!av.stdout.includes('StealthRepoOne'));
    assert.ok(!av.stdout.includes(homeDir));
    JSON.parse(fs.readFileSync(rawOut, 'utf8'));

    // dora_ingest.py --toon (explicit repo slugs in offline enclave mode -> tabular repos[2]{...}:)
    const di = runCmd('python3', [
      path.join(ENGINE_DIR, 'dora_ingest.py'),
      '--repo', 'acme/alpha', '--repo', 'acme/beta',
      '--manifest', manifestOut, '--privacy', 'strict', '--offline', '--enclave',
      '--cache-dir', cacheDir, '--out', doraOut, '--toon',
    ]);
    assert.equal(di.status, 0, di.stderr);
    assert.ok(Buffer.byteLength(di.stdout, 'utf8') <= MAX_BUDGET_BYTES);
    assert.match(di.stdout, /^engine: pacemaker\.dora_ingest/m);
    assert.match(di.stdout, /^repos\[2\]\{/m);
    assert.ok(!di.stdout.includes(homeDir));
    JSON.parse(fs.readFileSync(doraOut, 'utf8'));

    // bus_factor.py --format toon
    const bf = runCmd('python3', [
      path.join(ENGINE_DIR, 'bus_factor.py'),
      '--root', ws, '--privacy', 'strict', '--all-authors', '--out', bfOut, '--format', 'toon',
    ]);
    assert.equal(bf.status, 0, bf.stderr);
    assert.ok(Buffer.byteLength(bf.stdout, 'utf8') <= MAX_BUDGET_BYTES);
    assert.match(bf.stdout, /^engine: pacemaker\.bus_factor/m);
    assert.match(bf.stdout, /^repos\[2\]\{/m);
    assert.ok(!bf.stdout.includes('StealthRepoOne'));
    assert.ok(!bf.stdout.includes(homeDir));
    JSON.parse(fs.readFileSync(bfOut, 'utf8'));

    // compute_metrics.py --toon
    const cm = runCmd('python3', [
      path.join(ENGINE_DIR, 'compute_metrics.py'),
      '--telemetry', rawOut, '--manifest', manifestOut,
      '--dora', doraOut, '--bus-factor', bfOut,
      '--style', 'social', '--out', metricsOut, '--toon',
    ]);
    assert.equal(cm.status, 0, cm.stderr);
    assert.ok(Buffer.byteLength(cm.stdout, 'utf8') <= MAX_BUDGET_BYTES);
    assert.match(cm.stdout, /^status: PASS/m);
    assert.match(cm.stdout, /^scorecard\[7\]\{/m);
    assert.ok(!cm.stdout.includes('StealthRepoOne'));
    assert.ok(!cm.stdout.includes(homeDir));
    JSON.parse(fs.readFileSync(metricsOut, 'utf8'));

    // Backward-compatible --format json still parses cleanly as JSON
    const cmJson = runCmd('python3', [
      path.join(ENGINE_DIR, 'compute_metrics.py'),
      '--telemetry', rawOut, '--manifest', manifestOut,
      '--style', 'social', '--out', metricsOut, '--summary-json', '--format', 'json',
    ]);
    assert.equal(cmJson.status, 0, cmJson.stderr);
    assert.equal(JSON.parse(cmJson.stdout).status, 'PASS');

    // Fail-closed rejection across all 4 CLIs
    for (const script of ['analyze_velocity.py', 'compute_metrics.py', 'dora_ingest.py', 'bus_factor.py']) {
      for (const badFlags of [['--format', 'bogus'], ['--json', '--format', 'toon'], ['--json', '--toon']]) {
        const res = runCmd('python3', [path.join(ENGINE_DIR, script), ...badFlags]);
        assert.notEqual(res.status, 0, `${script} ${badFlags.join(' ')} must exit non-zero`);
      }
    }
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
