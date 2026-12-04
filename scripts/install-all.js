#!/usr/bin/env node
'use strict';

/**
 * PaceMaker (Cadence Carl / Cadence Clara) Cross-Platform Hermetic 10-Harness Installer & Updater
 *
 * Zero external dependencies (Node >=18 built-ins only; Windows, macOS, Linux).
 * Auto-discovers and syncs across all 10 compatible AI coding harnesses without clobbering siblings:
 *   1. Claude Code            (~/.claude/plugins + known_marketplaces/installed_plugins/settings.json)
 *   2. OpenAI Codex           (~/.codex/plugins/cache/pacemaker/pacemaker/<ver> + config.toml)
 *   3. Grok CLI               (~/.grok/installed-plugins + registry.json + config.toml)
 *   4. Antigravity CLI        (~/.gemini/config/plugins/pacemaker, default 1x skills mode)
 *   5. Gemini CLI             (~/.gemini/extensions/pacemaker)
 *   6. GitHub Copilot CLI     (~/.copilot/plugins/pacemaker or copilot CLI)
 *   7. Pi / Oh My Pi          (~/.pi/agent/extensions/pacemaker or pi install)
 *   8. OpenCode / Kilo Code   (~/.config/opencode/plugins/pacemaker.mjs)
 *   9. Cursor IDE             (~/.cursor/plugins/pacemaker + skills/agents/rules/hooks.json)
 *  10. Cursor CLI (cursor-cli)(cursor-agent / cursor-cli / agent -> CURSOR_CLI_CONFIG_DIR or ~/.cursor)
 */

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const {
  syncCursorHarness,
  syncCursorCliHarness,
  mergeCursorHooksJson,
} = require('./cursor-sync');
const {
  normalizeAntigravityMode,
  resolveAntigravityMode,
  applyAntigravityPluginMode,
  syncAntigravityGlobalRule,
} = require('./antigravity-mode');
const { hasForbiddenDescriptorContent } = require('../hooks/lib');

const ROOT = path.resolve(__dirname, '..');
const PLUGIN_ID = 'pacemaker';
const REPO_SLUG = 'pacemaker-crew/PaceMaker';
const REPO_URL = 'https://github.com/pacemaker-crew/PaceMaker';
const REPO_GIT_URL = 'https://github.com/pacemaker-crew/PaceMaker.git';

const SYNC_ITEMS = [
  'AGENTS.md',
  'README.md',
  'SPEC.md',
  'LICENSE',
  'crew-persona.json',
  'package.json',
  'plugin.json',
  'gemini-extension.json',
  '.claude-plugin',
  '.codex-plugin',
  '.cursor-plugin',
  '.github',
  '.grok-plugin',
  '.opencode',
  'pi-extension',
  'rules',
  'agents',
  'skills',
  'hooks',
  'engine',
];

const HARNESS_IDS = Object.freeze([
  'claude',
  'codex',
  'grok',
  'antigravity',
  'gemini',
  'copilot',
  'pi',
  'opencode',
  'cursor',
  'cursor-cli',
]);

const HARNESS_ALIASES = Object.freeze({
  claude: 'claude',
  'claude-code': 'claude',
  codex: 'codex',
  'openai-codex': 'codex',
  grok: 'grok',
  'grok-cli': 'grok',
  antigravity: 'antigravity',
  'antigravity-cli': 'antigravity',
  agy: 'antigravity',
  gemini: 'gemini',
  'gemini-cli': 'gemini',
  copilot: 'copilot',
  'github-copilot-cli': 'copilot',
  pi: 'pi',
  omp: 'pi',
  opencode: 'opencode',
  kilo: 'opencode',
  cursor: 'cursor',
  'cursor-ide': 'cursor',
  'cursor-cli': 'cursor-cli',
  'cursor-agent': 'cursor-cli',
  agent: 'cursor-cli',
});

const SAFE_PLUGIN_ID_RE = /^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$/;
const SAFE_VERSION_RE = /^[0-9A-Za-z][0-9A-Za-z._-]{0,63}$/;
const MAX_DESCRIPTOR_BYTES = 32768;
const MAX_PRESENCE_LINE_BYTES = 4096;
let atomicNonce = 0;

