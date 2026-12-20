/**
 * Credence Report — Landing Highlights, Random Picker & Browse Selection Hub
 *
 * Strictly zero-mock: renders featured landing cards, publisher shortcuts, category counts,
 * and browse cards exclusively from loaded ./reports.json + /api/reports + /api/analytics/publishers.
 */

import { showToast } from '../credence-workstation.js';
import { escapeHtml, escapeAttr, safeHref } from './dom-safety.js';
import { getAllPublishers, getAllReports } from './report-catalog.js';
import { evaluateSource } from './report-inspector.js';
import { isItemPinned } from './report-pins.js';

function selectFeaturedReports(reports) {
  if (!reports || reports.length === 0) return [];
  const picked = [];
  const usedUrls = new Set();
  const add = (r) => {
    if (r && !usedUrls.has(r.url)) {
      usedUrls.add(r.url);
      picked.push(r);
    }
  };

  add(reports.find((r) => r.scoreNum <= 5.0 && !r.isSatire));
  add(reports.find((r) => r.scoreNum > 5.0 && r.scoreNum <= 40.0 && !usedUrls.has(r.url)));
  add(
    reports.find((r) => r.url.includes('copper-sky-land-sale-is-no-scandal')) ||
      reports.find((r) => r.scoreNum >= 40.0 && r.scoreNum < 75.0 && !usedUrls.has(r.url)),
  );
  const sortedHigh = [...reports].sort((a, b) => b.scoreNum - a.scoreNum);
  add(sortedHigh.find((r) => !usedUrls.has(r.url)));

  for (const r of reports) {
    if (picked.length >= 4) break;
    add(r);
  }
  return picked.slice(0, 4);
}

export function renderLandingHighlights() {
  const grid = document.getElementById('landing-featured-grid');
  const reports = getAllReports();
  if (grid) {
    const featured = selectFeaturedReports(reports);
    if (featured.length === 0) {
      grid.innerHTML = `
        <div class="ws-empty-card" style="grid-column:1 / -1; padding:1.25rem; text-align:center;">
          <div style="font-weight:700; color:#fff; margin-bottom:0.25rem;">No Audited Reports Loaded</div>
          <div style="font-size:0.8rem; color:var(--text-muted);">Connect to a live Credence node or populate <code>reports.json</code> to browse signed audits.</div>
        </div>
      `;
    } else {
      grid.innerHTML = featured
        .map(
          (r) => `
            <div style="background:var(--bg-card); border:1px solid var(--border); border-radius:6px; padding:0.8rem; display:flex; flex-direction:column; justify-content:space-between; gap:0.5rem; cursor:pointer;" data-inspect-url="${escapeAttr(r.url)}" class="selection-card">
              <div>
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.3rem; gap:0.4rem; flex-wrap:wrap;">
                  <span class="badge" style="background:${r.badgeBg}; color:${r.badgeColor}; border:1px solid ${r.badgeColor}; font-size:0.68rem; font-weight:700;">${escapeHtml(r.badge)}</span>
                  <span style="font-size:0.72rem; color:var(--text-dim); font-family:var(--font-mono);">${escapeHtml(r.domain)}</span>
                </div>
                <h4 style="font-size:0.88rem; color:#fff; margin:0 0 0.2rem; line-height:1.35;">${escapeHtml(r.title)}</h4>
                <p style="font-size:0.75rem; color:var(--text-muted); line-height:1.4; margin:0; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden;">
                  ${escapeHtml(r.summary)}
                </p>
              </div>
              <div style="display:flex; justify-content:space-between; align-items:center; border-top:1px solid rgba(255,255,255,0.06); padding-top:0.4rem;">
                <span style="font-size:0.75rem; font-family:var(--font-mono); color:${r.badgeColor};">Score: <b>${escapeHtml(r.score)}</b></span>
                <button type="button" class="btn-action btn-primary" style="font-size:0.72rem; padding:0.18rem 0.5rem;" data-inspect-url="${escapeAttr(r.url)}">🔬 Inspect</button>
              </div>
            </div>
          `,
        )
        .join('');
    }
  }

  const pubShortcuts = document.getElementById('landing-publishers-shortcuts');
  if (pubShortcuts) {
    const pubs = [...getAllPublishers()].sort((a, b) => b.auditsCount - a.auditsCount);
    if (pubs.length === 0) {
      pubShortcuts.innerHTML = `<span style="font-size:0.75rem; color:var(--text-dim);">No audited publishers indexed yet.</span>`;
    } else {
      pubShortcuts.innerHTML = pubs
        .slice(0, 8)
        .map(
          (p) => `
            <button type="button" class="btn-secondary" style="font-size:0.73rem; padding:0.18rem 0.45rem;" data-dossier-domain="${escapeAttr(p.domain)}">
              ${escapeHtml(p.domain)} (${escapeHtml(p.dciScore)} DCI)
            </button>
          `,
        )
        .join('');
    }
  }
}

