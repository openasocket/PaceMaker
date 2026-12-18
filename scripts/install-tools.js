#!/usr/bin/env node
'use strict';
/**
 * PaceMaker Cross-Platform Local Toolchain Installer (macOS / Linux / Windows).
 *
 * Explicit, user-invoked installer for PaceMaker's optional local toolchain:
 *   crew-graph, duckdb, python3, uv, gh, chromium (playwright), and ffmpeg.
 *
 * Option A Graph Ownership Contract:
 *   - Solo mode (CrewFlashMob not installed): installs `crew-graph` from public
 *     `https://github.com/openasocket/crew-graph` (preferring SHA-256-verified
 *     prebuilt GitHub Release binaries, with `cargo install --git ... --locked`
 *     fallback) and invokes builds with `--owner pacemaker --respect-owner`.
 *   - CrewFlashMob mode (`$CREW_CONFIG_DIR/graph-owner.json` has
 *     `owner: "crew-flashmob"`): yields graph ownership to CrewFlashMob and
 *     defers graph rebuilds to `crew-flashmob graph refresh` (while still
 *     allowing explicit `--tools crew-graph` when requested).
 *
 * Never invoked automatically by PaceMaker's engine or hooks during agent turns or audits.
 *
 * Security invariants:
 *   - Uses spawnSync with shell: false and strict argv arrays everywhere.
 *   - Zero piped remote shell installers and zero command-shell string execution.
 *   - Scrubbed child environment stripping dangerous loader, shell, and git hooks.
 *   - Reuses scripts/fs-safe.js symlink refusal primitives on inspected filesystem paths.
 *   - Enforces headless Chromium keychain-safe flags (--use-mock-keychain, --password-store=basic).
 *   - Compact <= 8192 UTF-8 byte JSON reports with optional --redact-home scrubbing.
 */

const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const zlib = require('node:zlib');
const { spawnSync } = require('node:child_process');
const {
  assertNotSymlinkIfExists,
  assertNoAncestorSymlinks,
  readRegularFileBounded,
  resolveStopDir,
  writeFileAtomic,
} = require('./fs-safe');

const REPO_ROOT = path.resolve(__dirname, '..');
const MAX_JSON_REPORT_BYTES = 8192;
const MAX_RENDER_EXPORTS_READ_BYTES = 512 * 1024;
const MAX_OWNER_FILE_BYTES = 16 * 1024;
const MAX_GRAPH_META_BYTES = 8 * 1024 * 1024;
const MAX_CHECKSUMS_BYTES = 256 * 1024;
const MAX_RELEASE_BINARY_BYTES = 32 * 1024 * 1024;

const CREW_GRAPH_REPO = 'openasocket/crew-graph';
const CREW_GRAPH_REPO_URL = `https://github.com/${CREW_GRAPH_REPO}`;
const CREW_GRAPH_GIT_URL = `${CREW_GRAPH_REPO_URL}.git`;
const CREW_GRAPH_RELEASE_BASE_URL = `${CREW_GRAPH_REPO_URL}/releases/latest/download`;
const MIN_CREW_GRAPH_VERSION = '0.4.0';
const FLASHMOB_OWNER = 'crew-flashmob';
const PACEMAKER_OWNER = 'pacemaker';
const CREW_GRAPH_STORE_REL = '.crew/graph.json';
const OWNER_ID_RE = /^[a-z0-9][a-z0-9._-]{0,63}$/;
const HEX_SHA256_RE = /^[a-fA-F0-9]{64}$/;
const SAFE_ASSET_NAME_RE = /^[A-Za-z0-9._-]+$/;
const SEMVER_EXTRACT_RE = /\b(\d{1,5})\.(\d{1,5})\.(\d{1,5})\b/;

const CREW_GRAPH_RELEASE_TARGETS = Object.freeze({
  'darwin:arm64': Object.freeze({
    target: 'aarch64-apple-darwin',
    archiveExt: '.tar.gz',
    archiveFormat: 'tar.gz',
    binaryName: 'crew-graph',
  }),
  'darwin:x64': Object.freeze({
    target: 'x86_64-apple-darwin',
    archiveExt: '.tar.gz',
    archiveFormat: 'tar.gz',
    binaryName: 'crew-graph',
  }),
  'linux:x64': Object.freeze({
    target: 'x86_64-unknown-linux-gnu',
    archiveExt: '.tar.gz',
    archiveFormat: 'tar.gz',
    binaryName: 'crew-graph',
  }),
  'linux:arm64': Object.freeze({
    target: 'aarch64-unknown-linux-gnu',
    archiveExt: '.tar.gz',
    archiveFormat: 'tar.gz',
    binaryName: 'crew-graph',
  }),
  'win32:x64': Object.freeze({
    target: 'x86_64-pc-windows-msvc',
    archiveExt: '.zip',
    archiveFormat: 'zip',
    binaryName: 'crew-graph.exe',
  }),
});

const REQUIRED_CHROMIUM_FLAGS = Object.freeze([
  '--use-mock-keychain',
  '--password-store=basic',
]);

const VALID_CATEGORIES = Object.freeze(new Set([
  'graph',
  'analytics',
  'runtime',
  'dora',
  'exports',
  'video',
  'all',
]));

const TOOL_ALIASES = Object.freeze({
  playwright: 'chromium',
  chrome: 'chromium',
});

const ALLOWED_WIN_PATHEXT = Object.freeze(['.exe', '.cmd', '.bat', '.com']);
const ALLOWED_WIN_PATHEXT_SET = new Set(ALLOWED_WIN_PATHEXT);

const SCRUBBED_ENV_KEYS = Object.freeze(new Set([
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
]));

const SECRET_SCRUB_PATTERNS = Object.freeze([
  /\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{20,}\b/g,
  /\bgithub_pat_[A-Za-z0-9_]{20,}\b/g,
  /\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}\b/g,
  /\bAKIA[0-9A-Z]{16}\b/g,
  /\bBearer\s+[A-Za-z0-9._~+/=-]{16,}\b/gi,
]);

const TOOL_CATALOG = Object.freeze({
  'crew-graph': Object.freeze({
    id: 'crew-graph',
    category: 'graph',
    binaries: Object.freeze(['crew-graph']),
    minVersion: MIN_CREW_GRAPH_VERSION,
    optional: true,
    purpose: 'Standalone pure-Rust 25-language code-graph builder (AGPL-3.0-only) producing .crew/graph.json',
  }),
  duckdb: Object.freeze({
    id: 'duckdb',
    category: 'analytics',
    binaries: Object.freeze(['duckdb']),
    optional: true,
    purpose: '100+ repo local SQL analytics backend (engine/duckdb_store.py)',
  }),
  python3: Object.freeze({
    id: 'python3',
    category: 'runtime',
    binaries: Object.freeze(['python3', 'python']),
    optional: false,
    purpose: 'Deterministic git telemetry, metrics, VIBES, DORA & bus-factor runtime',
  }),
  uv: Object.freeze({
    id: 'uv',
    category: 'runtime',
    binaries: Object.freeze(['uv']),
    optional: true,
    purpose: 'Fast Python toolchain & optional local duckdb environment manager',
  }),
  gh: Object.freeze({
    id: 'gh',
    category: 'dora',
    binaries: Object.freeze(['gh']),
    optional: true,
    purpose: 'GitHub CLI for read-only DORA deployment/CI ingestion (engine/dora_ingest.py)',
  }),
  chromium: Object.freeze({
    id: 'chromium',
    category: 'exports',
    aliases: Object.freeze(['playwright', 'chrome']),
    binaries: Object.freeze(['chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable', 'chrome']),
    optional: true,
    requiredFlags: REQUIRED_CHROMIUM_FLAGS,
    purpose: 'Headless Chrome/Playwright Chromium for PDF, slide deck & PNG card exports',
  }),
  ffmpeg: Object.freeze({
    id: 'ffmpeg',
    category: 'video',
    binaries: Object.freeze(['ffmpeg']),
    optional: true,
    purpose: 'MP4/WebM video transcoding & poster frame export (--include-video)',
  }),
});