function readCurrentVersion(rootDir = ROOT) {
  try {
    const pkg = JSON.parse(fs.readFileSync(path.join(rootDir, 'package.json'), 'utf8'));
    const raw = typeof pkg?.version === 'string' ? pkg.version.trim() : '';
    if (raw && SAFE_VERSION_RE.test(raw)) return raw;
  } catch {
    // fallback
  }
  return '0.4.1';
}

function getHomeDir(env = process.env) {
  return (env && (env.HOME || env.USERPROFILE)) || os.homedir();
}

function resolveCrewConfigDir(env = process.env, homeOverride = null) {
  const raw = env && typeof env.CREW_CONFIG_DIR === 'string' ? env.CREW_CONFIG_DIR.trim() : '';
  if (raw) return path.resolve(raw);
  return path.join(homeOverride || getHomeDir(env), '.config', 'crew');
}

function assertNotSymlink(targetPath, label = 'path') {
  try {
    const st = fs.lstatSync(targetPath);
    if (st.isSymbolicLink()) throw new Error(`Refused symlink ${label}: ${targetPath}`);
  } catch (err) {
    if (err && err.code === 'ENOENT') return;
    throw err;
  }
}

function writeFileAtomic(filePath, content, mode = 0o600) {
  assertNotSymlink(filePath, 'target file');
  fs.mkdirSync(path.dirname(filePath), { recursive: true, mode: 0o700 });
  const tmpFile = `${filePath}.${process.pid}.${Date.now()}-${++atomicNonce}.tmp`;
  try {
    fs.writeFileSync(tmpFile, content, { encoding: 'utf8', mode, flag: 'wx' });
    fs.renameSync(tmpFile, filePath);
  } catch (err) {
    try {
      if (fs.existsSync(tmpFile)) fs.unlinkSync(tmpFile);
    } catch {
      // ignore
    }
    throw err;
  }
}

function findBinaryOnPath(binaryName, env = process.env) {
  if (!binaryName || typeof binaryName !== 'string') return null;
  const isWin = process.platform === 'win32';
  const home = getHomeDir(env);
  const pathSep = isWin ? ';' : ':';
  const rawDirs = ((env && env.PATH) || '').split(pathSep).filter(Boolean);
  const extraDirs = isWin
    ? [path.join(home, '.local', 'bin'), path.join(home, '.grok', 'bin')]
    : [path.join(home, '.local', 'bin'), path.join(home, '.grok', 'bin'), '/opt/homebrew/bin', '/usr/local/bin'];
  const dirs = [...new Set([...rawDirs, ...extraDirs])];
  const exts = isWin ? ['.exe', '.cmd', '.bat'] : [''];

  for (const dir of dirs) {
    for (const ext of exts) {
      const candidate = path.join(dir, isWin ? `${binaryName}${ext}` : binaryName);
      try {
        if (fs.statSync(candidate).isFile()) return candidate;
      } catch {
        // continue
      }
    }
  }
  return null;
}

function copyTreeFiltered(srcDir, destDir) {
  fs.mkdirSync(destDir, { recursive: true });
  for (const item of SYNC_ITEMS) {
    const srcPath = path.join(srcDir, item);
    if (!fs.existsSync(srcPath)) continue;
    fs.cpSync(srcPath, path.join(destDir, item), { recursive: true, force: true });
  }
}

