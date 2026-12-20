/**
 * Credence Report — Multi-Criteria Search & Filter Engine (Zero-Mock, XSS-Safe)
 *
 * Searches loaded ./reports.json + /api/reports records, taxonomy rules, and computed
 * publisher profiles with strict HTML/attribute escaping and delegated click events.
 */

import { showToast } from '../credence-workstation.js';
import { escapeHtml, escapeAttr, safeHref } from './dom-safety.js';
import {
  RULE_CATALOG,
  getAllPublishers,
  getAllReports,
  getPublisher,
} from './report-catalog.js';
import { evaluateSource } from './report-inspector.js';

export function closeSearchDrawer() {
  const drawer = document.getElementById('search-results-drawer');
  if (drawer) drawer.style.display = 'none';
}

export function handleSearchFocus() {
  const q = ((document.getElementById('query') || {}).value || '').trim();
  const r = (document.getElementById('filter-rule') || {}).value || '';
  const t = (document.getElementById('filter-tier') || {}).value || '';
  const v = (document.getElementById('filter-verdict') || {}).value || '';
  if (q.length > 0 || r || t || v) {
    performMultiCriteriaSearch();
  }
}

export function handleSearchInput(val) {
  const clearBtn = document.getElementById('btn-clear-search');
  if (clearBtn) clearBtn.style.display = String(val || '').trim().length > 0 ? 'block' : 'none';
  performMultiCriteriaSearch();
}

export function applyCriteriaFilters() {
  const r = (document.getElementById('filter-rule') || {}).value || '';
  const t = (document.getElementById('filter-tier') || {}).value || '';
  const v = (document.getElementById('filter-verdict') || {}).value || '';
  const resetBtn = document.getElementById('btn-reset-filters');
  if (resetBtn) resetBtn.style.display = r || t || v ? 'inline-block' : 'none';
  performMultiCriteriaSearch();
}

export function clearSearchAndFilters() {
  for (const id of ['query', 'filter-rule', 'filter-tier', 'filter-verdict']) {
    const el = document.getElementById(id);
    if (el) el.value = '';
  }
  for (const id of ['btn-clear-search', 'btn-reset-filters', 'search-active-banner']) {
    const el = document.getElementById(id);
    if (el) el.style.display = 'none';
  }
  const prompt = document.getElementById('search-landing-prompt');
  const card = document.getElementById('inspector-forensic-card');
  if (prompt) prompt.style.display = 'flex';
  if (card) card.style.display = 'none';
  window.currentAudit = null;
  closeSearchDrawer();
}

export function handleSearchSubmit() {
  const q = ((document.getElementById('query') || {}).value || '').trim();
  if (/^https?:\/\//i.test(q) || /^sha256:/i.test(q)) {
    evaluateSource(q);
    closeSearchDrawer();
  } else {
    performMultiCriteriaSearch(true);
  }
}

