/**
 * Credence Report Viewer — Zero-Mock Publisher Analytics & Longitudinal Trends
 *
 * Queries /api/analytics/publisher/{domain} and falls back strictly to aggregates computed
 * from loaded real reports in ./reports.json + /api/reports (DCI = 100 - avg_suspicion).
 * Renders an authentic .ws-empty-card when a domain has zero audited records.
 */

import { escapeHtml, escapeAttr } from './dom-safety.js';
import { getApiBaseUrl, getDynamicCorpus, showToast } from './viewer-catalog.js';

let activePublisherProfile = null;

function setText(id, val) {
  const el = document.getElementById(id);
  if (el) el.textContent = String(val);
}

function extractHostname(rawUrl) {
  try {
    const parsed = new URL(String(rawUrl || ''));
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return parsed.hostname.replace(/^www\./i, '').toLowerCase();
    }
  } catch (_) {}
  return '';
}

export function renderPublisherQuickPills() {
  const container = document.getElementById('pub-quick-select-pills');
  if (!container) return;

  const counts = new Map();
  for (const r of getDynamicCorpus()) {
    const dom = extractHostname(r && r.url);
    if (dom) counts.set(dom, (counts.get(dom) || 0) + 1);
  }
  const domains = Array.from(counts.entries())
    .sort((a, b) => b[1] - a[1])
    .slice(0, 6);

  if (domains.length === 0) {
    container.innerHTML = `<span style="font-size: 0.78rem; color: var(--text-dim);">No audited domains loaded</span>`;
    return;
  }

  container.innerHTML = domains
    .map(
      ([dom, count]) => `
        <button type="button" class="discover-pill" data-pub-domain="${escapeAttr(dom)}">
          ${escapeHtml(dom)} (${Number(count)})
        </button>
      `,
    )
    .join('');
}

function buildProfileFromCorpus(cleanDom) {
  const matching = getDynamicCorpus().filter((c) => extractHostname(c && c.url) === cleanDom);
  if (matching.length === 0) return null;

  const total = matching.length;
  const avgSusp =
    matching.reduce((acc, m) => acc + (typeof m.suspicion_score === 'number' ? m.suspicion_score : 0), 0) / total;
  const dci = Math.max(0, Math.min(100, 100.0 - avgSusp));
  const avgDensity =
    matching.reduce((acc, m) => acc + (typeof m.suspicion_density === 'number' ? m.suspicion_density : 0), 0) / total;

  const ruleMap = new Map();
  const byPeriod = new Map();
  let withByline = 0;

  for (const m of matching) {
    if (typeof m.byline === 'string' && m.byline.trim().length > 0) withByline += 1;
    const viols = Array.isArray(m.violations) ? m.violations : [];
    for (const v of viols) {
      if (!v || !v.rule_id) continue;
      const key = String(v.rule_id);
      const entry = ruleMap.get(key) || {
        rule_id: key,
        domain: String(v.domain || 'TAXONOMY'),
        name: String(v.rule_name || v.rule_uri || key),
        violations_count: 0,
      };
      entry.violations_count += 1;
      ruleMap.set(key, entry);
    }

    const period = m.audited_at ? String(m.audited_at).slice(0, 10) : 'Catalog';
    const bucket = byPeriod.get(period) || { sumSusp: 0, count: 0, viols: 0 };
    bucket.sumSusp += typeof m.suspicion_score === 'number' ? m.suspicion_score : 0;
    bucket.count += 1;
    bucket.viols += viols.length;
    byPeriod.set(period, bucket);
  }

  const topViolatedRules = Array.from(ruleMap.values())
    .sort((a, b) => b.violations_count - a.violations_count)
    .slice(0, 10)
    .map((r) => ({
      ...r,
      frequency_pct: (r.violations_count / total) * 100,
    }));

  const trendTimeline = Array.from(byPeriod.entries())
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([periodLabel, b]) => {
      const pAvgSusp = b.sumSusp / b.count;
      return {
        period_label: periodLabel,
        audits_count: b.count,
        avg_suspicion: pAvgSusp,
        avg_dci: Math.max(0, Math.min(100, 100.0 - pAvgSusp)),
        violations_count: b.viols,
      };
    });

  return {
    domain: cleanDom,
    dci_score: dci,
    trust_band:
      avgSusp <= 10
        ? 'HIGH_INTEGRITY'
        : avgSusp <= 20
          ? 'RELIABLE'
          : avgSusp <= 35
            ? 'MONITORED'
            : avgSusp <= 55
              ? 'WATCHLIST'
              : 'DECEPTIVE',
    avg_suspicion: avgSusp,
    avg_violation_density: avgDensity,
    confidence_score: null,
    total_audits: total,
    clean_audits_count: matching.filter((m) => (m.suspicion_score || 0) <= 15).length,
    suspicious_audits_count: matching.filter((m) => (m.suspicion_score || 0) > 15 && (m.suspicion_score || 0) <= 60).length,
    deceptive_audits_count: matching.filter((m) => (m.suspicion_score || 0) > 60).length,
    topic_entropy: null,
    top_token_concentration: null,
    is_astroturf_risk: false,
    sourcing_metrics: {
      byline_transparency_ratio: withByline / total,
      single_source_reliance_ratio: null,
      conflict_disclosure_rate: null,
      advertorial_separation_index: null,
    },
    top_violated_rules: topViolatedRules,
    trend_timeline: trendTimeline,
  };
}

