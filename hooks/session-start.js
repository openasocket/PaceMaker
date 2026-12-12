'use strict';

// SessionStart hook for PaceMaker (Cadence Carl / Cadence Clara).
// Stays dormant by default unless PACEMAKER_LEVEL is enabled or the session was activated.
// Performs a <1 ms non-blocking solo daily auto-update check (zero extra stdout bytes).

const path = require('node:path');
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

function triggerSoloAutoUpdateCheck(input, env = process.env) {
  try {
    const { maybeSpawnBackgroundUpdateCheck } = require(path.join(__dirname, '..', 'scripts', 'auto-update.js'));
    return maybeSpawnBackgroundUpdateCheck({
      env,
      harness: input && typeof input.harness === 'string' ? input.harness : null,
    });
  } catch {
    return { spawned: false, reason: 'unavailable' };
  }
}

module.exports = {
  triggerSoloAutoUpdateCheck,
};

if (require.main === module) {
  (async () => {
    const input = await readInput();
    triggerSoloAutoUpdateCheck(input, process.env);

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
}