export function performMultiCriteriaSearch(forceOpen = false) {
  const query = ((document.getElementById('query') || {}).value || '').trim().toLowerCase();
  const ruleFilter = ((document.getElementById('filter-rule') || {}).value || '').toUpperCase();
  const tierFilter = ((document.getElementById('filter-tier') || {}).value || '').toUpperCase();
  const verdictFilter = ((document.getElementById('filter-verdict') || {}).value || '').toUpperCase();

  const drawer = document.getElementById('search-results-drawer');
  const list = document.getElementById('search-results-list');
  const banner = document.getElementById('search-active-banner');
  const bannerText = document.getElementById('search-banner-text');
  const bannerCount = document.getElementById('search-banner-count');

  if (!query && !ruleFilter && !tierFilter && !verdictFilter && !forceOpen) {
    if (drawer) drawer.style.display = 'none';
    if (banner) banner.style.display = 'none';
    return;
  }

  const matchingArticles = [];
  for (const data of getAllReports()) {
    let matches = true;
    if (query) {
      const inTitle = data.title.toLowerCase().includes(query);
      const inSummary = data.summary.toLowerCase().includes(query);
      const inDomain = data.domain.toLowerCase().includes(query);
      const inByline = (data.byline || '').toLowerCase().includes(query);
      const inUrl = data.url.toLowerCase().includes(query);
      const inViolations =
        data.violations &&
        data.violations.some(
          (v) =>
            v.rule.toLowerCase().includes(query) ||
            v.quote.toLowerCase().includes(query) ||
            v.reasoning.toLowerCase().includes(query),
        );
      if (!inTitle && !inSummary && !inDomain && !inByline && !inUrl && !inViolations) {
        matches = false;
      }
    }
    if (matches && ruleFilter) {
      const hasRule = data.violations && data.violations.some((v) => v.rule.toUpperCase().includes(ruleFilter));
      if (!hasRule) matches = false;
    }
    if (matches && tierFilter) {
      const pub = getPublisher(data.domain);
      const hasTier =
        (data.badge && data.badge.toUpperCase().includes(tierFilter)) ||
        (pub && pub.tierBadge && pub.tierBadge.toUpperCase().includes(tierFilter));
      if (!hasTier) matches = false;
    }
    if (matches && verdictFilter) {
      const hasVerdict = data.badge && data.badge.toUpperCase().includes(verdictFilter);
      if (!hasVerdict) matches = false;
    }
    if (matches) matchingArticles.push(data);
  }

  const matchingRules = query
    ? RULE_CATALOG.filter(
        (r) =>
          r.code.toLowerCase().includes(query) ||
          r.name.toLowerCase().includes(query) ||
          r.domain.toLowerCase().includes(query),
      )
    : [];

  const matchingPublishers =
    query || tierFilter
      ? getAllPublishers().filter((p) => {
          if (query && !p.domain.toLowerCase().includes(query) && !p.title.toLowerCase().includes(query)) {
            return false;
          }
          if (tierFilter && !p.tierBadge.toUpperCase().includes(tierFilter)) {
            return false;
          }
          return true;
        })
      : [];

  const totalMatches = matchingArticles.length + matchingRules.length + matchingPublishers.length;

  if (banner) {
    banner.style.display = 'flex';
    const descParts = [];
    if (query) descParts.push(`"${escapeHtml(query)}"`);
    if (ruleFilter) descParts.push(`Rule: ${escapeHtml(ruleFilter)}`);
    if (tierFilter) descParts.push(`Tier: ${escapeHtml(tierFilter)}`);
    if (verdictFilter) descParts.push(`Verdict: ${escapeHtml(verdictFilter)}`);
    if (bannerText) bannerText.innerHTML = `Filter Active: <b>${descParts.join(' &bull; ') || 'All Items'}</b>`;
    if (bannerCount) bannerCount.textContent = `${totalMatches} Match${totalMatches === 1 ? '' : 'es'}`;
  }

  if (!drawer || !list) return;
  drawer.style.display = 'block';

  if (totalMatches === 0) {
    list.innerHTML = `
      <div class="ws-empty-card" style="padding:1rem; text-align:center; color:var(--text-muted); font-size:0.85rem;">
        🔍 No verified articles or rules matched your query &amp; filters.<br/>
        <button type="button" class="btn-secondary" style="margin-top:0.5rem; font-size:0.75rem;" data-clear-search="true">Clear All Filters</button>
      </div>
    `;
    return;
  }

  let html = '';
  if (matchingArticles.length > 0) {
    html += `<div style="font-size:0.72rem; color:var(--accent-cyan); font-weight:700; text-transform:uppercase; margin-top:0.25rem;">📰 Matching Articles (${matchingArticles.length})</div>`;
    html += matchingArticles
      .map((a) => {
        const viewerHref = safeHref(`viewer.html?q=${encodeURIComponent(a.content_sha256 || a.url)}`, {
          allowRelative: true,
        });
        const historyHref = safeHref(`history.html?url=${encodeURIComponent(a.url)}`, { allowRelative: true });
        return `
          <div style="background:var(--bg-secondary); border:1px solid var(--border); border-radius:6px; padding:0.65rem 0.85rem; display:flex; justify-content:space-between; align-items:center; gap:0.75rem;" class="search-result-row">
            <div style="flex:1; min-width:0;">
              <div style="display:flex; align-items:center; gap:0.4rem; margin-bottom:0.2rem; flex-wrap:wrap;">
                <span class="badge" style="background:rgba(255,255,255,0.05); color:${a.badgeColor}; border:1px solid ${a.badgeColor}; font-size:0.68rem;">${escapeHtml(a.badge.split(' • ')[0])}</span>
                <span style="font-size:0.72rem; color:var(--text-dim); font-family:var(--font-mono);">${escapeHtml(a.domain)}</span>
              </div>
              <div style="font-weight:600; color:#fff; font-size:0.85rem; text-overflow:ellipsis; overflow:hidden; white-space:nowrap;">${escapeHtml(a.title)}</div>
              ${
                a.violations && a.violations.length > 0
                  ? `<div style="display:flex; gap:0.35rem; margin-top:0.3rem; flex-wrap:wrap;">${a.violations
                      .map(
                        (v) =>
                          `<span style="font-size:0.68rem; font-family:var(--font-mono); color:var(--accent-rose); background:rgba(244,63,94,0.1); padding:0.1rem 0.35rem; border-radius:3px;">${escapeHtml(v.rule.split(' ')[0])}</span>`,
                      )
                      .join('')}</div>`
                  : ''
              }
            </div>
            <div style="display:flex; align-items:center; gap:0.35rem; flex-wrap:wrap;">
              <button type="button" class="btn-secondary" style="font-size:0.72rem; padding:0.25rem 0.5rem;" data-pin-type="article" data-pin-title="${escapeAttr(a.title)}" data-pin-target="${escapeAttr(a.url)}" title="Pin article">📌 Pin</button>
              <a href="${escapeAttr(viewerHref)}" target="_blank" rel="noopener" class="btn-secondary" style="font-size:0.72rem; padding:0.25rem 0.5rem; text-decoration:none;" title="Open in Standalone Report Viewer">🔗 Viewer ↗</a>
              <a href="${escapeAttr(historyHref)}" target="_blank" rel="noopener" class="btn-secondary" style="font-size:0.72rem; padding:0.25rem 0.5rem; text-decoration:none;" title="View Temporal History & Diff">📜 History ↗</a>
              <button type="button" class="btn-secondary" style="font-size:0.72rem; padding:0.25rem 0.5rem; color:var(--accent-cyan);" data-dossier-domain="${escapeAttr(a.domain)}">🏛️ Dossier</button>
              <button type="button" class="btn-primary" style="font-size:0.75rem; padding:0.25rem 0.6rem;" data-select-article-url="${escapeAttr(a.url)}">🔬 Inspect</button>
            </div>
          </div>
        `;
      })
      .join('');
  }

  if (matchingRules.length > 0) {
    html += `<div style="font-size:0.72rem; color:var(--accent-purple); font-weight:700; text-transform:uppercase; margin-top:0.65rem;">⚖️ Taxonomy Rules (${matchingRules.length})</div>`;
    html += matchingRules
      .map(
        (r) => `
          <div style="background:var(--bg-secondary); border:1px solid var(--border); border-radius:6px; padding:0.65rem 0.85rem; display:flex; justify-content:space-between; align-items:center; gap:0.75rem;">
            <div>
              <div style="display:flex; align-items:center; gap:0.4rem;">
                <b style="color:var(--accent-purple); font-family:var(--font-mono); font-size:0.82rem;">${escapeHtml(r.code)}</b>
                <span class="badge" style="font-size:0.65rem; background:#7f1d1d; color:#f87171;">${escapeHtml(r.sev)}</span>
                <span style="color:#fff; font-size:0.82rem; font-weight:600;">${escapeHtml(r.name)}</span>
              </div>
              <div style="font-size:0.72rem; color:var(--text-dim); margin-top:0.15rem;">Category: <code>${escapeHtml(r.domain)}</code></div>
            </div>
            <button type="button" class="btn-secondary" style="font-size:0.75rem; padding:0.25rem 0.6rem;" data-select-rule="${escapeAttr(r.code)}">Filter by Rule</button>
          </div>
        `,
      )
      .join('');
  }

  if (matchingPublishers.length > 0) {
    html += `<div style="font-size:0.72rem; color:var(--accent-green); font-weight:700; text-transform:uppercase; margin-top:0.65rem;">🏛️ Publisher Dossiers (${matchingPublishers.length})</div>`;
    html += matchingPublishers
      .map(
        (p) => `
          <div style="background:var(--bg-secondary); border:1px solid var(--border); border-radius:6px; padding:0.65rem 0.85rem; display:flex; justify-content:space-between; align-items:center; gap:0.75rem;">
            <div>
              <b style="color:#fff; font-size:0.85rem;">${escapeHtml(p.domain)}</b>
              <div style="font-size:0.72rem; color:var(--text-dim);">${escapeHtml(p.title)} &bull; <span style="color:${p.tierColor};">${escapeHtml(p.tierBadge)}</span></div>
            </div>
            <button type="button" class="btn-secondary" style="font-size:0.75rem; padding:0.25rem 0.6rem; color:var(--accent-cyan);" data-dossier-domain="${escapeAttr(p.domain)}">View Dossier ↗</button>
          </div>
        `,
      )
      .join('');
  }

  list.innerHTML = html;
}

