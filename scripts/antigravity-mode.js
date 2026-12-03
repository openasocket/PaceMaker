'use strict';

// Antigravity CLI 1x skills vs 4x custom agents mode helper for PaceMaker.
// Defaults to `skills` (1x quota) so custom plugin agents are stowed under `agents.disabled/`.

const fs = require('node:fs');
const path = require('node:path');

const SKILLS_ALIASES = new Set(['skills', 'skill', '1x', 'off', 'disabled', 'false', '0']);
const AGENTS_ALIASES = new Set(['agents', 'agent', 'custom', '4x', 'on', 'enabled', 'true', '1']);

const FENCE_START = '<!-- crew-antigravity-1x:start -->';
const FENCE_END = '<!-- crew-antigravity-1x:end -->';

let atomicNonce = 0;

function normalizeAntigravityMode(raw, flagName = '--antigravity-mode', opts = {}) {
  const requireValue = Boolean(opts && opts.requireValue);
  if (raw === undefined || raw === null) {
    if (requireValue) throw new Error(`Invalid ${flagName}: expected skills or agents`);
    return 'skills';
  }
  const normalized = String(raw).trim().toLowerCase();
  if (!normalized) {
    if (requireValue) throw new Error(`Invalid ${flagName}: expected skills or agents`);
    return 'skills';
  }
  if (SKILLS_ALIASES.has(normalized)) return 'skills';
  if (AGENTS_ALIASES.has(normalized)) return 'agents';
  throw new Error(`Invalid ${flagName}: expected skills or agents`);
}

function resolveAntigravityMode(options = {}, env = process.env) {
  const opts = options && typeof options === 'object' ? options : {};
  const effectiveEnv = env && typeof env === 'object' ? env : process.env;

  if (opts.antigravityMode !== undefined && opts.antigravityMode !== null && String(opts.antigravityMode).trim() !== '') {
    return normalizeAntigravityMode(opts.antigravityMode, '--antigravity-mode');
  }
  if (effectiveEnv.CREW_ANTIGRAVITY_MODE !== undefined && effectiveEnv.CREW_ANTIGRAVITY_MODE !== null && String(effectiveEnv.CREW_ANTIGRAVITY_MODE).trim() !== '') {
    return normalizeAntigravityMode(effectiveEnv.CREW_ANTIGRAVITY_MODE, 'CREW_ANTIGRAVITY_MODE');
  }
  return 'skills';
}

function lstatOrNull(targetPath, label) {
  let st;
  try {
    st = fs.lstatSync(targetPath);
  } catch (err) {
    if (err && err.code === 'ENOENT') return null;
    throw err;
  }
  if (st.isSymbolicLink()) {
    throw new Error(`Refused symlink ${label}: ${targetPath}`);
  }
  return st;
}

function assertDirOrAbsent(targetPath, label) {
  const st = lstatOrNull(targetPath, label);
  if (st && !st.isDirectory()) {
    throw new Error(`Expected directory for ${label}: ${targetPath}`);
  }
  return st;
}

function applyAntigravityPluginMode(pluginDir, mode = 'skills') {
  const resolvedMode = normalizeAntigravityMode(mode, 'mode');
  const pluginSt = assertDirOrAbsent(pluginDir, 'Antigravity pluginDir');
  if (!pluginSt) return { mode: resolvedMode, changed: false, pluginDir };

  const agentsDir = path.join(pluginDir, 'agents');
  const disabledDir = path.join(pluginDir, 'agents.disabled');
  const agentsSt = assertDirOrAbsent(agentsDir, 'Antigravity agents');
  const disabledSt = assertDirOrAbsent(disabledDir, 'Antigravity agents.disabled');

  if (resolvedMode === 'skills') {
    if (agentsSt) {
      fs.cpSync(agentsDir, disabledDir, { recursive: true, force: true, dereference: false });
      fs.rmSync(agentsDir, { recursive: true, force: true });
      return { mode: resolvedMode, changed: true, pluginDir, agentsDir, disabledDir };
    }
    return { mode: resolvedMode, changed: false, pluginDir, agentsDir, disabledDir };
  }

  if (disabledSt) {
    fs.cpSync(disabledDir, agentsDir, { recursive: true, force: true, dereference: false });
    fs.rmSync(disabledDir, { recursive: true, force: true });
    return { mode: resolvedMode, changed: true, pluginDir, agentsDir, disabledDir };
  }
  return { mode: resolvedMode, changed: false, pluginDir, agentsDir, disabledDir };
}

