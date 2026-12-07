'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { spawnSync } = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const ENGINE_DIR = path.join(ROOT, 'engine');

function makeTempDir(prefix = 'pacemaker-tier13-') {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function runCmd(cmd, args, options = {}) {
  return spawnSync(cmd, args, {
    encoding: 'utf8',
    shell: false,
    maxBuffer: 32 * 1024 * 1024,
    timeout: 120000,
    ...options,
  });
}

function runGit(repoDir, args, extraEnv = {}) {
  const res = runCmd('git', ['-C', repoDir, '-c', 'commit.gpgsign=false', ...args], {
    env: { ...process.env, GIT_TERMINAL_PROMPT: '0', LC_ALL: 'C', ...extraEnv },
  });
  assert.equal(res.status, 0, `git ${args.join(' ')} failed: ${res.stderr || res.stdout}`);
  return res.stdout.trim();
}

function initRepo(repoDir) {
  fs.mkdirSync(repoDir, { recursive: true });
  runGit(repoDir, ['init', '-b', 'main']);
  runGit(repoDir, ['config', 'user.name', 'Pipeline Builder']);
  runGit(repoDir, ['config', 'user.email', 'builder@example.com']);
  runGit(repoDir, ['config', 'commit.gpgsign', 'false']);
}

function commitFiles(repoDir, filesMap, message, isoDate, authorName = 'Pipeline Builder', authorEmail = 'builder@example.com') {
  for (const [rel, content] of Object.entries(filesMap)) {
    const abs = path.join(repoDir, rel);
    fs.mkdirSync(path.dirname(abs), { recursive: true });
    fs.writeFileSync(abs, content, 'utf8');
  }
  runGit(repoDir, ['add', '-A']);
  runGit(repoDir, ['commit', '--no-verify', '-m', message], {
    GIT_AUTHOR_NAME: authorName,
    GIT_AUTHOR_EMAIL: authorEmail,
    GIT_AUTHOR_DATE: isoDate,
    GIT_COMMITTER_NAME: authorName,
    GIT_COMMITTER_EMAIL: authorEmail,
    GIT_COMMITTER_DATE: isoDate,
  });
  return runGit(repoDir, ['rev-parse', 'HEAD']).toLowerCase();
}

function buildComplexPythonFile(extraBlocks = 0) {
  const lines = ['def evaluate_rules_matrix(items, cfg):', '    acc = 0'];
  for (let i = 0; i < 145 + extraBlocks; i += 1) {
    lines.push(
      `    if cfg.get("k_${i}", True):`,
      '        for row in items:',
      `            if row.get("tag") == "t_${i}":`,
      '                for sub in row.get("subs", []):',
      `                    if sub.get("v", 0) > ${i % 5}:`,
      `                        acc += sub.get("v", 0) + ${i}`,
      '    snap = acc'
    );
  }
  lines.push('    return acc', '');
  return lines.join('\n');
}

/**
 * Lightweight deterministic DOM harness to execute real rendered scripts
 * (engine/templates/app.js and inline script in corporate-deck.html) and inspect
 * actual hydrated DOM text & visibility without requiring a browser process.
 */
function hydrateRenderedHtml(htmlText, extraScriptText = null) {
  const elements = new Map();

  const makeEl = (id) => {
    if (!elements.has(id)) {
      elements.set(id, {
        id,
        hidden: false,
        textContent: '',
        innerHTML: '',
        className: '',
        href: '',
        dataset: {},
        attrs: {},
        setAttribute(k, v) { this.attrs[k] = String(v); },
        addEventListener() {},
        querySelectorAll() { return []; },
      });
    }
    return elements.get(id);
  };

  // Pre-populate element IDs and hidden attributes from HTML markup
  const tagRe = /<[a-z0-9-]+\b[^>]*\bid="([^"]+)"[^>]*>/gi;
  let m;
  while ((m = tagRe.exec(htmlText)) !== null) {
    const tag = m[0];
    const id = m[1];
    const el = makeEl(id);
    if (/\bhidden\b/i.test(tag)) el.hidden = true;
  }

  // Extract embedded telemetry JSON payload
  const jsonMatch = htmlText.match(/<script\s+type="application\/json"\s+id="telemetry-data">([\s\S]*?)<\/script>/i);
  assert.ok(jsonMatch, 'Rendered HTML must contain embedded #telemetry-data JSON');
  const dataEl = makeEl('telemetry-data');
  dataEl.textContent = jsonMatch[1];

  const htmlAttrs = htmlText.match(/<html\b[^>]*>/i)?.[0] || '';
  const dataStyle = htmlAttrs.match(/data-style="([^"]+)"/i)?.[1] || 'social';
  const dataPalette = htmlAttrs.match(/data-palette="([^"]+)"/i)?.[1] || 'obsidian-brass';
  const dataTheme = htmlAttrs.match(/data-theme="([^"]+)"/i)?.[1] || 'dark';

  const documentObj = {
    documentElement: {
      dataset: { style: dataStyle, palette: dataPalette, theme: dataTheme },
      classList: { add() {} },
    },
    getElementById(id) {
      return elements.get(id) || null;
    },
    querySelector() {
      return { setAttribute() {} };
    },
  };

  const sandbox = {
    document: documentObj,
    window: { location: { search: '' }, print() {} },
    URL,
    URLSearchParams,
    Intl,
    Math,
    Number,
    String,
    Array,
    Object,
    JSON,
    console,
    localStorage: { getItem() { return null; }, setItem() {} },
  };

  if (extraScriptText) {
    vm.runInNewContext(extraScriptText, sandbox, { filename: 'app.js' });
  } else {
    const scriptMatches = [...htmlText.matchAll(/<script(?:\s+[^>]*)?>([\s\S]*?)<\/script>/gi)];
    const inlineJs = scriptMatches
      .filter((sm) => !/type="application\/json"/i.test(sm[0]) && !/\bsrc=/i.test(sm[0]))
      .map((sm) => sm[1])
      .join('\n');
    assert.ok(inlineJs.trim().length > 0, 'Expected inline hydration script');
    vm.runInNewContext(inlineJs, sandbox, { filename: 'inline-deck.js' });
  }

  return elements;
}

function assertNumericParity(a, b, tol = 1e-6, pathStr = 'root') {
  if (typeof a === 'number' && typeof b === 'number') {
    assert.ok(
      Math.abs(a - b) <= tol,
      `Numerical parity violation at ${pathStr}: ${a} vs ${b} (diff=${Math.abs(a - b)} > ${tol})`
    );
    return;
  }
  assert.equal(typeof a, typeof b, `Type mismatch at ${pathStr}: ${typeof a} vs ${typeof b}`);
  if (a === null || b === null) {
    assert.equal(a, b, `Null mismatch at ${pathStr}`);
    return;
  }
  if (Array.isArray(a)) {
    assert.ok(Array.isArray(b), `Array mismatch at ${pathStr}`);
    assert.equal(a.length, b.length, `Length mismatch at ${pathStr}: ${a.length} vs ${b.length}`);
    for (let i = 0; i < a.length; i += 1) {
      assertNumericParity(a[i], b[i], tol, `${pathStr}[${i}]`);
    }
    return;
  }
  if (typeof a === 'object') {
    const keysA = Object.keys(a).sort();
    const keysB = Object.keys(b).sort();
    assert.deepEqual(keysA, keysB, `Key mismatch at ${pathStr}`);
    for (const k of keysA) {
      assertNumericParity(a[k], b[k], tol, `${pathStr}.${k}`);
    }
    return;
  }
  assert.equal(a, b, `Value mismatch at ${pathStr}: ${a} vs ${b}`);
}

