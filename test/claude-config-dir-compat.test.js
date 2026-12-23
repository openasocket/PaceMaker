'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const ROOT = path.resolve(__dirname, '..');
const {
  CLAUDE_DEFAULT_IMPORT_LINE,
  CLAUDE_BRIDGE_START,
  CLAUDE_BRIDGE_END,
  discoverClaudeConfigRoots,
  syncClaudeProfileMdHygiene,
  parseCliArgs,
  syncAllHarnesses,
} = require('../scripts/install-all');
const { detectHipster, detectNeckBeard } = require('../hooks/lib');

function makeTempDir(prefix) {
  return fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), prefix)));
}

test('1. Multi-profile ~/.claude-* auto-discovery syncs all valid non-symlink profiles and skips non-profiles & symlinks', () => {
  const tmpHome = makeTempDir('pacemaker-claude-multi-');
  try {
    const defaultRoot = path.join(tmpHome, '.claude');
    const fycRoot = path.join(tmpHome, '.claude-fyc');
    const iquintRoot = path.join(tmpHome, '.claude-iquint');
    const emptyDir = path.join(tmpHome, '.claude-empty');
    const outsideDir = path.join(tmpHome, 'outside-target');
    const symlinkProfile = path.join(tmpHome, '.claude-evil');

    fs.mkdirSync(defaultRoot, { recursive: true });
    fs.writeFileSync(path.join(defaultRoot, 'settings.json'), '{}\n', 'utf8');
    fs.mkdirSync(fycRoot, { recursive: true });
    fs.writeFileSync(path.join(fycRoot, 'settings.json'), '{}\n', 'utf8');
    fs.mkdirSync(path.join(iquintRoot, 'projects'), { recursive: true });
    fs.mkdirSync(emptyDir, { recursive: true });
    fs.mkdirSync(outsideDir, { recursive: true });
    fs.writeFileSync(path.join(outsideDir, 'settings.json'), '{"sentinel":true}\n', 'utf8');
    fs.symlinkSync(outsideDir, symlinkProfile);

    const isoEnv = {
      HOME: tmpHome,
      USERPROFILE: tmpHome,
      PATH: '',
      CREW_CONFIG_DIR: path.join(tmpHome, '.config', 'crew'),
    };

    const discovered = discoverClaudeConfigRoots(tmpHome, isoEnv, null);
    assert.deepEqual(discovered, [defaultRoot, fycRoot, iquintRoot]);

    // Dry-run reports all 3 discovered profiles without writing files
    const dryReport = syncAllHarnesses({
      home: tmpHome,
      env: isoEnv,
      harnesses: ['claude'],
      dryRun: true,
      noPull: true,
    });
    const dryClaude = dryReport.results.find((r) => r.id === 'claude');
    assert.equal(dryClaude.detected, true);
    assert.deepEqual(dryClaude.profiles, ['.claude', '.claude-fyc', '.claude-iquint']);
    assert.ok(dryClaude.action.includes('across 3 profiles'));
    assert.equal(fs.existsSync(path.join(fycRoot, 'plugins')), false);

    // Live sync populates every valid profile and leaves non-profile & symlinked targets untouched
    const report = syncAllHarnesses({
      home: tmpHome,
      env: isoEnv,
      harnesses: ['claude'],
      noPull: true,
    });
    const claudeRes = report.results.find((r) => r.id === 'claude');
    assert.equal(claudeRes.detected, true);
    assert.deepEqual(claudeRes.profiles, ['.claude', '.claude-fyc', '.claude-iquint']);

    for (const root of [defaultRoot, fycRoot, iquintRoot]) {
      const settings = JSON.parse(fs.readFileSync(path.join(root, 'settings.json'), 'utf8'));
      assert.equal(settings.enabledPlugins['pacemaker@pacemaker'], true);
      const installed = JSON.parse(
        fs.readFileSync(path.join(root, 'plugins', 'installed_plugins.json'), 'utf8')
      );
      assert.equal(installed.plugins['pacemaker@pacemaker'][0].version, report.version);
      assert.ok(
        fs.existsSync(
          path.join(root, 'plugins', 'cache', 'pacemaker', 'pacemaker', report.version, 'skills', 'pacemaker', 'SKILL.md')
        )
      );
    }

    assert.equal(fs.existsSync(path.join(emptyDir, 'plugins')), false, 'non-profile .claude-empty must be ignored');
    assert.equal(fs.existsSync(path.join(outsideDir, 'plugins')), false, 'symlinked .claude-evil target must not be touched');
    assert.equal(
      JSON.parse(fs.readFileSync(path.join(outsideDir, 'settings.json'), 'utf8')).sentinel,
      true
    );
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test('2. Explicit CLAUDE_CONFIG_DIR targets only that root and fails closed on symlink roots or symlink CLAUDE.md', () => {
  const tmpHome = makeTempDir('pacemaker-claude-explicit-');
  try {
    const defaultRoot = path.join(tmpHome, '.claude');
    const fycRoot = path.join(tmpHome, '.claude-fyc');
    const iquintRoot = path.join(tmpHome, '.claude-iquint');
    for (const root of [defaultRoot, fycRoot, iquintRoot]) {
      fs.mkdirSync(root, { recursive: true });
      fs.writeFileSync(path.join(root, 'settings.json'), '{}\n', 'utf8');
    }

    const explicitEnv = {
      HOME: tmpHome,
      USERPROFILE: tmpHome,
      PATH: '',
      CLAUDE_CONFIG_DIR: fycRoot,
      CREW_CONFIG_DIR: path.join(tmpHome, '.config', 'crew'),
    };

    const report = syncAllHarnesses({
      home: tmpHome,
      env: explicitEnv,
      harnesses: ['claude'],
      noPull: true,
    });
    const claudeRes = report.results.find((r) => r.id === 'claude');
    assert.equal(claudeRes.detected, true);
    assert.deepEqual(claudeRes.profiles, ['.claude-fyc']);

    assert.ok(fs.existsSync(path.join(fycRoot, 'plugins', 'installed_plugins.json')));
    assert.equal(fs.existsSync(path.join(defaultRoot, 'plugins')), false, 'default ~/.claude must remain untouched');
    assert.equal(fs.existsSync(path.join(iquintRoot, 'plugins')), false, 'sibling ~/.claude-iquint must remain untouched');

    // Explicit CLAUDE_CONFIG_DIR pointing to a symlink must fail closed
    const outsideDir = path.join(tmpHome, 'outside-dir');
    const symlinkRoot = path.join(tmpHome, '.claude-symlinked');
    fs.mkdirSync(outsideDir, { recursive: true });
    fs.symlinkSync(outsideDir, symlinkRoot);

    assert.throws(
      () =>
        syncAllHarnesses({
          home: tmpHome,
          env: { ...explicitEnv, CLAUDE_CONFIG_DIR: symlinkRoot },
          harnesses: ['claude'],
          noPull: true,
        }),
      /Refused symlink at Claude config root/
    );
    assert.equal(fs.existsSync(path.join(outsideDir, 'plugins')), false);

    // Secondary profile with symlinked CLAUDE.md fails closed BEFORE mutating disk
    const sentinel = path.join(tmpHome, 'outside-secret.txt');
    fs.writeFileSync(sentinel, 'KEEP_INTACT', 'utf8');
    fs.writeFileSync(path.join(defaultRoot, 'CLAUDE.md'), '# Global\n', 'utf8');
    const badSecRoot = path.join(tmpHome, '.claude-bad-md');
    fs.mkdirSync(badSecRoot, { recursive: true });
    fs.symlinkSync(sentinel, path.join(badSecRoot, 'CLAUDE.md'));

    assert.throws(
      () =>
        syncAllHarnesses({
          home: tmpHome,
          env: { ...explicitEnv, CLAUDE_CONFIG_DIR: badSecRoot },
          harnesses: ['claude'],
          noPull: true,
        }),
      /Refused symlink at Claude CLAUDE\.md/
    );
    assert.equal(fs.readFileSync(sentinel, 'utf8'), 'KEEP_INTACT');
    assert.equal(fs.existsSync(path.join(badSecRoot, 'plugins')), false, 'must fail before mutating disk');
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test('3. Zero-bloat CLAUDE.md hygiene links @~/.claude/CLAUDE.md, strips duplicate bridges, respects CREW_CLAUDE_NO_IMPORT=1', () => {
  const tmpHome = makeTempDir('pacemaker-claude-md-hygiene-');
  try {
    const defaultRoot = path.join(tmpHome, '.claude');
    const fycRoot = path.join(tmpHome, '.claude-fyc');
    const isoRoot = path.join(tmpHome, '.claude-iso');
    for (const root of [defaultRoot, fycRoot, isoRoot]) {
      fs.mkdirSync(root, { recursive: true });
      fs.writeFileSync(path.join(root, 'settings.json'), '{}\n', 'utf8');
    }

    const baseEnv = {
      HOME: tmpHome,
      USERPROFILE: tmpHome,
      PATH: '',
      CREW_CONFIG_DIR: path.join(tmpHome, '.config', 'crew'),
    };

    // Case A: When primary ~/.claude/CLAUDE.md does not exist, neither primary nor secondary CLAUDE.md is created
    syncAllHarnesses({ home: tmpHome, env: baseEnv, harnesses: ['claude'], noPull: true });
    assert.equal(fs.existsSync(path.join(defaultRoot, 'CLAUDE.md')), false);
    assert.equal(fs.existsSync(path.join(fycRoot, 'CLAUDE.md')), false);

    // Case B: Primary ~/.claude/CLAUDE.md has user rules + Crew standby bridge; secondary has profile note + duplicate bridge
    const primaryOriginal = [
      '## Global Rule',
      'Keep responses concise.',
      '',
      CLAUDE_BRIDGE_START,
      'Standby persona instructions.',
      CLAUDE_BRIDGE_END,
      '',
    ].join('\n');
    fs.writeFileSync(path.join(defaultRoot, 'CLAUDE.md'), primaryOriginal, 'utf8');
    fs.writeFileSync(
      path.join(fycRoot, 'CLAUDE.md'),
      `Profile-specific note.\n\n${CLAUDE_BRIDGE_START}\nstale duplicate bridge\n${CLAUDE_BRIDGE_END}\n`,
      'utf8'
    );

    syncAllHarnesses({ home: tmpHome, env: baseEnv, harnesses: ['claude'], noPull: true });

    // Primary CLAUDE.md is never modified or bloated by PaceMaker
    assert.equal(fs.readFileSync(path.join(defaultRoot, 'CLAUDE.md'), 'utf8'), primaryOriginal);

    // Secondary profile links @~/.claude/CLAUDE.md, keeps profile note, and strips duplicate bridge
    const fycMd = fs.readFileSync(path.join(fycRoot, 'CLAUDE.md'), 'utf8');
    assert.ok(fycMd.startsWith(`${CLAUDE_DEFAULT_IMPORT_LINE}\n`));
    assert.ok(fycMd.includes('Profile-specific note.'));
    assert.equal(fycMd.includes(CLAUDE_BRIDGE_START), false, 'duplicate bridge block must be stripped');

    // Empty secondary profile gets minimal @~/.claude/CLAUDE.md line only
    const isoMd = fs.readFileSync(path.join(isoRoot, 'CLAUDE.md'), 'utf8');
    assert.equal(isoMd, `${CLAUDE_DEFAULT_IMPORT_LINE}\n`);

    // Strictly idempotent on second run
    const secondPass = syncClaudeProfileMdHygiene(fycRoot, tmpHome, tmpHome, baseEnv);
    assert.equal(secondPass.changed, false);
    assert.equal(secondPass.inheritedDefaultClaudeMd, true);

    // Case C: CREW_CLAUDE_NO_IMPORT=1 opts out cleanly
    const optOutRoot = path.join(tmpHome, '.claude-optout');
    fs.mkdirSync(optOutRoot, { recursive: true });
    fs.writeFileSync(path.join(optOutRoot, 'settings.json'), '{}\n', 'utf8');
    const optOutOriginal = 'Isolated profile only.\n';
    fs.writeFileSync(path.join(optOutRoot, 'CLAUDE.md'), optOutOriginal, 'utf8');

    syncAllHarnesses({
      home: tmpHome,
      env: { ...baseEnv, CLAUDE_CONFIG_DIR: optOutRoot, CREW_CLAUDE_NO_IMPORT: '1' },
      harnesses: ['claude'],
      noPull: true,
    });
    assert.equal(fs.readFileSync(path.join(optOutRoot, 'CLAUDE.md'), 'utf8'), optOutOriginal);
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test('4. --no-hooks, CREW_MANAGED_INSTALL=1, and disable-model-invocation: true invariants hold', () => {
  const parsed = parseCliArgs(['--no-hooks', '--harness=claude,cursor']);
  assert.equal(parsed.noHooks, true);

  // All 6 bundled skills retain disable-model-invocation: true
  const skillsDir = path.join(ROOT, 'skills');
  const skillNames = fs.readdirSync(skillsDir).filter((n) => fs.statSync(path.join(skillsDir, n)).isDirectory());
  assert.equal(skillNames.length, 6);
  for (const name of skillNames) {
    const content = fs.readFileSync(path.join(skillsDir, name, 'SKILL.md'), 'utf8');
    assert.match(content, /^disable-model-invocation:\s*true$/m, `${name}/SKILL.md must keep disable-model-invocation: true`);
  }

  const tmpHome = makeTempDir('pacemaker-managed-nohooks-');
  try {
    const claudeRoot = path.join(tmpHome, '.claude');
    const cursorRoot = path.join(tmpHome, '.cursor');
    fs.mkdirSync(claudeRoot, { recursive: true });
    fs.mkdirSync(cursorRoot, { recursive: true });
    fs.writeFileSync(path.join(claudeRoot, 'settings.json'), '{}\n', 'utf8');

    const managedEnv = {
      HOME: tmpHome,
      USERPROFILE: tmpHome,
      PATH: '',
      CREW_CONFIG_DIR: path.join(tmpHome, '.config', 'crew'),
      CREW_MANAGED_INSTALL: '1',
    };

    const report = syncAllHarnesses({
      home: tmpHome,
      env: managedEnv,
      harnesses: ['claude', 'cursor'],
      noPull: true,
    });
    assert.equal(report.noHooks, true);

    // Claude cache/installed_plugins synced, but enabledPlugins stays false (managed lazy mode)
    const claudeSettings = JSON.parse(fs.readFileSync(path.join(claudeRoot, 'settings.json'), 'utf8'));
    assert.equal(claudeSettings.enabledPlugins['pacemaker@pacemaker'], false);
    assert.ok(fs.existsSync(path.join(claudeRoot, 'plugins', 'cache', 'pacemaker', 'pacemaker', report.version)));

    // Cursor plugin/skills/agents/rules synced, but hooks.json is NOT written in --no-hooks / managed mode
    assert.ok(fs.existsSync(path.join(cursorRoot, 'skills', 'pacemaker', 'SKILL.md')));
    assert.equal(fs.existsSync(path.join(cursorRoot, 'hooks.json')), false);
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test('5. hooks/lib.js and engine/build_report.mjs resolve CLAUDE_CONFIG_DIR first with safe read-only fallback to ~/.claude', async () => {
  const { detectHipster: detectHipsterEsm } = await import(
    pathToFileURL(path.join(ROOT, 'engine', 'build_report.mjs')).href
  );

  const tmpHome = makeTempDir('pacemaker-claude-fallback-');
  try {
    const defaultRoot = path.join(tmpHome, '.claude');
    const secondaryRoot = path.join(tmpHome, '.claude-iquint');
    fs.mkdirSync(path.join(defaultRoot, 'plugins', 'cache', 'neckbeard'), { recursive: true });
    fs.mkdirSync(path.join(defaultRoot, 'plugins', 'cache', 'hipster'), { recursive: true });
    fs.mkdirSync(path.join(secondaryRoot, 'plugins', 'cache', 'hipster'), { recursive: true });

    const env = {
      HOME: tmpHome,
      USERPROFILE: tmpHome,
      CLAUDE_CONFIG_DIR: secondaryRoot,
      CREW_CONFIG_DIR: path.join(tmpHome, '.config', 'crew'),
    };

    // Hipster exists in both -> secondary CLAUDE_CONFIG_DIR takes priority
    const hHook = detectHipster(env, tmpHome);
    assert.equal(hHook.installed, true);
    assert.equal(hHook.paths[0], path.join(secondaryRoot, 'plugins', 'cache', 'hipster'));
    assert.ok(hHook.paths.includes(path.join(defaultRoot, 'plugins', 'cache', 'hipster')));

    const hEsm = detectHipsterEsm(env, tmpHome);
    assert.equal(hEsm.installed, true);
    assert.equal(hEsm.paths[0], path.join(secondaryRoot, 'plugins', 'cache', 'hipster'));

    // NeckBeard missing in secondaryRoot -> falls back safely to ~/.claude
    const nbHook = detectNeckBeard(env, tmpHome);
    assert.equal(nbHook.installed, true);
    assert.equal(nbHook.paths[0], path.join(defaultRoot, 'plugins', 'cache', 'neckbeard'));

    // Remove hipster from secondaryRoot -> engine/build_report.mjs falls back read-only to ~/.claude
    fs.rmSync(path.join(secondaryRoot, 'plugins', 'cache', 'hipster'), { recursive: true, force: true });
    const hEsmFallback = detectHipsterEsm(env, tmpHome);
    assert.equal(hEsmFallback.installed, true);
    assert.equal(hEsmFallback.paths[0], path.join(defaultRoot, 'plugins', 'cache', 'hipster'));

    // Symlinked cache entries are ignored safely (never followed)
    const decoyDir = path.join(tmpHome, 'decoy');
    fs.mkdirSync(decoyDir, { recursive: true });
    fs.rmSync(path.join(defaultRoot, 'plugins', 'cache', 'hipster'), { recursive: true, force: true });
    fs.symlinkSync(decoyDir, path.join(secondaryRoot, 'plugins', 'cache', 'hipster'));

    assert.equal(detectHipster(env, tmpHome).installed, false);
    assert.equal(detectHipsterEsm(env, tmpHome).installed, false);
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test('6. CI workflow targets Node 24 LTS and drops deprecated Node 18', () => {
  const ciText = fs.readFileSync(path.join(ROOT, '.github', 'workflows', 'ci.yml'), 'utf8');
  assert.match(ciText, /node-version:\s*\['20',\s*'22',\s*'24'\]/);
  assert.equal(ciText.includes("'18'"), false, 'deprecated Node 18 must be removed from CI matrix');
});
