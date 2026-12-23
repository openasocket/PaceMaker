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
  assertNotSymlinkIfExists,
  assertNoAncestorSymlinks,
  assertNoSymlinksInTree,
  lstatExists,
  resolveStopDir,
  readRegularFileBounded,
  writeFileAtomic,
  copyTreeStaged,
} = require('./fs-safe');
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
const REPO_SLUG = 'openasocket/PaceMaker';
const REPO_URL = 'https://github.com/openasocket/PaceMaker';
const REPO_GIT_URL = 'https://github.com/openasocket/PaceMaker.git';
const LEGACY_REPO_URLS = Object.freeze([
  'https://github.com/pacemaker-crew/PaceMaker.git',
  'https://github.com/pacemaker-crew/PaceMaker',
]);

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
  'scripts',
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
const MAX_CONFIG_BYTES = 1024 * 1024;
const MAX_PRESENCE_LINE_BYTES = 4096;
const CLAUDE_DEFAULT_IMPORT_LINE = '@~/.claude/CLAUDE.md';
const CLAUDE_BRIDGE_START = '<!-- crew-claude-bridge:start -->';
const CLAUDE_BRIDGE_END = '<!-- crew-claude-bridge:end -->';

class ConfigFormatError extends Error {
  constructor(message) {
    super(message);
    this.name = 'ConfigFormatError';
  }
}

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function readCurrentVersion(rootDir = ROOT) {
  try {
    const pkg = JSON.parse(fs.readFileSync(path.join(rootDir, 'package.json'), 'utf8'));
    const raw = typeof pkg?.version === 'string' ? pkg.version.trim() : '';
    if (raw && SAFE_VERSION_RE.test(raw)) return raw;
  } catch {
    // fallback
  }
  return '0.5.5';
}

function getHomeDir(env = process.env) {
  return (env && (env.HOME || env.USERPROFILE)) || os.homedir();
}

function resolveCrewConfigDir(env = process.env, homeOverride = null) {
  const raw = env && typeof env.CREW_CONFIG_DIR === 'string' ? env.CREW_CONFIG_DIR.trim() : '';
  if (raw) return path.resolve(raw);
  return path.join(homeOverride || getHomeDir(env), '.config', 'crew');
}

function resolveEnvDirOverride(env, key, fallbackPath) {
  const raw = env && typeof env[key] === 'string' ? env[key].trim() : '';
  return raw ? path.resolve(raw) : fallbackPath;
}

function readOptionalConfigText(filePath, label, stopDir = null) {
  assertNoAncestorSymlinks(filePath, label, stopDir);
  const st = assertNotSymlinkIfExists(filePath, label);
  if (!st) return { exists: false, text: '' };
  const text = readRegularFileBounded(filePath, MAX_CONFIG_BYTES, label, stopDir);
  return { exists: true, text };
}

function parseJsonObjectConfig(rawText, label) {
  let parsed;
  try {
    parsed = JSON.parse(rawText);
  } catch (err) {
    throw new ConfigFormatError(`Invalid JSON in ${label}: ${err.message}`);
  }
  if (!isPlainObject(parsed)) {
    throw new ConfigFormatError(`Invalid ${label}: root must be a JSON object`);
  }
  return parsed;
}

function ensureOptionalPlainObjectField(obj, fieldName, label) {
  if (obj[fieldName] === undefined) {
    obj[fieldName] = {};
    return obj[fieldName];
  }
  if (!isPlainObject(obj[fieldName])) {
    throw new ConfigFormatError(`Invalid ${label}.${fieldName}: expected a JSON object`);
  }
  return obj[fieldName];
}

