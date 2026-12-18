'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const zlib = require('node:zlib');
const { execFileSync } = require('node:child_process');
const { pathToFileURL } = require('node:url');

const ROOT = path.resolve(__dirname, '..');
const EXPECTED_VERSION = '0.5.5';

const EXCLUDED_DIRS = new Set([
  '.git',
  'node_modules',
  '__pycache__',
  '.maestro',
  '.agents',
  '.ai-audit',
  '.claude',
  '.crew',
  '.grok',
  '.vitest',
  '.propellerhead-graph',
  'rustygraphify-out',
  'out',
]);
const EXCLUDED_FILES = new Set([
  '.git',
  'CLAUDE.md',
  '.DS_Store',
]);

function walkFiles(dir, results = []) {
  for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
    if (ent.isDirectory()) {
      if (EXCLUDED_DIRS.has(ent.name)) continue;
      walkFiles(path.join(dir, ent.name), results);
    } else if (ent.isFile()) {
      if (EXCLUDED_FILES.has(ent.name)) continue;
      results.push(path.join(dir, ent.name));
    }
  }
  return results;
}

function commitFile(repoDir, fileRel, content, msg, dateIso, name = 'Jordan Dev', email = 'jordan@example.com') {
  const target = path.join(repoDir, fileRel);
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(target, content, 'utf8');
  const env = {
    ...process.env,
    GIT_AUTHOR_NAME: name,
    GIT_AUTHOR_EMAIL: email,
    GIT_COMMITTER_NAME: name,
    GIT_COMMITTER_EMAIL: email,
    GIT_AUTHOR_DATE: dateIso,
    GIT_COMMITTER_DATE: dateIso,
  };
  execFileSync('git', ['-C', repoDir, 'add', fileRel], { env, stdio: 'pipe' });
  execFileSync(
    'git',
    ['-c', 'commit.gpgsign=false', '-c', 'tag.gpgSign=false', '-C', repoDir, 'commit', '-m', msg],
    { env, stdio: 'pipe' }
  );
}

test('all 11 manifests and scripts/install-all.js are version-aligned (0.5.5); crew-persona.json validates v0.5.x schema', () => {
  const versionedManifests = [
    'package.json',
    'crew-persona.json',
    'plugin.json',
    'gemini-extension.json',
    '.claude-plugin/plugin.json',
    '.codex-plugin/plugin.json',
    '.cursor-plugin/plugin.json',
    '.github/plugin/plugin.json',
  ];

  for (const rel of versionedManifests) {
    const full = path.join(ROOT, rel);
    assert.ok(fs.existsSync(full), `Missing manifest: ${rel}`);
    const parsed = JSON.parse(fs.readFileSync(full, 'utf8'));
    assert.equal(parsed.version, EXPECTED_VERSION, `Version mismatch in ${rel}`);
  }

  for (const rel of ['.claude-plugin/marketplace.json', '.cursor-plugin/marketplace.json', '.grok-plugin/marketplace.json']) {
    const full = path.join(ROOT, rel);
    assert.ok(fs.existsSync(full), `Missing marketplace manifest: ${rel}`);
    const parsed = JSON.parse(fs.readFileSync(full, 'utf8'));
    assert.equal(parsed.name, 'pacemaker');
    assert.ok(Array.isArray(parsed.plugins) && parsed.plugins.length >= 1);
    const mpVer = parsed.metadata?.version || parsed.plugins[0]?.version;
    assert.equal(mpVer, EXPECTED_VERSION, `Marketplace version mismatch in ${rel}`);
  }

  const installAllSrc = fs.readFileSync(path.join(ROOT, 'scripts', 'install-all.js'), 'utf8');
  assert.ok(
    installAllSrc.includes(`return '${EXPECTED_VERSION}';`),
    `scripts/install-all.js fallback version must be ${EXPECTED_VERSION}`
  );

  const persona = JSON.parse(fs.readFileSync(path.join(ROOT, 'crew-persona.json'), 'utf8'));
  assert.equal(persona.id, 'pacemaker');
  assert.equal(persona.handle, 'PaceMaker');
  assert.equal(persona.squad, 'delivery');
  assert.equal(persona.kind, 'universal');
  assert.equal(persona.storeFile, '.pacemaker.json');
  assert.equal(persona.wireEnvelope, '[PACEMAKER-AUDIT]');
  assert.equal(persona.pulseEnvelope, '[PACEMAKER-PULSE]');
  assert.deepEqual(persona.outputStyles, ['social', 'corporate', 'personal']);
  assert.deepEqual(persona.windowPresets, ['all-time', 'annual', 'quarterly', 'monthly', 'sprint', 'custom']);
  assert.ok(persona.gates.includes('Reproducible-Receipt'));
  assert.ok(persona.gates.includes('Privacy-Closed'));
  assert.ok(persona.gates.includes('Quality-Guarded'));
  assert.deepEqual(
    persona.alterEgos.map((a) => a.name),
    ['Cadence Carl', 'Cadence Clara']
  );
  assert.equal(persona.skills.length, 6);
  assert.ok(persona.skills.includes('pacemaker-pulse'));
  assert.equal(persona.compatibleHarnesses.length, 10);
  assert.ok(persona.compatibleHarnesses.includes('cursor-cli'), 'cursor-cli must be in compatibleHarnesses');
  for (const peer of ['headhoncho', 'hipster', 'neckbeard', 'measureup', 'propellerhead', 'edgelord']) {
    assert.ok(persona.collaborators.includes(peer), `${peer} must be in collaborators`);
  }
  assert.deepEqual(persona.installerTargets, {
    schemaVersion: 1,
    flag: '--harness',
    format: 'csv',
    harnesses: ['claude', 'codex', 'copilot', 'grok', 'antigravity', 'gemini', 'pi', 'opencode', 'cursor'],
  });

  const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8'));
  const installerMod = require(path.join(ROOT, 'scripts', 'install-all.js'));
  assert.equal(installerMod.REPO_SLUG, 'openasocket/PaceMaker');
  assert.equal(pkg.repository, installerMod.REPO_URL, 'package.json repository must match installer REPO_URL');
  assert.ok(
    Array.isArray(pkg.files) &&
      pkg.files.length > 0 &&
      pkg.files.every((entry) => typeof entry === 'string' && entry.trim().length > 0),
    'package.json must declare a non-empty string array "files" field'
  );
});

test('all 6 skills (SKILL.md + agents/openai.yaml) and 2 agent cards exist', () => {
  const skills = [
    'pacemaker',
    'pacemaker-audit',
    'pacemaker-inflection',
    'pacemaker-report',
    'pacemaker-executive',
    'pacemaker-pulse',
  ];
  for (const sk of skills) {
    const md = path.join(ROOT, 'skills', sk, 'SKILL.md');
    const yaml = path.join(ROOT, 'skills', sk, 'agents', 'openai.yaml');
    assert.ok(fs.existsSync(md), `Missing ${md}`);
    assert.ok(fs.existsSync(yaml), `Missing ${yaml}`);
    const mdText = fs.readFileSync(md, 'utf8');
    const fmMatch = mdText.match(/^---\r?\n([\s\S]*?)\r?\n---/);
    assert.ok(fmMatch, `Missing YAML frontmatter in ${md}`);
    assert.match(fmMatch[1], new RegExp(`^name:\\s*${sk}\\s*$`, 'm'));
    assert.match(fmMatch[1], /^disable-model-invocation:\s*true\s*$/m, `${sk}/SKILL.md must set disable-model-invocation: true`);
    const descMatch = fmMatch[1].match(/^description:\s*(.+)$/m);
    assert.ok(descMatch, `${sk}/SKILL.md missing single-line description`);
    let descVal = descMatch[1].trim();
    assert.ok(!['>', '|', '>-', '|-'].includes(descVal), `${sk}/SKILL.md description must be single-line`);
    if ((descVal.startsWith('"') && descVal.endsWith('"')) || (descVal.startsWith("'") && descVal.endsWith("'"))) {
      descVal = descVal.slice(1, -1);
    }
    assert.ok(
      Buffer.byteLength(descVal, 'utf8') <= 140,
      `${sk}/SKILL.md description is ${Buffer.byteLength(descVal, 'utf8')}B (cap is 140B)`
    );
    assert.match(fs.readFileSync(yaml, 'utf8'), /allow_implicit_invocation:\s*false/);
  }

  // Verify Mandatory Armored Intake is present in master & audit & pulse skills
  for (const sk of ['pacemaker', 'pacemaker-audit', 'pacemaker-pulse']) {
    const mdText = fs.readFileSync(path.join(ROOT, 'skills', sk, 'SKILL.md'), 'utf8');
    assert.match(mdText, /Step 0/i, `${sk}/SKILL.md must define Step 0 Mandatory Armored Intake`);
  }

  for (const agentFile of ['agents/pacemaker.md', 'agents/pacemaker-auditor.md']) {
    const full = path.join(ROOT, agentFile);
    assert.ok(fs.existsSync(full), `Missing ${agentFile}`);
    assert.match(fs.readFileSync(full, 'utf8'), /^---\nname:/);
  }

  // Verify /pacemaker-pulse command router
  const { parseCommand } = require(path.join(ROOT, 'hooks', 'prompt.js'));
  assert.deepEqual(parseCommand('/pacemaker-pulse ./repo'), { action: 'skill', skill: 'pacemaker-pulse', args: './repo' });
  assert.deepEqual(parseCommand('/pacemaker pulse ./repo'), { action: 'skill', skill: 'pacemaker-pulse', args: './repo' });
});

test('node --check passes on every .js and .mjs file in PaceMaker', () => {
  const jsFiles = walkFiles(ROOT).filter((f) => f.endsWith('.js') || f.endsWith('.mjs'));
  assert.ok(jsFiles.length >= 12, `Expected >= 12 JS/MJS files, found ${jsFiles.length}`);
  for (const f of jsFiles) {
    execFileSync(process.execPath, ['--check', f], { stdio: 'pipe' });
  }
});

