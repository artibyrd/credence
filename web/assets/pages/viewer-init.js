/**
 * Credence Report Viewer — Page Entrypoint, Routing & Interactive Controls
 *
 * Orchestrates zero-mock corpus fetching, view mode switching, discovery drawer,
 * URL/hash routing, and delegated DOM listeners for credence.report/viewer.html.
 */

import '../credence-workstation.js';
import { escapeHtml, escapeAttr } from './dom-safety.js';
import {
  decodeBase64UrlUtf8,
  fetchDynamicCorpus,
  fetchLiveCorpus,
  fetchReportByHashOrUrl,
  fetchStaticCorpus,
  findCorpusReport,
  getApiBaseUrl,
  getDynamicCorpus,
  getQueryParam,
  prependToCorpus,
  showToast,
} from './viewer-catalog.js';
import {
  copyBadgeSnippet,
  copyCurlSnippet,
  copyJsonAttestation,
  copyMarkdownSummary,
  filterFindings,
  inspectFinding,
  renderEmptyState,
  renderReport,
  renderUnauditedState,
  searchFindings,
  toggleJsonMinify,
} from './viewer-render.js';
import {
  exportPublisherData,
  loadPublisherAnalytics,
  renderPublisherQuickPills,
} from './viewer-publisher.js';

export function setViewMode(mode) {
  document.querySelectorAll('.mode-btn').forEach((b) => b.classList.remove('active'));
  const btn = document.getElementById(`btn-mode-${mode}`);
  if (btn) btn.classList.add('active');

  const vHuman = document.getElementById('view-human');
  const vCompact = document.getElementById('view-compact');
  const vRaw = document.getElementById('view-raw');
  if (vHuman) vHuman.style.display = mode === 'human' ? 'block' : 'none';
  if (vCompact) vCompact.style.display = mode === 'compact' ? 'block' : 'none';
  if (vRaw) vRaw.style.display = mode === 'raw' ? 'block' : 'none';

  const url = new URL(window.location.href);
  url.searchParams.set('view', mode);
  window.history.replaceState({}, '', url);
}

export function toggleFindingsView(mode) {
  const cardsView = document.getElementById('findings-cards-view');
  const readerView = document.getElementById('findings-reader-view');
  const btnCards = document.getElementById('findings-toggle-cards');
  const btnReader = document.getElementById('findings-toggle-reader');

  const isReader = mode === 'reader';
  if (cardsView) cardsView.classList.toggle('active', !isReader);
  if (readerView) readerView.classList.toggle('active', isReader);
  if (btnCards) btnCards.classList.toggle('active', !isReader);
  if (btnReader) btnReader.classList.toggle('active', isReader);
}

