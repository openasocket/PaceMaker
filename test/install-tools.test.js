'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const zlib = require('node:zlib');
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
    assert.equal(darwinPlan.totalSelected, 7);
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
    assert.equal(parsed.summary.total, 7);

    // Alias playwright -> chromium & category filtering
    assert.deepEqual(installTools.selectTargetTools({ tools: ['playwright'] }), ['chromium']);
    assert.deepEqual(installTools.selectTargetTools({ categories: ['analytics'] }), ['duckdb']);
    assert.deepEqual(installTools.selectTargetTools({ categories: ['graph'] }), ['crew-graph']);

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
  assert.equal(probeJson.summary.total, 7);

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
  assert.deepEqual(toolIds, ['chromium', 'crew-graph', 'duckdb', 'ffmpeg', 'gh', 'python3', 'uv']);
  const chrEntry = persona.tooling.tools.find((t) => t.id === 'chromium');
  assert.deepEqual(chrEntry.requiredFlags, ['--use-mock-keychain', '--password-store=basic']);
  const cgEntry = persona.tooling.tools.find((t) => t.id === 'crew-graph');
  assert.equal(cgEntry.category, 'graph');
  assert.equal(cgEntry.owner, 'pacemaker');
  assert.equal(cgEntry.respectOwner, true);
  assert.equal(cgEntry.repo, 'https://github.com/openasocket/crew-graph');

  // package.json wiring
  const pkg = JSON.parse(fs.readFileSync(PACKAGE_PATH, 'utf8'));
  assert.equal(pkg.bin['pacemaker-install-tools'], './scripts/install-tools.js');
  assert.equal(pkg.scripts['check:tools'], 'node scripts/install-tools.js --check');
  assert.equal(pkg.scripts['install:tools'], 'node scripts/install-tools.js');
});

function buildMinimalTarGz(fileName, contentBuf) {
  const header = Buffer.alloc(512, 0);
  header.write(fileName, 0, Math.min(fileName.length, 100), 'utf8');
  header.write('0000755\0', 100, 8, 'ascii');
  header.write('0000000\0', 108, 8, 'ascii');
  header.write('0000000\0', 116, 8, 'ascii');
  header.write(`${contentBuf.length.toString(8).padStart(11, '0')}\0`, 124, 12, 'ascii');
  header.write('00000000000\0', 136, 12, 'ascii');
  header.fill(0x20, 148, 156);
  header[156] = 0x30; // regular file
  header.write('ustar\0', 257, 6, 'ascii');
  header.write('00', 263, 2, 'ascii');
  let chksum = 0;
  for (let i = 0; i < 512; i += 1) chksum += header[i];
  header.write(`${chksum.toString(8).padStart(6, '0')}\0 `, 148, 8, 'ascii');
  const padLen = (512 - (contentBuf.length % 512)) % 512;
  const tar = Buffer.concat([header, contentBuf, Buffer.alloc(padLen, 0), Buffer.alloc(1024, 0)]);
  return zlib.gzipSync(tar);
}

