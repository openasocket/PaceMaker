'use strict';

// Cross-platform Cursor IDE & Cursor CLI (`cursor-cli`) sync helper (scripts/cursor-sync.js).
// Zero external dependencies, zero shell interpolation, fail-closed recursive symlink checks,
// atomic staged copies + wx temp writes, and idempotent multi-persona merging into hooks.json.

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {
  assertNotSymlinkIfExists,
  assertNoAncestorSymlinks,
  assertNoSymlinksInTree,
  lstatExists,
  resolveStopDir,
  readRegularFileBounded,
  writeFileAtomic,
  copyTreeStaged,
} = require('./fs-safe');

const MAX_CONFIG_BYTES = 1024 * 1024;

const CURSOR_EVENTS = [
  { event: 'sessionStart' },
  { event: 'subagentStart' },
  { event: 'beforeSubmitPrompt' },
  { event: 'preToolUse', matcher: 'Write|Edit|MultiEdit|StrReplace|Shell|Bash' },
];

function createSyncFilter(srcRoot) {
  const resolvedSrc = path.resolve(srcRoot);
  return function syncFilter(srcPath) {
    if (path.basename(srcPath) === '.DS_Store') return false;
    const rel = path.relative(resolvedSrc, srcPath);
    if (!rel) return true;
    const norm = rel.split(path.sep).join('/');
    if (norm === '.github/workflows' || norm.startsWith('.github/workflows/')) return false;
    return true;
  };
}

function resolveCursorRoot(home, env = process.env) {
  if (env && env.CURSOR_CONFIG_DIR && String(env.CURSOR_CONFIG_DIR).trim()) {
    return path.resolve(String(env.CURSOR_CONFIG_DIR).trim());
  }
  return path.join(home || os.homedir(), '.cursor');
}

function resolveCursorCliRoot(home, env = process.env) {
  if (env && env.CURSOR_CLI_CONFIG_DIR && String(env.CURSOR_CLI_CONFIG_DIR).trim()) {
    return path.resolve(String(env.CURSOR_CLI_CONFIG_DIR).trim());
  }
  if (env && env.CURSOR_CONFIG_DIR && String(env.CURSOR_CONFIG_DIR).trim()) {
    return path.resolve(String(env.CURSOR_CONFIG_DIR).trim());
  }
  return path.join(home || os.homedir(), '.cursor');
}

function searchDirsForCursor(env = process.env) {
  const isWin = process.platform === 'win32';
  const home = (env && (env.HOME || env.USERPROFILE)) || os.homedir();
  const pathSep = isWin ? ';' : ':';
  const rawDirs = ((env && env.PATH) || '').split(pathSep).filter(Boolean);
  const extraDirs = isWin
    ? [
        path.join(home, 'AppData', 'Local', 'Programs', 'cursor', 'resources', 'app', 'bin'),
        path.join(home, '.local', 'bin'),
      ]
    : [
        path.join(home, '.local', 'bin'),
        '/opt/homebrew/bin',
        '/usr/local/bin',
      ];
  return [...new Set([...rawDirs, ...extraDirs])];
}

function findFirstBinary(names, env = process.env) {
  const dirs = searchDirsForCursor(env);
  for (const dir of dirs) {
    for (const name of names) {
      const candidate = path.join(dir, name);
      try {
        if (fs.statSync(candidate).isFile()) return candidate;
      } catch {
        // continue
      }
    }
  }
  return null;
}

function findCursorBinary(env = process.env) {
  const isWin = process.platform === 'win32';
  const names = isWin ? ['cursor.cmd', 'cursor.exe'] : ['cursor'];
  return findFirstBinary(names, env);
}

function findCursorCliBinary(env = process.env) {
  const isWin = process.platform === 'win32';
  const names = isWin
    ? ['cursor-agent.cmd', 'cursor-agent.exe', 'cursor-cli.cmd', 'cursor-cli.exe', 'agent.cmd', 'agent.exe']
    : ['cursor-agent', 'cursor-cli', 'agent'];
  return findFirstBinary(names, env);
}

