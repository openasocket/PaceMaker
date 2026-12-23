'use strict';

// Shared utilities for PaceMaker (Cadence Carl / Cadence Clara) hooks & plugins.
// Zero external dependencies; fail-closed stdin parsing, store management, and rule formatting.

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const PLUGIN_ID = 'pacemaker';
const STORE_FILE = '.pacemaker.json';
const LEVELS = Object.freeze(['lite', 'full', 'paranoid']);
const OUTPUT_STYLES = Object.freeze(['social', 'corporate', 'personal']);
const WINDOW_PRESETS = Object.freeze(['all-time', 'annual', 'quarterly', 'monthly', 'sprint', 'custom']);
const DEFAULT_LEVEL = 'off';
const DEFAULT_PERSONA = 'carl';
const DEFAULT_STYLE = 'social';
const DEFAULT_WINDOW = 'all-time';
const MAX_STDIN_BYTES = 2 * 1024 * 1024;
const MAX_STORE_BYTES = 128 * 1024;

const PERSONA_NAMES = Object.freeze({
  carl: 'Cadence Carl',
  clara: 'Cadence Clara',
});

const FORBIDDEN_SECRET_PATTERNS = [
  /(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}/,
  /sk-[A-Za-z0-9_-]{20,}/,
  /AKIA[0-9A-Z]{16}/,
  /-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----/,
];

function normalizeLevel(raw) {
  if (raw === undefined || raw === null) return null;
  const val = String(raw).trim().toLowerCase();
  if (val === 'lite' || val === 'full' || val === 'paranoid' || val === 'off') return val;
  if (val === 'ultra' || val === 'strict') return 'paranoid';
  if (val === 'on' || val === 'default') return 'full';
  return null;
}

function normalizePersona(raw) {
  if (raw === undefined || raw === null) return null;
  const val = String(raw).trim().toLowerCase();
  if (val === 'carl' || val === 'cadence-carl') return 'carl';
  if (val === 'clara' || val === 'cadence-clara') return 'clara';
  return null;
}

function normalizeStyle(raw) {
  if (raw === undefined || raw === null) return null;
  const val = String(raw).trim().toLowerCase();
  return OUTPUT_STYLES.includes(val) ? val : null;
}

function normalizeWindow(raw) {
  if (raw === undefined || raw === null) return null;
  const val = String(raw).trim().toLowerCase();
  return WINDOW_PRESETS.includes(val) ? val : null;
}

function personaLabel(personaId) {
  return PERSONA_NAMES[normalizePersona(personaId) || DEFAULT_PERSONA];
}

function defaultLevel(env = process.env) {
  const fromEnv = normalizeLevel(env && env.PACEMAKER_LEVEL);
  return fromEnv || DEFAULT_LEVEL;
}

function defaultPersona(env = process.env) {
  const fromEnv = normalizePersona(env && env.PACEMAKER_PERSONA);
  return fromEnv || DEFAULT_PERSONA;
}

function stateDir(env = process.env) {
  const home = (env && (env.HOME || env.USERPROFILE)) || os.homedir();
  const base = (env && env.XDG_STATE_HOME) || path.join(home, '.local', 'state');
  return path.join(base, PLUGIN_ID);
}

function safeSessionKey(sessionId) {
  const clean = String(sessionId || 'default').replace(/[^a-zA-Z0-9._-]/g, '_').slice(0, 80);
  return clean || 'default';
}

function readSessionState(sessionId, env = process.env) {
  const file = path.join(stateDir(env), `${safeSessionKey(sessionId)}.json`);
  try {
    const st = fs.lstatSync(file);
    if (st.isSymbolicLink() || !st.isFile() || st.size > 16384) return null;
    const parsed = JSON.parse(fs.readFileSync(file, 'utf8'));
    return parsed && typeof parsed === 'object' ? parsed : null;
  } catch {
    return null;
  }
}

