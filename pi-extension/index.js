// PaceMaker (Cadence Carl / Cadence Clara) native extension for Pi and Oh My Pi (omp).
// Registers /pacemaker, /cadence, and /pacemaker-{audit,inflection,report,executive,pulse} commands,
// renders a compact status strip, and injects rules on before_agent_start.

import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const {
  LEVELS,
  defaultLevel,
  defaultPersona,
  personaLabel,
  readStore,
  rules,
  formatStoreDigest,
} = require('../hooks/lib.js');
const { parseCommand, handleSubcommand } = require('../hooks/prompt.js');

export default function registerPaceMakerPi(host) {
  let activeLevel = defaultLevel();
  let agentBusy = false;

  function renderStatusStrip(ctx) {
    const ui = ctx?.ui;
    if (!ui?.setStatus) return;
    if (!activeLevel || activeLevel === 'off') {
      ui.setStatus('pacemaker', undefined);
      return;
    }
    const store = readStore(process.cwd());
    const persona = (store && store.persona) || defaultPersona();
    const style = (store && store.style) || 'social';
    const dot = agentBusy ? '●' : '○';
    ui.setStatus('pacemaker', `${dot} pacemaker(${persona}): ${activeLevel.toUpperCase()} · ${style}`);
  }

  const commandSpec = {
    description:
      'Configure PaceMaker level (lite|full|paranoid|off), Cadence Carl/Clara persona, output style (social|corporate|personal), review window, audience, or privacy gate',
    getArgumentCompletions: (prefix) => {
      const p = String(prefix || '').trimStart();
      return [
        ...LEVELS,
        'off',
        'pulse',
        'status',
        'persona carl',
        'persona clara',
        'style social',
        'style corporate',
        'style personal',
        'window all-time',
        'window annual',
        'window quarterly',
        'window monthly',
        'window sprint',
        'window custom',
        'audience executive',
        'audience technical',
        'privacy auto',
        'privacy strict',
        'privacy internal',
        'privacy local',
      ]
        .filter((opt) => opt.startsWith(p))
        .map((value) => ({ value, label: value }));
    },
    handler: async (args, ctx) => {
      const parsed = parseCommand(`/pacemaker ${String(args || '').trim()}`.trim());
      if (parsed && parsed.action === 'set-level') {
        activeLevel = parsed.level;
        host.appendEntry?.('pacemaker-level', { level: activeLevel });
      }
      const out = parsed ? handleSubcommand(parsed, process.cwd(), process.env) : '';
      renderStatusStrip(ctx);
      ctx?.ui?.notify?.(out || `PaceMaker (${personaLabel(defaultPersona())}) ready.`, 'info');
    },
  };

  host.registerCommand('pacemaker', commandSpec);
  host.registerCommand('cadence', commandSpec);

  for (const skillCmd of [
    'pacemaker-audit',
    'pacemaker-inflection',
    'pacemaker-report',
    'pacemaker-executive',
    'pacemaker-pulse',
  ]) {
    host.registerCommand(skillCmd, {
      description: `Run /skill:${skillCmd}`,
      handler: (args, ctx) => {
        const trimmed = String(args || '').trim();
        const prompt = trimmed ? `/skill:${skillCmd} ${trimmed}` : `/skill:${skillCmd}`;
        if (ctx?.isIdle?.() === false) {
          host.sendUserMessage?.(prompt, { expandPromptTemplates: true, deliverAs: 'followUp' });
        } else {
          host.sendUserMessage?.(prompt, { expandPromptTemplates: true });
        }
      },
    });
  }

  host.on('session_start', async (_evt, ctx) => {
    activeLevel = defaultLevel();
    renderStatusStrip(ctx);
    try {
      const { maybeSpawnBackgroundUpdateCheck } = require('../scripts/auto-update.js');
      maybeSpawnBackgroundUpdateCheck({ env: process.env, harness: 'pi' });
    } catch {
      // non-blocking best-effort solo auto-update check
    }
  });

  host.on('agent_start', async (_evt, ctx) => {
    agentBusy = true;
    renderStatusStrip(ctx);
  });

  host.on('agent_end', async (_evt, ctx) => {
    agentBusy = false;
    renderStatusStrip(ctx);
  });

  host.on('before_agent_start', async (evt) => {
    if (!activeLevel || activeLevel === 'off') {
      if (evt?.systemPromptOptions?.sections) {
        delete evt.systemPromptOptions.sections.pacemaker;
      }
      return;
    }
    const cwd = process.cwd();
    const store = readStore(cwd);
    const persona = (store && store.persona) || defaultPersona();
    const parts = [rules(activeLevel, persona)];
    const digest = formatStoreDigest(cwd);
    if (digest) parts.push(digest);
    const bundle = parts.join('\n\n');

    if (evt?.systemPromptOptions?.sections && typeof evt.systemPromptOptions.sections === 'object') {
      evt.systemPromptOptions.sections.pacemaker = bundle;
      return;
    }
    if (Array.isArray(evt?.systemPrompt)) {
      return { systemPrompt: [...evt.systemPrompt, bundle] };
    }
    const prefix = evt?.systemPrompt ? `${evt.systemPrompt}\n\n` : '';
    return { systemPrompt: `${prefix}${bundle}` };
  });
}
