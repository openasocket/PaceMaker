'use strict';

// SubagentStart hook for PaceMaker (Cadence Carl / Cadence Clara).
// Forwards active ruleset when PaceMaker is enabled or when targeting a pacemaker subagent.

const {
  readInput,
  defaultLevel,
  defaultPersona,
  readSessionState,
  readStore,
  emitContext,
  rules,
  formatStoreDigest,
} = require('./lib');

(async () => {
  if (process.env.PACEMAKER_SUBAGENTS === '0') return;
  const input = await readInput();
  const sid = input.session_id || input.sessionId || 'default';
  const cwd = input.cwd || process.cwd();
  const agentName = String(input.agent_type || input.agent_name || '').toLowerCase();
  const targetsSelf = agentName.includes('pacemaker');

  const session = readSessionState(sid, process.env);
  const level = (session && session.level) || defaultLevel(process.env);
  if (!targetsSelf && (!level || level === 'off')) return;

  const activeLevel = level && level !== 'off' ? level : 'full';
  const store = readStore(cwd);
  const persona = (session && session.persona) || (store && store.persona) || defaultPersona(process.env);
  const blocks = [rules(activeLevel, persona)];
  const digest = formatStoreDigest(cwd);
  if (digest) blocks.push(digest);

  emitContext('SubagentStart', blocks.join('\n\n'));
})().finally(() => setTimeout(() => process.exit(0), 0));
