/**
 * Credence Report — Publisher Catalog & Inline Dossier View (Zero-Mock, XSS-Safe)
 *
 * Drives publisher cards and dossier article tables strictly from loaded real reports
 * and /api/analytics/publisher/{domain}, rendering .ws-empty-card for un-audited domains.
 */

import { escapeHtml, escapeAttr, safeHref } from './dom-safety.js';
import {
  formatHumanTitle,
  getAllPublishers,
  getAllReports,
  getPublisher,
  getScoreStyle,
  getSourceMeta,
  mergeLivePublisherSummary,
} from './report-catalog.js';
import { isItemPinned, updateDossierPinBtn } from './report-pins.js';
import { renderDciTable } from './report-dci-sifter.js';

let currentDossierArticles = [];
let dossierSortField = 'score';
let dossierSortAsc = false;
let dossierFilterQuery = '';
let dossierFilterCategory = 'all';

export function switchBrowseSubview(subview) {
  const btnArticles = document.getElementById('subview-btn-articles');
  const btnSources = document.getElementById('subview-btn-sources');
  const viewArticles = document.getElementById('browse-subview-articles');
  const viewSources = document.getElementById('browse-subview-sources');
  const banner = document.getElementById('browse-header-banner');
  const catBox = document.getElementById('publishers-catalog-container');
  const detBox = document.getElementById('publisher-detail-container');

  if (subview === 'articles') {
    if (btnArticles) btnArticles.classList.add('active');
    if (btnSources) btnSources.classList.remove('active');
    if (viewArticles) viewArticles.style.display = 'flex';
    if (viewSources) viewSources.style.display = 'none';
    if (banner) banner.style.display = 'flex';
    if (catBox) catBox.style.display = 'flex';
    if (detBox) detBox.style.display = 'none';
    history.replaceState(null, '', '#browse');
  } else {
    if (btnSources) btnSources.classList.add('active');
    if (btnArticles) btnArticles.classList.remove('active');
    if (viewArticles) viewArticles.style.display = 'none';
    if (viewSources) viewSources.style.display = 'flex';
    if (catBox) catBox.style.display = 'flex';
    if (detBox) detBox.style.display = 'none';
    renderPublishersCatalog();
    renderDciTable();
  }
}

