(() => {
  'use strict';

  const dataEl = document.getElementById('telemetry-data');
  if (!dataEl) return;

  let DATA;
  try {
    DATA = JSON.parse(dataEl.textContent || '{}');
  } catch (err) {
    console.error('Failed to parse embedded telemetry JSON:', err);
    return;
  }

  const style = DATA.meta?.style || document.documentElement.dataset.style || 'social';
  const palette = DATA.meta?.theme || document.documentElement.dataset.palette || 'obsidian-brass';
  const STORAGE_KEY = `pacemaker-color-scheme-${style}-${palette}`;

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

  const statusClass = (st) => {
    const s = String(st || '').toLowerCase();
    if (s === 'alert' || s === 'speed_at_quality_cost' || s === 'burnout_risk' || s === 'high') return 'status-pill--alert';
    if (s === 'watch' || s === 'baseline_only' || s === 'neutral' || s === 'elevated' || s === 'medium') return 'status-pill--watch';
    return 'status-pill--healthy';
  };

  const severityClass = (sev) => {
    const s = String(sev || '').toLowerCase();
    if (s === 'high') return 'severity-pill--high';
    if (s === 'medium') return 'severity-pill--medium';
    return 'severity-pill--low';
  };

  // Theme toggle (scoped per style+palette so corporate stays light-first by default)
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

  applyTheme(document.documentElement.dataset.theme === 'light' ? 'light' : 'dark', false);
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
  const pc = DATA.period_comparison || {};
  const corp = DATA.corporate_kpi || {};
  const personal = DATA.personal_retro || {};
  const social = DATA.social_story || {};
  const dora = DATA.dora_metrics && typeof DATA.dora_metrics === 'object' ? DATA.dora_metrics : null;
  const vibes = DATA.vibes_correlation && typeof DATA.vibes_correlation === 'object' ? DATA.vibes_correlation : null;
  const busFactor = DATA.bus_factor_and_hotspots && typeof DATA.bus_factor_and_hotspots === 'object' ? DATA.bus_factor_and_hotspots : null;

  const audience = DATA.meta?.audience || 'executive';
  const windowLabel = DATA.meta?.window_label || 'All-Time';
  const publicShareSafe = DATA.meta?.public_share_safe !== false;
  const scopeProfile = DATA.meta?.scope_profile || conc.scope_profile || (Number(l3.active_repos_count || 0) <= 1 ? 'single-repo' : 'multi-repo-portfolio');
  const isBaselineOnly = inf.status === 'baseline_only';
  const useSubsystems = conc.primary_mode === 'subsystems' || Number(l3.active_repos_count || 0) <= 2;

  const navStyleChip = document.getElementById('nav-style-chip');
  if (navStyleChip) {
    const styleNames = { social: 'Social Showcase', corporate: 'Corporate QBR', personal: 'Personal Craft' };
    navStyleChip.textContent = styleNames[style] || style;
  }

  // Local-only privacy banner (Personal style when !public_share_safe)
  const localBanner = document.getElementById('local-only-banner');
  const localBannerText = document.getElementById('local-only-text');
  if (localBanner && !publicShareSafe && (personal.local_only_banner || style === 'personal')) {
    localBanner.hidden = false;
    if (localBannerText) {
      localBannerText.textContent = personal.local_only_banner || 'Personal Local Copy — Switch to --style social Before Sharing';
    }
  }

  // Hero text & CTAs tailored per style
  const eyebrow = document.getElementById('hero-eyebrow');
  const headline = document.getElementById('hero-headline');
  const lead = document.getElementById('hero-lead');
  const primaryCta = document.getElementById('hero-primary-cta');
  const secondaryCta = document.getElementById('hero-secondary-cta');
  const dateRangeText = `${DATA.meta?.date_range?.start || ''} to ${DATA.meta?.date_range?.end || ''}`;

  if (style === 'corporate') {
    if (eyebrow) {
      eyebrow.textContent = `Corporate QBR · ${windowLabel} · ${scopeProfile} · ${dateRangeText}`;
    }
    if (headline) {
      const rag = corp.overall_status || radar.overall_status || 'HEALTHY';
      headline.innerHTML = `${esc(windowLabel)} Engineering <em>QBR</em> · ${esc(rag)}`;
    }
    if (lead) {
      lead.textContent = corp.tool_roi_summary?.narrative ||
        `${fmtInt(l3.commits)} verified commits across ${fmtInt(l3.active_days)} active day(s) with ${Number(inf.post_window?.test_touching_pct || 0).toFixed(1)}% test-touching coverage and ${radar.alerts_count ?? 0} quality radar alert(s).`;
    }
    if (primaryCta) {
      primaryCta.href = 'corporate-deck.html';
      primaryCta.textContent = 'Open 16:9 Boardroom Deck';
    }
    if (secondaryCta) {
      secondaryCta.href = '#corporate-qbr-section';
      secondaryCta.textContent = 'Inspect KPI Scorecard';
    }
  } else if (style === 'personal') {
    const archetype = personal.archetype || 'Steady Craft Builder';
    if (eyebrow) {
      eyebrow.textContent = `Personal Craft Journal · ${windowLabel} · ${dateRangeText}`;
    }
    if (headline) {
      headline.innerHTML = `<em>${esc(archetype)}</em> · ${esc(windowLabel)}`;
    }
    if (lead) {
      lead.textContent = personal.archetype_detail?.tagline
        ? `${personal.archetype_detail.tagline} ${personal.craft_growth?.summary || ''}`.trim()
        : `${fmtInt(l3.commits)} verified commits across ${fmtInt(l3.active_days)} active shipping day(s) — private reflection on craft growth, sustainable pace, and next cleanup targets.`;
    }
    if (primaryCta) {
      primaryCta.href = '#personal-journal-section';
      primaryCta.textContent = 'Open Craft Reflection';
    }
    if (secondaryCta) {
      secondaryCta.href = 'wrapped.html';
      secondaryCta.textContent = `Launch ${windowLabel} Wrapped`;
    }
  } else {
    // social style
    if (eyebrow) {
      eyebrow.textContent = `${audience === 'executive' ? 'Executive Briefing' : 'Technical Audit'} · ${windowLabel} · ${scopeProfile} · ${dateRangeText}`;
    }
    if (headline) {
      if (pc.has_comparison && pc.commits_per_active_day_ratio && pc.commits_per_active_day_ratio >= 1.15) {
        headline.innerHTML = `${Number(pc.commits_per_active_day_ratio).toFixed(1)}× <em>Faster</em> Delivery Pace (${esc(pc.period_label || windowLabel)})`;
      } else {
        headline.innerHTML = isBaselineOnly
          ? `Delivery &amp; Quality <em>Health</em> Profile`
          : `${Number(inf.headline_multiplier || 1).toFixed(1)}× <em>Sustained</em> Delivery Step-Change`;
      }
    }
    if (lead) {
      if (social.subtitle) {
        lead.textContent = social.subtitle;
      } else if (audience === 'executive') {
        lead.textContent = useSubsystems
          ? `${fmtInt(l3.commits)} verified software updates across ${fmtInt(conc.total_active_subsystems || 1)} code subsystems, anchored to an honest 1.0× baseline with continuous Crew quality guardrails and zero private repository leaks.`
          : `${fmtInt(l3.commits)} verified software updates across ${fmtInt(l3.active_repos_count)} parallel products, anchored to a 1.0× self-baseline with full quality guardrails and zero private repository leaks.`;
      } else {
        lead.textContent = `${fmtInt(l3.commits)} SHA-deduplicated primary commits (+${fmtCompact(l3.programming_code_insertions)} strict programming LOC inserted, ${fmtCompact(live.programming_code_lines)} surviving live LOC) reconciled from ${fmtInt(l1.commits)} raw workspace commits.`;
      }
    }
    if (primaryCta) {
      primaryCta.href = 'wrapped.html';
      primaryCta.textContent = 'Launch 10-Chapter Wrapped';
    }
    if (secondaryCta) {
      secondaryCta.href = 'cards.html';
      secondaryCta.textContent = 'View LinkedIn Slides & Cards';
    }
  }

  // Hero KPI strip (tailored cleanly by style)
  const kpiGrid = document.getElementById('hero-kpi-grid');
  if (kpiGrid) {
    let kpis;
    if (style === 'corporate') {
      const paceRow = (corp.scorecard_rows || []).find((r) => r.id === 'delivery_pace');
      kpis = [
        { v: corp.overall_status || radar.overall_status || 'HEALTHY', l: `QBR RAG Status (${windowLabel})`, accent: true },
        { v: paceRow ? paceRow.current : `${Number(inf.post_window?.commits_per_active_day || 0).toFixed(1)}/day`, l: pc.has_comparison ? `Pace (${paceRow?.delta || pc.period_label})` : 'Active-Day Delivery Pace' },
        { v: `${Number(inf.post_window?.test_touching_pct || 0).toFixed(1)}%`, l: 'Test-Touching Commits' },
        { v: `${Number(inf.post_window?.median_diff_lines || 0).toFixed(0)} LOC`, l: `Median Diff (p90: ${Number(pc.current_window?.p90_diff_lines || 0).toFixed(0)})` },
        { v: `${Number(inf.post_window?.revert_rate_pct || 0).toFixed(2)}%`, l: `Revert Rate · ${(corp.risk_and_debt_register || []).length} Debt Item(s)` },
      ];
    } else if (style === 'personal') {
      const sust = personal.sustainability_gauge || {};
      const craft = personal.craft_growth || {};
      kpis = [
        { v: sust.status || 'BALANCED', l: 'Sustainability Gauge', accent: true },
        { v: fmtInt(l3.commits), l: `Verified Commits (${windowLabel})` },
        { v: `${Number(craft.test_discipline?.current_pct ?? inf.post_window?.test_touching_pct ?? 0).toFixed(1)}%`, l: 'Test-Touching Discipline' },
        { v: `${Number(craft.diff_tightness?.current_median_loc ?? inf.post_window?.median_diff_lines ?? 0).toFixed(0)} LOC`, l: 'Median Diff Tightness' },
        { v: `${fmtInt(personal.personal_bests?.longest_streak?.days || DATA.half_life?.longest_streak?.days || 0)}d`, l: 'Longest Shipping Streak' },
      ];
    } else {
      kpis = [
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
    }
    kpiGrid.innerHTML = kpis
      .map(
        (k) => `<div class="kpi-cell"><div class="kpi-value${k.accent ? ' kpi-value--accent' : ''}">${esc(k.v)}</div><div class="kpi-label">${esc(k.l)}</div></div>`
      )
      .join('');
  }

  // Corporate QBR Section
  const qbrSection = document.getElementById('corporate-qbr-section');
  if (qbrSection && style === 'corporate' && Array.isArray(corp.scorecard_rows)) {
    qbrSection.hidden = false;
    const qbrBadge = document.getElementById('qbr-overall-badge');
    const qbrMeta = document.getElementById('qbr-window-meta');
    if (qbrBadge) {
      const st = corp.overall_status || 'HEALTHY';
      qbrBadge.textContent = st;
      qbrBadge.className = `status-pill ${statusClass(st)}`;
    }
    if (qbrMeta) {
      qbrMeta.textContent = `Window: ${corp.window_label || windowLabel} · Comparison: ${corp.period_label || pc.period_label || 'Intra-Window'} · ${corp.has_comparison ? 'Apples-to-Apples Prior Window' : 'Baseline / Era Comparison'}`;
    }

    const qbrBody = document.getElementById('qbr-scorecard-body');
    if (qbrBody) {
      qbrBody.innerHTML = corp.scorecard_rows
        .map(
          (row) => `
          <tr>
            <td><strong>${esc(row.kpi)}</strong><div class="mono" style="font-size:0.72rem;color:var(--ink-muted)">${esc(row.unit || '')}</div></td>
            <td class="mono">${esc(row.current)}</td>
            <td class="mono" style="color:var(--ink-secondary)">${esc(row.prior)}</td>
            <td class="mono" style="color:var(--accent);font-weight:600">${esc(row.delta)}</td>
            <td><span class="status-pill ${statusClass(row.status)}">${esc(row.status)}</span></td>
            <td style="color:var(--ink-secondary);font-size:0.86rem">${esc(row.interpretation)}</td>
          </tr>`
        )
        .join('');
    }

    const roiPanel = document.getElementById('qbr-roi-panel');
    const roi = corp.tool_roi_summary || {};
    if (roiPanel) {
      const flagsHtml = Array.isArray(roi.warning_flags) && roi.warning_flags.length > 0
        ? `<div class="radar-alerts-box" style="margin:14px 0 0"><strong class="mono" style="color:var(--copper)">Speed-at-Quality-Cost Warnings (${roi.warning_flags.length})</strong><ul>${roi.warning_flags.map((f) => `<li>${esc(f)}</li>`).join('')}</ul></div>`
        : `<p class="mono" style="margin:14px 0 0;font-size:0.78rem;color:var(--teal)">Quality Guardrails Preserved: ${roi.quality_preserved ? 'YES' : 'REVIEW REQUIRED'}</p>`;
      roiPanel.innerHTML = `
        <div>
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-block-end:10px">
            <p class="card-kicker" style="margin:0">AI Tool &amp; Workflow ROI</p>
            <span class="status-pill ${statusClass(roi.verdict)}">${esc(roi.label || roi.verdict || 'Recorded')}</span>
          </div>
          <p style="margin:0;color:var(--ink-secondary);font-size:0.94rem">${esc(roi.narrative || '')}</p>
          ${flagsHtml}
        </div>
        <div class="qbr-roi-stats">
          <div class="qbr-roi-stat">
            <div class="card-kicker">Velocity Multiplier</div>
            <div class="mono" style="font-size:1.35rem;font-weight:700">${Number(roi.velocity_multiplier || 1).toFixed(2)}×</div>
          </div>
          <div class="qbr-roi-stat">
            <div class="card-kicker">Period Pace Ratio</div>
            <div class="mono" style="font-size:1.35rem;font-weight:700">${roi.period_pace_ratio != null ? `${Number(roi.period_pace_ratio).toFixed(2)}×` : 'N/A'}</div>
          </div>
          <div class="qbr-roi-stat">
            <div class="card-kicker">AI Co-Authored (LB)</div>
            <div class="mono" style="font-size:1.35rem;font-weight:700">${Number(roi.ai_co_authored_pct || 0).toFixed(1)}%</div>
          </div>
          <div class="qbr-roi-stat">
            <div class="card-kicker">Orchestration Marked</div>
            <div class="mono" style="font-size:1.35rem;font-weight:700">${Number(roi.orchestration_pct || 0).toFixed(1)}%</div>
          </div>
        </div>
      `;
    }

    const riskBody = document.getElementById('qbr-risk-body');
    const riskCount = document.getElementById('qbr-risk-count');
    const register = Array.isArray(corp.risk_and_debt_register) ? corp.risk_and_debt_register : [];
    if (riskCount) {
      riskCount.textContent = `${register.length} item(s) flagged`;
    }
    if (riskBody) {
      if (register.length === 0) {
        riskBody.innerHTML = `<tr><td colspan="5" style="color:var(--teal);font-weight:600">Zero oversized modules, missing CI workflows, or quality regressions flagged in ${esc(windowLabel)}.</td></tr>`;
      } else {
        riskBody.innerHTML = register
          .map(
            (item) => `
            <tr>
              <td><span class="severity-pill ${severityClass(item.severity)}">${esc(item.severity)}</span></td>
              <td style="font-weight:600">${esc(item.category)}</td>
              <td class="mono" style="font-size:0.82rem">${esc(item.target)}</td>
              <td style="color:var(--ink-secondary);font-size:0.86rem">${esc(item.finding)}</td>
              <td style="font-size:0.86rem">${esc(item.recommended_action)}</td>
            </tr>`
          )
          .join('');
      }
    }
  }

  // Personal Craft Journal Section
  const personalSection = document.getElementById('personal-journal-section');
  if (personalSection && style === 'personal' && personal.archetype) {
    personalSection.hidden = false;

    const archCard = document.getElementById('personal-archetype-card');
    if (archCard) {
      const detail = personal.archetype_detail || {};
      const traits = Array.isArray(detail.traits) ? detail.traits : [];
      archCard.innerHTML = `
        <p class="card-kicker">Builder Archetype · ${esc(windowLabel)}</p>
        <h3 style="margin:0 0 10px;font-family:var(--font-display);font-size:2rem;font-weight:500;line-height:1.1">${esc(personal.archetype)}</h3>
        <p style="margin:0;color:var(--ink-secondary);font-size:0.95rem">${esc(detail.tagline || '')}</p>
        <div class="trait-list">${traits.map((t) => `<span class="trait-pill">${esc(t)}</span>`).join('')}</div>
      `;
    }

    const sustCard = document.getElementById('personal-sustainability-card');
    const sust = personal.sustainability_gauge || {};
    if (sustCard) {
      const sustStatus = sust.status || 'BALANCED';
      const fillMod = sustStatus === 'BURNOUT_RISK' ? 'gauge-fill--risk' : (sustStatus === 'ELEVATED' ? 'gauge-fill--elevated' : '');
      const clampPct = (v) => Math.max(2, Math.min(100, Number(v) || 0));
      sustCard.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-block-end:8px">
          <p class="card-kicker" style="margin:0">Energy &amp; Sustainability Gauge</p>
          <span class="status-pill ${statusClass(sustStatus)}">${esc(sustStatus)}</span>
        </div>
        <div class="gauge-bars">
          <div>
            <div class="gauge-row-head"><span>Late-Night Share (22:00–04:59)</span><strong class="mono">${Number(sust.late_night_pct || 0).toFixed(1)}%</strong></div>
            <div class="gauge-track"><div class="gauge-fill ${Number(sust.late_night_pct || 0) >= 30 ? 'gauge-fill--risk' : (Number(sust.late_night_pct || 0) >= 20 ? 'gauge-fill--elevated' : '')}" style="width:${clampPct(sust.late_night_pct)}%"></div></div>
          </div>
          <div>
            <div class="gauge-row-head"><span>Weekend Share (Sat / Sun)</span><strong class="mono">${Number(sust.weekend_pct || 0).toFixed(1)}%</strong></div>
            <div class="gauge-track"><div class="gauge-fill ${Number(sust.weekend_pct || 0) >= 35 ? 'gauge-fill--elevated' : ''}" style="width:${clampPct(sust.weekend_pct)}%"></div></div>
          </div>
          <div>
            <div class="gauge-row-head"><span>Active-Day Density (${fmtInt(sust.longest_streak_days || 0)}d longest streak)</span><strong class="mono">${Number(sust.active_day_density_pct || 0).toFixed(1)}%</strong></div>
            <div class="gauge-track"><div class="gauge-fill ${fillMod}" style="width:${clampPct(sust.active_day_density_pct)}%"></div></div>
          </div>
        </div>
        <p class="card-sub">${esc(sust.note || '')}</p>
      `;
    }

    const craftGrid = document.getElementById('personal-craft-grid');
    const craftSummary = document.getElementById('personal-craft-summary');
    const craft = personal.craft_growth || {};
    if (craftGrid) {
      const td = craft.test_discipline || {};
      const vs = craft.vertical_slices || {};
      const dt = craft.diff_tightness || {};
      const fmtDeltaPts = (v) => (v == null ? 'Baseline' : `${v >= 0 ? '+' : ''}${Number(v).toFixed(1)} pts`);
      const fmtDeltaPct = (v) => (v == null ? 'Baseline' : `${v >= 0 ? '+' : ''}${Number(v).toFixed(1)}%`);
      const cards = [
        { k: `Test Discipline · ${td.trend || 'baseline'}`, v: `${Number(td.current_pct || 0).toFixed(1)}%`, s: `${fmtDeltaPts(td.delta_pts)} (${craft.period_label || 'Baseline'})` },
        { k: `Vertical Slices · ${vs.trend || 'baseline'}`, v: `${Number(vs.current_pct || 0).toFixed(1)}%`, s: `${fmtDeltaPts(vs.delta_pts)} source + tests together` },
        { k: `Diff Tightness · ${dt.trend || 'baseline'}`, v: `${Number(dt.current_median_loc || 0).toFixed(0)} LOC`, s: `${fmtDeltaPct(dt.delta_pct)} median change size` },
        { k: 'Statically Typed Stack', v: `${Number(craft.typed_share_pct || 0).toFixed(1)}%`, s: 'Surviving owned strict programming LOC' },
      ];
      craftGrid.innerHTML = cards
        .map((c) => `<article class="card"><p class="card-kicker">${esc(c.k)}</p><p class="card-val">${esc(c.v)}</p><p class="card-sub">${esc(c.s)}</p></article>`)
        .join('');
    }
    if (craftSummary) craftSummary.textContent = craft.summary || '';

    const bestsGrid = document.getElementById('personal-bests-grid');
    const bests = personal.personal_bests || {};
    if (bestsGrid) {
      const topLangText = (bests.top_languages || []).slice(0, 3).map((l) => `${l.language} (${Number(l.share_pct || 0).toFixed(0)}%)`).join(' · ') || 'N/A';
      const bd = bests.busiest_day;
      const cl = bests.biggest_cleanup_day;
      const st = bests.longest_streak || {};
      const pp = bests.parallel_peak || {};
      const bestCards = [
        { k: 'Busiest Shipping Day', v: bd ? `${fmtInt(bd.commits)} commits` : 'N/A', s: bd ? `${bd.date} (+${fmtCompact(bd.programming_code_insertions)} strict LOC)` : 'No active day recorded' },
        { k: 'Longest Shipping Streak', v: `${fmtInt(st.days || 0)} days`, s: st.start && st.end ? `${st.start} → ${st.end}` : 'Build a calm, steady cadence' },
        { k: 'Biggest Cleanup Day', v: cl ? `−${fmtInt(cl.lines_deleted)} LOC` : 'N/A', s: cl ? `${cl.date} · Refactor ratio ${Number(bests.deletion_refactor_ratio || 0).toFixed(2)}` : 'No pruning commits recorded yet' },
        { k: 'Parallel Track Peak', v: `${fmtInt(pp.value || 0)} ${pp.unit || ''}`.trim(), s: `Peak single day: ${fmtInt(pp.peak_day_value || 0)}` },
        { k: 'Primary Stack Leaders', v: (bests.top_languages?.[0]?.language) || 'Code', s: topLangText },
        { k: 'Surviving Owned Code', v: fmtCompact(live.programming_code_lines), s: `Strict programming LOC across ${fmtInt(l3.active_repos_count)} active repo(s)` },
      ];
      bestsGrid.innerHTML = bestCards
        .map((c) => `<article class="card"><p class="card-kicker">${esc(c.k)}</p><p class="card-val" style="font-size:1.45rem">${esc(c.v)}</p><p class="card-sub">${esc(c.s)}</p></article>`)
        .join('');
    }

    const tidyList = document.getElementById('personal-tidy-list');
    const tidyItems = Array.isArray(personal.tidy_checklist) ? personal.tidy_checklist : [];
    if (tidyList) {
      if (tidyItems.length === 0) {
        tidyList.innerHTML = `<li class="tidy-item"><span class="tidy-num">✓</span><div><strong>Clean bill of health</strong><p class="card-sub" style="margin-block-start:4px">No oversized modules, missing CI workflows, or complexity hotspots flagged — keep shipping clean vertical slices.</p></div></li>`;
      } else {
        tidyList.innerHTML = tidyItems
          .map(
            (item, i) => `
            <li class="tidy-item">
              <span class="tidy-num">${esc(item.priority ?? i + 1)}</span>
              <div>
                <div style="display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap">
                  <strong class="mono" style="font-size:0.88rem">${esc(item.target)}</strong>
                  <span class="mono" style="font-size:0.75rem;color:var(--accent)">${esc(item.detail)}</span>
                </div>
                <p class="card-sub" style="margin-block-start:4px">${esc(item.action)}</p>
              </div>
            </li>`
          )
          .join('');
      }
    }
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
    const ciSuffix = (inf.ci_95_low != null && inf.ci_95_high != null)
      ? ` · Bootstrap 95% CI [${Number(inf.ci_95_low).toFixed(2)}×, ${Number(inf.ci_95_high).toFixed(2)}×] · Cliff's Delta ${inf.cliffs_delta != null ? Number(inf.cliffs_delta).toFixed(4) : 'N/A'} (${inf.effect_magnitude || 'negligible'}) · Verdict: ${inf.confidence_verdict || 'inconclusive_variance'}.`
      : '.';
    infDesc.textContent = `Detected changepoint: ${inf.date || 'N/A'} (${Number(DATA.baseline?.rate_commits_per_active_day || 0).toFixed(1)}/day baseline -> ${Number(inf.post_window?.commits_per_active_day || 0).toFixed(1)}/day post-inflection)${ciSuffix}`;
  }

  // Statistical Confidence Panel (Bootstrap 95% CI & Cliff's Delta for Inflection and/or Period Comparison)
  const statPanel = document.getElementById('statistical-confidence-panel');
  if (statPanel) {
    const statCards = [];
    const hasInfStat = inf.ci_95_low != null && inf.ci_95_high != null;
    const hasPcStat = pc.has_comparison && pc.ci_95_low != null && pc.ci_95_high != null;
    const primaryStat = hasPcStat ? pc : inf;
    const primaryLabel = hasPcStat ? `${pc.period_label || 'Period'} Pace` : 'Inflection Pace';

    if (hasInfStat || hasPcStat || inf.confidence_verdict) {
      statCards.push({
        k: `Bootstrap 95% CI · ${primaryLabel}`,
        v: (primaryStat.ci_95_low != null && primaryStat.ci_95_high != null)
          ? `[${Number(primaryStat.ci_95_low).toFixed(2)}×, ${Number(primaryStat.ci_95_high).toFixed(2)}×]`
          : '1.00× Baseline',
        s: `${fmtInt(primaryStat.n_resamples || 1000)} deterministic resamples · Verdict: ${primaryStat.confidence_verdict || 'baseline_only'}`,
      });
      statCards.push({
        k: `Cliff's Delta · ${primaryLabel}`,
        v: primaryStat.cliffs_delta != null
          ? `${Number(primaryStat.cliffs_delta) >= 0 ? '+' : ''}${Number(primaryStat.cliffs_delta).toFixed(4)}`
          : 'N/A',
        s: `Effect magnitude: ${primaryStat.effect_magnitude || 'negligible'} (non-parametric stochastic dominance)`,
      });
      const locStat = inf.statistical_confidence?.prog_loc_per_active_day;
      if (locStat && locStat.ci_95_low != null && locStat.ci_95_high != null) {
        statCards.push({
          k: 'Strict LOC/Day 95% CI',
          v: `[${Number(locStat.ci_95_low).toFixed(2)}×, ${Number(locStat.ci_95_high).toFixed(2)}×]`,
          s: `Cliff's Delta ${locStat.cliffs_delta != null ? Number(locStat.cliffs_delta).toFixed(4) : 'N/A'} (${locStat.effect_magnitude || 'negligible'}) · ${locStat.confidence_verdict || 'inconclusive_variance'}`,
        });
      }
      statPanel.hidden = false;
      statPanel.innerHTML = statCards
        .map((c) => `<article class="card"><p class="card-kicker">${esc(c.k)}</p><p class="card-val" style="font-size:1.45rem">${esc(c.v)}</p><p class="card-sub">${esc(c.s)}</p></article>`)
        .join('');
    }
  }

  const chartMount = document.getElementById('monthly-chart-mount');
  if (chartMount) {
    const months = DATA.monthly_series || [];
    if (months.length === 0) {
      chartMount.innerHTML = `<p class="card-sub">No monthly commit series available for ${esc(windowLabel)}.</p>`;
    } else {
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
  }

  // Signature metrics cards (filter out FTE team-replacement claims in personal style!)
  const sigGrid = document.getElementById('signature-metrics-grid');
  if (sigGrid) {
    const metricsList = (DATA.signature_metrics || []).filter((m) => {
      if (style === 'personal' && m.id === 'fte_throughput_proxy') return false;
      return true;
    });
    sigGrid.innerHTML = metricsList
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

  // DORA Delivery & CI Reliability Section
  const doraSection = document.getElementById('dora-metrics-section');
  const doraGrid = document.getElementById('dora-metrics-grid');
  if (doraSection && doraGrid && dora && dora.portfolio) {
    const dp = dora.portfolio;
    const prm = dp.pr_metrics || {};
    const rt = prm.review_turnaround_hours || {};
    const lt = prm.lead_time_for_changes_hours || {};
    const dep = dp.deployment_frequency || {};
    const cfr = dp.change_failure_rate || {};
    const ci = dp.ci_reliability || {};
    const doraDesc = document.getElementById('dora-desc');
    if (doraDesc) {
      doraDesc.textContent = `DORA status: ${dora.status || 'ok'} (${dora.mode || 'offline'}) · ${fmtInt(dp.repos_analyzed || 0)}/${fmtInt(dp.repos_total || 0)} repo(s) analyzed in window.`;
    }
    const doraCards = [
      {
        k: `Lead Time for Changes · ${lt.dora_band || 'insufficient_data'}`,
        v: lt.median != null ? `${Number(lt.median).toFixed(2)}h` : 'N/A',
        s: `PR review median ${rt.median != null ? `${Number(rt.median).toFixed(2)}h` : 'N/A'} · p90 ${lt.p90 != null ? `${Number(lt.p90).toFixed(2)}h` : 'N/A'}`,
      },
      {
        k: `Deployment Frequency · ${dep.dora_band || 'insufficient_data'}`,
        v: dep.deployments_per_active_week != null ? `${Number(dep.deployments_per_active_week).toFixed(2)}/wk` : 'N/A',
        s: `${fmtInt(dep.total_deployments || 0)} total deployment(s) recorded`,
      },
      {
        k: `Change Failure Rate · ${cfr.dora_band || 'insufficient_data'}`,
        v: cfr.cfr_pct != null ? `${Number(cfr.cfr_pct).toFixed(2)}%` : 'N/A',
        s: `${fmtInt(cfr.failed_incidents || 0)}/${fmtInt(cfr.total_deployments || 0)} failed deployments/incidents`,
      },
      {
        k: 'CI Flake & Re-run Rate',
        v: ci.flake_rate_pct != null ? `${Number(ci.flake_rate_pct).toFixed(2)}%` : 'N/A',
        s: `Rerun rate ${ci.rerun_rate_pct != null ? `${Number(ci.rerun_rate_pct).toFixed(2)}%` : 'N/A'} across ${fmtInt(ci.total_runs || 0)} CI run(s)`,
      },
    ];
    doraGrid.innerHTML = doraCards
      .map((c) => `<article class="card"><p class="card-kicker">${esc(c.k)}</p><p class="card-val" style="font-size:1.5rem">${esc(c.v)}</p><p class="card-sub">${esc(c.s)}</p></article>`)
      .join('');
    doraSection.hidden = false;
  }

  // VIBES AI-vs-Human Provenance & Rework Section
  const vibesSection = document.getElementById('vibes-correlation-section');
  const vibesGrid = document.getElementById('vibes-metrics-grid');
  if (vibesSection && vibesGrid && vibes && vibes.status === 'correlated' && vibes.portfolio) {
    const vp = vibes.portfolio;
    const vsp = vp.ai_vs_human_split || {};
    const vrw14 = vp.rework_churn?.['14d'] || {};
    const vvc = vp.velocity_and_craft || {};
    const v14 = vrw14.vibes_attested?.rework_rate_pct;
    const h14 = vrw14.human_only?.rework_rate_pct;
    const d14 = vrw14.delta_rework_pct;
    const vTc = vvc.vibes_attested?.test_co_commit_pct;
    const hTc = vvc.human_only?.test_co_commit_pct;
    const topModel = (vp.model_tool_breakdown || [])[0];
    const vibesCards = [
      {
        k: 'VIBES-Attested Share',
        v: `${Number(vsp.vibes_attested_commit_pct || 0).toFixed(1)}%`,
        s: `${fmtInt(vsp.vibes_attested_commits || 0)} attested vs. ${fmtInt(vsp.human_only_commits || 0)} human-only commits`,
      },
      {
        k: 'Attested Unique Lines',
        v: fmtCompact(vsp.vibes_attested_unique_lines || 0),
        s: `Across ${fmtInt(vp.repos_with_vibes || 0)} repo(s) with .ai-audit/ provenance`,
      },
      {
        k: '14-Day Rework Delta (VIBES vs Human)',
        v: d14 != null ? `${Number(d14) >= 0 ? '+' : ''}${Number(d14).toFixed(1)} pp` : 'N/A',
        s: `VIBES ${v14 != null ? `${Number(v14).toFixed(1)}%` : 'N/A'} vs. human ${h14 != null ? `${Number(h14).toFixed(1)}%` : 'N/A'}`,
      },
      {
        k: 'Test Co-Commit & Top Model',
        v: vTc != null ? `${Number(vTc).toFixed(1)}%` : 'N/A',
        s: `Human ${hTc != null ? `${Number(hTc).toFixed(1)}%` : 'N/A'}${topModel ? ` · ${topModel.tool_name || 'unknown'}/${topModel.model_name || 'unknown'}` : ''}`,
      },
    ];
    vibesGrid.innerHTML = vibesCards
      .map((c) => `<article class="card"><p class="card-kicker">${esc(c.k)}</p><p class="card-val" style="font-size:1.5rem">${esc(c.v)}</p><p class="card-sub">${esc(c.s)}</p></article>`)
      .join('');
    vibesSection.hidden = false;
  }

  // Bus Factor, Knowledge Silos & Churn x Complexity Hotspots Section
  const bfSection = document.getElementById('bus-factor-section');
  const bfSummaryGrid = document.getElementById('bus-factor-summary-grid');
  const bfTableWrap = document.getElementById('bus-factor-table-wrap');
  const bfTableBody = document.getElementById('bus-factor-table-body');
  if (bfSection && bfSummaryGrid && busFactor) {
    const bfIn = busFactor.bus_factor || {};
    const hsIn = busFactor.hotspots || {};
    const isAnalyzed = bfIn.status === 'analyzed';
    const bfCards = [
      {
        k: `Bus Factor Mode (${busFactor.author_mode || DATA.meta?.author_mode || 'solo'})`,
        v: isAnalyzed ? `Min ${fmtInt(bfIn.min_bus_factor ?? 1)}` : 'solo_mode_na',
        s: isAnalyzed
          ? `${fmtInt(bfIn.silo_subsystems_count || 0)} silo subsystem(s) (${bfIn.knowledge_silo_pct != null ? `${Number(bfIn.knowledge_silo_pct).toFixed(1)}%` : 'N/A'})`
          : 'Single-author audit — team silos are never fabricated in solo mode.',
      },
      {
        k: 'Churn × Complexity Burning Files',
        v: `${fmtInt(hsIn.burning_files_count || 0)} Burning`,
        s: (hsIn.top_files && hsIn.top_files[0])
          ? `Top score ${Number(hsIn.top_files[0].hotspot_score || 0).toFixed(1)}/100 at ${hsIn.top_files[0].repo_display || 'Repository'}: ${hsIn.top_files[0].file || 'Hotspot'}`
          : 'Zero burning high-churn complexity files detected.',
      },
    ];
    bfSummaryGrid.innerHTML = bfCards
      .map((c) => `<article class="card"><p class="card-kicker">${esc(c.k)}</p><p class="card-val" style="font-size:1.5rem">${esc(c.v)}</p><p class="card-sub">${esc(c.s)}</p></article>`)
      .join('');

    const detailRows = [];
    if (isAnalyzed) {
      for (const s of (bfIn.silo_subsystems || []).slice(0, 5)) {
        detailRows.push({
          type: 'Knowledge Silo',
          target: `${s.repo_display || 'Repository'}: ${s.subsystem || 'Subsystem'}`,
          metrics: `bus_factor=${fmtInt(s.bus_factor ?? 1)} · ${fmtInt(s.commits || 0)} commits · ${Number(s.top_contributor_share_pct ?? 100).toFixed(1)}% top share`,
          severity: s.risk_level || 'MEDIUM',
        });
      }
    }
    for (const h of (hsIn.top_files || []).slice(0, 5)) {
      detailRows.push({
        type: h.is_burning ? 'Burning Hotspot' : 'Churn Hotspot',
        target: `${h.repo_display || 'Repository'}: ${h.file || 'Hotspot'}`,
        metrics: `score ${Number(h.hotspot_score || 0).toFixed(1)}/100 · ${fmtInt(h.touch_commits || 0)} touches · ${fmtInt(h.prod_lines || 0)} LOC · ${Number(h.deep_nesting_rate_pct || 0).toFixed(1)}% deep nesting`,
        severity: h.severity || 'LOW',
      });
    }
    if (bfTableWrap && bfTableBody && detailRows.length > 0) {
      bfTableBody.innerHTML = detailRows
        .map((r) => `<tr><td style="font-weight:600">${esc(r.type)}</td><td class="mono" style="font-size:0.82rem">${esc(r.target)}</td><td class="mono" style="font-size:0.82rem;color:var(--ink-secondary)">${esc(r.metrics)}</td><td><span class="severity-pill ${severityClass(r.severity)}">${esc(r.severity)}</span></td></tr>`)
        .join('');
      bfTableWrap.hidden = false;
    }
    bfSection.hidden = false;
  }

  // Crew Ops Quality Radar Panel
  const radarBadge = document.getElementById('radar-overall-badge');
  const radarMeta = document.getElementById('radar-scope-meta');
  const radarAlertsBox = document.getElementById('radar-alerts-box');
  const radarAdvisoriesBox = document.getElementById('radar-advisories-box');
  const radarGrid = document.getElementById('quality-radar-grid');
  if (radarBadge) {
    const overall = radar.overall_status || 'HEALTHY';
    radarBadge.textContent = overall;
    radarBadge.className = `status-pill ${statusClass(overall)}`;
  }
  if (radarMeta) {
    radarMeta.textContent = `Window: ${windowLabel} · Scope: ${scopeProfile} · Mode: ${DATA.meta?.author_mode || 'solo'} · Alerts: ${radar.alerts_count ?? 0}`;
  }
  if (radarAlertsBox && Array.isArray(radar.alerts) && radar.alerts.length > 0) {
    radarAlertsBox.hidden = false;
    radarAlertsBox.innerHTML = `<strong class="mono" style="color:var(--copper)">Active Regression / Threshold Alerts (${radar.alerts.length})</strong><ul>${radar.alerts
      .map((a) => `<li>${esc(a)}</li>`)
      .join('')}</ul>`;
  }
  if (radarAdvisoriesBox && Array.isArray(radar.advisory_notes) && radar.advisory_notes.length > 0) {
    radarAdvisoriesBox.hidden = false;
    radarAdvisoriesBox.innerHTML = `<strong class="mono" style="color:var(--accent)">Advisory Signals (${radar.advisory_notes.length})</strong><ul>${radar.advisory_notes
      .map((n) => `<li><strong>${esc(n.category || n.id)}:</strong> ${esc(n.summary || '')}</li>`)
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
      'dora_change_failure_rate',
      'dora_ci_flake_rate',
      'vibes_rework_delta',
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

  // Portfolio & Privacy wording
  if (!publicShareSafe) {
    const pHead = document.getElementById('portfolio-heading');
    const pDesc = document.getElementById('portfolio-desc');
    const rCol = document.getElementById('repos-col-name');
    const footerNote = document.getElementById('footer-privacy-note');
    if (pHead) pHead.textContent = 'Local Workspace Repository Breakdown';
    if (pDesc) pDesc.textContent = 'Local-only personal copy: private repository names are shown for self-reflection. Re-run with --style social before public sharing.';
    if (rCol) rCol.textContent = 'Repository (Local Copy)';
    if (footerNote) footerNote.textContent = 'Generated offline · Local Personal Copy · Switch to --style social before public sharing';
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
    const rawDisclosures = Array.isArray(DATA.meta?.precision_disclosures) ? DATA.meta.precision_disclosures : [];
    const filteredDisclosures = style === 'personal'
      ? rawDisclosures.filter((d) => !/FTE delivery throughput/i.test(String(d)))
      : rawDisclosures;
    const disclosures = filteredDisclosures.map((x, i) => `  ${i + 1}. ${x}`).join('\n');
    const receiptLines = [
      `[PACEMAKER-AUDIT gate=PASS style=${style} window="${windowLabel}" scope=${scopeProfile} audience=${audience} privacy=${DATA.meta?.privacy_policy?.mode || 'auto'} public_safe=${publicShareSafe} health=${radar.overall_status || 'HEALTHY'}]`,
      pulse.envelope || '',
      `Snapshot Cutoff UTC : ${DATA.meta?.snapshot_cutoff_utc || ''}`,
      `Telemetry SHA-256   : ${DATA.meta?.source_telemetry_sha256 || ''}`,
      `Manifest SHA-256    : ${DATA.meta?.source_manifest_sha256 || ''}`,
      `Metrics SHA-256     : ${DATA.meta?.metrics_story_sha256 || ''}`,
      (inf.ci_95_low != null && inf.ci_95_high != null)
        ? `Statistical Conf    : Bootstrap 95% CI [${Number(inf.ci_95_low).toFixed(2)}x, ${Number(inf.ci_95_high).toFixed(2)}x] · Cliff's Delta ${inf.cliffs_delta != null ? Number(inf.cliffs_delta).toFixed(4) : 'N/A'} (${inf.effect_magnitude || 'negligible'}) · ${inf.confidence_verdict || 'inconclusive_variance'}`
        : `Statistical Conf    : ${inf.confidence_verdict || 'baseline_only'}`,
      (dora && dora.verification?.source_dora_sha256)
        ? `DORA SHA-256        : ${dora.verification.source_dora_sha256}`
        : '',
      (vibes && vibes.status === 'correlated' && (vibes.verification?.source_vibes_sha256 || vibes.verification?.vibes_sha256))
        ? `VIBES SHA-256       : ${vibes.verification.source_vibes_sha256 || vibes.verification.vibes_sha256}`
        : '',
      busFactor
        ? `Bus Factor / Spots  : ${busFactor.bus_factor?.status || busFactor.status || 'solo_mode_na'} · ${fmtInt(busFactor.bus_factor?.silo_subsystems_count || 0)} silo(s) · ${fmtInt(busFactor.hotspots?.burning_files_count || 0)} burning file(s)`
        : '',
      `Private Redacted    : ${DATA.meta?.privacy_policy?.private_repos_redacted ?? 0} repo(s) (${publicShareSafe ? 'public-share safe' : 'local-only personal copy'})`,
      '',
      'Precision Disclosures:',
      disclosures,
    ];
    receipt.textContent = receiptLines.filter(Boolean).join('\n');
  }
})();