test('install-all.js --dry-run and live sync cover all 10 harnesses including cursor-cli and antigravity 1x skills mode', () => {
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), 'pacemaker-home-'));
  try {
    const fakeBin = path.join(tmpHome, 'bin');
    const cursorCliCfg = path.join(tmpHome, '.cursor-cli-custom');
    fs.mkdirSync(fakeBin, { recursive: true });

    // Create mock binaries for all 10 harnesses including cursor-agent (cursor-cli)
    for (const binName of ['claude', 'codex', 'grok', 'agy', 'gemini', 'copilot', 'pi', 'opencode', 'cursor', 'cursor-agent']) {
      const bp = path.join(fakeBin, binName);
      fs.writeFileSync(bp, '#!/bin/sh\nexit 0\n', { mode: 0o755 });
    }

    const isoEnv = {
      PATH: fakeBin,
      HOME: tmpHome,
      USERPROFILE: tmpHome,
      CURSOR_CLI_CONFIG_DIR: cursorCliCfg,
      CREW_CONFIG_DIR: path.join(tmpHome, '.config', 'crew'),
    };

    // 1. Dry-run across all 10 harnesses
    const dryStdout = execFileSync(
      process.execPath,
      [path.join(ROOT, 'scripts', 'install-all.js'), '--dry-run', '--json'],
      { env: isoEnv, encoding: 'utf8' }
    );
    const dryReport = JSON.parse(dryStdout);
    assert.equal(dryReport.version, EXPECTED_VERSION, 'install-all.js --dry-run must report 0.5.5');
    assert.equal(dryReport.results.length, 10, 'Expected all 10 harnesses in report');
    assert.equal(dryReport.antigravityMode, 'skills', 'Antigravity should default to 1x skills mode');
    const cliEntry = dryReport.results.find((r) => r.id === 'cursor-cli');
    assert.ok(cliEntry, 'cursor-cli entry missing');
    assert.equal(cliEntry.harness, 'Cursor CLI (cursor-cli)');
    assert.equal(cliEntry.detected, true);
    assert.equal(cliEntry.configDir, cursorCliCfg);

    // 2. Live sync with --only=cursor-cli,antigravity
    const syncStdout = execFileSync(
      process.execPath,
      [path.join(ROOT, 'scripts', 'install-all.js'), '--only=cursor-cli,antigravity', '--no-pull', '--json'],
      { env: isoEnv, encoding: 'utf8' }
    );
    const syncReport = JSON.parse(syncStdout);
    assert.equal(syncReport.results.length, 2);

    // Verify cursor-cli synced skills/ (including pacemaker-pulse), agents/, rules/, hooks.json
    assert.ok(fs.existsSync(path.join(cursorCliCfg, 'skills', 'pacemaker', 'SKILL.md')));
    assert.ok(fs.existsSync(path.join(cursorCliCfg, 'skills', 'pacemaker-pulse', 'SKILL.md')));
    assert.ok(fs.existsSync(path.join(cursorCliCfg, 'agents', 'pacemaker.md')));
    assert.ok(fs.existsSync(path.join(cursorCliCfg, 'rules', 'pacemaker.mdc')));
    const hooksJson = JSON.parse(fs.readFileSync(path.join(cursorCliCfg, 'hooks.json'), 'utf8'));
    assert.equal(hooksJson.version, 1);
    assert.ok(Array.isArray(hooksJson.hooks.sessionStart));

    // Verify Antigravity 1x skills mode stowed agents -> agents.disabled
    const agyDir = path.join(tmpHome, '.gemini', 'config', 'plugins', 'pacemaker');
    assert.ok(fs.existsSync(path.join(agyDir, 'agents.disabled', 'pacemaker.md')));
    assert.ok(!fs.existsSync(path.join(agyDir, 'agents')));
    assert.ok(fs.existsSync(path.join(tmpHome, '.gemini', 'GEMINI.md')));

    // 3. Crew Setup Wizard selective --harness targeting (--harness csv, --harness=..., repeated --harness, and invalid rejection)
    const { parseCliArgs } = require(path.join(ROOT, 'scripts', 'install-all.js'));
    const harnessStdout = execFileSync(
      process.execPath,
      [path.join(ROOT, 'scripts', 'install-all.js'), '--dry-run', '--json', '--harness', 'claude,antigravity'],
      { env: isoEnv, encoding: 'utf8' }
    );
    const harnessReport = JSON.parse(harnessStdout);
    assert.deepEqual(
      harnessReport.results.map((r) => r.id),
      ['claude', 'antigravity'],
      '--harness claude,antigravity must filter to only those harnesses'
    );

    const repeatedParsed = parseCliArgs(['--harness', 'claude', '--harness=cursor', '--harnesses', 'codex,opencode']);
    assert.deepEqual([...repeatedParsed.only], ['claude', 'cursor', 'codex', 'opencode']);
    assert.deepEqual(repeatedParsed.harnesses, ['claude', 'cursor', 'codex', 'opencode']);

    assert.throws(() => parseCliArgs(['--harness']), /Invalid --harness/);
    assert.throws(() => parseCliArgs(['--harness=']), /Invalid --harness/);
    assert.throws(() => parseCliArgs(['--harness', 'claude,,codex']), /empty harness entry/);
    assert.throws(() => parseCliArgs(['--harness', 'unknown-tool']), /Unknown harness in --harness/);
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test('installer security hardening: recursive symlink rejection, multiline TOML fail-closed merge, atomic wx writes, fresh Claude/Codex/Grok configs, and Windows quoting', () => {
  const installer = require(path.join(ROOT, 'scripts', 'install-all.js'));
  const agyMod = require(path.join(ROOT, 'scripts', 'antigravity-mode.js'));
  const cursorMod = require(path.join(ROOT, 'scripts', 'cursor-sync.js'));
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pacemaker-sec-'));

  try {
    // 1. Recursive destination symlink rejection in copyTreeFiltered, antigravity-mode, and cursor-sync
    const outsideSentinel = path.join(tmpDir, 'outside-secret.txt');
    fs.writeFileSync(outsideSentinel, 'DO_NOT_OVERWRITE', 'utf8');

    const destTree = path.join(tmpDir, 'dest-tree');
    fs.mkdirSync(path.join(destTree, 'skills', 'pacemaker'), { recursive: true });
    fs.symlinkSync(outsideSentinel, path.join(destTree, 'skills', 'pacemaker', 'SKILL.md'));

    assert.throws(
      () => installer.copyTreeFiltered(ROOT, destTree, 'test sync tree', tmpDir),
      /Refused nested symlink/
    );
    assert.equal(fs.readFileSync(outsideSentinel, 'utf8'), 'DO_NOT_OVERWRITE');

    const agyPluginDir = path.join(tmpDir, 'agy-plugin');
    fs.mkdirSync(path.join(agyPluginDir, 'agents'), { recursive: true });
    fs.mkdirSync(path.join(agyPluginDir, 'agents.disabled'), { recursive: true });
    fs.writeFileSync(path.join(agyPluginDir, 'agents', 'pacemaker.md'), '# agent\n', 'utf8');
    fs.symlinkSync(outsideSentinel, path.join(agyPluginDir, 'agents.disabled', 'pacemaker.md'));
    assert.throws(
      () => agyMod.applyAntigravityPluginMode(agyPluginDir, 'skills', tmpDir),
      /Refused nested symlink/
    );
    assert.equal(fs.readFileSync(outsideSentinel, 'utf8'), 'DO_NOT_OVERWRITE');

    const cursorHome = path.join(tmpDir, 'cursor-home');
    const cursorRoot = path.join(cursorHome, '.cursor');
    fs.mkdirSync(path.join(cursorRoot, 'skills', 'pacemaker'), { recursive: true });
    fs.symlinkSync(outsideSentinel, path.join(cursorRoot, 'skills', 'pacemaker', 'SKILL.md'));
    assert.throws(
      () =>
        cursorMod.syncCursorHarness({
          rootDir: ROOT,
          pluginId: 'pacemaker',
          version: EXPECTED_VERSION,
          env: { HOME: cursorHome, USERPROFILE: cursorHome, PATH: '' },
          home: cursorHome,
          dryRun: false,
          syncItems: installer.SYNC_ITEMS,
        }),
      /Refused nested symlink/
    );
    assert.equal(fs.readFileSync(outsideSentinel, 'utf8'), 'DO_NOT_OVERWRITE');

    // 2. Atomic write rejects symlink target and leaves zero .tmp artifacts
    const atomicDir = path.join(tmpDir, 'atomic-test');
    fs.mkdirSync(atomicDir, { recursive: true });
    const symlinkTarget = path.join(atomicDir, 'target.json');
    fs.symlinkSync(outsideSentinel, symlinkTarget);
    assert.throws(
      () => installer.writeFileAtomic(symlinkTarget, '{"x":1}\n', 0o600, 'target', tmpDir),
      /Refused symlink/
    );
    assert.equal(fs.readFileSync(outsideSentinel, 'utf8'), 'DO_NOT_OVERWRITE');
    const leftovers = fs.readdirSync(atomicDir).filter((n) => n.endsWith('.tmp'));
    assert.deepEqual(leftovers, [], 'writeFileAtomic must clean up .tmp files on error');

    // 3. mergeGrokEnabledPluginsToml: multiline array + section isolation + fail-closed malformed TOML
    const multilineToml = [
      '[other]',
      'enabled = ["keep-other"]',
      '',
      '[plugins]',
      '# enabled list with comments and trailing comma',
      'enabled = [',
      '  "hipster", # visual persona',
      "  'neckbeard',",
      ']',
      'auto_update = true',
      '',
    ].join('\n');
    const merged = installer.mergeGrokEnabledPluginsToml(multilineToml, 'pacemaker');
    assert.ok(merged.includes('[other]\nenabled = ["keep-other"]'), 'Must not clobber [other].enabled');
    assert.ok(merged.includes('enabled = ["hipster", "neckbeard", "pacemaker"]'));
    assert.ok(merged.includes('auto_update = true'));

    // Idempotent on second merge
    assert.equal(installer.mergeGrokEnabledPluginsToml(merged, 'pacemaker'), merged);

    // Fail-closed malformed TOML cases
    const badTomls = [
      '[plugins]\nenabled = ["unclosed"\n',
      '[plugins]\nenabled = true\n',
      '[plugins]\nenabled = "not-an-array"\n',
      '[plugins]\nenabled = ["a" "b"]\n',
      '[plugins]\nenabled = ["a"] trailing\n',
      '[plugins\nenabled = ["a"]\n',
      '[plugins]\nenabled = ["a"]\n[plugins]\nenabled = ["b"]\n',
      '[plugins]\nenabled = ["a"]\nenabled = ["b"]\n',
      '[plugins]\renabled = ["a"]\n',
    ];
    for (const bad of badTomls) {
      assert.throws(
        () => installer.mergeGrokEnabledPluginsToml(bad, 'pacemaker'),
        installer.ConfigFormatError,
        `Expected ConfigFormatError for malformed TOML: ${JSON.stringify(bad)}`
      );
    }

    // 4. Fresh install creates missing Claude, Codex, and Grok configs + strips installerTargets in registry + excludes .github/workflows
    const freshHome = path.join(tmpDir, 'fresh-home');
    const fakeBin = path.join(freshHome, 'bin');
    fs.mkdirSync(fakeBin, { recursive: true });
    for (const binName of ['claude', 'codex', 'grok']) {
      fs.writeFileSync(path.join(fakeBin, binName), '#!/bin/sh\nexit 0\n', { mode: 0o755 });
    }
    const freshEnv = {
      PATH: fakeBin,
      HOME: freshHome,
      USERPROFILE: freshHome,
      CREW_CONFIG_DIR: path.join(freshHome, '.config', 'crew'),
    };
    const freshReport = installer.syncAllHarnesses({
      env: freshEnv,
      home: freshHome,
      only: 'claude,codex,grok',
      noPull: true,
    });
    assert.equal(freshReport.results.length, 3);
    assert.ok(freshReport.results.every((r) => r.detected === true));

    const claudeSettings = JSON.parse(fs.readFileSync(path.join(freshHome, '.claude', 'settings.json'), 'utf8'));
    assert.equal(claudeSettings.enabledPlugins['pacemaker@pacemaker'], true);
    const claudeKnown = JSON.parse(fs.readFileSync(path.join(freshHome, '.claude', 'plugins', 'known_marketplaces.json'), 'utf8'));
    assert.equal(claudeKnown.pacemaker.source.repo, 'openasocket/PaceMaker');
    const claudeInstalled = JSON.parse(fs.readFileSync(path.join(freshHome, '.claude', 'plugins', 'installed_plugins.json'), 'utf8'));
    assert.equal(claudeInstalled.plugins['pacemaker@pacemaker'][0].version, EXPECTED_VERSION);
    assert.ok(
      !fs.existsSync(path.join(freshHome, '.claude', 'plugins', 'marketplaces', 'pacemaker', '.github', 'workflows')),
      'Synced plugin bundles must exclude .github/workflows'
    );

    const codexToml = fs.readFileSync(path.join(freshHome, '.codex', 'config.toml'), 'utf8');
    assert.ok(codexToml.includes('[marketplaces.pacemaker]'));
    assert.ok(codexToml.includes('source = "https://github.com/openasocket/PaceMaker.git"'));
    assert.ok(codexToml.includes('[plugins."pacemaker@pacemaker"]'));

    // Legacy pacemaker-crew/PaceMaker Codex marketplace URL migrates cleanly to openasocket/PaceMaker.git
    fs.writeFileSync(
      path.join(freshHome, '.codex', 'config.toml'),
      '[marketplaces.pacemaker]\nsource_type = "git"\nsource = "https://github.com/pacemaker-crew/PaceMaker.git"\n\n[plugins."pacemaker@pacemaker"]\nenabled = true\n',
      'utf8'
    );
    installer.syncAllHarnesses({ env: freshEnv, home: freshHome, only: 'codex', noPull: true });
    const migratedCodexToml = fs.readFileSync(path.join(freshHome, '.codex', 'config.toml'), 'utf8');
    assert.ok(migratedCodexToml.includes('source = "https://github.com/openasocket/PaceMaker.git"'));
    assert.ok(!migratedCodexToml.includes('pacemaker-crew/PaceMaker'));

    const grokToml = fs.readFileSync(path.join(freshHome, '.grok', 'config.toml'), 'utf8');
    assert.ok(grokToml.includes('[plugins]\nenabled = ["pacemaker"]'));
    const grokReg = JSON.parse(fs.readFileSync(path.join(freshHome, '.grok', 'installed-plugins', 'registry.json'), 'utf8'));
    assert.equal(grokReg.repos.pacemaker.version, EXPECTED_VERSION);

    const regDescriptor = JSON.parse(
      fs.readFileSync(path.join(freshHome, '.config', 'crew', 'registry', 'personas', 'pacemaker.json'), 'utf8')
    );
    assert.equal(regDescriptor.id, 'pacemaker');
    assert.equal(regDescriptor.installerTargets, undefined, 'Drop-in registry descriptor must strip installerTargets');

    // Malformed existing Codex TOML fails closed
    fs.writeFileSync(path.join(freshHome, '.codex', 'config.toml'), '[broken\n', 'utf8');
    assert.throws(
      () => installer.syncAllHarnesses({ env: freshEnv, home: freshHome, only: 'codex', noPull: true }),
      installer.ConfigFormatError
    );

    // 5. Windows .cmd invocation & shim quoting safety
    const winInv = installer.buildWindowsCmdInvocation(
      'C:\\Program Files (x86)\\Copilot\\copilot.cmd',
      ['plugin', 'marketplace', 'add', 'openasocket/PaceMaker'],
      { ComSpec: 'C:\\Windows\\System32\\cmd.exe' }
    );
    assert.equal(winInv.command, 'C:\\Windows\\System32\\cmd.exe');
    assert.deepEqual(winInv.args.slice(0, 3), ['/d', '/s', '/c']);
    assert.ok(winInv.args[3].includes('"C:\\Program Files (x86)\\Copilot\\copilot.cmd"'));
    assert.throws(() => installer.buildWindowsCmdInvocation('C:\\bin\\tool.cmd', ['a"b']), /Unsafe/);
    assert.throws(() => installer.buildWindowsCmdInvocation('C:\\bin\\tool.cmd', ['%PATH%']), /Unsafe/);
    assert.throws(() => installer.buildWindowsCmdInvocation('C:\\bin\\tool.cmd', ['!SECRET!']), /Unsafe/);

    const winShim = installer.buildWindowsCmdShim('C:\\Program Files (x86)\\Crew %20\\PaceMaker\\scripts\\install-all.js');
    assert.ok(winShim.includes('setlocal DisableDelayedExpansion'));
    assert.ok(winShim.includes('node "C:\\Program Files (x86)\\Crew %%20\\PaceMaker\\scripts\\install-all.js" %*'));
    assert.throws(() => installer.buildWindowsCmdShim('C:\\bad"quote\\x.js'), /Unsafe Windows shim target/);
    assert.throws(() => installer.buildWindowsCmdShim('C:\\bad\nline\\x.js'), /Unsafe Windows shim target/);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('detectHipster() and detectNeckBeard() detect installed Crew personas cleanly across isolated HOME', () => {
  const { detectHipster, detectNeckBeard } = require(path.join(ROOT, 'hooks', 'lib.js'));
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), 'pacemaker-detect-'));
  try {
    const emptyEnv = { HOME: tmpHome, USERPROFILE: tmpHome, CREW_CONFIG_DIR: path.join(tmpHome, '.config', 'crew') };
    assert.equal(detectHipster(emptyEnv, tmpHome).installed, false);
    assert.equal(detectNeckBeard(emptyEnv, tmpHome).installed, false);

    // Install Hipster under ~/.cursor/skills/hipster and NeckBeard in Crew registry
    fs.mkdirSync(path.join(tmpHome, '.cursor', 'skills', 'hipster'), { recursive: true });
    fs.mkdirSync(path.join(tmpHome, '.config', 'crew', 'registry', 'personas'), { recursive: true });
    fs.writeFileSync(path.join(tmpHome, '.config', 'crew', 'registry', 'personas', 'neckbeard.json'), '{}');

    const h = detectHipster(emptyEnv, tmpHome);
    assert.equal(h.installed, true);
    assert.equal(h.handoffEnvelope, '[PACEMAKER->HIPSTER]');
    assert.ok(h.sources.includes('cursor-skills'));

    const nb = detectNeckBeard(emptyEnv, tmpHome);
    assert.equal(nb.installed, true);
    assert.equal(nb.handoffEnvelope, '[PACEMAKER->NECKBEARD]');
    assert.ok(nb.sources.includes('crew-registry'));
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test('Python engine self-tests pass (analyze_velocity.py & compute_metrics.py)', () => {
  const out1 = execFileSync('python3', [path.join(ROOT, 'engine', 'analyze_velocity.py'), '--self-test'], {
    encoding: 'utf8',
  });
  assert.match(out1, /PASS/);

  const out2 = execFileSync('python3', [path.join(ROOT, 'engine', 'compute_metrics.py'), '--self-test'], {
    encoding: 'utf8',
  });
  assert.match(out2, /PASS/);
});

test('v0.3.0 windowed reviews (--window quarterly --quarter 2026-Q1 and --window custom): window_config, equal-length comparison_summary, zero-denominator-safe period_comparison', () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pacemaker-windows-'));
  try {
    const repo = path.join(tmpDir, 'WindowedService');
    fs.mkdirSync(repo, { recursive: true });
    execFileSync('git', ['-C', repo, 'init', '-b', 'main'], { stdio: 'pipe' });

    // Prior quarter (2025-Q4): 2 commits across 2 active days
    commitFile(repo, 'src/core.py', 'def run(x):\n    return x + 1\n', 'feat: q4 initial', '2025-11-05T10:00:00-05:00');
    commitFile(repo, 'src/core.py', 'def run(x):\n    return x + 2\n', 'fix: q4 adjust', '2025-12-01T11:00:00-05:00');

    // Current quarter (2026-Q1): 4 commits across 2 active days (2.0 commits/active-day vs 1.0 prior -> 2.0x)
    commitFile(repo, 'src/api.py', 'def handle():\n    return 200\n', 'feat: q1 api', '2026-01-12T10:00:00-05:00');
    commitFile(repo, 'tests/test_api.py', 'def test_handle():\n    assert True\n', 'test: q1 api tests', '2026-01-12T14:00:00-05:00');
    commitFile(repo, 'src/worker.py', 'def work():\n    return True\n', 'feat: q1 worker', '2026-03-10T09:30:00-05:00');
    commitFile(repo, 'tests/test_worker.py', 'def test_work():\n    assert True\n', 'test: q1 worker tests', '2026-03-10T15:00:00-05:00');

    // 1. Quarterly window: 2026-Q1 (compares against equal-length prior 90 days)
    const qOut = path.join(tmpDir, 'out-q1');
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--root', repo,
        '--out', qOut,
        '--authors', 'Jordan Dev,jordan@example.com',
        '--privacy', 'strict',
        '--window', 'quarterly',
        '--quarter', '2026-Q1',
        '--verify',
      ],
      { stdio: 'pipe' }
    );
    const qTel = JSON.parse(fs.readFileSync(path.join(qOut, 'raw_telemetry.json'), 'utf8'));
    assert.equal(qTel.window_config.preset, 'quarterly');
    assert.equal(qTel.window_config.since, '2026-01-01');
    assert.equal(qTel.window_config.until, '2026-03-31');
    assert.equal(qTel.window_config.calendar_days, 90);
    assert.equal(qTel.window_config.comparison_calendar_days, 90, 'Comparison window must match current window length');
    assert.equal(qTel.layers.solo_and_agent_deduped.commits, 4);
    assert.equal(qTel.comparison_summary.has_data, true);
    assert.equal(qTel.comparison_summary.commits, 2);

    const qStoryPath = path.join(qOut, 'metrics_story.json');
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'compute_metrics.py'),
        '--telemetry', path.join(qOut, 'raw_telemetry.json'),
        '--manifest', path.join(qOut, 'repo_manifest.json'),
        '--out', qStoryPath,
        '--style', 'corporate',
      ],
      { stdio: 'pipe' }
    );
    const qStory = JSON.parse(fs.readFileSync(qStoryPath, 'utf8'));
    assert.equal(qStory.period_comparison.has_comparison, true);
    assert.equal(qStory.period_comparison.period_label, 'QoQ');
    assert.equal(qStory.period_comparison.current_window.commits, 4);
    assert.equal(qStory.period_comparison.prior_window.commits, 2);
    assert.equal(qStory.period_comparison.commits_per_active_day_ratio, 2.0);
    assert.equal(qStory.period_comparison.commits_delta_pct, 100.0);

    // 2. Custom window whose automatic equal-length prior window has ZERO commits (zero-denominator safety)
    const cOut = path.join(tmpDir, 'out-custom');
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--root', repo,
        '--out', cOut,
        '--authors', 'Jordan Dev,jordan@example.com',
        '--privacy', 'strict',
        '--window', 'custom',
        '--since', '2026-03-01',
        '--until', '2026-03-15',
        '--verify',
      ],
      { stdio: 'pipe' }
    );
    const cTel = JSON.parse(fs.readFileSync(path.join(cOut, 'raw_telemetry.json'), 'utf8'));
    assert.equal(cTel.window_config.preset, 'custom');
    assert.equal(cTel.window_config.calendar_days, 15);
    assert.equal(cTel.window_config.comparison_calendar_days, 15);
    assert.equal(cTel.layers.solo_and_agent_deduped.commits, 2);
    assert.equal(cTel.comparison_summary.has_data, false);
    assert.equal(cTel.comparison_summary.commits, 0);

    const cStoryPath = path.join(cOut, 'metrics_story.json');
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'compute_metrics.py'),
        '--telemetry', path.join(cOut, 'raw_telemetry.json'),
        '--manifest', path.join(cOut, 'repo_manifest.json'),
        '--out', cStoryPath,
        '--style', 'corporate',
      ],
      { stdio: 'pipe' }
    );
    const cStory = JSON.parse(fs.readFileSync(cStoryPath, 'utf8'));
    assert.equal(cStory.period_comparison.has_comparison, false);
    assert.equal(cStory.period_comparison.commits_per_active_day_ratio, null, 'Zero-prior ratio must be null (never NaN/Inf)');
    assert.equal(cStory.period_comparison.commits_delta_pct, null, 'Zero-prior delta pct must be null');
    assert.ok(!JSON.stringify(cStory.period_comparison).includes('NaN'));
    assert.ok(!JSON.stringify(cStory.period_comparison).includes('Infinity'));
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('v0.3.0 E2E 3-style suite (social, corporate, personal) + non-Maestro branding + Headless Chrome export verification', async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pacemaker-v030-e2e-'));
  try {
    const ws = path.join(tmpDir, 'workspace');
    const secretRepo = path.join(ws, 'SecretWidget');
    const publicRepo = path.join(ws, 'PublicToolkit');
    fs.mkdirSync(secretRepo, { recursive: true });
    fs.mkdirSync(publicRepo, { recursive: true });

    // Initialize SecretWidget (private, no CI, 850-line monolith to trigger debt hotspots, Maestro evidence, .neckbeard.json)
    execFileSync('git', ['-C', secretRepo, 'init', '-b', 'main'], { stdio: 'pipe' });
    fs.writeFileSync(
      path.join(secretRepo, '.neckbeard.json'),
      JSON.stringify({ trustBoundaries: ['cli-input', 'fs-write'], invariants: ['shell-false', 'no-symlink'] })
    );
    fs.mkdirSync(path.join(secretRepo, '.crew'), { recursive: true });
    fs.writeFileSync(
      path.join(secretRepo, '.crew', 'graph.json'),
      JSON.stringify({
        schema: 'crew.code-graph.v1',
        owner: 'pacemaker',
        nodes: [
          { id: 'src/monolith.py', file: 'src/monolith.py', language: 'python' },
          { id: 'src/engine.py', file: 'src/engine.py', language: 'python' },
        ],
        edges: [{ from: 'src/monolith.py', to: 'src/engine.py', relation: 'imports', weight: 1 }],
      })
    );

    const monolithLines = Array.from({ length: 850 }, (_, i) => `def fn_${i}(x):\n    return x + ${i}`).join('\n') + '\n';
    commitFile(secretRepo, 'src/monolith.py', monolithLines, 'feat: initial widget monolith', '2026-01-08T10:00:00-05:00');
    commitFile(
      secretRepo,
      'src/engine.py',
      'def calc(x):\n    return x * 2 if x > 0 else 0\n',
      'MAESTRO: Crew vertical slice\n\nCo-Authored-By: Claude <noreply@anthropic.com>',
      '2026-03-04T14:00:00-05:00'
    );
    commitFile(
      secretRepo,
      'tests/test_engine.py',
      'def test_calc():\n    assert True\n',
      'test: verify SecretWidget engine',
      '2026-03-04T15:30:00-05:00'
    );

    // Initialize PublicToolkit (with CI workflow and remote)
    execFileSync('git', ['-C', publicRepo, 'init', '-b', 'main'], { stdio: 'pipe' });
    execFileSync('git', ['-C', publicRepo, 'remote', 'add', 'origin', 'https://github.com/example/PublicToolkit.git'], { stdio: 'pipe' });
    commitFile(
      publicRepo,
      '.github/workflows/ci.yml',
      'name: CI\non: [push]\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo ok\n',
      'ci: add workflow',
      '2026-01-12T10:00:00-05:00'
    );
    commitFile(publicRepo, 'src/cli.py', 'def main():\n    return 0\n', 'feat: toolkit cli', '2026-03-05T11:00:00-05:00');
    commitFile(publicRepo, 'tests/test_cli.py', 'def test_main():\n    assert True\n', 'test: toolkit cli', '2026-03-05T11:30:00-05:00');

    // =========================================================================
    // (a) SOCIAL STYLE: fail-closed privacy, obsidian-brass, Maestro attribution, 0 SHA-256 in cards.html, --no-branding
    // =========================================================================
    const socialData = path.join(tmpDir, 'data-social');
    const socialReport = path.join(tmpDir, 'report-social');
    const socialNoBrand = path.join(tmpDir, 'report-social-nobrand');

    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--root', ws,
        '--out', socialData,
        '--authors', 'Jordan Dev,jordan@example.com',
        '--privacy', 'strict',
        '--verify',
      ],
      { stdio: 'pipe' }
    );
    const socialTel = JSON.parse(fs.readFileSync(path.join(socialData, 'raw_telemetry.json'), 'utf8'));
    assert.equal(socialTel.privacy_policy.public_share_safe, true);
    assert.equal(socialTel.meta.maestro_detected, true);
    assert.equal(socialTel.layers.solo_and_agent_deduped.maestro_detected, true);
    assert.ok(!JSON.stringify(socialTel).includes('SecretWidget'), 'SecretWidget must not leak in social telemetry');
    const trustReuse = socialTel.layers.solo_ownership_split.owned_live_codebase_snapshot.trust_boundary_reuse;
    assert.equal(trustReuse.neckbeard_ledgers_ingested, 1);
    assert.equal(trustReuse.graph_artifacts_ingested, 1);
    assert.equal(trustReuse.graph_nodes, 2);
    assert.equal(trustReuse.graph_edges, 1);
    assert.equal(trustReuse.graph_sources['crew-graph'], 1);

    const socialStoryPath = path.join(socialData, 'metrics_story.json');
    const socialCopyPath = path.join(socialData, 'linkedin_post_draft.md');
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'compute_metrics.py'),
        '--telemetry', path.join(socialData, 'raw_telemetry.json'),
        '--manifest', path.join(socialData, 'repo_manifest.json'),
        '--out', socialStoryPath,
        '--methodology', path.join(socialData, 'methodology.md'),
        '--social-copy-out', socialCopyPath,
        '--style', 'social',
      ],
      { stdio: 'pipe' }
    );
    const socialStory = JSON.parse(fs.readFileSync(socialStoryPath, 'utf8'));
    assert.equal(socialStory.meta.public_share_safe, true);
    assert.equal(socialStory.meta.maestro_detected, true);
    assert.ok(!JSON.stringify(socialStory).includes('SecretWidget'), 'SecretWidget must not leak in social story');
    assert.deepEqual(
      socialStory.social_story.cards.map((c) => c.id),
      [
        'hook_inflection',
        'yoy_comparison',
        'quality_proof',
        'parallel_concurrency',
        'workflow_leverage',
        'stack_and_cadence',
        'takeaway_cta',
      ],
      'social_story must emit the exact 7-slide executive carousel contract'
    );
    const socialStoryJson = JSON.stringify(socialStory.social_story);
    assert.ok(!/sha-?256/i.test(socialStoryJson), 'social_story cards must contain 0 SHA-256 hashes');
    assert.ok(!/\b[0-9a-f]{64}\b/i.test(socialStoryJson), 'social_story cards must contain 0 64-hex hashes');
    assert.ok(!/\b(?:WATCH|ALERT|HEALTHY|GREEN|AMBER)\b/.test(socialStoryJson), 'social_story must never leak internal status labels');
    assert.ok(!/\(LB\)|\b(?:LOC\/fn|non-merge)\b/i.test(socialStoryJson), 'social_story must never leak banned jargon');
    for (const card of socialStory.social_story.cards) {
      assert.ok(card.visual && card.visual.type, `Slide ${card.id} must have bespoke visual payload`);
      assert.equal(card.kpis.length, 4, `Slide ${card.id} must have 4 KPIs`);
    }

    assert.ok(fs.existsSync(socialCopyPath), 'linkedin_post_draft.md must be generated via --social-copy-out');
    const socialCopyMd = fs.readFileSync(socialCopyPath, 'utf8');
    assert.ok(!socialCopyMd.includes('SecretWidget'), 'SecretWidget must not leak in linkedin_post_draft.md');
    assert.match(socialCopyMd, /## Hook Options/);
    assert.match(socialCopyMd, /### Option 1/);
    assert.match(socialCopyMd, /### Option 2/);
    assert.match(socialCopyMd, /### Option 3/);
    assert.match(socialCopyMd, /## Main Post Body/);
    assert.match(socialCopyMd, /## First Comment A/);
    const mainPostSection = socialCopyMd.split('## First Comment A')[0];
    assert.ok(!/\b[0-9a-f]{64}\b/i.test(mainPostSection), 'Main LinkedIn post body must contain 0 SHA-256 hashes');
    assert.ok(!/\b(?:WATCH|ALERT|HEALTHY|GREEN|AMBER)\b/.test(mainPostSection), 'Main LinkedIn post body must contain 0 internal status labels');
    assert.ok(socialCopyMd.includes(socialStory.meta.metrics_story_sha256), 'First Comment A must include metrics_story_sha256');

    const socialBuild = JSON.parse(
      execFileSync(
        process.execPath,
        [path.join(ROOT, 'engine', 'build_report.mjs'), '--metrics', socialStoryPath, '--out', socialReport, '--style', 'social'],
        { encoding: 'utf8' }
      )
    );
    assert.equal(socialBuild.theme, 'obsidian-brass');
    assert.equal(socialBuild.style, 'social');
    assert.equal(socialBuild.branding, true);
    assert.equal(socialBuild.maestro_detected, true);
    assert.equal(socialBuild.crew_url, 'https://thecrewis.here');
    assert.equal(socialBuild.maestro_url, 'https://runmaestro.ai');

    for (const htmlFile of ['index.html', 'wrapped.html', 'cards.html', 'video.html']) {
      const content = fs.readFileSync(path.join(socialReport, htmlFile), 'utf8');
      assert.ok(!content.includes('SecretWidget'), `SecretWidget leaked in social ${htmlFile}`);
      assert.ok(content.includes('Built with Crew · PaceMaker + Maestro'), `Missing Maestro branding in ${htmlFile}`);
      assert.ok(content.includes('https://thecrewis.here'), `Missing clickable https://thecrewis.here in ${htmlFile}`);
      assert.ok(content.includes('https://runmaestro.ai'), `Missing clickable https://runmaestro.ai in ${htmlFile}`);
    }
    const socialCardsHtml = fs.readFileSync(path.join(socialReport, 'cards.html'), 'utf8');
    assert.match(socialCardsHtml, /@page\s*\{\s*size:\s*1080px\s+1350px;\s*margin:\s*0;\s*\}/);
    const cardsVisibleMarkup = socialCardsHtml.replace(
      /<script[^>]*id="telemetry-data"[^>]*>[\s\S]*?<\/script>/i,
      ''
    );
    assert.ok(!/sha-?256/i.test(cardsVisibleMarkup), 'cards.html markup must have 0 SHA-256 references');
    assert.ok(!/\b[0-9a-f]{64}\b/i.test(cardsVisibleMarkup), 'cards.html markup must have 0 64-hex SHA-256 hashes');

    // --no-branding cleanly strips branding and runmaestro.ai
    execFileSync(
      process.execPath,
      [path.join(ROOT, 'engine', 'build_report.mjs'), '--metrics', socialStoryPath, '--out', socialNoBrand, '--style', 'social', '--no-branding'],
      { stdio: 'pipe' }
    );
    for (const htmlFile of ['index.html', 'wrapped.html', 'cards.html', 'video.html']) {
      const content = fs.readFileSync(path.join(socialNoBrand, htmlFile), 'utf8');
      const m = content.match(/<script type="application\/json" id="telemetry-data">([\s\S]*?)<\/script>/);
      assert.ok(m, `Missing #telemetry-data in ${htmlFile}`);
      const embedded = JSON.parse(m[1]);
      assert.equal(embedded.meta.branding, false);
      assert.equal(embedded.meta.branding_label, '');
      assert.equal(embedded.meta.crew_url, null);
      assert.equal(embedded.meta.maestro_url, null);
      assert.equal(embedded.social_story.crew_url, null);
      assert.equal(embedded.social_story.maestro_url, null);
      assert.ok(!content.includes('Built with Crew · PaceMaker'), `--no-branding failed on ${htmlFile}`);
      assert.ok(!content.includes('thecrewis.here'), `--no-branding must strip thecrewis.here from ${htmlFile}`);
      assert.ok(!content.includes('https://runmaestro.ai'), `--no-branding must strip https://runmaestro.ai from ${htmlFile}`);
      assert.ok(!content.includes('runmaestro.ai'), `--no-branding must strip runmaestro.ai from ${htmlFile}`);
    }

    // =========================================================================
    // (b) CORPORATE STYLE: alabaster-editorial, corporate-deck.html (1920x1080, 5 slides), kpi_summary.csv, RAG + Risk/Debt Register
    // =========================================================================
    const corpData = path.join(tmpDir, 'data-corporate');
    const corpReport = path.join(tmpDir, 'report-corporate');
    const corpCsvPath = path.join(corpData, 'kpi_summary.csv');

    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--root', ws,
        '--out', corpData,
        '--authors', 'Jordan Dev,jordan@example.com',
        '--privacy', 'internal',
        '--verify',
      ],
      { stdio: 'pipe' }
    );
    const corpStoryPath = path.join(corpData, 'metrics_story.json');
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'compute_metrics.py'),
        '--telemetry', path.join(corpData, 'raw_telemetry.json'),
        '--manifest', path.join(corpData, 'repo_manifest.json'),
        '--out', corpStoryPath,
        '--csv-out', corpCsvPath,
        '--style', 'corporate',
      ],
      { stdio: 'pipe' }
    );
    const corpStory = JSON.parse(fs.readFileSync(corpStoryPath, 'utf8'));
    assert.ok(Array.isArray(corpStory.corporate_kpi.scorecard_rows) && corpStory.corporate_kpi.scorecard_rows.length >= 6);
    assert.ok(Array.isArray(corpStory.corporate_kpi.risk_and_debt_register) && corpStory.corporate_kpi.risk_and_debt_register.length >= 2);
    const debtHotspots = corpStory.layers.solo_ownership_split.owned_live_codebase_snapshot.debt_hotspots;
    assert.ok(debtHotspots.oversized_files.length >= 1, 'Expected oversized_files hotspot for 850-line monolith');
    assert.ok(debtHotspots.repos_missing_ci.includes('SecretWidget'), 'Expected SecretWidget in repos_missing_ci');
    assert.ok(
      corpStory.corporate_kpi.risk_and_debt_register.some((r) => /Oversized|Maintainability/i.test(r.category) || /monolith/i.test(r.target)),
      'Risk register must surface oversized_files'
    );
    assert.ok(
      corpStory.corporate_kpi.risk_and_debt_register.some((r) => /CI/i.test(r.category) || /CI/i.test(r.finding)),
      'Risk register must surface repos_missing_ci'
    );

    assert.ok(fs.existsSync(corpCsvPath), 'kpi_summary.csv must be generated');
    const csvLines = fs.readFileSync(corpCsvPath, 'utf8').trim().split('\n');
    assert.equal(csvLines[0], 'metric,current,prior,delta,status,unit,window');
    assert.ok(csvLines.length >= 10, `Expected >= 10 CSV rows, got ${csvLines.length}`);
    assert.ok(csvLines.some((l) => l.startsWith('Delivery Pace,')));

    const corpBuild = JSON.parse(
      execFileSync(
        process.execPath,
        [path.join(ROOT, 'engine', 'build_report.mjs'), '--metrics', corpStoryPath, '--out', corpReport, '--style', 'corporate'],
        { encoding: 'utf8' }
      )
    );
    assert.equal(corpBuild.theme, 'alabaster-editorial');
    assert.equal(corpBuild.style, 'corporate');
    assert.ok(corpBuild.files.includes('corporate-deck.html'));

    const deckHtml = fs.readFileSync(path.join(corpReport, 'corporate-deck.html'), 'utf8');
    assert.match(deckHtml, /@page\s*\{\s*size:\s*1920px\s+1080px;\s*margin:\s*0;\s*\}/);
    for (const slideName of [
      'corporate-slide-01-summary',
      'corporate-slide-02-scorecard',
      'corporate-slide-03-radar',
      'corporate-slide-04-roi',
      'corporate-slide-05-risk',
    ]) {
      assert.ok(deckHtml.includes(`data-export-name="${slideName}"`), `Missing slide ${slideName} in corporate-deck.html`);
    }

    // =========================================================================
    // (c) PERSONAL STYLE: public_share_safe=false, local_only_banner, personal_retrospective.md, local SecretWidget, 0 FTE claims
    // =========================================================================
    const persData = path.join(tmpDir, 'data-personal');
    const persReport = path.join(tmpDir, 'report-personal');
    const journalPath = path.join(persData, 'personal_retrospective.md');

    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--root', ws,
        '--out', persData,
        '--authors', 'Jordan Dev,jordan@example.com',
        '--privacy', 'local',
        '--verify',
      ],
      { stdio: 'pipe' }
    );
    const persStoryPath = path.join(persData, 'metrics_story.json');
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'compute_metrics.py'),
        '--telemetry', path.join(persData, 'raw_telemetry.json'),
        '--manifest', path.join(persData, 'repo_manifest.json'),
        '--out', persStoryPath,
        '--journal-out', journalPath,
        '--style', 'personal',
      ],
      { stdio: 'pipe' }
    );
    const persStory = JSON.parse(fs.readFileSync(persStoryPath, 'utf8'));
    assert.equal(persStory.meta.public_share_safe, false);
    assert.ok(persStory.personal_retro.local_only_banner && persStory.personal_retro.local_only_banner.length > 10);
    assert.ok(persStory.personal_retro.archetype);
    assert.ok(persStory.personal_retro.sustainability_gauge?.status);
    assert.ok(persStory.personal_retro.personal_bests);
    assert.ok(Array.isArray(persStory.personal_retro.tidy_checklist) && persStory.personal_retro.tidy_checklist.length >= 1);
    assert.ok(JSON.stringify(persStory).includes('SecretWidget'), 'Personal local copy should preserve SecretWidget for private reflection');
    assert.ok(!/\bFTE\b/i.test(JSON.stringify(persStory.personal_retro)), 'Personal retro must have zero FTE team-replacement claims');

    assert.ok(fs.existsSync(journalPath), 'personal_retrospective.md must be generated');
    const journalMd = fs.readFileSync(journalPath, 'utf8');
    assert.match(journalMd, /Builder Archetype:/);
    assert.match(journalMd, /## Energy & Sustainability Check/);
    assert.match(journalMd, /## Top 5 Things to Tidy Next/);
    assert.ok(journalMd.includes('SecretWidget'), 'Personal retrospective should reference local repo SecretWidget in tidy checklist');
    assert.ok(!/\bFTE\b/i.test(journalMd), 'personal_retrospective.md must contain zero FTE team-replacement claims');

    execFileSync(
      process.execPath,
      [path.join(ROOT, 'engine', 'build_report.mjs'), '--metrics', persStoryPath, '--out', persReport, '--style', 'personal'],
      { stdio: 'pipe' }
    );
    const persIndexHtml = fs.readFileSync(path.join(persReport, 'index.html'), 'utf8');
    assert.ok(persIndexHtml.includes('id="local-only-banner"'), 'Personal index.html must include local-only-banner');
    assert.ok(persIndexHtml.includes(persStory.personal_retro.local_only_banner), 'Personal index.html must embed local_only_banner text');

    // =========================================================================
    // (d) NON-MAESTRO REPO: maestro_detected=false -> no runmaestro.ai unless --brand-maestro
    // =========================================================================
    const plainRepo = path.join(tmpDir, 'PlainUtility');
    const plainData = path.join(tmpDir, 'data-plain');
    const plainReport = path.join(tmpDir, 'report-plain');
    const plainOverride = path.join(tmpDir, 'report-plain-override');
    fs.mkdirSync(plainRepo, { recursive: true });
    execFileSync('git', ['-C', plainRepo, 'init', '-b', 'main'], { stdio: 'pipe' });
    commitFile(plainRepo, 'src/util.py', 'def add(a, b):\n    return a + b\n', 'feat: add util', '2026-02-10T10:00:00-05:00');
    commitFile(plainRepo, 'tests/test_util.py', 'def test_add():\n    assert True\n', 'test: add util test', '2026-02-11T10:00:00-05:00');

    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--root', plainRepo,
        '--out', plainData,
        '--authors', 'Jordan Dev,jordan@example.com',
        '--privacy', 'strict',
        '--verify',
      ],
      { stdio: 'pipe' }
    );
    const plainStoryPath = path.join(plainData, 'metrics_story.json');
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'compute_metrics.py'),
        '--telemetry', path.join(plainData, 'raw_telemetry.json'),
        '--manifest', path.join(plainData, 'repo_manifest.json'),
        '--out', plainStoryPath,
        '--style', 'social',
      ],
      { stdio: 'pipe' }
    );
    const plainStory = JSON.parse(fs.readFileSync(plainStoryPath, 'utf8'));
    assert.equal(plainStory.meta.maestro_detected, false);

    execFileSync(
      process.execPath,
      [path.join(ROOT, 'engine', 'build_report.mjs'), '--metrics', plainStoryPath, '--out', plainReport, '--style', 'social'],
      { stdio: 'pipe' }
    );
    for (const htmlFile of ['index.html', 'wrapped.html', 'cards.html']) {
      const content = fs.readFileSync(path.join(plainReport, htmlFile), 'utf8');
      const m = content.match(/<script type="application\/json" id="telemetry-data">([\s\S]*?)<\/script>/);
      assert.ok(m, `Missing #telemetry-data in ${htmlFile}`);
      const embedded = JSON.parse(m[1]);
      assert.equal(embedded.meta.maestro_detected, false);
      assert.equal(embedded.meta.maestro_url, null);
      assert.ok(content.includes('Built with Crew · PaceMaker'), `Missing PaceMaker branding in non-Maestro ${htmlFile}`);
      assert.ok(!content.includes('https://runmaestro.ai'), `Non-Maestro ${htmlFile} must NOT include https://runmaestro.ai`);
      assert.ok(!content.includes('runmaestro.ai'), `Non-Maestro ${htmlFile} must NOT include runmaestro.ai`);
    }

    execFileSync(
      process.execPath,
      [
        path.join(ROOT, 'engine', 'build_report.mjs'),
        '--metrics', plainStoryPath,
        '--out', plainOverride,
        '--style', 'social',
        '--brand-maestro',
      ],
      { stdio: 'pipe' }
    );
    for (const htmlFile of ['index.html', 'wrapped.html', 'cards.html']) {
      const content = fs.readFileSync(path.join(plainOverride, htmlFile), 'utf8');
      assert.ok(content.includes('Built with Crew · PaceMaker + Maestro'), `--brand-maestro must add Maestro label to ${htmlFile}`);
      assert.ok(content.includes('https://runmaestro.ai'), `--brand-maestro must add https://runmaestro.ai to ${htmlFile}`);
    }

    // =========================================================================
    // (e) render_exports.mjs helpers + Headless Chrome export smoke tests
    // =========================================================================
    const renderMod = await import(pathToFileURL(path.join(ROOT, 'engine', 'render_exports.mjs')).href);
    assert.equal(renderMod.isPathWithinRoot('/tmp/report', '/tmp/report/index.html'), true);
    assert.equal(renderMod.isPathWithinRoot('/tmp/report', '/tmp/report-secret/x.txt'), false);
    assert.equal(renderMod.detectReportStyle(socialReport), 'social');
    assert.equal(renderMod.detectReportStyle(corpReport), 'corporate');
    assert.equal(renderMod.detectReportStyle(persReport), 'personal');
    assert.deepEqual(renderMod.detectReportMeta(socialReport, 'auto'), {
      style: 'social',
      detected_style: 'social',
      public_share_safe: true,
      privacy_mode: 'strict',
    });
    assert.deepEqual(renderMod.detectReportMeta(persReport, 'social'), {
      style: 'social',
      detected_style: 'personal',
      public_share_safe: false,
      privacy_mode: 'local',
    });
    assert.equal(
      renderMod.sanitizeManifestUrl('file:///tmp/pm-report/cards.html?mode=slideshow', '/tmp/pm-report'),
      'cards.html?mode=slideshow'
    );
    assert.equal(
      renderMod.sanitizeManifestUrl('http://127.0.0.1:45678/index.html', '/tmp/pm-report'),
      'index.html'
    );

    const fakePdf = Buffer.from('%PDF-1.7\n1 0 obj << /Type /Pages >>\n2 0 obj << /Type /Page >>\n3 0 obj << /Type /Page >>\n%%EOF');
    const pdfRes = renderMod.inspectPdfBuffer(fakePdf);
    assert.equal(pdfRes.pdf_header_verified, true);
    assert.equal(pdfRes.page_count, 2);

    let chromeAvailable = true;
    try {
      renderMod.resolveBrowserBinary();
    } catch {
      chromeAvailable = false;
    }

    if (chromeAvailable) {
      // 1. Social export via CLI (--style auto -> social)
      const socialExportOut = JSON.parse(
        execFileSync(
          process.execPath,
          [path.join(ROOT, 'engine', 'render_exports.mjs'), '--report-dir', socialReport, '--style', 'auto'],
          { encoding: 'utf8', timeout: 120000 }
        )
      );
      assert.equal(socialExportOut.status, 'PASS');
      assert.equal(socialExportOut.style, 'social');
      assert.equal(socialExportOut.public_share_safe, true);
      assert.equal(socialExportOut.cards_count, 9, 'Expected 2 landscape + 7 portrait carousel plates');
      assert.equal(socialExportOut.linkedin_slideshow_pdf_verified, true);
      assert.equal(socialExportOut.linkedin_slideshow_pdf_pages, 7);
      assert.equal(socialExportOut.console_errors_and_exceptions, 0);
      assert.equal(socialExportOut.broken_images, 0);
      assert.equal(socialExportOut.card_overflow_count, 0);

      const socialManifestRaw = fs.readFileSync(path.join(socialReport, 'exports', 'export_manifest.json'), 'utf8');
      assert.ok(!socialManifestRaw.includes('file://'), 'export_manifest.json must sanitize file:// URLs');
      assert.ok(!/\/Users\/[A-Za-z0-9._-]+/.test(socialManifestRaw), 'export_manifest.json must not leak home paths');

      const socialPdfPath = path.join(socialReport, 'exports', 'linkedin-slideshow.pdf');
      assert.ok(fs.existsSync(socialPdfPath), 'linkedin-slideshow.pdf must exist');
      const socialPdfBuf = fs.readFileSync(socialPdfPath);
      const socialPdfCheck = renderMod.inspectPdfBuffer(socialPdfBuf);
      assert.equal(socialPdfCheck.pdf_header_verified, true);
      assert.equal(socialPdfCheck.page_count, 7);
      assert.ok(
        socialPdfCheck.uris.some((u) => u.startsWith('https://thecrewis.here')),
        `Social slideshow PDF should preserve clickable https://thecrewis.here URI (got: ${JSON.stringify(socialPdfCheck.uris)})`
      );
      assert.ok(
        socialPdfCheck.uris.some((u) => u.startsWith('https://runmaestro.ai')),
        `Social slideshow PDF should preserve clickable https://runmaestro.ai URI (got: ${JSON.stringify(socialPdfCheck.uris)})`
      );

      // 2. Corporate export via CLI (--style auto -> corporate)
      const corpExportOut = JSON.parse(
        execFileSync(
          process.execPath,
          [path.join(ROOT, 'engine', 'render_exports.mjs'), '--report-dir', corpReport, '--style', 'auto'],
          { encoding: 'utf8', timeout: 120000 }
        )
      );
      assert.equal(corpExportOut.status, 'PASS');
      assert.equal(corpExportOut.style, 'corporate');
      assert.equal(corpExportOut.corporate_slides_count, 5);
      assert.equal(corpExportOut.corporate_deck_pdf_verified, true);
      assert.equal(corpExportOut.corporate_deck_pdf_pages, 5);
      assert.equal(corpExportOut.corporate_report_pdf_verified, true);
      assert.ok(corpExportOut.corporate_report_pdf_pages >= 1);
      assert.equal(corpExportOut.console_errors_and_exceptions, 0);
      assert.equal(corpExportOut.broken_images, 0);
      assert.equal(corpExportOut.card_overflow_count, 0);

      const corpManifestRaw = fs.readFileSync(path.join(corpReport, 'exports', 'export_manifest.json'), 'utf8');
      assert.ok(!corpManifestRaw.includes('file://'), 'corporate export_manifest.json must sanitize file:// URLs');

      const corpDeckPdfPath = path.join(corpReport, 'exports', 'corporate-deck.pdf');
      const corpReportPdfPath = path.join(corpReport, 'exports', 'corporate-report.pdf');
      assert.ok(fs.existsSync(corpDeckPdfPath), 'corporate-deck.pdf must exist');
      assert.ok(fs.existsSync(corpReportPdfPath), 'corporate-report.pdf must exist');
      const corpDeckCheck = renderMod.inspectPdfBuffer(fs.readFileSync(corpDeckPdfPath));
      assert.equal(corpDeckCheck.pdf_header_verified, true);
      assert.equal(corpDeckCheck.page_count, 5);
      const corpReportCheck = renderMod.inspectPdfBuffer(fs.readFileSync(corpReportPdfPath));
      assert.equal(corpReportCheck.pdf_header_verified, true);
      assert.ok(corpReportCheck.page_count >= 1);

      // 3. Personal export via CLI (--style auto -> personal; no linkedin-slideshow.pdf by default)
      const persExportOut = JSON.parse(
        execFileSync(
          process.execPath,
          [path.join(ROOT, 'engine', 'render_exports.mjs'), '--report-dir', persReport, '--style', 'auto'],
          { encoding: 'utf8', timeout: 120000 }
        )
      );
      assert.equal(persExportOut.status, 'PASS');
      assert.equal(persExportOut.style, 'personal');
      assert.equal(persExportOut.public_share_safe, false);
      assert.equal(persExportOut.console_errors_and_exceptions, 0);
      assert.equal(persExportOut.broken_images, 0);
      assert.ok(fs.existsSync(path.join(persReport, 'exports', 'previews', 'personal-journal-preview.png')));
      assert.ok(fs.existsSync(path.join(persReport, 'exports', 'previews', 'personal-wrapped-preview.png')));
      assert.ok(!fs.existsSync(path.join(persReport, 'exports', 'linkedin-slideshow.pdf')), 'Personal style must NOT emit linkedin-slideshow.pdf by default');

      // 4. Privacy guard: forcing --style social against a public_share_safe=false report MUST skip linkedin-slideshow.pdf unless --include-slideshow is passed
      const persForcedOutDir = path.join(tmpDir, 'pers-forced-social-exports');
      const persForcedOut = JSON.parse(
        execFileSync(
          process.execPath,
          [
            path.join(ROOT, 'engine', 'render_exports.mjs'),
            '--report-dir', persReport,
            '--out-dir', persForcedOutDir,
            '--style', 'social',
          ],
          { encoding: 'utf8', timeout: 120000 }
        )
      );
      assert.equal(persForcedOut.status, 'PASS');
      assert.equal(persForcedOut.public_share_safe, false);
      assert.match(String(persForcedOut.linkedin_slideshow_pdf_skipped_reason || ''), /public_share_safe=false/);
      assert.ok(
        !fs.existsSync(path.join(persForcedOutDir, 'linkedin-slideshow.pdf')),
        'Forcing --style social on public_share_safe=false report must NOT emit linkedin-slideshow.pdf without --include-slideshow'
      );

      // With explicit --include-slideshow override, slideshow PDF is emitted on demand
      const persOverrideOutDir = path.join(tmpDir, 'pers-override-slideshow-exports');
      const persOverrideOut = JSON.parse(
        execFileSync(
          process.execPath,
          [
            path.join(ROOT, 'engine', 'render_exports.mjs'),
            '--report-dir', persReport,
            '--out-dir', persOverrideOutDir,
            '--style', 'social',
            '--include-slideshow',
          ],
          { encoding: 'utf8', timeout: 120000 }
        )
      );
      assert.equal(persOverrideOut.status, 'PASS');
      assert.equal(persOverrideOut.linkedin_slideshow_pdf_verified, true);
      assert.ok(fs.existsSync(path.join(persOverrideOutDir, 'linkedin-slideshow.pdf')));

      // 5. Public-safe (--privacy strict) 7-slide LinkedIn decks for BOTH corporate (light editorial) & personal (craft insights)
      const corpPublicStoryPath = path.join(tmpDir, 'corp-public-story.json');
      const corpPublicCopyPath = path.join(tmpDir, 'corp-public-draft.md');
      const corpPublicReport = path.join(tmpDir, 'report-corp-public');
      execFileSync(
        'python3',
        [
          path.join(ROOT, 'engine', 'compute_metrics.py'),
          '--telemetry', path.join(socialData, 'raw_telemetry.json'),
          '--manifest', path.join(socialData, 'repo_manifest.json'),
          '--out', corpPublicStoryPath,
          '--social-copy-out', corpPublicCopyPath,
          '--style', 'corporate',
        ],
        { stdio: 'pipe' }
      );
      const corpPublicStory = JSON.parse(fs.readFileSync(corpPublicStoryPath, 'utf8'));
      assert.equal(corpPublicStory.meta.public_share_safe, true);
      assert.equal(corpPublicStory.social_story.theme_variant, 'light');
      assert.equal(corpPublicStory.social_story.cards.length, 7);
      assert.deepEqual(
        corpPublicStory.social_story.cards.map((c) => c.id),
        [
          'corp_velocity_headline',
          'corp_value_economics',
          'corp_kpi_scorecard',
          'corp_toolchain_roi',
          'corp_portfolio_bandwidth',
          'corp_risk_governance',
          'corp_executive_summary',
        ]
      );
      assert.equal(corpPublicStory.social_story.cards[1].visual.type, 'value_metrics');
      assert.ok(!JSON.stringify(corpPublicStory).includes('SecretWidget'));
      assert.ok(!fs.readFileSync(corpPublicCopyPath, 'utf8').includes('SecretWidget'));

      execFileSync(
        process.execPath,
        [path.join(ROOT, 'engine', 'build_report.mjs'), '--metrics', corpPublicStoryPath, '--out', corpPublicReport, '--style', 'corporate'],
        { stdio: 'pipe' }
      );
      const corpPublicExport = JSON.parse(
        execFileSync(
          process.execPath,
          [path.join(ROOT, 'engine', 'render_exports.mjs'), '--report-dir', corpPublicReport, '--style', 'auto', '--include-slideshow'],
          { encoding: 'utf8', timeout: 120000 }
        )
      );
      assert.equal(corpPublicExport.status, 'PASS');
      assert.equal(corpPublicExport.style, 'corporate');
      assert.equal(corpPublicExport.public_share_safe, true);
      assert.equal(corpPublicExport.linkedin_slideshow_pdf_verified, true);
      assert.equal(corpPublicExport.linkedin_slideshow_pdf_pages, 7);
      assert.equal(corpPublicExport.card_overflow_count, 0);
      assert.equal(corpPublicExport.console_errors_and_exceptions, 0);
      const corpLinkedinPdf = renderMod.inspectPdfBuffer(fs.readFileSync(path.join(corpPublicReport, 'exports', 'linkedin-slideshow.pdf')));
      assert.equal(corpLinkedinPdf.page_count, 7);
      assert.ok(corpLinkedinPdf.uris.some((u) => u.startsWith('https://thecrewis.here')));
      assert.ok(corpLinkedinPdf.uris.some((u) => u.startsWith('https://runmaestro.ai')));

      const persPublicStoryPath = path.join(tmpDir, 'pers-public-story.json');
      const persPublicCopyPath = path.join(tmpDir, 'pers-public-draft.md');
      const persPublicReport = path.join(tmpDir, 'report-pers-public');
      execFileSync(
        'python3',
        [
          path.join(ROOT, 'engine', 'compute_metrics.py'),
          '--telemetry', path.join(socialData, 'raw_telemetry.json'),
          '--manifest', path.join(socialData, 'repo_manifest.json'),
          '--out', persPublicStoryPath,
          '--social-copy-out', persPublicCopyPath,
          '--style', 'personal',
        ],
        { stdio: 'pipe' }
      );
      const persPublicStory = JSON.parse(fs.readFileSync(persPublicStoryPath, 'utf8'));
      assert.equal(persPublicStory.meta.public_share_safe, true);
      assert.equal(persPublicStory.social_story.cards.length, 7);
      assert.deepEqual(
        persPublicStory.social_story.cards.map((c) => c.id),
        [
          'personal_rhythm',
          'personal_focus_habits',
          'personal_commit_dna',
          'personal_wins',
          'personal_craft_growth',
          'personal_improvement_areas',
          'personal_action_plan',
        ]
      );
      assert.equal(persPublicStory.social_story.cards[0].visual.type, 'chronotype_rhythm');
      assert.equal(persPublicStory.social_story.cards[1].visual.type, 'habit_breakdown');
      assert.equal(persPublicStory.social_story.cards[3].visual.type, 'wins_showcase');
      assert.equal(persPublicStory.social_story.cards[5].visual.type, 'improvement_areas');
      assert.ok(!JSON.stringify(persPublicStory).includes('SecretWidget'));
      assert.ok(!/\bFTE\b/i.test(JSON.stringify(persPublicStory.social_story)));
      assert.ok(!/\bFTE\b/i.test(fs.readFileSync(persPublicCopyPath, 'utf8')));

      execFileSync(
        process.execPath,
        [path.join(ROOT, 'engine', 'build_report.mjs'), '--metrics', persPublicStoryPath, '--out', persPublicReport, '--style', 'personal'],
        { stdio: 'pipe' }
      );
      const persPublicExport = JSON.parse(
        execFileSync(
          process.execPath,
          [path.join(ROOT, 'engine', 'render_exports.mjs'), '--report-dir', persPublicReport, '--style', 'auto', '--include-slideshow'],
          { encoding: 'utf8', timeout: 120000 }
        )
      );
      assert.equal(persPublicExport.status, 'PASS');
      assert.equal(persPublicExport.style, 'personal');
      assert.equal(persPublicExport.public_share_safe, true);
      assert.equal(persPublicExport.linkedin_slideshow_pdf_verified, true);
      assert.equal(persPublicExport.linkedin_slideshow_pdf_pages, 7);
      assert.equal(persPublicExport.card_overflow_count, 0);
      assert.equal(persPublicExport.console_errors_and_exceptions, 0);
      const persLinkedinPdf = renderMod.inspectPdfBuffer(fs.readFileSync(path.join(persPublicReport, 'exports', 'linkedin-slideshow.pdf')));
      assert.equal(persLinkedinPdf.page_count, 7);
      assert.ok(persLinkedinPdf.uris.some((u) => u.startsWith('https://thecrewis.here')));
      assert.ok(persLinkedinPdf.uris.some((u) => u.startsWith('https://runmaestro.ai')));
    }
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('armored single-repo direct --root <repo> end-to-end (3 commits, 0 remotes, 0 AI trailers, subsystem concurrency, baseline_only, quality_radar + .pacemaker.json)', () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pacemaker-single-repo-'));
  try {
    const repo = path.join(tmpDir, 'SoloInternalApp');
    const dataOut = path.join(tmpDir, 'data');
    const reportOut = path.join(tmpDir, 'report');
    const storePath = path.join(tmpDir, '.pacemaker.json');
    const pulsePath = path.join(dataOut, 'crew_pulse.json');
    fs.mkdirSync(repo, { recursive: true });
    execFileSync('git', ['-C', repo, 'init', '-b', 'main'], { stdio: 'pipe' });

    commitFile(repo, 'src/auth/login.py', 'def login(user):\n    return bool(user)\n', 'feat: add auth login', '2026-02-02T09:30:00-05:00', 'Taylor Solo', 'taylor@example.com');
    commitFile(repo, 'src/billing/invoice.py', 'def bill(amount):\n    return amount * 1.0\n', 'feat: add billing invoice', '2026-02-03T11:00:00-05:00', 'Taylor Solo', 'taylor@example.com');
    commitFile(repo, 'tests/test_auth.py', 'def test_login():\n    assert True\n', 'test: verify login flow', '2026-02-04T15:00:00-05:00', 'Taylor Solo', 'taylor@example.com');

    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--root', repo,
        '--out', dataOut,
        '--authors', 'Taylor Solo,taylor@example.com',
        '--privacy', 'auto',
        '--verify',
      ],
      { stdio: 'pipe' }
    );

    const rawTelemetry = JSON.parse(fs.readFileSync(path.join(dataOut, 'raw_telemetry.json'), 'utf8'));
    assert.ok(!JSON.stringify(rawTelemetry).includes('SoloInternalApp'), 'Private single repo name must be aliased');
    assert.equal(rawTelemetry.layers.solo_and_agent_deduped.commits, 3);
    assert.equal(rawTelemetry.layers.solo_and_agent_deduped.active_repos_count, 1);
    assert.ok(rawTelemetry.layers.solo_and_agent_deduped.active_subsystems_count >= 3, 'Expected >= 3 active subsystems');
    assert.equal(rawTelemetry.layers.solo_and_agent_deduped.co_authored_by_ai_commits, 0);

    const metricsPath = path.join(dataOut, 'metrics_story.json');
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'compute_metrics.py'),
        '--telemetry', path.join(dataOut, 'raw_telemetry.json'),
        '--manifest', path.join(dataOut, 'repo_manifest.json'),
        '--out', metricsPath,
        '--pulse-out', pulsePath,
        '--store-out', storePath,
        '--audience', 'executive',
      ],
      { stdio: 'pipe' }
    );

    const story = JSON.parse(fs.readFileSync(metricsPath, 'utf8'));
    assert.equal(story.meta.scope_profile, 'single-repo');
    assert.equal(story.concurrency.primary_mode, 'subsystems');
    assert.ok(story.concurrency.peak_active_subsystems_week >= 3);
    assert.equal(story.inflection.status, 'baseline_only');
    assert.equal(story.inflection.headline_multiplier, 1.0);
    assert.ok(story.quality_radar && story.quality_radar.signals);
    assert.equal(story.quality_radar.signals.harness_roi_verdict.status, 'baseline_only');
    assert.ok(story.crew_pulse.envelope.startsWith('[PACEMAKER-PULSE '));

    assert.ok(fs.existsSync(pulsePath), 'crew_pulse.json should be written');
    assert.ok(fs.existsSync(storePath), '.pacemaker.json store should be written');
    const store = JSON.parse(fs.readFileSync(storePath, 'utf8'));
    assert.equal(store.scopeProfile, 'single-repo');
    assert.equal(store.audits.length, 1);
    assert.ok(store.latestPulse.envelope.startsWith('[PACEMAKER-PULSE '));

    const buildOut = execFileSync(
      process.execPath,
      [
        path.join(ROOT, 'engine', 'build_report.mjs'),
        '--metrics', metricsPath,
        '--out', reportOut,
      ],
      { encoding: 'utf8' }
    );
    const buildMeta = JSON.parse(buildOut);
    assert.equal(buildMeta.scope_profile, 'single-repo');

    const indexHtml = fs.readFileSync(path.join(reportOut, 'index.html'), 'utf8');
    assert.ok(indexHtml.includes('id="quality-radar-grid"'), 'index.html must include Crew Quality Radar panel');
    assert.ok(indexHtml.includes('Built with Crew · PaceMaker'));
    assert.ok(!indexHtml.includes('SoloInternalApp'));
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('armored multi-folder (--root dirA --root dirA/repo1 --root dirB) overlap dedup, empty 0-commit repo, --exclude, and --all-authors team mode', () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pacemaker-multi-root-'));
  try {
    const dirA = path.join(tmpDir, 'dirA');
    const dirB = path.join(tmpDir, 'dirB');
    const repo1 = path.join(dirA, 'service-one');
    const excludedRepo = path.join(dirA, 'skip-me');
    const repo2 = path.join(dirB, 'service-two');
    const emptyRepo = path.join(dirB, 'empty-repo');
    const dataSolo = path.join(tmpDir, 'out-solo');
    const dataTeam = path.join(tmpDir, 'out-team');

    for (const d of [repo1, excludedRepo, repo2, emptyRepo]) {
      fs.mkdirSync(d, { recursive: true });
      execFileSync('git', ['-C', d, 'init', '-b', 'main'], { stdio: 'pipe' });
    }

    commitFile(repo1, 'src/a.py', 'x = 1\n', 'feat: repo1 alice', '2026-03-01T10:00:00-05:00', 'Alice Lead', 'alice@example.com');
    commitFile(excludedRepo, 'src/x.py', 'y = 1\n', 'chore: excluded', '2026-03-01T11:00:00-05:00', 'Alice Lead', 'alice@example.com');
    commitFile(repo2, 'src/b.py', 'z = 2\n', 'feat: repo2 alice', '2026-03-02T10:00:00-05:00', 'Alice Lead', 'alice@example.com');
    commitFile(repo2, 'src/c.py', 'w = 3\n', 'feat: repo2 bob', '2026-03-03T10:00:00-05:00', 'Bob Peer', 'bob@example.com');

    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--root', dirA,
        '--root', repo1,
        '--root', dirB,
        '--exclude', 'skip-me',
        '--authors', 'Alice Lead,alice@example.com',
        '--out', dataSolo,
        '--privacy', 'strict',
        '--verify',
      ],
      { stdio: 'pipe' }
    );
    const soloTel = JSON.parse(fs.readFileSync(path.join(dataSolo, 'raw_telemetry.json'), 'utf8'));
    assert.equal(soloTel.workspace_inventory.roots_scanned_count, 3);
    assert.equal(soloTel.workspace_inventory.overlapping_checkouts_deduped, 1, 'Overlapping root must not double-count');
    assert.equal(soloTel.workspace_inventory.empty_checkouts, 1, 'Empty 0-commit repo must be handled gracefully');
    assert.equal(soloTel.layers.raw_all_repos.commits, 3, 'Raw commits must not double-count overlapping repo1 or include excluded repo');
    assert.equal(soloTel.layers.solo_and_agent_deduped.commits, 2, 'Solo mode counts only Alice commits');

    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--roots', `${dirA},${dirB}`,
        '--exclude', 'skip-me',
        '--all-authors',
        '--out', dataTeam,
        '--privacy', 'strict',
        '--verify',
      ],
      { stdio: 'pipe' }
    );
    const teamTel = JSON.parse(fs.readFileSync(path.join(dataTeam, 'raw_telemetry.json'), 'utf8'));
    assert.equal(teamTel.layers.solo_and_agent_deduped.author_mode, 'team');
    assert.equal(teamTel.layers.solo_and_agent_deduped.commits, 3, 'Team mode must include both Alice and Bob');
    assert.equal(teamTel.layers.solo_and_agent_deduped.unique_authors_count, 2);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('launchBrowser passes macOS keychain-safe flags (--use-mock-keychain, --password-store=basic, --metrics-recording-only)', async () => {
  const renderMod = await import(pathToFileURL(path.join(ROOT, 'engine', 'render_exports.mjs')).href);
  const invocations = [];
  const mockSpawn = (cmd, args, options) => {
    invocations.push({ cmd, args, options });
    const child = new EventEmitter();
    child.stderr = new EventEmitter();
    child.stdio = [null, null, null, new EventEmitter(), new EventEmitter()];
    child.exitCode = 0;
    child.killed = false;
    child.kill = () => {};
    return child;
  };

  renderMod.launchBrowser(
    { path: '/mock/Google Chrome', isHeadlessShell: false },
    '/tmp/pacemaker-profile-chrome',
    mockSpawn
  );
  renderMod.launchBrowser(
    { path: '/mock/chrome-headless-shell', isHeadlessShell: true },
    '/tmp/pacemaker-profile-shell',
    mockSpawn
  );

  assert.equal(invocations.length, 2);

  const [fullChrome, headlessShell] = invocations;
  assert.equal(fullChrome.cmd, '/mock/Google Chrome');
  assert.equal(fullChrome.options.env.HOME, '/tmp/pacemaker-profile-chrome');
  assert.ok(fullChrome.args.includes('--headless=new'), 'Full Chrome launch must include --headless=new');
  assert.ok(fullChrome.args.includes('--password-store=basic'), 'launchBrowser must include --password-store=basic');
  assert.ok(fullChrome.args.includes('--use-mock-keychain'), 'launchBrowser must include --use-mock-keychain');
  assert.ok(fullChrome.args.includes('--metrics-recording-only'), 'launchBrowser must include --metrics-recording-only');

  assert.equal(headlessShell.cmd, '/mock/chrome-headless-shell');
  assert.equal(headlessShell.options.env.HOME, '/tmp/pacemaker-profile-shell');
  assert.ok(!headlessShell.args.includes('--headless=new'), 'chrome-headless-shell should omit --headless=new');
  assert.ok(headlessShell.args.includes('--password-store=basic'), 'headless-shell launch must include --password-store=basic');
  assert.ok(headlessShell.args.includes('--use-mock-keychain'), 'headless-shell launch must include --use-mock-keychain');
  assert.ok(headlessShell.args.includes('--metrics-recording-only'), 'headless-shell launch must include --metrics-recording-only');
});