export function renderPublisherEmptyState(domain) {
  activePublisherProfile = null;
  setText('pub-dci-score', '--');
  const bandEl = document.getElementById('pub-trust-band');
  if (bandEl) {
    bandEl.textContent = 'UN-AUDITED';
    bandEl.className = 'sig-pill';
  }
  setText('pub-total-audits', '0');
  setText('pub-avg-suspicion', '—');
  setText('pub-byline-ratio', '—');
  setText('pub-single-source-ratio', '—');
  setText('pub-coi-rate', '—');
  setText('pub-asi-index', '—');

  const chartEl = document.getElementById('pub-trend-chart-container');
  if (chartEl) {
    chartEl.innerHTML = `
      <div class="ws-empty-card" style="width:100%; padding:1.25rem; text-align:center;">
        <strong style="color:#fff;">Un-Audited Source: ${escapeHtml(domain)}</strong>
        <p style="margin:0.35rem 0 0; font-size:0.85rem; color:var(--text-muted);">
          No signed audits were found for <code>${escapeHtml(domain)}</code> in <code>reports.json</code> or live node APIs.
        </p>
      </div>
    `;
  }
  const rulesBody = document.getElementById('pub-top-rules-body');
  if (rulesBody) {
    rulesBody.innerHTML = `<tr><td colspan="5" style="color: var(--text-dim); padding: 1rem; text-align: center;">No audit data available for ${escapeHtml(domain)}.</td></tr>`;
  }
}

