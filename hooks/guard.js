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

const DESTRUCTIVE_GIT_RE = /\bgit\s+(?:push\s+(?:[^\n]*\s)?(?:--force|-f|--force-with-lease)|reset\s+--hard|clean\s+-[a-zA-Z]*f|filter-branch|filter-repo)\b/i;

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
    if (DESTRUCTIVE_GIT_RE.test(command)) {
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
