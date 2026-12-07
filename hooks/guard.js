'use strict';

// PreToolUse fail-closed guard for PaceMaker.
// Protects against:
//   1. Mutating sibling Crew single-owner stores (.measureup.json, .neckbeard.json, .crew.json, etc.)
//   2. Writing raw credentials/private keys into .pacemaker.json or telemetry/report artifacts
//   3. Destructive git history mutations (git push --force, git reset --hard) during read-only audits

const path = require('node:path');
const { readInput, emitDeny, hasForbiddenSecretContent } = require('./lib');

const SIBLING_CREW_STORES = new Set([
  '.crew.json',
  '.headhoncho.json',
  '.rainmaker.json',
  '.propellerhead.json',
  '.neckbeard.json',
  '.hipster.json',
  '.edgelord.json',
  '.infrasmith.json',
  '.storyteller.json',
  '.cloutchaser.json',
  '.userchamp.json',
  '.redline.json',
  '.measureup.json',
  '.dealmaker.json',
]);

const GIT_GLOBAL_VALUE_FLAGS = new Set([
  '-c',
  '-C',
  '--git-dir',
  '--work-tree',
  '--namespace',
  '--super-prefix',
  '--config-env',
]);

/**
 * Strictly O(N) destructive git history mutation detector (zero ReDoS backtracking).
 * Blocks `git push --force|-f|--force-with-lease`, `git reset --hard`,
 * `git clean -*f|--force`, `git filter-branch`, and `git filter-repo`.
 */
function isDestructiveGitCommand(command) {
  const text = String(command || '');
  if (!text) return false;
  const segments = text.split(/[\r\n;|]|&&|\|\|/);
  for (const seg of segments) {
    const tokens = seg.trim().split(/\s+/).filter(Boolean);
    for (let i = 0; i < tokens.length; i += 1) {
      const rawTok = tokens[i].replace(/^['"]|['"]$/g, '');
      const tokLower = rawTok.toLowerCase();
      if (tokLower !== 'git' && !tokLower.endsWith('/git') && !tokLower.endsWith('\\git')) {
        continue;
      }
      // Advance past git global options (e.g. `git -C repo push --force`)
      let j = i + 1;
      while (j < tokens.length && tokens[j].startsWith('-')) {
        const opt = tokens[j];
        if (GIT_GLOBAL_VALUE_FLAGS.has(opt)) {
          j += 2;
        } else {
          j += 1;
        }
      }
      if (j >= tokens.length) continue;
      const sub = tokens[j].toLowerCase();
      if (sub === 'filter-branch' || sub === 'filter-repo') {
        return true;
      }
      if (sub === 'push') {
        for (let k = j + 1; k < tokens.length; k += 1) {
          const arg = tokens[k].toLowerCase();
          if (
            arg === '--force' ||
            arg === '-f' ||
            arg === '--force-with-lease' ||
            arg.startsWith('--force-with-lease=')
          ) {
            return true;
          }
        }
        break;
      } else if (sub === 'reset') {
        for (let k = j + 1; k < tokens.length; k += 1) {
          if (tokens[k].toLowerCase() === '--hard') {
            return true;
          }
        }
        break;
      } else if (sub === 'clean') {
        for (let k = j + 1; k < tokens.length; k += 1) {
          const arg = tokens[k].toLowerCase();
          if (arg === '--force') return true;
          if (arg.startsWith('-') && !arg.startsWith('--') && arg.includes('f')) {
            return true;
          }
        }
        break;
      }
      break;
    }
  }
  return false;
}

function evaluateToolUse(input) {
  const toolName = String((input && input.tool_name) || '').trim();
  const toolInput = (input && input.tool_input && typeof input.tool_input === 'object') ? input.tool_input : {};

  if (['Write', 'Edit', 'MultiEdit', 'NotebookEdit'].includes(toolName)) {
    const filePath = String(toolInput.file_path || toolInput.path || '');
    const base = path.basename(filePath);
    if (SIBLING_CREW_STORES.has(base)) {
      return {
        allow: false,
        reason: `PaceMaker Privacy-Closed / Single-Owner Store Gate: refusing to mutate sibling Crew store ${base}. Write only to .pacemaker.json.`,
      };
    }
    const content = [toolInput.content, toolInput.new_string, toolInput.new_source].filter((x) => typeof x === 'string').join('\n');
    if (content && (base === '.pacemaker.json' || /telemetry|metrics_story|report|retrospective|kpi_summary|deck/i.test(filePath))) {
      if (hasForbiddenSecretContent(content)) {
        return {
          allow: false,
          reason: 'PaceMaker Privacy-Closed Gate: detected raw API key or private key material in telemetry/store write.',
        };
      }
    }
  }

  if (toolName === 'Bash') {
    const command = String(toolInput.command || '');
    if (isDestructiveGitCommand(command)) {
      return {
        allow: false,
        reason: 'PaceMaker Reproducible-Telemetry Gate: destructive git history mutation blocked during velocity auditing.',
      };
    }
  }

  return { allow: true };
}

module.exports = {
  SIBLING_CREW_STORES,
  isDestructiveGitCommand,
  evaluateToolUse,
};

if (require.main === module) {
  (async () => {
    const input = await readInput();
    const verdict = evaluateToolUse(input);
    if (!verdict.allow) {
      emitDeny('PreToolUse', verdict.reason);
      process.exitCode = 2;
    }
  })().finally(() => setTimeout(() => process.exit(process.exitCode || 0), 0));
}