export function renderPublisherTrendChart(timeline) {
  const container = document.getElementById('pub-trend-chart-container');
  if (!container) return;
  if (!timeline || timeline.length === 0) {
    container.innerHTML = `<div style="color: var(--text-dim); font-size: 0.85rem;">Insufficient historical data to render longitudinal trendline.</div>`;
    return;
  }

  const w = 600;
  const h = 120;
  const padX = 40;
  const padY = 20;
  const graphW = w - padX * 2;
  const graphH = h - padY * 2;
  const n = timeline.length;
  const stepX = n > 1 ? graphW / (n - 1) : graphW / 2;

  const deiPoints = [];
  const suspPoints = [];
  let labelsSvg = '';
  let barsSvg = '';
  const maxAudits = Math.max(...timeline.map((t) => Number(t.audits_count) || 0), 1);

  timeline.forEach((b, i) => {
    const x = padX + (n > 1 ? i * stepX : graphW / 2);
    const avgDci = Number.isFinite(Number(b.avg_dci)) ? Number(b.avg_dci) : 0;
    const avgSusp = Number.isFinite(Number(b.avg_suspicion)) ? Number(b.avg_suspicion) : 0;
    const yDci = padY + graphH - (avgDci / 100.0) * graphH;
    const ySusp = padY + graphH - (avgSusp / 100.0) * graphH;
    deiPoints.push(`${x.toFixed(1)},${yDci.toFixed(1)}`);
    suspPoints.push(`${x.toFixed(1)},${ySusp.toFixed(1)}`);

    const barH = ((Number(b.audits_count) || 0) / maxAudits) * (graphH * 0.6);
    const barY = padY + graphH - barH;
    barsSvg += `<rect x="${(x - 8).toFixed(1)}" y="${barY.toFixed(1)}" width="16" height="${barH.toFixed(1)}" fill="rgba(56, 189, 248, 0.15)" rx="2" />`;
    labelsSvg += `<text x="${x.toFixed(1)}" y="${h - 4}" fill="#64748b" font-size="10" font-family="monospace" text-anchor="middle">${escapeHtml(b.period_label)}</text>`;
  });

  const circlesSvg = timeline
    .map((b, i) => {
      const x = padX + (n > 1 ? i * stepX : graphW / 2);
      const avgDci = Number.isFinite(Number(b.avg_dci)) ? Number(b.avg_dci) : 0;
      const yDci = padY + graphH - (avgDci / 100.0) * graphH;
      return `<circle cx="${x.toFixed(1)}" cy="${yDci.toFixed(1)}" r="3.5" fill="#4ade80" />`;
    })
    .join('');

  container.innerHTML = `
    <svg viewBox="0 0 ${w} ${h}" style="width: 100%; height: auto; max-height: 140px; overflow: visible;">
      <line x1="${padX}" y1="${padY}" x2="${w - padX}" y2="${padY}" stroke="#1e293b" stroke-dasharray="3,3" />
      <line x1="${padX}" y1="${padY + graphH / 2}" x2="${w - padX}" y2="${padY + graphH / 2}" stroke="#1e293b" stroke-dasharray="3,3" />
      <line x1="${padX}" y1="${padY + graphH}" x2="${w - padX}" y2="${padY + graphH}" stroke="#1e293b" />
      <text x="${padX - 8}" y="${padY + 4}" fill="#64748b" font-size="9" text-anchor="end" font-family="monospace">100</text>
      <text x="${padX - 8}" y="${padY + graphH / 2 + 3}" fill="#64748b" font-size="9" text-anchor="end" font-family="monospace">50</text>
      <text x="${padX - 8}" y="${padY + graphH + 3}" fill="#64748b" font-size="9" text-anchor="end" font-family="monospace">0</text>
      ${barsSvg}
      <polyline fill="none" stroke="#f43f5e" stroke-width="2" points="${suspPoints.join(' ')}" />
      <polyline fill="none" stroke="#4ade80" stroke-width="2.5" points="${deiPoints.join(' ')}" />
      ${circlesSvg}
      ${labelsSvg}
    </svg>
  `;
}