test('1. 6-engine chained pipeline integration + explicit rendered-output assertions (bootstrap 95% CI, Cliff\'s Delta, DORA, VIBES, Bus-Factor)', () => {
  const tmpDir = makeTempDir('pacemaker-6engine-');
  try {
    const wsDir = path.join(tmpDir, 'workspace');
    const repoDir = path.join(wsDir, 'core-platform');
    const dataDir = path.join(tmpDir, 'data');
    const cacheDir = path.join(tmpDir, 'dora-cache');
    const corpSiteDir = path.join(tmpDir, 'site-corp');
    const socialSiteDir = path.join(tmpDir, 'site-social');
    fs.mkdirSync(dataDir, { recursive: true });
    fs.mkdirSync(cacheDir, { recursive: true });

    initRepo(repoDir);
    // Add public remote + LICENSE so DORA repo slug matches cleanly
    runGit(repoDir, ['remote', 'add', 'origin', 'https://github.com/open-org/core-platform.git']);
    fs.writeFileSync(path.join(repoDir, 'LICENSE'), 'MIT License\n');

    // Pre-inflection: 6 days, 2 commits/day (12 commits) by Alice & Bob across shared subsystem
    const vibesShas = [];
    for (let dayIdx = 0; dayIdx < 6; dayIdx += 1) {
      const dayStr = `2026-01-${String(2 + dayIdx * 2).padStart(2, '0')}`;
      for (let j = 0; j < 2; j += 1) {
        const who = j === 0 ? ['Alice Dev', 'alice@example.com'] : ['Bob Dev', 'bob@example.com'];
        commitFiles(
          repoDir,
          {
            [`src/shared/mod_${dayIdx}_${j}.py`]: `def shared_${dayIdx}_${j}(x):\n    return x + ${dayIdx + j}\n`.repeat(12),
            [`tests/test_shared_${dayIdx}_${j}.py`]: `def test_s_${dayIdx}_${j}():\n    assert True\n`,
          },
          `feat(shared): baseline module ${dayIdx}-${j}`,
          `${dayStr}T${String(10 + j * 2).padStart(2, '0')}:00:00Z`,
          who[0],
          who[1]
        );
      }
    }

    // Post-inflection: 6 days, 6 commits/day (36 commits) — 3.0x step change!
    // Include:
    //  - silo subsystem `src/silo_billing/` authored exclusively by Alice (bus_factor == 1)
    //  - burning complex file `src/silo_billing/monolith.py` (>800 prod LOC, >=20% deep nesting, touched 6 times!)
    //  - VIBES-attested commits reworked within 14 days
    for (let dayIdx = 0; dayIdx < 6; dayIdx += 1) {
      const dayStr = `2026-03-${String(2 + dayIdx * 2).padStart(2, '0')}`;
      for (let j = 0; j < 6; j += 1) {
        const isSilo = j < 2;
        const who = isSilo ? ['Alice Dev', 'alice@example.com'] : (j % 2 === 0 ? ['Alice Dev', 'alice@example.com'] : ['Bob Dev', 'bob@example.com']);
        const files = {};
        if (j === 0) {
          files['src/silo_billing/monolith.py'] = buildComplexPythonFile(dayIdx);
          files['tests/test_monolith.py'] = `def test_mono_${dayIdx}():\n    assert True\n`;
        } else if (j === 1) {
          files[`src/silo_billing/svc_${dayIdx}.py`] = Array.from({ length: 18 }, (_, k) => `VAL_${k} = ${dayIdx + k}`).join('\n') + '\n';
        } else {
          files[`src/api/handler_${dayIdx}_${j}.py`] = Array.from({ length: 22 }, (_, k) => `def h_${k}(v): return v + ${k + dayIdx}`).join('\n') + '\n';
          if (j % 2 === 0) {
            files[`tests/test_handler_${dayIdx}_${j}.py`] = `def test_h_${dayIdx}_${j}():\n    assert True\n`;
          }
        }
        const sha = commitFiles(
          repoDir,
          files,
          `feat: post-inflection change ${dayIdx}-${j}\n\nCo-Authored-By: Claude <noreply@anthropic.com>`,
          `${dayStr}T${String(9 + j).padStart(2, '0')}:00:00Z`,
          who[0],
          who[1]
        );
        if (dayIdx === 0 && (j === 1 || j === 2)) {
          vibesShas.push({ sha, file: j === 1 ? 'src/silo_billing/svc_0.py' : 'src/api/handler_0_2.py', lines: 18 });
        }
        if (dayIdx === 1 && j === 2) {
          vibesShas.push({ sha, file: 'src/api/handler_1_2.py', lines: 22 });
        }
      }
    }

    // Add a 14-day rework commit on one of the VIBES-attested files (2026-03-06 -> 4d after 2026-03-02)
    commitFiles(
      repoDir,
      { 'src/silo_billing/svc_0.py': Array.from({ length: 18 }, (_, k) => `VAL_${k} = ${100 + k}`).join('\n') + '\n' },
      'fix(silo_billing): rework attested billing svc',
      '2026-03-06T16:00:00Z',
      'Alice Dev',
      'alice@example.com'
    );

    // Create .ai-audit/ VIBES v1.3 metadata (annotations.jsonl + manifest.json + config.json)
    const auditDir = path.join(repoDir, '.ai-audit');
    fs.mkdirSync(auditDir, { recursive: true });
    const envHash = 'c'.repeat(64);
    fs.writeFileSync(
      path.join(auditDir, 'config.json'),
      JSON.stringify({ standard: 'VIBES', standard_version: '1.3', assurance_level: 'high' }),
      'utf8'
    );
    fs.writeFileSync(
      path.join(auditDir, 'manifest.json'),
      JSON.stringify({
        standard: 'VIBES',
        version: '1.3',
        entries: {
          [envHash]: {
            type: 'environment',
            tool_name: 'Antigravity CLI',
            tool_version: '1.5.25',
            model_name: 'gemini-4-neon',
            model_version: '1.0',
          },
        },
      }),
      'utf8'
    );
    fs.writeFileSync(
      path.join(auditDir, 'annotations.jsonl'),
      vibesShas
        .map((v, idx) =>
          JSON.stringify({
            type: 'line',
            file_path: v.file,
            line_start: 1,
            line_end: v.lines,
            commit_hash: v.sha,
            environment_hash: envHash,
            action: 'create',
            timestamp: `2026-03-0${2 + idx}T11:00:00Z`,
            assurance_level: 'high',
          })
        )
        .join('\n') + '\n',
      'utf8'
    );

    // Offline DORA cache snapshot for open-org/core-platform
    fs.writeFileSync(
      path.join(cacheDir, 'github__open-org__core-platform.json'),
      JSON.stringify({
        schema_version: '1.0.0',
        provider: 'github',
        repo: 'open-org/core-platform',
        visibility: 'public',
        is_private: false,
        pull_requests: [
          {
            number: 11,
            title: 'feat: core pipeline v1',
            author: 'alice',
            state: 'merged',
            created_at: '2026-03-02T10:00:00Z',
            first_commit_at: '2026-03-02T08:00:00Z',
            first_review_at: '2026-03-02T12:00:00Z',
            merged_at: '2026-03-02T14:00:00Z',
            deployed_at: '2026-03-02T16:00:00Z',
            merge_commit_sha: 'dora-sha-11',
            labels: ['feature'],
          },
          {
            number: 12,
            title: 'feat: core pipeline v2',
            author: 'bob',
            state: 'merged',
            created_at: '2026-03-04T10:00:00Z',
            first_commit_at: '2026-03-04T06:00:00Z',
            first_review_at: '2026-03-04T14:00:00Z',
            merged_at: '2026-03-04T16:00:00Z',
            deployed_at: '2026-03-04T18:00:00Z',
            merge_commit_sha: 'dora-sha-12',
            labels: ['feature'],
          },
        ],
        deployments: [
          { id: 'dep-1', commit_sha: 'dora-sha-11', created_at: '2026-03-02T16:00:00Z', status: 'success' },
          { id: 'dep-2', commit_sha: 'dora-sha-12', created_at: '2026-03-04T18:00:00Z', status: 'success' },
          { id: 'dep-3', commit_sha: 'dora-sha-13', created_at: '2026-03-10T18:00:00Z', status: 'failure' },
          { id: 'dep-4', commit_sha: 'dora-sha-14', created_at: '2026-03-11T18:00:00Z', status: 'success' },
        ],
        workflow_runs: [
          { id: 101, name: 'CI', head_sha: 'ci-a', run_attempt: 1, conclusion: 'failure', created_at: '2026-03-02T11:00:00Z' },
          { id: 102, name: 'CI', head_sha: 'ci-a', run_attempt: 2, conclusion: 'success', created_at: '2026-03-02T11:20:00Z' },
          { id: 103, name: 'CI', head_sha: 'ci-b', run_attempt: 1, conclusion: 'success', created_at: '2026-03-04T11:00:00Z' },
          { id: 104, name: 'CI', head_sha: 'ci-c', run_attempt: 1, conclusion: 'success', created_at: '2026-03-10T11:00:00Z' },
        ],
      }),
      'utf8'
    );

    const rawOut = path.join(dataDir, 'raw_telemetry.json');
    const manifestOut = path.join(dataDir, 'repo_manifest.json');
    const doraOut = path.join(dataDir, 'dora_metrics.json');
    const vibesOut = path.join(dataDir, 'vibes_correlation.json');
    const bfOut = path.join(dataDir, 'bus_factor.json');
    const ddbFile = path.join(dataDir, 'analytics.duckdb');
    const corpStoryOut = path.join(dataDir, 'metrics_story_corp.json');
    const corpMethodOut = path.join(dataDir, 'methodology_corp.md');
    const corpCsvOut = path.join(dataDir, 'kpi_summary.csv');
    const persStoryOut = path.join(dataDir, 'metrics_story_pers.json');
    const persJournalOut = path.join(dataDir, 'personal_retrospective.md');
    const socialStoryOut = path.join(dataDir, 'metrics_story_social.json');
    const socialCopyOut = path.join(dataDir, 'linkedin_post_draft.md');

    // ENGINE 1: analyze_velocity.py
    const r1 = runCmd('python3', [
      path.join(ENGINE_DIR, 'analyze_velocity.py'),
      '--root', wsDir,
      '--all-authors',
      '--privacy', 'internal',
      '--backend', 'auto',
      '--duckdb-out', ddbFile,
      '--out', dataDir,
      '--summary-json',
    ]);
    assert.equal(r1.status, 0, `Engine 1 analyze_velocity failed: ${r1.stderr}`);
    assert.ok(fs.existsSync(rawOut) && fs.existsSync(manifestOut));

    // ENGINE 2: dora_ingest.py (--offline --enclave)
    const r2 = runCmd('python3', [
      path.join(ENGINE_DIR, 'dora_ingest.py'),
      '--repo', 'open-org/core-platform',
      '--since', '2026-01-01',
      '--until', '2026-03-31',
      '--privacy', 'internal',
      '--offline',
      '--enclave',
      '--cache-dir', cacheDir,
      '--out', doraOut,
      '--verify',
    ]);
    assert.equal(r2.status, 0, `Engine 2 dora_ingest failed: ${r2.stderr}`);

    // ENGINE 3: vibes_correlate.py
    const r3 = runCmd('python3', [
      path.join(ENGINE_DIR, 'vibes_correlate.py'),
      '--root', wsDir,
      '--telemetry', rawOut,
      '--manifest', manifestOut,
      '--privacy', 'internal',
      '--out', vibesOut,
      '--verify',
    ]);
    assert.equal(r3.status, 0, `Engine 3 vibes_correlate failed: ${r3.stderr}`);

    // ENGINE 4: bus_factor.py (--all-authors)
    const r4 = runCmd('python3', [
      path.join(ENGINE_DIR, 'bus_factor.py'),
      '--root', wsDir,
      '--telemetry', rawOut,
      '--manifest', manifestOut,
      '--all-authors',
      '--privacy', 'internal',
      '--out', bfOut,
      '--verify',
    ]);
    assert.equal(r4.status, 0, `Engine 4 bus_factor failed: ${r4.stderr}`);

    // ENGINE 5: duckdb_store.py (materialize + query summary & hotspots)
    const r5 = runCmd('python3', [
      path.join(ENGINE_DIR, 'duckdb_store.py'),
      '--telemetry', rawOut,
      '--vibes', vibesOut,
      '--dora', doraOut,
      '--backend', 'auto',
      '--privacy', 'internal',
      '--query', 'summary',
    ]);
    assert.equal(r5.status, 0, `Engine 5 duckdb_store failed: ${r5.stderr}`);
    const ddbSummary = JSON.parse(r5.stdout);
    assert.ok(ddbSummary.result.commits_total >= 49);
    assert.equal(ddbSummary.result.vibes.repos_correlated, 1);
    assert.equal(ddbSummary.result.dora.total_deployments, 4);

    // ENGINE 6: compute_metrics.py (corporate, personal, social) + build_report.mjs
    const r6Corp = runCmd('python3', [
      path.join(ENGINE_DIR, 'compute_metrics.py'),
      '--telemetry', rawOut,
      '--manifest', manifestOut,
      '--dora', doraOut,
      '--vibes', vibesOut,
      '--bus-factor', bfOut,
      '--style', 'corporate',
      '--out', corpStoryOut,
      '--methodology', corpMethodOut,
      '--csv-out', corpCsvOut,
      '--summary-json',
    ]);
    assert.equal(r6Corp.status, 0, `Engine 6 compute_metrics (corporate) failed: ${r6Corp.stderr}`);

    const r6Pers = runCmd('python3', [
      path.join(ENGINE_DIR, 'compute_metrics.py'),
      '--telemetry', rawOut,
      '--manifest', manifestOut,
      '--dora', doraOut,
      '--vibes', vibesOut,
      '--bus-factor', bfOut,
      '--style', 'personal',
      '--out', persStoryOut,
      '--journal-out', persJournalOut,
      '--summary-json',
    ]);
    assert.equal(r6Pers.status, 0, `Engine 6 compute_metrics (personal) failed: ${r6Pers.stderr}`);

    const r6Social = runCmd('python3', [
      path.join(ENGINE_DIR, 'compute_metrics.py'),
      '--telemetry', rawOut,
      '--manifest', manifestOut,
      '--dora', doraOut,
      '--vibes', vibesOut,
      '--bus-factor', bfOut,
      '--style', 'social',
      '--out', socialStoryOut,
      '--social-copy-out', socialCopyOut,
      '--summary-json',
    ]);
    assert.equal(r6Social.status, 0, `Engine 6 compute_metrics (social) failed: ${r6Social.stderr}`);

    // Build HTML briefings (corporate + social)
    const bCorp = runCmd(process.execPath, [
      path.join(ENGINE_DIR, 'build_report.mjs'),
      '--metrics', corpStoryOut,
      '--out', corpSiteDir,
      '--style', 'corporate',
    ]);
    assert.equal(bCorp.status, 0, `build_report (corporate) failed: ${bCorp.stderr}`);

    const bSocial = runCmd(process.execPath, [
      path.join(ENGINE_DIR, 'build_report.mjs'),
      '--metrics', socialStoryOut,
      '--out', socialSiteDir,
      '--style', 'social',
    ]);
    assert.equal(bSocial.status, 0, `build_report (social) failed: ${bSocial.stderr}`);

    const story = JSON.parse(fs.readFileSync(corpStoryOut, 'utf8'));
    assert.equal(story.inflection.status, 'inflection_detected');
    assert.ok(story.inflection.ci_95_low != null && story.inflection.ci_95_high != null);
    assert.ok(story.inflection.cliffs_delta != null);
    assert.equal(story.dora_metrics.status, 'ok');
    assert.equal(story.vibes_correlation.status, 'correlated');
    assert.equal(story.bus_factor_and_hotspots.bus_factor.status, 'analyzed');
    assert.ok(story.bus_factor_and_hotspots.bus_factor.silo_subsystems_count >= 1);
    assert.ok(story.bus_factor_and_hotspots.hotspots.burning_files_count >= 1);

    // === EXPLICIT RENDERED-OUTPUT ASSERTIONS ===
    // 1. render_methodology_markdown (methodology_corp.md)
    const methodMd = fs.readFileSync(corpMethodOut, 'utf8');
    assert.match(methodMd, /## Inflection, Statistical Confidence & Quality Guardrails/);
    assert.ok(
      methodMd.includes(`[${story.inflection.ci_95_low.toFixed(2)}x, ${story.inflection.ci_95_high.toFixed(2)}x]`),
      'methodology.md must render exact Bootstrap 95% CI bounds'
    );
    assert.ok(
      methodMd.includes(`${story.inflection.cliffs_delta >= 0 ? '+' : ''}${story.inflection.cliffs_delta.toFixed(4)} (${story.inflection.effect_magnitude})`),
      'methodology.md must render exact Cliff\'s Delta & magnitude'
    );
    assert.ok(methodMd.includes(`\`${story.inflection.confidence_verdict}\``), 'methodology.md must render confidence_verdict');
    assert.match(methodMd, /## DORA Delivery & CI Reliability/);
    assert.ok(methodMd.includes('10.00h'), 'methodology.md must render DORA median lead time (10.00h)');
    assert.ok(methodMd.includes('25.00%'), 'methodology.md must render DORA CFR (25.00%)');
    assert.ok(methodMd.includes('33.33%'), 'methodology.md must render DORA CI flake rate (33.33%)');
    assert.ok(methodMd.includes(story.dora_metrics.verification.source_dora_sha256), 'methodology.md must include source_dora_sha256');
    assert.match(methodMd, /## VIBES AI-vs-Human Provenance & Rework/);
    assert.ok(methodMd.includes('Antigravity CLI/gemini-4-neon'), 'methodology.md must render VIBES tool/model breakdown');
    assert.ok(methodMd.includes(story.vibes_correlation.verification.source_vibes_sha256), 'methodology.md must include source_vibes_sha256');
    assert.match(methodMd, /## Bus Factor, Knowledge Silos & Churn × Complexity Hotspots/);
    assert.ok(methodMd.includes('silo_billing'), 'methodology.md must render team knowledge silo target');
    assert.ok(methodMd.includes('monolith.py'), 'methodology.md must render burning complexity hotspot');

    // 2. render_personal_journal_markdown (personal_retrospective.md)
    const journalMd = fs.readFileSync(persJournalOut, 'utf8');
    assert.ok(journalMd.includes('Bootstrap 95% CI'), 'personal journal must render Bootstrap 95% CI');
    assert.ok(journalMd.includes("Cliff's Delta"), 'personal journal must render Cliff\'s Delta');
    assert.ok(journalMd.includes('## DORA Delivery & CI Reliability'), 'personal journal must render DORA section');
    assert.ok(journalMd.includes('## AI vs. Human Craft & Rework (VIBES)'), 'personal journal must render VIBES section');
    assert.ok(journalMd.includes('## Bus Factor & Churn × Complexity Hotspots'), 'personal journal must render Bus Factor section');

    // 3. render_social_copy_markdown (linkedin_post_draft.md)
    const socialCopy = fs.readFileSync(socialCopyOut, 'utf8');
    const [mainPostPart, firstCommentPart] = socialCopy.split('## First Comment A');
    assert.ok(firstCommentPart, 'linkedin_post_draft.md must contain First Comment A');
    assert.ok(!/\b[0-9a-f]{64}\b/i.test(mainPostPart), 'Main post body must contain 0 SHA-256 hashes');
    assert.ok(firstCommentPart.includes('Bootstrap 95% CI'), 'First Comment A must render Bootstrap 95% CI');
    assert.ok(firstCommentPart.includes("Cliff's Delta"), 'First Comment A must render Cliff\'s Delta');
    assert.ok(firstCommentPart.includes('DORA Delivery & CI Reliability'), 'First Comment A must render DORA summary');
    assert.ok(firstCommentPart.includes('VIBES Provenance & Rework'), 'First Comment A must render VIBES summary');
    assert.ok(firstCommentPart.includes('Bus Factor & Hotspots'), 'First Comment A must render Bus-Factor summary');

    // 4. Hydrated HTML DOM assertions on index.html + app.js (corporate)
    const corpIndexHtml = fs.readFileSync(path.join(corpSiteDir, 'index.html'), 'utf8');
    const corpAppJs = fs.readFileSync(path.join(corpSiteDir, 'app.js'), 'utf8');
    const dom = hydrateRenderedHtml(corpIndexHtml, corpAppJs);

    assert.equal(dom.get('statistical-confidence-panel').hidden, false, '#statistical-confidence-panel must unhide');
    assert.ok(dom.get('statistical-confidence-panel').innerHTML.includes('Bootstrap 95% CI'), 'DOM must render Bootstrap 95% CI card');
    assert.ok(dom.get('statistical-confidence-panel').innerHTML.includes("Cliff's Delta"), 'DOM must render Cliff\'s Delta card');
    assert.ok(
      dom.get('statistical-confidence-panel').innerHTML.includes(`[${story.inflection.ci_95_low.toFixed(2)}×, ${story.inflection.ci_95_high.toFixed(2)}×]`),
      'DOM must render exact CI bounds'
    );
    assert.equal(dom.get('dora-metrics-section').hidden, false, '#dora-metrics-section must unhide');
    assert.ok(dom.get('dora-metrics-grid').innerHTML.includes('10.00h'), 'DOM must render DORA lead time');
    assert.ok(dom.get('dora-metrics-grid').innerHTML.includes('25.00%'), 'DOM must render DORA CFR');
    assert.equal(dom.get('vibes-correlation-section').hidden, false, '#vibes-correlation-section must unhide');
    assert.ok(dom.get('vibes-metrics-grid').innerHTML.includes('VIBES-Attested Share'), 'DOM must render VIBES section');
    assert.equal(dom.get('bus-factor-section').hidden, false, '#bus-factor-section must unhide');
    assert.ok(dom.get('bus-factor-table-body').innerHTML.includes('silo_billing'), 'DOM must render knowledge silo row');
    assert.ok(dom.get('bus-factor-table-body').innerHTML.includes('monolith.py'), 'DOM must render burning hotspot row');
    assert.ok(dom.get('receipt-box').textContent.includes('Bootstrap 95% CI'), 'Receipt box must include Bootstrap 95% CI');
    assert.ok(dom.get('receipt-box').textContent.includes('DORA SHA-256'), 'Receipt box must include DORA SHA-256');
    assert.ok(dom.get('receipt-box').textContent.includes('VIBES SHA-256'), 'Receipt box must include VIBES SHA-256');

    // 5. Hydrated HTML DOM assertions on corporate-deck.html (16:9 boardroom deck)
    const corpDeckHtml = fs.readFileSync(path.join(corpSiteDir, 'corporate-deck.html'), 'utf8');
    const deckDom = hydrateRenderedHtml(corpDeckHtml);
    const deckMarkup = deckDom.get('deck-mount').innerHTML;
    assert.ok(deckMarkup.includes('95% CI'), 'corporate-deck.html must render 95% CI');
    assert.ok(deckMarkup.includes("Cliff's δ="), 'corporate-deck.html must render Cliff\'s Delta');
    assert.ok(deckMarkup.includes('DORA'), 'corporate-deck.html must render DORA metrics');
    assert.ok(deckMarkup.includes('VIBES'), 'corporate-deck.html must render VIBES metrics');
    assert.ok(deckMarkup.includes('Bus Factor'), 'corporate-deck.html must render Bus Factor summary');
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('2. DORA & VIBES boundary edge cases: zero deploys, single contributor (solo vs team), and revert bursts', () => {
  const tmpDir = makeTempDir('pacemaker-edges-');
  try {
    const cacheDir = path.join(tmpDir, 'cache');
    const outDir = path.join(tmpDir, 'out');
    fs.mkdirSync(cacheDir, { recursive: true });
    fs.mkdirSync(outDir, { recursive: true });

    // --- 2a. Zero deploys + single-author self-review PR only ---
    fs.writeFileSync(
      path.join(cacheDir, 'github__open-org__zero-deploy-repo.json'),
      JSON.stringify({
        schema_version: '1.0.0',
        provider: 'github',
        repo: 'open-org/zero-deploy-repo',
        visibility: 'public',
        is_private: false,
        pull_requests: [
          {
            number: 1,
            title: 'feat: solo PR with self-review only',
            author: 'solo-dev',
            state: 'merged',
            created_at: '2026-04-01T10:00:00Z',
            first_commit_at: '2026-04-01T09:00:00Z',
            reviews: [{ author: 'solo-dev', submitted_at: '2026-04-01T10:05:00Z' }],
            merged_at: '2026-04-01T11:00:00Z',
            merge_commit_sha: 'zero-sha-1',
            labels: ['feature'],
          },
        ],
        deployments: [],
        workflow_runs: [],
      }),
      'utf8'
    );
    const zeroDoraOut = path.join(outDir, 'dora_zero.json');
    const rZero = runCmd('python3', [
      path.join(ENGINE_DIR, 'dora_ingest.py'),
      '--repo', 'open-org/zero-deploy-repo',
      '--since', '2026-04-01',
      '--until', '2026-04-30',
      '--offline',
      '--enclave',
      '--cache-dir', cacheDir,
      '--out', zeroDoraOut,
    ]);
    assert.equal(rZero.status, 0, `zero-deploy dora_ingest failed: ${rZero.stderr}`);
    const zeroDora = JSON.parse(fs.readFileSync(zeroDoraOut, 'utf8'));
    assert.equal(zeroDora.portfolio.deployment_frequency.total_deployments, 0);
    assert.equal(zeroDora.portfolio.deployment_frequency.dora_band, 'insufficient_data');
    assert.equal(zeroDora.portfolio.change_failure_rate.cfr_pct, null);
    assert.equal(zeroDora.portfolio.change_failure_rate.dora_band, 'insufficient_data');
    assert.equal(zeroDora.portfolio.pr_metrics.review_turnaround_hours.median, null, 'Self-review must be ignored');
    assert.equal(zeroDora.portfolio.ci_reliability.flake_rate_pct, null);

    // --- 2b. Single contributor repo + revert bursts (git + VIBES + DORA) ---
    const wsDir = path.join(tmpDir, 'ws-burst');
    const repoDir = path.join(wsDir, 'revert-burst-app');
    initRepo(repoDir);
    runGit(repoDir, ['remote', 'add', 'origin', 'https://github.com/open-org/revert-burst-app.git']);
    fs.writeFileSync(path.join(repoDir, 'LICENSE'), 'MIT\n');

    const attestedShas = [];
    // 6 single-contributor commits including 3 reverts (50% revert burst!) + VIBES rework
    for (let i = 0; i < 3; i += 1) {
      const f = `src/payments/step_${i}.py`;
      const s = commitFiles(
        repoDir,
        { [f]: `def pay_${i}(v):\n    return v * ${i + 1}\n`.repeat(8) },
        `feat(payments): add step ${i}`,
        `2026-05-0${1 + i * 2}T10:00:00Z`,
        'Solo Maintainer',
        'solo@example.com'
      );
      attestedShas.push({ sha: s, file: f });
      commitFiles(
        repoDir,
        { [f]: `def pay_${i}(v):\n    return 0\n` },
        `Revert "feat(payments): add step ${i}"`,
        `2026-05-0${2 + i * 2}T10:00:00Z`,
        'Solo Maintainer',
        'solo@example.com'
      );
    }
    // Add 2 stable human-only commits so human 14d cohort is non-empty (0% human rework vs 100% VIBES rework)
    commitFiles(
      repoDir,
      { 'src/payments/stable_a.py': 'def stable_a():\n    return 1\n' },
      'feat(payments): stable helper a',
      '2026-05-01T14:00:00Z',
      'Solo Maintainer',
      'solo@example.com'
    );
    commitFiles(
      repoDir,
      { 'src/payments/stable_b.py': 'def stable_b():\n    return 2\n' },
      'feat(payments): stable helper b',
      '2026-05-02T14:00:00Z',
      'Solo Maintainer',
      'solo@example.com'
    );

    const auditDir = path.join(repoDir, '.ai-audit');
    fs.mkdirSync(auditDir, { recursive: true });
    const envHash = 'd'.repeat(64);
    fs.writeFileSync(path.join(auditDir, 'config.json'), JSON.stringify({ standard: 'VIBES', standard_version: '1.3' }));
    fs.writeFileSync(
      path.join(auditDir, 'manifest.json'),
      JSON.stringify({
        standard: 'VIBES',
        version: '1.3',
        entries: { [envHash]: { type: 'environment', tool_name: 'Codex', model_name: 'gpt-5' } },
      })
    );
    fs.writeFileSync(
      path.join(auditDir, 'annotations.jsonl'),
      attestedShas
        .map((item) =>
          JSON.stringify({
            type: 'line',
            file_path: item.file,
            line_start: 1,
            line_end: 16,
            commit_hash: item.sha,
            environment_hash: envHash,
            action: 'create',
            timestamp: '2026-05-01T09:59:00Z',
          })
        )
        .join('\n') + '\n'
    );

    // DORA revert burst snapshot: 3 failed/reverted out of 4 deployments => 75% CFR alert
    fs.writeFileSync(
      path.join(cacheDir, 'github__open-org__revert-burst-app.json'),
      JSON.stringify({
        schema_version: '1.0.0',
        provider: 'github',
        repo: 'open-org/revert-burst-app',
        visibility: 'public',
        is_private: false,
        pull_requests: [
          { number: 1, title: 'Revert: step 0', author: 'solo', state: 'merged', created_at: '2026-05-02T09:00:00Z', merged_at: '2026-05-02T10:00:00Z', merge_commit_sha: 'rb-1', labels: ['revert'] },
          { number: 2, title: 'Revert: step 1', author: 'solo', state: 'merged', created_at: '2026-05-04T09:00:00Z', merged_at: '2026-05-04T10:00:00Z', merge_commit_sha: 'rb-2', labels: ['revert'] },
          { number: 3, title: 'Revert: step 2', author: 'solo', state: 'merged', created_at: '2026-05-06T09:00:00Z', merged_at: '2026-05-06T10:00:00Z', merge_commit_sha: 'rb-3', labels: ['revert'] },
        ],
        deployments: [
          { id: 'd1', commit_sha: 'rb-0', created_at: '2026-05-01T12:00:00Z', status: 'success' },
          { id: 'd2', commit_sha: 'rb-1', created_at: '2026-05-02T12:00:00Z', status: 'failure' },
          { id: 'd3', commit_sha: 'rb-2', created_at: '2026-05-04T12:00:00Z', status: 'failure' },
          { id: 'd4', commit_sha: 'rb-3', created_at: '2026-05-06T12:00:00Z', status: 'failure' },
        ],
        workflow_runs: [],
      }),
      'utf8'
    );

    const burstData = path.join(outDir, 'burst-data');
    fs.mkdirSync(burstData, { recursive: true });
    const burstDoraOut = path.join(outDir, 'dora_burst.json');
    const burstSoloBfOut = path.join(outDir, 'bf_solo.json');
    const burstTeamBfOut = path.join(outDir, 'bf_team.json');
    const burstStoryOut = path.join(outDir, 'story_burst.json');
    const burstMethodOut = path.join(outDir, 'method_burst.md');

    assert.equal(
      runCmd('python3', [path.join(ENGINE_DIR, 'analyze_velocity.py'), '--root', wsDir, '--all-authors', '--privacy', 'internal', '--out', burstData]).status,
      0
    );
    assert.equal(
      runCmd('python3', [path.join(ENGINE_DIR, 'dora_ingest.py'), '--repo', 'open-org/revert-burst-app', '--since', '2026-05-01', '--until', '2026-05-31', '--offline', '--enclave', '--cache-dir', cacheDir, '--out', burstDoraOut]).status,
      0
    );
    // Solo bus factor -> honest solo_mode_na
    assert.equal(
      runCmd('python3', [path.join(ENGINE_DIR, 'bus_factor.py'), '--root', wsDir, '--telemetry', path.join(burstData, 'raw_telemetry.json'), '--manifest', path.join(burstData, 'repo_manifest.json'), '--solo', '--privacy', 'internal', '--out', burstSoloBfOut]).status,
      0
    );
    const soloBf = JSON.parse(fs.readFileSync(burstSoloBfOut, 'utf8'));
    assert.equal(soloBf.bus_factor.status, 'solo_mode_na');
    assert.equal(soloBf.bus_factor.silo_subsystems_count, 0);

    // Team bus factor with single contributor -> flags bus_factor == 1 silo
    assert.equal(
      runCmd('python3', [path.join(ENGINE_DIR, 'bus_factor.py'), '--root', wsDir, '--telemetry', path.join(burstData, 'raw_telemetry.json'), '--manifest', path.join(burstData, 'repo_manifest.json'), '--all-authors', '--privacy', 'internal', '--out', burstTeamBfOut]).status,
      0
    );
    const teamBf = JSON.parse(fs.readFileSync(burstTeamBfOut, 'utf8'));
    assert.equal(teamBf.bus_factor.status, 'analyzed');
    assert.equal(teamBf.bus_factor.min_bus_factor, 1);
    assert.ok(teamBf.bus_factor.silo_subsystems_count >= 1);

    // Compute metrics with revert bursts + DORA 75% CFR + VIBES 100% vs 0% 14d rework
    const cmBurst = runCmd('python3', [
      path.join(ENGINE_DIR, 'compute_metrics.py'),
      '--telemetry', path.join(burstData, 'raw_telemetry.json'),
      '--manifest', path.join(burstData, 'repo_manifest.json'),
      '--dora', burstDoraOut,
      '--bus-factor', burstTeamBfOut,
      '--style', 'corporate',
      '--out', burstStoryOut,
      '--methodology', burstMethodOut,
    ]);
    assert.equal(cmBurst.status, 0, `compute_metrics burst failed: ${cmBurst.stderr}`);
    const burstStory = JSON.parse(fs.readFileSync(burstStoryOut, 'utf8'));
    assert.equal(burstStory.quality_radar.overall_status, 'ALERT');
    assert.equal(burstStory.quality_radar.signals.revert_rate_signal.status, 'alert');
    assert.equal(burstStory.quality_radar.signals.dora_change_failure_rate.status, 'alert');
    assert.equal(burstStory.quality_radar.signals.vibes_rework_delta.status, 'watch');
    const regCats = burstStory.corporate_kpi.risk_and_debt_register.map((r) => r.category);
    assert.ok(regCats.includes('Release Stability'), 'Risk Register must flag revert burst');
    assert.ok(regCats.includes('DORA Change Failure Rate'), 'Risk Register must flag DORA CFR burst');
    assert.ok(regCats.includes('AI-Assisted Rework / Churn'), 'Risk Register must flag VIBES rework delta');
    assert.ok(regCats.includes('Knowledge Silo / Bus Factor'), 'Risk Register must flag single-contributor team silo');
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('3. Tier 3 Value-Validation: Analytical calibration of Bootstrap 95% CI and Cliff\'s Delta against known exact fixtures', () => {
  const pyScript = `
import json, sys
sys.path.insert(0, "engine")
import compute_metrics as cm

out = {}

# 1. Identical distributions -> exact delta 0.0, negligible, CI [1.0, 1.0], inconclusive_variance
out["identical"] = cm.compute_bootstrap_ci_and_cliffs_delta([5]*10, [5]*10)

# 2. Exact hand-computed fractional Cliff's Delta:
#    pre = [1, 2, 3, 4], post = [2, 3, 4, 5]
#    16 pairs: greater = 1+2+3+4 = 10, less = 2+1+0+0 = 3, ties = 3 => delta = (10 - 3)/16 = 0.4375 (medium)
out["fractional_delta"] = cm.compute_cliffs_delta([1, 2, 3, 4], [2, 3, 4, 5])
out["fractional_mag"] = cm.classify_cliffs_delta_magnitude(out["fractional_delta"])

# 3. Complete stochastic dominance (+1.0 large) & reverse dominance (-1.0 large)
out["pos_dom"] = cm.compute_bootstrap_ci_and_cliffs_delta([2]*20, [6]*20)
out["neg_dom"] = cm.compute_bootstrap_ci_and_cliffs_delta([8]*15, [2]*15)

# 4. Exact Romano et al. (2006) threshold classification
out["bands"] = {
    "neg": cm.classify_cliffs_delta_magnitude(0.146),
    "small_lo": cm.classify_cliffs_delta_magnitude(0.147),
    "small_hi": cm.classify_cliffs_delta_magnitude(0.329),
    "med_lo": cm.classify_cliffs_delta_magnitude(0.33),
    "med_hi": cm.classify_cliffs_delta_magnitude(0.473),
    "large_lo": cm.classify_cliffs_delta_magnitude(0.474),
}

# 5. Analytical ratio coverage (true ratio = 2.0) and N-scaling precision (N=40 tighter than N=8)
pre_small = [8, 9, 10, 10, 10, 10, 11, 12]
post_small = [16, 18, 20, 20, 20, 20, 22, 24]
pre_large = pre_small * 5
post_large = post_small * 5
out["small_n"] = cm.compute_bootstrap_ci_and_cliffs_delta(pre_small, post_small)
out["large_n"] = cm.compute_bootstrap_ci_and_cliffs_delta(pre_large, post_large)

# 6. Permutation invariance (reversed inputs produce bit-exact seed, CI, and Cliff's Delta)
out["perm_a"] = cm.compute_bootstrap_ci_and_cliffs_delta([1, 5, 2, 4, 3, 2], [9, 12, 10, 14, 11, 13])
out["perm_b"] = cm.compute_bootstrap_ci_and_cliffs_delta([2, 3, 4, 2, 5, 1], [13, 11, 14, 10, 12, 9])

print(json.dumps(out))
`;
  const res = runCmd('python3', ['-c', pyScript], { cwd: ROOT });
  assert.equal(res.status, 0, `Calibration script failed: ${res.stderr}`);
  const cal = JSON.parse(res.stdout);

  // Identical
  assert.equal(cal.identical.cliffs_delta, 0.0);
  assert.equal(cal.identical.effect_magnitude, 'negligible');
  assert.equal(cal.identical.ci_95_low, 1.0);
  assert.equal(cal.identical.ci_95_high, 1.0);
  assert.equal(cal.identical.confidence_verdict, 'inconclusive_variance');

  // Exact analytical fractional Cliff's Delta (7/16 = 0.4375)
  assert.equal(cal.fractional_delta, 0.4375);
  assert.equal(cal.fractional_mag, 'medium');

  // Complete positive & negative dominance
  assert.equal(cal.pos_dom.cliffs_delta, 1.0);
  assert.equal(cal.pos_dom.effect_magnitude, 'large');
  assert.equal(cal.pos_dom.ratio_point_estimate, 3.0);
  assert.equal(cal.pos_dom.ci_95_low, 3.0);
  assert.equal(cal.pos_dom.ci_95_high, 3.0);
  assert.equal(cal.pos_dom.confidence_verdict, 'statistically_supported');

  assert.equal(cal.neg_dom.cliffs_delta, -1.0);
  assert.equal(cal.neg_dom.effect_magnitude, 'large');
  assert.equal(cal.neg_dom.ratio_point_estimate, 0.25);
  assert.ok(cal.neg_dom.ci_95_high < 1.0);
  assert.equal(cal.neg_dom.confidence_verdict, 'statistically_supported');

  // Exact Romano et al. (2006) bands
  assert.deepEqual(cal.bands, {
    neg: 'negligible',
    small_lo: 'small',
    small_hi: 'small',
    med_lo: 'medium',
    med_hi: 'medium',
    large_lo: 'large',
  });

  // Coverage of true ratio 2.0 and tighter CI at larger N
  assert.equal(cal.small_n.ratio_point_estimate, 2.0);
  assert.ok(cal.small_n.ci_95_low <= 2.0 && 2.0 <= cal.small_n.ci_95_high);
  assert.ok(cal.large_n.ci_95_low <= 2.0 && 2.0 <= cal.large_n.ci_95_high);
  const widthSmall = cal.small_n.ci_95_high - cal.small_n.ci_95_low;
  const widthLarge = cal.large_n.ci_95_high - cal.large_n.ci_95_low;
  assert.ok(widthLarge < widthSmall, `Expected N=40 CI width (${widthLarge}) < N=8 CI width (${widthSmall})`);
  assert.equal(cal.large_n.confidence_verdict, 'statistically_supported');

  // Bit-exact permutation invariance
  assert.deepEqual(cal.perm_a, cal.perm_b);
});

test('4. Tier 3 Value-Validation: 120-repo / 50k-commit synthetic benchmark — DuckDB >= 2x speedup (or < 3s wall time) and <= 1e-6 numerical parity vs json_fallback', () => {
  const pyBench = `
import json, pathlib, sys, tempfile, time
sys.path.insert(0, "engine")
import duckdb_store as ds

info = ds.detect_duckdb_backend("auto")
tel, vibes, dora = ds._build_synthetic_dataset(num_repos=120, commits_per_repo=420)
dataset = ds.normalize_dataset(tel, vibes_data=vibes, dora_data=dora)
n_commits = len(dataset["commits"])
n_repos = len(dataset["repos"])

t0 = time.perf_counter()
with ds.PaceMakerAnalyticsStore(backend="json") as sj:
    sj.ingest_dataset(dataset)
    json_results = {
        "summary": sj.query("summary", top_k=10)["result"],
        "hotspots": sj.query("hotspots", top_k=10)["result"],
        "window_delta": sj.query("window-delta", period="qoq")["result"],
        "vibes_split": sj.query("vibes-split", top_k=10)["result"],
    }
json_wall = time.perf_counter() - t0

duckdb_avail = (info.get("backend_family") == "duckdb")
if duckdb_avail:
    with tempfile.TemporaryDirectory(prefix="pm-bench-50k-") as td:
        db_file = str(pathlib.Path(td) / "bench50k.duckdb")
        t1 = time.perf_counter()
        with ds.PaceMakerAnalyticsStore(backend="duckdb", db_path=db_file) as sd:
            sd.ingest_dataset(dataset)
            ingest_wall = time.perf_counter() - t1
            tq = time.perf_counter()
            ddb_results = {
                "summary": sd.query("summary", top_k=10)["result"],
                "hotspots": sd.query("hotspots", top_k=10)["result"],
                "window_delta": sd.query("window-delta", period="qoq")["result"],
                "vibes_split": sd.query("vibes-split", top_k=10)["result"],
            }
            query_wall = time.perf_counter() - tq
            backend_used = sd.backend_used
        ddb_wall = time.perf_counter() - t1
else:
    ddb_results = None
    ingest_wall = None
    query_wall = None
    ddb_wall = None
    backend_used = "json_fallback"

print(json.dumps({
    "duckdb_available": duckdb_avail,
    "backend_used": backend_used,
    "n_repos": n_repos,
    "n_commits": n_commits,
    "json_wall_s": round(json_wall, 4),
    "ddb_ingest_s": round(ingest_wall, 4) if ingest_wall is not None else None,
    "ddb_query_s": round(query_wall, 4) if query_wall is not None else None,
    "ddb_total_s": round(ddb_wall, 4) if ddb_wall is not None else None,
    "json_results": json_results,
    "ddb_results": ddb_results,
}))
`;
  const res = runCmd('python3', ['-c', pyBench], { cwd: ROOT });
  assert.equal(res.status, 0, `50k benchmark failed: ${res.stderr}`);
  const bench = JSON.parse(res.stdout);

  assert.equal(bench.n_repos, 120);
  assert.ok(bench.n_commits >= 50000, `Expected >= 50,000 commits, got ${bench.n_commits}`);

  if (bench.duckdb_available) {
    assert.ok(
      bench.backend_used === 'duckdb_python' || bench.backend_used === 'duckdb_cli',
      `Expected live DuckDB backend, got ${bench.backend_used}`
    );
    const speedup = bench.json_wall_s / Math.max(1e-6, bench.ddb_total_s);
    assert.ok(
      speedup >= 2.0 || bench.ddb_total_s < 3.0,
      `Expected DuckDB >= 2x speedup or < 3.0s wall time on 120-repo/50k-commit benchmark; got total=${bench.ddb_total_s}s (ingest=${bench.ddb_ingest_s}s, queries=${bench.ddb_query_s}s, json=${bench.json_wall_s}s)`
    );
    assertNumericParity(bench.ddb_results, bench.json_results, 1e-6, 'duckdb_vs_json_50k');
  } else {
    assert.ok(bench.json_wall_s < 3.0, `Fallback benchmark exceeded 3.0s: ${bench.json_wall_s}s`);
  }
});

test('5. Tier 3 Value-Validation: Vanity-spike honesty (commit-splitting & LOC inflation) + 0 strict-privacy PII/author-handle leaks', () => {
  const tmpDir = makeTempDir('pacemaker-vanity-pii-');
  try {
    // --- 5a. Commit-splitting vanity spike (6x commits/day, flat LOC/day, median diff collapsed 120 -> 20) ---
    const pySplit = `
import datetime, json, sys
sys.path.insert(0, "engine")
import compute_metrics as cm

daily = []
events = []
# Pre: 10 days, 2 commits/day, 120 prog_ins each (240 LOC/day)
for idx in range(10):
    d = (datetime.date(2026, 1, 1) + datetime.timedelta(days=idx * 2)).isoformat()
    daily.append({"date": d, "commits": 2, "programming_code_insertions": 240, "active_repos_count": 1})
    for j in range(2):
        events.append({
            "date": d, "month": d[:7], "week": f"2026-W{1 + idx}", "repo": "app",
            "is_owned": True, "is_merge": False, "has_ai": False, "orch": [],
            "prog_ins": 100, "prog_del": 20, "files_touched": 2, "distinct_dirs": 1,
            "is_vertical_slice": True, "touches_test": True, "touches_doc": False, "is_revert": False,
        })
# Post: 10 days, 12 commits/day, 20 prog_ins each (same 240 LOC/day -> pure commit-splitting!)
for idx in range(10):
    d = (datetime.date(2026, 3, 1) + datetime.timedelta(days=idx)).isoformat()
    daily.append({"date": d, "commits": 12, "programming_code_insertions": 240, "active_repos_count": 1})
    for j in range(12):
        events.append({
            "date": d, "month": d[:7], "week": f"2026-W{10 + idx}", "repo": "app",
            "is_owned": True, "is_merge": False, "has_ai": True, "orch": ["crew"],
            "prog_ins": 18, "prog_del": 2, "files_touched": 1, "distinct_dirs": 1,
            "is_vertical_slice": True, "touches_test": True, "touches_doc": False, "is_revert": False,
        })

tel = {
    "schema_version": "3.0.0",
    "snapshot_cutoff_utc": "2026-03-15T00:00:00Z",
    "privacy_policy": {"mode": "strict", "private_repos_redacted": 0},
    "workspace_inventory": {"discovered_git_checkouts": 1, "canonical_repos_total": 1},
    "layers": {
        "raw_all_repos": {"discovered_checkouts": 1, "commits": len(events)},
        "deduped_all_commits": {"canonical_repos": 1, "commits": len(events)},
        "solo_and_agent_deduped": {
            "commits": len(events), "solo_human_commits": len(events), "agent_authored_commits": 0,
            "co_authored_by_ai_commits": 120, "co_authored_by_ai_pct": 85.7,
            "active_days": 20, "calendar_days": 70, "active_day_density_pct": 28.6,
            "date_start": "2026-01-01", "date_end": "2026-03-10", "active_repos_count": 1,
            "programming_code_insertions": 4160, "programming_code_deletions": 640,
            "code_insertions": 4160, "code_deletions": 640,
        },
        "solo_ownership_split": {
            "solo_in_owned_repos": {"commits": len(events)},
            "solo_in_upstream_oss_forks": {"commits": 0},
            "owned_live_codebase_snapshot": {"programming_code_lines": 3500, "code_lines": 3500, "by_language": [{"language": "Python", "files": 10, "code_lines": 3500, "is_programming": True}]},
        },
    },
    "chronotype": {"by_hour": [{"hour": h, "commits": 10 if h == 14 else 0} for h in range(24)], "by_weekday": [{"weekday": w, "commits": 20} for w in ("Mon","Tue","Wed","Thu","Fri","Sat","Sun")]},
    "monthly_series": [
        {"month": "2026-01", "solo_commits": 20, "active_days": 10, "commits_per_active_day": 2.0, "active_repos_count": 1},
        {"month": "2026-03", "solo_commits": 120, "active_days": 10, "commits_per_active_day": 12.0, "active_repos_count": 1},
    ],
    "daily_series": daily,
    "repos": [{"display_name": "app", "commits": len(events), "is_owned_repo": True}],
    "commit_events": events,
    "verification": {"telemetry_sha256": "a" * 64},
}
manifest = {"repos": [], "verification": {"manifest_sha256": "b" * 64}}
corp = cm.compute_metrics_story(tel, manifest, style="corporate")
social = cm.compute_metrics_story(tel, manifest, style="social")
print(json.dumps({
    "radar": corp["quality_radar"],
    "corp_roi": corp["corporate_kpi"]["tool_roi_summary"],
    "corp_register": corp["corporate_kpi"]["risk_and_debt_register"],
    "social_headline": social["social_story"]["headline"],
    "social_slide1": social["social_story"]["cards"][0],
}))
`;
    const rSplit = runCmd('python3', ['-c', pySplit], { cwd: ROOT });
    assert.equal(rSplit.status, 0, `Commit-splitting test failed: ${rSplit.stderr}`);
    const split = JSON.parse(rSplit.stdout);
    assert.equal(split.radar.signals.harness_roi_verdict.commit_splitting_suspected, true);
    assert.equal(split.radar.signals.harness_roi_verdict.status, 'speed_at_quality_cost');
    assert.equal(split.radar.overall_status, 'ALERT');
    assert.equal(split.corp_roi.verdict, 'speed_at_quality_cost');
    assert.equal(split.corp_roi.quality_preserved, false);
    assert.ok(
      split.corp_register.some((r) => /Commit-Splitting|Vanity/i.test(r.category)),
      'Corporate Risk Register must flag commit-splitting vanity spike'
    );
    assert.ok(!/Worth Celebrating|Breakthrough/i.test(split.social_headline), 'Social headline must not praise vanity commit-splitting');
    assert.ok(!/Worth Celebrating|Breakthrough/i.test(split.social_slide1.title), 'Slide 1 title must not praise vanity commit-splitting');

    // --- 5b. LOC inflation (lockfile + minified dump + mega 600-LOC untested commits) + 5c. Strict-privacy PII/author-handle 0-leak ---
    const wsDir = path.join(tmpDir, 'ws-strict');
    const secretRepoName = 'UltraSecretAcquisitionRepo';
    const repoDir = path.join(wsDir, secretRepoName);
    initRepo(repoDir);

    const secretAuthorName = 'Evelyn ConfidentialAuthor';
    const secretAuthorHandle = '@evelyn_priv_handle_99';
    const secretAuthorEmail = ['evelyn', 'priv99'].join('.') + '@' + ['secretcorp', 'internal'].join('.');
    const fakeToken = ['ghp', 'SecretTokenValue1234567890'].join('_');

    // Lockfile + minified bundle + huge 600-LOC mega-commits with zero tests
    const lockJson = JSON.stringify({ lockfileVersion: 3, packages: Object.fromEntries(Array.from({ length: 400 }, (_, i) => [`pkg-${i}`, { version: '1.0.0' }])) }, null, 2);
    const minJs = 'var a=1;' + 'function f(){return 1;}'.repeat(300) + '\n';

    for (let i = 0; i < 4; i += 1) {
      const megaBody = Array.from({ length: 620 }, (_, k) => `x_${i}_${k} = ${k}`).join('\n') + '\n';
      commitFiles(
        repoDir,
        {
          [`src/bloated_${i}.py`]: megaBody,
          ...(i === 0 ? { 'package-lock.json': lockJson, 'dist/bundle.min.js': minJs } : {}),
        },
        `feat: mega dump ${i} by ${secretAuthorHandle} token=${fakeToken}`,
        `2026-06-0${1 + i}T12:00:00Z`,
        secretAuthorName,
        secretAuthorEmail
      );
    }

    const strictDataDir = path.join(tmpDir, 'strict-data');
    const strictSiteDir = path.join(tmpDir, 'strict-site');
    const strictCacheDir = path.join(tmpDir, 'strict-cache');
    fs.mkdirSync(strictDataDir, { recursive: true });
    fs.mkdirSync(strictCacheDir, { recursive: true });

    const rAv = runCmd('python3', [
      path.join(ENGINE_DIR, 'analyze_velocity.py'),
      '--root', wsDir,
      '--all-authors',
      '--privacy', 'strict',
      '--out', strictDataDir,
      '--summary-json',
    ]);
    assert.equal(rAv.status, 0, `strict analyze_velocity failed: ${rAv.stderr}`);

    const rawTel = JSON.parse(fs.readFileSync(path.join(strictDataDir, 'raw_telemetry.json'), 'utf8'));
    // Lockfile & minified bundle must be excluded from strict programming LOC
    const strictIns = rawTel.layers.solo_and_agent_deduped.programming_code_insertions;
    assert.ok(strictIns >= 2400 && strictIns < 2700, `Expected strict LOC ~2480 (lockfile/min excluded), got ${strictIns}`);

    const strictStoryOut = path.join(strictDataDir, 'metrics_story.json');
    const strictMethodOut = path.join(strictDataDir, 'methodology.md');
    const strictCopyOut = path.join(strictDataDir, 'linkedin_post_draft.md');
    const strictCsvOut = path.join(strictDataDir, 'kpi_summary.csv');
    const strictBfOut = path.join(strictDataDir, 'bus_factor.json');

    assert.equal(
      runCmd('python3', [
        path.join(ENGINE_DIR, 'bus_factor.py'),
        '--root', wsDir,
        '--telemetry', path.join(strictDataDir, 'raw_telemetry.json'),
        '--manifest', path.join(strictDataDir, 'repo_manifest.json'),
        '--all-authors',
        '--privacy', 'strict',
        '--out', strictBfOut,
      ]).status,
      0
    );

    const rCm = runCmd('python3', [
      path.join(ENGINE_DIR, 'compute_metrics.py'),
      '--telemetry', path.join(strictDataDir, 'raw_telemetry.json'),
      '--manifest', path.join(strictDataDir, 'repo_manifest.json'),
      '--bus-factor', strictBfOut,
      '--style', 'social',
      '--out', strictStoryOut,
      '--methodology', strictMethodOut,
      '--social-copy-out', strictCopyOut,
      '--csv-out', strictCsvOut,
    ]);
    assert.equal(rCm.status, 0, `strict compute_metrics failed: ${rCm.stderr}`);

    const strictStory = JSON.parse(fs.readFileSync(strictStoryOut, 'utf8'));
    // LOC-inflation mega-commits must trigger diff bloat alert, NEVER positive_both
    assert.equal(strictStory.quality_radar.signals.diff_bloat_signal.status, 'alert');
    assert.notEqual(strictStory.quality_radar.signals.harness_roi_verdict.status, 'positive_both');
    assert.equal(strictStory.quality_radar.overall_status, 'ALERT');

    assert.equal(
      runCmd(process.execPath, [
        path.join(ENGINE_DIR, 'build_report.mjs'),
        '--metrics', strictStoryOut,
        '--out', strictSiteDir,
        '--style', 'social',
      ]).status,
      0
    );

    // Assert 0 strict-privacy PII, author-name, author-handle, email, home-path, or token leaks across EVERY artifact!
    const forbiddenNeedles = [
      secretRepoName,
      secretAuthorName,
      secretAuthorHandle,
      secretAuthorEmail,
      fakeToken,
      os.homedir(),
    ];
    const artifactPaths = [
      path.join(strictDataDir, 'raw_telemetry.json'),
      strictBfOut,
      strictStoryOut,
      strictMethodOut,
      strictCopyOut,
      strictCsvOut,
      path.join(strictSiteDir, 'index.html'),
      path.join(strictSiteDir, 'cards.html'),
      path.join(strictSiteDir, 'wrapped.html'),
    ];
    for (const artPath of artifactPaths) {
      const text = fs.readFileSync(artPath, 'utf8');
      for (const needle of forbiddenNeedles) {
        assert.ok(
          !text.includes(needle),
          `Strict-privacy PII/secret leak detected in ${path.basename(artPath)}: found forbidden string "${needle}"`
        );
      }
    }
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
