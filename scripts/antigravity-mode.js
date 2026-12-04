'use strict';

// Antigravity CLI 1x skills vs 4x custom agents mode helper for PaceMaker.
// Defaults to `skills` (1x quota) so custom plugin agents are stowed under `agents.disabled/`.

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const {
  assertNotSymlinkIfExists,
  assertNoAncestorSymlinks,
  assertNoSymlinksInTree,
  readRegularFileBounded,
  writeFileAtomic,
} = require('./fs-safe');

const MAX_CONFIG_BYTES = 1024 * 1024;
const SKILLS_ALIASES = new Set(['skills', 'skill', '1x', 'off', 'disabled', 'false', '0']);
const AGENTS_ALIASES = new Set(['agents', 'agent', 'custom', '4x', 'on', 'enabled', 'true', '1']);

const FENCE_START = '<!-- crew-antigravity-1x:start -->';
const FENCE_END = '<!-- crew-antigravity-1x:end -->';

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

function assertDirOrAbsentNoSymlinks(targetPath, label) {
  const st = assertNoSymlinksInTree(targetPath, label);
  if (st && !st.isDirectory()) {
    throw new Error(`Expected directory for ${label}: ${targetPath}`);
  }
  return st;
}

function movePluginSubtreeStaged(fromDir, toDir, toExists, label) {
  const stageDir = `${path.resolve(toDir)}.${process.pid}.${crypto.randomBytes(6).toString('hex')}.tmp`;
  assertNotSymlinkIfExists(stageDir, `${label} staging dir`);
  try {
    if (toExists) {
      fs.cpSync(toDir, stageDir, { recursive: true, force: false, errorOnExist: true, dereference: false });
      fs.cpSync(fromDir, stageDir, { recursive: true, force: true, dereference: false });
    } else {
      fs.cpSync(fromDir, stageDir, { recursive: true, force: false, errorOnExist: true, dereference: false });
    }
    assertNoSymlinksInTree(stageDir, `${label} staging dir`);
    assertNoSymlinksInTree(toDir, label);
    assertNoSymlinksInTree(fromDir, `${label} source dir`);
    if (toExists) {
      fs.rmSync(toDir, { recursive: true, force: true });
    }
    fs.renameSync(stageDir, toDir);
    fs.rmSync(fromDir, { recursive: true, force: true });
  } catch (err) {
    try {
      const st = assertNotSymlinkIfExists(stageDir, `${label} staging cleanup`);
      if (st) fs.rmSync(stageDir, { recursive: true, force: true });
    } catch {
      // Best-effort cleanup if stageDir was not created or already removed
    }
    throw err;
  }
}

function applyAntigravityPluginMode(pluginDir, mode = 'skills', stopDir = null) {
  const resolvedMode = normalizeAntigravityMode(mode, 'mode');
  assertNoAncestorSymlinks(pluginDir, 'Antigravity pluginDir', stopDir);
  const pluginSt = assertDirOrAbsentNoSymlinks(pluginDir, 'Antigravity pluginDir');
  if (!pluginSt) return { mode: resolvedMode, changed: false, pluginDir };

  const agentsDir = path.join(pluginDir, 'agents');
  const disabledDir = path.join(pluginDir, 'agents.disabled');
  const agentsSt = assertDirOrAbsentNoSymlinks(agentsDir, 'Antigravity agents');
  const disabledSt = assertDirOrAbsentNoSymlinks(disabledDir, 'Antigravity agents.disabled');

  if (resolvedMode === 'skills') {
    if (agentsSt) {
      movePluginSubtreeStaged(agentsDir, disabledDir, Boolean(disabledSt), 'Antigravity agents.disabled');
      return { mode: resolvedMode, changed: true, pluginDir, agentsDir, disabledDir };
    }
    return { mode: resolvedMode, changed: false, pluginDir, agentsDir, disabledDir };
  }

  if (disabledSt) {
    movePluginSubtreeStaged(disabledDir, agentsDir, Boolean(agentsSt), 'Antigravity agents');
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

function syncAntigravityGlobalRule(home, mode = 'skills', stopDir = null) {
  const resolvedMode = normalizeAntigravityMode(mode, 'mode');
  const geminiDir = path.join(home, '.gemini');
  const geminiMdPath = path.join(geminiDir, 'GEMINI.md');
  const effectiveStop = stopDir || home;

  assertNoAncestorSymlinks(geminiMdPath, 'Antigravity GEMINI.md', effectiveStop);
  const dirSt = assertNotSymlinkIfExists(geminiDir, '.gemini directory');
  if (dirSt && !dirSt.isDirectory()) {
    throw new Error(`Expected directory for .gemini directory: ${geminiDir}`);
  }
  const fileSt = assertNotSymlinkIfExists(geminiMdPath, 'GEMINI.md');
  if (fileSt && !fileSt.isFile()) {
    throw new Error(`Expected regular file for GEMINI.md: ${geminiMdPath}`);
  }

  const existing = fileSt ? readRegularFileBounded(geminiMdPath, MAX_CONFIG_BYTES, 'GEMINI.md', effectiveStop) : null;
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
    writeFileAtomic(geminiMdPath, next, 0o600, 'GEMINI.md', effectiveStop);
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
  writeFileAtomic(geminiMdPath, next, 0o600, 'GEMINI.md', effectiveStop);
  return { mode: resolvedMode, changed: true, path: geminiMdPath };
}

module.exports = {
  FENCE_START,
  FENCE_END,
  assertNoSymlinksInTree,
  normalizeAntigravityMode,
  resolveAntigravityMode,
  applyAntigravityPluginMode,
  syncAntigravityGlobalRule,
};