test('hybrid video_spec.mjs: procedural novelty, deterministic seeding, zero-purple & fail-closed privacy guardrails, and capable-model spec merge', async () => {
  const vs = await import(pathToFileURL(path.join(ROOT, 'engine', 'video_spec.mjs')).href);

  const mockStory = {
    meta: {
      style: 'personal',
      window_label: '2026 Annual Review',
      metrics_story_sha256: 'a'.repeat(64),
    },
    social_story: {
      headline: 'Night-Owl Systems Architect: My 2026 Habits, Wins & Blind Spots',
      subtitle: 'Peak flow 12 AM - 4 AM, 47% deep focus, 99.98% clean landings.',
      cards: Array.from({ length: 7 }, (_, i) => ({ slide: i + 1, id: `s${i + 1}` })),
    },
  };

  // 1. Deterministic seed produces identical spec; different seeds vary visual look
  const a1 = vs.generateVideoSpec(mockStory, { style: 'personal', seed: 'alpha-1' });
  const a2 = vs.generateVideoSpec(mockStory, { style: 'personal', seed: 'alpha-1' });
  assert.deepEqual(a1, a2, 'Same seed must produce deterministic video spec');
  assert.equal(a1.source, 'procedural-model-independent');
  assert.equal(a1.width, 1920);
  assert.equal(a1.height, 1080);

  const corpSpec = vs.generateVideoSpec(mockStory, { style: 'corporate', format: 'landscape', seed: 'corp-1' });
  assert.equal(corpSpec.palette.mode, 'light', 'Corporate default palette must be light-first');
  assert.equal(corpSpec.width, 1920);
  assert.equal(corpSpec.height, 1080);

  // 2. Zero-purple hue rejection
  assert.equal(vs.isPurpleHex('#8b5cf6'), true, 'Violet hex must be rejected');
  assert.equal(vs.isPurpleHex('#9b30ff'), true, 'Purple hex must be rejected');
  assert.equal(vs.isPurpleHex('#e8b36b'), false, 'Warm brass must pass');
  assert.equal(vs.isPurpleHex('#5eb2ab'), false, 'Teal must pass');

  // 3. Hybrid capable-model spec merge: accepts safe motifs & colors, rejects purple/hashes/status/home paths/FTE in personal
  const hybrid = vs.generateVideoSpec(mockStory, {
    style: 'personal',
    seed: 'hybrid-1',
    customSpec: {
      directorName: 'Capable Model Art Director',
      palette: {
        accent: '#8b5cf6', // purple -> MUST be rejected
        secondary: '#52b7a8', // safe teal -> accepted
      },
      backdrop: { type: 'topographic-contours', density: 1.3 },
      choreography: 'kinetic-punch',
      intro: {
        kicker: `Leaked ${'b'.repeat(64)} hash`, // hash -> MUST be rejected
        headline: 'My 2026 Builder Craft & 5x FTE Output', // FTE in personal -> scrubbed
        subline: `BURNOUT_RISK warning from ${['', 'Users', 'alice', 'dev'].join('/')}`, // status + home path -> rejected
      },
      motifs: [
        { type: 'ring', x: 0.85, y: 0.15, size: 0.3, opacity: 0.16, colorToken: 'accent' },
        { type: 'invalid-shape', x: 0.5, y: 0.5 },
      ],
    },
  });
  assert.equal(hybrid.source, 'hybrid-model-directed');
  assert.notEqual(hybrid.palette.accent, '#8b5cf6', 'Purple accent override must be blocked');
  assert.equal(hybrid.palette.secondary, '#52b7a8', 'Safe teal override should apply');
  assert.equal(hybrid.backdrop.type, 'topographic-contours');
  assert.equal(hybrid.choreography.id, 'kinetic-punch');
  assert.ok(!/\b[0-9a-f]{64}\b/i.test(hybrid.intro.kicker), '64-hex hash in intro kicker must be blocked');
  assert.ok(!/\bFTE\b/i.test(hybrid.intro.headline), 'FTE must be scrubbed in personal video spec');
  assert.ok(!hybrid.intro.subline.includes('BURNOUT_RISK'), 'Internal status words must be blocked');
  assert.ok(!/\/Users\/[A-Za-z0-9._-]+/.test(hybrid.intro.subline), 'Home paths must be blocked');
  assert.equal(hybrid.motifs.length, 1);
  assert.equal(hybrid.motifs[0].type, 'ring');
});