export function selectSearchResultArticle(url) {
  const qInput = document.getElementById('query');
  if (qInput) qInput.value = url;
  evaluateSource(url);
  closeSearchDrawer();
  showToast(`Loaded article: ${url}`, 'info');
}

export function applyRuleFilter(ruleCode) {
  if (!ruleCode) return;
  if (window.CredenceWS && window.CredenceWS.switchTab) {
    window.CredenceWS.switchTab('search');
  }
  const qInput = document.getElementById('query');
  if (qInput) qInput.value = '';
  const clearBtn = document.getElementById('btn-clear-search');
  if (clearBtn) clearBtn.style.display = 'none';
  const sel = document.getElementById('filter-rule');
  if (sel) sel.value = ruleCode;
  applyCriteriaFilters();
  showToast(`Filtered articles for rule: ${ruleCode}`, 'info');
}

export function applyQuickFilter(type, val) {
  if (type === 'rule') {
    const rSelect = document.getElementById('filter-rule');
    if (rSelect) rSelect.value = val;
  } else if (type === 'verdict') {
    const vSelect = document.getElementById('filter-verdict');
    if (vSelect) vSelect.value = val;
  } else if (type === 'tier') {
    const tSelect = document.getElementById('filter-tier');
    if (tSelect) tSelect.value = val;
  }
  applyCriteriaFilters();
}

export function filterSearchByDomain(domain) {
  if (!domain) return;
  if (window.CredenceWS && window.CredenceWS.switchTab) {
    window.CredenceWS.switchTab('search');
  }
  const qInput = document.getElementById('query');
  if (qInput) qInput.value = domain;
  const clearBtn = document.getElementById('btn-clear-search');
  if (clearBtn) clearBtn.style.display = 'block';
  performMultiCriteriaSearch(true);
  showToast(`Filtered search for all audits from ${domain}`, 'info');
}

export function searchByAuthor(authorName) {
  const qInput = document.getElementById('query');
  if (qInput) qInput.value = authorName;
  performMultiCriteriaSearch(true);
  showToast(`Searching for reports by: ${authorName}`, 'info');
}
