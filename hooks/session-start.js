'use strict';

// SessionStart hook for PaceMaker (Cadence Carl / Cadence Clara).
// Stays dormant by default unless PACEMAKER_LEVEL is enabled or the session was activated.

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
  const input = await readInput();
  const sid = input.session_id || input.sessionId || 'default';
  const cwd = input.cwd || process.cwd();
  const session = readSessionState(sid, process.env);
  const level = (session && session.level) || defaultLevel(process.env);
  if (!level || level === 'off') return;

  const store = readStore(cwd);
  const persona = (session && session.persona) || (store && store.persona) || defaultPersona(process.env);
  const blocks = [rules(level, persona)];
  const digest = formatStoreDigest(cwd);
  if (digest) blocks.push(digest);
  if (store && store.latestPulse && store.latestPulse.envelope) {
    blocks.push(store.latestPulse.envelope);
  }

  emitContext('SessionStart', blocks.join('\n\n'));
})().finally(() => setTimeout(() => process.exit(0), 0));