test('E2E hybrid animated video export (video.html + linkedin-video.mp4 + poster + privacy guard)', async () => {
  const renderMod = await import(pathToFileURL(path.join(ROOT, 'engine', 'render_exports.mjs')).href);
  let hasBrowser = false;
  try {
    renderMod.resolveBrowserBinary();
    hasBrowser = true;
  } catch {
    hasBrowser = false;
  }
  if (!hasBrowser) return;

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pacemaker-video-e2e-'));
  try {
    const repo = path.join(tmpDir, 'VideoTestApp');
    fs.mkdirSync(repo, { recursive: true });
    execFileSync('git', ['-C', repo, 'init', '-b', 'main'], { stdio: 'pipe' });
    commitFile(repo, 'src/core.py', 'def run(x):\n    return x * 2\n', 'feat: core engine', '2026-02-01T10:00:00-05:00');
    commitFile(repo, 'tests/test_core.py', 'def test_run():\n    assert True\n', 'test: verify core', '2026-02-02T14:00:00-05:00');

    const dataDir = path.join(tmpDir, 'data');
    const reportDir = path.join(tmpDir, 'report');
    const specPath = path.join(tmpDir, 'custom_video_spec.json');
    fs.writeFileSync(
      specPath,
      JSON.stringify({
        directorName: 'Test Hybrid Director',
        paletteId: 'cobalt-amber',
        backdrop: { type: 'orbital-telemetry', density: 1.1 },
        choreography: 'magazine-cut',
        motifs: [{ type: 'arc', x: 0.85, y: 0.18, size: 0.35, opacity: 0.16, colorToken: 'accent' }],
      })
    );

    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--root', repo,
        '--out', dataDir,
        '--authors', 'Jordan Dev,jordan@example.com',
        '--privacy', 'strict',
        '--verify',
      ],
      { stdio: 'pipe' }
    );
    const storyPath = path.join(dataDir, 'metrics_story.json');
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'compute_metrics.py'),
        '--telemetry', path.join(dataDir, 'raw_telemetry.json'),
        '--manifest', path.join(dataDir, 'repo_manifest.json'),
        '--out', storyPath,
        '--style', 'social',
      ],
      { stdio: 'pipe' }
    );

    const buildOut = JSON.parse(
      execFileSync(
        process.execPath,
        [
          path.join(ROOT, 'engine', 'build_report.mjs'),
          '--metrics', storyPath,
          '--out', reportDir,
          '--style', 'social',
          '--video-spec', specPath,
          '--video-format', 'landscape',
        ],
        { encoding: 'utf8' }
      )
    );
    assert.ok(buildOut.files.includes('video.html'));
    assert.ok(buildOut.files.includes('video_spec.json'));
    assert.equal(buildOut.video.source, 'hybrid-model-directed');
    assert.equal(buildOut.video.paletteId, 'cobalt-amber');
    assert.equal(buildOut.video.backdrop, 'orbital-telemetry');

    const exportOut = JSON.parse(
      execFileSync(
        process.execPath,
        [
          path.join(ROOT, 'engine', 'render_exports.mjs'),
          '--report-dir', reportDir,
          '--style', 'auto',
          '--include-video',
          '--video-duration-scale', '0.10',
        ],
        { encoding: 'utf8', timeout: 120000 }
      )
    );
    assert.equal(exportOut.status, 'PASS');
    assert.equal(exportOut.linkedin_video_verified, true);
    assert.ok(['mp4', 'webm'].includes(exportOut.linkedin_video_container));
    assert.equal(exportOut.console_errors_and_exceptions, 0);

    const videoAbs = path.join(reportDir, exportOut.linkedin_video_file);
    assert.ok(fs.existsSync(videoAbs), `Expected rendered video at ${videoAbs}`);
    const check = renderMod.inspectVideoBuffer(fs.readFileSync(videoAbs));
    assert.equal(check.valid, true, 'Rendered video must have valid MP4/WebM container header');
    assert.ok(check.size_bytes > 4096, `Rendered video should be non-trivial size, got ${check.size_bytes}`);
    assert.ok(fs.existsSync(path.join(reportDir, 'exports', 'video-poster.png')), 'video-poster.png must exist');

    // Privacy guard: local/private report refuses --include-video without --force-private-video
    const privData = path.join(tmpDir, 'priv-data');
    const privReport = path.join(tmpDir, 'priv-report');
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--root', repo,
        '--out', privData,
        '--authors', 'Jordan Dev,jordan@example.com',
        '--privacy', 'local',
        '--verify',
      ],
      { stdio: 'pipe' }
    );
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'compute_metrics.py'),
        '--telemetry', path.join(privData, 'raw_telemetry.json'),
        '--manifest', path.join(privData, 'repo_manifest.json'),
        '--out', path.join(privData, 'metrics_story.json'),
        '--style', 'personal',
      ],
      { stdio: 'pipe' }
    );
    execFileSync(
      process.execPath,
      [path.join(ROOT, 'engine', 'build_report.mjs'), '--metrics', path.join(privData, 'metrics_story.json'), '--out', privReport, '--style', 'personal'],
      { stdio: 'pipe' }
    );
    const privExport = JSON.parse(
      execFileSync(
        process.execPath,
        [path.join(ROOT, 'engine', 'render_exports.mjs'), '--report-dir', privReport, '--style', 'auto', '--include-video'],
        { encoding: 'utf8', timeout: 120000 }
      )
    );
    assert.equal(privExport.status, 'PASS');
    assert.equal(privExport.linkedin_video_verified, null);
    assert.match(String(privExport.linkedin_video_skipped_reason || ''), /public_share_safe=false/);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('zero personal home paths, non-fixture emails, or secret/key prefixes anywhere in tracked/shippable PaceMaker files', () => {
  const binaryExts = new Set(['.ico', '.png', '.jpg', '.jpeg', '.webp', '.woff', '.woff2', '.pdf', '.mp4', '.webm']);
  const homePathPatterns = [
    { label: 'macOS home path', re: /\/Users\/[A-Za-z0-9._-]+/g },
    { label: 'Linux home path', re: /\/home\/[A-Za-z0-9._-]+/g },
    { label: 'Windows home path', re: /[A-Za-z]:\\Users\\[A-Za-z0-9._-]+/g },
  ];
  const emailPattern = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
  const secretPatterns = [
    { label: 'GitHub classic token', re: /\bghp_[A-Za-z0-9]{10,}\b/g },
    { label: 'GitHub fine-grained PAT', re: /\bgithub_pat_[A-Za-z0-9_]{10,}\b/g },
    { label: 'API secret key prefix', re: /\bsk-[A-Za-z0-9_-]{16,}\b/g },
    { label: 'AWS access key', re: /\bAKIA[0-9A-Z]{16}\b/g },
    { label: 'PEM private key header', re: /-----BEGIN (?:RSA|EC|OPENSSH) PRIVATE KEY-----/g },
  ];

  const isAllowedFixtureEmail = (addr) => {
    const lower = addr.toLowerCase();
    return (
      lower.endsWith('@example.com') ||
      lower.endsWith('@example.org') ||
      lower.endsWith('@users.noreply.github.com') ||
      lower === 'noreply@anthropic.com'
    );
  };

  const allFiles = walkFiles(ROOT).filter((f) => !binaryExts.has(path.extname(f).toLowerCase()));
  const violations = [];

  for (const file of allFiles) {
    const rel = path.relative(ROOT, file);
    const text = fs.readFileSync(file, 'utf8');

    for (const { label, re } of homePathPatterns) {
      const matches = text.match(re);
      if (matches) {
        violations.push(`${rel} contains ${label}: ${matches[0]}`);
      }
    }

    const emails = text.match(emailPattern) || [];
    for (const em of emails) {
      if (!isAllowedFixtureEmail(em)) {
        violations.push(`${rel} contains non-fixture email: ${em}`);
      }
    }

    for (const { label, re } of secretPatterns) {
      const matches = text.match(re);
      if (matches) {
        violations.push(`${rel} contains ${label}`);
      }
    }
  }

  assert.deepEqual(violations, [], `Found privacy/PII/secret hygiene leaks:\n${violations.join('\n')}`);
});