function findBinaryOnPath(binaryName, env = process.env, options = {}) {
  if (!binaryName || typeof binaryName !== 'string') return null;
  const platform = (options && options.platform) || process.platform;
  const isWin = platform === 'win32';
  const home = getHomeDir(env);
  const pathSep = isWin ? ';' : ':';
  const rawDirs = ((env && env.PATH) || '').split(pathSep).filter(Boolean);
  const extraDirs = isWin
    ? [path.join(home, '.local', 'bin'), path.join(home, '.grok', 'bin'), path.join(home, 'AppData', 'Roaming', 'npm')]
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

function assertSafeWindowsCmdArg(value, label = 'Windows command argument') {
  if (typeof value !== 'string' || !value.length) {
    throw new Error(`Invalid ${label}: expected non-empty string`);
  }
  if (/["\x00-\x1f\x7f%!]/.test(value)) {
    throw new Error(`Unsafe ${label}: contains quote, control character, or cmd expansion metacharacter`);
  }
}

function buildWindowsCmdInvocation(binPath, args = [], env = process.env) {
  if (typeof binPath !== 'string' || !binPath.trim()) {
    throw new Error('Invalid Windows command path: expected non-empty string');
  }
  if (!Array.isArray(args)) {
    throw new Error('Invalid Windows command arguments: expected array');
  }
  assertSafeWindowsCmdArg(binPath, 'Windows command path');
  for (let i = 0; i < args.length; i += 1) {
    assertSafeWindowsCmdArg(args[i], `Windows command argument[${i}]`);
  }
  const command = (env && (env.ComSpec || env.COMSPEC)) || 'cmd.exe';
  const commandLine = '"' + [binPath, ...args].map((s) => '"' + s + '"').join(' ') + '"';
  return {
    command,
    args: ['/d', '/s', '/c', commandLine],
  };
}

function buildWindowsCmdShim(targetScript) {
  if (typeof targetScript !== 'string' || !targetScript.trim()) {
    throw new Error('Unsafe Windows shim target: expected non-empty path string');
  }
  if (/["\x00-\x1f\x7f]/.test(targetScript)) {
    throw new Error('Unsafe Windows shim target: contains quote or ASCII control character');
  }
  const escaped = targetScript.replace(/%/g, '%%');
  return `@echo off\r\nsetlocal DisableDelayedExpansion\r\nnode "${escaped}" %*\r\n`;
}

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

function copyTreeFiltered(srcDir, destDir, label = 'plugin sync directory', stopDir = null) {
  copyTreeStaged(srcDir, destDir, {
    items: SYNC_ITEMS,
    filter: createSyncFilter(srcDir),
    label,
    stopDir,
  });
}

function runCliSafe(binPath, args, env = process.env, timeoutMs = 15000, cwd = ROOT, options = {}) {
  if (typeof binPath !== 'string' || !binPath.trim() || !Array.isArray(args)) {
    return { ok: false, status: -1, stdout: '', stderr: 'invalid command' };
  }
  const platform = (options && options.platform) || process.platform;
  const effectiveEnv = { ...(env || process.env), GIT_CONFIG_NOSYSTEM: '1' };
  const isWinCmd = platform === 'win32' && /\.(cmd|bat)$/i.test(binPath);

  let res;
  if (isWinCmd) {
    let inv;
    try {
      inv = buildWindowsCmdInvocation(binPath, args, effectiveEnv);
    } catch (err) {
      return { ok: false, status: 1, stdout: '', stderr: err.message };
    }
    res = spawnSync(inv.command, inv.args, {
      cwd: cwd || ROOT,
      env: effectiveEnv,
      encoding: 'utf8',
      timeout: timeoutMs,
      shell: false,
      windowsVerbatimArguments: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
  } else {
    res = spawnSync(binPath, args, {
      cwd: cwd || ROOT,
      env: effectiveEnv,
      encoding: 'utf8',
      timeout: timeoutMs,
      shell: false,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
  }
  return {
    ok: res.status === 0,
    status: res.status ?? -1,
    stdout: String(res.stdout || '').trim(),
    stderr: String(res.stderr || '').trim(),
  };
}

// ---------------------------------------------------------------------------
// Strict fail-closed TOML helpers (Grok & Codex config.toml)
// ---------------------------------------------------------------------------

function normalizeTomlInput(rawToml, contextLabel) {
  const strippedBom = String(rawToml || '').replace(/^\uFEFF/, '');
  const normalized = strippedBom.replace(/\r\n/g, '\n');
  if (normalized.includes('\r')) {
    throw new ConfigFormatError(`${contextLabel}: bare CR control character not allowed in TOML`);
  }
  return normalized;
}

function skipHorizontalWs(text, idx) {
  let i = idx;
  while (i < text.length && (text[i] === ' ' || text[i] === '\t')) i += 1;
  return i;
}

function parseUnicodeScalar(hex, contextLabel) {
  if (!/^[0-9A-Fa-f]+$/.test(hex)) {
    throw new ConfigFormatError(`${contextLabel}: invalid Unicode escape \\u/${hex}`);
  }
  const cp = parseInt(hex, 16);
  if (cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff)) {
    throw new ConfigFormatError(`${contextLabel}: Unicode escape out of scalar range`);
  }
  return String.fromCodePoint(cp);
}

function decodeTomlBasicString(text, startIdx, contextLabel) {
  let i = startIdx + 1;
  let value = '';
  while (i < text.length) {
    const ch = text[i];
    if (ch === '"') return { value, nextIdx: i + 1 };
    if (ch === '\n') {
      throw new ConfigFormatError(`${contextLabel}: unclosed basic string before newline`);
    }
    if (ch === '\\') {
      i += 1;
      if (i >= text.length) {
        throw new ConfigFormatError(`${contextLabel}: incomplete escape sequence`);
      }
      const esc = text[i];
      if (esc === 'b') { value += '\b'; i += 1; }
      else if (esc === 't') { value += '\t'; i += 1; }
      else if (esc === 'n') { value += '\n'; i += 1; }
      else if (esc === 'f') { value += '\f'; i += 1; }
      else if (esc === 'r') { value += '\r'; i += 1; }
      else if (esc === '"') { value += '"'; i += 1; }
      else if (esc === '\\') { value += '\\'; i += 1; }
      else if (esc === 'u') {
        const hex = text.slice(i + 1, i + 5);
        if (hex.length !== 4) throw new ConfigFormatError(`${contextLabel}: incomplete \\uXXXX escape`);
        value += parseUnicodeScalar(hex, contextLabel);
        i += 5;
      } else if (esc === 'U') {
        const hex = text.slice(i + 1, i + 9);
        if (hex.length !== 8) throw new ConfigFormatError(`${contextLabel}: incomplete \\UXXXXXXXX escape`);
        value += parseUnicodeScalar(hex, contextLabel);
        i += 9;
      } else {
        throw new ConfigFormatError(`${contextLabel}: invalid TOML escape \\${esc}`);
      }
      continue;
    }
    const code = text.charCodeAt(i);
    if ((code <= 0x1f && code !== 0x09) || code === 0x7f) {
      throw new ConfigFormatError(`${contextLabel}: invalid control character in basic string`);
    }
    value += ch;
    i += 1;
  }
  throw new ConfigFormatError(`${contextLabel}: unclosed basic string`);
}

function decodeTomlLiteralString(text, startIdx, contextLabel) {
  let i = startIdx + 1;
  let value = '';
  while (i < text.length) {
    const ch = text[i];
    if (ch === "'") return { value, nextIdx: i + 1 };
    if (ch === '\n') {
      throw new ConfigFormatError(`${contextLabel}: unclosed literal string before newline`);
    }
    const code = text.charCodeAt(i);
    if ((code <= 0x1f && code !== 0x09) || code === 0x7f) {
      throw new ConfigFormatError(`${contextLabel}: invalid control character in literal string`);
    }
    value += ch;
    i += 1;
  }
  throw new ConfigFormatError(`${contextLabel}: unclosed literal string`);
}

function skipTomlMultilineBasicString(text, startIdx, contextLabel) {
  let i = startIdx + 3;
  while (i < text.length) {
    if (text.slice(i, i + 3) === '"""') {
      i += 3;
      if (text[i] === '"') i += 1;
      if (text[i] === '"') i += 1;
      return i;
    }
    if (text[i] === '\\') {
      i += 1;
      if (i >= text.length) throw new ConfigFormatError(`${contextLabel}: incomplete escape in multiline string`);
      const esc = text[i];
      if (esc === ' ' || esc === '\t' || esc === '\n') {
        let j = i;
        while (j < text.length && (text[j] === ' ' || text[j] === '\t')) j += 1;
        if (text[j] !== '\n') {
          throw new ConfigFormatError(`${contextLabel}: invalid line-ending backslash in multiline string`);
        }
        i = j + 1;
        while (i < text.length && (text[i] === ' ' || text[i] === '\t' || text[i] === '\n')) i += 1;
      } else if ('btnfr"\\'.includes(esc)) {
        i += 1;
      } else if (esc === 'u') {
        const hex = text.slice(i + 1, i + 5);
        if (hex.length !== 4) throw new ConfigFormatError(`${contextLabel}: incomplete \\uXXXX escape`);
        parseUnicodeScalar(hex, contextLabel);
        i += 5;
      } else if (esc === 'U') {
        const hex = text.slice(i + 1, i + 9);
        if (hex.length !== 8) throw new ConfigFormatError(`${contextLabel}: incomplete \\UXXXXXXXX escape`);
        parseUnicodeScalar(hex, contextLabel);
        i += 9;
      } else {
        throw new ConfigFormatError(`${contextLabel}: invalid escape \\${esc} in multiline string`);
      }
      continue;
    }
    const code = text.charCodeAt(i);
    if ((code <= 0x1f && code !== 0x09 && code !== 0x0a) || code === 0x7f) {
      throw new ConfigFormatError(`${contextLabel}: invalid control character in multiline string`);
    }
    i += 1;
  }
  throw new ConfigFormatError(`${contextLabel}: unclosed multiline basic string`);
}

function skipTomlMultilineLiteralString(text, startIdx, contextLabel) {
  let i = startIdx + 3;
  while (i < text.length) {
    if (text.slice(i, i + 3) === "'''") {
      i += 3;
      if (text[i] === "'") i += 1;
      if (text[i] === "'") i += 1;
      return i;
    }
    const code = text.charCodeAt(i);
    if ((code <= 0x1f && code !== 0x09 && code !== 0x0a) || code === 0x7f) {
      throw new ConfigFormatError(`${contextLabel}: invalid control character in multiline literal string`);
    }
    i += 1;
  }
  throw new ConfigFormatError(`${contextLabel}: unclosed multiline literal string`);
}

function parseTomlKeySegment(line, startIdx, contextLabel) {
  const i = skipHorizontalWs(line, startIdx);
  if (i >= line.length) throw new ConfigFormatError(`${contextLabel}: expected TOML key`);
  if (line[i] === '"') return decodeTomlBasicString(line, i, contextLabel);
  if (line[i] === "'") return decodeTomlLiteralString(line, i, contextLabel);
  let j = i;
  while (j < line.length && /[A-Za-z0-9_-]/.test(line[j])) j += 1;
  if (j === i) {
    throw new ConfigFormatError(`${contextLabel}: invalid TOML key character '${line[i]}'`);
  }
  return { value: line.slice(i, j), nextIdx: j };
}

function parseTomlDottedKey(line, startIdx, contextLabel) {
  const segments = [];
  let i = startIdx;
  while (true) {
    const seg = parseTomlKeySegment(line, i, contextLabel);
    segments.push(seg.value);
    i = skipHorizontalWs(line, seg.nextIdx);
    if (i < line.length && line[i] === '.') {
      i += 1;
      continue;
    }
    break;
  }
  return { segments, nextIdx: i };
}

function parseTomlTableHeaderLine(line, contextLabel) {
  let i = skipHorizontalWs(line, 0);
  const isArrayTable = line.slice(i, i + 2) === '[[';
  i += isArrayTable ? 2 : 1;
  const { segments, nextIdx } = parseTomlDottedKey(line, i, contextLabel);
  i = skipHorizontalWs(line, nextIdx);
  if (isArrayTable) {
    if (line.slice(i, i + 2) !== ']]') {
      throw new ConfigFormatError(`${contextLabel}: unclosed [[...]] table header`);
    }
    i += 2;
  } else {
    if (line[i] !== ']') {
      throw new ConfigFormatError(`${contextLabel}: unclosed [...] table header`);
    }
    i += 1;
  }
  i = skipHorizontalWs(line, i);
  if (i < line.length && line[i] !== '#') {
    throw new ConfigFormatError(`${contextLabel}: unexpected trailing token after table header`);
  }
  return { isArrayTable, segments };
}

function scanGeneralTomlValue(text, afterEqIdx, contextLabel) {
  let i = skipHorizontalWs(text, afterEqIdx);
  if (i >= text.length || text[i] === '\n' || text[i] === '#') {
    throw new ConfigFormatError(`${contextLabel}: missing TOML value after '='`);
  }
  const stack = [];
  while (i < text.length) {
    const ch = text[i];
    if (ch === '\n') {
      if (stack.length === 0) return i;
      if (stack[stack.length - 1] === '{') {
        throw new ConfigFormatError(`${contextLabel}: unclosed inline table '{'`);
      }
      i += 1;
      continue;
    }
    if (ch === '#') {
      while (i < text.length && text[i] !== '\n') i += 1;
      continue;
    }
    if (text.slice(i, i + 3) === '"""') {
      i = skipTomlMultilineBasicString(text, i, contextLabel);
      continue;
    }
    if (text.slice(i, i + 3) === "'''") {
      i = skipTomlMultilineLiteralString(text, i, contextLabel);
      continue;
    }
    if (ch === '"') {
      i = decodeTomlBasicString(text, i, contextLabel).nextIdx;
      continue;
    }
    if (ch === "'") {
      i = decodeTomlLiteralString(text, i, contextLabel).nextIdx;
      continue;
    }
    if (ch === '[' || ch === '{') {
      stack.push(ch);
      i += 1;
      continue;
    }
    if (ch === ']' || ch === '}') {
      const expected = ch === ']' ? '[' : '{';
      if (stack.length === 0 || stack[stack.length - 1] !== expected) {
        throw new ConfigFormatError(`${contextLabel}: mismatched '${ch}'`);
      }
      stack.pop();
      i += 1;
      continue;
    }
    const code = text.charCodeAt(i);
    if ((code <= 0x1f && code !== 0x09) || code === 0x7f) {
      throw new ConfigFormatError(`${contextLabel}: invalid control character in TOML value`);
    }
    i += 1;
  }
  if (stack.length > 0) {
    throw new ConfigFormatError(`${contextLabel}: unclosed '${stack[stack.length - 1]}' in TOML value`);
  }
  return i;
}

function validateCodexTomlSanity(rawToml) {
  const contextLabel = 'Invalid Codex config.toml';
  const text = normalizeTomlInput(rawToml, contextLabel);
  let pos = 0;
  while (pos < text.length) {
    const nl = text.indexOf('\n', pos);
    const lineEnd = nl === -1 ? text.length : nl;
    const rawLine = text.slice(pos, lineEnd);
    const firstIdx = skipHorizontalWs(rawLine, 0);
    if (firstIdx >= rawLine.length || rawLine[firstIdx] === '#') {
      pos = lineEnd + 1;
      continue;
    }
    if (rawLine[firstIdx] === '[') {
      parseTomlTableHeaderLine(rawLine, contextLabel);
      pos = lineEnd + 1;
      continue;
    }
    const { nextIdx } = parseTomlDottedKey(rawLine, firstIdx, contextLabel);
    if (nextIdx >= rawLine.length || rawLine[nextIdx] !== '=') {
      throw new ConfigFormatError(`${contextLabel}: expected '=' after key`);
    }
    const afterEqInText = pos + nextIdx + 1;
    const stmtEnd = scanGeneralTomlValue(text, afterEqInText, contextLabel);
    pos = stmtEnd + 1;
  }
}

function formatTomlBasicString(value) {
  return JSON.stringify(String(value)).replace(/\x7f/g, '\\u007f');
}

function parseGrokEnabledArray(text, startIdx, collected, contextLabel) {
  let i = skipHorizontalWs(text, startIdx);
  if (i >= text.length || text[i] !== '[') {
    throw new ConfigFormatError(`${contextLabel}: expected TOML array`);
  }
  i += 1;
  let expectCommaOrClose = false;

  while (true) {
    while (i < text.length) {
      const ch = text[i];
      if (ch === ' ' || ch === '\t' || ch === '\n') {
        i += 1;
      } else if (ch === '#') {
        while (i < text.length && text[i] !== '\n') i += 1;
      } else {
        break;
      }
    }
    if (i >= text.length) {
      throw new ConfigFormatError(`${contextLabel}: unclosed TOML array`);
    }

    const ch = text[i];
    if (expectCommaOrClose) {
      if (ch === ',') {
        i += 1;
        expectCommaOrClose = false;
        continue;
      }
      if (ch === ']') {
        i += 1;
        break;
      }
      throw new ConfigFormatError(`${contextLabel}: expected comma or ] in enabled TOML array`);
    }

    if (ch === ']') {
      i += 1;
      break;
    }
    if (text.slice(i, i + 3) === '"""' || text.slice(i, i + 3) === "'''") {
      throw new ConfigFormatError(`${contextLabel}: multiline strings are not allowed in enabled TOML array`);
    }
    if (ch === '"') {
      const parsed = decodeTomlBasicString(text, i, `${contextLabel} (in enabled TOML array)`);
      collected.add(parsed.value);
      i = parsed.nextIdx;
      expectCommaOrClose = true;
      continue;
    }
    if (ch === "'") {
      const parsed = decodeTomlLiteralString(text, i, `${contextLabel} (in enabled TOML array)`);
      collected.add(parsed.value);
      i = parsed.nextIdx;
      expectCommaOrClose = true;
      continue;
    }
    throw new ConfigFormatError(`${contextLabel}: expected quoted string item in enabled TOML array`);
  }

  i = skipHorizontalWs(text, i);
  if (i < text.length && text[i] !== '\n' && text[i] !== '#') {
    throw new ConfigFormatError(`${contextLabel}: unexpected trailing token after ]`);
  }
  while (i < text.length && text[i] !== '\n') {
    i += 1;
  }
  return i;
}

function mergeGrokEnabledPluginsToml(tomlContent, pluginId = PLUGIN_ID) {
  if (!SAFE_PLUGIN_ID_RE.test(pluginId)) throw new Error(`Invalid pluginId: ${pluginId}`);
  const contextLabel = 'Cannot safely merge [plugins].enabled in Grok config.toml';
  const text = normalizeTomlInput(tomlContent, contextLabel);

  let inPlugins = false;
  let foundPlugins = false;
  let foundEnabled = false;
  const collected = new Set();
  const out = [];

  const emitEnabledLine = () => {
    const finalItems = [...collected];
    if (!finalItems.includes(pluginId)) {
      finalItems.push(pluginId);
    }
    return `enabled = [${finalItems.map((v) => formatTomlBasicString(v)).join(', ')}]`;
  };

  let pos = 0;
  while (pos < text.length) {
    const nl = text.indexOf('\n', pos);
    const lineEnd = nl === -1 ? text.length : nl;
    const rawLine = text.slice(pos, lineEnd);
    const firstIdx = skipHorizontalWs(rawLine, 0);

    if (firstIdx >= rawLine.length || rawLine[firstIdx] === '#') {
      out.push(rawLine);
      pos = lineEnd + 1;
      continue;
    }

    if (rawLine[firstIdx] === '[') {
      const header = parseTomlTableHeaderLine(rawLine, contextLabel);
      if (inPlugins) {
        if (!foundEnabled) {
          let trailingBlankCount = 0;
          while (out.length > 0 && out[out.length - 1].trim() === '') {
            out.pop();
            trailingBlankCount += 1;
          }
          out.push(emitEnabledLine());
          for (let b = 0; b < trailingBlankCount; b += 1) out.push('');
        }
        inPlugins = false;
      }
      const isPluginsSection =
        !header.isArrayTable && header.segments.length === 1 && header.segments[0] === 'plugins';
      if (isPluginsSection) {
        if (foundPlugins) {
          throw new ConfigFormatError(`${contextLabel}: duplicate [plugins] section`);
        }
        foundPlugins = true;
        inPlugins = true;
      }
      out.push(rawLine);
      pos = lineEnd + 1;
      continue;
    }

    const { segments, nextIdx } = parseTomlDottedKey(rawLine, firstIdx, contextLabel);
    if (nextIdx >= rawLine.length || rawLine[nextIdx] !== '=') {
      throw new ConfigFormatError(`${contextLabel}: expected '=' after key`);
    }
    const afterEqInText = pos + nextIdx + 1;

    if (inPlugins && segments.length === 1 && segments[0] === 'enabled') {
      if (foundEnabled) {
        throw new ConfigFormatError(`${contextLabel}: duplicate enabled key in [plugins]`);
      }
      foundEnabled = true;
      const stmtEnd = parseGrokEnabledArray(text, afterEqInText, collected, contextLabel);
      out.push(emitEnabledLine());
      pos = stmtEnd + 1;
      continue;
    }

    const stmtEnd = scanGeneralTomlValue(text, afterEqInText, contextLabel);
    out.push(...text.slice(pos, stmtEnd).split('\n'));
    pos = stmtEnd + 1;
  }

  if (inPlugins && !foundEnabled) {
    while (out.length > 0 && out[out.length - 1].trim() === '') {
      out.pop();
    }
    out.push(emitEnabledLine());
  } else if (!foundPlugins) {
    while (out.length > 0 && out[out.length - 1].trim() === '') {
      out.pop();
    }
    if (out.length > 0) out.push('');
    out.push('[plugins]');
    out.push(emitEnabledLine());
  }

  return `${out.join('\n').trimEnd()}\n`;
}

// ---------------------------------------------------------------------------
// Persona manifest & presence registration
// ---------------------------------------------------------------------------

function readAndValidatePersonaManifest(rootDir = ROOT) {
  const manifestPath = path.join(rootDir, 'crew-persona.json');
  const st = assertNotSymlinkIfExists(manifestPath, 'crew-persona.json');
  if (!st || !st.isFile() || st.size === 0 || st.size > MAX_DESCRIPTOR_BYTES) {
    throw new Error(`Invalid crew-persona.json at ${manifestPath}`);
  }
  const raw = readRegularFileBounded(manifestPath, MAX_DESCRIPTOR_BYTES, 'crew-persona.json');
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
  const resolvedHome = home || getHomeDir(env);
  const crewConfigDir = resolveCrewConfigDir(env, resolvedHome);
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

  const stopDir = resolveStopDir(crewConfigDir, resolvedHome);
  assertNoAncestorSymlinks(descriptorPath, 'persona descriptor', stopDir);
  assertNoAncestorSymlinks(presencePath, 'presence log', stopDir);

  // Strip installerTargets so strict drop-in descriptor readers accept it cleanly
  const descriptor = { ...manifest };
  delete descriptor.installerTargets;
  const descriptorJson = `${JSON.stringify(descriptor, null, 2)}\n`;
  if (Buffer.byteLength(descriptorJson, 'utf8') > MAX_DESCRIPTOR_BYTES) {
    throw new Error(`Persona descriptor exceeds ${MAX_DESCRIPTOR_BYTES} bytes`);
  }

  writeFileAtomic(descriptorPath, descriptorJson, 0o600, 'persona descriptor', stopDir);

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
  const logSt = assertNotSymlinkIfExists(presencePath, 'presence log');
  if (logSt && !logSt.isFile()) {
    throw new Error(`Invalid presence log: must be a regular file (${presencePath})`);
  }
  const openFlags =
    fs.constants.O_WRONLY |
    fs.constants.O_CREAT |
    fs.constants.O_APPEND |
    (fs.constants.O_NOFOLLOW || 0);
  const fd = fs.openSync(presencePath, openFlags, 0o600);
  try {
    const fdSt = fs.fstatSync(fd);
    if (!fdSt.isFile()) {
      throw new Error(`Invalid presence log: must be a regular file (${presencePath})`);
    }
    if (!logSt && process.platform !== 'win32') {
      fs.fchmodSync(fd, 0o600);
    }
    const buf = Buffer.from(line, 'utf8');
    fs.writeSync(fd, buf, 0, buf.length);
  } finally {
    fs.closeSync(fd);
  }

  return {
    registered: true,
    dryRun: false,
    id: manifest.id,
    descriptorPath,
    presencePath,
    action: `registered ${descriptorPath} and appended presence to ${presencePath}`,
  };
}

// ---------------------------------------------------------------------------
// Harness sync functions
// ---------------------------------------------------------------------------

function isClaudeProfileDirectory(dirPath) {
  try {
    const st = fs.lstatSync(dirPath);
    if (st.isSymbolicLink() || !st.isDirectory()) return false;
    for (const marker of ['settings.json', '.claude.json', 'plugins', 'projects']) {
      if (lstatExists(path.join(dirPath, marker))) return true;
    }
    return false;
  } catch {
    return false;
  }
}

function discoverClaudeConfigRoots(home, env, binPath) {
  const explicit = env && typeof env.CLAUDE_CONFIG_DIR === 'string' && env.CLAUDE_CONFIG_DIR.trim()
    ? env.CLAUDE_CONFIG_DIR.trim()
    : '';
  if (explicit) {
    const root = resolveEnvDirOverride(env, 'CLAUDE_CONFIG_DIR', path.join(home, '.claude'));
    return lstatExists(root) || binPath ? [root] : [];
  }

  const roots = [];
  const defaultRoot = path.join(home, '.claude');
  if (lstatExists(defaultRoot) || binPath) {
    roots.push(defaultRoot);
  }

  try {
    const homeSt = fs.lstatSync(home);
    if (!homeSt.isSymbolicLink() && homeSt.isDirectory()) {
      const entries = fs.readdirSync(home).sort();
      for (const name of entries) {
        if (!/^\.claude-[A-Za-z0-9._-]+$/.test(name)) continue;
        const candidate = path.join(home, name);
        if (isClaudeProfileDirectory(candidate)) {
          roots.push(candidate);
        }
      }
    }
  } catch {
    // Ignore unreadable home directory
  }

  return roots;
}

function hasClaudeDefaultImport(text, defaultClaudeRoot = null) {
  const src = String(text || '');
  const resolvedDefaultMd =
    typeof defaultClaudeRoot === 'string' && defaultClaudeRoot.trim()
      ? path.join(path.resolve(defaultClaudeRoot.trim()), 'CLAUDE.md')
      : '';
  for (const rawLine of src.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line.startsWith('@')) continue;
    const ref = line.slice(1).trim();
    if (
      ref === '~/.claude/CLAUDE.md' ||
      ref === '$HOME/.claude/CLAUDE.md' ||
      (resolvedDefaultMd && ref === resolvedDefaultMd)
    ) {
      return true;
    }
  }
  return false;
}

function stripMarkedBlockLinear(text, startMarker, endMarker) {
  const src = String(text || '');
  let out = '';
  let pos = 0;
  while (pos < src.length) {
    const startIdx = src.indexOf(startMarker, pos);
    if (startIdx === -1) {
      out += src.slice(pos);
      break;
    }
    const endIdx = src.indexOf(endMarker, startIdx + startMarker.length);
    if (endIdx === -1) {
      out += src.slice(pos);
      break;
    }
    const sliceEnd = startIdx > pos && src[startIdx - 1] === '\n' ? startIdx - 1 : startIdx;
    out += src.slice(pos, sliceEnd);
    out += '\n';
    let nextPos = endIdx + endMarker.length;
    if (nextPos < src.length && src[nextPos] === '\n') {
      nextPos += 1;
    }
    pos = nextPos;
  }
  return out;
}

/**
 * Zero-bloat `CLAUDE.md` hygiene for secondary Claude Code 2.1.356+ profiles
 * (`claudeRoot !== ~/.claude`). Never creates or bloats primary `~/.claude/CLAUDE.md`.
 * When `~/.claude/CLAUDE.md` exists and `CREW_CLAUDE_NO_IMPORT !== '1'`, links
 * `@~/.claude/CLAUDE.md` on the secondary profile and strips any duplicate
 * `<!-- crew-claude-bridge:start -->...<!-- crew-claude-bridge:end -->` block
 * already supplied by `~/.claude/CLAUDE.md`.
 */
function syncClaudeProfileMdHygiene(claudeRoot, home, stopDir = null, env = process.env) {
  const resolvedRoot = path.resolve(claudeRoot);
  const defaultClaudeRoot = path.resolve(path.join(home, '.claude'));
  if (resolvedRoot === defaultClaudeRoot) {
    return {
      changed: false,
      isSecondaryProfile: false,
      inheritedDefaultClaudeMd: false,
      deduplicatedBridge: false,
    };
  }

  const claudeMdPath = path.join(resolvedRoot, 'CLAUDE.md');
  assertNoAncestorSymlinks(claudeMdPath, 'Claude CLAUDE.md', stopDir);
  const existingStat = assertNotSymlinkIfExists(claudeMdPath, 'Claude CLAUDE.md');
  if (existingStat && !existingStat.isFile()) {
    throw new Error(`Invalid Claude CLAUDE.md: must be a regular file (${claudeMdPath})`);
  }

  const noDefaultImport = String((env && env.CREW_CLAUDE_NO_IMPORT) || '').trim() === '1';
  if (noDefaultImport) {
    return {
      changed: false,
      isSecondaryProfile: true,
      inheritedDefaultClaudeMd: false,
      deduplicatedBridge: false,
    };
  }

  let defaultClaudeMdExists = false;
  let defaultHasCrewBridge = false;
  try {
    const defStopDir = resolveStopDir(defaultClaudeRoot, home);
    const defMdPath = path.join(defaultClaudeRoot, 'CLAUDE.md');
    assertNoAncestorSymlinks(defMdPath, 'Default Claude CLAUDE.md', defStopDir);
    const defSt = assertNotSymlinkIfExists(defMdPath, 'Default Claude CLAUDE.md');
    if (defSt && defSt.isFile() && defSt.size > 0 && defSt.size <= MAX_CONFIG_BYTES) {
      const defText = readRegularFileBounded(defMdPath, MAX_CONFIG_BYTES, 'Default Claude CLAUDE.md', defStopDir);
      defaultClaudeMdExists = Boolean(defText.trim());
      defaultHasCrewBridge = defText.includes(CLAUDE_BRIDGE_START) && defText.includes(CLAUDE_BRIDGE_END);
    }
  } catch {
    defaultClaudeMdExists = false;
    defaultHasCrewBridge = false;
  }

  if (!defaultClaudeMdExists) {
    return {
      changed: false,
      isSecondaryProfile: true,
      inheritedDefaultClaudeMd: false,
      deduplicatedBridge: false,
    };
  }

  const existing = existingStat
    ? readRegularFileBounded(claudeMdPath, MAX_CONFIG_BYTES, 'Claude CLAUDE.md', stopDir)
    : '';
  let bodyText = existing;
  let deduplicatedBridge = false;
  if (defaultHasCrewBridge && bodyText.includes(CLAUDE_BRIDGE_START) && bodyText.includes(CLAUDE_BRIDGE_END)) {
    bodyText = stripMarkedBlockLinear(bodyText, CLAUDE_BRIDGE_START, CLAUDE_BRIDGE_END);
    deduplicatedBridge = true;
  }
  bodyText = bodyText.replace(/\n{3,}/g, '\n\n').trim();

  if (!hasClaudeDefaultImport(bodyText, defaultClaudeRoot)) {
    bodyText = bodyText
      ? `${CLAUDE_DEFAULT_IMPORT_LINE}\n\n${bodyText}`
      : CLAUDE_DEFAULT_IMPORT_LINE;
  }

  const next = `${bodyText}\n`;
  if (next === existing) {
    return {
      changed: false,
      isSecondaryProfile: true,
      inheritedDefaultClaudeMd: true,
      deduplicatedBridge: false,
    };
  }

  writeFileAtomic(claudeMdPath, next, 0o600, 'Claude CLAUDE.md', stopDir);
  return {
    changed: true,
    isSecondaryProfile: true,
    inheritedDefaultClaudeMd: true,
    deduplicatedBridge,
  };
}

function syncSingleClaudeConfigRoot(claudeRoot, home, version, opts) {
  const stopDir = resolveStopDir(claudeRoot, home);
  assertNoAncestorSymlinks(claudeRoot, 'Claude config root', stopDir);
  const rootSt = assertNotSymlinkIfExists(claudeRoot, 'Claude config root');
  if (rootSt && !rootSt.isDirectory()) {
    throw new Error(`Invalid Claude config root: must be a directory (${claudeRoot})`);
  }

  const pluginsRoot = path.join(claudeRoot, 'plugins');
  assertNoAncestorSymlinks(pluginsRoot, 'Claude plugins root', stopDir);
  const pluginsSt = assertNotSymlinkIfExists(pluginsRoot, 'Claude plugins root');
  if (pluginsSt && !pluginsSt.isDirectory()) {
    throw new Error(`Invalid Claude plugins root: must be a directory (${pluginsRoot})`);
  }

  const mpDir = path.join(pluginsRoot, 'marketplaces', PLUGIN_ID);
  const cacheParent = path.join(pluginsRoot, 'cache', PLUGIN_ID, PLUGIN_ID);
  const cacheDir = path.join(cacheParent, version);
  const knownMpFile = path.join(pluginsRoot, 'known_marketplaces.json');
  const installedFile = path.join(pluginsRoot, 'installed_plugins.json');
  const settingsFile = path.join(claudeRoot, 'settings.json');
  const claudeMdFile = path.join(claudeRoot, 'CLAUDE.md');
  const key = `${PLUGIN_ID}@${PLUGIN_ID}`;

  // Step 1: Read and validate ALL existing JSON configs (and CLAUDE.md safety on secondary profiles) BEFORE mutating disk
  if (path.resolve(claudeRoot) !== path.resolve(path.join(home, '.claude'))) {
    readOptionalConfigText(claudeMdFile, 'Claude CLAUDE.md', stopDir);
  }
  const knownRaw = readOptionalConfigText(knownMpFile, 'Claude known_marketplaces.json', stopDir);
  const known = knownRaw.exists ? parseJsonObjectConfig(knownRaw.text, 'Claude known_marketplaces.json') : {};

  const installedRaw = readOptionalConfigText(installedFile, 'Claude installed_plugins.json', stopDir);
  const installed = installedRaw.exists
    ? parseJsonObjectConfig(installedRaw.text, 'Claude installed_plugins.json')
    : { version: 2, plugins: {} };
  const installedPlugins = ensureOptionalPlainObjectField(installed, 'plugins', 'Claude installed_plugins.json');
  if (installedPlugins[key] !== undefined && !Array.isArray(installedPlugins[key])) {
    throw new ConfigFormatError(`Invalid Claude installed_plugins.json.plugins["${key}"]: expected a JSON array`);
  }

  const settingsRaw = readOptionalConfigText(settingsFile, 'Claude settings.json', stopDir);
  const settings = settingsRaw.exists ? parseJsonObjectConfig(settingsRaw.text, 'Claude settings.json') : {};
  const enabledPlugins = ensureOptionalPlainObjectField(settings, 'enabledPlugins', 'Claude settings.json');
  const extraMarketplaces = ensureOptionalPlainObjectField(settings, 'extraKnownMarketplaces', 'Claude settings.json');

  // Step 2: Stage and swap plugin bundles (rejecting any nested destination symlinks) + prune stale cache versions
  fs.mkdirSync(pluginsRoot, { recursive: true });
  copyTreeFiltered(opts.rootDir || ROOT, mpDir, 'Claude marketplace dir', stopDir);
  copyTreeFiltered(opts.rootDir || ROOT, cacheDir, 'Claude cache dir', stopDir);

  if (lstatExists(cacheParent)) {
    for (const sub of fs.readdirSync(cacheParent)) {
      const subPath = path.join(cacheParent, sub);
      const subSt = assertNoSymlinksInTree(subPath, `Claude cache entry ${sub}`);
      if (sub !== version && subSt && subSt.isDirectory()) {
        fs.rmSync(subPath, { recursive: true, force: true });
      }
    }
  }

  // Step 3: Write validated configs atomically (creating fresh configs when absent)
  const nowIso = new Date().toISOString();
  const mpSource = { source: 'github', repo: REPO_SLUG };

  known[PLUGIN_ID] = {
    source: mpSource,
    installLocation: mpDir,
    lastUpdated: nowIso,
  };
  writeFileAtomic(knownMpFile, `${JSON.stringify(known, null, 2)}\n`, 0o600, 'Claude known_marketplaces.json', stopDir);

  const prev = Array.isArray(installedPlugins[key]) && isPlainObject(installedPlugins[key][0])
    ? installedPlugins[key][0]
    : null;
  installedPlugins[key] = [
    {
      scope: (prev && typeof prev.scope === 'string' && prev.scope) || 'user',
      installPath: cacheDir,
      version,
      installedAt: (prev && typeof prev.installedAt === 'string' && prev.installedAt) || nowIso,
      lastUpdated: nowIso,
    },
  ];
  writeFileAtomic(installedFile, `${JSON.stringify(installed, null, 2)}\n`, 0o600, 'Claude installed_plugins.json', stopDir);

  enabledPlugins[key] = opts.noHooks ? false : true;
  extraMarketplaces[PLUGIN_ID] = { source: mpSource };
  writeFileAtomic(settingsFile, `${JSON.stringify(settings, null, 2)}\n`, 0o600, 'Claude settings.json', stopDir);

  syncClaudeProfileMdHygiene(claudeRoot, home, stopDir, opts.env);
  return { claudeRoot };
}

function syncClaudeCode(binPath, home, version, opts) {
  const roots = discoverClaudeConfigRoots(home, opts.env, binPath);
  if (roots.length === 0) {
    return { id: 'claude', harness: 'Claude Code', detected: false, action: 'skipped (not installed)' };
  }
  const profileNames = roots.map((r) => path.basename(r));
  const profileSuffix = roots.length > 1
    ? ` across ${roots.length} profiles (${profileNames.join(', ')})`
    : '';
  if (opts.dryRun) {
    return {
      id: 'claude',
      harness: 'Claude Code',
      detected: true,
      binary: binPath || roots[0],
      profiles: profileNames,
      action: `would sync v${version}${profileSuffix} and merge known_marketplaces/installed_plugins/settings.json`,
    };
  }

  for (const claudeRoot of roots) {
    syncSingleClaudeConfigRoot(claudeRoot, home, version, opts);
  }

  return {
    id: 'claude',
    harness: 'Claude Code',
    detected: true,
    binary: binPath || roots[0],
    profiles: profileNames,
    action: `cache synced${profileSuffix} -> v${version}`,
  };
}

function syncCodex(binPath, home, version, opts) {
  const codexRoot = resolveEnvDirOverride(opts.env, 'CODEX_HOME', path.join(home, '.codex'));
  const hasDir = lstatExists(codexRoot);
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

  const stopDir = resolveStopDir(codexRoot, home);
  assertNoAncestorSymlinks(codexRoot, 'Codex home', stopDir);
  const rootSt = assertNotSymlinkIfExists(codexRoot, 'Codex home');
  if (rootSt && !rootSt.isDirectory()) {
    throw new Error(`Invalid Codex home: must be a directory (${codexRoot})`);
  }

  // Step 1: Read and validate config.toml BEFORE mutating disk
  const configToml = path.join(codexRoot, 'config.toml');
  const cfgRaw = readOptionalConfigText(configToml, 'Codex config.toml', stopDir);
  if (cfgRaw.exists) {
    validateCodexTomlSanity(cfgRaw.text);
  }

  let toml = cfgRaw.text;
  if (!toml.includes(`[marketplaces.${PLUGIN_ID}]`)) {
    const prefix = toml.trimEnd();
    toml = `${prefix ? `${prefix}\n\n` : ''}[marketplaces.${PLUGIN_ID}]\nsource_type = "git"\nsource = "${REPO_GIT_URL}"\n`;
  } else {
    for (const staleUrl of [REPO_URL, ...LEGACY_REPO_URLS]) {
      if (toml.includes(`source = "${staleUrl}"`)) {
        toml = toml.replace(`source = "${staleUrl}"`, `source = "${REPO_GIT_URL}"`);
      }
    }
  }
  if (!toml.includes(`[plugins."${PLUGIN_ID}@${PLUGIN_ID}"]`)) {
    const prefix = toml.trimEnd();
    toml = `${prefix ? `${prefix}\n\n` : ''}[plugins."${PLUGIN_ID}@${PLUGIN_ID}"]\nenabled = true\n`;
  }

  // Step 2: Copy bundle safely and prune stale versions
  const cacheParent = path.join(codexRoot, 'plugins', 'cache', PLUGIN_ID, PLUGIN_ID);
  const cacheDir = path.join(cacheParent, version);
  copyTreeFiltered(opts.rootDir || ROOT, cacheDir, 'Codex cache dir', stopDir);

  if (lstatExists(cacheParent)) {
    for (const sub of fs.readdirSync(cacheParent)) {
      const subPath = path.join(cacheParent, sub);
      const subSt = assertNoSymlinksInTree(subPath, `Codex cache entry ${sub}`);
      if (sub !== version && subSt && subSt.isDirectory()) {
        fs.rmSync(subPath, { recursive: true, force: true });
      }
    }
  }

  // Step 3: Write config.toml atomically (creating fresh config when absent)
  if (!cfgRaw.exists || toml !== cfgRaw.text) {
    writeFileAtomic(configToml, `${toml.trimEnd()}\n`, 0o600, 'Codex config.toml', stopDir);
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
  const hasDir = lstatExists(grokRoot);
  if (!binPath && !hasDir) {
    return { id: 'grok', harness: 'Grok CLI', detected: false, action: 'skipped (not installed)' };
  }
  if (opts.dryRun) {
    return {
      id: 'grok',
      harness: 'Grok CLI',
      detected: true,
      binary: binPath || grokRoot,
      action: `would sync v${version} and merge registry.json + config.toml`,
    };
  }

  const stopDir = resolveStopDir(grokRoot, home);
  assertNoAncestorSymlinks(grokRoot, 'Grok root', stopDir);
  const rootSt = assertNotSymlinkIfExists(grokRoot, 'Grok root');
  if (rootSt && !rootSt.isDirectory()) {
    throw new Error(`Invalid Grok root: must be a directory (${grokRoot})`);
  }

  const installedDir = path.join(grokRoot, 'installed-plugins');
  assertNoAncestorSymlinks(installedDir, 'Grok installed-plugins dir', stopDir);
  const installedSt = assertNotSymlinkIfExists(installedDir, 'Grok installed-plugins dir');
  if (installedSt && !installedSt.isDirectory()) {
    throw new Error(`Invalid Grok installed-plugins dir: must be a directory (${installedDir})`);
  }

  const targetFolder = `${PLUGIN_ID}-local`;
  const targetDir = path.join(installedDir, targetFolder);
  const regFile = path.join(installedDir, 'registry.json');
  const cfgFile = path.join(grokRoot, 'config.toml');

  // Step 1: Read and validate BOTH registry.json and config.toml BEFORE mutating disk
  const regRaw = readOptionalConfigText(regFile, 'Grok registry.json', stopDir);
  const reg = regRaw.exists ? parseJsonObjectConfig(regRaw.text, 'Grok registry.json') : { version: 1, repos: {} };
  const repos = ensureOptionalPlainObjectField(reg, 'repos', 'Grok registry.json');

  const cfgRaw = readOptionalConfigText(cfgFile, 'Grok config.toml', stopDir);
  const updatedCfg = mergeGrokEnabledPluginsToml(cfgRaw.text, PLUGIN_ID);

  // Step 2: Copy plugin bundle safely via staged copy
  fs.mkdirSync(installedDir, { recursive: true });
  copyTreeFiltered(opts.rootDir || ROOT, targetDir, 'Grok plugin dir', stopDir);

  // Step 3: Write registry.json and config.toml atomically (creating both on fresh installs)
  repos[PLUGIN_ID] = {
    source: REPO_URL,
    installPath: targetDir,
    version,
    updatedAt: new Date().toISOString(),
  };
  writeFileAtomic(regFile, `${JSON.stringify(reg, null, 2)}\n`, 0o600, 'Grok registry.json', stopDir);
  writeFileAtomic(cfgFile, updatedCfg, 0o600, 'Grok config.toml', stopDir);

  return {
    id: 'grok',
    harness: 'Grok CLI',
    detected: true,
    binary: binPath || grokRoot,
    action: `synced ${targetFolder} -> v${version}`,
  };
}

function syncAntigravity(binPath, home, version, opts) {
  const agyPluginsRoot = path.join(home, '.gemini', 'config', 'plugins');
  const agyPluginDir = path.join(agyPluginsRoot, PLUGIN_ID);
  const antigravityMode = resolveAntigravityMode(opts, opts.env);
  const hasDir = lstatExists(agyPluginsRoot);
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
  const stopDir = resolveStopDir(agyPluginDir, home);
  assertNoAncestorSymlinks(agyPluginDir, 'Antigravity plugin dir', stopDir);
  copyTreeFiltered(opts.rootDir || ROOT, agyPluginDir, 'Antigravity plugin dir', stopDir);
  applyAntigravityPluginMode(agyPluginDir, antigravityMode, stopDir);
  syncAntigravityGlobalRule(home, antigravityMode, stopDir);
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
  const hasDir = lstatExists(extRoot);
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
  const stopDir = resolveStopDir(extDir, home);
  copyTreeFiltered(opts.rootDir || ROOT, extDir, 'Gemini CLI extension dir', stopDir);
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
  const hasDir = lstatExists(copilotDir);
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
  const targetDir = path.join(copilotDir, 'plugins', PLUGIN_ID);
  const stopDir = resolveStopDir(targetDir, home);
  copyTreeFiltered(opts.rootDir || ROOT, targetDir, 'Copilot CLI plugin dir', stopDir);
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
  const hasPiDir = lstatExists(piExtDir);
  const hasOmpDir = lstatExists(ompExtDir);
  if (!piBin && !hasPiDir && !hasOmpDir) {
    return { id: 'pi', harness: 'Pi / Oh My Pi', detected: false, action: 'skipped (not installed)' };
  }
  if (opts.dryRun) {
    return {
      id: 'pi',
      harness: 'Pi / Oh My Pi',
      detected: true,
      binary: piBin || (hasPiDir ? piExtDir : ompExtDir),
      action: `would sync pi-extension -> v${version}`,
    };
  }
  if (hasPiDir || bins.pi) {
    const target = path.join(piExtDir, PLUGIN_ID);
    copyTreeFiltered(opts.rootDir || ROOT, target, 'Pi extension dir', resolveStopDir(target, home));
  }
  if (hasOmpDir || bins.omp) {
    const target = path.join(ompExtDir, PLUGIN_ID);
    copyTreeFiltered(opts.rootDir || ROOT, target, 'Oh My Pi extension dir', resolveStopDir(target, home));
  }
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
  const hasDir = lstatExists(ocRoot);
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
  const stopDir = resolveStopDir(ocRoot, home);
  copyTreeFiltered(opts.rootDir || ROOT, path.join(ocRoot, PLUGIN_ID), 'OpenCode plugin bundle dir', stopDir);
  assertNoAncestorSymlinks(ocPluginsDir, 'OpenCode plugins dir', stopDir);
  fs.mkdirSync(ocPluginsDir, { recursive: true });
  const shim = [
    '// PaceMaker (Cadence Carl / Cadence Clara) OpenCode / Kilo Code plugin entrypoint.',
    `export * from '../${PLUGIN_ID}/.opencode/plugins/${PLUGIN_ID}.mjs';`,
    `export { default } from '../${PLUGIN_ID}/.opencode/plugins/${PLUGIN_ID}.mjs';`,
    '',
  ].join('\n');
  writeFileAtomic(path.join(ocPluginsDir, `${PLUGIN_ID}.mjs`), shim, 0o600, 'OpenCode plugin shim', stopDir);
  return {
    id: 'opencode',
    harness: 'OpenCode / Kilo Code',
    detected: true,
    binary: ocBin || ocPluginsDir,
    action: `synced ~/.config/opencode/plugins/${PLUGIN_ID}.mjs -> v${version}`,
  };
}

// ---------------------------------------------------------------------------
// CLI argument parsing & orchestration
// ---------------------------------------------------------------------------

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
    noHooks: false,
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
    else if (arg === '--no-hooks') opts.noHooks = true;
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
  const noHooks = Boolean(options.noHooks || String((env && env.CREW_MANAGED_INSTALL) || '').trim() === '1');
  const home = options.home || getHomeDir(env);
  const rootDir = options.rootDir || ROOT;
  const antigravityMode = resolveAntigravityMode(options, env);
  const version = readCurrentVersion(rootDir);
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

  const opts = { env, dryRun, noPull, noHooks, antigravityMode, rootDir };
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
          rootDir,
          pluginId: PLUGIN_ID,
          version,
          env,
          home,
          dryRun,
          noHooks,
          syncItems: SYNC_ITEMS,
        }),
    ],
    [
      'cursor-cli',
      () =>
        syncCursorCliHarness({
          rootDir,
          pluginId: PLUGIN_ID,
          version,
          env,
          home,
          dryRun,
          noHooks,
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
    rootDir,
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
    noHooks,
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
      '  --no-hooks                        Managed mode: keep plugins cached without enabling per-persona hooks',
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
      noHooks: cliOpts.noHooks,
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
  CLAUDE_DEFAULT_IMPORT_LINE,
  CLAUDE_BRIDGE_START,
  CLAUDE_BRIDGE_END,
  ConfigFormatError,
  assertNoSymlinksInTree,
  writeFileAtomic,
  copyTreeFiltered,
  buildWindowsCmdInvocation,
  buildWindowsCmdShim,
  isClaudeProfileDirectory,
  discoverClaudeConfigRoots,
  hasClaudeDefaultImport,
  syncClaudeProfileMdHygiene,
  parseCliArgs,
  parseOnlyFilter,
  readAndValidatePersonaManifest,
  registerPersonaPresence,
  mergeGrokEnabledPluginsToml,
  validateCodexTomlSanity,
  mergeCursorHooksJson,
  syncCursorHarness,
  syncCursorCliHarness,
  syncAllHarnesses,
  formatSyncReport,
};
