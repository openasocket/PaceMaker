// PaceMaker (Cadence Carl / Cadence Clara) native plugin for OpenCode & Kilo Code.
// Mounts all 6 PaceMaker skills, registers /pacemaker command, and injects active rules + compact .pacemaker.json digest.

import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const pluginDir = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const {
  defaultLevel,
  defaultPersona,
  normalizeLevel,
  readStore,
  rules,
  formatStoreDigest,
} = require('../../hooks/lib.js');
const { handleSubcommand, parseCommand } = require('../../hooks/prompt.js');

let sessionLevel = defaultLevel();

export function assembleContextPayload(workspaceRoot = process.cwd(), env = process.env) {
  if (!sessionLevel || sessionLevel === 'off') return '';
  const store = readStore(workspaceRoot);
  const persona = (store && store.persona) || defaultPersona(env);
  const blocks = [rules(sessionLevel, persona)];
  const digest = formatStoreDigest(workspaceRoot);
  if (digest) blocks.push(digest);
  return blocks.join('\n\n');
}

export function loadBundledSkills() {
  const rootSkillsDir = path.resolve(pluginDir, '../../skills');
  try {
    return fs
      .readdirSync(rootSkillsDir, { withFileTypes: true })
      .filter((ent) => ent.isDirectory())
      .sort((a, b) => a.name.localeCompare(b.name))
      .map((ent) => {
        const skillPath = path.join(rootSkillsDir, ent.name, 'SKILL.md');
        let st;
        try {
          st = fs.lstatSync(skillPath);
        } catch {
          return null;
        }
        if (st.isSymbolicLink() || !st.isFile() || st.size > 512 * 1024) return null;
        const raw = fs.readFileSync(skillPath, 'utf8');
        let body = raw;
        if (raw.startsWith('---')) {
          const closeIdx = raw.indexOf('---', 3);
          if (closeIdx !== -1 && closeIdx <= 16384) {
            body = raw.slice(closeIdx + 3);
          }
        }
        return {
          id: ent.name,
          name: ent.name,
          description: `PaceMaker skill (${ent.name})`,
          path: skillPath,
          content: body.trim(),
        };
      })
      .filter(Boolean);
  } catch {
    return [];
  }
}

export default {
  id: 'pacemaker',

  async setup(hostCtx) {
    try {
      const { maybeSpawnBackgroundUpdateCheck } = require('../../scripts/auto-update.js');
      maybeSpawnBackgroundUpdateCheck({ env: process.env, harness: 'opencode' });
    } catch {
      // non-blocking best-effort solo auto-update check
    }
    const skills = loadBundledSkills();
    if (hostCtx?.skill?.transform) {
      await hostCtx.skill.transform((registry) => {
        for (const s of skills) registry.add(s);
      });
    }

    if (hostCtx?.command?.transform) {
      await hostCtx.command.transform((registry) => {
        registry.add({
          name: 'pacemaker',
          description:
            'Configure PaceMaker level (lite|full|paranoid|off), Cadence Carl/Clara persona, output style (social|corporate|personal), review window, audience, and privacy mode',
          execute: async ({ prompt } = {}) => {
            const rawText = (prompt && prompt.text) || '';
            const parsed = parseCommand(`/pacemaker ${rawText}`.trim());
            if (parsed && parsed.action === 'set-level') {
              const norm = normalizeLevel(parsed.level);
              if (norm) sessionLevel = norm;
            }
            return parsed ? handleSubcommand(parsed, process.cwd(), process.env) : '';
          },
        });
      });
    }

    const appendSystemContext = (evt) => {
      const payload = assembleContextPayload(process.cwd(), process.env);
      if (payload && Array.isArray(evt?.system)) {
        evt.system.push({ type: 'text', text: payload });
      }
    };

    if (hostCtx?.session?.hook) {
      await hostCtx.session.hook('context', appendSystemContext);
      await hostCtx.session.hook('compaction', appendSystemContext);
    }
  },

  async server() {
    return {
      config: async (cfg) => {
        cfg.skills = cfg.skills || {};
        cfg.skills.paths = cfg.skills.paths || [];
        const rootSkillsDir = path.resolve(pluginDir, '../../skills');
        if (!cfg.skills.paths.includes(rootSkillsDir)) {
          cfg.skills.paths.push(rootSkillsDir);
        }
      },
      'experimental.chat.system.transform': async (_req, res) => {
        const payload = assembleContextPayload(process.cwd(), process.env);
        if (!payload || !res || !Array.isArray(res.system)) return;
        if (res.system.length > 0) {
          res.system[res.system.length - 1] += `\n\n${payload}`;
        } else {
          res.system.push(payload);
        }
      },
    };
  },
};