test('persona & agent instruction files enforce Crew git commit trailer, bulleted commit notes, and explicit release notes', () => {
  const instructionFiles = [
    'AGENTS.md',
    'skills/pacemaker/SKILL.md',
    'agents/pacemaker.md',
    '.github/copilot-instructions.md',
    'rules/pacemaker.mdc',
    'SPEC.md',
  ];
  for (const rel of instructionFiles) {
    const content = fs.readFileSync(path.join(ROOT, rel), 'utf8');
    assert.ok(
      content.includes('Crew: PaceMaker <https://thecrewis.here/pacemaker>'),
      `${rel} must require Crew: PaceMaker trailer`
    );
    assert.ok(content.includes('CREW_GIT_TRAILERS=0'), `${rel} must document CREW_GIT_TRAILERS=0 opt-out`);
    assert.ok(content.includes('"gitTrailers": false'), `${rel} must document "gitTrailers": false opt-out`);
    assert.ok(content.includes('--generate-notes'), `${rel} must forbid bare --generate-notes releases`);
    assert.ok(content.includes("## What's Changed"), `${rel} must require ## What's Changed in release notes`);
  }

  const { rules } = require(path.join(ROOT, 'hooks', 'lib.js'));
  const activeRules = rules('full', 'carl');
  assert.ok(activeRules.includes('Crew: PaceMaker <https://thecrewis.here/pacemaker>'));
  assert.ok(activeRules.includes('CREW_GIT_TRAILERS=0'));
  assert.ok(activeRules.includes('--generate-notes'));
});