export function renderPublishersCatalog(filterText = '') {
  const grid = document.getElementById('publishers-catalog-grid');
  const badge = document.getElementById('publishers-count-badge');
  if (!grid) return;

  const q = String(filterText || '').toLowerCase().trim();
  const pubs = getAllPublishers();
  const filtered = pubs.filter(
    (p) =>
      !q ||
      p.domain.toLowerCase().includes(q) ||
      p.title.toLowerCase().includes(q) ||
      p.desc.toLowerCase().includes(q) ||
      p.tierBadge.toLowerCase().includes(q),
  );

  if (badge) {
    badge.textContent = `${filtered.length} Verified Publisher${filtered.length === 1 ? '' : 's'}`;
  }

  if (filtered.length === 0) {
    grid.innerHTML = `
      <div class="ws-empty-card" style="grid-column:1 / -1; padding:1.5rem; text-align:center;">
        <div style="font-weight:700; color:#fff; margin-bottom:0.25rem;">Un-Audited Source</div>
        <div style="font-size:0.8rem; color:var(--text-muted);">No audited publishers match "${escapeHtml(q || 'current filter')}".</div>
      </div>
    `;
    return;
  }

  grid.innerHTML = filtered
    .map((p) => {
      const pinned = isItemPinned('domain', p.domain) || isItemPinned('publisher', p.domain);
      const dciColor = p.dciNum > 70 ? 'var(--accent-green)' : p.dciNum > 40 ? 'var(--accent-cyan)' : 'var(--accent-amber)';
      return `
        <div style="background:var(--bg-secondary); border:1px solid var(--border); border-radius:6px; padding:0.85rem; display:flex; flex-direction:column; justify-content:space-between; gap:0.65rem;" class="selection-card">
          <div>
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.35rem; flex-wrap:wrap; gap:0.4rem;">
              <span class="badge" style="background:${p.tierBg}; color:${p.tierColor}; border:1px solid ${p.tierColor}; font-size:0.68rem; font-weight:700;">${escapeHtml(p.tierBadge)}</span>
              <span style="font-size:0.75rem; font-family:var(--font-mono); color:var(--text-dim);">${escapeHtml(p.domain)}</span>
            </div>
            <h4 style="font-size:0.95rem; color:#fff; margin:0 0 0.35rem; line-height:1.35;">${escapeHtml(p.title)}</h4>
            <p style="font-size:0.78rem; color:var(--text-muted); line-height:1.45; margin:0; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden;">
              ${escapeHtml(p.desc)}
            </p>
          </div>
          <div style="border-top:1px solid rgba(255,255,255,0.06); padding-top:0.5rem; margin-top:0.3rem;">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.5rem;">
              <span style="font-size:0.75rem; color:var(--text-dim);">DCI Index Score:</span>
              <b style="font-family:var(--font-mono); color:${dciColor}; font-size:0.95rem;">${escapeHtml(p.dciScore)} / 100</b>
            </div>
            <div style="display:flex; gap:0.35rem; justify-content:space-between; align-items:center; flex-wrap:wrap;">
              <button type="button" class="btn-action btn-secondary" style="${pinned ? 'background:rgba(56,189,248,0.2); color:#7dd3fc; border-color:#38bdf8;' : ''}" data-pin-type="domain" data-pin-title="${escapeAttr(p.domain)}" data-pin-target="${escapeAttr(p.domain)}" title="${pinned ? 'Unpin publisher' : 'Pin publisher'}">${pinned ? '📍 Pinned' : '📌 Pin'}</button>
              <div style="display:flex; gap:0.35rem;">
                <button type="button" class="btn-action btn-secondary" data-filter-domain="${escapeAttr(p.domain)}" title="Find articles in Search">🔍 Filter In Search</button>
                <button type="button" class="btn-action btn-primary" data-dossier-domain="${escapeAttr(p.domain)}">🏛️ Open Dossier</button>
              </div>
            </div>
          </div>
        </div>
      `;
    })
    .join('');
}

export function filterPublishersCatalog(query) {
  renderPublishersCatalog(query);
}

export function closePublisherDetail() {
  const catBox = document.getElementById('publishers-catalog-container');
  const detBox = document.getElementById('publisher-detail-container');
  const banner = document.getElementById('browse-header-banner');
  if (catBox) catBox.style.display = 'flex';
  if (detBox) detBox.style.display = 'none';
  if (banner) banner.style.display = 'flex';
  history.pushState({ tab: 'browse', subview: 'publishers' }, '', '#browse/publishers');
}

export function sortDossierTable(field) {
  if (dossierSortField === field) {
    dossierSortAsc = !dossierSortAsc;
  } else {
    dossierSortField = field;
    dossierSortAsc = field === 'title' || field === 'source';
  }
  renderDossierTable();
}

export function filterDossierArticles(query) {
  dossierFilterQuery = String(query || '').toLowerCase().trim();
  renderDossierTable();
}

export function setDossierFilterCategory(cat) {
  dossierFilterCategory = cat;
  const input = document.getElementById('dossier-filter-input');
  if (input && cat === 'all') input.value = '';
  renderDossierTable();
}