export function loadRandomAudit() {
  const reports = getAllReports();
  if (reports.length === 0) {
    showToast('No audited reports available in catalog.', 'info');
    return;
  }

  let chosen = reports[Math.floor(Math.random() * reports.length)];
  if (window.currentAudit && reports.length > 1) {
    let attempts = 0;
    while (chosen.url === window.currentAudit.url && attempts < 10) {
      chosen = reports[Math.floor(Math.random() * reports.length)];
      attempts += 1;
    }
  }

  if (window.CredenceWS && window.CredenceWS.switchTab) {
    window.CredenceWS.switchTab('search');
  }
  evaluateSource(chosen.url);
  showToast(`🎲 Loaded: ${chosen.title}`, 'info');
}

export function updateCategoryCounts() {
  const reports = getAllReports();
  const countAll = reports.length;
  const countClean = reports.filter((d) => d.scoreNum <= 15.0 && !d.isSatire).length;
  const countViolations = reports.filter((d) => d.violations && d.violations.length > 0).length;
  const countSatire = reports.filter((d) => d.isSatire || d.badge.toUpperCase().includes('SATIRE')).length;
  const countLocal = reports.filter(
    (d) => d.domain === 'inmaricopa.com' || d.badge.toUpperCase().includes('LOCAL'),
  ).length;

  const setBtnText = (id, text) => {
    const el = document.getElementById(id);
    if (el) el.textContent = text;
  };
  setBtnText('chip-cat-all', `All Audits (${countAll})`);
  setBtnText('chip-cat-clean', `Clean Wire / Journals (${countClean})`);
  setBtnText('chip-cat-violations', `Flagged Violations (${countViolations})`);
  setBtnText('chip-cat-satire', `Satire Neutralized (${countSatire})`);
  setBtnText('chip-cat-local', `Local Journalism (${countLocal})`);
  setBtnText('subview-btn-articles', `📑 Curated Articles (${countAll})`);
  setBtnText('subview-btn-sources', `🏛️ Publisher Dossiers (${getAllPublishers().length})`);
}

export function filterSelectionHub(category) {
  ['all', 'clean', 'violations', 'satire', 'local'].forEach((c) => {
    const btn = document.getElementById(`chip-cat-${c}`);
    if (btn) btn.classList.toggle('active-chip', c.toUpperCase() === category);
  });
  renderSelectionHub(category);
}

