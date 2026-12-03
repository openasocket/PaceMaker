'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { pathToFileURL } = require('node:url');

const ROOT = path.resolve(__dirname, '..');
const EXPECTED_VERSION = '0.2.0';

function walkFiles(dir, results = []) {
  for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
    if (ent.name === '.git' || ent.name === 'node_modules' || ent.name === '__pycache__') continue;
    const full = path.join(dir, ent.name);
    if (ent.isDirectory()) walkFiles(full, results);
    else if (ent.isFile()) results.push(full);
  }
  return results;
}

test('all manifests are valid JSON, version-aligned (0.2.0), and list all 10 harnesses including cursor-cli', () => {
  const versionedManifests = [
    'package.json',
    'crew-persona.json',
    'plugin.json',
    'gemini-extension.json',
    '.claude-plugin/plugin.json',
    '.codex-plugin/plugin.json',
    '.cursor-plugin/plugin.json',
    '.github/plugin/plugin.json',
  ];

  for (const rel of versionedManifests) {
    const full = path.join(ROOT, rel);
    assert.ok(fs.existsSync(full), `Missing manifest: ${rel}`);
    const parsed = JSON.parse(fs.readFileSync(full, 'utf8'));
    assert.equal(parsed.version, EXPECTED_VERSION, `Version mismatch in ${rel}`);
  }

  for (const rel of ['.claude-plugin/marketplace.json', '.cursor-plugin/marketplace.json', '.grok-plugin/marketplace.json']) {
    const full = path.join(ROOT, rel);
    assert.ok(fs.existsSync(full), `Missing marketplace manifest: ${rel}`);
    const parsed = JSON.parse(fs.readFileSync(full, 'utf8'));
    assert.equal(parsed.name, 'pacemaker');
    assert.ok(Array.isArray(parsed.plugins) && parsed.plugins.length >= 1);
    const mpVer = parsed.metadata?.version || parsed.plugins[0]?.version;
    assert.equal(mpVer, EXPECTED_VERSION, `Marketplace version mismatch in ${rel}`);
  }

  const persona = JSON.parse(fs.readFileSync(path.join(ROOT, 'crew-persona.json'), 'utf8'));
  assert.equal(persona.id, 'pacemaker');
  assert.equal(persona.handle, 'PaceMaker');
  assert.equal(persona.squad, 'delivery');
  assert.equal(persona.kind, 'universal');
  assert.equal(persona.storeFile, '.pacemaker.json');
  assert.equal(persona.wireEnvelope, '[PACEMAKER-AUDIT]');
  assert.equal(persona.pulseEnvelope, '[PACEMAKER-PULSE]');
  assert.ok(persona.gates.includes('Reproducible-Receipt'));
  assert.ok(persona.gates.includes('Privacy-Closed'));
  assert.ok(persona.gates.includes('Quality-Guarded'));
  assert.deepEqual(
    persona.alterEgos.map((a) => a.name),
    ['Cadence Carl', 'Cadence Clara']
  );
  assert.equal(persona.skills.length, 6);
  assert.ok(persona.skills.includes('pacemaker-pulse'));
  assert.equal(persona.compatibleHarnesses.length, 10);
  assert.ok(persona.compatibleHarnesses.includes('cursor-cli'), 'cursor-cli must be in compatibleHarnesses');
  for (const peer of ['headhoncho', 'hipster', 'neckbeard', 'measureup', 'propellerhead', 'edgelord']) {
    assert.ok(persona.collaborators.includes(peer), `${peer} must be in collaborators`);
  }
});