function decodeRgbaPng(buf) {
  const sig = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  assert.ok(buf.subarray(0, 8).equals(sig), 'Invalid PNG signature');
  let offset = 8;
  let width = 0;
  let height = 0;
  let bitDepth = 0;
  let colorType = 0;
  const idatChunks = [];
  while (offset + 12 <= buf.length) {
    const length = buf.readUInt32BE(offset);
    const type = buf.subarray(offset + 4, offset + 8).toString('ascii');
    const data = buf.subarray(offset + 8, offset + 8 + length);
    offset += 12 + length;
    if (type === 'IHDR') {
      width = data.readUInt32BE(0);
      height = data.readUInt32BE(4);
      bitDepth = data[8];
      colorType = data[9];
    } else if (type === 'IDAT') {
      idatChunks.push(data);
    } else if (type === 'IEND') {
      break;
    }
  }
  assert.equal(bitDepth, 8, 'Expected 8-bit PNG');
  assert.equal(colorType, 6, 'Expected RGBA (colorType 6) PNG');
  const raw = zlib.inflateSync(Buffer.concat(idatChunks));
  const bpp = 4;
  const stride = width * bpp;
  const pixels = Buffer.alloc(height * stride);
  const paeth = (a, b, c) => {
    const p = a + b - c;
    const pa = Math.abs(p - a);
    const pb = Math.abs(p - b);
    const pc = Math.abs(p - c);
    return pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
  };
  for (let y = 0; y < height; y++) {
    const filter = raw[y * (stride + 1)];
    const rowIn = y * (stride + 1) + 1;
    const rowOut = y * stride;
    for (let x = 0; x < stride; x++) {
      const val = raw[rowIn + x];
      const a = x >= bpp ? pixels[rowOut + x - bpp] : 0;
      const b = y > 0 ? pixels[rowOut - stride + x] : 0;
      const c = x >= bpp && y > 0 ? pixels[rowOut - stride + x - bpp] : 0;
      let recon = val;
      if (filter === 1) recon = (val + a) & 0xff;
      else if (filter === 2) recon = (val + b) & 0xff;
      else if (filter === 3) recon = (val + ((a + b) >> 1)) & 0xff;
      else if (filter === 4) recon = (val + paeth(a, b, c)) & 0xff;
      pixels[rowOut + x] = recon;
    }
  }
  const pixelAt = (x, y) => {
    const i = (y * width + x) * 4;
    return [pixels[i], pixels[i + 1], pixels[i + 2], pixels[i + 3]];
  };
  return { width, height, pixelAt };
}