export function renderPublisherTab(profile) {
  activePublisherProfile = profile;
  const dciNum = Number.isFinite(Number(profile.dci_score)) ? Number(profile.dci_score) : 0;
  const avgSuspNum = Number.isFinite(Number(profile.avg_suspicion)) ? Number(profile.avg_suspicion) : 0;

  setText('pub-dci-score', `${dciNum.toFixed(1)}%`);
  const bandEl = document.getElementById('pub-trust-band');
  if (bandEl) {
    bandEl.textContent = String(profile.trust_band || 'AUDITED');
    bandEl.className = 'sig-pill ' + (dciNum >= 80 ? 'sig-valid' : dciNum >= 50 ? 'sig-warn' : 'sig-invalid');
  }
  setText('pub-total-audits', profile.total_audits ?? 0);
  setText('pub-avg-suspicion', `${avgSuspNum.toFixed(1)} / 100`);

  const sm = profile.sourcing_metrics || {};
  const fmtPct = (v) => (typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(1)}%` : '—');
  setText('pub-byline-ratio', fmtPct(sm.byline_transparency_ratio));
  setText('pub-single-source-ratio', fmtPct(sm.single_source_reliance_ratio));
  setText('pub-coi-rate', fmtPct(sm.conflict_disclosure_rate));
  setText(
    'pub-asi-index',
    typeof sm.advertorial_separation_index === 'number' && Number.isFinite(sm.advertorial_separation_index)
      ? `${sm.advertorial_separation_index.toFixed(1)} / 100`
      : '—',
  );

  renderPublisherTrendChart(profile.trend_timeline || []);

  const rulesBody = document.getElementById('pub-top-rules-body');
  if (rulesBody) {
    if (!profile.top_violated_rules || profile.top_violated_rules.length === 0) {
      rulesBody.innerHTML = `<tr><td colspan="5" style="color: var(--accent-green); padding: 1rem; text-align: center;">✓ Clean record: Zero recurring rule violations detected.</td></tr>`;
    } else {
      rulesBody.innerHTML = profile.top_violated_rules
        .map(
          (r) => `
            <tr>
              <td><code style="color: var(--accent-cyan);">${escapeHtml(r.rule_id)}</code></td>
              <td style="color: var(--text-dim); font-size: 0.8rem;">${escapeHtml(r.domain)}</td>
              <td style="color: #fff; font-weight: 500;">${escapeHtml(r.name)}</td>
              <td style="text-align: right; color: var(--accent-amber); font-weight: 700;">${Number(r.violations_count) || 0}</td>
              <td style="text-align: right; color: var(--accent-rose); font-weight: 700;">${Number(r.frequency_pct || 0).toFixed(1)}%</td>
            </tr>
          `,
        )
        .join('');
    }
  }
}

export async function loadPublisherAnalytics(domain, onSwitchTab) {
  const cleanDom = String(domain || '')
    .toLowerCase()
    .trim()
    .replace(/^https?:\/\//, '')
    .split('/')[0]
    .replace(/^www\./, '');
  if (!cleanDom) return;

  const input = document.getElementById('pub-domain-input');
  if (input) input.value = cleanDom;
  showToast(`Loading analytics for ${cleanDom}`);

  const apiBase = getApiBaseUrl();
  try {
    const res = await fetch(`${apiBase}/api/analytics/publisher/${encodeURIComponent(cleanDom)}`);
    if (res.ok) {
      const profile = await res.json();
      if (profile && profile.domain) {
        renderPublisherTab(profile);
        if (typeof onSwitchTab === 'function') onSwitchTab('tab-publisher');
        return;
      }
    }
  } catch (_) {}

  const derived = buildProfileFromCorpus(cleanDom);
  if (derived) {
    renderPublisherTab(derived);
    if (typeof onSwitchTab === 'function') onSwitchTab('tab-publisher');
    return;
  }

  renderPublisherEmptyState(cleanDom);
  if (typeof onSwitchTab === 'function') onSwitchTab('tab-publisher');
  showToast(`No audits found for ${cleanDom}`);
}

export function exportPublisherData(format) {
  if (!activePublisherProfile) {
    showToast('No publisher profile currently loaded to export.');
    return;
  }
  if (!navigator.clipboard) return;

  if (format === 'json') {
    navigator.clipboard
      .writeText(JSON.stringify(activePublisherProfile, null, 2))
      .then(() => showToast(`Exported ${activePublisherProfile.domain} JSON to clipboard!`));
  } else if (format === 'csv') {
    const p = activePublisherProfile;
    const sm = p.sourcing_metrics || {};
    const rows = [
      ['metric', 'value'],
      ['domain', p.domain],
      ['dci_score', p.dci_score],
      ['trust_band', p.trust_band],
      ['avg_suspicion', p.avg_suspicion],
      ['avg_violation_density', p.avg_violation_density],
      ['total_audits', p.total_audits],
      ['clean_audits_count', p.clean_audits_count],
      ['suspicious_audits_count', p.suspicious_audits_count],
      ['deceptive_audits_count', p.deceptive_audits_count],
      ['byline_transparency_ratio', sm.byline_transparency_ratio ?? ''],
      ['single_source_reliance_ratio', sm.single_source_reliance_ratio ?? ''],
      ['conflict_disclosure_rate', sm.conflict_disclosure_rate ?? ''],
      ['advertorial_separation_index', sm.advertorial_separation_index ?? ''],
    ];
    const csvStr = rows.map((r) => r.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(',')).join('\n');
    navigator.clipboard
      .writeText(csvStr)
      .then(() => showToast(`Exported ${activePublisherProfile.domain} CSV to clipboard!`));
  }
}