test('all 6 skills (SKILL.md + agents/openai.yaml) and 2 agent cards exist', () => {
  const skills = [
    'pacemaker',
    'pacemaker-audit',
    'pacemaker-inflection',
    'pacemaker-report',
    'pacemaker-executive',
    'pacemaker-pulse',
  ];
  for (const sk of skills) {
    const md = path.join(ROOT, 'skills', sk, 'SKILL.md');
    const yaml = path.join(ROOT, 'skills', sk, 'agents', 'openai.yaml');
    assert.ok(fs.existsSync(md), `Missing ${md}`);
    assert.ok(fs.existsSync(yaml), `Missing ${yaml}`);
    assert.match(fs.readFileSync(md, 'utf8'), new RegExp(`^---[\\s\\S]*name:\\s*${sk}`, 'm'));
    assert.match(fs.readFileSync(yaml, 'utf8'), /allow_implicit_invocation:\s*false/);
  }

  // Verify Mandatory Armored Intake is present in master & audit & pulse skills
  for (const sk of ['pacemaker', 'pacemaker-audit', 'pacemaker-pulse']) {
    const mdText = fs.readFileSync(path.join(ROOT, 'skills', sk, 'SKILL.md'), 'utf8');
    assert.match(mdText, /Step 0/i, `${sk}/SKILL.md must define Step 0 Mandatory Armored Intake`);
  }

  for (const agentFile of ['agents/pacemaker.md', 'agents/pacemaker-auditor.md']) {
    const full = path.join(ROOT, agentFile);
    assert.ok(fs.existsSync(full), `Missing ${agentFile}`);
    assert.match(fs.readFileSync(full, 'utf8'), /^---\nname:/);
  }

  // Verify /pacemaker-pulse command router
  const { parseCommand } = require(path.join(ROOT, 'hooks', 'prompt.js'));
  assert.deepEqual(parseCommand('/pacemaker-pulse ./repo'), { action: 'skill', skill: 'pacemaker-pulse', args: './repo' });
  assert.deepEqual(parseCommand('/pacemaker pulse ./repo'), { action: 'skill', skill: 'pacemaker-pulse', args: './repo' });
});

test('node --check passes on every .js and .mjs file in PaceMaker', () => {
  const jsFiles = walkFiles(ROOT).filter((f) => f.endsWith('.js') || f.endsWith('.mjs'));
  assert.ok(jsFiles.length >= 12, `Expected >= 12 JS/MJS files, found ${jsFiles.length}`);
  for (const f of jsFiles) {
    execFileSync(process.execPath, ['--check', f], { stdio: 'pipe' });
  }
});