test('canonical 512x512 serrated tax-stamp verification seals: Light-identity polarity, dual-variant twins, PNG/SVG parity & README links', () => {
  const assetsDir = path.join(ROOT, 'assets');
  assert.ok(fs.existsSync(path.join(ROOT, 'scripts', 'build-assets.py')), 'Missing scripts/build-assets.py');

  // Canonical die-cut sticker portraits exist with transparent corners
  for (const stickerName of ['carl-sticker.png', 'clara-sticker.png']) {
    const stickerPath = path.join(assetsDir, stickerName);
    assert.ok(fs.existsSync(stickerPath), `Missing ${stickerName}`);
    const decoded = decodeRgbaPng(fs.readFileSync(stickerPath));
    assert.equal(decoded.width, 1024, `${stickerName} width must be 1024`);
    assert.equal(decoded.height, 1024, `${stickerName} height must be 1024`);
    assert.equal(decoded.pixelAt(0, 0)[3], 0, `${stickerName} outer background must be transparent`);
  }

  const sealStems = [
    'seal',
    'seal-light',
    'seal-dark',
    'seal-carl',
    'seal-carl-light',
    'seal-carl-dark',
    'seal-clara',
    'seal-clara-light',
    'seal-clara-dark',
  ];

  const pngBytes = {};
  const svgTexts = {};

  for (const stem of sealStems) {
    const pngPath = path.join(assetsDir, `${stem}.png`);
    const svgPath = path.join(assetsDir, `${stem}.svg`);
    assert.ok(fs.existsSync(pngPath), `Missing assets/${stem}.png`);
    assert.ok(fs.existsSync(svgPath), `Missing assets/${stem}.svg`);

    const pBuf = fs.readFileSync(pngPath);
    const sTxt = fs.readFileSync(svgPath, 'utf8');
    pngBytes[stem] = pBuf;
    svgTexts[stem] = sTxt;

    // 1. Exact 512x512 RGBA PNG + transparent outer canvas outside serrated rosette
    const decoded = decodeRgbaPng(pBuf);
    assert.equal(decoded.width, 512, `${stem}.png must be 512px wide`);
    assert.equal(decoded.height, 512, `${stem}.png must be 512px tall`);
    for (const [cx, cy] of [[0, 0], [511, 0], [0, 511], [511, 511]]) {
      assert.equal(decoded.pixelAt(cx, cy)[3], 0, `${stem}.png corner (${cx},${cy}) must be transparent`);
    }

    // 2. Polarity-matched centerpiece medallion surface backdrop
    const [sr, sg, sb, sa] = decoded.pixelAt(140, 256);
    assert.equal(sa, 255, `${stem}.png medallion surface must be opaque`);
    const luma = 0.2126 * sr + 0.7152 * sg + 0.0722 * sb;
    if (stem.endsWith('-dark')) {
      assert.ok(luma < 60, `${stem}.png dark medallion surface should be dark (got luma ${luma.toFixed(1)})`);
    } else {
      assert.ok(luma > 200, `${stem}.png light medallion surface should be warm light parchment (got luma ${luma.toFixed(1)})`);
    }

    // 3. Exact PNG/SVG parity (viewBox 0 0 512 512, embedded PNG matches disk PNG byte-for-byte)
    assert.match(sTxt, /viewBox="0 0 512 512"/, `${stem}.svg must declare viewBox="0 0 512 512"`);
    assert.match(sTxt, /width="512"/, `${stem}.svg must declare width="512"`);
    assert.match(sTxt, /height="512"/, `${stem}.svg must declare height="512"`);
    const dataMatch = sTxt.match(/href="data:image\/png;base64,([A-Za-z0-9+/=]+)"/);
    assert.ok(dataMatch, `${stem}.svg must embed lossless PNG artwork`);
    const embedded = Buffer.from(dataMatch[1], 'base64');
    assert.ok(embedded.equals(pBuf), `${stem}.svg embedded PNG must match ${stem}.png byte-for-byte`);
  }

  // 4. Light-identity + Dual-variant polarity contract
  assert.ok(pngBytes['seal'].equals(pngBytes['seal-light']), 'seal.png must equal seal-light.png (Light-identity default)');
  assert.ok(pngBytes['seal'].equals(pngBytes['seal-carl']), 'seal.png must equal seal-carl.png (Carl default)');
  assert.ok(pngBytes['seal'].equals(pngBytes['seal-carl-light']), 'seal.png must equal seal-carl-light.png');
  assert.ok(pngBytes['seal-dark'].equals(pngBytes['seal-carl-dark']), 'seal-dark.png must equal seal-carl-dark.png');
  assert.ok(pngBytes['seal-clara'].equals(pngBytes['seal-clara-light']), 'seal-clara.png must equal seal-clara-light.png');
  assert.equal(svgTexts['seal'], svgTexts['seal-light'], 'seal.svg must equal seal-light.svg');
  assert.equal(svgTexts['seal'], svgTexts['seal-carl'], 'seal.svg must equal seal-carl.svg');
  assert.equal(svgTexts['seal-dark'], svgTexts['seal-carl-dark'], 'seal-dark.svg must equal seal-carl-dark.svg');
  assert.equal(svgTexts['seal-clara'], svgTexts['seal-clara-light'], 'seal-clara.svg must equal seal-clara-light.svg');
  assert.ok(!pngBytes['seal'].equals(pngBytes['seal-dark']), 'Light and dark seals must be distinct');
  assert.ok(!pngBytes['seal'].equals(pngBytes['seal-clara']), 'Carl and Clara seals must be distinct');

  // 5. README.md references adaptive <picture> dark/light 210x210 seals and updated 512x512 dimensions
  const readme = fs.readFileSync(path.join(ROOT, 'README.md'), 'utf8');
  assert.ok(readme.includes('srcset="assets/seal-dark.png"'), 'README must wire dark seal in <picture>');
  assert.ok(readme.includes('srcset="assets/seal.png"'), 'README must wire light default seal in <picture>');
  assert.ok(readme.includes('srcset="assets/seal-clara-dark.png"'), 'README must wire dark Clara seal in <picture>');
  assert.ok(readme.includes('srcset="assets/seal-clara.png"'), 'README must wire light Clara seal in <picture>');
  assert.ok(readme.includes('width="210" height="210"'), 'README seals must render at square 210x210');
  assert.ok(!readme.includes('`160×160` SVG'), 'README must not retain stale 160x160 seal dimensions');
});