function mergeCursorHooksJson(existing, pluginId, pluginDir) {
  const base = existing && typeof existing === 'object' && !Array.isArray(existing) ? { ...existing } : {};
  base.version = 1;
  const hooks = base.hooks && typeof base.hooks === 'object' && !Array.isArray(base.hooks)
    ? { ...base.hooks }
    : {};
  const adapterPath = path.join(pluginDir, 'hooks', 'cursor-adapter.js');
  if (/["\x00-\x1f\x7f]/.test(adapterPath)) {
    throw new Error(`Unsafe Cursor adapter path: contains quote or control character (${adapterPath})`);
  }
  const marker = `/${pluginId}/hooks/cursor-adapter.js`;
  const winMarker = `\\${pluginId}\\hooks\\cursor-adapter.js`;

  for (const spec of CURSOR_EVENTS) {
    const prev = Array.isArray(hooks[spec.event]) ? hooks[spec.event] : [];
    const filtered = prev.filter((item) => {
      if (!item || typeof item !== 'object') return true;
      const cmd = String(item.command || '');
      return !cmd.includes(marker) && !cmd.includes(winMarker) && item._crewPersona !== pluginId;
    });
    const entry = {
      command: `node "${adapterPath}" ${spec.event}`,
      timeout: 10,
    };
    if (spec.matcher) entry.matcher = spec.matcher;
    filtered.push(entry);
    hooks[spec.event] = filtered;
  }

  base.hooks = hooks;
  return base;
}

function syncCursorRootTree({ rootDir, cursorRoot, pluginId, syncItems = [], stopDir = null, noHooks = false }) {
  assertNoAncestorSymlinks(cursorRoot, 'cursor root', stopDir);
  const rootSt = assertNotSymlinkIfExists(cursorRoot, 'cursor root');
  if (rootSt && !rootSt.isDirectory()) {
    throw new Error(`Invalid cursor root: expected directory (${cursorRoot})`);
  }
  fs.mkdirSync(cursorRoot, { recursive: true });

  const pluginsDir = path.join(cursorRoot, 'plugins');
  const pluginDest = path.join(pluginsDir, pluginId);
  assertNoAncestorSymlinks(pluginDest, 'cursor plugin dir', stopDir);
  assertNotSymlinkIfExists(pluginsDir, 'cursor plugins dir');

  const items = syncItems.length > 0
    ? syncItems
    : ['AGENTS.md', 'README.md', 'SPEC.md', 'package.json', 'crew-persona.json', '.cursor-plugin', 'rules', 'skills', 'agents', 'hooks', 'engine'];

  copyTreeStaged(rootDir, pluginDest, {
    items,
    filter: createSyncFilter(rootDir),
    label: 'cursor plugin dir',
    stopDir,
  });

  // Sync skills into <cursorRoot>/skills/<skill-name> via staged copy (rejects nested symlinks)
  const srcSkills = path.join(rootDir, 'skills');
  if (fs.existsSync(srcSkills)) {
    const destSkills = path.join(cursorRoot, 'skills');
    assertNoAncestorSymlinks(destSkills, 'cursor skills dir', stopDir);
    const destSkillsSt = assertNotSymlinkIfExists(destSkills, 'cursor skills dir');
    if (destSkillsSt && !destSkillsSt.isDirectory()) {
      throw new Error(`Invalid cursor skills dir: expected directory (${destSkills})`);
    }
    fs.mkdirSync(destSkills, { recursive: true });
    for (const ent of fs.readdirSync(srcSkills, { withFileTypes: true })) {
      if (!ent.isDirectory()) continue;
      if (!fs.existsSync(path.join(srcSkills, ent.name, 'SKILL.md'))) continue;
      const target = path.join(destSkills, ent.name);
      copyTreeStaged(path.join(srcSkills, ent.name), target, {
        filter: createSyncFilter(path.join(srcSkills, ent.name)),
        label: `cursor skill dir (${ent.name})`,
        stopDir,
      });
    }
  }

  // Sync agents into <cursorRoot>/agents/
  const srcAgents = path.join(rootDir, 'agents');
  if (fs.existsSync(srcAgents)) {
    const destAgents = path.join(cursorRoot, 'agents');
    assertNoAncestorSymlinks(destAgents, 'cursor agents dir', stopDir);
    const destAgentsSt = assertNotSymlinkIfExists(destAgents, 'cursor agents dir');
    if (destAgentsSt && !destAgentsSt.isDirectory()) {
      throw new Error(`Invalid cursor agents dir: expected directory (${destAgents})`);
    }
    fs.mkdirSync(destAgents, { recursive: true });
    for (const ent of fs.readdirSync(srcAgents, { withFileTypes: true })) {
      if (!ent.isFile() || !ent.name.endsWith('.md')) continue;
      const target = path.join(destAgents, ent.name);
      const content = fs.readFileSync(path.join(srcAgents, ent.name), 'utf8');
      writeFileAtomic(target, content, 0o600, `cursor agent file (${ent.name})`, stopDir);
    }
  }

  // Sync Cursor MDC rules into <cursorRoot>/rules/<pluginId>.mdc
  const srcRules = path.join(rootDir, 'rules');
  if (fs.existsSync(srcRules)) {
    const destRules = path.join(cursorRoot, 'rules');
    assertNoAncestorSymlinks(destRules, 'cursor rules dir', stopDir);
    const destRulesSt = assertNotSymlinkIfExists(destRules, 'cursor rules dir');
    if (destRulesSt && !destRulesSt.isDirectory()) {
      throw new Error(`Invalid cursor rules dir: expected directory (${destRules})`);
    }
    fs.mkdirSync(destRules, { recursive: true });
    for (const ent of fs.readdirSync(srcRules, { withFileTypes: true })) {
      if (!ent.isFile() || !ent.name.endsWith('.mdc')) continue;
      const target = path.join(destRules, ent.name);
      const content = fs.readFileSync(path.join(srcRules, ent.name), 'utf8');
      writeFileAtomic(target, content, 0o600, `cursor rule file (${ent.name})`, stopDir);
    }
  }

  // Idempotently merge hooks into <cursorRoot>/hooks.json (atomic wx + randomBytes + cleanup)
  if (!noHooks) {
    const hooksFile = path.join(cursorRoot, 'hooks.json');
    assertNoAncestorSymlinks(hooksFile, 'cursor hooks.json', stopDir);
    const hooksSt = assertNotSymlinkIfExists(hooksFile, 'cursor hooks.json');
    let existingHooks = {};
    if (hooksSt) {
      const rawHooks = readRegularFileBounded(hooksFile, MAX_CONFIG_BYTES, 'cursor hooks.json', stopDir);
      const parsed = JSON.parse(rawHooks);
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('Invalid cursor hooks.json: root must be a JSON object');
      }
      existingHooks = parsed;
    }
    const mergedHooks = mergeCursorHooksJson(existingHooks, pluginId, pluginDest);
    writeFileAtomic(hooksFile, JSON.stringify(mergedHooks, null, 2) + '\n', 0o600, 'cursor hooks.json', stopDir);
  }

  return { pluginDest, copiedCount: items.length };
}