export function switchTab(tabId, subView) {
  let targetTabId = tabId;
  if (tabId === 'tab-reader') {
    targetTabId = 'tab-findings';
    toggleFindingsView('reader');
  } else if (tabId === 'tab-export') {
    targetTabId = 'tab-crypto';
  } else if (tabId === 'tab-findings' && subView === 'reader') {
    toggleFindingsView('reader');
  } else if (tabId === 'tab-findings' && !subView) {
    toggleFindingsView('cards');
  }

  document.querySelectorAll('.tab-pane').forEach((el) => el.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach((el) => el.classList.remove('active'));

  const target = document.getElementById(targetTabId);
  if (target) target.classList.add('active');

  const btn = Array.from(document.querySelectorAll('.tab-btn')).find((b) => {
    const oc = b.getAttribute('onclick') || '';
    const dataTab = b.getAttribute('data-tab-target') || '';
    return dataTab === targetTabId || oc.includes(`'${targetTabId}'`) || oc.includes(`"${targetTabId}"`);
  });
  if (btn) btn.classList.add('active');
}

export function closeDiscoveryDrawer() {
  const drawer = document.getElementById('discovery-drawer');
  if (drawer) drawer.classList.remove('open');
  document.querySelectorAll('.discover-pill').forEach((p) => p.classList.remove('active'));
}

export function toggleDiscoveryDrawer(category) {
  const drawer = document.getElementById('discovery-drawer');
  const titleEl = document.getElementById('drawer-category-title');
  const gridEl = document.getElementById('drawer-grid');
  if (!drawer || !titleEl || !gridEl) return;

  document.querySelectorAll('.discover-pill').forEach((p) => p.classList.remove('active'));
  const pill = document.getElementById(`pill-${category}`);
  if (pill) pill.classList.add('active');

  const corpus = getDynamicCorpus();
  let filtered = [];
  let catTitle = '';
  if (category === 'recent') {
    filtered = [...corpus];
    catTitle = '⏱️ Recent Epistemic Audits Stream';
  } else if (category === 'best') {
    filtered = corpus.filter((c) => c.category === 'best' || (typeof c.suspicion_score === 'number' && c.suspicion_score <= 15.0));
    catTitle = '🛡️ Highest Integrity & Cleanest Audits (0–15 Score)';
  } else if (category === 'worst') {
    filtered = corpus.filter((c) => c.category === 'worst' || (typeof c.suspicion_score === 'number' && c.suspicion_score >= 60.0));
    catTitle = '🛑 Highly Flagged Deceptive & Fallacious Content (60+ Score)';
  } else if (category === 'satire') {
    filtered = corpus.filter((c) => Boolean(c.is_satire));
    catTitle = "🎭 Legitimate Satire & Parody Showcase (Poe's Law)";
  }

  titleEl.textContent = catTitle;
  if (filtered.length === 0) {
    gridEl.innerHTML = `
      <div class="ws-empty-card" style="grid-column: 1 / -1; padding: 1.25rem; text-align: center; color: var(--text-muted);">
        No audited reports found in this category.
      </div>
    `;
  } else {
    gridEl.innerHTML = filtered
      .map((item) => {
        const score = typeof item.suspicion_score === 'number' ? item.suspicion_score : 0.0;
        const scoreClass = item.is_satire
          ? 'satire'
          : score <= 15
            ? 'clean'
            : score <= 40
              ? 'low_suspicion'
              : score <= 70
                ? 'suspicious'
                : 'deceptive';
        const badgeLabel = item.is_satire ? 'SATIRE' : score <= 15 ? 'CLEAN' : item.classification || 'AUDITED';
        const sha = item.content_sha256 || item.id || item.url || '';
        return `
          <div class="drawer-card" data-sha="${escapeAttr(sha)}">
            <div class="drawer-card-top">
              <span class="badge ${scoreClass}">${escapeHtml(badgeLabel)}</span>
              <span class="drawer-score ${scoreClass}">${score.toFixed(1)}</span>
            </div>
            <div class="drawer-title-text">${escapeHtml(item.title || String(sha).slice(0, 30))}</div>
            <div class="drawer-url">${escapeHtml(item.url || '')}</div>
          </div>
        `;
      })
      .join('');
  }

  drawer.classList.add('open');
}

export function loadRandomReport() {
  const corpus = getDynamicCorpus();
  if (corpus.length === 0) {
    showToast('No audited reports available in corpus.');
    return;
  }
  const chosen = corpus[Math.floor(Math.random() * corpus.length)];
  const sha = chosen.content_sha256 || chosen.url || chosen.id;
  void loadReportByHash(sha);
  showToast(`Loaded random audit: ${chosen.title || sha}`);
}

let pendingLiveCorpusPromise = null;

export async function loadReportByHash(hash) {
  closeDiscoveryDrawer();
  const hashStr = String(hash || '').trim();
  if (!hashStr) return;

  let matched = await fetchReportByHashOrUrl(hashStr);
  if (!matched && pendingLiveCorpusPromise) {
    await pendingLiveCorpusPromise;
    matched = findCorpusReport(hashStr);
  }
  if (matched) {
    const queryId = matched.content_sha256 || matched.url || matched.id || hashStr;
    const hq = document.getElementById('header-query');
    if (hq) hq.value = queryId;
    renderReport(matched);
    const url = new URL(window.location.href);
    url.searchParams.set('q', queryId);
    window.history.replaceState({}, '', url);
    return;
  }

  renderUnauditedState(hashStr);
}

export async function inspectAuditFromInput() {
  const hq = document.getElementById('header-query');
  const q = hq ? hq.value.trim() : '';
  if (!q) return;

  if (q.startsWith('http://') || q.startsWith('https://')) {
    const match = findCorpusReport(q);
    if (match && match.violations) {
      await loadReportByHash(match.content_sha256 || match.url || match.id);
      return;
    }

    showToast('🔍 Triggering on-demand live epistemic audit');
    const apiBase = getApiBaseUrl();
    try {
      const res = await fetch(`${apiBase}/api/audit?url=${encodeURIComponent(q)}`, { method: 'POST' });
      if (res.ok) {
        const report = await res.json();
        prependToCorpus(report);
        renderReport(report);
        const url = new URL(window.location.href);
        url.searchParams.set('q', report.content_sha256 || report.url || q);
        window.history.replaceState({}, '', url);
        showToast('✅ Live audit completed!');
        return;
      }
      const errData = await res.json().catch(() => ({}));
      showToast(`Audit failed: ${errData.error || res.statusText}`);
    } catch (err) {
      showToast(`Audit error: ${err && err.message ? err.message : String(err)}`);
    }
  }

  await loadReportByHash(q);
}

export function checkUrlHashData() {
  const hash = (window.location.hash || '').replace(/^#/, '').trim();
  if (!hash.startsWith('data=')) return false;
  const encoded = hash.slice('data='.length).trim();
  if (!encoded) return false;
  try {
    const decodedText = decodeBase64UrlUtf8(encoded);
    const parsed = JSON.parse(decodedText);
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      renderReport(parsed);
      return true;
    }
  } catch (err) {
    console.warn('Invalid #data= payload:', err);
  }
  return false;
}

export async function handleLocationRouting() {
  const hash = (window.location.hash || '').replace(/^#/, '').trim();
  const q = getQueryParam('q') || getQueryParam('url');
  const domainParam = getQueryParam('domain');
  const tabParam = getQueryParam('tab');

  if (hash) {
    if (hash.startsWith('data=')) {
      if (checkUrlHashData()) return;
    } else if (
      hash.startsWith('analytics/') ||
      hash.startsWith('trends/') ||
      hash.startsWith('publisher/') ||
      hash.startsWith('dossier/')
    ) {
      const domain = decodeURIComponent(hash.split('/')[1] || '');
      if (domain) {
        await loadPublisherAnalytics(domain, switchTab);
        return;
      }
    } else if (hash.startsWith('report/') || hash.startsWith('inspect/') || hash.startsWith('audit/')) {
      const target = hash.substring(hash.indexOf('/') + 1);
      if (target) {
        let decoded = target;
        try {
          decoded = decodeURIComponent(target);
        } catch (_) {}
        await loadReportByHash(decoded);
        return;
      }
    } else if (hash === 'publisher' || hash === 'trends' || hash === 'tab-publisher') {
      switchTab('tab-publisher');
      return;
    } else if (hash === 'findings' || hash === 'reader' || hash === 'tab-findings') {
      switchTab('tab-findings');
      return;
    } else if (hash === 'crypto' || hash === 'proof' || hash === 'tab-crypto') {
      switchTab('tab-crypto');
      return;
    } else if (hash === 'overview' || hash === 'tab-overview') {
      switchTab('tab-overview');
      return;
    }
  }

  if (domainParam) {
    await loadPublisherAnalytics(domainParam, switchTab);
    return;
  }
  if (q) {
    await loadReportByHash(q);
    return;
  }
  if (tabParam) {
    const tabMap = {
      overview: 'tab-overview',
      findings: 'tab-findings',
      publisher: 'tab-publisher',
      trends: 'tab-publisher',
      crypto: 'tab-crypto',
      proof: 'tab-crypto',
    };
    switchTab(tabMap[tabParam] || tabParam);
    return;
  }

  renderEmptyState();
}

function handleViewerDelegatedClick(event) {
  const target = event.target instanceof Element ? event.target : null;
  if (!target) return;

  const drawerCard = target.closest('.drawer-card[data-sha]');
  if (drawerCard) {
    const sha = drawerCard.getAttribute('data-sha');
    if (sha) void loadReportByHash(sha);
    return;
  }

  const hlMark = target.closest('.hl-marker[data-finding-idx]');
  if (hlMark) {
    const idx = Number(hlMark.getAttribute('data-finding-idx'));
    if (Number.isInteger(idx)) inspectFinding(idx);
    return;
  }

  const pubPill = target.closest('[data-pub-domain]');
  if (pubPill) {
    const dom = pubPill.getAttribute('data-pub-domain');
    if (dom) void loadPublisherAnalytics(dom, switchTab);
  }
}

Object.assign(window, {
  getApiBaseUrl,
  fetchDynamicCorpus,
  checkUrlHashData,
  renderEmptyState,
  setViewMode,
  toggleFindingsView,
  switchTab,
  toggleDiscoveryDrawer,
  closeDiscoveryDrawer,
  loadRandomReport,
  loadReportByHash,
  inspectAuditFromInput,
  inspectFinding,
  filterFindings,
  searchFindings,
  copyMarkdownSummary,
  copyJsonAttestation,
  copyBadgeSnippet,
  copyCurlSnippet,
  toggleJsonMinify,
  loadPublisherAnalytics: (domain) => loadPublisherAnalytics(domain, switchTab),
  exportPublisherData,
  handleLocationRouting,
});

async function initViewer() {
  document.addEventListener('click', handleViewerDelegatedClick);

  const viewParam = getQueryParam('view') || 'human';
  if (viewParam === 'compact' || viewParam === 'raw') {
    setViewMode(viewParam);
  }

  // Load static ./reports.json first so requested reports route & verify immediately
  await fetchStaticCorpus();
  renderPublisherQuickPills();

  // Merge live /api/reports?limit=50 in the background with a 2.5s AbortController timeout
  pendingLiveCorpusPromise = fetchLiveCorpus(2500)
    .then((corpus) => {
      renderPublisherQuickPills();
      return corpus;
    })
    .finally(() => {
      pendingLiveCorpusPromise = null;
    });

  await handleLocationRouting();
  window.addEventListener('hashchange', () => {
    void handleLocationRouting();
  });
}

if (document.readyState === 'loading') {
  window.addEventListener('DOMContentLoaded', () => {
    void initViewer();
  });
} else {
  void initViewer();
}