function buildAntigravity1xRuleBlock() {
  return [
    FENCE_START,
    '# Crew Antigravity 1x Skills Mode',
    '',
    '- Never use `define_subagent` or custom plugin agents on Antigravity (avoids the 4x quota billing multiplier).',
    '- Use inline skills or built-in `research` / `self` subagents instead, reading `~/.gemini/config/plugins/<persona>/agents.disabled/<role>.md` or `~/.gemini/config/plugins/<persona>/skills/<skill>/SKILL.md`.',
    '- Revert to native custom plugin agents anytime by re-running the installer with `--antigravity-mode=agents`.',
    FENCE_END,
  ].join('\n');
}

function writeFileAtomicSameDir(filePath, content, mode = 0o600) {
  const dir = path.dirname(filePath);
  const tmpFile = path.join(dir, `.${path.basename(filePath)}.${process.pid}.${Date.now()}-${++atomicNonce}.tmp`);
  try {
    fs.writeFileSync(tmpFile, content, { encoding: 'utf8', mode, flag: 'wx' });
    fs.renameSync(tmpFile, filePath);
  } catch (err) {
    try {
      if (fs.existsSync(tmpFile)) fs.unlinkSync(tmpFile);
    } catch {
      // Best-effort cleanup
    }
    throw err;
  }
}

function syncAntigravityGlobalRule(home, mode = 'skills') {
  const resolvedMode = normalizeAntigravityMode(mode, 'mode');
  const geminiDir = path.join(home, '.gemini');
  const geminiMdPath = path.join(geminiDir, 'GEMINI.md');

  const dirSt = assertDirOrAbsent(geminiDir, '.gemini directory');
  const fileSt = lstatOrNull(geminiMdPath, 'GEMINI.md');
  if (fileSt && !fileSt.isFile()) {
    throw new Error(`Expected regular file for GEMINI.md: ${geminiMdPath}`);
  }

  const existing = fileSt ? fs.readFileSync(geminiMdPath, 'utf8') : null;
  const startIdx = existing ? existing.indexOf(FENCE_START) : -1;
  const endIdx = startIdx !== -1 ? existing.indexOf(FENCE_END, startIdx) : -1;

  if (resolvedMode === 'agents') {
    if (existing === null || startIdx === -1 || endIdx === -1) {
      return { mode: resolvedMode, changed: false, path: geminiMdPath };
    }
    const beforeTrimmed = existing.slice(0, startIdx).replace(/\s+$/, '');
    const afterTrimmed = existing.slice(endIdx + FENCE_END.length).replace(/^\s+/, '');
    let next;
    if (!beforeTrimmed && !afterTrimmed) next = '';
    else if (!beforeTrimmed) next = afterTrimmed.endsWith('\n') ? afterTrimmed : `${afterTrimmed}\n`;
    else if (!afterTrimmed) next = `${beforeTrimmed}\n`;
    else next = `${beforeTrimmed}\n\n${afterTrimmed.endsWith('\n') ? afterTrimmed : `${afterTrimmed}\n`}`;
    if (next === existing) return { mode: resolvedMode, changed: false, path: geminiMdPath };
    writeFileAtomicSameDir(geminiMdPath, next);
    return { mode: resolvedMode, changed: true, path: geminiMdPath };
  }

  const ruleBlock = buildAntigravity1xRuleBlock();
  let next;
  if (existing === null || existing.trim() === '') {
    next = `${ruleBlock}\n`;
  } else if (startIdx !== -1 && endIdx !== -1) {
    next = `${existing.slice(0, startIdx)}${ruleBlock}${existing.slice(endIdx + FENCE_END.length)}`;
    if (!next.endsWith('\n')) next += '\n';
  } else {
    next = `${existing.replace(/\s+$/, '')}\n\n${ruleBlock}\n`;
  }

  if (!dirSt) fs.mkdirSync(geminiDir, { recursive: true, mode: 0o700 });
  if (existing !== null && next === existing) return { mode: resolvedMode, changed: false, path: geminiMdPath };
  writeFileAtomicSameDir(geminiMdPath, next);
  return { mode: resolvedMode, changed: true, path: geminiMdPath };
}

module.exports = {
  FENCE_START,
  FENCE_END,
  normalizeAntigravityMode,
  resolveAntigravityMode,
  applyAntigravityPluginMode,
  syncAntigravityGlobalRule,
};