const TOOL_INSTALL_RECIPES = Object.freeze({
  'crew-graph': Object.freeze({
    homepage: CREW_GRAPH_REPO_URL,
    darwin: Object.freeze([
      Object.freeze({
        manager: 'github-release',
        args: Object.freeze([]),
        note: 'Downloads SHA-256-verified prebuilt crew-graph release binary into ~/.local/bin.',
      }),
      Object.freeze({
        manager: 'cargo',
        args: Object.freeze(['install', '--git', CREW_GRAPH_GIT_URL, '--locked', 'crew-graph']),
        note: 'Builds crew-graph (25 languages, zero external crates) into ~/.cargo/bin.',
      }),
    ]),
    linux: Object.freeze([
      Object.freeze({
        manager: 'github-release',
        args: Object.freeze([]),
        note: 'Downloads SHA-256-verified prebuilt crew-graph release binary into ~/.local/bin.',
      }),
      Object.freeze({
        manager: 'cargo',
        args: Object.freeze(['install', '--git', CREW_GRAPH_GIT_URL, '--locked', 'crew-graph']),
        note: 'Builds crew-graph (25 languages, zero external crates) into ~/.cargo/bin.',
      }),
    ]),
    win32: Object.freeze([
      Object.freeze({
        manager: 'github-release',
        args: Object.freeze([]),
        note: 'Downloads SHA-256-verified prebuilt crew-graph.exe release binary into %USERPROFILE%\\.local\\bin.',
      }),
      Object.freeze({
        manager: 'cargo',
        args: Object.freeze(['install', '--git', CREW_GRAPH_GIT_URL, '--locked', 'crew-graph']),
        note: 'Builds crew-graph (25 languages, zero external crates) into %USERPROFILE%\\.cargo\\bin.',
      }),
    ]),
  }),
  duckdb: Object.freeze({
    homepage: 'https://duckdb.org/docs/installation/',
    darwin: Object.freeze([
      Object.freeze({ manager: 'brew', args: Object.freeze(['install', 'duckdb']) }),
    ]),
    linux: Object.freeze([
      Object.freeze({ manager: 'brew', args: Object.freeze(['install', 'duckdb']) }),
      Object.freeze({ manager: 'apt', args: Object.freeze(['install', '-y', 'duckdb']), needsRoot: true }),
      Object.freeze({ manager: 'pacman', args: Object.freeze(['-S', '--noconfirm', 'duckdb']), needsRoot: true }),
    ]),
    win32: Object.freeze([
      Object.freeze({
        manager: 'winget',
        args: Object.freeze(['install', '--id', 'DuckDB.cli', '-e', '--accept-package-agreements', '--accept-source-agreements']),
      }),
      Object.freeze({ manager: 'scoop', args: Object.freeze(['install', 'duckdb']) }),
    ]),
  }),
  python3: Object.freeze({
    homepage: 'https://www.python.org/downloads/',
    darwin: Object.freeze([
      Object.freeze({ manager: 'brew', args: Object.freeze(['install', 'python']) }),
    ]),
    linux: Object.freeze([
      Object.freeze({ manager: 'apt', args: Object.freeze(['install', '-y', 'python3']), needsRoot: true }),
      Object.freeze({ manager: 'dnf', args: Object.freeze(['install', '-y', 'python3']), needsRoot: true }),
      Object.freeze({ manager: 'pacman', args: Object.freeze(['-S', '--noconfirm', 'python']), needsRoot: true }),
      Object.freeze({ manager: 'brew', args: Object.freeze(['install', 'python']) }),
    ]),
    win32: Object.freeze([
      Object.freeze({
        manager: 'winget',
        args: Object.freeze(['install', '--id', 'Python.Python.3.12', '-e', '--accept-package-agreements', '--accept-source-agreements']),
      }),
      Object.freeze({ manager: 'scoop', args: Object.freeze(['install', 'python']) }),
    ]),
  }),
  uv: Object.freeze({
    homepage: 'https://docs.astral.sh/uv/getting-started/installation/',
    darwin: Object.freeze([
      Object.freeze({ manager: 'brew', args: Object.freeze(['install', 'uv']) }),
      Object.freeze({ manager: 'pipx', args: Object.freeze(['install', 'uv']) }),
    ]),
    linux: Object.freeze([
      Object.freeze({ manager: 'brew', args: Object.freeze(['install', 'uv']) }),
      Object.freeze({ manager: 'pipx', args: Object.freeze(['install', 'uv']) }),
      Object.freeze({ manager: 'cargo', args: Object.freeze(['install', 'uv']) }),
    ]),
    win32: Object.freeze([
      Object.freeze({
        manager: 'winget',
        args: Object.freeze(['install', '--id', 'astral-sh.uv', '-e', '--accept-package-agreements', '--accept-source-agreements']),
      }),
      Object.freeze({ manager: 'scoop', args: Object.freeze(['install', 'uv']) }),
      Object.freeze({ manager: 'pipx', args: Object.freeze(['install', 'uv']) }),
    ]),
  }),
  gh: Object.freeze({
    homepage: 'https://cli.github.com/',
    darwin: Object.freeze([
      Object.freeze({ manager: 'brew', args: Object.freeze(['install', 'gh']) }),
    ]),
    linux: Object.freeze([
      Object.freeze({ manager: 'brew', args: Object.freeze(['install', 'gh']) }),
      Object.freeze({ manager: 'apt', args: Object.freeze(['install', '-y', 'gh']), needsRoot: true }),
      Object.freeze({ manager: 'dnf', args: Object.freeze(['install', '-y', 'gh']), needsRoot: true }),
      Object.freeze({ manager: 'pacman', args: Object.freeze(['-S', '--noconfirm', 'github-cli']), needsRoot: true }),
    ]),
    win32: Object.freeze([
      Object.freeze({
        manager: 'winget',
        args: Object.freeze(['install', '--id', 'GitHub.cli', '-e', '--accept-package-agreements', '--accept-source-agreements']),
      }),
      Object.freeze({ manager: 'scoop', args: Object.freeze(['install', 'gh']) }),
      Object.freeze({ manager: 'choco', args: Object.freeze(['install', 'gh', '-y']) }),
    ]),
  }),
  chromium: Object.freeze({
    homepage: 'https://playwright.dev/docs/browsers',
    darwin: Object.freeze([
      Object.freeze({
        manager: 'npx',
        args: Object.freeze(['playwright', 'install', 'chromium']),
        note: 'Playwright Chromium; launch with --use-mock-keychain --password-store=basic.',
      }),
      Object.freeze({
        manager: 'brew',
        args: Object.freeze(['install', '--cask', 'chromium']),
        note: 'System Chromium; launch with --use-mock-keychain --password-store=basic.',
      }),
    ]),
    linux: Object.freeze([
      Object.freeze({
        manager: 'npx',
        args: Object.freeze(['playwright', 'install', 'chromium']),
        note: 'Playwright Chromium; launch with --use-mock-keychain --password-store=basic.',
      }),
      Object.freeze({
        manager: 'apt',
        args: Object.freeze(['install', '-y', 'chromium']),
        needsRoot: true,
        note: 'System Chromium; launch with --use-mock-keychain --password-store=basic.',
      }),
      Object.freeze({
        manager: 'dnf',
        args: Object.freeze(['install', '-y', 'chromium']),
        needsRoot: true,
        note: 'System Chromium; launch with --use-mock-keychain --password-store=basic.',
      }),
      Object.freeze({
        manager: 'pacman',
        args: Object.freeze(['-S', '--noconfirm', 'chromium']),
        needsRoot: true,
        note: 'System Chromium; launch with --use-mock-keychain --password-store=basic.',
      }),
      Object.freeze({
        manager: 'brew',
        args: Object.freeze(['install', '--cask', 'chromium']),
        note: 'Homebrew Chromium; launch with --use-mock-keychain --password-store=basic.',
      }),
    ]),
    win32: Object.freeze([
      Object.freeze({
        manager: 'npx',
        args: Object.freeze(['playwright', 'install', 'chromium']),
        note: 'Playwright Chromium; launch with --use-mock-keychain --password-store=basic.',
      }),
      Object.freeze({
        manager: 'winget',
        args: Object.freeze(['install', '--id', 'Hibbiki.Chromium', '-e', '--accept-package-agreements', '--accept-source-agreements']),
        note: 'System Chromium; launch with --use-mock-keychain --password-store=basic.',
      }),
      Object.freeze({
        manager: 'scoop',
        args: Object.freeze(['install', 'extras/chromium']),
        note: 'Scoop Chromium; launch with --use-mock-keychain --password-store=basic.',
      }),
    ]),
  }),
  ffmpeg: Object.freeze({
    homepage: 'https://ffmpeg.org/download.html',
    darwin: Object.freeze([
      Object.freeze({ manager: 'brew', args: Object.freeze(['install', 'ffmpeg']) }),
    ]),
    linux: Object.freeze([
      Object.freeze({ manager: 'apt', args: Object.freeze(['install', '-y', 'ffmpeg']), needsRoot: true }),
      Object.freeze({ manager: 'dnf', args: Object.freeze(['install', '-y', 'ffmpeg']), needsRoot: true }),
      Object.freeze({ manager: 'pacman', args: Object.freeze(['-S', '--noconfirm', 'ffmpeg']), needsRoot: true }),
      Object.freeze({ manager: 'brew', args: Object.freeze(['install', 'ffmpeg']) }),
    ]),
    win32: Object.freeze([
      Object.freeze({
        manager: 'winget',
        args: Object.freeze(['install', '--id', 'Gyan.FFmpeg', '-e', '--accept-package-agreements', '--accept-source-agreements']),
      }),
      Object.freeze({ manager: 'scoop', args: Object.freeze(['install', 'ffmpeg']) }),
      Object.freeze({ manager: 'choco', args: Object.freeze(['install', 'ffmpeg', '-y']) }),
    ]),
  }),
});

const PACKAGE_MANAGER_BINARIES = Object.freeze({
  brew: Object.freeze(['brew']),
  apt: Object.freeze(['apt-get']),
  dnf: Object.freeze(['dnf']),
  pacman: Object.freeze(['pacman']),
  winget: Object.freeze(['winget']),
  scoop: Object.freeze(['scoop']),
  choco: Object.freeze(['choco']),
  pipx: Object.freeze(['pipx']),
  cargo: Object.freeze(['cargo']),
  npx: Object.freeze(['npx']),
  curl: Object.freeze(['curl']),
  sudo: Object.freeze(['sudo']),
});

function createUsageError(message) {
  const err = new Error(message);
  err.exitCode = 2;
  return err;
}

function getEnvCaseInsensitive(env, name) {
  if (!env || typeof env !== 'object') return undefined;
  if (Object.prototype.hasOwnProperty.call(env, name)) return env[name];
  const upper = String(name || '').toUpperCase();
  for (const [k, v] of Object.entries(env)) {
    if (k.toUpperCase() === upper) return v;
  }
  return undefined;
}

function getHomeDir(env = process.env) {
  const safeEnv = env || process.env;
  const fromHome = getEnvCaseInsensitive(safeEnv, 'HOME');
  if (typeof fromHome === 'string' && fromHome.trim() && !fromHome.includes('\0')) {
    return fromHome.trim();
  }
  const fromProfile = getEnvCaseInsensitive(safeEnv, 'USERPROFILE');
  if (typeof fromProfile === 'string' && fromProfile.trim() && !fromProfile.includes('\0')) {
    return fromProfile.trim();
  }
  try {
    const osHome = os.homedir();
    if (typeof osHome === 'string' && osHome.trim()) return osHome.trim();
  } catch {
    // ignore if os.homedir unavailable
  }
  return '';
}

function stripTrailingSlashes(raw) {
  let end = raw.length;
  while (end > 0 && (raw[end - 1] === '/' || raw[end - 1] === '\\')) {
    end -= 1;
  }
  return raw.slice(0, end);
}

function collectHomeDirs(env = process.env) {
  const homes = new Set();
  const addHome = (candidate) => {
    if (typeof candidate !== 'string') return;
    const trimmed = stripTrailingSlashes(candidate.trim());
    if (trimmed.length >= 2) homes.add(trimmed);
  };
  addHome(getEnvCaseInsensitive(env, 'HOME'));
  addHome(getEnvCaseInsensitive(env, 'USERPROFILE'));
  try {
    addHome(os.homedir());
  } catch {
    // ignore
  }
  try {
    addHome(os.userInfo().homedir);
  } catch {
    // ignore
  }
  return [...homes].sort((a, b) => b.length - a.length);
}

function scrubSecrets(text) {
  if (typeof text !== 'string' || !text) return text;
  let cleaned = text;
  for (const re of SECRET_SCRUB_PATTERNS) {
    cleaned = cleaned.replace(re, '<redacted-secret>');
  }
  return cleaned;
}

function redactHomeString(text, homeDirs = []) {
  if (typeof text !== 'string' || !text) return text;
  let out = scrubSecrets(text);
  for (const home of homeDirs) {
    if (!home) continue;
    const escaped = home.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    out = out.replace(new RegExp(`${escaped}(?=$|[\\\\/\\s:'"\\])},])`, 'g'), '~');
  }
  return out;
}

const MAX_REDACT_DEPTH = 64;
const MAX_REDACT_NODES = 100_000;

function redactHomeInValue(value, homeDirs, state = null, depth = 0) {
  if (typeof value === 'string') return redactHomeString(value, homeDirs);
  if (!value || typeof value !== 'object') return value;
  const ctx = state || { seen: new WeakSet(), nodes: 0 };
  ctx.nodes += 1;
  if (depth > MAX_REDACT_DEPTH || ctx.nodes > MAX_REDACT_NODES) {
    return '[Truncated]';
  }
  if (ctx.seen.has(value)) {
    return '[Circular]';
  }
  ctx.seen.add(value);
  if (Array.isArray(value)) {
    return value.map((entry) => redactHomeInValue(entry, homeDirs, ctx, depth + 1));
  }
  const out = {};
  for (const [k, v] of Object.entries(value)) {
    out[k] = redactHomeInValue(v, homeDirs, ctx, depth + 1);
  }
  return out;
}

function filterWindowsPathext(pathextEnv) {
  if (typeof pathextEnv !== 'string' || pathextEnv.trim().length === 0) {
    return [...ALLOWED_WIN_PATHEXT];
  }
  const seen = new Set();
  const filtered = [];
  for (const raw of pathextEnv.split(';')) {
    const ext = raw.trim().toLowerCase();
    if (!ext || seen.has(ext)) continue;
    if (ALLOWED_WIN_PATHEXT_SET.has(ext)) {
      seen.add(ext);
      filtered.push(ext);
    }
  }
  return filtered.length > 0 ? filtered : [...ALLOWED_WIN_PATHEXT];
}

function scrubChildEnv(env = process.env) {
  const clean = {};
  for (const [k, v] of Object.entries(env || {})) {
    if (!SCRUBBED_ENV_KEYS.has(k.toUpperCase())) {
      clean[k] = v;
    }
  }
  return clean;
}