function syncCursorHarness({ rootDir, pluginId, version, env = process.env, home, dryRun = false, noHooks = false, syncItems = [] }) {
  const resolvedHome = home || (env && (env.HOME || env.USERPROFILE)) || os.homedir();
  const cursorRoot = resolveCursorRoot(resolvedHome, env);
  const binPath = findCursorBinary(env);
  const hasDir = lstatExists(cursorRoot);

  if (!binPath && !hasDir) {
    return {
      harness: 'Cursor IDE',
      id: 'cursor',
      detected: false,
      status: 'skipped',
      pruned: [],
      targets: [],
      copiedCount: 0,
      action: 'skipped (not installed)',
    };
  }

  if (dryRun) {
    return {
      harness: 'Cursor IDE',
      id: 'cursor',
      detected: true,
      binary: binPath || cursorRoot,
      status: 'would-sync',
      pruned: [],
      targets: [cursorRoot],
      copiedCount: 0,
      action: `would sync plugin, rules, skills, agents & hooks -> v${version}`,
    };
  }

  const stopDir = resolveStopDir(cursorRoot, resolvedHome);
  const { pluginDest, copiedCount } = syncCursorRootTree({ rootDir, cursorRoot, pluginId, syncItems, stopDir, noHooks });
  return {
    harness: 'Cursor IDE',
    id: 'cursor',
    detected: true,
    binary: binPath || cursorRoot,
    status: 'synced',
    pruned: [],
    targets: [pluginDest],
    copiedCount,
    action: noHooks
      ? `synced plugin, rules, skills & agents (hooks skipped) -> v${version}`
      : `synced plugin, rules, skills, agents & hooks -> v${version}`,
  };
}

function syncCursorCliHarness({ rootDir, pluginId, version, env = process.env, home, dryRun = false, noHooks = false, syncItems = [] }) {
  const resolvedHome = home || (env && (env.HOME || env.USERPROFILE)) || os.homedir();
  const cliRoot = resolveCursorCliRoot(resolvedHome, env);
  const binPath = findCursorCliBinary(env);
  const hasExplicitEnv = Boolean(env && env.CURSOR_CLI_CONFIG_DIR && String(env.CURSOR_CLI_CONFIG_DIR).trim());
  const hasDir = lstatExists(cliRoot);

  if (!binPath && !hasExplicitEnv && !hasDir) {
    return {
      harness: 'Cursor CLI (cursor-cli)',
      id: 'cursor-cli',
      detected: false,
      status: 'skipped',
      pruned: [],
      targets: [],
      copiedCount: 0,
      action: 'skipped (cursor-agent / cursor-cli / agent not installed)',
    };
  }

  if (dryRun) {
    return {
      harness: 'Cursor CLI (cursor-cli)',
      id: 'cursor-cli',
      detected: true,
      binary: binPath || cliRoot,
      configDir: cliRoot,
      status: 'would-sync',
      pruned: [],
      targets: [cliRoot],
      copiedCount: 0,
      action: `would sync skills, agents, rules & hooks.json to ${cliRoot} -> v${version}`,
    };
  }

  const stopDir = resolveStopDir(cliRoot, resolvedHome);
  const { pluginDest, copiedCount } = syncCursorRootTree({ rootDir, cursorRoot: cliRoot, pluginId, syncItems, stopDir, noHooks });
  return {
    harness: 'Cursor CLI (cursor-cli)',
    id: 'cursor-cli',
    detected: true,
    binary: binPath || cliRoot,
    configDir: cliRoot,
    status: 'synced',
    pruned: [],
    targets: [pluginDest],
    copiedCount,
    action: noHooks
      ? `synced skills, agents & rules (hooks skipped) to ${cliRoot} -> v${version}`
      : `synced skills, agents, rules & hooks.json to ${cliRoot} -> v${version}`,
  };
}

module.exports = {
  CURSOR_EVENTS,
  assertNoSymlinksInTree,
  resolveCursorRoot,
  resolveCursorCliRoot,
  findCursorBinary,
  findCursorCliBinary,
  mergeCursorHooksJson,
  syncCursorHarness,
  syncCursorCliHarness,
};