test('install-all.js --dry-run and live sync cover all 10 harnesses including cursor-cli and antigravity 1x skills mode', () => {
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), 'pacemaker-home-'));
  try {
    const fakeBin = path.join(tmpHome, 'bin');
    const cursorCliCfg = path.join(tmpHome, '.cursor-cli-custom');
    fs.mkdirSync(fakeBin, { recursive: true });

    // Create mock binaries for all 10 harnesses including cursor-agent (cursor-cli)
    for (const binName of ['claude', 'codex', 'grok', 'agy', 'gemini', 'copilot', 'pi', 'opencode', 'cursor', 'cursor-agent']) {
      const bp = path.join(fakeBin, binName);
      fs.writeFileSync(bp, '#!/bin/sh\nexit 0\n', { mode: 0o755 });
    }

    const isoEnv = {
      PATH: fakeBin,
      HOME: tmpHome,
      USERPROFILE: tmpHome,
      CURSOR_CLI_CONFIG_DIR: cursorCliCfg,
      CREW_CONFIG_DIR: path.join(tmpHome, '.config', 'crew'),
    };

    // 1. Dry-run across all 10 harnesses
    const dryStdout = execFileSync(
      process.execPath,
      [path.join(ROOT, 'scripts', 'install-all.js'), '--dry-run', '--json'],
      { env: isoEnv, encoding: 'utf8' }
    );
    const dryReport = JSON.parse(dryStdout);
    assert.equal(dryReport.results.length, 10, 'Expected all 10 harnesses in report');
    assert.equal(dryReport.antigravityMode, 'skills', 'Antigravity should default to 1x skills mode');
    const cliEntry = dryReport.results.find((r) => r.id === 'cursor-cli');
    assert.ok(cliEntry, 'cursor-cli entry missing');
    assert.equal(cliEntry.harness, 'Cursor CLI (cursor-cli)');
    assert.equal(cliEntry.detected, true);
    assert.equal(cliEntry.configDir, cursorCliCfg);

    // 2. Live sync with --only=cursor-cli,antigravity
    const syncStdout = execFileSync(
      process.execPath,
      [path.join(ROOT, 'scripts', 'install-all.js'), '--only=cursor-cli,antigravity', '--no-pull', '--json'],
      { env: isoEnv, encoding: 'utf8' }
    );
    const syncReport = JSON.parse(syncStdout);
    assert.equal(syncReport.results.length, 2);

    // Verify cursor-cli synced skills/ (including pacemaker-pulse), agents/, rules/, hooks.json
    assert.ok(fs.existsSync(path.join(cursorCliCfg, 'skills', 'pacemaker', 'SKILL.md')));
    assert.ok(fs.existsSync(path.join(cursorCliCfg, 'skills', 'pacemaker-pulse', 'SKILL.md')));
    assert.ok(fs.existsSync(path.join(cursorCliCfg, 'agents', 'pacemaker.md')));
    assert.ok(fs.existsSync(path.join(cursorCliCfg, 'rules', 'pacemaker.mdc')));
    const hooksJson = JSON.parse(fs.readFileSync(path.join(cursorCliCfg, 'hooks.json'), 'utf8'));
    assert.equal(hooksJson.version, 1);
    assert.ok(Array.isArray(hooksJson.hooks.sessionStart));

    // Verify Antigravity 1x skills mode stowed agents -> agents.disabled
    const agyDir = path.join(tmpHome, '.gemini', 'config', 'plugins', 'pacemaker');
    assert.ok(fs.existsSync(path.join(agyDir, 'agents.disabled', 'pacemaker.md')));
    assert.ok(!fs.existsSync(path.join(agyDir, 'agents')));
    assert.ok(fs.existsSync(path.join(tmpHome, '.gemini', 'GEMINI.md')));
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test('detectHipster() and detectNeckBeard() detect installed Crew personas cleanly across isolated HOME', () => {
  const { detectHipster, detectNeckBeard } = require(path.join(ROOT, 'hooks', 'lib.js'));
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), 'pacemaker-detect-'));
  try {
    const emptyEnv = { HOME: tmpHome, USERPROFILE: tmpHome, CREW_CONFIG_DIR: path.join(tmpHome, '.config', 'crew') };
    assert.equal(detectHipster(emptyEnv, tmpHome).installed, false);
    assert.equal(detectNeckBeard(emptyEnv, tmpHome).installed, false);

    // Install Hipster under ~/.cursor/skills/hipster and NeckBeard in Crew registry
    fs.mkdirSync(path.join(tmpHome, '.cursor', 'skills', 'hipster'), { recursive: true });
    fs.mkdirSync(path.join(tmpHome, '.config', 'crew', 'registry', 'personas'), { recursive: true });
    fs.writeFileSync(path.join(tmpHome, '.config', 'crew', 'registry', 'personas', 'neckbeard.json'), '{}');

    const h = detectHipster(emptyEnv, tmpHome);
    assert.equal(h.installed, true);
    assert.equal(h.handoffEnvelope, '[PACEMAKER->HIPSTER]');
    assert.ok(h.sources.includes('cursor-skills'));

    const nb = detectNeckBeard(emptyEnv, tmpHome);
    assert.equal(nb.installed, true);
    assert.equal(nb.handoffEnvelope, '[PACEMAKER->NECKBEARD]');
    assert.ok(nb.sources.includes('crew-registry'));
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test('Python engine self-tests pass (analyze_velocity.py & compute_metrics.py)', () => {
  const out1 = execFileSync('python3', [path.join(ROOT, 'engine', 'analyze_velocity.py'), '--self-test'], {
    encoding: 'utf8',
  });
  assert.match(out1, /PASS/);

  const out2 = execFileSync('python3', [path.join(ROOT, 'engine', 'compute_metrics.py'), '--self-test'], {
    encoding: 'utf8',
  });
  assert.match(out2, /PASS/);
});

test('end-to-end smoke test: synthetic git repo -> analyze_velocity -> compute_metrics -> build_report (themes, branding, slideshow PDF mode, .neckbeard.json ingestion)', async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pacemaker-e2e-'));
  try {
    const ws = path.join(tmpDir, 'workspace');
    const repo = path.join(ws, 'SecretAlphaService');
    const dataOut = path.join(tmpDir, 'data');
    const reportOut = path.join(tmpDir, 'report');
    const reportNoBrand = path.join(tmpDir, 'report-nobrand');
    fs.mkdirSync(path.join(repo, 'src'), { recursive: true });
    fs.mkdirSync(path.join(repo, 'tests'), { recursive: true });
    fs.mkdirSync(path.join(repo, 'rustygraphify-out'), { recursive: true });

    const gitEnv = {
      ...process.env,
      GIT_AUTHOR_NAME: 'Jordan Dev',
      GIT_AUTHOR_EMAIL: 'jordan@example.com',
      GIT_COMMITTER_NAME: 'Jordan Dev',
      GIT_COMMITTER_EMAIL: 'jordan@example.com',
    };
    const git = (args, dateIso = null) =>
      execFileSync(
        'git',
        ['-c', 'commit.gpgsign=false', '-c', 'tag.gpgSign=false', '-C', repo, ...args],
        {
          env: dateIso ? { ...gitEnv, GIT_AUTHOR_DATE: dateIso, GIT_COMMITTER_DATE: dateIso } : gitEnv,
          stdio: 'pipe',
        }
      );

    git(['init', '-b', 'main']);

    // Existing .neckbeard.json and rustygraphify-out/graph.json for read-only Crew reuse
    fs.writeFileSync(
      path.join(repo, '.neckbeard.json'),
      JSON.stringify({ trustBoundaries: ['cli-input', 'fs-write'], invariants: ['shell-false', 'no-symlink'] })
    );
    fs.writeFileSync(
      path.join(repo, 'rustygraphify-out', 'graph.json'),
      JSON.stringify({ nodes: [{ id: 'a' }, { id: 'b' }], edges: [{ from: 'a', to: 'b' }] })
    );

    fs.writeFileSync(path.join(repo, 'src', 'engine.py'), 'def calc(x):\n    if x > 0:\n        return x * 2\n    return 0\n');
    git(['add', '.']);
    git(['commit', '-m', 'feat: baseline engine'], '2026-01-10T10:00:00-05:00');

    // Vertical slice + orchestration + AI trailer commit
    fs.writeFileSync(
      path.join(repo, 'src', 'engine.py'),
      'def calc(x):\n    if x > 0:\n        return x * 2\n    return 0\n\ndef safe_run(x):\n    return calc(x)\n'
    );
    fs.writeFileSync(path.join(repo, 'tests', 'test_engine.py'), 'def test_calc():\n    assert True\n');
    git(['add', 'src/engine.py', 'tests/test_engine.py']);
    git(
      ['commit', '-m', 'MAESTRO: Crew vertical slice\n\nCo-Authored-By: Claude <noreply@anthropic.com>'],
      '2026-03-05T14:00:00-05:00'
    );

    // Stage 1: analyze_velocity.py
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--root', ws,
        '--out', dataOut,
        '--authors', 'Jordan Dev,jordan@example.com',
        '--privacy', 'auto',
        '--verify',
      ],
      { stdio: 'pipe' }
    );

    const rawTelemetry = JSON.parse(fs.readFileSync(path.join(dataOut, 'raw_telemetry.json'), 'utf8'));
    assert.ok(!JSON.stringify(rawTelemetry).includes('SecretAlphaService'), 'Private repo name must be redacted');
    const trustReuse = rawTelemetry.layers.solo_ownership_split.owned_live_codebase_snapshot.trust_boundary_reuse;
    assert.equal(trustReuse.neckbeard_ledgers_ingested, 1, 'Should ingest existing .neckbeard.json read-only');
    assert.equal(trustReuse.neckbeard_trust_boundaries, 2);
    assert.equal(trustReuse.graph_artifacts_ingested, 1, 'Should ingest existing rustygraphify-out/graph.json');
    assert.equal(trustReuse.graph_nodes, 2);

    // Stage 2: compute_metrics.py
    const metricsPath = path.join(dataOut, 'metrics_story.json');
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'compute_metrics.py'),
        '--telemetry', path.join(dataOut, 'raw_telemetry.json'),
        '--manifest', path.join(dataOut, 'repo_manifest.json'),
        '--out', metricsPath,
        '--methodology', path.join(dataOut, 'methodology.md'),
        '--audience', 'executive',
      ],
      { stdio: 'pipe' }
    );

    // Stage 3a: build_report.mjs with --theme blueprint-cobalt + custom --theme-css + default branding
    const customCss = path.join(tmpDir, 'hipster-override.css');
    fs.writeFileSync(customCss, '/* hipster-test-override */ :root { --custom-token: 1; }\n');
    const buildOut = execFileSync(
      process.execPath,
      [
        path.join(ROOT, 'engine', 'build_report.mjs'),
        '--metrics', metricsPath,
        '--out', reportOut,
        '--audience', 'executive',
        '--theme', 'blueprint-cobalt',
        '--theme-css', customCss,
      ],
      { encoding: 'utf8' }
    );
    const buildMeta = JSON.parse(buildOut);
    assert.equal(buildMeta.theme, 'blueprint-cobalt');
    assert.equal(buildMeta.branding, true);

    for (const htmlFile of ['index.html', 'wrapped.html', 'cards.html']) {
      const content = fs.readFileSync(path.join(reportOut, htmlFile), 'utf8');
      const m = content.match(/<script type="application\/json" id="telemetry-data">([\s\S]*?)<\/script>/);
      assert.ok(m, `Missing #telemetry-data in ${htmlFile}`);
      const embedded = JSON.parse(m[1]);
      assert.equal(embedded.meta.theme, 'blueprint-cobalt');
      assert.equal(embedded.meta.branding, true);
      assert.ok(content.includes('Built with Crew · PaceMaker'), `Missing default branding in ${htmlFile}`);
      assert.ok(content.includes('hipster-test-override'), `Missing custom --theme-css in ${htmlFile}`);
      assert.ok(!content.includes('SecretAlphaService'), `Private repo leaked in ${htmlFile}`);
    }

    const cardsHtml = fs.readFileSync(path.join(reportOut, 'cards.html'), 'utf8');
    assert.match(cardsHtml, /@page\s*\{\s*size:\s*1080px\s+1350px;\s*margin:\s*0;\s*\}/);
    assert.ok(cardsHtml.includes('slideshow-mode'), 'cards.html must support ?mode=slideshow print mode');

    // Stage 3b: build_report.mjs with --no-branding
    execFileSync(
      process.execPath,
      [
        path.join(ROOT, 'engine', 'build_report.mjs'),
        '--metrics', metricsPath,
        '--out', reportNoBrand,
        '--no-branding',
      ],
      { stdio: 'pipe' }
    );
    for (const htmlFile of ['index.html', 'wrapped.html']) {
      const content = fs.readFileSync(path.join(reportNoBrand, htmlFile), 'utf8');
      assert.ok(!content.includes('Built with Crew · PaceMaker'), `--no-branding failed on ${htmlFile}`);
    }
    const cardsNoBrand = fs.readFileSync(path.join(reportNoBrand, 'cards.html'), 'utf8');
    const embeddedNoBrand = JSON.parse(
      cardsNoBrand.match(/<script type="application\/json" id="telemetry-data">([\s\S]*?)<\/script>/)[1]
    );
    assert.equal(embeddedNoBrand.meta.branding, false);

    // Stage 4: verify render_exports.mjs helpers (sibling-prefix path guard + PDF header/page counter)
    const renderMod = await import(pathToFileURL(path.join(ROOT, 'engine', 'render_exports.mjs')).href);
    assert.equal(renderMod.isPathWithinRoot('/tmp/report', '/tmp/report/index.html'), true);
    assert.equal(renderMod.isPathWithinRoot('/tmp/report', '/tmp/report-secret/x.txt'), false);
    const fakePdf = Buffer.from('%PDF-1.7\n1 0 obj << /Type /Pages >>\n2 0 obj << /Type /Page >>\n3 0 obj << /Type /Page >>\n%%EOF');
    const pdfRes = renderMod.inspectPdfBuffer(fakePdf);
    assert.equal(pdfRes.pdf_header_verified, true);
    assert.equal(pdfRes.page_count, 2);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('v0.2.0 armored single-repo direct --root <repo> end-to-end (3 commits, 0 remotes, 0 AI trailers, subsystem concurrency, baseline_only, quality_radar + .pacemaker.json)', () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pacemaker-single-repo-'));
  try {
    const repo = path.join(tmpDir, 'SoloInternalApp');
    const dataOut = path.join(tmpDir, 'data');
    const reportOut = path.join(tmpDir, 'report');
    const storePath = path.join(tmpDir, '.pacemaker.json');
    const pulsePath = path.join(dataOut, 'crew_pulse.json');
    fs.mkdirSync(path.join(repo, 'src', 'auth'), { recursive: true });
    fs.mkdirSync(path.join(repo, 'src', 'billing'), { recursive: true });
    fs.mkdirSync(path.join(repo, 'tests'), { recursive: true });

    const gitEnv = {
      ...process.env,
      GIT_AUTHOR_NAME: 'Taylor Solo',
      GIT_AUTHOR_EMAIL: 'taylor@example.com',
      GIT_COMMITTER_NAME: 'Taylor Solo',
      GIT_COMMITTER_EMAIL: 'taylor@example.com',
    };
    const git = (args, dateIso = null) =>
      execFileSync(
        'git',
        ['-c', 'commit.gpgsign=false', '-c', 'tag.gpgSign=false', '-C', repo, ...args],
        {
          env: dateIso ? { ...gitEnv, GIT_AUTHOR_DATE: dateIso, GIT_COMMITTER_DATE: dateIso } : gitEnv,
          stdio: 'pipe',
        }
      );

    git(['init', '-b', 'main']);
    fs.writeFileSync(path.join(repo, 'src', 'auth', 'login.py'), 'def login(user):\n    return bool(user)\n');
    git(['add', '.']);
    git(['commit', '-m', 'feat: add auth login'], '2026-02-02T09:30:00-05:00');

    fs.writeFileSync(path.join(repo, 'src', 'billing', 'invoice.py'), 'def bill(amount):\n    return amount * 1.0\n');
    git(['add', '.']);
    git(['commit', '-m', 'feat: add billing invoice'], '2026-02-03T11:00:00-05:00');

    fs.writeFileSync(path.join(repo, 'tests', 'test_auth.py'), 'def test_login():\n    assert True\n');
    git(['add', '.']);
    git(['commit', '-m', 'test: verify login flow'], '2026-02-04T15:00:00-05:00');

    // Pass single git repo directly as --root <repo>
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--root', repo,
        '--out', dataOut,
        '--authors', 'Taylor Solo,taylor@example.com',
        '--privacy', 'auto',
        '--verify',
      ],
      { stdio: 'pipe' }
    );

    const rawTelemetry = JSON.parse(fs.readFileSync(path.join(dataOut, 'raw_telemetry.json'), 'utf8'));
    assert.ok(!JSON.stringify(rawTelemetry).includes('SoloInternalApp'), 'Private single repo name must be aliased');
    assert.equal(rawTelemetry.layers.solo_and_agent_deduped.commits, 3);
    assert.equal(rawTelemetry.layers.solo_and_agent_deduped.active_repos_count, 1);
    assert.ok(rawTelemetry.layers.solo_and_agent_deduped.active_subsystems_count >= 3, 'Expected >= 3 active subsystems');
    assert.equal(rawTelemetry.layers.solo_and_agent_deduped.co_authored_by_ai_commits, 0);

    const metricsPath = path.join(dataOut, 'metrics_story.json');
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'compute_metrics.py'),
        '--telemetry', path.join(dataOut, 'raw_telemetry.json'),
        '--manifest', path.join(dataOut, 'repo_manifest.json'),
        '--out', metricsPath,
        '--pulse-out', pulsePath,
        '--store-out', storePath,
        '--audience', 'executive',
      ],
      { stdio: 'pipe' }
    );

    const story = JSON.parse(fs.readFileSync(metricsPath, 'utf8'));
    assert.equal(story.meta.scope_profile, 'single-repo');
    assert.equal(story.concurrency.primary_mode, 'subsystems');
    assert.ok(story.concurrency.peak_active_subsystems_week >= 3);
    assert.equal(story.inflection.status, 'baseline_only');
    assert.equal(story.inflection.headline_multiplier, 1.0);
    assert.ok(story.quality_radar && story.quality_radar.signals);
    assert.equal(story.quality_radar.signals.harness_roi_verdict.status, 'baseline_only');
    assert.ok(story.crew_pulse.envelope.startsWith('[PACEMAKER-PULSE '));

    assert.ok(fs.existsSync(pulsePath), 'crew_pulse.json should be written');
    assert.ok(fs.existsSync(storePath), '.pacemaker.json store should be written');
    const store = JSON.parse(fs.readFileSync(storePath, 'utf8'));
    assert.equal(store.scopeProfile, 'single-repo');
    assert.equal(store.audits.length, 1);
    assert.ok(store.latestPulse.envelope.startsWith('[PACEMAKER-PULSE '));

    const buildOut = execFileSync(
      process.execPath,
      [
        path.join(ROOT, 'engine', 'build_report.mjs'),
        '--metrics', metricsPath,
        '--out', reportOut,
      ],
      { encoding: 'utf8' }
    );
    const buildMeta = JSON.parse(buildOut);
    assert.equal(buildMeta.scope_profile, 'single-repo');

    const indexHtml = fs.readFileSync(path.join(reportOut, 'index.html'), 'utf8');
    assert.ok(indexHtml.includes('id="quality-radar-grid"'), 'index.html must include Crew Quality Radar panel');
    assert.ok(indexHtml.includes('Built with Crew · PaceMaker'));
    assert.ok(!indexHtml.includes('SoloInternalApp'));
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('v0.2.0 armored multi-folder (--root dirA --root dirA/repo1 --root dirB) overlap dedup, empty 0-commit repo, --exclude, and --all-authors team mode', () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pacemaker-multi-root-'));
  try {
    const dirA = path.join(tmpDir, 'dirA');
    const dirB = path.join(tmpDir, 'dirB');
    const repo1 = path.join(dirA, 'service-one');
    const excludedRepo = path.join(dirA, 'skip-me');
    const repo2 = path.join(dirB, 'service-two');
    const emptyRepo = path.join(dirB, 'empty-repo');
    const dataSolo = path.join(tmpDir, 'out-solo');
    const dataTeam = path.join(tmpDir, 'out-team');

    for (const d of [repo1, excludedRepo, repo2, emptyRepo]) {
      fs.mkdirSync(d, { recursive: true });
    }

    const commitAs = (repoDir, fileRel, content, msg, dateIso, name, email) => {
      const target = path.join(repoDir, fileRel);
      fs.mkdirSync(path.dirname(target), { recursive: true });
      fs.writeFileSync(target, content, 'utf8');
      const env = {
        ...process.env,
        GIT_AUTHOR_NAME: name,
        GIT_AUTHOR_EMAIL: email,
        GIT_COMMITTER_NAME: name,
        GIT_COMMITTER_EMAIL: email,
        GIT_AUTHOR_DATE: dateIso,
        GIT_COMMITTER_DATE: dateIso,
      };
      execFileSync('git', ['-C', repoDir, 'add', fileRel], { env, stdio: 'pipe' });
      execFileSync('git', ['-c', 'commit.gpgsign=false', '-c', 'tag.gpgSign=false', '-C', repoDir, 'commit', '-m', msg], { env, stdio: 'pipe' });
    };

    for (const r of [repo1, excludedRepo, repo2, emptyRepo]) {
      execFileSync('git', ['-C', r, 'init', '-b', 'main'], { stdio: 'pipe' });
    }
    commitAs(repo1, 'src/a.py', 'x = 1\n', 'feat: repo1 alice', '2026-03-01T10:00:00-05:00', 'Alice Lead', 'alice@example.com');
    commitAs(excludedRepo, 'src/x.py', 'y = 1\n', 'chore: excluded', '2026-03-01T11:00:00-05:00', 'Alice Lead', 'alice@example.com');
    commitAs(repo2, 'src/b.py', 'z = 2\n', 'feat: repo2 alice', '2026-03-02T10:00:00-05:00', 'Alice Lead', 'alice@example.com');
    commitAs(repo2, 'src/c.py', 'w = 3\n', 'feat: repo2 bob', '2026-03-03T10:00:00-05:00', 'Bob Peer', 'bob@example.com');

    // Solo mode with overlapping roots (dirA + dirA/service-one + dirB), empty repo, and --exclude skip-me
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--root', dirA,
        '--root', repo1,
        '--root', dirB,
        '--exclude', 'skip-me',
        '--authors', 'Alice Lead,alice@example.com',
        '--out', dataSolo,
        '--privacy', 'strict',
        '--verify',
      ],
      { stdio: 'pipe' }
    );
    const soloTel = JSON.parse(fs.readFileSync(path.join(dataSolo, 'raw_telemetry.json'), 'utf8'));
    assert.equal(soloTel.workspace_inventory.roots_scanned_count, 3);
    assert.equal(soloTel.workspace_inventory.overlapping_checkouts_deduped, 1, 'Overlapping root must not double-count');
    assert.equal(soloTel.workspace_inventory.empty_checkouts, 1, 'Empty 0-commit repo must be handled gracefully');
    assert.equal(soloTel.layers.raw_all_repos.commits, 3, 'Raw commits must not double-count overlapping repo1 or include excluded repo');
    assert.equal(soloTel.layers.solo_and_agent_deduped.commits, 2, 'Solo mode counts only Alice commits');

    // Team mode (--all-authors) with --roots csv without passing --authors
    execFileSync(
      'python3',
      [
        path.join(ROOT, 'engine', 'analyze_velocity.py'),
        '--roots', `${dirA},${dirB}`,
        '--exclude', 'skip-me',
        '--all-authors',
        '--out', dataTeam,
        '--privacy', 'strict',
        '--verify',
      ],
      { stdio: 'pipe' }
    );
    const teamTel = JSON.parse(fs.readFileSync(path.join(dataTeam, 'raw_telemetry.json'), 'utf8'));
    assert.equal(teamTel.layers.solo_and_agent_deduped.author_mode, 'team');
    assert.equal(teamTel.layers.solo_and_agent_deduped.commits, 3, 'Team mode must include both Alice and Bob');
    assert.equal(teamTel.layers.solo_and_agent_deduped.unique_authors_count, 2);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('zero personal paths, personal emails, or private repo tokens anywhere in PaceMaker', () => {
  // Dynamically constructed tokens so the test file itself never contains literal personal strings
  const forbidden = [
    ['/', 'Users', '/', 'dr', '3'].join(''),
    ['opena', 'socket', '@'].join(''),
    ['Slope', 'Sides-Platform'].join(''),
    ['bfuse_', 'api_service'].join(''),
    ['ZeroSheet', '-Mobile'].join(''),
    ['Pentest', 'Framework'].join(''),
    ['Slop', 'Sploit'].join(''),
    ['mega-', 'maestro'].join(''),
  ];

  const allFiles = walkFiles(ROOT);
  const violations = [];
  for (const file of allFiles) {
    const text = fs.readFileSync(file, 'utf8');
    for (const token of forbidden) {
      if (text.includes(token)) {
        violations.push(`${path.relative(ROOT, file)} contains forbidden token`);
      }
    }
  }
  assert.deepEqual(violations, [], `Found personal/private token leaks:\n${violations.join('\n')}`);
});
