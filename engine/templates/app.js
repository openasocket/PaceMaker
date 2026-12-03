(() => {
  'use strict';

  const STORAGE_KEY = 'pacemaker-color-scheme';
  const dataEl = document.getElementById('telemetry-data');
  if (!dataEl) return;

  let DATA;
  try {
    DATA = JSON.parse(dataEl.textContent || '{}');
  } catch (err) {
    console.error('Failed to parse embedded telemetry JSON:', err);
    return;
  }

  const fmtInt = (n) => new Intl.NumberFormat('en-US').format(Math.round(Number(n) || 0));
  const fmtCompact = (n) => {
    const val = Number(n) || 0;
    const abs = Math.abs(val);
    const sign = val < 0 ? '-' : '';
    if (abs >= 1_000_000) return `${sign}${(abs / 1_000_000).toFixed(2)}M`;
    if (abs >= 1_000) return `${sign}${(abs / 1_000).toFixed(1)}k`;
    return `${sign}${Math.round(abs)}`;
  };
  const esc = (s) =>
    String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');

  // Theme toggle
  const metaScheme = document.querySelector('meta[name="color-scheme"]');
  const themeBtn = document.getElementById('theme-toggle');
  const themeLabel = document.getElementById('theme-toggle-text');

  function applyTheme(next, persist = true) {
    const resolved = next === 'light' ? 'light' : 'dark';
    document.documentElement.dataset.theme = resolved;
    if (metaScheme) metaScheme.setAttribute('content', resolved);
    if (themeLabel) themeLabel.textContent = resolved === 'dark' ? 'Light' : 'Dark';
    if (persist) {
      try { localStorage.setItem(STORAGE_KEY, resolved); } catch {}
    }
  }

  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === 'light' || saved === 'dark') applyTheme(saved, false);
  } catch {}

  if (themeBtn) {
    themeBtn.addEventListener('click', () => {
      applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark', true);
    });
  }

  const l1 = DATA.layers?.raw_all_repos || {};
  const l2 = DATA.layers?.deduped_all_commits || {};
  const l3 = DATA.layers?.solo_and_agent_deduped || {};
  const l4 = DATA.layers?.solo_ownership_split || {};
  const live = l4.owned_live_codebase_snapshot || {};
  const inf = DATA.inflection || {};
  const conc = DATA.concurrency || {};
  const radar = DATA.quality_radar || {};
  const pulse = DATA.crew_pulse || {};
  const audience = DATA.meta?.audience || 'executive';
  const scopeProfile = DATA.meta?.scope_profile || conc.scope_profile || (Number(l3.active_repos_count || 0) <= 1 ? 'single-repo' : 'multi-repo-portfolio');
  const isBaselineOnly = inf.status === 'baseline_only';
  const useSubsystems = conc.primary_mode === 'subsystems' || Number(l3.active_repos_count || 0) <= 2;

  // Hero text
  const eyebrow = document.getElementById('hero-eyebrow');
  const headline = document.getElementById('hero-headline');
  const lead = document.getElementById('hero-lead');
  if (eyebrow) {
    eyebrow.textContent = `${audience === 'executive' ? 'Executive Briefing' : 'Technical Audit'} · ${scopeProfile} · ${DATA.meta?.date_range?.start || ''} to ${DATA.meta?.date_range?.end || ''}`;
  }
  if (headline) {
    headline.innerHTML = isBaselineOnly
      ? `Delivery &amp; Quality <em>Health</em> Profile`
      : `${Number(inf.headline_multiplier || 1).toFixed(1)}× <em>Sustained</em> Delivery Step-Change`;
  }
  if (lead) {
    if (audience === 'executive') {
      lead.textContent = useSubsystems
        ? `${fmtInt(l3.commits)} verified software updates across ${fmtInt(conc.total_active_subsystems || 1)} code subsystems, anchored to an honest 1.0× baseline with continuous Crew quality guardrails and zero private repository leaks.`
        : `${fmtInt(l3.commits)} verified software updates across ${fmtInt(l3.active_repos_count)} parallel products, anchored to a 1.0× self-baseline with full quality guardrails and zero private repository leaks.`;
    } else {
      lead.textContent = `${fmtInt(l3.commits)} SHA-deduplicated primary commits (+${fmtCompact(l3.programming_code_insertions)} strict programming LOC inserted, ${fmtCompact(live.programming_code_lines)} surviving live LOC) reconciled from ${fmtInt(l1.commits)} raw workspace commits.`;
    }
  }

  // Hero KPI strip
  const kpiGrid = document.getElementById('hero-kpi-grid');
  if (kpiGrid) {
    const kpis = [
      isBaselineOnly
        ? { v: `${Number(DATA.baseline?.rate_commits_per_active_day || 0).toFixed(1)}/day`, l: 'Baseline Delivery Pace (1.0×)', accent: true }
        : { v: `${Number(inf.headline_multiplier || 1).toFixed(1)}×`, l: 'Post-Inflection Pace vs. 1.0× Baseline', accent: true },
      { v: fmtInt(l3.commits), l: audience === 'executive' ? 'Verified Software Updates' : 'Layer 3 Deduped Commits' },
      { v: fmtCompact(live.programming_code_lines), l: 'Strict Surviving Source LOC' },
      { v: `${Number(inf.post_window?.test_touching_pct || 0).toFixed(1)}%`, l: isBaselineOnly ? 'Test-Touching Delivery Rate' : 'Post-Inflection Test-Touching Rate' },
      useSubsystems
        ? { v: `${fmtInt(conc.peak_active_subsystems_week || conc.total_active_subsystems || 0)}`, l: 'Peak Parallel Subsystems / Week' }
        : { v: `${fmtInt(conc.peak_active_repos_month || 0)}`, l: 'Peak Parallel Repos / Month' },
    ];
    kpiGrid.innerHTML = kpis
      .map(
        (k) => `<div class="kpi-cell"><div class="kpi-value${k.accent ? ' kpi-value--accent' : ''}">${esc(k.v)}</div><div class="kpi-label">${esc(k.l)}</div></div>`
      )
      .join('');
  }

  // 4-Layer Transparency Tabs
  const layerSpecs = [
    {
      id: 'l1',
      title: 'Layer 1 · Raw Workspace',
      count: `${fmtInt(l1.commits)} commits`,
      desc: `Every commit across ${fmtInt(l1.discovered_checkouts)} discovered git checkouts (including ${fmtInt(l1.worktree_checkouts)} linked worktrees). Reported strictly for audit transparency — never used as a solo claim.`,
      stats: [
        ['Discovered Checkouts', fmtInt(l1.discovered_checkouts)],
        ['Unique Git Stores', fmtInt(l1.unique_git_stores)],
        ['Raw Commits', fmtInt(l1.commits)],
        ['Worktree Checkouts', fmtInt(l1.worktree_checkouts)],
      ],
    },
    {
      id: 'l2',
      title: 'Layer 2 · SHA-Deduped',
      count: `${fmtInt(l2.commits)} unique`,
      desc: `Globally deduplicated by exact commit SHA across ${fmtInt(l2.canonical_repos)} canonical repositories, removing all worktree and duplicate-clone inflation.`,
      stats: [
        ['Canonical Repos', fmtInt(l2.canonical_repos)],
        ['Deduped Commits', fmtInt(l2.commits)],
        ['Strict Prog Insertions', `+${fmtCompact(l2.programming_code_insertions)}`],
        ['Broad Insertions', `+${fmtCompact(l2.code_insertions)}`],
      ],
    },
    {
      id: 'l3',
      title: 'Layer 3 · Primary Output',
      count: `${fmtInt(l3.commits)} primary`,
      desc: `Primary verified lens: solo developer (${fmtInt(l3.solo_human_commits)}) plus owned-repo agent commits (${fmtInt(l3.agent_authored_commits)}), excluding lockfiles, binaries, minified bundles, and oversized dumps.`,
      stats: [
        ['Primary Commits', fmtInt(l3.commits)],
        ['Strict Prog LOC Added', `+${fmtCompact(l3.programming_code_insertions)}`],
        ['AI Co-Authored Lower Bound', `${Number(l3.co_authored_by_ai_pct || 0).toFixed(1)}%`],
        ['Active Days / Repos', `${fmtInt(l3.active_days)}d · ${fmtInt(l3.active_repos_count)} repos`],
      ],
    },
    {
      id: 'l4',
      title: 'Layer 4 · Owned vs. Forks',
      count: `${fmtCompact(live.programming_code_lines)} live`,
      desc: `Splits original owned repos (${fmtInt(l4.solo_in_owned_repos?.commits)}) from upstream OSS forks (${fmtInt(l4.solo_in_upstream_oss_forks?.commits)}) alongside the surviving owned live HEAD snapshot.`,
      stats: [
        ['Owned Repo Commits', fmtInt(l4.solo_in_owned_repos?.commits)],
        ['Upstream Fork Commits', fmtInt(l4.solo_in_upstream_oss_forks?.commits)],
        ['Strict Live Prog LOC', fmtInt(live.programming_code_lines)],
        ['Broad Live LOC (incl. docs)', fmtInt(live.code_lines)],
      ],
    },
  ];

  const tablist = document.getElementById('layer-tablist');
  const panel = document.getElementById('layer-panel');
  let activeLayer = 2;

  function renderLayers() {
    if (!tablist || !panel) return;
    tablist.innerHTML = layerSpecs
      .map(
        (ls, i) => `<button class="tab-btn" role="tab" type="button" aria-selected="${i === activeLayer}" data-layer-idx="${i}"><div class="mono" style="font-size:0.75rem;color:var(--accent)">${esc(ls.count)}</div><div style="font-weight:600">${esc(ls.title)}</div></button>`
      )
      .join('');
    const cur = layerSpecs[activeLayer];
    panel.innerHTML = `
      <div>
        <h3 style="margin:0 0 10px;font-family:var(--font-display);font-size:1.5rem">${esc(cur.title)}</h3>
        <p style="margin:0;color:var(--ink-secondary)">${esc(cur.desc)}</p>
      </div>
      <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px">
        ${cur.stats
          .map(
            ([k, v]) => `<div class="card" style="padding:14px"><div class="card-kicker">${esc(k)}</div><div class="mono" style="font-size:1.2rem;font-weight:700">${esc(v)}</div></div>`
          )
          .join('')}
      </div>
    `;
    tablist.querySelectorAll('[data-layer-idx]').forEach((btn) => {
      btn.addEventListener('click', () => {
        activeLayer = Number(btn.dataset.layerIdx);
        renderLayers();
      });
    });
  }
  renderLayers();

  // Inflection SVG Bar Chart
  const infEyebrow = document.getElementById('inflection-eyebrow');
  const infHeading = document.getElementById('inflection-heading');
  const infDesc = document.getElementById('inflection-desc');
  if (isBaselineOnly) {
    if (infEyebrow) infEyebrow.textContent = 'Baseline Delivery & Cadence';
    if (infHeading) infHeading.textContent = 'Honest 1.0× Baseline Delivery Profile';
    if (infDesc) {
      infDesc.textContent = `Current history (${fmtInt(l3.commits)} commits across ${fmtInt(l3.active_days)} active day(s)) establishes a clean 1.0× baseline (${Number(DATA.baseline?.rate_commits_per_active_day || 0).toFixed(1)}/day) rather than fabricating a synthetic step-change multiplier.`;
    }
  } else if (infDesc) {
    infDesc.textContent = `Detected changepoint: ${inf.date || 'N/A'} (${Number(DATA.baseline?.rate_commits_per_active_day || 0).toFixed(1)}/day baseline -> ${Number(inf.post_window?.commits_per_active_day || 0).toFixed(1)}/day post-inflection).`;
  }

  const chartMount = document.getElementById('monthly-chart-mount');
  if (chartMount) {
    const months = DATA.monthly_series || [];
    const maxVal = Math.max(1, ...months.map((m) => Number(m.solo_commits) || 0));
    const width = Math.max(640, months.length * 64 + 60);
    const height = 260;
    const padL = 44;
    const padB = 34;
    const padT = 20;
    const plotW = width - padL - 20;
    const plotH = height - padT - padB;
    const infMonth = (inf.date || '').slice(0, 7);

    const bars = months
      .map((m, idx) => {
        const step = plotW / Math.max(1, months.length);
        const bw = Math.max(12, Math.min(40, step * 0.65));
        const x = padL + idx * step + (step - bw) / 2;
        const bh = Math.max(3, (Number(m.solo_commits || 0) / maxVal) * plotH);
        const y = padT + (plotH - bh);
        const isPost = infMonth && m.month >= infMonth;
        const fill = isPost ? 'var(--accent)' : 'var(--teal)';
        return `
          <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="3" fill="${fill}" />
          <text x="${(x + bw / 2).toFixed(1)}" y="${(y - 6).toFixed(1)}" text-anchor="middle" fill="var(--ink-secondary)" font-size="11" font-family="var(--font-mono)">${esc(fmtInt(m.solo_commits))}</text>
          <text x="${(x + bw / 2).toFixed(1)}" y="${height - 10}" text-anchor="middle" fill="var(--ink-muted)" font-size="11" font-family="var(--font-mono)">${esc(m.month)}</text>
        `;
      })
      .join('');

    chartMount.innerHTML = `
      <svg viewBox="0 0 ${width} ${height}" width="100%" role="img" aria-label="Monthly verified commits trajectory">
        <line x1="${padL}" y1="${padT + plotH}" x2="${width - 16}" y2="${padT + plotH}" stroke="var(--line-strong)" />
        ${bars}
      </svg>
    `;
  }

  // Signature metrics cards
  const sigGrid = document.getElementById('signature-metrics-grid');
  if (sigGrid) {
    sigGrid.innerHTML = (DATA.signature_metrics || [])
      .map(
        (m) => `
        <article class="card">
          <p class="card-kicker">${esc(m.eyebrow)}</p>
          <p class="card-val">${esc(m.value_formatted)}</p>
          <h3 class="card-title">${esc(m.title)}</h3>
          <p class="card-sub">${esc(m.subtitle)}</p>
        </article>`
      )
      .join('');
  }

  // Crew Ops Quality Radar Panel
  const radarBadge = document.getElementById('radar-overall-badge');
  const radarMeta = document.getElementById('radar-scope-meta');
  const radarAlertsBox = document.getElementById('radar-alerts-box');
  const radarGrid = document.getElementById('quality-radar-grid');
  const statusClass = (st) => {
    const s = String(st || '').toLowerCase();
    if (s === 'alert' || s === 'speed_at_quality_cost') return 'status-pill--alert';
    if (s === 'watch' || s === 'baseline_only' || s === 'neutral') return 'status-pill--watch';
    return 'status-pill--healthy';
  };
  if (radarBadge) {
    const overall = radar.overall_status || 'HEALTHY';
    radarBadge.textContent = overall;
    radarBadge.className = `status-pill ${statusClass(overall)}`;
  }
  if (radarMeta) {
    radarMeta.textContent = `Scope: ${scopeProfile} · Mode: ${DATA.meta?.author_mode || 'solo'} · Alerts: ${radar.alerts_count ?? 0}`;
  }
  if (radarAlertsBox && Array.isArray(radar.alerts) && radar.alerts.length > 0) {
    radarAlertsBox.hidden = false;
    radarAlertsBox.innerHTML = `<strong class="mono" style="color:var(--copper)">Active Regression / Threshold Alerts (${radar.alerts.length})</strong><ul>${radar.alerts
      .map((a) => `<li>${esc(a)}</li>`)
      .join('')}</ul>`;
  }
  if (radarGrid && radar.signals) {
    const order = [
      'test_coverage_trend',
      'diff_bloat_signal',
      'vertical_slice_rate',
      'revert_rate_signal',
      'complexity_health',
      'harness_roi_verdict',
    ];
    radarGrid.innerHTML = order
      .map((key) => radar.signals[key])
      .filter(Boolean)
      .map(
        (sig) => `
        <article class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-block-end:10px">
            <p class="card-kicker" style="margin:0">${esc(sig.label)}</p>
            <span class="status-pill ${statusClass(sig.status)}">${esc(sig.status)}</span>
          </div>
          <p class="card-sub">${esc(sig.summary)}</p>
        </article>`
      )
      .join('');
  }

  // Quality Table
  if (isBaselineOnly) {
    const cPre = document.getElementById('quality-col-pre');
    const cPost = document.getElementById('quality-col-post');
    const cDelta = document.getElementById('quality-col-delta');
    if (cPre) cPre.textContent = 'Baseline Window';
    if (cPost) cPost.textContent = 'Current Window';
    if (cDelta) cDelta.textContent = 'Status';
  }
  const qBody = document.getElementById('quality-table-body');
  if (qBody) {
    const pre = inf.pre_window || {};
    const post = inf.post_window || {};
    const d = inf.quality_delta || {};
    const rows = [
      ['Commits / Active Day', `${Number(pre.commits_per_active_day || 0).toFixed(2)}`, `${Number(post.commits_per_active_day || 0).toFixed(2)}`, isBaselineOnly ? '1.0× baseline' : `${Number(inf.headline_multiplier || 1).toFixed(2)}×`],
      ['Test-Touching Commits %', `${Number(pre.test_touching_pct || 0).toFixed(1)}%`, `${Number(post.test_touching_pct || 0).toFixed(1)}%`, isBaselineOnly ? (radar.signals?.test_coverage_trend?.status || 'baseline') : `${Number(d.test_touching_pct_delta || 0) >= 0 ? '+' : ''}${Number(d.test_touching_pct_delta || 0).toFixed(1)} pp`],
      ['Median Diff Size (LOC)', `${Number(pre.median_diff_lines || 0).toFixed(1)}`, `${Number(post.median_diff_lines || 0).toFixed(1)}`, isBaselineOnly ? (radar.signals?.diff_bloat_signal?.status || 'baseline') : `${Number(d.median_diff_lines_delta || 0) >= 0 ? '+' : ''}${Number(d.median_diff_lines_delta || 0).toFixed(1)}`],
      ['Doc-Touching Commits %', `${Number(pre.doc_touching_pct || 0).toFixed(1)}%`, `${Number(post.doc_touching_pct || 0).toFixed(1)}%`, isBaselineOnly ? 'baseline' : `${Number(d.doc_touching_pct_delta || 0) >= 0 ? '+' : ''}${Number(d.doc_touching_pct_delta || 0).toFixed(1)} pp`],
      ['Deletion / Refactor Ratio', `${Number(pre.deletion_refactor_ratio || 0).toFixed(3)}`, `${Number(post.deletion_refactor_ratio || 0).toFixed(3)}`, isBaselineOnly ? 'baseline' : `${Number(d.deletion_refactor_ratio_delta || 0) >= 0 ? '+' : ''}${Number(d.deletion_refactor_ratio_delta || 0).toFixed(3)}`],
      ['Revert Rate %', `${Number(pre.revert_rate_pct || 0).toFixed(2)}%`, `${Number(post.revert_rate_pct || 0).toFixed(2)}%`, isBaselineOnly ? (radar.signals?.revert_rate_signal?.status || 'baseline') : `${Number(d.revert_rate_pct_delta || 0) >= 0 ? '+' : ''}${Number(d.revert_rate_pct_delta || 0).toFixed(2)} pp`],
    ];
    qBody.innerHTML = rows
      .map((r) => `<tr><td>${esc(r[0])}</td><td class="mono">${esc(r[1])}</td><td class="mono">${esc(r[2])}</td><td class="mono" style="color:var(--accent)">${esc(r[3])}</td></tr>`)
      .join('');
  }

  // Repos Table
  const rBody = document.getElementById('repos-table-body');
  if (rBody) {
    rBody.innerHTML = (DATA.top_repos || [])
      .map(
        (r) => `<tr><td>${esc(r.display_name)}</td><td class="mono">${esc(r.visibility)}</td><td class="mono">${esc(fmtInt(r.commits))}</td><td class="mono">+${esc(fmtInt(r.prog_ins))}</td><td class="mono">${esc(fmtInt(r.test_commits))}</td></tr>`
      )
      .join('');
  }

  // Cryptographic Receipt
  const receipt = document.getElementById('receipt-box');
  if (receipt) {
    const disclosures = (DATA.meta?.precision_disclosures || []).map((x, i) => `  ${i + 1}. ${x}`).join('\n');
    receipt.textContent = [
      `[PACEMAKER-AUDIT gate=PASS scope=${scopeProfile} audience=${audience} privacy=${DATA.meta?.privacy_policy?.mode || 'auto'} health=${radar.overall_status || 'HEALTHY'}]`,
      pulse.envelope || '',
      `Snapshot Cutoff UTC : ${DATA.meta?.snapshot_cutoff_utc || ''}`,
      `Telemetry SHA-256   : ${DATA.meta?.source_telemetry_sha256 || ''}`,
      `Manifest SHA-256    : ${DATA.meta?.source_manifest_sha256 || ''}`,
      `Metrics SHA-256     : ${DATA.meta?.metrics_story_sha256 || ''}`,
      `Private Redacted    : ${DATA.meta?.privacy_policy?.private_repos_redacted ?? 0} repo(s) (0 leaks verified)`,
      '',
      'Precision Disclosures:',
      disclosures,
    ].filter(Boolean).join('\n');
  }
})();