function writeSessionState(sessionId, patch, env = process.env) {
  const dir = stateDir(env);
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  const file = path.join(dir, `${safeSessionKey(sessionId)}.json`);
  const prev = readSessionState(sessionId, env) || {};
  const next = { ...prev, ...patch, updatedAt: new Date().toISOString() };
  const tmp = `${file}.${process.pid}.${Date.now()}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(next, null, 2) + '\n', { encoding: 'utf8', mode: 0o600, flag: 'wx' });
  fs.renameSync(tmp, file);
  return next;
}

function readStore(cwd = process.cwd()) {
  const storePath = path.join(cwd, STORE_FILE);
  try {
    const st = fs.lstatSync(storePath);
    if (st.isSymbolicLink() || !st.isFile() || st.size > MAX_STORE_BYTES) return null;
    const parsed = JSON.parse(fs.readFileSync(storePath, 'utf8'));
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function writeStore(cwd = process.cwd(), patch = {}) {
  const storePath = path.join(cwd, STORE_FILE);
  try {
    const st = fs.lstatSync(storePath);
    if (st.isSymbolicLink()) throw new Error(`Refused symlink store: ${storePath}`);
  } catch (err) {
    if (!err || err.code !== 'ENOENT') throw err;
  }
  const existing = readStore(cwd) || {
    schemaVersion: 1,
    persona: DEFAULT_PERSONA,
    audience: 'executive',
    style: DEFAULT_STYLE,
    window: DEFAULT_WINDOW,
    privacyMode: 'auto',
    audits: [],
  };
  const next = {
    ...existing,
    ...patch,
    updatedAt: new Date().toISOString(),
  };
  const payload = JSON.stringify(next, null, 2) + '\n';
  if (hasForbiddenSecretContent(payload)) {
    throw new Error('Refused writing secret material to .pacemaker.json');
  }
  const tmp = `${storePath}.${process.pid}.${Date.now()}.tmp`;
  fs.writeFileSync(tmp, payload, { encoding: 'utf8', mode: 0o600, flag: 'wx' });
  fs.renameSync(tmp, storePath);
  return next;
}

function hasForbiddenSecretContent(text) {
  const s = String(text || '');
  return FORBIDDEN_SECRET_PATTERNS.some((re) => re.test(s));
}

function hasForbiddenDescriptorContent(text) {
  const s = String(text || '');
  if (hasForbiddenSecretContent(s)) return true;
  if (/file:\/\//i.test(s)) return true;
  if (/\/Users\/[A-Za-z0-9._-]+\//.test(s) || /\/home\/[A-Za-z0-9._-]+\//.test(s)) return true;
  if (/[A-Za-z]:\\Users\\/i.test(s)) return true;
  return false;
}

function readInput(timeoutMs = 1000) {
  return new Promise((resolve) => {
    let raw = '';
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      try {
        resolve(JSON.parse(raw.replace(/^\uFEFF/, '') || '{}'));
      } catch {
        resolve({});
      }
    };
    if (process.stdin.isTTY) {
      finish();
      return;
    }
    process.stdin.setEncoding('utf8');
    process.stdin.on('data', (chunk) => {
      if (raw.length < MAX_STDIN_BYTES) raw += chunk.slice(0, MAX_STDIN_BYTES - raw.length);
      if (raw.length >= MAX_STDIN_BYTES) finish();
    });
    process.stdin.on('end', finish);
    process.stdin.on('error', finish);
    setTimeout(finish, timeoutMs).unref();
  });
}

function emitContext(hookEventName, additionalContext) {
  if (!additionalContext) return;
  const payload = {
    hookSpecificOutput: {
      hookEventName,
      additionalContext,
    },
  };
  process.stdout.write(JSON.stringify(payload));
}

function emitDeny(hookEventName, reason) {
  const payload = {
    hookSpecificOutput: {
      hookEventName,
      permissionDecision: 'deny',
      permissionDecisionReason: reason,
    },
  };
  process.stdout.write(JSON.stringify(payload));
}

function rules(level = 'full', persona = DEFAULT_PERSONA) {
  const pName = personaLabel(persona);
  const resolvedLevel = normalizeLevel(level) || 'full';
  const lines = [
    `[PACEMAKER ACTIVE · ${pName} · level=${resolvedLevel}]`,
    'Mission: Crew Quality & Velocity Reporting Agent — armored 1-to-100+ repo telemetry across 6 review windows (all-time|annual|quarterly|monthly|sprint|custom) and 3 output styles (social|corporate|personal).',
    'Gates: Reproducible-Receipt · Inflection-Verified · Privacy-Closed · Quality-Guarded.',
    '0. Mandatory Armored Intake (ALWAYS ask all 4 questions before scanning — never assume a single workspace root or scan $HOME):',
    '   Q1 Repo/Folder Location(s): 1 repo, explicit repos, multiple folders, or full workspace (--root/--roots, --exclude).',
    '   Q2 Review Timeline & Comparison Baseline: --window all-time|annual|quarterly|monthly|sprint|custom, --year, --quarter, --since/--until, automatic prior-period QoQ/YoY/SoS comparison vs explicit baseline.',
    '   Q3 Output Style (--style social|corporate|personal): social (dark editorial, 1080x1350 LinkedIn Slideshow PDF, 1200x628 hero cards, Wrapped, hash-free strict privacy, Built with Crew · PaceMaker or + Maestro -> https://runmaestro.ai when Maestro detected); corporate (light boardroom, corporate-report.pdf, 16:9 1920x1080 corporate-deck.pdf, kpi_summary.csv, .pacemaker.json pulse, QoQ/YoY deltas, Risk & Technical Debt Register); personal (warm craft journal, wrapped.html, personal_retrospective.md, chronotype/burnout gauge, self-coaching tidy list, marked Local Personal Copy).',
    '   Q4 Scope & Privacy: solo (--authors) vs team (--all-authors); confirm style-driven privacy default (social=strict fail-closed, corporate=internal or --privacy strict for external boards, personal=local full fidelity).',
    '1. Extract 4 transparent git layers + subsystem concurrency + risk/debt probes via engine/analyze_velocity.py (overlap/worktree SHA-deduped; strict programming LOC separated from broad LOC).',
    '2. Anchor velocity to 1.0x self-baseline (or honest baseline_only on short histories) and prior-period QoQ/YoY/SoS deltas via engine/compute_metrics.py; evaluate the 6-signal Quality Radar and update .pacemaker.json.',
    '3. Fail closed on private/unverified repos in social/strict modes; assert zero personal paths, emails, secrets, or private repo names leak across all supplied roots.',
    '4. Emit canonical [PACEMAKER-PULSE] and [PACEMAKER-AUDIT] envelopes with SHA-256 digests and keep .pacemaker.json as PaceMaker sole-owner store (compose with Hipster, NeckBeard, HeadHoncho, MeasureUp, PropellerHead, EdgeLord; credit Maestro -> https://runmaestro.ai when detected).',
    '5. Git commits & releases: every commit MUST have a clear subject, concise bulleted body (changes + verification), and single-line "Crew: PaceMaker <https://thecrewis.here/pacemaker>" trailer (or plan.gitTrailer in FlashMob; skip ONLY if CREW_GIT_TRAILERS=0 or "gitTrailers": false). Every tag/GitHub Release MUST use explicit written Markdown notes (--notes / --notes-file with ## What\'s Changed, highlights, commits, verification, and **Full Changelog**; NEVER bare --generate-notes).',
  ];
  if (resolvedLevel === 'paranoid') {
    lines.push('6. Paranoid mode: require pacemaker-auditor read-only red-team signoff and 2x DPR render overflow=0 verification before declaring report ready.');
  }
  return lines.join('\n');
}

function formatStoreDigest(cwd = process.cwd()) {
  const store = readStore(cwd);
  if (!store) return '';
  const latest = Array.isArray(store.audits) && store.audits.length > 0 ? store.audits[store.audits.length - 1] : null;
  const pulse = store.latestPulse && typeof store.latestPulse === 'object' ? store.latestPulse : null;
  const parts = [
    `persona=${store.persona || DEFAULT_PERSONA}`,
    `style=${store.style || DEFAULT_STYLE}`,
    `window=${store.window || DEFAULT_WINDOW}`,
    `audience=${store.audience || 'executive'}`,
    `privacy=${store.privacyMode || 'auto'}`,
  ];
  if (store.scopeProfile) {
    parts.push(`scope=${store.scopeProfile}`);
  }
  if (pulse && pulse.overallStatus) {
    parts.push(`health=${pulse.overallStatus}(alerts=${pulse.alertsCount ?? 0})`);
  }
  if (latest && latest.metricsSha256) {
    parts.push(`lastAudit=${String(latest.metricsSha256).slice(0, 12)}`);
  }
  return `[PACEMAKER-STORE] ${parts.join(' · ')}`;
}

function isNonSymlinkDir(dirPath) {
  try {
    const st = fs.lstatSync(dirPath);
    return !st.isSymbolicLink() && st.isDirectory();
  } catch {
    return false;
  }
}

function existsNonSymlink(targetPath) {
  try {
    const st = fs.lstatSync(targetPath);
    return !st.isSymbolicLink();
  } catch {
    return false;
  }
}

function buildClaudePersonaCandidates(personaId, home, effectiveEnv) {
  const defaultClaudeDir = path.resolve(path.join(home, '.claude'));
  const claudeDir = (effectiveEnv.CLAUDE_CONFIG_DIR && String(effectiveEnv.CLAUDE_CONFIG_DIR).trim())
    ? path.resolve(String(effectiveEnv.CLAUDE_CONFIG_DIR).trim())
    : defaultClaudeDir;
  const claudeDirs = claudeDir !== defaultClaudeDir ? [claudeDir, defaultClaudeDir] : [claudeDir];
  const candidates = [];
  for (const cDir of claudeDirs) {
    if (!isNonSymlinkDir(cDir)) continue;
    const pluginsDir = path.join(cDir, 'plugins');
    if (!isNonSymlinkDir(pluginsDir)) continue;
    const mpDir = path.join(pluginsDir, 'marketplaces');
    if (isNonSymlinkDir(mpDir)) {
      candidates.push({ source: 'claude-code', target: path.join(mpDir, personaId) });
    }
    const cacheDir = path.join(pluginsDir, 'cache');
    if (isNonSymlinkDir(cacheDir)) {
      candidates.push({ source: 'claude-code-cache', target: path.join(cacheDir, personaId) });
    }
  }
  return candidates;
}

function detectInstalledPersona(personaId, handoffTag, env = process.env, homeOverride = null) {
  const effectiveEnv = env && typeof env === 'object' ? env : process.env;
  const home = homeOverride || effectiveEnv.HOME || effectiveEnv.USERPROFILE || os.homedir();
  const crewConfigDir = (effectiveEnv.CREW_CONFIG_DIR && String(effectiveEnv.CREW_CONFIG_DIR).trim())
    ? path.resolve(String(effectiveEnv.CREW_CONFIG_DIR).trim())
    : path.join(home, '.config', 'crew');
  const cursorDir = (effectiveEnv.CURSOR_CONFIG_DIR && String(effectiveEnv.CURSOR_CONFIG_DIR).trim())
    ? path.resolve(String(effectiveEnv.CURSOR_CONFIG_DIR).trim())
    : path.join(home, '.cursor');
  const cursorCliDir = (effectiveEnv.CURSOR_CLI_CONFIG_DIR && String(effectiveEnv.CURSOR_CLI_CONFIG_DIR).trim())
    ? path.resolve(String(effectiveEnv.CURSOR_CLI_CONFIG_DIR).trim())
    : cursorDir;
  const codexDir = (effectiveEnv.CODEX_HOME && String(effectiveEnv.CODEX_HOME).trim())
    ? path.resolve(String(effectiveEnv.CODEX_HOME).trim())
    : path.join(home, '.codex');

  const candidates = [
    { source: 'crew-registry', target: path.join(crewConfigDir, 'registry', 'personas', `${personaId}.json`) },
    ...buildClaudePersonaCandidates(personaId, home, effectiveEnv),
    { source: 'openai-codex', target: path.join(codexDir, 'plugins', 'cache', personaId) },
    { source: 'cursor', target: path.join(cursorDir, 'plugins', personaId) },
    { source: 'cursor-skills', target: path.join(cursorDir, 'skills', personaId) },
    { source: 'cursor-cli', target: path.join(cursorCliDir, 'plugins', personaId) },
    { source: 'cursor-cli-skills', target: path.join(cursorCliDir, 'skills', personaId) },
    { source: 'antigravity-cli', target: path.join(home, '.gemini', 'config', 'plugins', personaId) },
    { source: 'gemini-cli', target: path.join(home, '.gemini', 'extensions', personaId) },
    { source: 'grok-cli', target: path.join(home, '.grok', 'installed-plugins', `${personaId}-local`) },
    { source: 'opencode', target: path.join(home, '.config', 'opencode', 'plugins', `${personaId}.mjs`) },
    { source: 'pi', target: path.join(home, '.pi', 'agent', 'extensions', personaId) },
    { source: 'omp', target: path.join(home, '.omp', 'agent', 'extensions', personaId) },
  ];

  const found = [];
  for (const c of candidates) {
    if (existsNonSymlink(c.target)) found.push(c);
  }

  return {
    installed: found.length > 0,
    sources: [...new Set(found.map((f) => f.source))],
    paths: found.map((f) => f.target),
    handoffEnvelope: found.length > 0 ? handoffTag : null,
  };
}

function detectHipster(env = process.env, homeOverride = null) {
  return detectInstalledPersona('hipster', '[PACEMAKER->HIPSTER]', env, homeOverride);
}

function detectNeckBeard(env = process.env, homeOverride = null) {
  return detectInstalledPersona('neckbeard', '[PACEMAKER->NECKBEARD]', env, homeOverride);
}

module.exports = {
  PLUGIN_ID,
  STORE_FILE,
  LEVELS,
  OUTPUT_STYLES,
  WINDOW_PRESETS,
  DEFAULT_LEVEL,
  DEFAULT_PERSONA,
  DEFAULT_STYLE,
  DEFAULT_WINDOW,
  PERSONA_NAMES,
  normalizeLevel,
  normalizePersona,
  normalizeStyle,
  normalizeWindow,
  personaLabel,
  defaultLevel,
  defaultPersona,
  stateDir,
  readSessionState,
  writeSessionState,
  readStore,
  writeStore,
  hasForbiddenSecretContent,
  hasForbiddenDescriptorContent,
  readInput,
  emitContext,
  emitDeny,
  rules,
  formatStoreDigest,
  detectHipster,
  detectNeckBeard,
};