function normalizePlatform(rawPlatform) {
  const p = String(rawPlatform || process.platform).trim().toLowerCase();
  if (p === 'darwin' || p === 'macos' || p === 'mac' || p === 'osx') return 'darwin';
  if (p === 'linux') return 'linux';
  if (p === 'win32' || p === 'windows' || p === 'win') return 'win32';
  throw createUsageError(`Unsupported platform "${rawPlatform}". Expected darwin, linux, or win32.`);
}

function normalizeToolId(rawId) {
  const normalized = String(rawId || '').trim().toLowerCase();
  return TOOL_ALIASES[normalized] || normalized;
}

function assertRegularNonSymlinkFile(candidate, label = 'file') {
  const st = assertNotSymlinkIfExists(candidate, label);
  if (!st) return null;
  if (!st.isFile()) {
    throw new Error(`Refused non-regular file at ${label}: ${candidate}`);
  }
  return st;
}

function isExecutableFile(candidate, isWin, { refuseSymlink = false } = {}) {
  try {
    if (refuseSymlink) {
      const lst = fs.lstatSync(candidate);
      if (lst.isSymbolicLink() || !lst.isFile()) return false;
    } else {
      const st = fs.statSync(candidate);
      if (!st.isFile()) return false;
    }
    if (!isWin) fs.accessSync(candidate, fs.constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

function findExecutable(binName, env = process.env, options = {}) {
  if (typeof binName !== 'string' || !binName.trim() || binName.includes('\0')) return null;
  const platform = normalizePlatform(options.platform || process.platform);
  const isWin = platform === 'win32';
  const home = getHomeDir(env);
  const pathSep = isWin ? ';' : ':';
  const rawPathVal = getEnvCaseInsensitive(env, 'PATH');
  const rawDirs = String(rawPathVal || '').split(pathSep).filter(Boolean);

  let extraDirs = [];
  if (options.includeDefaultDirs !== false) {
    const crewBin = resolveCrewConfigDir(env) ? path.join(resolveCrewConfigDir(env), 'bin') : null;
    if (isWin) {
      extraDirs = [
        ...(home ? [path.join(home, 'scoop', 'shims'), path.join(home, '.local', 'bin'), path.join(home, '.cargo', 'bin')] : []),
        ...(crewBin ? [crewBin] : []),
      ];
    } else if (platform === 'darwin') {
      extraDirs = [
        '/opt/homebrew/bin',
        '/usr/local/bin',
        ...(home ? [path.join(home, '.local', 'bin'), path.join(home, '.cargo', 'bin')] : []),
        ...(crewBin ? [crewBin] : []),
      ];
    } else {
      const linuxbrewBin = path.posix.join('/', 'home', 'linuxbrew', '.linuxbrew', 'bin');
      extraDirs = [
        linuxbrewBin,
        '/usr/local/bin',
        '/usr/bin',
        ...(home ? [path.join(home, '.local', 'bin'), path.join(home, '.cargo', 'bin')] : []),
        ...(crewBin ? [crewBin] : []),
      ];
    }
  }

  const dirs = [...new Set([...rawDirs, ...extraDirs])];
  const hasKnownWinExt = isWin && ALLOWED_WIN_PATHEXT.some((ext) => binName.toLowerCase().endsWith(ext));
  const exts = isWin
    ? (hasKnownWinExt ? [''] : filterWindowsPathext(getEnvCaseInsensitive(env, 'PATHEXT')))
    : [''];

  for (const dir of dirs) {
    for (const ext of exts) {
      const candidate = path.join(dir, isWin ? `${binName}${ext}` : binName);
      if (isExecutableFile(candidate, isWin, { refuseSymlink: Boolean(options.refuseSymlink) })) {
        return candidate;
      }
    }
  }
  return null;
}

function detectPackageManagers(env = process.env, options = {}) {
  const platform = normalizePlatform(options.platform || process.platform);
  const detected = {};
  for (const [mgr, bins] of Object.entries(PACKAGE_MANAGER_BINARIES)) {
    for (const bin of bins) {
      const found = findExecutable(bin, env, {
        platform,
        includeDefaultDirs: options.includeDefaultDirs,
      });
      if (found) {
        detected[mgr] = found;
        break;
      }
    }
  }
  return detected;
}

function findPlaywrightBinaries(env = process.env, options = {}) {
  const platform = normalizePlatform(options.platform || process.platform);
  const isWin = platform === 'win32';
  const home = getHomeDir(env);
  const explicitCache = getEnvCaseInsensitive(env, 'PLAYWRIGHT_BROWSERS_PATH');

  const cacheDirs = [];
  if (typeof explicitCache === 'string' && explicitCache.trim() && explicitCache.trim() !== '0') {
    cacheDirs.push(explicitCache.trim());
  }

  if (options.includeDefaultDirs !== false) {
    if (platform === 'darwin' && home) {
      cacheDirs.push(
        path.join(home, 'Library', 'Caches', 'ms-playwright'),
        path.join(home, '.cache', 'ms-playwright'),
      );
    } else if (platform === 'linux' && home) {
      cacheDirs.push(path.join(home, '.cache', 'ms-playwright'));
    } else if (platform === 'win32') {
      const localAppData = getEnvCaseInsensitive(env, 'LOCALAPPDATA');
      if (typeof localAppData === 'string' && localAppData.trim()) {
        cacheDirs.push(path.join(localAppData.trim(), 'ms-playwright'));
      }
      if (home) {
        cacheDirs.push(path.join(home, 'AppData', 'Local', 'ms-playwright'));
      }
    }
  }

  const headlessRelPaths = platform === 'darwin'
    ? [
      'chrome-headless-shell-mac-arm64/chrome-headless-shell',
      'chrome-headless-shell-mac-x64/chrome-headless-shell',
    ]
    : (platform === 'linux'
      ? [
        'chrome-headless-shell-linux64/chrome-headless-shell',
        'chrome-linux/headless_shell',
      ]
      : [
        'chrome-headless-shell-win64/chrome-headless-shell.exe',
        'chrome-win/headless_shell.exe',
      ]);

  const fullRelPaths = platform === 'darwin'
    ? [
      'chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing',
      'chrome-mac-x64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing',
      'chrome-mac/Chromium.app/Contents/MacOS/Chromium',
    ]
    : (platform === 'linux'
      ? [
        'chrome-linux64/chrome',
        'chrome-linux/chrome',
      ]
      : [
        'chrome-win64/chrome.exe',
        'chrome-win/chrome.exe',
      ]);

  const candidates = [];
  for (const cacheDir of [...new Set(cacheDirs)]) {
    let dirStat;
    try {
      const stopDir = home && path.resolve(cacheDir).startsWith(path.resolve(home) + path.sep) ? home : path.dirname(path.resolve(cacheDir));
      assertNoAncestorSymlinks(cacheDir, 'Playwright cache directory', stopDir);
      dirStat = assertNotSymlinkIfExists(cacheDir, 'Playwright cache directory');
    } catch {
      continue;
    }
    if (!dirStat || !dirStat.isDirectory()) continue;

    let entries = [];
    try {
      entries = fs.readdirSync(cacheDir);
    } catch {
      continue;
    }

    const headlessDirs = entries
      .filter((e) => e.startsWith('chromium_headless_shell-'))
      .sort((a, b) => Number(b.split('-')[1] || 0) - Number(a.split('-')[1] || 0));

    for (const dir of headlessDirs) {
      for (const rel of headlessRelPaths) {
        const full = path.join(cacheDir, dir, rel);
        try {
          assertNoAncestorSymlinks(full, 'Playwright headless shell binary', cacheDir);
          const st = assertNotSymlinkIfExists(full, 'Playwright headless shell binary');
          if (st && st.isFile() && isExecutableFile(full, isWin)) {
            candidates.push({ path: full, source: 'playwright-cache', isHeadlessShell: true });
          }
        } catch {
          // Refuse symlinked cache binary or intermediate cache directory
        }
      }
    }

    const chromiumDirs = entries
      .filter((e) => e.startsWith('chromium-'))
      .sort((a, b) => Number(b.split('-')[1] || 0) - Number(a.split('-')[1] || 0));

    for (const dir of chromiumDirs) {
      for (const rel of fullRelPaths) {
        const full = path.join(cacheDir, dir, rel);
        try {
          assertNoAncestorSymlinks(full, 'Playwright Chromium binary', cacheDir);
          const st = assertNotSymlinkIfExists(full, 'Playwright Chromium binary');
          if (st && st.isFile() && isExecutableFile(full, isWin)) {
            candidates.push({ path: full, source: 'playwright-cache', isHeadlessShell: false });
          }
        } catch {
          // Refuse symlinked cache binary or intermediate cache directory
        }
      }
    }
  }

  return candidates;
}

function detectChromiumBinary(env = process.env, options = {}) {
  const platform = normalizePlatform(options.platform || process.platform);
  const isWin = platform === 'win32';
  const explicit = getEnvCaseInsensitive(env, 'CHROME_BIN');
  if (typeof explicit === 'string' && explicit.trim() && !explicit.includes('\0')) {
    const trimmed = explicit.trim();
    const lst = assertNotSymlinkIfExists(trimmed, 'CHROME_BIN');
    if (lst && lst.isFile() && isExecutableFile(trimmed, isWin, { refuseSymlink: true })) {
      return {
        path: trimmed,
        source: 'env',
        isHeadlessShell: path.basename(trimmed).toLowerCase().includes('headless-shell'),
      };
    }
  }

  const pwBins = findPlaywrightBinaries(env, {
    platform,
    includeDefaultDirs: options.includeDefaultDirs,
  });
  if (pwBins.length > 0) {
    return pwBins[0];
  }

  for (const bin of TOOL_CATALOG.chromium.binaries) {
    const onPath = findExecutable(bin, env, {
      platform,
      includeDefaultDirs: options.includeDefaultDirs,
    });
    if (onPath) {
      return {
        path: onPath,
        source: 'path',
        isHeadlessShell: path.basename(onPath).toLowerCase().includes('headless-shell'),
      };
    }
  }

  if (options.includeDefaultDirs !== false) {
    const home = getHomeDir(env);
    const localAppData = getEnvCaseInsensitive(env, 'LOCALAPPDATA') || (home ? path.join(home, 'AppData', 'Local') : '');
    const systemCandidates = platform === 'darwin'
      ? [
        '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
        '/Applications/Chromium.app/Contents/MacOS/Chromium',
      ]
      : (platform === 'linux'
        ? [
          '/usr/bin/google-chrome',
          '/usr/bin/google-chrome-stable',
          '/usr/bin/chromium',
          '/usr/bin/chromium-browser',
        ]
        : [
          'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
          'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
          ...(localAppData
            ? [
              path.join(localAppData, 'Google', 'Chrome', 'Application', 'chrome.exe'),
              path.join(localAppData, 'Chromium', 'Application', 'chrome.exe'),
            ]
            : []),
        ]);

    for (const cand of systemCandidates) {
      if (isExecutableFile(cand, isWin)) {
        return {
          path: cand,
          source: 'system',
          isHeadlessShell: false,
        };
      }
    }
  }

  return null;
}

function detectToolBinary(toolId, env = process.env, options = {}) {
  const canonical = normalizeToolId(toolId);
  const spec = TOOL_CATALOG[canonical];
  if (!spec) return null;

  const platform = normalizePlatform(options.platform || process.platform);
  if (canonical === 'chromium') {
    const hit = detectChromiumBinary(env, {
      platform,
      includeDefaultDirs: options.includeDefaultDirs,
    });
    return hit ? hit.path : null;
  }

  const bins = canonical === 'python3' && platform === 'win32'
    ? [...spec.binaries, 'py']
    : spec.binaries;

  for (const bin of bins) {
    const found = findExecutable(bin, env, {
      platform,
      includeDefaultDirs: options.includeDefaultDirs,
    });
    if (found) return found;
  }
  return null;
}

function buildChromiumLaunchArgs(extraArgs = []) {
  const args = ['--headless=new', ...REQUIRED_CHROMIUM_FLAGS];
  for (const flag of Array.isArray(extraArgs) ? extraArgs : []) {
    if (typeof flag === 'string' && flag.length > 0 && !args.includes(flag)) {
      args.push(flag);
    }
  }
  return args;
}

function verifyChromiumLaunchFlags(options = {}) {
  const repoRoot = options.repoRoot ? path.resolve(options.repoRoot) : REPO_ROOT;
  const renderExportsPath = path.join(repoRoot, 'engine', 'render_exports.mjs');
  const helperArgs = buildChromiumLaunchArgs();
  const helperMissing = REQUIRED_CHROMIUM_FLAGS.filter((flag) => !helperArgs.includes(flag));

  let renderExportsChecked = false;
  let renderExportsMissing = [...REQUIRED_CHROMIUM_FLAGS];
  let error = null;

  try {
    const st = assertNotSymlinkIfExists(renderExportsPath, 'engine/render_exports.mjs');
    if (st && st.isFile()) {
      const content = readRegularFileBounded(
        renderExportsPath,
        MAX_RENDER_EXPORTS_READ_BYTES,
        'engine/render_exports.mjs',
        repoRoot,
      );
      renderExportsChecked = true;
      const fnIdx = content.indexOf('export function buildBrowserArgs');
      let inspectText = content;
      if (fnIdx !== -1) {
        const closeIdx = content.indexOf('\n}', fnIdx);
        if (closeIdx !== -1 && closeIdx - fnIdx <= 16384) {
          inspectText = content.slice(fnIdx, closeIdx + 2);
        }
      }
      renderExportsMissing = REQUIRED_CHROMIUM_FLAGS.filter((flag) => !inspectText.includes(flag));
    } else {
      error = 'engine/render_exports.mjs not found';
    }
  } catch (err) {
    error = err ? err.message : 'Unable to inspect engine/render_exports.mjs';
  }

  const missingFlags = [...new Set([...helperMissing, ...(renderExportsChecked ? renderExportsMissing : [])])];
  const ok = helperMissing.length === 0 && (!renderExportsChecked || renderExportsMissing.length === 0);

  return {
    requiredFlags: [...REQUIRED_CHROMIUM_FLAGS],
    renderExportsChecked,
    renderExportsHasFlags: renderExportsChecked && renderExportsMissing.length === 0,
    missingFlags,
    ok,
    ...(error ? { note: scrubSecrets(error).slice(0, 140) } : {}),
  };
}

function selectTargetTools({ tools = [], categories = [] } = {}) {
  const allIds = Object.keys(TOOL_CATALOG);
  const validCategoriesList = [...VALID_CATEGORIES].join(', ');
  const validIdsList = `${allIds.join(', ')} (alias: playwright)`;

  let wantedCategories = null;
  if (Array.isArray(categories) && categories.length > 0) {
    const unknownCats = categories.filter((c) => !VALID_CATEGORIES.has(c));
    if (unknownCats.length > 0) {
      throw createUsageError(
        `Unknown category "${unknownCats.join(', ')}". Valid categories: ${validCategoriesList}`
      );
    }
    if (!categories.includes('all')) {
      wantedCategories = new Set(categories);
    }
  }

  let normalizedTools = null;
  if (Array.isArray(tools) && tools.length > 0) {
    const unknownTools = [];
    const resolved = [];
    for (const raw of tools) {
      const canonical = normalizeToolId(raw);
      if (!TOOL_CATALOG[canonical]) {
        unknownTools.push(raw);
      } else if (!resolved.includes(canonical)) {
        resolved.push(canonical);
      }
    }
    if (unknownTools.length > 0) {
      throw createUsageError(
        `Unknown tool ID(s): ${unknownTools.join(', ')}. Valid IDs: ${validIdsList}`
      );
    }
    normalizedTools = resolved;
  }

  if (normalizedTools && wantedCategories) {
    return normalizedTools.filter((id) => wantedCategories.has(TOOL_CATALOG[id].category));
  }
  if (normalizedTools) {
    return normalizedTools;
  }
  if (wantedCategories) {
    return allIds.filter((id) => wantedCategories.has(TOOL_CATALOG[id].category));
  }
  return allIds;
}

function resolveCrewConfigDir(env = process.env) {
  const fromEnv = getEnvCaseInsensitive(env, 'CREW_CONFIG_DIR');
  if (typeof fromEnv === 'string' && fromEnv.trim() && !fromEnv.includes('\0')) {
    return path.resolve(fromEnv.trim());
  }
  const home = getHomeDir(env);
  if (!home) return '';
  return path.join(path.resolve(home), '.config', 'crew');
}

function isValidOwnerId(raw) {
  return typeof raw === 'string' && OWNER_ID_RE.test(raw.trim());
}

function isTruthyEnvFlag(val) {
  if (typeof val !== 'string') return false;
  const norm = val.trim().toLowerCase();
  return norm === '1' || norm === 'true' || norm === 'yes' || norm === 'on';
}

function isEnclaveBlocked(env = process.env, explicitEnclave = false) {
  if (explicitEnclave) return true;
  if (!env || typeof env !== 'object') return false;
  return (
    isTruthyEnvFlag(getEnvCaseInsensitive(env, 'CREW_ENCLAVE')) ||
    isTruthyEnvFlag(getEnvCaseInsensitive(env, 'CREW_NO_NETWORK'))
  );
}

function parseSemver(raw) {
  if (typeof raw !== 'string') return null;
  const m = SEMVER_EXTRACT_RE.exec(raw.slice(0, 256));
  if (!m) return null;
  return [Number(m[1]), Number(m[2]), Number(m[3])];
}

function compareSemver(a, b) {
  const pa = parseSemver(a);
  const pb = parseSemver(b);
  if (!pa || !pb) return 0;
  for (let i = 0; i < 3; i += 1) {
    if (pa[i] !== pb[i]) return pa[i] < pb[i] ? -1 : 1;
  }
  return 0;
}

/**
 * Strictly offline local `crew-graph --version` probe (zero network, shell: false).
 */
function getCrewGraphVersion(binaryPath, options = {}) {
  if (!binaryPath || typeof binaryPath !== 'string') return null;
  const spawnFn = options.spawnFn || spawnSync;
  const env = scrubChildEnv(options.env || process.env);
  const timeoutMs = Math.max(500, Math.min(10000, Number(options.timeoutMs) || 3000));
  try {
    const res = spawnFn(binaryPath, ['--version'], {
      env,
      encoding: 'utf8',
      timeout: timeoutMs,
      shell: false,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    if (!res || res.error || res.status !== 0) return null;
    const text = `${res.stdout || ''} ${res.stderr || ''}`.trim();
    const parsed = parseSemver(text);
    return parsed ? parsed.join('.') : null;
  } catch {
    return null;
  }
}

/**
 * Fail-closed reader for `$CREW_CONFIG_DIR/graph-owner.json` (Option A contract).
 * Throws if `$CREW_CONFIG_DIR` or `graph-owner.json` is a symlink.
 */
function readGraphOwner(options = {}) {
  const env = options.env || process.env;
  const configDir = options.crewConfigDir
    ? path.resolve(options.crewConfigDir)
    : resolveCrewConfigDir(env);
  if (!configDir) {
    return {
      exists: false,
      owner: null,
      ownedByFlashmob: false,
      ownerFile: '$CREW_CONFIG_DIR/graph-owner.json',
      storePath: CREW_GRAPH_STORE_REL,
      delegateCommand: 'crew-flashmob graph refresh',
    };
  }
  const ownerPath = path.join(configDir, 'graph-owner.json');
  const stopDir = resolveStopDir(configDir, getHomeDir(env));

  assertNoAncestorSymlinks(ownerPath, 'graph-owner.json', stopDir);
  const st = assertNotSymlinkIfExists(ownerPath, 'graph-owner.json');
  if (!st || !st.isFile()) {
    return {
      exists: false,
      owner: null,
      ownedByFlashmob: false,
      ownerFile: '$CREW_CONFIG_DIR/graph-owner.json',
      storePath: CREW_GRAPH_STORE_REL,
      delegateCommand: 'crew-flashmob graph refresh',
    };
  }

  const raw = readRegularFileBounded(ownerPath, MAX_OWNER_FILE_BYTES, 'graph-owner.json', stopDir);
  let parsed = null;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return {
      exists: true,
      owner: null,
      ownedByFlashmob: false,
      invalid: true,
      ownerFile: '$CREW_CONFIG_DIR/graph-owner.json',
      storePath: CREW_GRAPH_STORE_REL,
      delegateCommand: 'crew-flashmob graph refresh',
    };
  }

  const owner = parsed && isValidOwnerId(parsed.owner) ? parsed.owner.trim() : null;
  return {
    exists: true,
    owner,
    ownedByFlashmob: owner === FLASHMOB_OWNER,
    ownerFile: '$CREW_CONFIG_DIR/graph-owner.json',
    storePath: typeof parsed.storePath === 'string' ? parsed.storePath : CREW_GRAPH_STORE_REL,
    delegateCommand: 'crew-flashmob graph refresh',
  };
}

/**
 * Fail-closed inspection of project `.crew/graph.json` `"owner"` field (read-only).
 */
function inspectRepoGraphOwner(repoRoot) {
  if (!repoRoot || typeof repoRoot !== 'string') {
    return { exists: false, owner: null, ownedByFlashmob: false };
  }
  const resolvedRoot = path.resolve(repoRoot);
  const graphPath = path.join(resolvedRoot, '.crew', 'graph.json');
  assertNoAncestorSymlinks(graphPath, '.crew/graph.json', resolvedRoot);
  const st = assertNotSymlinkIfExists(graphPath, '.crew/graph.json');
  if (!st || !st.isFile() || st.size === 0 || st.size > MAX_GRAPH_META_BYTES) {
    return { exists: false, owner: null, ownedByFlashmob: false };
  }
  try {
    const raw = readRegularFileBounded(graphPath, MAX_GRAPH_META_BYTES, '.crew/graph.json', resolvedRoot);
    const parsed = JSON.parse(raw);
    const owner = parsed && isValidOwnerId(parsed.owner) ? parsed.owner.trim() : null;
    return {
      exists: true,
      owner,
      ownedByFlashmob: owner === FLASHMOB_OWNER,
    };
  } catch {
    return { exists: true, owner: null, ownedByFlashmob: false };
  }
}

function buildCrewGraphArgs(subcommand = 'build', options = {}) {
  const cmd = String(subcommand || 'build').trim().toLowerCase();
  const extra = Array.isArray(options.extraArgs) ? options.extraArgs.map(String) : [];
  if (cmd === 'build' || cmd === 'refresh') {
    const args = ['build', '--json', '--owner', PACEMAKER_OWNER, '--respect-owner'];
    return [...args, ...extra];
  }
  return [cmd, '--json', ...extra];
}

function resolveGraphCommand(options = {}) {
  const env = options.env || process.env;
  const globalOwner = readGraphOwner({ env, crewConfigDir: options.crewConfigDir });
  const repoOwner = options.repoRoot ? inspectRepoGraphOwner(options.repoRoot) : { exists: false, owner: null, ownedByFlashmob: false };
  const ownedByFlashmob = Boolean(globalOwner.ownedByFlashmob || repoOwner.ownedByFlashmob);
  if (ownedByFlashmob) {
    const sub = options.subcommand
      ? (options.subcommand === 'build' ? 'build' : 'refresh')
      : (options.repoRoot && !repoOwner.exists ? 'build' : 'refresh');
    return {
      mode: 'delegate',
      owner: FLASHMOB_OWNER,
      ownedByFlashmob: true,
      binary: 'crew-flashmob',
      args: ['graph', sub],
      command: `crew-flashmob graph ${sub}`,
    };
  }
  const args = buildCrewGraphArgs(options.subcommand || 'build', { extraArgs: options.extraArgs });
  return {
    mode: 'solo',
    owner: PACEMAKER_OWNER,
    ownedByFlashmob: false,
    binary: 'crew-graph',
    args,
    command: `crew-graph ${args.join(' ')}`,
  };
}

function normalizeArch(rawArch) {
  const a = String(rawArch || process.arch).trim().toLowerCase();
  if (a === 'arm64' || a === 'aarch64') return 'arm64';
  if (a === 'x64' || a === 'x86_64' || a === 'amd64') return 'x64';
  return a;
}

function resolveCrewGraphReleaseAsset(platformInput = process.platform, archInput = process.arch) {
  const platform = normalizePlatform(platformInput);
  const arch = normalizeArch(archInput);
  const key = `${platform}:${arch}`;
  const spec = Object.prototype.hasOwnProperty.call(CREW_GRAPH_RELEASE_TARGETS, key)
    ? CREW_GRAPH_RELEASE_TARGETS[key]
    : null;
  if (!spec) return null;
  const assetName = `crew-graph-${spec.target}${spec.archiveExt}`;
  return Object.freeze({
    platform,
    arch,
    target: spec.target,
    binaryName: spec.binaryName,
    assetName,
    archiveFormat: spec.archiveFormat,
    checksumsName: 'SHA256SUMS.txt',
    downloadUrl: `${CREW_GRAPH_RELEASE_BASE_URL}/${assetName}`,
    checksumsUrl: `${CREW_GRAPH_RELEASE_BASE_URL}/SHA256SUMS.txt`,
  });
}

function parseSha256Sums(checksumsText, assetName) {
  if (typeof checksumsText !== 'string' || checksumsText.trim().length === 0) {
    throw new Error('Empty or invalid SHA256SUMS.txt content');
  }
  if (Buffer.byteLength(checksumsText, 'utf8') > MAX_CHECKSUMS_BYTES) {
    throw new Error(`Oversized SHA256SUMS.txt content (> ${MAX_CHECKSUMS_BYTES} bytes)`);
  }
  const targetAsset = String(assetName || '').trim();
  if (!targetAsset || !SAFE_ASSET_NAME_RE.test(targetAsset) || targetAsset.includes('..') || targetAsset === '.') {
    throw new Error(`Invalid release asset name for SHA-256 lookup: "${String(assetName)}"`);
  }
  let matchedHash = null;
  for (const rawLine of checksumsText.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#')) continue;
    const parts = line.match(/^([a-fA-F0-9]{64})\s+\*?(\S+)$/);
    if (!parts) continue;
    const hash = parts[1].toLowerCase();
    const entryFile = parts[2].replace(/^\.\//, '');
    if (entryFile.includes('/') || entryFile.includes('\\') || entryFile.includes('..')) continue;
    if (entryFile === targetAsset) {
      if (matchedHash && matchedHash !== hash) {
        throw new Error(`Conflicting SHA-256 entries in SHA256SUMS.txt for ${targetAsset}`);
      }
      matchedHash = hash;
    }
  }
  if (!matchedHash) {
    throw new Error(`Missing SHA-256 entry in SHA256SUMS.txt for ${targetAsset}`);
  }
  return matchedHash;
}

function verifyBinarySha256(binaryData, expectedOrChecksums, assetName = null) {
  const buf = Buffer.isBuffer(binaryData)
    ? binaryData
    : (binaryData instanceof Uint8Array ? Buffer.from(binaryData) : null);
  if (!buf || buf.length === 0) {
    throw new Error('Refusing empty or invalid binary payload during SHA-256 verification');
  }
  let expectedHex = '';
  const resolvedAsset = typeof assetName === 'string' && assetName.trim() ? assetName.trim() : null;
  if (typeof expectedOrChecksums === 'string') {
    const trimmed = expectedOrChecksums.trim();
    if (HEX_SHA256_RE.test(trimmed)) {
      expectedHex = trimmed.toLowerCase();
    } else if (resolvedAsset) {
      expectedHex = parseSha256Sums(expectedOrChecksums, resolvedAsset);
    } else {
      throw new Error('Invalid expected SHA-256 digest: expected 64 hex characters');
    }
  } else {
    throw new Error('Missing expected SHA-256 digest or SHA256SUMS.txt content');
  }

  const actualHex = crypto.createHash('sha256').update(buf).digest('hex').toLowerCase();
  const actualBuf = Buffer.from(actualHex, 'hex');
  const expectedBuf = Buffer.from(expectedHex, 'hex');
  if (actualBuf.length !== expectedBuf.length || !crypto.timingSafeEqual(actualBuf, expectedBuf)) {
    throw new Error(`SHA-256 verification failed${resolvedAsset ? ` for ${resolvedAsset}` : ''}: expected ${expectedHex}, got ${actualHex}`);
  }
  return { ok: true, sha256: actualHex, bytes: buf.length, ...(resolvedAsset ? { assetName: resolvedAsset } : {}) };
}

function readTarString(block, start, length) {
  const slice = block.subarray(start, start + length);
  const nulIdx = slice.indexOf(0);
  return (nulIdx === -1 ? slice : slice.subarray(0, nulIdx)).toString('utf8').trim();
}

function extractBinaryFromTarGz(archiveBuf, binaryName, maxBinaryBytes = MAX_RELEASE_BINARY_BYTES) {
  const maxTarBytes = Math.max(maxBinaryBytes + 1024 * 1024, 4 * 1024 * 1024);
  const tarBuf = zlib.gunzipSync(archiveBuf, { maxOutputLength: maxTarBytes });
  let offset = 0;
  while (offset + 512 <= tarBuf.length) {
    const header = tarBuf.subarray(offset, offset + 512);
    if (header.every((b) => b === 0)) break;
    const name = readTarString(header, 0, 100);
    const prefix = readTarString(header, 345, 155);
    const fullName = (prefix ? `${prefix}/${name}` : name).replace(/\\/g, '/');
    const sizeRaw = readTarString(header, 124, 12);
    const size = sizeRaw ? parseInt(sizeRaw, 8) : 0;
    if (!Number.isFinite(size) || size < 0 || offset + 512 + size > tarBuf.length) {
      throw new Error('Malformed tar archive header in crew-graph release asset');
    }
    const typeByte = header[156];
    const isRegular = typeByte === 0 || typeByte === 0x30;
    const isLink = typeByte === 0x31 || typeByte === 0x32;
    const segments = fullName.split('/').filter(Boolean);
    if (segments.includes('..')) {
      throw new Error(`Refusing path-traversal tar entry: ${fullName}`);
    }
    const base = segments.length > 0 ? segments[segments.length - 1] : '';
    if (base === binaryName) {
      if (isLink || !isRegular) {
        throw new Error(`Refusing non-regular tar entry for ${binaryName}`);
      }
      if (size === 0 || size > maxBinaryBytes) {
        throw new Error(`Refusing invalid ${binaryName} binary size (${size} bytes)`);
      }
      return Buffer.from(tarBuf.subarray(offset + 512, offset + 512 + size));
    }
    offset += 512 + Math.ceil(size / 512) * 512;
  }
  throw new Error(`Binary "${binaryName}" not found inside .tar.gz release archive`);
}

function extractBinaryFromZip(archiveBuf, binaryName, maxBinaryBytes = MAX_RELEASE_BINARY_BYTES) {
  if (archiveBuf.length < 22) {
    throw new Error('Malformed zip archive: too small');
  }
  const minEocd = Math.max(0, archiveBuf.length - 65557);
  let eocdOffset = -1;
  for (let pos = archiveBuf.length - 22; pos >= minEocd; pos -= 1) {
    if (archiveBuf.readUInt32LE(pos) === 0x06054b50) {
      eocdOffset = pos;
      break;
    }
  }
  if (eocdOffset === -1) throw new Error('Malformed zip archive: EOCD not found');
  const totalEntries = archiveBuf.readUInt16LE(eocdOffset + 10);
  const cdSize = archiveBuf.readUInt32LE(eocdOffset + 12);
  const cdOffset = archiveBuf.readUInt32LE(eocdOffset + 16);
  if (cdOffset + cdSize > archiveBuf.length) {
    throw new Error('Malformed zip archive: Central Directory out of bounds');
  }
  let ptr = cdOffset;
  for (let i = 0; i < totalEntries; i += 1) {
    if (ptr + 46 > archiveBuf.length || archiveBuf.readUInt32LE(ptr) !== 0x02014b4d) {
      throw new Error('Malformed zip archive: invalid Central Directory entry');
    }
    const method = archiveBuf.readUInt16LE(ptr + 10);
    const compSize = archiveBuf.readUInt32LE(ptr + 20);
    const uncompSize = archiveBuf.readUInt32LE(ptr + 24);
    const nameLen = archiveBuf.readUInt16LE(ptr + 28);
    const extraLen = archiveBuf.readUInt16LE(ptr + 30);
    const commentLen = archiveBuf.readUInt16LE(ptr + 32);
    const extAttrs = archiveBuf.readUInt32LE(ptr + 38);
    const localHeaderOffset = archiveBuf.readUInt32LE(ptr + 42);
    const entryName = archiveBuf.subarray(ptr + 46, ptr + 46 + nameLen).toString('utf8').replace(/\\/g, '/');
    ptr += 46 + nameLen + extraLen + commentLen;
    const segments = entryName.split('/').filter(Boolean);
    if (segments.includes('..')) {
      throw new Error(`Refusing path-traversal zip entry: ${entryName}`);
    }
    const base = segments.length > 0 ? segments[segments.length - 1] : '';
    if (base !== binaryName) continue;
    const unixMode = (extAttrs >>> 16) & 0o170000;
    if (unixMode === 0o120000) {
      throw new Error(`Refusing symlink zip entry for ${binaryName}`);
    }
    if (uncompSize === 0 || uncompSize > maxBinaryBytes) {
      throw new Error(`Refusing invalid ${binaryName} binary size (${uncompSize} bytes)`);
    }
    if (localHeaderOffset + 30 > archiveBuf.length || archiveBuf.readUInt32LE(localHeaderOffset) !== 0x04034b50) {
      throw new Error('Malformed zip archive: invalid local file header');
    }
    const lNameLen = archiveBuf.readUInt16LE(localHeaderOffset + 26);
    const lExtraLen = archiveBuf.readUInt16LE(localHeaderOffset + 28);
    const dataStart = localHeaderOffset + 30 + lNameLen + lExtraLen;
    if (dataStart + compSize > archiveBuf.length) {
      throw new Error('Malformed zip archive: compressed entry out of bounds');
    }
    const compSlice = archiveBuf.subarray(dataStart, dataStart + compSize);
    if (method === 0) return Buffer.from(compSlice);
    if (method === 8) return zlib.inflateRawSync(compSlice, { maxOutputLength: maxBinaryBytes });
    throw new Error(`Unsupported zip compression method (${method}) for ${binaryName}`);
  }
  throw new Error(`Binary "${binaryName}" not found inside .zip release archive`);
}

function installCrewGraphFromRelease({
  asset,
  curlBin,
  installDir,
  env = process.env,
  spawnFn = spawnSync,
  timeoutMs = 120000,
}) {
  if (!asset || !curlBin) {
    return { ok: false, exitCode: 1, error: 'Missing release asset metadata or curl executable' };
  }
  const safeEnv = scrubChildEnv(env);
  const sumsRes = spawnFn(
    curlBin,
    ['-fsSL', '--proto', '=https', '--tlsv1.2', '--max-time', '60', asset.checksumsUrl],
    { env: safeEnv, encoding: 'utf8', timeout: timeoutMs, shell: false, maxBuffer: MAX_CHECKSUMS_BYTES + 4096 }
  );
  if (!sumsRes || sumsRes.error || sumsRes.status !== 0) {
    const errMsg = (sumsRes && sumsRes.error && sumsRes.error.message)
      || String((sumsRes && (sumsRes.stderr || sumsRes.stdout)) || 'Failed to download SHA256SUMS.txt').trim();
    return { ok: false, exitCode: (sumsRes && typeof sumsRes.status === 'number') ? sumsRes.status : -1, error: errMsg };
  }

  let expectedHex;
  try {
    expectedHex = parseSha256Sums(String(sumsRes.stdout || ''), asset.assetName);
  } catch (err) {
    return { ok: false, exitCode: 1, error: err.message };
  }

  const binRes = spawnFn(
    curlBin,
    ['-fsSL', '--proto', '=https', '--tlsv1.2', '--max-time', '120', asset.downloadUrl],
    { env: safeEnv, encoding: null, timeout: timeoutMs, shell: false, maxBuffer: MAX_RELEASE_BINARY_BYTES + 4 * 1024 * 1024 }
  );
  if (!binRes || binRes.error || binRes.status !== 0 || !Buffer.isBuffer(binRes.stdout)) {
    const errMsg = (binRes && binRes.error && binRes.error.message)
      || String((binRes && binRes.stderr) ? binRes.stderr.toString('utf8') : 'Failed to download crew-graph archive').trim();
    return { ok: false, exitCode: (binRes && typeof binRes.status === 'number') ? binRes.status : -1, error: errMsg };
  }

  try {
    const verified = verifyBinarySha256(binRes.stdout, expectedHex, asset.assetName);
    const extracted = asset.archiveFormat === 'zip'
      ? extractBinaryFromZip(binRes.stdout, asset.binaryName)
      : extractBinaryFromTarGz(binRes.stdout, asset.binaryName);
    const home = getHomeDir(env);
    const targetDir = installDir ? path.resolve(installDir) : path.join(path.resolve(home), '.local', 'bin');
    const destPath = path.join(targetDir, asset.binaryName);
    const stopDir = resolveStopDir(targetDir, home);
    writeFileAtomic(destPath, extracted, 0o755, 'crew-graph binary', stopDir);
    return { ok: true, exitCode: 0, installedPath: destPath, sha256: verified.sha256, bytes: extracted.length, error: null };
  } catch (err) {
    return { ok: false, exitCode: 1, error: err.message };
  }
}

function resolveInstallCommand(toolId, {
  platform = process.platform,
  arch = process.arch,
  managers = {},
  noSudo = false,
  isRoot = (typeof process.getuid === 'function' ? process.getuid() === 0 : false),
} = {}) {
  const canonical = normalizeToolId(toolId);
  const plat = normalizePlatform(platform);
  const recipe = TOOL_INSTALL_RECIPES[canonical];
  if (!recipe) return null;
  const strategies = recipe[plat] || [];

  for (const strat of strategies) {
    if (strat.manager === 'github-release' && canonical === 'crew-graph') {
      const asset = resolveCrewGraphReleaseAsset(plat, arch);
      const curlBin = managers.curl;
      if (!asset || !curlBin) continue;
      return {
        manager: 'github-release',
        binary: curlBin,
        args: ['-fsSL', '--proto', '=https', '--tlsv1.2', asset.downloadUrl],
        display: `github-release ${asset.downloadUrl} (sha256-verified)`,
        releaseAsset: asset,
        note: strat.note || null,
        homepage: recipe.homepage,
      };
    }

    const mgrBin = managers[strat.manager];
    if (!mgrBin) continue;

    if (strat.needsRoot && plat === 'linux' && !isRoot) {
      if (noSudo || !managers.sudo) continue;
      return {
        manager: strat.manager,
        binary: managers.sudo,
        args: [mgrBin, ...strat.args],
        display: `sudo ${path.basename(mgrBin)} ${strat.args.join(' ')}`,
        note: strat.note || null,
        homepage: recipe.homepage,
      };
    }

    return {
      manager: strat.manager,
      binary: mgrBin,
      args: [...strat.args],
      display: `${path.basename(mgrBin)} ${strat.args.join(' ')}`,
      note: strat.note || null,
      homepage: recipe.homepage,
    };
  }

  return {
    manager: null,
    binary: null,
    args: [],
    display: null,
    note: `No supported package manager found on PATH for ${canonical} on ${plat}. Install manually: ${recipe.homepage}`,
    homepage: recipe.homepage,
    suggestedManagers: [...new Set(strategies.map((s) => s.manager))],
  };
}

function resolveWindowsSafeInvocation(binary, args, env = process.env, options = {}) {
  const platform = normalizePlatform(options.platform || process.platform);
  if (platform !== 'win32' || typeof binary !== 'string') {
    return { binary, args: Array.isArray(args) ? [...args] : [] };
  }
  const lower = binary.toLowerCase();
  if (!lower.endsWith('.cmd') && !lower.endsWith('.bat')) {
    return { binary, args: Array.isArray(args) ? [...args] : [] };
  }

  // Prefer regular, non-symlink sibling .ps1 executed directly by pwsh/powershell with shell: false
  const siblingPs1 = `${binary.slice(0, -4)}.ps1`;
  try {
    const st = assertNotSymlinkIfExists(siblingPs1, 'Windows PowerShell shim');
    if (st && st.isFile()) {
      const pwsh = findExecutable('pwsh', env, { platform, includeDefaultDirs: options.includeDefaultDirs })
        || findExecutable('powershell', env, { platform, includeDefaultDirs: options.includeDefaultDirs })
        || 'powershell.exe';
      return {
        binary: pwsh,
        args: ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', siblingPs1, ...(Array.isArray(args) ? args : [])],
      };
    }
  } catch {
    // Refuse symlinked or inaccessible sibling .ps1
  }

  return { binary, args: Array.isArray(args) ? [...args] : [] };
}

function buildInstallPlan(options = {}) {
  const env = options.env || process.env;
  const platform = normalizePlatform(options.platform || process.platform);
  const arch = normalizeArch(options.arch || process.arch);
  const managers = options.managers || detectPackageManagers(env, {
    platform,
    includeDefaultDirs: options.includeDefaultDirs,
  });
  const explicitTools = (options.tools || []).map(normalizeToolId);
  const selectedIds = selectTargetTools({
    tools: options.tools || [],
    categories: options.categories || [],
  });
  const noSudo = Boolean(options.noSudo);
  const upgrade = Boolean(options.upgrade);
  const enclave = isEnclaveBlocked(env, Boolean(options.enclave));
  const isRoot = typeof options.isRoot === 'boolean'
    ? options.isRoot
    : (typeof process.getuid === 'function' ? process.getuid() === 0 : false);

  const chromiumFlags = verifyChromiumLaunchFlags({ repoRoot: options.repoRoot });
  const globalGraphOwner = readGraphOwner({ env, crewConfigDir: options.crewConfigDir });
  const repoGraphOwner = options.repoRoot
    ? inspectRepoGraphOwner(options.repoRoot)
    : { exists: false, owner: null, ownedByFlashmob: false };
  const ownedByFlashmob = Boolean(globalGraphOwner.ownedByFlashmob || repoGraphOwner.ownedByFlashmob);
  const graphOwner = {
    owner: ownedByFlashmob ? FLASHMOB_OWNER : (globalGraphOwner.owner || repoGraphOwner.owner || PACEMAKER_OWNER),
    ownedByFlashmob,
    ownerFile: globalGraphOwner.ownerFile,
    storePath: CREW_GRAPH_STORE_REL,
    delegateCommand: ownedByFlashmob
      ? (options.repoRoot && !repoGraphOwner.exists ? 'crew-flashmob graph build' : 'crew-flashmob graph refresh')
      : 'crew-graph build --json --owner pacemaker --respect-owner',
  };

  const items = selectedIds.map((id) => {
    const spec = TOOL_CATALOG[id];
    let installedPath = null;
    let chromiumSource = null;

    if (!options.skipDetectInstalled) {
      if (id === 'chromium') {
        const hit = detectChromiumBinary(env, {
          platform,
          includeDefaultDirs: options.includeDefaultDirs,
        });
        installedPath = hit ? hit.path : null;
        chromiumSource = hit ? hit.source : null;
      } else {
        installedPath = detectToolBinary(id, env, {
          platform,
          includeDefaultDirs: options.includeDefaultDirs,
        });
      }
    }

    const minVersion = spec.minVersion || null;
    const installedVersion = (id === 'crew-graph' && installedPath && !options.skipVersionProbe)
      ? getCrewGraphVersion(installedPath, { env, spawnFn: options.versionSpawnFn })
      : null;
    const outdated = Boolean(
      installedVersion && minVersion && compareSemver(installedVersion, minVersion) < 0
    );
    const upgradeHint = (id === 'crew-graph' && outdated)
      ? (ownedByFlashmob ? 'crew-flashmob graph upgrade' : 'node scripts/install-tools.js --tools crew-graph --upgrade')
      : null;

    const explicitCrewGraph = id === 'crew-graph' && explicitTools.includes('crew-graph');
    if (id === 'crew-graph' && ownedByFlashmob && !explicitCrewGraph) {
      const action = installedPath
        ? (upgrade ? 'delegated-to-flashmob' : 'already-installed')
        : 'delegated-to-flashmob';
      let note;
      if (installedPath && outdated) {
        note = `crew-graph v${installedVersion} is OUTDATED (< v${minVersion}); owned by CrewFlashMob — run \`crew-flashmob graph upgrade\`.`;
      } else if (installedPath && upgrade) {
        note = 'Graph tooling is owned by CrewFlashMob ($CREW_CONFIG_DIR/graph-owner.json); run `crew-flashmob graph upgrade` or pass `--tools crew-graph --upgrade` explicitly.';
      } else if (installedPath) {
        note = 'Graph tooling is owned by CrewFlashMob ($CREW_CONFIG_DIR/graph-owner.json); use `crew-flashmob graph build` (or `refresh`) to update.';
      } else {
        note = 'Graph tooling is owned by CrewFlashMob ($CREW_CONFIG_DIR/graph-owner.json). Run `crew-flashmob graph build` or pass `--tools crew-graph` explicitly.';
      }
      return {
        id,
        category: spec.category,
        binaries: [...spec.binaries],
        optional: spec.optional,
        installed: Boolean(installedPath),
        installedPath: installedPath || null,
        ...(minVersion ? { installedVersion, minVersion, outdated, ...(upgradeHint ? { upgradeHint } : {}) } : {}),
        managedBy: FLASHMOB_OWNER,
        action,
        manager: null,
        binary: null,
        args: [],
        command: null,
        note,
        homepage: CREW_GRAPH_REPO_URL,
        suggestedManagers: [],
      };
    }

    const plan = resolveInstallCommand(id, { platform, arch, managers, noSudo, isRoot });
    const wantsUpgrade = Boolean(installedPath && upgrade);
    const effectiveArgs = plan
      ? (wantsUpgrade && plan.manager === 'cargo' && !plan.args.includes('--force')
        ? [...plan.args.slice(0, -1), '--force', plan.args[plan.args.length - 1]]
        : [...plan.args])
      : [];
    const effectiveCommand = plan && plan.display
      ? (wantsUpgrade && plan.manager === 'cargo' && !plan.args.includes('--force')
        ? `${path.basename(plan.binary || plan.manager)} ${effectiveArgs.join(' ')}`
        : plan.display)
      : null;

    let action;
    if (installedPath && !wantsUpgrade) {
      action = 'already-installed';
    } else if (enclave) {
      action = 'enclave-blocked';
    } else if (plan && plan.binary) {
      action = wantsUpgrade ? 'upgrade' : 'install';
    } else {
      action = 'manual-required';
    }

    let note = plan ? plan.note : null;
    if (action === 'enclave-blocked') {
      note = `Enclave mode blocks outbound package-manager ${wantsUpgrade ? 'upgrade' : 'installation'} for ${id}; pre-provision offline binary manually.`;
    } else if (installedPath && outdated && !wantsUpgrade) {
      note = `crew-graph v${installedVersion} is OUTDATED (< v${minVersion}); run \`${upgradeHint}\` (or \`crew-flashmob graph upgrade\`).`;
    }

    return {
      id,
      category: spec.category,
      binaries: [...spec.binaries],
      optional: spec.optional,
      installed: Boolean(installedPath),
      installedPath: installedPath || null,
      ...(minVersion ? { installedVersion, minVersion, outdated, ...(upgradeHint ? { upgradeHint } : {}) } : {}),
      ...(id === 'crew-graph'
        ? {
          managedBy: ownedByFlashmob ? FLASHMOB_OWNER : PACEMAKER_OWNER,
          ...(plan && plan.releaseAsset ? { releaseAsset: plan.releaseAsset } : {}),
        }
        : {}),
      ...(id === 'chromium'
        ? {
          chromiumSource,
          requiredFlags: [...REQUIRED_CHROMIUM_FLAGS],
          headlessFlagsVerified: chromiumFlags.ok,
        }
        : {}),
      action,
      manager: enclave ? null : (plan ? plan.manager : null),
      binary: enclave ? null : (plan ? plan.binary : null),
      args: enclave ? [] : effectiveArgs,
      command: enclave ? null : effectiveCommand,
      note,
      homepage: plan ? plan.homepage : null,
      suggestedManagers: (plan && plan.suggestedManagers) || [],
    };
  });

  return {
    platform,
    arch,
    enclave,
    upgrade,
    managers: Object.keys(managers).sort(),
    chromiumFlags,
    graphOwner,
    totalSelected: items.length,
    alreadyInstalled: items.filter((i) => i.installed && i.action === 'already-installed').length,
    outdatedCount: items.filter((i) => Boolean(i.outdated)).length,
    toInstall: items.filter((i) => i.action === 'install' || i.action === 'upgrade').length,
    delegatedToFlashmob: items.filter((i) => i.action === 'delegated-to-flashmob').length,
    enclaveBlocked: items.filter((i) => i.action === 'enclave-blocked').length,
    manualRequired: items.filter((i) => i.action === 'manual-required').length,
    items,
  };
}

function executeInstallPlan(plan, options = {}) {
  const dryRun = Boolean(options.dryRun);
  const enclave = Boolean(options.enclave || (plan && plan.enclave));
  const env = scrubChildEnv(options.env || process.env);
  const spawnFn = options.spawnFn || spawnSync;
  const failFast = Boolean(options.failFast);
  const timeoutMs = Math.max(10000, Number(options.timeoutMs) || 300000);
  const onProgress = typeof options.onProgress === 'function' ? options.onProgress : null;

  const results = [];
  for (const item of plan.items || []) {
    if (item.action === 'already-installed') {
      const rec = { ...item, status: 'skipped-installed', ok: true };
      results.push(rec);
      if (onProgress) onProgress(rec);
      continue;
    }
    if (item.action === 'delegated-to-flashmob') {
      const rec = { ...item, status: 'delegated-to-flashmob', ok: true };
      results.push(rec);
      if (onProgress) onProgress(rec);
      continue;
    }
    if (enclave || item.action === 'enclave-blocked') {
      const rec = {
        ...item,
        action: 'enclave-blocked',
        manager: null,
        binary: null,
        args: [],
        command: null,
        status: 'enclave-blocked',
        ok: false,
        note: item.note || `Enclave mode blocks outbound package-manager installation for ${item.id}.`,
      };
      results.push(rec);
      if (onProgress) onProgress(rec);
      continue;
    }
    if (item.action === 'manual-required' || !item.binary) {
      const rec = { ...item, status: 'manual-required', ok: false };
      results.push(rec);
      if (onProgress) onProgress(rec);
      continue;
    }
    if (dryRun) {
      const rec = { ...item, status: item.action === 'upgrade' ? 'would-upgrade' : 'would-install', ok: true };
      results.push(rec);
      if (onProgress) onProgress(rec);
      continue;
    }

    if (item.id === 'crew-graph' && item.manager === 'github-release' && item.releaseAsset) {
      const dlRes = installCrewGraphFromRelease({
        asset: item.releaseAsset,
        curlBin: item.binary,
        installDir: options.installDir,
        env,
        spawnFn,
        timeoutMs,
      });
      const rec = {
        ...item,
        installed: dlRes.ok,
        installedPath: dlRes.ok ? dlRes.installedPath : item.installedPath,
        sha256: dlRes.sha256 || null,
        status: dlRes.ok ? 'installed' : 'failed',
        ok: dlRes.ok,
        exitCode: dlRes.exitCode,
        error: dlRes.error ? scrubSecrets(dlRes.error).slice(0, 400) : null,
      };
      results.push(rec);
      if (onProgress) onProgress(rec);
      if (!dlRes.ok && failFast) break;
      continue;
    }

    const inv = resolveWindowsSafeInvocation(item.binary, item.args, env, {
      platform: plan.platform,
      includeDefaultDirs: options.includeDefaultDirs,
    });
    const res = spawnFn(inv.binary, inv.args, {
      env,
      encoding: 'utf8',
      timeout: timeoutMs,
      shell: false,
      stdio: options.inheritStdio ? 'inherit' : ['ignore', 'pipe', 'pipe'],
    });
    const ok = Boolean(res) && !res.error && res.status === 0;
    const rawError = res && res.error
      ? res.error.message
      : (!ok ? String((res && (res.stderr || res.stdout)) || '').trim() : null);
    const rec = {
      ...item,
      status: ok ? 'installed' : 'failed',
      ok,
      exitCode: res && typeof res.status === 'number' ? res.status : -1,
      error: rawError ? scrubSecrets(rawError).slice(0, 400) : null,
    };
    results.push(rec);
    if (onProgress) onProgress(rec);
    if (!ok && failFast) {
      break;
    }
  }

  const installedCount = results.filter((r) => r.status === 'installed').length;
  const failedCount = results.filter((r) => r.status === 'failed').length;
  const delegatedCount = results.filter((r) => r.status === 'delegated-to-flashmob').length;
  const enclaveBlockedCount = results.filter((r) => r.status === 'enclave-blocked').length;
  const manualCount = results.filter((r) => r.status === 'manual-required').length;

  return {
    platform: plan.platform,
    dryRun,
    enclave,
    managers: plan.managers,
    chromiumFlags: plan.chromiumFlags,
    graphOwner: plan.graphOwner || null,
    summary: {
      total: plan.totalSelected,
      alreadyInstalled: plan.alreadyInstalled,
      outdated: typeof plan.outdatedCount === 'number' ? plan.outdatedCount : results.filter((r) => Boolean(r.outdated)).length,
      installed: installedCount,
      wouldInstall: results.filter((r) => r.status === 'would-install').length,
      wouldUpgrade: results.filter((r) => r.status === 'would-upgrade').length,
      delegatedToFlashmob: delegatedCount,
      enclaveBlocked: enclaveBlockedCount,
      failed: failedCount,
      manualRequired: manualCount,
    },
    results,
  };
}

function formatJsonReport(report, options = {}) {
  const maxBytes = Math.max(512, Number(options.maxBytes) || MAX_JSON_REPORT_BYTES);
  const byteLen = (str) => Buffer.byteLength(str, 'utf8');
  const homeDirs = options.redactHome ? collectHomeDirs(options.env || process.env) : [];
  const payload = options.redactHome ? redactHomeInValue(report, homeDirs) : report;

  const pretty = `${JSON.stringify(payload, null, 2)}\n`;
  if (byteLen(pretty) <= maxBytes) return pretty;

  const compactFull = `${JSON.stringify(payload)}\n`;
  if (byteLen(compactFull) <= maxBytes) return compactFull;

  // Step 1: Slim verbose per-tool fields while preserving core status and Chromium flag audit
  const slim = {
    platform: payload.platform,
    dryRun: payload.dryRun,
    enclave: Boolean(payload.enclave),
    managers: payload.managers,
    chromiumFlags: payload.chromiumFlags,
    ...(payload.graphOwner ? { graphOwner: payload.graphOwner } : {}),
    summary: payload.summary,
    results: (payload.results || []).map((r) => ({
      id: r.id,
      category: r.category,
      installed: r.installed,
      action: r.action,
      status: r.status,
      ok: r.ok,
      ...(r.managedBy ? { managedBy: r.managedBy } : {}),
      ...(r.installedVersion ? { installedVersion: r.installedVersion } : {}),
      ...(r.minVersion ? { minVersion: r.minVersion } : {}),
      ...(typeof r.outdated === 'boolean' ? { outdated: r.outdated } : {}),
      ...(r.upgradeHint ? { upgradeHint: r.upgradeHint } : {}),
      ...(r.installedPath ? { installedPath: path.basename(r.installedPath) } : {}),
      ...(r.manager ? { manager: r.manager } : {}),
      ...(r.command && !r.installed ? { command: r.command } : {}),
      ...(r.requiredFlags ? { requiredFlags: r.requiredFlags } : {}),
      ...(r.error ? { error: String(r.error).slice(0, 120) } : {}),
    })),
  };

  let out = `${JSON.stringify(slim)}\n`;
  if (byteLen(out) <= maxBytes) return out;

  // Step 2: Further slim results while preserving summary & chromiumFlags
  slim.results = (payload.results || []).map((r) => ({
    id: r.id,
    category: r.category,
    installed: r.installed,
    status: r.status,
    ok: r.ok,
  }));
  out = `${JSON.stringify(slim)}\n`;
  if (byteLen(out) <= maxBytes) return out;

  // Step 3: Defensive hard-cap trim preserving summary & chromiumFlags via O(N log N) binary search
  slim.truncated = true;
  if (slim.results.length > 0 && byteLen(`${JSON.stringify(slim)}\n`) > maxBytes) {
    const allResults = slim.results;
    let lo = 0;
    let hi = allResults.length - 1;
    let best = 0;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      slim.results = allResults.slice(0, mid);
      if (byteLen(`${JSON.stringify(slim)}\n`) <= maxBytes) {
        best = mid;
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }
    slim.results = allResults.slice(0, best);
  }
  out = `${JSON.stringify(slim)}\n`;
  if (byteLen(out) <= maxBytes) return out;

  // Step 4: Guaranteed minimal fallback strictly <= maxBytes
  const minimal = {
    platform: slim.platform,
    dryRun: slim.dryRun,
    summary: slim.summary,
    chromiumFlagsOk: Boolean(slim.chromiumFlags && slim.chromiumFlags.ok),
    truncated: true,
  };
  out = `${JSON.stringify(minimal)}\n`;
  if (byteLen(out) <= maxBytes) return out;

  const tiny = { truncated: true, ok: Boolean(payload.summary && payload.summary.failed === 0) };
  out = `${JSON.stringify(tiny)}\n`;
  return byteLen(out) <= maxBytes ? out : '{}\n';
}

function parseCsvArg(rawValue, flagName) {
  if (typeof rawValue !== 'string' || !rawValue.trim()) {
    throw createUsageError(`Option ${flagName} requires a non-empty comma-separated value.`);
  }
  const values = rawValue
    .split(',')
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);
  if (values.length === 0) {
    throw createUsageError(`Option ${flagName} requires a non-empty comma-separated value.`);
  }
  return values;
}

function parseCliArgs(argv = []) {
  const opts = {
    dryRun: false,
    checkOnly: false,
    listOnly: false,
    upgrade: false,
    enclave: false,
    json: false,
    noSudo: false,
    failFast: false,
    redactHome: false,
    help: false,
    platform: null,
    categories: [],
    tools: [],
  };

  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === '--dry-run') {
      opts.dryRun = true;
    } else if (a === '--check') {
      opts.checkOnly = true;
      opts.dryRun = true;
    } else if (a === '--list') {
      opts.listOnly = true;
      opts.checkOnly = true;
      opts.dryRun = true;
    } else if (a === '--upgrade') {
      opts.upgrade = true;
    } else if (a === '--enclave') {
      opts.enclave = true;
    } else if (a === '--json') {
      opts.json = true;
    } else if (a === '--no-sudo') {
      opts.noSudo = true;
    } else if (a === '--fail-fast') {
      opts.failFast = true;
    } else if (a === '--redact-home') {
      opts.redactHome = true;
    } else if (a === '-h' || a === '--help') {
      opts.help = true;
    } else if (a === '--platform') {
      const next = argv[i + 1];
      if (!next || next.startsWith('-')) {
        throw createUsageError('Option --platform requires a value (darwin, linux, or win32).');
      }
      opts.platform = argv[++i];
    } else if (a.startsWith('--platform=')) {
      const val = a.slice('--platform='.length);
      if (!val.trim()) {
        throw createUsageError('Option --platform requires a value (darwin, linux, or win32).');
      }
      opts.platform = val;
    } else if (a === '--category' || a === '--categories') {
      const next = argv[i + 1];
      if (!next || next.startsWith('-')) {
        throw createUsageError(`Option ${a} requires a comma-separated value.`);
      }
      opts.categories.push(...parseCsvArg(argv[++i], a));
    } else if (a.startsWith('--category=') || a.startsWith('--categories=')) {
      opts.categories.push(...parseCsvArg(a.slice(a.indexOf('=') + 1), '--category'));
    } else if (a === '--tool' || a === '--tools') {
      const next = argv[i + 1];
      if (!next || next.startsWith('-')) {
        throw createUsageError(`Option ${a} requires a comma-separated value.`);
      }
      opts.tools.push(...parseCsvArg(argv[++i], a));
    } else if (a.startsWith('--tool=') || a.startsWith('--tools=')) {
      opts.tools.push(...parseCsvArg(a.slice(a.indexOf('=') + 1), '--tools'));
    } else {
      throw createUsageError(`Unknown option: ${a}`);
    }
  }
  return opts;
}

function printUsage() {
  console.log([
    'PaceMaker Cross-Platform Local Toolchain Installer (macOS / Linux / Windows)',
    '',
    'Usage: node scripts/install-tools.js [options]',
    '',
    'Options:',
    '  --check                         Inspect installed status & Chromium keychain flags (no installs)',
    '  --list                          List PaceMaker optional tools, categories & install status',
    '  --dry-run                       Preview exact install plan without executing subprocesses',
    '  --upgrade                       Re-install / upgrade already-installed tools (e.g., crew-graph via release or cargo --force)',
    '  --enclave                       Air-gapped enclave mode: zero outbound installs/upgrades (fail-closed if missing)',
    '  --category <csv>                Filter by category: graph,analytics,runtime,dora,exports,video,all',
    '  --tools <csv>                   Filter by tool IDs: crew-graph,duckdb,python3,uv,gh,chromium (playwright),ffmpeg',
    '  --platform <darwin|linux|win32> Override OS target for --dry-run / --check inspection',
    '  --no-sudo                       Skip Linux root package managers (use user-space managers only)',
    '  --fail-fast                     Stop on first install failure (default: continue remaining)',
    '  --redact-home                   Redact local home directory paths to ~ in output',
    '  --json                          Output compact machine-readable JSON summary (<= 8 KiB)',
    '  -h, --help                      Show this help text',
    '',
    'Supported tools (7):',
    `  ${Object.keys(TOOL_CATALOG).join(', ')} (alias: playwright -> chromium)`,
    '',
    'Security:',
    '  - Strictly opt-in: PaceMaker NEVER auto-installs tools during agent turns or audits.',
    '  - Runs all package managers with shell: false, strict argv arrays, and scrubbed environment.',
    `  - Enforces headless Chromium flags: ${REQUIRED_CHROMIUM_FLAGS.join(' ')}`,
  ].join('\n'));
}

function main(argv = process.argv.slice(2)) {
  let opts;
  try {
    opts = parseCliArgs(argv);
  } catch (err) {
    console.error(`[pacemaker-install-tools] ${err.message}`);
    process.exit(err.exitCode || 2);
  }

  if (opts.help) {
    printUsage();
    process.exit(0);
  }

  let plan;
  try {
    plan = buildInstallPlan({
      platform: opts.platform || process.platform,
      categories: opts.categories,
      tools: opts.tools,
      noSudo: opts.noSudo,
      upgrade: opts.upgrade,
      enclave: opts.enclave,
    });
  } catch (err) {
    console.error(`[pacemaker-install-tools] ${err.message}`);
    process.exit(err.exitCode || 2);
  }

  const homeDirs = opts.redactHome ? collectHomeDirs(process.env) : [];
  const fmtText = (str) => (opts.redactHome ? redactHomeString(str, homeDirs) : scrubSecrets(str));

  if (!opts.json) {
    console.log(
      `PaceMaker Toolchain Installer (${plan.platform}${plan.enclave ? ', enclave' : ''}) — detected package managers: ${plan.managers.join(', ') || 'none'}`
    );
  }

  const report = executeInstallPlan(plan, {
    dryRun: opts.dryRun,
    enclave: opts.enclave,
    failFast: opts.failFast,
    inheritStdio: !opts.json && !opts.dryRun && !opts.enclave,
    onProgress: (rec) => {
      if (opts.json) return;
      if (rec.status === 'skipped-installed') {
        const verSuffix = rec.installedVersion
          ? ` (v${rec.installedVersion}${rec.outdated ? `, OUTDATED < v${rec.minVersion}; run \`${rec.upgradeHint || 'crew-flashmob graph upgrade'}\`` : ''})`
          : '';
        const extra = rec.id === 'chromium'
          ? ` [flags=${rec.headlessFlagsVerified ? 'ok' : 'check'}]`
          : (rec.managedBy === FLASHMOB_OWNER ? ' [owner=crew-flashmob]' : '');
        console.log(`  [ok]     ${rec.id.padEnd(10)} (${rec.category.padEnd(9)}) installed at ${fmtText(rec.installedPath)}${verSuffix}${extra}`);
      } else if (rec.status === 'delegated-to-flashmob') {
        console.log(`  [owner]  ${rec.id.padEnd(10)} (${rec.category.padEnd(9)}) ${fmtText(rec.note || '')}`);
      } else if (rec.status === 'would-install' || rec.status === 'would-upgrade') {
        console.log(`  [plan]   ${rec.id.padEnd(10)} (${rec.category.padEnd(9)}) -> ${fmtText(rec.command)}`);
      } else if (rec.status === 'enclave-blocked') {
        console.log(`  [enclave] ${rec.id.padEnd(9)} (${rec.category.padEnd(9)}) ${fmtText(rec.note || '')}`);
      } else if (rec.status === 'installed') {
        console.log(`  [added]  ${rec.id.padEnd(10)} (${rec.category.padEnd(9)}) installed via ${rec.manager}`);
      } else if (rec.status === 'manual-required') {
        console.log(`  [manual] ${rec.id.padEnd(10)} (${rec.category.padEnd(9)}) ${fmtText(rec.note || '')}`);
      } else {
        console.log(`  [failed] ${rec.id.padEnd(10)} (${rec.category.padEnd(9)}) ${fmtText(rec.command || '')} -> ${fmtText(rec.error || `exit ${rec.exitCode}`)}`);
      }
    },
  });

  if (opts.json) {
    process.stdout.write(formatJsonReport(report, {
      maxBytes: MAX_JSON_REPORT_BYTES,
      redactHome: opts.redactHome,
      env: process.env,
    }));
  } else {
    const s = report.summary;
    const cf = report.chromiumFlags;
    console.log('');
    console.log(
      `Chromium flags (${REQUIRED_CHROMIUM_FLAGS.join(' ')}): ${cf && cf.ok ? 'verified' : 'MISSING'}`
    );
    console.log(
      `Summary: total=${s.total} installed=${s.alreadyInstalled + s.installed} `
      + (opts.dryRun ? `wouldInstall=${s.wouldInstall} ` : `newlyInstalled=${s.installed} failed=${s.failed} `)
      + (s.enclaveBlocked > 0 ? `enclaveBlocked=${s.enclaveBlocked} ` : '')
      + `manualRequired=${s.manualRequired}`
    );
  }

  if (!opts.dryRun && opts.enclave && report.summary.enclaveBlocked > 0) {
    process.exit(2);
  }
  if (!opts.dryRun && report.summary.failed > 0) {
    process.exit(1);
  }
}

if (require.main === module) {
  main();
}

module.exports = {
  CREW_GRAPH_REPO,
  CREW_GRAPH_REPO_URL,
  CREW_GRAPH_GIT_URL,
  CREW_GRAPH_RELEASE_BASE_URL,
  CREW_GRAPH_RELEASE_TARGETS,
  MIN_CREW_GRAPH_VERSION,
  FLASHMOB_OWNER,
  PACEMAKER_OWNER,
  CREW_GRAPH_STORE_REL,
  TOOL_CATALOG,
  TOOL_INSTALL_RECIPES,
  TOOL_ALIASES,
  PACKAGE_MANAGER_BINARIES,
  VALID_CATEGORIES,
  REQUIRED_CHROMIUM_FLAGS,
  SCRUBBED_ENV_KEYS,
  ALLOWED_WIN_PATHEXT,
  MAX_JSON_REPORT_BYTES,
  scrubChildEnv,
  scrubSecrets,
  getHomeDir,
  resolveCrewConfigDir,
  isEnclaveBlocked,
  parseSemver,
  compareSemver,
  getCrewGraphVersion,
  readGraphOwner,
  inspectRepoGraphOwner,
  buildCrewGraphArgs,
  resolveGraphCommand,
  resolveCrewGraphReleaseAsset,
  parseSha256Sums,
  verifyBinarySha256,
  extractBinaryFromTarGz,
  extractBinaryFromZip,
  installCrewGraphFromRelease,
  filterWindowsPathext,
  redactHomeString,
  assertRegularNonSymlinkFile,
  isExecutableFile,
  findExecutable,
  detectPackageManagers,
  findPlaywrightBinaries,
  detectChromiumBinary,
  detectToolBinary,
  buildChromiumLaunchArgs,
  verifyChromiumLaunchFlags,
  normalizePlatform,
  normalizeToolId,
  selectTargetTools,
  resolveInstallCommand,
  resolveWindowsSafeInvocation,
  buildInstallPlan,
  executeInstallPlan,
  formatJsonReport,
  parseCliArgs,
  printUsage,
};
