#!/usr/bin/env node
'use strict';
/**
 * PaceMaker Zero-Standby-Cost On-Demand Tooling Readiness Probe Hook.
 *
 * Security & Context-Budget Invariants:
 *   - Emits strictly 0 bytes on ordinary prompts / standby turns (zero standby token cost).
 *   - Strictly read-only: NEVER installs tools or executes package managers.
 *   - All subprocess/environment boundaries inherit shell: false and scrubbed child env.
 *   - Bounded <= 8192 UTF-8 byte JSON output when invoked explicitly via `--check` / `--json`
 *     or explicit `/pacemaker tools` / `/pacemaker-tools` prompts.
 */

const path = require('node:path');
const { readInput, emitContext } = require('./lib');
const {
  MAX_JSON_REPORT_BYTES,
  buildInstallPlan,
  executeInstallPlan,
  formatJsonReport,
  scrubChildEnv,
} = require(path.join(__dirname, '..', 'scripts', 'install-tools.js'));

const TOOLING_PROMPT_RE = /^\/(?:pacemaker|cadence)(?:-tools|\s+tools(?:\s+check|\s+status)?)\s*$/i;

function isToolingProbePrompt(rawPrompt) {
  return TOOLING_PROMPT_RE.test(String(rawPrompt || '').trim());
}

function runReadinessProbe(options = {}) {
  const safeEnv = scrubChildEnv(options.env || process.env);
  const plan = buildInstallPlan({
    env: safeEnv,
    platform: options.platform || process.platform,
    categories: options.categories || [],
    tools: options.tools || [],
    noSudo: true,
    enclave: Boolean(options.enclave),
    includeDefaultDirs: options.includeDefaultDirs,
    repoRoot: options.repoRoot,
  });
  return executeInstallPlan(plan, {
    dryRun: true,
    enclave: Boolean(options.enclave),
    env: safeEnv,
    includeDefaultDirs: options.includeDefaultDirs,
  });
}

function formatProbeJson(report, options = {}) {
  return formatJsonReport(report, {
    maxBytes: Math.min(MAX_JSON_REPORT_BYTES, Number(options.maxBytes) || MAX_JSON_REPORT_BYTES),
    redactHome: options.redactHome !== false,
    env: options.env || process.env,
  });
}

function parseArgs(argv = []) {
  const opts = {
    check: false,
    json: false,
    enclave: false,
    redactHome: true,
    help: false,
  };
  for (const arg of argv) {
    if (arg === '--check') opts.check = true;
    else if (arg === '--json') opts.json = true;
    else if (arg === '--enclave') opts.enclave = true;
    else if (arg === '--no-redact-home') opts.redactHome = false;
    else if (arg === '-h' || arg === '--help') opts.help = true;
    else {
      const err = new Error(`Unknown option: ${arg}`);
      err.exitCode = 2;
      throw err;
    }
  }
  return opts;
}

async function main(argv = process.argv.slice(2)) {
  if (argv.length > 0) {
    let opts;
    try {
      opts = parseArgs(argv);
    } catch (err) {
      console.error(`[pacemaker-tooling-probe] ${err.message}`);
      process.exit(err.exitCode || 2);
    }
    if (opts.help) {
      console.log('Usage: node hooks/tooling.js --check [--json] [--enclave]');
      process.exit(0);
    }
    if (opts.check || opts.json) {
      const report = runReadinessProbe({ enclave: opts.enclave });
      if (opts.json) {
        process.stdout.write(formatProbeJson(report, { redactHome: opts.redactHome }));
      } else {
        const s = report.summary;
        const go = report.graphOwner && report.graphOwner.owner ? report.graphOwner.owner : 'pacemaker';
        console.log(
          `[PACEMAKER-TOOLS] platform=${report.platform} installed=${s.alreadyInstalled}/${s.total} `
          + `graphOwner=${go} `
          + `chromiumFlags=${report.chromiumFlags && report.chromiumFlags.ok ? 'ok' : 'check'}`
        );
      }
      process.exit(0);
    }
  }

  // Hook stdin mode: emit strictly 0 bytes on ordinary standby prompts
  const input = await readInput();
  const prompt = String(input.prompt || input.user_prompt || '').trim();
  if (!isToolingProbePrompt(prompt)) {
    return;
  }
  const report = runReadinessProbe({ enclave: false });
  const compact = formatProbeJson(report, { redactHome: true }).trim();
  emitContext('UserPromptSubmit', `[PACEMAKER-TOOLS]\n${compact}`);
}

module.exports = {
  TOOLING_PROMPT_RE,
  isToolingProbePrompt,
  runReadinessProbe,
  formatProbeJson,
  parseArgs,
};

if (require.main === module) {
  main().finally(() => setTimeout(() => process.exit(0), 0));
}
