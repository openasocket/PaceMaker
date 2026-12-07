'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const INSTALL_TOOLS_PATH = path.join(ROOT, 'scripts', 'install-tools.js');
const TOOLING_HOOK_PATH = path.join(ROOT, 'hooks', 'tooling.js');
const PERSONA_PATH = path.join(ROOT, 'crew-persona.json');
const PACKAGE_PATH = path.join(ROOT, 'package.json');

const installTools = require(INSTALL_TOOLS_PATH);
const toolingHook = require(TOOLING_HOOK_PATH);

function makeTempDir(prefix = 'pacemaker-install-tools-test-') {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function writeFakeExecutable(dir, name, content = '#!/bin/sh\nexit 0\n') {
  fs.mkdirSync(dir, { recursive: true });
  const p = path.join(dir, name);
  fs.writeFileSync(p, content, { mode: 0o755 });
  return p;
}

test('1. Static security invariants: zero curl|sh, zero shell:true/execSync, strict shell:false, 10-var scrubChildEnv, secret scrubbing', () => {
  const installerSrc = fs.readFileSync(INSTALL_TOOLS_PATH, 'utf8');
  const hookSrc = fs.readFileSync(TOOLING_HOOK_PATH, 'utf8');

  for (const [label, src] of [
    ['scripts/install-tools.js', installerSrc],
    ['hooks/tooling.js', hookSrc],
  ]) {
    assert.ok(!/curl\b[^;\n]*\|\s*(?:ba)?sh/i.test(src), `${label} must never pipe curl to shell`);
    assert.ok(!/wget\b[^;\n]*\|\s*(?:ba)?sh/i.test(src), `${label} must never pipe wget to shell`);
    assert.ok(!/\bexecSync\s*\(/.test(src), `${label} must never call execSync`);
    assert.ok(!/\bshell\s*:\s*true\b/.test(src), `${label} must never pass shell: true`);
  }

  assert.ok(/\bshell\s*:\s*false\b/.test(installerSrc), 'scripts/install-tools.js must explicitly pass shell: false');

  // Verify all 10 dangerous environment variables are stripped by scrubChildEnv
  const expectedScrubbed = [
    'NODE_OPTIONS',
    'LD_PRELOAD',
    'LD_LIBRARY_PATH',
    'DYLD_INSERT_LIBRARIES',
    'DYLD_LIBRARY_PATH',
    'GIT_SSH_COMMAND',
    'GIT_EXEC_PATH',
    'BASH_ENV',
    'ENV',
    'PROMPT_COMMAND',
  ];
  const dirtyEnv = { PATH: '/usr/bin', SAFE_KEEP: 'ok' };
  for (const k of expectedScrubbed) {
    dirtyEnv[k] = 'injected-value';
  }
  const cleaned = installTools.scrubChildEnv(dirtyEnv);
  assert.equal(cleaned.PATH, '/usr/bin');
  assert.equal(cleaned.SAFE_KEEP, 'ok');
  for (const k of expectedScrubbed) {
    assert.equal(cleaned[k], undefined, `scrubChildEnv must strip ${k}`);
  }

  // Verify secret scrubbing on dynamically assembled tokens
  const fakeGh = 'ghp_' + '1234567890abcdefghij123456';
  const fakeAws = 'AKIA' + 'IOSFODNN7EXAMPLE';
  const scrubbed = installTools.scrubSecrets(`err ${fakeGh} and ${fakeAws}`);
  assert.ok(!scrubbed.includes(fakeGh));
  assert.ok(!scrubbed.includes(fakeAws));
  assert.ok(scrubbed.includes('<redacted-secret>'));
});

test('2. Cross-platform planning (--check/--list/--dry-run across darwin, linux, win32), --no-sudo, aliases, --redact-home, <= 8192B JSON, exit code 2 fail-closed', () => {
  const tmpDir = makeTempDir('pacemaker-xplat-');
  try {
    const fakeHome = path.join(tmpDir, 'fake-home');
    const fakeBin = path.join(tmpDir, 'bin');
    fs.mkdirSync(fakeHome, { recursive: true });
    writeFakeExecutable(fakeBin, 'python3');

    // darwin with brew + npx
    const darwinPlan = installTools.buildInstallPlan({
      platform: 'darwin',
      env: { PATH: fakeBin, HOME: fakeHome },
      managers: { brew: '/opt/homebrew/bin/brew', npx: '/usr/local/bin/npx' },
      includeDefaultDirs: false,
    });
    assert.equal(darwinPlan.platform, 'darwin');
    assert.equal(darwinPlan.totalSelected, 6);
    assert.equal(darwinPlan.items.find((i) => i.id === 'python3').installed, true);
    assert.equal(darwinPlan.items.find((i) => i.id === 'duckdb').command, 'brew install duckdb');
    assert.equal(darwinPlan.items.find((i) => i.id === 'chromium').command, 'npx playwright install chromium');

    // linux with apt + sudo vs --no-sudo
    const linuxSudo = installTools.buildInstallPlan({
      platform: 'linux',
      env: { PATH: fakeBin, HOME: fakeHome },
      managers: { apt: '/usr/bin/apt-get', sudo: '/usr/bin/sudo', brew: '/usr/local/bin/brew' },
      includeDefaultDirs: false,
      isRoot: false,
      noSudo: false,
    });
    assert.equal(linuxSudo.items.find((i) => i.id === 'ffmpeg').binary, '/usr/bin/sudo');
    assert.equal(linuxSudo.items.find((i) => i.id === 'ffmpeg').args[0], '/usr/bin/apt-get');

    const linuxNoSudo = installTools.buildInstallPlan({
      platform: 'linux',
      env: { PATH: fakeBin, HOME: fakeHome },
      managers: { apt: '/usr/bin/apt-get', sudo: '/usr/bin/sudo', brew: '/usr/local/bin/brew' },
      includeDefaultDirs: false,
      isRoot: false,
      noSudo: true,
    });
    assert.equal(linuxNoSudo.items.find((i) => i.id === 'ffmpeg').manager, 'brew');

    // win32 with winget + npx
    const winPlan = installTools.buildInstallPlan({
      platform: 'win32',
      env: { PATH: '', USERPROFILE: fakeHome },
      managers: { winget: 'C:\\Windows\\winget.exe', npx: 'C:\\Node\\npx.cmd' },
      includeDefaultDirs: false,
      skipDetectInstalled: true,
    });
    assert.equal(winPlan.platform, 'win32');
    assert.equal(winPlan.items.find((i) => i.id === 'duckdb').manager, 'winget');
    assert.equal(winPlan.items.find((i) => i.id === 'chromium').manager, 'npx');

    // Dry-run never spawns any subprocess and produces <= 8192B valid JSON with home redacted
    let spawnCount = 0;
    const report = installTools.executeInstallPlan(darwinPlan, {
      dryRun: true,
      spawnFn: () => {
        spawnCount += 1;
        return { status: 0 };
      },
    });
    assert.equal(spawnCount, 0, '--dry-run must execute 0 subprocesses');
    const jsonOut = installTools.formatJsonReport(report, {
      maxBytes: installTools.MAX_JSON_REPORT_BYTES,
      redactHome: true,
      env: { HOME: fakeHome },
    });
    assert.ok(Buffer.byteLength(jsonOut, 'utf8') <= 8192, 'JSON output must be <= 8192 bytes');
    assert.ok(!jsonOut.includes(fakeHome), '--redact-home must strip fakeHome');
    const parsed = JSON.parse(jsonOut);
    assert.equal(parsed.dryRun, true);
    assert.equal(parsed.summary.total, 6);

    // Alias playwright -> chromium & category filtering
    assert.deepEqual(installTools.selectTargetTools({ tools: ['playwright'] }), ['chromium']);
    assert.deepEqual(installTools.selectTargetTools({ categories: ['analytics'] }), ['duckdb']);

    // CLI fail-closed exit code 2 on invalid tool, category, platform, or unknown option
    for (const badArgs of [
      ['--tools', 'nonexistent_tool'],
      ['--category', 'bogus_cat'],
      ['--platform', 'plan9'],
      ['--unknown-flag'],
    ]) {
      const res = spawnSync(process.execPath, [INSTALL_TOOLS_PATH, ...badArgs], { encoding: 'utf8' });
      assert.equal(res.status, 2, `Expected exit 2 for ${badArgs.join(' ')}, got ${res.status}`);
    }

    // Live CLI --check --json and --list --json
    for (const flag of ['--check', '--list', '--dry-run']) {
      const res = spawnSync(process.execPath, [INSTALL_TOOLS_PATH, flag, '--json', '--redact-home'], {
        encoding: 'utf8',
      });
      assert.equal(res.status, 0, `${flag} --json failed: ${res.stderr}`);
      assert.ok(Buffer.byteLength(res.stdout, 'utf8') <= 8192);
      const doc = JSON.parse(res.stdout);
      assert.equal(doc.dryRun, true);
      assert.equal(doc.chromiumFlags.ok, true);
    }
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('3. --enclave air-gapped mode blocks all outbound installs, executes 0 subprocesses, and fails closed with exit code 2 when tools are missing', () => {
  const tmpDir = makeTempDir('pacemaker-enclave-');
  try {
    const fakeBin = path.join(tmpDir, 'bin');
    writeFakeExecutable(fakeBin, 'python3');

    const plan = installTools.buildInstallPlan({
      platform: 'darwin',
      env: { PATH: fakeBin, HOME: tmpDir },
      managers: { brew: '/opt/homebrew/bin/brew' },
      tools: ['python3', 'duckdb'],
      includeDefaultDirs: false,
      enclave: true,
    });
    assert.equal(plan.enclave, true);
    assert.equal(plan.enclaveBlocked, 1);
    assert.equal(plan.toInstall, 0);
    const pyItem = plan.items.find((i) => i.id === 'python3');
    const ddbItem = plan.items.find((i) => i.id === 'duckdb');
    assert.equal(pyItem.action, 'already-installed');
    assert.equal(ddbItem.action, 'enclave-blocked');
    assert.equal(ddbItem.binary, null);
    assert.equal(ddbItem.manager, null);

    // Even if a plan item was manually forged as 'install', executeInstallPlan({ enclave: true }) refuses to spawn!
    const forgedPlan = {
      ...plan,
      enclave: false,
      items: [
        {
          id: 'duckdb',
          category: 'analytics',
          installed: false,
          action: 'install',
          manager: 'brew',
          binary: '/opt/homebrew/bin/brew',
          args: ['install', 'duckdb'],
          command: 'brew install duckdb',
        },
      ],
    };
    let spawnCalled = false;
    const execRes = installTools.executeInstallPlan(forgedPlan, {
      enclave: true,
      dryRun: false,
      spawnFn: () => {
        spawnCalled = true;
        return { status: 0 };
      },
    });
    assert.equal(spawnCalled, false, 'enclave mode must NEVER invoke spawnFn');
    assert.equal(execRes.enclave, true);
    assert.equal(execRes.summary.enclaveBlocked, 1);
    assert.equal(execRes.results[0].status, 'enclave-blocked');
    assert.equal(execRes.results[0].ok, false);

    // CLI --enclave --dry-run --json exits 0 with enclave: true and <= 8192 bytes
    const dryRes = spawnSync(
      process.execPath,
      [INSTALL_TOOLS_PATH, '--enclave', '--dry-run', '--json', '--redact-home'],
      { encoding: 'utf8' }
    );
    assert.equal(dryRes.status, 0);
    assert.ok(Buffer.byteLength(dryRes.stdout, 'utf8') <= 8192);
    const dryJson = JSON.parse(dryRes.stdout);
    assert.equal(dryJson.enclave, true);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('4. lstatSync fail-closed symlink refusal on CHROME_BIN, Playwright cache, render_exports.mjs, and Windows .ps1 shims', () => {
  const tmpDir = makeTempDir('pacemaker-symlink-');
  try {
    // 4a. assertRegularNonSymlinkFile refuses symlinks and directories
    const realFile = writeFakeExecutable(tmpDir, 'real-chrome');
    const symChrome = path.join(tmpDir, 'sym-chrome');
    fs.symlinkSync(realFile, symChrome);

    assert.ok(installTools.assertRegularNonSymlinkFile(realFile, 'real-chrome').isFile());
    assert.equal(installTools.assertRegularNonSymlinkFile(path.join(tmpDir, 'missing'), 'missing'), null);
    assert.throws(
      () => installTools.assertRegularNonSymlinkFile(symChrome, 'sym-chrome'),
      /Refused symlink/i
    );
    assert.throws(
      () => installTools.assertRegularNonSymlinkFile(tmpDir, 'dir'),
      /non-regular file/i
    );

    // 4b. Symlinked CHROME_BIN fails closed in detectChromiumBinary
    assert.throws(
      () => installTools.detectChromiumBinary({ CHROME_BIN: symChrome, PATH: '' }, { includeDefaultDirs: false }),
      /Refused symlink/i
    );

    // 4c. Symlinked PLAYWRIGHT_BROWSERS_PATH cache dir and symlinked cache binary are refused
    const realCache = path.join(tmpDir, 'real-pw-cache');
    const binRel = process.platform === 'darwin'
      ? 'chromium_headless_shell-1200/chrome-headless-shell-mac-arm64/chrome-headless-shell'
      : 'chromium_headless_shell-1200/chrome-headless-shell-linux64/chrome-headless-shell';
    const targetBin = path.join(realCache, binRel);
    writeFakeExecutable(path.dirname(targetBin), path.basename(targetBin));

    // Direct non-symlink cache works
    const foundClean = installTools.findPlaywrightBinaries(
      { PLAYWRIGHT_BROWSERS_PATH: realCache, HOME: tmpDir },
      { platform: process.platform === 'darwin' ? 'darwin' : 'linux', includeDefaultDirs: false }
    );
    assert.equal(foundClean.length, 1);

    // Symlinked cache root is refused
    const symCache = path.join(tmpDir, 'sym-pw-cache');
    fs.symlinkSync(realCache, symCache);
    const foundSymRoot = installTools.findPlaywrightBinaries(
      { PLAYWRIGHT_BROWSERS_PATH: symCache, HOME: tmpDir },
      { platform: process.platform === 'darwin' ? 'darwin' : 'linux', includeDefaultDirs: false }
    );
    assert.equal(foundSymRoot.length, 0, 'Symlinked PLAYWRIGHT_BROWSERS_PATH must be refused');

    // Symlinked binary inside non-symlink cache is refused
    const symBinCache = path.join(tmpDir, 'sym-bin-cache');
    const symBinPath = path.join(symBinCache, binRel);
    fs.mkdirSync(path.dirname(symBinPath), { recursive: true });
    fs.symlinkSync(realFile, symBinPath);
    const foundSymBin = installTools.findPlaywrightBinaries(
      { PLAYWRIGHT_BROWSERS_PATH: symBinCache, HOME: tmpDir },
      { platform: process.platform === 'darwin' ? 'darwin' : 'linux', includeDefaultDirs: false }
    );
    assert.equal(foundSymBin.length, 0, 'Symlinked Playwright binary must be refused');

    // 4d. Symlinked engine/render_exports.mjs fails closed in verifyChromiumLaunchFlags
    const fakeRepo = path.join(tmpDir, 'fake-repo');
    fs.mkdirSync(path.join(fakeRepo, 'engine'), { recursive: true });
    const realRender = path.join(tmpDir, 'outside-render.mjs');
    fs.writeFileSync(realRender, 'export function buildBrowserArgs() { return ["--use-mock-keychain", "--password-store=basic"]; }\n');
    fs.symlinkSync(realRender, path.join(fakeRepo, 'engine', 'render_exports.mjs'));
    const flagCheck = installTools.verifyChromiumLaunchFlags({ repoRoot: fakeRepo });
    assert.equal(flagCheck.renderExportsChecked, false);
    assert.equal(flagCheck.renderExportsHasFlags, false);
    assert.match(String(flagCheck.note || ''), /Refused symlink/i);

    // 4e. Symlinked Windows .ps1 sibling shim is refused
    const winDir = path.join(tmpDir, 'win-shims');
    fs.mkdirSync(winDir, { recursive: true });
    const cmdFile = path.join(winDir, 'npx.cmd');
    const evilPs1 = path.join(tmpDir, 'evil.ps1');
    fs.writeFileSync(cmdFile, '@echo off\n');
    fs.writeFileSync(evilPs1, 'Write-Host evil\n');
    fs.symlinkSync(evilPs1, path.join(winDir, 'npx.ps1'));
    const inv = installTools.resolveWindowsSafeInvocation(cmdFile, ['playwright', 'install'], {}, {
      platform: 'win32',
      includeDefaultDirs: false,
    });
    assert.equal(inv.binary, cmdFile, 'Symlinked sibling .ps1 shim must be refused');
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('5. Chromium keychain flags, zero-byte standby hooks/tooling.js, crew-persona.json tooling metadata & package.json wiring', () => {
  // Chromium flags in helper + real engine/render_exports.mjs
  const launchArgs = installTools.buildChromiumLaunchArgs();
  assert.ok(launchArgs.includes('--use-mock-keychain'));
  assert.ok(launchArgs.includes('--password-store=basic'));
  const realCheck = installTools.verifyChromiumLaunchFlags({ repoRoot: ROOT });
  assert.equal(realCheck.ok, true);
  assert.equal(realCheck.renderExportsChecked, true);
  assert.equal(realCheck.renderExportsHasFlags, true);

  // hooks/tooling.js zero-byte standby on ordinary prompt
  const standby = spawnSync(process.execPath, [TOOLING_HOOK_PATH], {
    input: JSON.stringify({ prompt: 'Please refactor the parser module' }),
    encoding: 'utf8',
  });
  assert.equal(standby.status, 0);
  assert.equal(Buffer.byteLength(standby.stdout, 'utf8'), 0, 'Standby prompt must emit strictly 0 bytes');

  // hooks/tooling.js explicit --check --json
  const probe = spawnSync(process.execPath, [TOOLING_HOOK_PATH, '--check', '--json'], { encoding: 'utf8' });
  assert.equal(probe.status, 0);
  assert.ok(Buffer.byteLength(probe.stdout, 'utf8') <= 8192);
  const probeJson = JSON.parse(probe.stdout);
  assert.equal(probeJson.dryRun, true);
  assert.equal(probeJson.summary.total, 6);

  // hooks/tooling.js explicit /pacemaker tools prompt
  assert.equal(toolingHook.isToolingProbePrompt('/pacemaker tools'), true);
  assert.equal(toolingHook.isToolingProbePrompt('/pacemaker-tools'), true);
  assert.equal(toolingHook.isToolingProbePrompt('just a normal question'), false);

  // crew-persona.json tooling metadata: strictly relative, repo-contained paths
  const persona = JSON.parse(fs.readFileSync(PERSONA_PATH, 'utf8'));
  assert.ok(persona.tooling && typeof persona.tooling === 'object', 'crew-persona.json must define tooling metadata');
  assert.equal(persona.tooling.schemaVersion, 1);
  assert.equal(persona.tooling.autoInstall, false);
  assert.equal(persona.tooling.enclaveSupported, true);
  assert.equal(persona.tooling.maxSummaryBytes, 8192);
  for (const relPath of [persona.tooling.installer, persona.tooling.probeHook]) {
    assert.equal(typeof relPath, 'string');
    assert.ok(!path.isAbsolute(relPath), `tooling path must be relative: ${relPath}`);
    assert.ok(!relPath.includes('..'), `tooling path must not traverse upward: ${relPath}`);
    assert.ok(fs.existsSync(path.join(ROOT, relPath)), `tooling target must exist: ${relPath}`);
  }
  const toolIds = persona.tooling.tools.map((t) => t.id).sort();
  assert.deepEqual(toolIds, ['chromium', 'duckdb', 'ffmpeg', 'gh', 'python3', 'uv']);
  const chrEntry = persona.tooling.tools.find((t) => t.id === 'chromium');
  assert.deepEqual(chrEntry.requiredFlags, ['--use-mock-keychain', '--password-store=basic']);

  // package.json wiring
  const pkg = JSON.parse(fs.readFileSync(PACKAGE_PATH, 'utf8'));
  assert.equal(pkg.bin['pacemaker-install-tools'], './scripts/install-tools.js');
  assert.equal(pkg.scripts['check:tools'], 'node scripts/install-tools.js --check');
  assert.equal(pkg.scripts['install:tools'], 'node scripts/install-tools.js');
});