export function renderSelectionHub(filterCategory = 'ALL') {
  const grid = document.getElementById('selection-hub-grid');
  if (!grid) return;

  updateCategoryCounts();

  const reports = getAllReports();
  let filtered = reports;
  if (filterCategory === 'CLEAN') {
    filtered = reports.filter((d) => d.scoreNum <= 15.0 && !d.isSatire);
  } else if (filterCategory === 'VIOLATIONS') {
    filtered = reports.filter((d) => d.violations && d.violations.length > 0);
  } else if (filterCategory === 'SATIRE') {
    filtered = reports.filter((d) => d.isSatire || d.badge.toUpperCase().includes('SATIRE'));
  } else if (filterCategory === 'LOCAL') {
    filtered = reports.filter((d) => d.domain === 'inmaricopa.com' || d.badge.toUpperCase().includes('LOCAL'));
  }

  if (filtered.length === 0) {
    grid.innerHTML = `
      <div class="ws-empty-card" style="grid-column:1 / -1; padding:1.5rem; text-align:center;">
        <div style="font-weight:700; color:#fff; margin-bottom:0.25rem;">No Audited Articles in This Category</div>
        <div style="font-size:0.8rem; color:var(--text-muted);">Try selecting another filter or running additional audits.</div>
      </div>
    `;
    return;
  }

  grid.innerHTML = filtered
    .map((data) => {
      const pinned = isItemPinned('article', data.url);
      const viewerHref = safeHref(`viewer.html?q=${encodeURIComponent(data.content_sha256 || data.url)}`, {
        allowRelative: true,
      });
      const historyHref = safeHref(`history.html?url=${encodeURIComponent(data.url)}`, { allowRelative: true });
      const violTags =
        data.violations && data.violations.length > 0
          ? `<div style="display:flex; gap:0.3rem; margin-top:0.5rem; flex-wrap:wrap;">${data.violations
              .map(
                (v) =>
                  `<span style="font-size:0.65rem; font-family:var(--font-mono); color:var(--accent-rose); background:rgba(244,63,94,0.1); padding:0.1rem 0.35rem; border-radius:3px;">${escapeHtml(v.rule.split(' ')[0])}</span>`,
              )
              .join('')}</div>`
          : '';
      return `
        <div style="background:var(--bg-secondary); border:1px solid var(--border); border-radius:6px; padding:0.85rem; display:flex; flex-direction:column; justify-content:space-between; gap:0.65rem;" class="selection-card">
          <div>
            <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem; margin-bottom:0.35rem; flex-wrap:wrap;">
              <span class="badge" style="background:${data.badgeBg}; color:${data.badgeColor}; border:1px solid ${data.badgeColor}; font-size:0.68rem; font-weight:700;">${escapeHtml(data.badge.split(' • ')[0])}</span>
              <span style="font-size:0.72rem; color:var(--text-dim); font-family:var(--font-mono);">${escapeHtml(data.domain)}</span>
            </div>
            <h4 style="font-size:0.92rem; color:#fff; margin:0 0 0.35rem 0; line-height:1.35;">${escapeHtml(data.title)}</h4>
            <p style="font-size:0.78rem; color:var(--text-muted); line-height:1.45; margin:0; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden;">
              ${escapeHtml(data.summary)}
            </p>
            ${violTags}
          </div>
          <div style="display:flex; justify-content:space-between; align-items:center; border-top:1px solid rgba(255,255,255,0.06); padding-top:0.5rem; margin-top:0.25rem; flex-wrap:wrap; gap:0.35rem;">
            <div style="font-family:var(--font-mono); font-size:0.78rem; color:var(--text-dim);">
              Score: <b style="color:${data.badgeColor};">${escapeHtml(data.score)}</b>
            </div>
            <div style="display:flex; gap:0.35rem; align-items:center; flex-wrap:wrap;">
              <button type="button" class="btn-action btn-secondary" style="${pinned ? 'background:rgba(56,189,248,0.2); color:#7dd3fc; border-color:#38bdf8;' : ''}" data-pin-type="article" data-pin-title="${escapeAttr(data.title)}" data-pin-target="${escapeAttr(data.url)}" title="${pinned ? 'Unpin article' : 'Pin article'}">${pinned ? '📍 Pinned' : '📌 Pin'}</button>
              <a href="${escapeAttr(viewerHref)}" target="_blank" rel="noopener" class="btn-action btn-secondary" title="Open in Standalone Report Viewer">🔗 Viewer ↗</a>
              <a href="${escapeAttr(historyHref)}" target="_blank" rel="noopener" class="btn-action btn-secondary" title="View Temporal History & Diff">📜 History ↗</a>
              <button type="button" class="btn-action btn-secondary" style="color:var(--accent-cyan);" data-dossier-domain="${escapeAttr(data.domain)}" title="View Source Dossier">🏛️ Dossier</button>
              <button type="button" class="btn-action btn-primary" data-inspect-url="${escapeAttr(data.url)}">🔬 Inspect</button>
            </div>
          </div>
        </div>
      `;
    })
    .join('');
}

export function showDiscoveryHub() {
  const hub = document.getElementById('inspector-discovery-hub');
  const card = document.getElementById('inspector-forensic-card');
  const prompt = document.getElementById('search-landing-prompt');
  if (hub) hub.style.display = 'block';
  if (prompt) prompt.style.display = 'flex';
  if (card) card.style.display = 'none';
  window.currentAudit = null;
  renderLandingHighlights();
  renderSelectionHub('ALL');
}