test('6. Option A crew-graph solo mode (SHA-256-verified prebuilt release + cargo fallback + --owner pacemaker) and CrewFlashMob ownership deferral', () => {
  const installerSrc = fs.readFileSync(INSTALL_TOOLS_PATH, 'utf8');
  const personaSrc = fs.readFileSync(PERSONA_PATH, 'utf8');
  assert.ok(!/openasocket\/rustygraphify/i.test(installerSrc), 'install-tools.js must not reference private rustygraphify');
  assert.ok(!/openasocket\/rustygraphify/i.test(personaSrc), 'crew-persona.json must not reference private rustygraphify');

  const tmpDir = makeTempDir('pacemaker-crew-graph-');
  try {
    const fakeHome = path.join(tmpDir, 'home');
    const crewCfg = path.join(fakeHome, '.config', 'crew');
    const installDir = path.join(fakeHome, '.local', 'bin');
    fs.mkdirSync(fakeHome, { recursive: true });
    const soloEnv = { PATH: '', HOME: fakeHome, CREW_CONFIG_DIR: crewCfg };

    const fakeCargoBin = path.join(fakeHome, '.cargo', 'bin', 'cargo');

    // 6a. Solo mode: release asset URLs & github-release preferred over cargo fallback
    const darAsset = installTools.resolveCrewGraphReleaseAsset('darwin', 'arm64');
    assert.equal(darAsset.assetName, 'crew-graph-aarch64-apple-darwin.tar.gz');
    assert.equal(darAsset.downloadUrl, 'https://github.com/openasocket/crew-graph/releases/latest/download/crew-graph-aarch64-apple-darwin.tar.gz');
    const winAsset = installTools.resolveCrewGraphReleaseAsset('win32', 'x64');
    assert.equal(winAsset.assetName, 'crew-graph-x86_64-pc-windows-msvc.zip');
    assert.equal(winAsset.binaryName, 'crew-graph.exe');

    const soloReleasePlan = installTools.buildInstallPlan({
      platform: 'darwin',
      arch: 'arm64',
      env: soloEnv,
      managers: { curl: '/usr/bin/curl', cargo: fakeCargoBin },
      tools: ['crew-graph'],
      includeDefaultDirs: false,
    });
    assert.equal(soloReleasePlan.graphOwner.ownedByFlashmob, false);
    assert.equal(soloReleasePlan.graphOwner.owner, 'pacemaker');
    assert.equal(soloReleasePlan.items[0].manager, 'github-release');
    assert.equal(soloReleasePlan.items[0].action, 'install');

    // Mocked SHA-256-verified prebuilt release install
    const fakeBinPayload = Buffer.from('#!/bin/sh\necho crew-graph-ok\n', 'utf8');
    const archiveBuf = buildMinimalTarGz('crew-graph', fakeBinPayload);
    const archiveSha = crypto.createHash('sha256').update(archiveBuf).digest('hex');
    const sumsText = `${archiveSha}  ${darAsset.assetName}\n`;
    const execReport = installTools.executeInstallPlan(soloReleasePlan, {
      dryRun: false,
      env: soloEnv,
      installDir,
      spawnFn: (bin, args) => {
        assert.equal(bin, '/usr/bin/curl');
        const url = args[args.length - 1];
        if (url.endsWith('SHA256SUMS.txt')) return { status: 0, stdout: sumsText, stderr: '' };
        return { status: 0, stdout: archiveBuf, stderr: Buffer.alloc(0) };
      },
    });
    assert.equal(execReport.summary.installed, 1);
    assert.equal(execReport.results[0].sha256, archiveSha);
    assert.equal(fs.readFileSync(path.join(installDir, 'crew-graph'), 'utf8'), fakeBinPayload.toString('utf8'));

    // Tampered SHA-256 must fail closed
    const badSums = `${'0'.repeat(64)}  ${darAsset.assetName}\n`;
    const badReport = installTools.executeInstallPlan(soloReleasePlan, {
      dryRun: false,
      env: soloEnv,
      installDir: path.join(tmpDir, 'bad-bin'),
      spawnFn: (_bin, args) => {
        const url = args[args.length - 1];
        if (url.endsWith('SHA256SUMS.txt')) return { status: 0, stdout: badSums, stderr: '' };
        return { status: 0, stdout: archiveBuf, stderr: Buffer.alloc(0) };
      },
    });
    assert.equal(badReport.summary.failed, 1);
    assert.match(String(badReport.results[0].error || ''), /SHA-256 verification failed/i);

    // Solo mode without curl falls back to public cargo install --git openasocket/crew-graph.git
    const cargoPlan = installTools.buildInstallPlan({
      platform: 'linux',
      arch: 'x64',
      env: soloEnv,
      managers: { cargo: fakeCargoBin },
      tools: ['crew-graph'],
      includeDefaultDirs: false,
      skipDetectInstalled: true,
    });
    assert.equal(cargoPlan.items[0].manager, 'cargo');
    assert.deepEqual(cargoPlan.items[0].args, [
      'install',
      '--git',
      'https://github.com/openasocket/crew-graph.git',
      '--locked',
      'crew-graph',
    ]);

    // Solo resolveGraphCommand passes --owner pacemaker --respect-owner
    const soloCmd = installTools.resolveGraphCommand({ env: soloEnv });
    assert.equal(soloCmd.mode, 'solo');
    assert.equal(soloCmd.owner, 'pacemaker');
    assert.deepEqual(soloCmd.args, ['build', '--json', '--owner', 'pacemaker', '--respect-owner']);

    // 6b. CrewFlashMob ownership takeover via $CREW_CONFIG_DIR/graph-owner.json
    fs.mkdirSync(crewCfg, { recursive: true });
    fs.writeFileSync(
      path.join(crewCfg, 'graph-owner.json'),
      JSON.stringify({ schemaVersion: 1, owner: 'crew-flashmob', storePath: '.crew/graph.json' }),
      'utf8'
    );
    const ownerInfo = installTools.readGraphOwner({ env: soloEnv });
    assert.equal(ownerInfo.exists, true);
    assert.equal(ownerInfo.owner, 'crew-flashmob');
    assert.equal(ownerInfo.ownedByFlashmob, true);

    // Default plan defers crew-graph to CrewFlashMob without fighting over installs
    const fmPlan = installTools.buildInstallPlan({
      platform: 'darwin',
      env: soloEnv,
      managers: { curl: '/usr/bin/curl', cargo: fakeCargoBin },
      includeDefaultDirs: false,
      skipDetectInstalled: true,
    });
    assert.equal(fmPlan.graphOwner.ownedByFlashmob, true);
    const cgItem = fmPlan.items.find((i) => i.id === 'crew-graph');
    assert.equal(cgItem.managedBy, 'crew-flashmob');
    assert.equal(cgItem.action, 'delegated-to-flashmob');
    let spawnHits = 0;
    const fmExec = installTools.executeInstallPlan(
      { ...fmPlan, items: [cgItem], totalSelected: 1 },
      { dryRun: false, env: soloEnv, spawnFn: () => { spawnHits += 1; return { status: 0 }; } }
    );
    assert.equal(spawnHits, 0, 'Delegated crew-graph must not spawn package managers');
    assert.equal(fmExec.results[0].status, 'delegated-to-flashmob');
    assert.equal(fmExec.results[0].ok, true);
    assert.equal(fmExec.summary.delegatedToFlashmob, 1);

    // resolveGraphCommand delegates to crew-flashmob graph refresh
    const fmCmd = installTools.resolveGraphCommand({ env: soloEnv });
    assert.equal(fmCmd.mode, 'delegate');
    assert.equal(fmCmd.owner, 'crew-flashmob');
    assert.equal(fmCmd.command, 'crew-flashmob graph refresh');

    // Repo-level .crew/graph.json with owner: crew-flashmob also delegates
    const repoWithFmGraph = path.join(tmpDir, 'fm-repo');
    fs.mkdirSync(path.join(repoWithFmGraph, '.crew'), { recursive: true });
    fs.writeFileSync(
      path.join(repoWithFmGraph, '.crew', 'graph.json'),
      JSON.stringify({ schema: 'crew.code-graph.v1', owner: 'crew-flashmob', nodes: [], edges: [] }),
      'utf8'
    );
    const repoCmd = installTools.resolveGraphCommand({
      env: { PATH: '', HOME: path.join(tmpDir, 'clean-home'), CREW_CONFIG_DIR: path.join(tmpDir, 'clean-cfg') },
      repoRoot: repoWithFmGraph,
    });
    assert.equal(repoCmd.mode, 'delegate');
    assert.equal(repoCmd.owner, 'crew-flashmob');

    // 6c. Symlinked graph-owner.json fails closed
    const symCfg = path.join(tmpDir, 'sym-cfg');
    fs.mkdirSync(symCfg, { recursive: true });
    const outsideOwner = path.join(tmpDir, 'outside-owner.json');
    fs.writeFileSync(outsideOwner, JSON.stringify({ owner: 'crew-flashmob' }), 'utf8');
    fs.symlinkSync(outsideOwner, path.join(symCfg, 'graph-owner.json'));
    assert.throws(
      () => installTools.readGraphOwner({ env: { HOME: tmpDir, CREW_CONFIG_DIR: symCfg } }),
      /Refused symlink/i
    );
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('7. Offline crew-graph MIN_CREW_GRAPH_VERSION (0.4.0) check, --upgrade, enclave hard-block, and missing-graph bootstrap resolution', () => {
  assert.equal(installTools.MIN_CREW_GRAPH_VERSION, '0.4.0');
  assert.equal(installTools.TOOL_CATALOG['crew-graph'].minVersion, '0.4.0');
  assert.equal(installTools.compareSemver('0.3.9', '0.4.0'), -1);
  assert.equal(installTools.compareSemver('0.4.0', '0.4.0'), 0);
  assert.equal(installTools.compareSemver('0.4.2', '0.4.0'), 1);

  const tmpDir = makeTempDir('pacemaker-cg-ver-');
  try {
    const fakeHome = path.join(tmpDir, 'home');
    const fakeBin = path.join(tmpDir, 'bin');
    const crewCfg = path.join(fakeHome, '.config', 'crew');
    const emptyRepo = path.join(tmpDir, 'empty-repo');
    fs.mkdirSync(fakeBin, { recursive: true });
    fs.mkdirSync(crewCfg, { recursive: true });
    fs.mkdirSync(emptyRepo, { recursive: true });

    const cgBin = path.join(fakeBin, 'crew-graph');
    fs.writeFileSync(cgBin, '#!/bin/sh\necho "crew-graph 0.3.2"\n', { mode: 0o755 });
    const soloEnv = { PATH: fakeBin, HOME: fakeHome, CREW_CONFIG_DIR: path.join(tmpDir, 'solo-cfg') };

    // 7a. Offline version probe detects outdated < 0.4.0 without network
    assert.equal(installTools.getCrewGraphVersion(cgBin, { env: soloEnv }), '0.3.2');
    const outdatedPlan = installTools.buildInstallPlan({
      platform: 'linux',
      arch: 'x64',
      env: soloEnv,
      managers: { cargo: '/usr/bin/cargo' },
      tools: ['crew-graph'],
      includeDefaultDirs: false,
    });
    const outdatedItem = outdatedPlan.items[0];
    assert.equal(outdatedItem.installed, true);
    assert.equal(outdatedItem.installedVersion, '0.3.2');
    assert.equal(outdatedItem.minVersion, '0.4.0');
    assert.equal(outdatedItem.outdated, true);
    assert.equal(outdatedPlan.outdatedCount, 1);
    assert.match(String(outdatedItem.note || ''), /crew-flashmob graph upgrade/);

    // 7b. --upgrade plans cargo --force and emits would-upgrade on dry-run
    const upgradePlan = installTools.buildInstallPlan({
      platform: 'linux',
      arch: 'x64',
      env: soloEnv,
      managers: { cargo: '/usr/bin/cargo' },
      tools: ['crew-graph'],
      upgrade: true,
      includeDefaultDirs: false,
    });
    assert.equal(upgradePlan.items[0].action, 'upgrade');
    assert.ok(upgradePlan.items[0].args.includes('--force'), 'cargo upgrade must pass --force');
    const dryUpgrade = installTools.executeInstallPlan(upgradePlan, { dryRun: true, env: soloEnv });
    assert.equal(dryUpgrade.results[0].status, 'would-upgrade');
    assert.equal(dryUpgrade.summary.wouldUpgrade, 1);

    // 7c. --enclave (and CREW_ENCLAVE=1) hard-blocks --upgrade with 0 subprocesses
    let spawned = 0;
    const enclaveUpgradePlan = installTools.buildInstallPlan({
      platform: 'linux',
      arch: 'x64',
      env: { ...soloEnv, CREW_ENCLAVE: '1' },
      managers: { curl: '/usr/bin/curl', cargo: '/usr/bin/cargo' },
      tools: ['crew-graph'],
      upgrade: true,
      includeDefaultDirs: false,
    });
    assert.equal(enclaveUpgradePlan.enclave, true);
    assert.equal(enclaveUpgradePlan.items[0].action, 'enclave-blocked');
    const enclaveExec = installTools.executeInstallPlan(enclaveUpgradePlan, {
      dryRun: false,
      env: { ...soloEnv, CREW_ENCLAVE: '1' },
      spawnFn: () => {
        spawned += 1;
        return { status: 0 };
      },
    });
    assert.equal(spawned, 0, 'enclave upgrade must spawn 0 subprocesses');
    assert.equal(enclaveExec.results[0].status, 'enclave-blocked');
    assert.equal(enclaveExec.results[0].ok, false);

    // 7d. CrewFlashMob ownership: outdated hint uses `crew-flashmob graph upgrade`
    // and missing .crew/graph.json resolves to `crew-flashmob graph build` (not refresh)
    fs.writeFileSync(
      path.join(crewCfg, 'graph-owner.json'),
      JSON.stringify({ schemaVersion: 1, owner: 'crew-flashmob', storePath: '.crew/graph.json' }),
      'utf8'
    );
    const fmEnv = { PATH: fakeBin, HOME: fakeHome, CREW_CONFIG_DIR: crewCfg };
    const fmOutdatedPlan = installTools.buildInstallPlan({
      platform: 'darwin',
      env: fmEnv,
      managers: { curl: '/usr/bin/curl' },
      repoRoot: emptyRepo,
      includeDefaultDirs: false,
    });
    const fmCg = fmOutdatedPlan.items.find((i) => i.id === 'crew-graph');
    assert.equal(fmCg.outdated, true);
    assert.equal(fmCg.upgradeHint, 'crew-flashmob graph upgrade');
    assert.equal(fmOutdatedPlan.graphOwner.delegateCommand, 'crew-flashmob graph build');

    const bootstrapCmd = installTools.resolveGraphCommand({ env: fmEnv, repoRoot: emptyRepo });
    assert.equal(bootstrapCmd.mode, 'delegate');
    assert.equal(bootstrapCmd.command, 'crew-flashmob graph build');

    // 7e. Up-to-date 0.4.0 binary reports outdated=false
    const okPlan = installTools.buildInstallPlan({
      platform: 'linux',
      arch: 'x64',
      env: soloEnv,
      managers: { cargo: '/usr/bin/cargo' },
      tools: ['crew-graph'],
      includeDefaultDirs: false,
      versionSpawnFn: () => ({ status: 0, stdout: 'crew-graph 0.4.0\n', stderr: '' }),
    });
    assert.equal(okPlan.items[0].installedVersion, '0.4.0');
    assert.equal(okPlan.items[0].outdated, false);
    assert.equal(okPlan.outdatedCount, 0);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