function runCliSafe(binPath, args, env = process.env, timeoutMs = 15000, cwd = ROOT) {
  const res = spawnSync(binPath, args, {
    cwd: cwd || ROOT,
    env: { ...(env || process.env), GIT_CONFIG_NOSYSTEM: '1' },
    encoding: 'utf8',
    timeout: timeoutMs,
    shell: false,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  return {
    ok: res.status === 0,
    status: res.status ?? -1,
    stdout: String(res.stdout || '').trim(),
    stderr: String(res.stderr || '').trim(),
  };
}

function readAndValidatePersonaManifest(rootDir = ROOT) {
  const manifestPath = path.join(rootDir, 'crew-persona.json');
  const st = fs.lstatSync(manifestPath);
  if (st.isSymbolicLink() || !st.isFile() || st.size === 0 || st.size > MAX_DESCRIPTOR_BYTES) {
    throw new Error(`Invalid crew-persona.json at ${manifestPath}`);
  }
  const raw = fs.readFileSync(manifestPath, 'utf8');
  if (hasForbiddenDescriptorContent(raw)) {
    throw new Error('Invalid crew-persona.json: forbidden local path or secret detected');
  }
  const manifest = JSON.parse(raw);
  if (manifest.id !== PLUGIN_ID || manifest.storeFile !== `.${PLUGIN_ID}.json`) {
    throw new Error(`Invalid crew-persona.json id/storeFile for ${PLUGIN_ID}`);
  }
  return manifest;
}

function registerPersonaPresence({ rootDir = ROOT, env = process.env, home = null, dryRun = false } = {}) {
  const manifest = readAndValidatePersonaManifest(rootDir);
  const crewConfigDir = resolveCrewConfigDir(env, home);
  const registryDir = path.join(crewConfigDir, 'registry');
  const descriptorPath = path.join(registryDir, 'personas', `${manifest.id}.json`);
  const presencePath = path.join(registryDir, 'presence.jsonl');

  if (dryRun) {
    return {
      registered: false,
      dryRun: true,
      id: manifest.id,
      descriptorPath,
      presencePath,
      action: `would register ${descriptorPath} and append presence to ${presencePath}`,
    };
  }

  writeFileAtomic(descriptorPath, JSON.stringify(manifest, null, 2) + '\n', 0o600);
  const evt = {
    tsIso: new Date().toISOString(),
    event: 'installed',
    id: manifest.id,
    handle: manifest.handle,
    version: manifest.version,
    pipelinePriority: manifest.pipelinePriority,
    storeFile: manifest.storeFile,
  };
  const line = `${JSON.stringify(evt).replace(/[\r\n]+/g, ' ')}\n`;
  if (Buffer.byteLength(line, 'utf8') >= MAX_PRESENCE_LINE_BYTES) {
    throw new Error('Presence line exceeds 4096 bytes');
  }
  fs.mkdirSync(registryDir, { recursive: true, mode: 0o700 });
  fs.appendFileSync(presencePath, line, { encoding: 'utf8', mode: 0o600 });
  return {
    registered: true,
    dryRun: false,
    id: manifest.id,
    descriptorPath,
    presencePath,
    action: `registered ${descriptorPath} and appended presence to ${presencePath}`,
  };
}

function mergeGrokEnabledPluginsToml(tomlContent, pluginId = PLUGIN_ID) {
  if (!SAFE_PLUGIN_ID_RE.test(pluginId)) throw new Error(`Invalid pluginId: ${pluginId}`);
  const text = String(tomlContent || '').replace(/\r\n/g, '\n');
  if (!/^\[plugins\]\s*$/m.test(text)) {
    const prefix = text.trimEnd();
    return `${prefix ? `${prefix}\n\n` : ''}[plugins]\nenabled = ["${pluginId}"]\n`;
  }
  const existing = new Set([pluginId]);
  const m = text.match(/\[plugins\][\s\S]*?enabled\s*=\s*\[([\s\S]*?)\]/);
  if (m) {
    for (const tok of m[1].matchAll(/["']([a-z0-9-]+)["']/g)) {
      existing.add(tok[1]);
    }
    const replacement = `enabled = [${[...existing].map((x) => `"${x}"`).join(', ')}]`;
    return text.replace(/enabled\s*=\s*\[[\s\S]*?\]/, replacement).trimEnd() + '\n';
  }
  return text.replace(/^\[plugins\]\s*$/m, `[plugins]\nenabled = ["${pluginId}"]`).trimEnd() + '\n';
}

function syncClaudeCode(binPath, home, version, opts) {
  const claudeRoot = (opts.env && opts.env.CLAUDE_CONFIG_DIR) || path.join(home, '.claude');
  const hasDir = fs.existsSync(claudeRoot);
  if (!binPath && !hasDir) {
    return { id: 'claude', harness: 'Claude Code', detected: false, action: 'skipped (not installed)' };
  }
  if (opts.dryRun) {
    return {
      id: 'claude',
      harness: 'Claude Code',
      detected: true,
      binary: binPath || claudeRoot,
      action: `would sync v${version} and merge settings.json`,
    };
  }
  const pluginsRoot = path.join(claudeRoot, 'plugins');
  const mpDir = path.join(pluginsRoot, 'marketplaces', PLUGIN_ID);
  const cacheDir = path.join(pluginsRoot, 'cache', PLUGIN_ID, PLUGIN_ID, version);
  copyTreeFiltered(ROOT, mpDir);
  copyTreeFiltered(ROOT, cacheDir);

  const settingsFile = path.join(claudeRoot, 'settings.json');
  try {
    const s = fs.existsSync(settingsFile) ? JSON.parse(fs.readFileSync(settingsFile, 'utf8')) : {};
    s.enabledPlugins = s.enabledPlugins || {};
    s.enabledPlugins[`${PLUGIN_ID}@${PLUGIN_ID}`] = true;
    s.extraKnownMarketplaces = s.extraKnownMarketplaces || {};
    s.extraKnownMarketplaces[PLUGIN_ID] = { source: { source: 'github', repo: REPO_SLUG } };
    writeFileAtomic(settingsFile, JSON.stringify(s, null, 2) + '\n', 0o600);
  } catch {
    // preserve unreadable settings
  }

  return {
    id: 'claude',
    harness: 'Claude Code',
    detected: true,
    binary: binPath || claudeRoot,
    action: `cache synced -> v${version}`,
  };
}

function syncCodex(binPath, home, version, opts) {
  const codexRoot = (opts.env && opts.env.CODEX_HOME) || path.join(home, '.codex');
  const hasDir = fs.existsSync(codexRoot);
  if (!binPath && !hasDir) {
    return { id: 'codex', harness: 'OpenAI Codex', detected: false, action: 'skipped (not installed)' };
  }
  if (opts.dryRun) {
    return {
      id: 'codex',
      harness: 'OpenAI Codex',
      detected: true,
      binary: binPath || codexRoot,
      action: `would sync v${version} and merge config.toml`,
    };
  }
  const cacheDir = path.join(codexRoot, 'plugins', 'cache', PLUGIN_ID, PLUGIN_ID, version);
  copyTreeFiltered(ROOT, cacheDir);
  const configToml = path.join(codexRoot, 'config.toml');
  try {
    let toml = fs.existsSync(configToml) ? fs.readFileSync(configToml, 'utf8') : '';
    if (!toml.includes(`[marketplaces.${PLUGIN_ID}]`)) {
      toml = `${toml.trimEnd() ? `${toml.trimEnd()}\n\n` : ''}[marketplaces.${PLUGIN_ID}]\nsource_type = "git"\nsource = "${REPO_GIT_URL}"\n`;
    }
    if (!toml.includes(`[plugins."${PLUGIN_ID}@${PLUGIN_ID}"]`)) {
      toml = `${toml.trimEnd()}\n\n[plugins."${PLUGIN_ID}@${PLUGIN_ID}"]\nenabled = true\n`;
    }
    writeFileAtomic(configToml, toml.trimEnd() + '\n', 0o600);
  } catch {
    // ignore
  }
  return {
    id: 'codex',
    harness: 'OpenAI Codex',
    detected: true,
    binary: binPath || codexRoot,
    action: `cache synced -> v${version}`,
  };
}

function syncGrok(binPath, home, version, opts) {
  const grokRoot = path.join(home, '.grok');
  const hasDir = fs.existsSync(grokRoot);
  if (!binPath && !hasDir) {
    return { id: 'grok', harness: 'Grok CLI', detected: false, action: 'skipped (not installed)' };
  }
  if (opts.dryRun) {
    return {
      id: 'grok',
      harness: 'Grok CLI',
      detected: true,
      binary: binPath || grokRoot,
      action: `would sync v${version} and merge config.toml`,
    };
  }
  const targetDir = path.join(grokRoot, 'installed-plugins', `${PLUGIN_ID}-local`);
  copyTreeFiltered(ROOT, targetDir);
  const cfgFile = path.join(grokRoot, 'config.toml');
  const raw = fs.existsSync(cfgFile) ? fs.readFileSync(cfgFile, 'utf8') : '';
  writeFileAtomic(cfgFile, mergeGrokEnabledPluginsToml(raw, PLUGIN_ID), 0o600);
  return {
    id: 'grok',
    harness: 'Grok CLI',
    detected: true,
    binary: binPath || grokRoot,
    action: `synced ${PLUGIN_ID}-local -> v${version}`,
  };
}

function syncAntigravity(binPath, home, version, opts) {
  const agyPluginsRoot = path.join(home, '.gemini', 'config', 'plugins');
  const agyPluginDir = path.join(agyPluginsRoot, PLUGIN_ID);
  const antigravityMode = resolveAntigravityMode(opts, opts.env);
  const hasDir = fs.existsSync(agyPluginsRoot);
  if (!binPath && !hasDir) {
    return { id: 'antigravity', harness: 'Antigravity CLI', detected: false, action: 'skipped (not installed)' };
  }
  if (opts.dryRun) {
    return {
      id: 'antigravity',
      harness: 'Antigravity CLI',
      detected: true,
      binary: binPath || agyPluginDir,
      antigravityMode,
      action: `would sync ~/.gemini/config/plugins/${PLUGIN_ID} -> v${version} (mode=${antigravityMode})`,
    };
  }
  copyTreeFiltered(ROOT, agyPluginDir);
  applyAntigravityPluginMode(agyPluginDir, antigravityMode);
  syncAntigravityGlobalRule(home, antigravityMode);
  return {
    id: 'antigravity',
    harness: 'Antigravity CLI',
    detected: true,
    binary: binPath || agyPluginDir,
    antigravityMode,
    action: `synced ~/.gemini/config/plugins/${PLUGIN_ID} -> v${version} · mode=${antigravityMode}`,
  };
}

function syncGeminiCli(binPath, home, version, opts) {
  const extRoot = path.join(home, '.gemini', 'extensions');
  const extDir = path.join(extRoot, PLUGIN_ID);
  const hasDir = fs.existsSync(extRoot);
  if (!binPath && !hasDir) {
    return { id: 'gemini', harness: 'Gemini CLI', detected: false, action: 'skipped (not installed)' };
  }
  if (opts.dryRun) {
    return {
      id: 'gemini',
      harness: 'Gemini CLI',
      detected: true,
      binary: binPath || extDir,
      action: `would sync ~/.gemini/extensions/${PLUGIN_ID} -> v${version}`,
    };
  }
  copyTreeFiltered(ROOT, extDir);
  return {
    id: 'gemini',
    harness: 'Gemini CLI',
    detected: true,
    binary: binPath || extDir,
    action: `synced ~/.gemini/extensions/${PLUGIN_ID} -> v${version}`,
  };
}

function syncCopilotCli(binPath, home, version, opts) {
  const copilotDir = path.join(home, '.copilot');
  const hasDir = fs.existsSync(copilotDir);
  if (!binPath && !hasDir) {
    return { id: 'copilot', harness: 'GitHub Copilot CLI', detected: false, action: 'skipped (not installed)' };
  }
  if (opts.dryRun) {
    return {
      id: 'copilot',
      harness: 'GitHub Copilot CLI',
      detected: true,
      binary: binPath || copilotDir,
      action: `would sync ~/.copilot/plugins/${PLUGIN_ID} -> v${version}`,
    };
  }
  if (binPath && !opts.noPull) {
    runCliSafe(binPath, ['plugin', 'marketplace', 'add', REPO_SLUG], opts.env);
  }
  copyTreeFiltered(ROOT, path.join(copilotDir, 'plugins', PLUGIN_ID));
  return {
    id: 'copilot',
    harness: 'GitHub Copilot CLI',
    detected: true,
    binary: binPath || copilotDir,
    action: `synced ~/.copilot/plugins/${PLUGIN_ID} -> v${version}`,
  };
}

function syncPi(bins, home, version, opts) {
  const piBin = bins.pi || bins.omp;
  const piExtDir = path.join(home, '.pi', 'agent', 'extensions');
  const ompExtDir = path.join(home, '.omp', 'agent', 'extensions');
  const hasDir = fs.existsSync(piExtDir) || fs.existsSync(ompExtDir);
  if (!piBin && !hasDir) {
    return { id: 'pi', harness: 'Pi / Oh My Pi', detected: false, action: 'skipped (not installed)' };
  }
  if (opts.dryRun) {
    return {
      id: 'pi',
      harness: 'Pi / Oh My Pi',
      detected: true,
      binary: piBin || (fs.existsSync(piExtDir) ? piExtDir : ompExtDir),
      action: `would sync pi-extension -> v${version}`,
    };
  }
  if (fs.existsSync(piExtDir)) copyTreeFiltered(ROOT, path.join(piExtDir, PLUGIN_ID));
  if (fs.existsSync(ompExtDir)) copyTreeFiltered(ROOT, path.join(ompExtDir, PLUGIN_ID));
  return {
    id: 'pi',
    harness: 'Pi / Oh My Pi',
    detected: true,
    binary: piBin || piExtDir,
    action: `synced pi-extension -> v${version}`,
  };
}

function syncOpenCode(bins, home, version, opts) {
  const ocBin = bins.opencode || bins.kilo;
  const ocRoot = path.join(home, '.config', 'opencode');
  const ocPluginsDir = path.join(ocRoot, 'plugins');
  const hasDir = fs.existsSync(ocRoot);
  if (!ocBin && !hasDir) {
    return { id: 'opencode', harness: 'OpenCode / Kilo Code', detected: false, action: 'skipped (not installed)' };
  }
  if (opts.dryRun) {
    return {
      id: 'opencode',
      harness: 'OpenCode / Kilo Code',
      detected: true,
      binary: ocBin || ocPluginsDir,
      action: `would sync ~/.config/opencode/plugins/${PLUGIN_ID}.mjs -> v${version}`,
    };
  }
  copyTreeFiltered(ROOT, path.join(ocRoot, PLUGIN_ID));
  fs.mkdirSync(ocPluginsDir, { recursive: true });
  const shim = [
    '// PaceMaker (Cadence Carl / Cadence Clara) OpenCode / Kilo Code plugin entrypoint.',
    `export * from '../${PLUGIN_ID}/.opencode/plugins/${PLUGIN_ID}.mjs';`,
    `export { default } from '../${PLUGIN_ID}/.opencode/plugins/${PLUGIN_ID}.mjs';`,
    '',
  ].join('\n');
  writeFileAtomic(path.join(ocPluginsDir, `${PLUGIN_ID}.mjs`), shim, 0o600);
  return {
    id: 'opencode',
    harness: 'OpenCode / Kilo Code',
    detected: true,
    binary: ocBin || ocPluginsDir,
    action: `synced ~/.config/opencode/plugins/${PLUGIN_ID}.mjs -> v${version}`,
  };
}

function parseOnlyFilter(raw, flagName = '--harness') {
  if (typeof raw !== 'string' || !raw.trim()) {
    throw new Error(`Invalid ${flagName} value: expected one or more of ${HARNESS_IDS.join(', ')}`);
  }
  const rawParts = raw.split(',');
  if (rawParts.some((s) => !s.trim())) {
    throw new Error(`Invalid ${flagName} value: empty harness entry in "${raw.slice(0, 80)}"`);
  }
  const parts = rawParts.map((s) => s.trim().toLowerCase());
  const resolved = new Set();
  for (const part of parts) {
    const mapped = HARNESS_ALIASES[part];
    if (!mapped) {
      throw new Error(`Unknown harness in ${flagName}: "${part}". Valid: ${HARNESS_IDS.join(', ')}`);
    }
    resolved.add(mapped);
  }
  return resolved;
}

function mergeSelectedHarnesses(targetSet, parsedSet) {
  const next = targetSet instanceof Set ? targetSet : new Set();
  for (const id of parsedSet) next.add(id);
  return next;
}

function parseCliArgs(argv = []) {
  const opts = {
    help: false,
    dryRun: false,
    json: false,
    noPull: false,
    only: null,
    harnesses: null,
    antigravityMode: undefined,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--help' || arg === '-h') opts.help = true;
    else if (arg === '--dry-run') opts.dryRun = true;
    else if (arg === '--json') opts.json = true;
    else if (arg === '--no-pull') opts.noPull = true;
    else if (
      arg === '--harness' ||
      arg === '--harnesses' ||
      arg === '--only' ||
      arg.startsWith('--harness=') ||
      arg.startsWith('--harnesses=') ||
      arg.startsWith('--only=')
    ) {
      const eqIdx = arg.indexOf('=');
      const flagName = eqIdx !== -1 ? arg.slice(0, eqIdx) : arg;
      const rawVal = eqIdx !== -1 ? arg.slice(eqIdx + 1) : argv[++i];
      const parsed = parseOnlyFilter(rawVal, flagName);
      opts.only = mergeSelectedHarnesses(opts.only, parsed);
      opts.harnesses = [...opts.only];
    } else if (arg === '--antigravity-skills') opts.antigravityMode = 'skills';
    else if (arg === '--antigravity-agents') opts.antigravityMode = 'agents';
    else if (arg.startsWith('--antigravity-mode=')) {
      opts.antigravityMode = normalizeAntigravityMode(arg.slice('--antigravity-mode='.length), '--antigravity-mode', {
        requireValue: true,
      });
    } else {
      throw new Error(`Unknown installer option: ${String(arg).slice(0, 80)}`);
    }
  }
  return opts;
}

function resolveHarnessFilter(options = {}) {
  let selected = null;
  for (const [key, flagName] of [
    ['harnesses', '--harness'],
    ['only', '--only'],
  ]) {
    const val = options[key];
    if (val === undefined || val === null) continue;
    let parsed;
    if (val instanceof Set) {
      if (val.size === 0) throw new Error(`Invalid ${flagName} value: expected one or more of ${HARNESS_IDS.join(', ')}`);
      parsed = parseOnlyFilter([...val].join(','), flagName);
    } else if (Array.isArray(val)) {
      parsed = parseOnlyFilter(val.join(','), flagName);
    } else if (typeof val === 'string') {
      parsed = parseOnlyFilter(val, flagName);
    } else {
      throw new Error(`Invalid ${flagName} value: expected one or more of ${HARNESS_IDS.join(', ')}`);
    }
    selected = mergeSelectedHarnesses(selected, parsed);
  }
  return selected;
}

function syncAllHarnesses(options = {}) {
  const env = options.env || process.env;
  const dryRun = Boolean(options.dryRun);
  const noPull = options.noPull !== undefined ? Boolean(options.noPull) : dryRun;
  const home = options.home || getHomeDir(env);
  const antigravityMode = resolveAntigravityMode(options, env);
  const version = readCurrentVersion(options.rootDir || ROOT);
  const onlySet = resolveHarnessFilter(options);

  const bins = {
    claude: findBinaryOnPath('claude', env),
    codex: findBinaryOnPath('codex', env),
    grok: findBinaryOnPath('grok', env),
    agy: findBinaryOnPath('agy', env),
    gemini: findBinaryOnPath('gemini', env),
    copilot: findBinaryOnPath('copilot', env),
    pi: findBinaryOnPath('pi', env),
    omp: findBinaryOnPath('omp', env),
    opencode: findBinaryOnPath('opencode', env),
    kilo: findBinaryOnPath('kilo', env),
  };

  const opts = { env, dryRun, noPull, antigravityMode };
  const harnessRunners = [
    ['claude', () => syncClaudeCode(bins.claude, home, version, opts)],
    ['codex', () => syncCodex(bins.codex, home, version, opts)],
    ['grok', () => syncGrok(bins.grok, home, version, opts)],
    ['antigravity', () => syncAntigravity(bins.agy, home, version, opts)],
    ['gemini', () => syncGeminiCli(bins.gemini, home, version, opts)],
    ['copilot', () => syncCopilotCli(bins.copilot, home, version, opts)],
    ['pi', () => syncPi(bins, home, version, opts)],
    ['opencode', () => syncOpenCode(bins, home, version, opts)],
    [
      'cursor',
      () =>
        syncCursorHarness({
          rootDir: options.rootDir || ROOT,
          pluginId: PLUGIN_ID,
          version,
          env,
          home,
          dryRun,
          syncItems: SYNC_ITEMS,
        }),
    ],
    [
      'cursor-cli',
      () =>
        syncCursorCliHarness({
          rootDir: options.rootDir || ROOT,
          pluginId: PLUGIN_ID,
          version,
          env,
          home,
          dryRun,
          syncItems: SYNC_ITEMS,
        }),
    ],
  ];

  const results = [];
  for (const [id, runner] of harnessRunners) {
    if (onlySet && !onlySet.has(id)) continue;
    results.push(runner());
  }

  const registry = registerPersonaPresence({
    rootDir: options.rootDir || ROOT,
    env,
    home,
    dryRun,
  });

  return {
    pluginId: PLUGIN_ID,
    repoSlug: REPO_SLUG,
    version,
    platform: `${process.platform} (${os.arch()})`,
    dryRun,
    noPull,
    antigravityMode,
    results,
    registry,
  };
}

function formatSyncReport(report) {
  const lines = [
    `PaceMaker (Cadence Carl / Cadence Clara) Hermetic 10-Harness Installer (v${report.version} · ${report.platform}${report.dryRun ? ' · DRY RUN' : ''})`,
    '─'.repeat(96),
  ];
  for (const r of report.results || []) {
    const icon = r.detected ? '✓' : '○';
    const name = String(r.harness || '').padEnd(24, ' ');
    lines.push(`  ${icon} ${name} : ${r.action}`);
  }
  lines.push('─'.repeat(96));
  const detectedCount = (report.results || []).filter((r) => r.detected).length;
  lines.push(`  Harnesses synced : ${detectedCount} / ${(report.results || []).length} compatible AI coding harnesses detected`);
  lines.push(`  Antigravity mode : ${report.antigravityMode}`);
  if (report.registry) {
    lines.push(`  Persona registry : ${report.registry.dryRun ? '○' : '✓'} ${report.registry.action}`);
  }
  return lines.join('\n');
}

function printHelp() {
  process.stdout.write(
    [
      'PaceMaker (Cadence Carl / Cadence Clara) Cross-Platform 10-Harness Installer',
      '',
      'Usage:',
      '  node scripts/install-all.js [options]',
      '',
      'Options:',
      '  --dry-run                         Preview detected harnesses and sync actions without writing files',
      '  --harness=<list>                  Sync only selected comma-separated harnesses (alias: --harnesses, --only):',
      `                                    ${HARNESS_IDS.join(', ')}`,
      '  --antigravity-mode=<skills|agents> Configure Antigravity 1x skills (default) vs 4x custom agents mode',
      '  --no-pull                         Skip remote CLI pull commands and sync local checkout only',
      '  --json                            Emit machine-readable JSON sync report',
      '  --help, -h                        Show this help message',
      '',
    ].join('\n')
  );
}

if (require.main === module) {
  let cliOpts;
  try {
    cliOpts = parseCliArgs(process.argv.slice(2));
  } catch (err) {
    process.stderr.write(`Error: ${err && err.message ? err.message : String(err)}\n`);
    process.exit(2);
  }
  if (cliOpts.help) {
    printHelp();
    process.exit(0);
  }
  try {
    const report = syncAllHarnesses({
      dryRun: cliOpts.dryRun,
      noPull: cliOpts.noPull,
      only: cliOpts.only,
      antigravityMode: cliOpts.antigravityMode,
    });
    if (cliOpts.json) {
      process.stdout.write(JSON.stringify(report, null, 2) + '\n');
    } else {
      process.stdout.write(formatSyncReport(report) + '\n');
    }
  } catch (err) {
    process.stderr.write(`Error: ${err && err.message ? err.message : String(err)}\n`);
    process.exit(1);
  }
}

module.exports = {
  PLUGIN_ID,
  REPO_SLUG,
  REPO_URL,
  REPO_GIT_URL,
  SYNC_ITEMS,
  HARNESS_IDS,
  HARNESS_ALIASES,
  parseCliArgs,
  parseOnlyFilter,
  readAndValidatePersonaManifest,
  registerPersonaPresence,
  mergeGrokEnabledPluginsToml,
  mergeCursorHooksJson,
  syncCursorHarness,
  syncCursorCliHarness,
  syncAllHarnesses,
  formatSyncReport,
};