test('Fleet Turn-Cap Alignment (CrewFlashMob v0.8.8): agent maxTurns stay >= floors and briefs contain no soft tool-call caps', () => {
  const FLASHMOB_HARD_MAX = 500;
  const READ_ONLY_FLOOR = 350;
  const agentsDir = path.join(ROOT, 'agents');
  const agentFiles = fs
    .readdirSync(agentsDir)
    .filter((name) => name.endsWith('.md'))
    .sort();
  assert.ok(agentFiles.length >= 2, `Expected >= 2 agent definitions in agents/, found ${agentFiles.length}`);

  const softToolCallCapRe =
    /\b(?:at most|max(?:imum)?|no more than|cap(?:ped)?\s+(?:at|of)|under|limit(?:ed)?\s+to)\s+\d+\s+tool[\s-]?calls?\b|<=\s*\d+\s+tool[\s-]?calls?\b/i;

  for (const file of agentFiles) {
    const rel = path.join('agents', file);
    const content = fs.readFileSync(path.join(agentsDir, file), 'utf8');
    const fmMatch = content.match(/^---\r?\n([\s\S]*?)\r?\n---/);
    assert.ok(fmMatch, `${rel} must start with YAML frontmatter`);
    const fm = fmMatch[1];

    const turnMatches = [...fm.matchAll(/^(maxTurns|max_turns)\s*:\s*(\d+)\s*$/gm)];
    assert.ok(turnMatches.length >= 1, `${rel} must declare maxTurns >= CrewFlashMob floor`);

    const isReadOnlyVerifier =
      /^permissionMode\s*:\s*plan\s*$/m.test(fm) ||
      /(?:auditor|reviewer|verifier)\.md$/i.test(file);
    const floor = isReadOnlyVerifier ? READ_ONLY_FLOOR : FLASHMOB_HARD_MAX;

    for (const [, key, rawVal] of turnMatches) {
      const val = Number(rawVal);
      assert.ok(
        Number.isFinite(val) && val >= floor,
        `${rel} ${key}=${val} is below CrewFlashMob v0.8.8 floor (${floor})`
      );
      assert.ok(
        val >= FLASHMOB_HARD_MAX,
        `${rel} ${key}=${val} must not undercut CrewFlashMob v0.8.8 hardMax ceiling (${FLASHMOB_HARD_MAX})`
      );
    }

    assert.ok(
      !softToolCallCapRe.test(content),
      `${rel} must not contain soft tool-call caps`
    );
  }

  const skillsDir = path.join(ROOT, 'skills');
  for (const ent of fs.readdirSync(skillsDir, { withFileTypes: true })) {
    if (!ent.isDirectory()) continue;
    const skillMd = path.join(skillsDir, ent.name, 'SKILL.md');
    if (!fs.existsSync(skillMd)) continue;
    const content = fs.readFileSync(skillMd, 'utf8');
    assert.ok(
      !softToolCallCapRe.test(content),
      `skills/${ent.name}/SKILL.md must not contain soft tool-call caps`
    );
  }
});

test('primary skill includes zero-bloat standalone Micro-Spark hook (<= 480 B) covering gate, when, how, wave 1/2, and SKILL.md budgets', () => {
  const skillPath = path.join(ROOT, 'skills', 'pacemaker', 'SKILL.md');
  const content = fs.readFileSync(skillPath, 'utf8');

  // (e) SKILL.md byte budget + disable-model-invocation: true + description <= 140 B
  const totalSkillBytes = Buffer.byteLength(content, 'utf8');
  assert.ok(
    totalSkillBytes <= 16384,
    `skills/pacemaker/SKILL.md total size must stay <= 16384 B (got ${totalSkillBytes} B)`
  );
  const fmMatch = content.match(/^---\r?\n([\s\S]*?)\r?\n---/);
  assert.ok(fmMatch, 'skills/pacemaker/SKILL.md must have YAML frontmatter');
  assert.match(
    fmMatch[1],
    /^disable-model-invocation:\s*true\s*$/m,
    'skills/pacemaker/SKILL.md must keep disable-model-invocation: true'
  );
  const descMatch = fmMatch[1].match(/^description:\s*(.+)$/m);
  assert.ok(descMatch, 'skills/pacemaker/SKILL.md must declare a single-line description');
  let descVal = descMatch[1].trim();
  assert.ok(!['>', '|', '>-', '|-'].includes(descVal), 'skills/pacemaker/SKILL.md description must be single-line');
  if ((descVal.startsWith('"') && descVal.endsWith('"')) || (descVal.startsWith("'") && descVal.endsWith("'"))) {
    descVal = descVal.slice(1, -1);
  }
  const descBytes = Buffer.byteLength(descVal, 'utf8');
  assert.ok(descBytes <= 140, `skills/pacemaker/SKILL.md description must stay <= 140 B (got ${descBytes} B)`);

  const sparkLines = content.split(/\r?\n/).filter((line) => /^\s*-\s+\*\*Micro-Spark\*\*:/.test(line));
  assert.equal(sparkLines.length, 1, 'skills/pacemaker/SKILL.md must define exactly one standalone Micro-Spark bullet');

  const hookLine = sparkLines[0];
  const hookBytes = Buffer.byteLength(`${hookLine}\n`, 'utf8');
  assert.ok(hookBytes <= 480, `Micro-Spark hook must stay <= 480 B (got ${hookBytes} B)`);

  // (a) Gate & zero-bloat skip conditions
  assert.ok(hookLine.includes('CREW_MICROSPARK!=off/0'), 'hook must document CREW_MICROSPARK!=off/0 env gate');
  assert.ok(hookLine.includes('CREW_MICROSPARK_STANDALONE!=0'), 'hook must document CREW_MICROSPARK_STANDALONE!=0 env gate');
  assert.ok(hookLine.includes('microspark.json'), 'hook must reference microspark.json config');
  assert.ok(hookLine.includes('personas.pacemaker'), 'hook must reference personas.pacemaker toggle');
  assert.match(hookLine, /0-tok\s+skip\s+if\s+off\/trivial\/no\s+CLI/i, 'hook must state 0-token skip for off/trivial/no CLI');

  // (b) PaceMaker standalone triggers (WHEN to use)
  assert.ok(hookLine.includes('roadmap sequencing'), 'hook must include roadmap sequencing trigger');
  assert.ok(hookLine.includes('de-risking large launches'), 'hook must include de-risking large launches trigger');
  assert.ok(hookLine.includes('slice ordering'), 'hook must include slice ordering trigger');

  // (c) SPARK_HYPOTHESIS | format & toggle command (HOW to use)
  assert.ok(
    hookLine.includes('crew-flashmob microspark persona-contract|toggle --persona pacemaker'),
    'hook must include canonical crew-flashmob microspark persona-contract|toggle --persona pacemaker command'
  );
  assert.ok(hookLine.includes('zero-tool'), 'hook must enforce zero-tool assumption check');
  assert.ok(hookLine.includes('20% slice->80% learning'), 'hook must include PaceMaker 20% slice->80% learning lens');
  assert.ok(hookLine.includes('reversible doors'), 'hook must include reversible doors lens');
  assert.match(hookLine, /\b1-3\b/, 'hook must bound output to 1-3 hypotheses');
  assert.ok(
    hookLine.includes('SPARK_HYPOTHESIS | id=SPK-## | breaks=A#|none | target= | hypothesis= | check='),
    'hook must include full canonical SPARK_HYPOTHESIS wire format'
  );

  // (d) Wave 1 & 2 eligibility
  assert.match(hookLine, /Wave\s*1\/2/i, 'hook must note Wave 1 & 2 eligibility');

  // Zero-bloat isolation: sub-skills must not duplicate the standalone Micro-Spark hook
  for (const subSkill of [
    'pacemaker-audit',
    'pacemaker-inflection',
    'pacemaker-report',
    'pacemaker-executive',
    'pacemaker-pulse',
  ]) {
    const subContent = fs.readFileSync(path.join(ROOT, 'skills', subSkill, 'SKILL.md'), 'utf8');
    assert.ok(
      !/Micro-Spark/i.test(subContent),
      `skills/${subSkill}/SKILL.md must stay zero-bloat and not duplicate the Micro-Spark hook`
    );
  }
});

test('graph-aware SKILL.md files bootstrap missing .crew/graph.json without skip-before-build and require GRAPH-ABSENT disclosure', () => {
  const graphSkills = [
    { name: 'pacemaker', maxBytes: 16384 },
    { name: 'pacemaker-audit', maxBytes: 8192 },
    { name: 'pacemaker-inflection', maxBytes: 8192 },
  ];

  for (const { name, maxBytes } of graphSkills) {
    const rel = `skills/${name}/SKILL.md`;
    const content = fs.readFileSync(path.join(ROOT, rel), 'utf8');
    const bytes = Buffer.byteLength(content, 'utf8');
    assert.ok(bytes <= maxBytes, `${rel} exceeded byte budget (${bytes} B > ${maxBytes} B)`);

    // Frontmatter zero-bloat guardrails
    const fmMatch = content.match(/^---\r?\n([\s\S]*?)\r?\n---/);
    assert.ok(fmMatch, `${rel} must contain YAML frontmatter`);
    assert.match(fmMatch[1], /^disable-model-invocation:\s*true\s*$/m, `${rel} must keep disable-model-invocation: true`);
    const descMatch = fmMatch[1].match(/^description:\s*(.+)$/m);
    assert.ok(descMatch, `${rel} must declare single-line description`);
    let descVal = descMatch[1].trim();
    if ((descVal.startsWith('"') && descVal.endsWith('"')) || (descVal.startsWith("'") && descVal.endsWith("'"))) {
      descVal = descVal.slice(1, -1);
    }
    assert.ok(Buffer.byteLength(descVal, 'utf8') <= 140, `${rel} description must stay <= 140 B`);

    // No self-defeating skip-before-build check on missing .crew/graph.json
    assert.ok(
      !/test\s+-f\s+\.crew\/graph\.json/i.test(content),
      `${rel} must not contain self-defeating "test -f .crew/graph.json" skip-before-build gate`
    );
    assert.ok(
      !/defer\s+(?:graph\s+)?rebuilds\s+to\s+`?crew-flashmob graph refresh`?/i.test(content),
      `${rel} must bootstrap via crew-flashmob graph build rather than deferring to refresh`
    );

    // Bootstrap gate + ownership handoff + explicit GRAPH-ABSENT disclosure
    assert.ok(content.includes('CREW_GRAPH_NAVIGATION_MODE!=disabled'), `${rel} must gate on CREW_GRAPH_NAVIGATION_MODE!=disabled`);
    assert.ok(content.includes('command -v crew-graph'), `${rel} must probe command -v crew-graph`);
    assert.ok(content.includes('crew-flashmob graph build'), `${rel} must bootstrap via crew-flashmob graph build when owned by crew-flashmob`);
    assert.ok(
      content.includes('crew-graph build --json --owner pacemaker --respect-owner'),
      `${rel} must include solo crew-graph bootstrap command`
    );
    assert.ok(
      content.includes('GRAPH-ABSENT: no reachability/sink analysis (reason=<...>)'),
      `${rel} must require explicit 1-line GRAPH-ABSENT disclosure`
    );
  }
});
