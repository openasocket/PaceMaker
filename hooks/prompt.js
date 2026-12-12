'use strict';

// UserPromptSubmit / beforeSubmitPrompt command router for PaceMaker (/pacemaker, /cadence).

const {
  readInput,
  normalizeLevel,
  normalizePersona,
  normalizeStyle,
  normalizeWindow,
  personaLabel,
  defaultLevel,
  defaultPersona,
  readSessionState,
  writeSessionState,
  readStore,
  writeStore,
  emitContext,
  rules,
  formatStoreDigest,
} = require('./lib');

function parseCommand(rawPrompt) {
  const text = String(rawPrompt || '').trim();
  const m = text.match(/^\/(?:pacemaker|cadence)(?:-(audit|inflection|report|executive|pulse))?(?:\s+([\s\S]*))?$/i);
  if (!m) return null;
  const skillSuffix = m[1] ? m[1].toLowerCase() : null;
  const rest = (m[2] || '').trim();
  if (skillSuffix) {
    return { action: 'skill', skill: `pacemaker-${skillSuffix}`, args: rest };
  }
  if (!rest) return { action: 'status' };
  const tokens = rest.split(/\s+/);
  const first = tokens[0].toLowerCase();
  if (first === 'pulse') {
    return { action: 'skill', skill: 'pacemaker-pulse', args: tokens.slice(1).join(' ') };
  }
  const lvl = normalizeLevel(first);
  if (lvl && tokens.length === 1) {
    return { action: 'set-level', level: lvl };
  }
  if (first === 'persona' && tokens[1]) {
    const p = normalizePersona(tokens[1]);
    return p ? { action: 'set-persona', persona: p } : { action: 'invalid', raw: rest };
  }
  const directPersona = normalizePersona(first);
  if (directPersona && tokens.length === 1) {
    return { action: 'set-persona', persona: directPersona };
  }
  if (first === 'audience' && (tokens[1] === 'executive' || tokens[1] === 'technical')) {
    return { action: 'set-audience', audience: tokens[1] };
  }
  if (first === 'style' && tokens[1]) {
    const s = normalizeStyle(tokens[1]);
    return s ? { action: 'set-style', style: s } : { action: 'invalid', raw: rest };
  }
  if (first === 'window' && tokens[1]) {
    const w = normalizeWindow(tokens[1]);
    return w ? { action: 'set-window', window: w } : { action: 'invalid', raw: rest };
  }
  if (first === 'privacy' && ['auto', 'strict', 'internal', 'local'].includes((tokens[1] || '').toLowerCase())) {
    return { action: 'set-privacy', privacyMode: tokens[1].toLowerCase() };
  }
  if (first === 'status') return { action: 'status' };
  return { action: 'oneshot', prompt: rest };
}

function handleSubcommand(parsed, cwd = process.cwd(), env = process.env, sessionId = 'default') {
  if (!parsed || typeof parsed !== 'object') return '';
  const session = readSessionState(sessionId, env) || {};
  const store = readStore(cwd) || {};
  const persona = session.persona || store.persona || defaultPersona(env);

  if (parsed.action === 'set-level') {
    writeSessionState(sessionId, { level: parsed.level }, env);
    if (parsed.level === 'off') return 'PaceMaker deactivated for this session (level=off).';
    return `PaceMaker active (${personaLabel(persona)}, level=${parsed.level}).\n\n${rules(parsed.level, persona)}`;
  }
  if (parsed.action === 'set-persona') {
    writeSessionState(sessionId, { persona: parsed.persona }, env);
    writeStore(cwd, { persona: parsed.persona });
    return `PaceMaker alter ego switched to ${personaLabel(parsed.persona)}.`;
  }
  if (parsed.action === 'set-audience') {
    writeStore(cwd, { audience: parsed.audience });
    return `PaceMaker default report audience set to ${parsed.audience}.`;
  }
  if (parsed.action === 'set-style') {
    writeStore(cwd, { style: parsed.style });
    return `PaceMaker default output style set to ${parsed.style}.`;
  }
  if (parsed.action === 'set-window') {
    writeStore(cwd, { window: parsed.window });
    return `PaceMaker default review window set to ${parsed.window}.`;
  }
  if (parsed.action === 'set-privacy') {
    writeStore(cwd, { privacyMode: parsed.privacyMode });
    return `PaceMaker privacy gate set to ${parsed.privacyMode}.`;
  }
  if (parsed.action === 'skill') {
    const level = session.level && session.level !== 'off' ? session.level : 'full';
    return `Invoke skill \`${parsed.skill}\`.\n\n${rules(level, persona)}`;
  }
  if (parsed.action === 'oneshot') {
    const level = session.level && session.level !== 'off' ? session.level : 'full';
    return `${rules(level, persona)}\n\nTask: ${parsed.prompt}`;
  }
  if (parsed.action === 'status') {
    const level = session.level || defaultLevel(env);
    const digest = formatStoreDigest(cwd);
    return `PaceMaker [${personaLabel(persona)}] · level=${level}${digest ? ` · ${digest}` : ''}`;
  }
  return 'Usage: /pacemaker [pulse|lite|full|paranoid|off|persona carl|clara|style social|corporate|personal|window all-time|annual|quarterly|monthly|sprint|custom|audience executive|technical|privacy auto|strict|internal|local|status|<prompt>]';
}

module.exports = {
  parseCommand,
  handleSubcommand,
};

if (require.main === module) {
  (async () => {
    const input = await readInput();
    const prompt = String(input.prompt || input.user_prompt || '').trim();
    const parsed = parseCommand(prompt);
    if (!parsed) return;
    try {
      const { triggerSoloAutoUpdateCheck } = require('./session-start');
      triggerSoloAutoUpdateCheck(input, process.env);
    } catch {
      // non-blocking best-effort solo auto-update check
    }
    const cwd = input.cwd || process.cwd();
    const sid = input.session_id || input.sessionId || 'default';
    const response = handleSubcommand(parsed, cwd, process.env, sid);
    if (response) emitContext('UserPromptSubmit', response);
  })().finally(() => setTimeout(() => process.exit(0), 0));
}