export function renderDossierTable() {
  const tableBody = document.getElementById('dossier-articles-body');
  const countLabel = document.getElementById('dossier-article-count-label');
  if (!tableBody) return;

  ['title', 'source', 'date', 'score', 'badge'].forEach((col) => {
    const icon = document.getElementById(`dossier-sort-${col}`);
    if (icon) {
      if (dossierSortField === col) {
        icon.textContent = dossierSortAsc ? '▲' : '▼';
        icon.style.color = 'var(--accent-cyan)';
      } else {
        icon.textContent = '↕';
        icon.style.color = 'var(--text-dim)';
      }
    }
  });

  let list = [...currentDossierArticles];
  if (dossierFilterCategory === 'clean') {
    list = list.filter((a) => parseFloat(a.score || 0) <= 15.0);
  } else if (dossierFilterCategory === 'flagged') {
    list = list.filter((a) => parseFloat(a.score || 0) > 30.0);
  } else if (dossierFilterCategory === 'mesh') {
    list = list.filter((a) => String(a.source || '').toLowerCase().includes('mesh'));
  } else if (dossierFilterCategory === 'sentinel') {
    list = list.filter((a) => {
      const s = String(a.source || '').toLowerCase();
      return s.includes('sentinel') || s.includes('feed');
    });
  }

  if (dossierFilterQuery) {
    const q = dossierFilterQuery;
    list = list.filter(
      (a) =>
        (a.title && a.title.toLowerCase().includes(q)) ||
        (a.url && a.url.toLowerCase().includes(q)) ||
        (a.source && a.source.toLowerCase().includes(q)) ||
        (a.badge && a.badge.toLowerCase().includes(q)) ||
        String(a.score).includes(q),
    );
  }

  list.sort((a, b) => {
    let vA;
    let vB;
    if (dossierSortField === 'score') {
      vA = parseFloat(a.score || 0);
      vB = parseFloat(b.score || 0);
    } else if (dossierSortField === 'date') {
      vA = a.date || '';
      vB = b.date || '';
    } else if (dossierSortField === 'source') {
      vA = (a.source || '').toLowerCase();
      vB = (b.source || '').toLowerCase();
    } else if (dossierSortField === 'badge') {
      vA = (a.badge || '').toLowerCase();
      vB = (b.badge || '').toLowerCase();
    } else {
      vA = (a.title || '').toLowerCase();
      vB = (b.title || '').toLowerCase();
    }
    if (vA < vB) return dossierSortAsc ? -1 : 1;
    if (vA > vB) return dossierSortAsc ? 1 : -1;
    return 0;
  });

  if (countLabel) {
    const total = currentDossierArticles.length;
    countLabel.textContent =
      total === 0
        ? 'Un-Audited Source (0 audits)'
        : list.length === total
          ? `Showing all ${total} verified audit${total === 1 ? '' : 's'}`
          : `Showing ${list.length} of ${total} verified audit${total === 1 ? '' : 's'}`;
  }

  if (list.length === 0) {
    const domLabel = escapeHtml(window.currentDomain || 'this domain');
    tableBody.innerHTML = `
      <tr>
        <td colspan="6" style="padding:1rem;">
          <div class="ws-empty-card" style="text-align:center; padding:1.25rem; color:var(--text-muted);">
            ${
              currentDossierArticles.length === 0
                ? `<b style="color:#fff;">Un-Audited Source</b><br/><span style="font-size:0.8rem;">No signed audits found for <code>${domLabel}</code> in the catalog or live compute node.</span>`
                : 'No articles match the current filter criteria.'
            }
          </div>
        </td>
      </tr>
    `;
    return;
  }

  tableBody.innerHTML = list
    .map((a) => {
      const srcMeta = getSourceMeta(a.source);
      const viewerHref = safeHref(`viewer.html?q=${encodeURIComponent(a.content_sha256 || a.url)}`, {
        allowRelative: true,
      });
      const historyHref = safeHref(`history.html?url=${encodeURIComponent(a.url)}`, { allowRelative: true });
      return `
        <tr style="border-bottom:1px solid rgba(255,255,255,0.06);">
          <td style="padding:0.45rem 0.55rem;">
            <b style="color:#fff; font-size:0.83rem; display:block; margin-bottom:0.15rem;">${escapeHtml(a.title)}</b>
            <span style="font-size:0.7rem; color:var(--text-dim); font-family:var(--font-mono); word-break:break-all;">${escapeHtml(a.url)}</span>
          </td>
          <td style="padding:0.45rem 0.55rem; white-space:nowrap;">
            <span class="badge" style="font-size:0.65rem; padding:0.12rem 0.45rem; background:${srcMeta.bg}; color:${srcMeta.color}; border:1px solid ${srcMeta.border}; font-weight:700;">${escapeHtml(srcMeta.label)}</span>
          </td>
          <td style="padding:0.45rem 0.55rem; font-size:0.75rem; color:var(--text-muted); white-space:nowrap; font-family:var(--font-mono);">${escapeHtml(a.date)}</td>
          <td style="padding:0.45rem 0.55rem; font-family:var(--font-mono); font-weight:800; font-size:0.88rem; color:${a.badgeColor};">${escapeHtml(a.score)}</td>
          <td style="padding:0.45rem 0.55rem;">
            <span class="badge" style="font-size:0.65rem; padding:0.15rem 0.4rem; background:${a.badgeBg}; color:${a.badgeColor}; border:1px solid ${a.badgeColor}; font-weight:700;">${escapeHtml(a.badge)}</span>
          </td>
          <td style="padding:0.45rem 0.55rem; text-align:right;">
            <div style="display:inline-flex; gap:0.35rem; align-items:center;">
              <a href="${escapeAttr(viewerHref)}" target="_blank" rel="noopener" class="btn-action btn-secondary" title="Open in Standalone Report Viewer">🔗 Viewer ↗</a>
              <a href="${escapeAttr(historyHref)}" target="_blank" rel="noopener" class="btn-action btn-secondary" title="View Temporal History & Diff">📜 History ↗</a>
              <button type="button" class="btn-action btn-primary" data-inspect-url="${escapeAttr(a.url)}">🔬 Inspect</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join('');
}

function applyDossierHeader(domain, pub) {
  const setText = (id, text) => {
    const el = document.getElementById(id);
    if (el) el.textContent = text;
  };
  const tierBadge = document.getElementById('dossier-tier-badge');
  const dciScore = document.getElementById('dossier-dci-score');
  const ratingLabel = document.getElementById('dossier-dci-rating-label');

  setText('dossier-domain-title', domain);
  if (!pub) {
    setText('dossier-domain-desc', 'Un-Audited Source — no signed audits recorded yet.');
    if (tierBadge) {
      tierBadge.textContent = 'UN-AUDITED';
      tierBadge.style.color = '#94a3b8';
      tierBadge.style.background = 'rgba(148, 163, 184, 0.12)';
      tierBadge.style.borderColor = '#94a3b8';
    }
    if (dciScore) {
      dciScore.textContent = '—';
      dciScore.style.color = '#94a3b8';
    }
    if (ratingLabel) {
      ratingLabel.textContent = 'Un-Audited Source';
      ratingLabel.style.color = '#94a3b8';
    }
    setText('dossier-stat-audits', '0 Verified Audits');
    setText('dossier-stat-syndication', '● Not Indexed');
    setText('dossier-stat-violations', '—');
    setText('dossier-trajectory-stat', 'Un-Audited Source');
    setText('dossier-trajectory-summary', 'Run credence audit <url> to generate the first signed attestation for this domain.');
    return;
  }

  setText('dossier-domain-desc', `${pub.title} • ${pub.desc}`);
  if (tierBadge) {
    tierBadge.textContent = pub.tierBadge;
    tierBadge.style.color = pub.tierColor;
    tierBadge.style.background = pub.tierBg;
    tierBadge.style.borderColor = pub.tierColor;
  }
  if (dciScore) {
    dciScore.textContent = pub.dciScore;
    dciScore.style.color = pub.tierColor;
  }
  if (ratingLabel) {
    ratingLabel.textContent = pub.tierShort || pub.tierBadge;
    ratingLabel.style.color = pub.tierColor;
  }
  setText('dossier-stat-audits', `${pub.auditsCount} Verified Audit${pub.auditsCount === 1 ? '' : 's'}`);
  setText('dossier-stat-syndication', pub.syndication || '● Catalog Indexed');
  setText('dossier-stat-violations', pub.violationsCount || '0 Epistemic Violations');
  setText('dossier-trajectory-stat', pub.trajectoryStat || pub.tierShort);
  setText('dossier-trajectory-summary', pub.trajectorySummary || '');
}

export function viewSourceDossier(domain, pushHistory = true) {
  if (!domain) return;
  const cleanDom = String(domain).toLowerCase().trim().replace(/^https?:\/\//, '').split('/')[0].replace(/^www\./, '');
  if (!cleanDom) return;

  window.lastViewedDomain = cleanDom;
  window.currentDomain = cleanDom;
  if (window.CredenceWS && window.CredenceWS.switchTab) {
    window.CredenceWS.switchTab('browse', false, false);
  }
  switchBrowseSubview('sources');

  const banner = document.getElementById('browse-header-banner');
  const catBox = document.getElementById('publishers-catalog-container');
  const detBox = document.getElementById('publisher-detail-container');
  if (banner) banner.style.display = 'none';
  if (catBox) catBox.style.display = 'none';
  if (detBox) {
    detBox.style.display = 'flex';
    detBox.scrollTop = 0;
  }

  if (pushHistory) {
    history.pushState({ tab: 'browse', domain: cleanDom }, '', `#analytics/${encodeURIComponent(cleanDom)}`);
  } else {
    history.replaceState({ tab: 'browse', domain: cleanDom }, '', `#analytics/${encodeURIComponent(cleanDom)}`);
  }

  applyDossierHeader(cleanDom, getPublisher(cleanDom));
  updateDossierPinBtn();

  currentDossierArticles = getAllReports()
    .filter((ca) => ca.domain === cleanDom)
    .map((ca) => ({
      url: ca.url,
      title: ca.title,
      source: ca.source || 'P2P Mesh',
      score: ca.score,
      badge: ca.badge.split(' • ')[0],
      badgeBg: ca.badgeBg,
      badgeColor: ca.badgeColor,
      date: ca.date || '—',
      content_sha256: ca.content_sha256 || '',
    }));
  renderDossierTable();

  fetch(`/api/analytics/publisher/${encodeURIComponent(cleanDom)}`)
    .then((res) => (res.ok ? res.json() : null))
    .then((liveData) => {
      if (!liveData || window.currentDomain !== cleanDom) return;
      mergeLivePublisherSummary({ ...liveData, domain: cleanDom });
      applyDossierHeader(cleanDom, getPublisher(cleanDom));

      if (Array.isArray(liveData.recent_audited_articles) && liveData.recent_audited_articles.length > 0) {
        const liveMap = new Map();
        liveData.recent_audited_articles.forEach((la) => {
          const scoreNum = Number(la.score !== undefined ? la.score : la.suspicion_score || 0);
          const safeScore = Number.isFinite(scoreNum) ? scoreNum : 0;
          const style = getScoreStyle(safeScore, Boolean(la.is_satire));
          let cls = la.classification;
          if (!cls || cls === 'AUDITED' || cls === 'MONITORED') {
            cls = safeScore <= 15.0 ? 'CLEAN' : safeScore <= 40.0 ? 'LOW_SUSPICION' : safeScore <= 70.0 ? 'SUSPICIOUS' : 'DECEPTIVE';
          }
          liveMap.set(la.url, {
            url: String(la.url || ''),
            title: formatHumanTitle(la.title, la.url),
            source: la.source || 'P2P Mesh',
            score: safeScore.toFixed(1),
            badge: String(cls),
            badgeBg: style.bg,
            badgeColor: style.color,
            date: la.date || (la.audited_at ? String(la.audited_at).split('T')[0] : '—'),
            content_sha256: String(la.content_sha256 || ''),
          });
        });
        currentDossierArticles.forEach((sa) => {
          if (!liveMap.has(sa.url)) liveMap.set(sa.url, sa);
        });
        currentDossierArticles = Array.from(liveMap.values());
        renderDossierTable();
      }
      renderPublishersCatalog();
      renderDciTable();
    })
    .catch(() => {});
}

export function syncLivePublisherStats(domain) {
  if (!domain) return;
  fetch(`/api/analytics/publisher/${encodeURIComponent(domain)}`)
    .then((res) => (res.ok ? res.json() : null))
    .then((data) => {
      if (!data || data.dci_score === undefined) return;
      mergeLivePublisherSummary({ ...data, domain });
      renderPublishersCatalog();
      renderDciTable();
    })
    .catch(() => {});
}
