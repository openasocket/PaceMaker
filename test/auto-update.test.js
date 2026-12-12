'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { execFileSync, spawnSync } = require('node:child_process');

const {
  DEFAULT_INTERVAL_HOURS,
  MIN_INTERVAL_HOURS,
  MAX_INTERVAL_HOURS,
  LOCK_STALE_MS,
  MAX_AUTO_UPDATE_CLI_BYTES,
  HARDENED_GIT_FLAGS,
  GITHUB_LATEST_RELEASE_URL,
  normalizeSemver,
  compareSemver,
  parseIntervalHours,
  isEnclaveOrNoNetwork,
  isRunningInCliHarness,
  resolveAutoUpdatePaths,
  checkFlashMobDeferral,
  readAutoUpdateState,
  writeAutoUpdateState,
  updateAutoUpdateConfig,
  isUpdateCheckDue,
  tryAcquireUpdateLock,
  fetchJsonHttps,
  applyPaceMakerUpdate,
  checkAndMaybeAutoUpdate,
  maybeSpawnBackgroundUpdateCheck,
  getAutoUpdateStatusSummary,
  runCli,
} = require('../scripts/auto-update');
const installer = require('../scripts/install-all');

const REPO_ROOT = path.resolve(__dirname, '..');

function makeTempDir(prefix = 'pacemaker-auto-upd-') {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function createCleanEnv(cfgDir, extra = {}) {
  const base = { ...process.env };
  for (const key of [
    'CREW_HARNESS',
    'CREW_APP',
    'CREW_ACTIVE_PERSONA',
    'CREW_ENCLAVE',
    'CREW_NO_NETWORK',
    'CREW_AUTO_UPDATE',
    'CREW_AUTO_UPDATE_PERSONAS',
    'CREW_AUTO_UPDATE_ALLOW_IN_TEST',
    'PACEMAKER_LEVEL',
    'CLAUDE_PLUGIN_ROOT',
    'CLAUDECODE',
    'CLAUDE_CODE_ENTRYPOINT',
    'CODEX_THREAD_ID',
    'CODEX_SANDBOX',
    'CODEX_CI',
    'ANTIGRAVITY_CLI',
    'AGY_SESSION_ID',
    'ANTIGRAVITY_SESSION_ID',
    'ANTIGRAVITY_CONVERSATION_ID',
    'ANTIGRAVITY_AGENT',
    'AGY_CONFIG_DIR',
    'GROK_SESSION_ID',
    'GROK_HOOK_EVENT',
    'GROK_WORKSPACE_ROOT',
    'GROK_LEADER_SOCKET',
    'CURSOR_PLUGIN_ROOT',
    'CURSOR_AGENT',
    'CURSOR_CLI_CONFIG_DIR',
    'CURSOR_TRACE_ID',
    'GEMINI_CLI',
    'GEMINI_EXTENSION_DIR',
    'COPILOT_CLI',
    'GITHUB_COPILOT_CLI',
    'OPENCODE',
    'OPENCODE_SESSION_ID',
    'PI_CODING_AGENT',
    'OMP_SESSION_ID',
  ]) {
    delete base[key];
  }
  return { ...base, CREW_CONFIG_DIR: cfgDir, ...extra };
}

test('1. 24-hour default cadence, strict semver validation, interval bounds, and due-time math', () => {
  assert.equal(DEFAULT_INTERVAL_HOURS, 24);
  assert.equal(MIN_INTERVAL_HOURS, 1);
  assert.equal(MAX_INTERVAL_HOURS, 168);
  assert.equal(GITHUB_LATEST_RELEASE_URL, 'https://api.github.com/repos/openasocket/PaceMaker/releases/latest');

  assert.equal(normalizeSemver('v0.5.4'), '0.5.4');
  assert.equal(normalizeSemver('0.5.3'), '0.5.3');
  assert.equal(normalizeSemver('not-a-version'), null);
  assert.equal(normalizeSemver('0.5.4; rm -rf /'), null);
  assert.equal(normalizeSemver('v0.5.4\nmalicious'), null);

  assert.equal(compareSemver('0.5.4', '0.5.3'), 1);
  assert.equal(compareSemver('0.5.4', '0.5.4'), 0);
  assert.equal(compareSemver('0.5.2', '0.5.3'), -1);
  assert.equal(compareSemver('1.0.0', '0.99.99'), 1);
  assert.equal(compareSemver('0.5.4', '0.5.4-rc.1'), 1);

  assert.equal(parseIntervalHours(undefined), 24);
  assert.equal(parseIntervalHours(1), 1);
  assert.equal(parseIntervalHours(24), 24);
  assert.equal(parseIntervalHours(168), 168);
  assert.throws(() => parseIntervalHours(0), /Invalid auto-update interval/i);
  assert.throws(() => parseIntervalHours(169), /Invalid auto-update interval/i);
  assert.throws(() => parseIntervalHours(12.5), /Invalid auto-update interval/i);
  assert.throws(() => parseIntervalHours('abc'), /Invalid auto-update interval/i);

  const baseMs = Date.parse('2026-12-12T00:00:00.000Z');
  const dayMs = 24 * 60 * 60 * 1000;

  assert.equal(isUpdateCheckDue({ enabled: true, intervalHours: 24, lastCheckedAt: null }, baseMs).due, true);
  assert.equal(
    isUpdateCheckDue(
      { enabled: true, intervalHours: 24, lastCheckedAt: new Date(baseMs).toISOString() },
      baseMs + dayMs - 60_000
    ).due,
    false
  );
  assert.equal(
    isUpdateCheckDue(
      { enabled: true, intervalHours: 24, lastCheckedAt: new Date(baseMs).toISOString() },
      baseMs + dayMs
    ).due,
    true
  );
  assert.equal(isUpdateCheckDue({ enabled: false, intervalHours: 24, lastCheckedAt: null }, baseMs).due, false);
});

test('2. CrewFlashMob deferral skips solo update when flashmob.json is present and persona updates are enabled', async () => {
  const tmp = makeTempDir('pm-upd-defer-');
  const cfgDir = path.join(tmp, 'crew-cfg');
  const fakeRoot = path.join(tmp, 'fake-pkg');
  fs.mkdirSync(fakeRoot, { recursive: true });
  fs.writeFileSync(path.join(fakeRoot, 'package.json'), JSON.stringify({ name: 'pacemaker', version: '0.5.3' }), 'utf8');

  try {
    const env = createCleanEnv(cfgDir, { CLAUDECODE: '1' });
    const regDir = path.join(cfgDir, 'registry', 'personas');
    const flashmobReg = path.join(regDir, 'flashmob.json');
    const flashmobCfg = path.join(cfgDir, 'auto-update.json');

    // (a) No flashmob.json -> solo mode active (does not defer)
    assert.equal(checkFlashMobDeferral(env).deferred, false);

    // (b) flashmob.json present, no auto-update.json -> defaults enabled=true & updatePersonas=true -> DEFER
    fs.mkdirSync(regDir, { recursive: true });
    fs.writeFileSync(flashmobReg, JSON.stringify({ id: 'flashmob', version: '0.8.9' }), 'utf8');
    assert.equal(checkFlashMobDeferral(env).deferred, true);

    const deferredCheck = await checkAndMaybeAutoUpdate({
      env,
      rootDir: fakeRoot,
      nowMs: Date.parse('2026-12-12T10:00:00.000Z'),
      fetchLatest: async () => {
        throw new Error('fetchLatest MUST NOT be called when deferred to CrewFlashMob');
      },
      applyUpdate: async () => {
        throw new Error('applyUpdate MUST NOT be called when deferred to CrewFlashMob');
      },
    });
    assert.equal(deferredCheck.ok, true);
    assert.equal(deferredCheck.checked, false);
    assert.equal(deferredCheck.updated, false);
    assert.equal(deferredCheck.deferred, true);
    assert.equal(deferredCheck.status, 'deferred_to_flashmob');

    const deferredSpawn = maybeSpawnBackgroundUpdateCheck({
      env,
      allowInTest: true,
      spawn: () => {
        throw new Error('spawn MUST NOT run when deferred to CrewFlashMob');
      },
    });
    assert.equal(deferredSpawn.spawned, false);
    assert.equal(deferredSpawn.reason, 'deferred_to_flashmob');

    const statusDeferred = getAutoUpdateStatusSummary({ env, rootDir: fakeRoot });
    assert.equal(statusDeferred.deferredToFlashMob, true);
    assert.equal(statusDeferred.status, 'deferred_to_flashmob');
    assert.equal(statusDeferred.checkDue, false);

    // (c) flashmob.json present, auto-update.json explicitly enabled + updatePersonas=true -> DEFER
    fs.writeFileSync(flashmobCfg, JSON.stringify({ enabled: true, updatePersonas: true, intervalHours: 8 }), 'utf8');
    assert.equal(checkFlashMobDeferral(env).deferred, true);

    // (d) flashmob.json present, but auto-update.json disables updatePersonas -> PaceMaker takes over solo!
    fs.writeFileSync(flashmobCfg, JSON.stringify({ enabled: true, updatePersonas: false, intervalHours: 8 }), 'utf8');
    const noPersonasDeferral = checkFlashMobDeferral(env);
    assert.equal(noPersonasDeferral.deferred, false);
    assert.equal(noPersonasDeferral.reason, 'flashmob_personas_disabled');

    let fetched = 0;
    const soloFallback = await checkAndMaybeAutoUpdate({
      env,
      rootDir: fakeRoot,
      nowMs: Date.parse('2026-12-12T11:00:00.000Z'),
      fetchLatest: async () => {
        fetched += 1;
        return { ok: true, version: '0.5.3', source: 'mock' };
      },
    });
    assert.equal(soloFallback.ok, true);
    assert.equal(soloFallback.checked, true);
    assert.equal(soloFallback.status, 'up_to_date');
    assert.equal(fetched, 1);

    // (e) flashmob.json present, but auto-update.json disables enabled -> PaceMaker takes over solo!
    fs.writeFileSync(flashmobCfg, JSON.stringify({ enabled: false, updatePersonas: true, intervalHours: 8 }), 'utf8');
    const disabledFlashmob = checkFlashMobDeferral(env);
    assert.equal(disabledFlashmob.deferred, false);
    assert.equal(disabledFlashmob.reason, 'flashmob_auto_update_disabled');

    // (f) CREW_AUTO_UPDATE_PERSONAS=0 overrides flashmob persona deferral
    fs.writeFileSync(flashmobCfg, JSON.stringify({ enabled: true, updatePersonas: true }), 'utf8');
    assert.equal(checkFlashMobDeferral({ ...env, CREW_AUTO_UPDATE_PERSONAS: '0' }).deferred, false);

    // (g) Symlinked flashmob.json fails closed (never treated as valid registry entry)
    const outside = path.join(tmp, 'outside.json');
    fs.writeFileSync(outside, '{"id":"flashmob"}\n', 'utf8');
    fs.unlinkSync(flashmobReg);
    fs.symlinkSync(outside, flashmobReg);
    assert.equal(checkFlashMobDeferral(env).deferred, false);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('3. 24h cadence enforcement, Crew Desktop (CREW_APP=1), enclave/no-network, and CREW_AUTO_UPDATE=0 guards', async () => {
  const tmp = makeTempDir('pm-upd-guards-');
  const cfgDir = path.join(tmp, 'crew-cfg');
  const fakeRoot = path.join(tmp, 'fake-pkg');
  fs.mkdirSync(fakeRoot, { recursive: true });
  fs.writeFileSync(path.join(fakeRoot, 'package.json'), JSON.stringify({ name: 'pacemaker', version: '0.5.3' }), 'utf8');

  try {
    const t0 = Date.parse('2026-12-12T00:00:00.000Z');

    // (a) Crew Desktop (`CREW_APP=1`) checks version but NEVER applies CLI auto-update
    let applyCalls = 0;
    const desktopEnv = createCleanEnv(cfgDir, { CREW_APP: '1' });
    assert.equal(isRunningInCliHarness(desktopEnv).isCliHarness, false);
    assert.equal(isRunningInCliHarness(desktopEnv).harness, 'crew');
    const desktopRes = await checkAndMaybeAutoUpdate({
      env: desktopEnv,
      rootDir: fakeRoot,
      nowMs: t0,
      fetchLatest: async () => ({ ok: true, version: '0.5.4', source: 'mock' }),
      applyUpdate: async () => {
        applyCalls += 1;
        return { ok: true, installedVersion: '0.5.4' };
      },
    });
    assert.equal(desktopRes.ok, true);
    assert.equal(desktopRes.checked, true);
    assert.equal(desktopRes.updated, false);
    assert.equal(desktopRes.updateAvailable, true);
    assert.equal(desktopRes.status, 'skipped_non_cli');
    assert.equal(applyCalls, 0);

    // Verify state persisted at $CREW_CONFIG_DIR/auto-update/pacemaker.json with 0o600
    const { statePath } = resolveAutoUpdatePaths(desktopEnv);
    assert.equal(statePath, path.join(cfgDir, 'auto-update', 'pacemaker.json'));
    assert.ok(fs.existsSync(statePath));
    if (process.platform !== 'win32') {
      const mode = fs.lstatSync(statePath).mode & 0o777;
      assert.equal(mode, 0o600, `Expected 0o600 permissions on ${statePath}, got 0o${mode.toString(8)}`);
    }

    // (b) 12 hours later (< 24h) in Claude Code CLI -> throttled (0 network calls)
    let fetchCalls = 0;
    const claudeEnv = createCleanEnv(cfgDir, { CLAUDECODE: '1' });
    assert.equal(isRunningInCliHarness(claudeEnv).isCliHarness, true);
    const throttled = await checkAndMaybeAutoUpdate({
      env: claudeEnv,
      rootDir: fakeRoot,
      nowMs: t0 + 12 * 60 * 60 * 1000,
      fetchLatest: async () => {
        fetchCalls += 1;
        return { ok: true, version: '0.5.4', source: 'mock' };
      },
    });
    assert.equal(throttled.checked, false);
    assert.equal(throttled.reason, 'not_due');
    assert.equal(fetchCalls, 0);

    // (c) 24 hours later -> due -> updates automatically in CLI harness!
    const updated = await checkAndMaybeAutoUpdate({
      env: claudeEnv,
      rootDir: fakeRoot,
      nowMs: t0 + 24 * 60 * 60 * 1000,
      fetchLatest: async () => {
        fetchCalls += 1;
        return { ok: true, version: '0.5.4', source: 'mock' };
      },
      applyUpdate: async ({ latestVersion, harness }) => {
        applyCalls += 1;
        assert.equal(latestVersion, '0.5.4');
        assert.equal(harness, 'claude');
        return { ok: true, method: 'mock-release-clone', installedVersion: '0.5.4' };
      },
    });
    assert.equal(updated.ok, true);
    assert.equal(updated.checked, true);
    assert.equal(updated.updated, true);
    assert.equal(updated.status, 'updated');
    assert.equal(updated.previousVersion, '0.5.3');
    assert.equal(updated.installedVersion, '0.5.4');
    assert.equal(fetchCalls, 1);
    assert.equal(applyCalls, 1);

    // (d) Enclave & CREW_NO_NETWORK hard-block network even with force=true
    for (const flag of [{ CREW_ENCLAVE: '1' }, { CREW_NO_NETWORK: '1' }]) {
      const blockedEnv = createCleanEnv(cfgDir, { CLAUDECODE: '1', ...flag });
      assert.equal(isEnclaveOrNoNetwork(blockedEnv), true);
      const res = await checkAndMaybeAutoUpdate({
        env: blockedEnv,
        rootDir: fakeRoot,
        nowMs: t0 + 72 * 60 * 60 * 1000,
        force: true,
        fetchLatest: async () => {
          throw new Error('fetchLatest MUST NOT be called under enclave/no-network');
        },
      });
      assert.equal(res.checked, false);
      assert.equal(res.status, 'skipped_enclave');
    }

    // (e) CREW_AUTO_UPDATE=0 kill-switch disables solo auto-update
    const killedEnv = createCleanEnv(cfgDir, { CLAUDECODE: '1', CREW_AUTO_UPDATE: '0' });
    assert.equal(readAutoUpdateState({ env: killedEnv, rootDir: fakeRoot }).enabled, false);
    const killedRes = await checkAndMaybeAutoUpdate({
      env: killedEnv,
      rootDir: fakeRoot,
      nowMs: t0 + 72 * 60 * 60 * 1000,
      fetchLatest: async () => {
        throw new Error('fetchLatest MUST NOT be called when CREW_AUTO_UPDATE=0');
      },
    });
    assert.equal(killedRes.checked, false);
    assert.equal(killedRes.status, 'skipped_disabled');
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('4. Dirty git worktree refuses overwrite, lockfile (wx + 5m stale guard) prevents races, symlinks & non-HTTPS fail closed', async () => {
  const tmp = makeTempDir('pm-upd-safety-');
  const cfgDir = path.join(tmp, 'crew-cfg');
  const repo = path.join(tmp, 'repo');
  const env = createCleanEnv(cfgDir, { CODEX_THREAD_ID: 'thr-1' });

  try {
    fs.mkdirSync(repo, { recursive: true });
    execFileSync('git', ['init', '-b', 'main'], { cwd: repo, stdio: 'ignore' });
    execFileSync('git', ['config', 'user.email', 'test@example.com'], { cwd: repo, stdio: 'ignore' });
    execFileSync('git', ['config', 'user.name', 'Test'], { cwd: repo, stdio: 'ignore' });
    execFileSync('git', ['remote', 'add', 'origin', 'https://github.com/openasocket/PaceMaker.git'], {
      cwd: repo,
      stdio: 'ignore',
    });
    fs.writeFileSync(path.join(repo, 'package.json'), JSON.stringify({ name: 'pacemaker', version: '0.5.3' }), 'utf8');
    execFileSync('git', ['add', 'package.json'], { cwd: repo, stdio: 'ignore' });
    execFileSync(
      'git',
      ['-c', 'commit.gpgsign=false', 'commit', '-m', 'init'],
      { cwd: repo, stdio: 'ignore' }
    );

    // Dirty worktree -> applyPaceMakerUpdate refuses overwrite; checkAndMaybeAutoUpdate reports update_available
    fs.writeFileSync(path.join(repo, 'dirty.txt'), 'local wip\n', 'utf8');
    const dirtyApply = applyPaceMakerUpdate({ latestVersion: '0.5.4', rootDir: repo, env });
    assert.equal(dirtyApply.ok, false);
    assert.equal(dirtyApply.skippedDirtyWorktree, true);
    assert.match(dirtyApply.error, /uncommitted changes/i);

    const dirtyCheck = await checkAndMaybeAutoUpdate({
      env,
      rootDir: repo,
      nowMs: Date.now() - 48 * 60 * 60 * 1000,
      fetchLatest: async () => ({ ok: true, version: '0.5.4', source: 'mock' }),
    });
    assert.equal(dirtyCheck.ok, true);
    assert.equal(dirtyCheck.updated, false);
    assert.equal(dirtyCheck.updateAvailable, true);
    assert.equal(dirtyCheck.status, 'update_available');
    assert.equal(fs.readFileSync(path.join(repo, 'dirty.txt'), 'utf8'), 'local wip\n');

    // Non-HTTPS URL rejected fail-closed in fetchJsonHttps & standalone applyPaceMakerUpdate
    await assert.rejects(() => fetchJsonHttps('http://api.github.com/repos/openasocket/PaceMaker/releases/latest'), /Refusing non-HTTPS/i);
    await assert.rejects(() => fetchJsonHttps('file:///etc/passwd'), /Refusing non-HTTPS/i);
    const nonGitRoot = path.join(tmp, 'standalone');
    fs.mkdirSync(nonGitRoot, { recursive: true });
    const badRepoUrl = applyPaceMakerUpdate({
      latestVersion: '0.5.4',
      rootDir: nonGitRoot,
      env,
      repoGitUrl: 'file:///tmp/evil-repo',
    });
    assert.equal(badRepoUrl.ok, false);
    assert.match(badRepoUrl.error, /Refusing non-HTTPS/i);

    // Active lockfile prevents concurrent runs; stale (>5m) lockfile is recovered
    const { autoUpdateDir, lockPath, statePath } = resolveAutoUpdatePaths(env);
    fs.mkdirSync(autoUpdateDir, { recursive: true });
    fs.writeFileSync(lockPath, JSON.stringify({ pid: 999999 }), 'utf8');
    const nowMs = Date.now();
    const lockedRes = await checkAndMaybeAutoUpdate({
      env,
      rootDir: repo,
      force: true,
      nowMs,
      fetchLatest: async () => {
        throw new Error('fetchLatest MUST NOT run while locked');
      },
    });
    assert.equal(lockedRes.checked, false);
    assert.equal(lockedRes.status, 'locked');

    const spawnLocked = maybeSpawnBackgroundUpdateCheck({
      env,
      harness: 'codex',
      nowMs,
      allowInTest: true,
      spawn: () => {
        throw new Error('spawn MUST NOT run while locked');
      },
    });
    assert.equal(spawnLocked.spawned, false);
    assert.equal(spawnLocked.reason, 'locked');

    // Stale lockfile (>5m old) is automatically superseded by tryAcquireUpdateLock
    const release = tryAcquireUpdateLock(lockPath, cfgDir, nowMs + LOCK_STALE_MS + 1000);
    assert.equal(typeof release, 'function', 'Stale (>5m) lock must be reclaimed');
    release();
    assert.equal(fs.existsSync(lockPath), false, 'Release must clean up lockfile');

    // Symlinked state file fails closed and never overwrites external target
    const sentinel = path.join(tmp, 'outside-sentinel.txt');
    fs.writeFileSync(sentinel, 'DO_NOT_OVERWRITE', 'utf8');
    if (fs.existsSync(statePath)) fs.unlinkSync(statePath);
    fs.symlinkSync(sentinel, statePath);
    assert.throws(
      () => writeAutoUpdateState({ enabled: true, intervalHours: 24 }, { env, rootDir: repo }),
      /Refused symlink/i
    );
    assert.equal(fs.readFileSync(sentinel, 'utf8'), 'DO_NOT_OVERWRITE');

    // Static security invariants on scripts/auto-update.js
    const src = fs.readFileSync(path.join(REPO_ROOT, 'scripts', 'auto-update.js'), 'utf8');
    assert.ok(HARDENED_GIT_FLAGS.includes('core.hooksPath=/dev/null'));
    assert.ok(HARDENED_GIT_FLAGS.includes('core.symlinks=false'));
    assert.ok(HARDENED_GIT_FLAGS.includes('protocol.file.allow=never'));
    assert.ok(!/\bexecSync\s*\(/.test(src), 'scripts/auto-update.js must never call execSync');
    assert.ok(!/\bshell\s*:\s*true\b/.test(src), 'scripts/auto-update.js must never pass shell: true');
    assert.ok(/\bshell\s*:\s*false\b/.test(src), 'scripts/auto-update.js must pass shell: false');
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('5. Non-blocking background spawn, CLI commands (<=8 KiB JSON), zero-stdout hooks, and package/installer wiring', async () => {
  const tmp = makeTempDir('pm-upd-cli-');
  const cfgDir = path.join(tmp, 'crew-cfg');
  const fakeHome = path.join(tmp, 'home');
  fs.mkdirSync(fakeHome, { recursive: true });

  try {
    const t0 = Date.parse('2026-12-12T00:00:00.000Z');
    const agyEnv = createCleanEnv(cfgDir, { HOME: fakeHome, ANTIGRAVITY_CLI: '1' });

    // (a) Default test context blocks spawning unless explicitly allowed
    const inTest = maybeSpawnBackgroundUpdateCheck({
      env: { ...agyEnv, NODE_TEST_CONTEXT: 'child-v8' },
      nowMs: t0,
      spawn: () => {
        throw new Error('Must not spawn during NODE_TEST_CONTEXT');
      },
    });
    assert.equal(inTest.spawned, false);
    assert.equal(inTest.reason, 'test_context');

    // (b) Solo + CLI harness + never checked -> spawns detached unref'd background updater
    const spawnedCalls = [];
    let unrefCalled = false;
    const mockSpawn = (cmd, args, opts) => {
      spawnedCalls.push({ cmd, args, opts });
      return {
        unref() {
          unrefCalled = true;
        },
      };
    };

    const first = maybeSpawnBackgroundUpdateCheck({
      env: agyEnv,
      nowMs: t0,
      allowInTest: true,
      spawn: mockSpawn,
    });
    assert.equal(first.spawned, true);
    assert.equal(first.harness, 'antigravity');
    assert.equal(unrefCalled, true);
    assert.equal(spawnedCalls.length, 1);
    assert.deepEqual(spawnedCalls[0].args.slice(-4), ['check', '--background', '--harness', 'antigravity']);
    assert.equal(spawnedCalls[0].opts.detached, true);
    assert.equal(spawnedCalls[0].opts.stdio, 'ignore');
    assert.equal(spawnedCalls[0].opts.shell, false);

    // (c) Recent check -> 12 hours later MUST NOT spawn
    writeAutoUpdateState(
      { enabled: true, intervalHours: 24, lastCheckedAt: new Date(t0).toISOString(), lastCheckStatus: 'up_to_date' },
      { env: agyEnv }
    );
    const tooSoon = maybeSpawnBackgroundUpdateCheck({
      env: agyEnv,
      nowMs: t0 + 12 * 60 * 60 * 1000,
      allowInTest: true,
      spawn: mockSpawn,
    });
    assert.equal(tooSoon.spawned, false);
    assert.equal(tooSoon.reason, 'not_due');
    assert.equal(spawnedCalls.length, 1);

    // (d) 24 hours later -> spawns again!
    const dueAgain = maybeSpawnBackgroundUpdateCheck({
      env: agyEnv,
      nowMs: t0 + 24 * 60 * 60 * 1000,
      allowInTest: true,
      spawn: mockSpawn,
    });
    assert.equal(dueAgain.spawned, true);
    assert.equal(spawnedCalls.length, 2);

    // (e) Crew Desktop (CREW_APP=1) MUST NOT spawn even after 48h
    const desktopSpawn = maybeSpawnBackgroundUpdateCheck({
      env: createCleanEnv(cfgDir, { HOME: fakeHome, CREW_APP: '1' }),
      nowMs: t0 + 48 * 60 * 60 * 1000,
      allowInTest: true,
      spawn: mockSpawn,
    });
    assert.equal(desktopSpawn.spawned, false);
    assert.equal(desktopSpawn.reason, 'non_cli_harness');

    // (f) CLI status, config, background check (0 stdout bytes), and conflicting flags
    const st0 = await runCli(['status', '--json'], { env: agyEnv, rootDir: REPO_ROOT });
    assert.equal(st0.ok, true);
    assert.ok(Buffer.byteLength(st0.stdout, 'utf8') <= MAX_AUTO_UPDATE_CLI_BYTES);
    const st0Data = JSON.parse(st0.stdout);
    assert.equal(st0Data.enabled, true);
    assert.equal(st0Data.intervalHours, 24);
    assert.equal(st0Data.isCliHarness, true);

    const cfgOff = await runCli(['config', '--disable', '--json'], { env: agyEnv, rootDir: REPO_ROOT });
    assert.equal(cfgOff.ok, true);
    assert.equal(JSON.parse(cfgOff.stdout).enabled, false);

    const cfg12 = await runCli(['config', '--enable', '--interval-hours', '12', '--json'], {
      env: agyEnv,
      rootDir: REPO_ROOT,
    });
    assert.equal(cfg12.ok, true);
    assert.equal(JSON.parse(cfg12.stdout).intervalHours, 12);

    const bgCheck = await runCli(['check', '--background', '--force'], {
      env: agyEnv,
      rootDir: REPO_ROOT,
      fetchLatest: async () => ({ ok: true, version: '0.5.3', source: 'mock' }),
    });
    assert.equal(bgCheck.ok, true);
    assert.equal(bgCheck.stdout, '');
    assert.equal(bgCheck.stderr, '');

    await assert.rejects(
      () => runCli(['config', '--enable', '--disable'], { env: agyEnv, rootDir: REPO_ROOT }),
      /at most one/i
    );

    // (g) hooks/session-start.js emits strictly 0 stdout bytes on dormant turns even with CLI env vars set
    const hookEnv = createCleanEnv(cfgDir, {
      HOME: fakeHome,
      XDG_STATE_HOME: path.join(tmp, 'state'),
      CLAUDECODE: '1',
    });
    const ssRes = spawnSync(process.execPath, [path.join(REPO_ROOT, 'hooks', 'session-start.js')], {
      cwd: tmp,
      env: hookEnv,
      input: JSON.stringify({ session_id: 'auto-upd-hook-1', cwd: tmp }),
      encoding: 'utf8',
      shell: false,
      timeout: 5000,
    });
    assert.equal(ssRes.status, 0);
    assert.equal(Buffer.byteLength(ssRes.stdout, 'utf8'), 0, 'SessionStart hook must emit 0 bytes when dormant');
    assert.equal(Buffer.byteLength(ssRes.stderr, 'utf8'), 0, 'SessionStart hook must emit 0 stderr bytes');

    // (h) package.json & scripts/install-all.js wiring
    const pkg = JSON.parse(fs.readFileSync(path.join(REPO_ROOT, 'package.json'), 'utf8'));
    assert.equal(pkg.bin['pacemaker-update'], './scripts/auto-update.js');
    assert.equal(pkg.scripts['update:status'], 'node scripts/auto-update.js status');
    assert.equal(pkg.scripts['update:check'], 'node scripts/auto-update.js check');
    assert.ok(installer.SYNC_ITEMS.includes('scripts'), 'SYNC_ITEMS must include scripts so installed copies have auto-update.js');
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
