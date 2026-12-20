/**
 * Credence Report — Page Entrypoint & Delegated Event Controller
 *
 * Orchestrates zero-mock catalog loading, workstation tab lifecycle, URL/hash routing,
 * keyboard shortcuts, and XSS-safe delegated DOM event handlers for credence.report/index.html.
 */

import { initWorkstation, openInfoModal, showToast } from '../credence-workstation.js';
import { getAllPublishers, loadCatalogReports } from './report-catalog.js';
import {
  isItemPinned,
  renderPinnedSources,
  syncAllPinStates,
  togglePinCurrentAudit,
  togglePinDossierDomain,
  togglePinItem,
  unpinSource,
  updateDossierPinBtn,
  updateInspPinBtn,
} from './report-pins.js';
import {
  cycleLensMode,
  setLensMode,
  verifyCurrentReportCrypto,
} from './report-crypto.js';
import { evaluateSource } from './report-inspector.js';
import {
  filterSelectionHub,
  loadRandomAudit,
  renderLandingHighlights,
  renderSelectionHub,
  showDiscoveryHub,
  updateCategoryCounts,
} from './report-browse.js';
import {
  applyCriteriaFilters,
  applyQuickFilter,
  applyRuleFilter,
  clearSearchAndFilters,
  closeSearchDrawer,
  filterSearchByDomain,
  handleSearchFocus,
  handleSearchInput,
  handleSearchSubmit,
  performMultiCriteriaSearch,
  searchByAuthor,
  selectSearchResultArticle,
} from './report-search.js';
import {
  closePublisherDetail,
  filterDossierArticles,
  filterPublishersCatalog,
  renderDossierTable,
  renderPublishersCatalog,
  setDossierFilterCategory,
  sortDossierTable,
  switchBrowseSubview,
  syncLivePublisherStats,
  viewSourceDossier,
} from './report-publishers.js';
import {
  filterDciTable,
  refreshSifterStream,
  renderDciTable,
  renderSifterStream,
  sortDciTable,
} from './report-dci-sifter.js';

function handleInspectorBack() {
  if (window.history.length > 1) {
    window.history.back();
  } else if (window.lastViewedDomain || window.currentDomain) {
    viewSourceDossier(window.lastViewedDomain || window.currentDomain, true);
  } else if (window.CredenceWS && window.CredenceWS.switchTab) {
    window.CredenceWS.switchTab('search', true);
  }
}

function renderDossierDom(domain) {
  if (domain) viewSourceDossier(domain);
}

function handleDelegatedClick(event) {
  const target = event.target instanceof Element ? event.target : null;
  if (!target) return;

  const unpinBtn = target.closest('[data-unpin-idx]');
  if (unpinBtn) {
    const idx = Number(unpinBtn.getAttribute('data-unpin-idx'));
    if (Number.isInteger(idx)) unpinSource(idx);
    return;
  }

  const pinOpenBtn = target.closest('[data-pin-open-target]');
  if (pinOpenBtn) {
    const type = pinOpenBtn.getAttribute('data-pin-open-type') || 'article';
    const tgt = pinOpenBtn.getAttribute('data-pin-open-target') || '';
    const name = pinOpenBtn.getAttribute('data-pin-open-name') || tgt;
    if (type === 'domain' || type === 'publisher') {
      viewSourceDossier(tgt);
    } else if (type === 'author') {
      searchByAuthor(name);
    } else {
      evaluateSource(tgt, true);
    }
    return;
  }

  const pinToggleBtn = target.closest('[data-pin-type]');
  if (pinToggleBtn) {
    event.stopPropagation();
    const type = pinToggleBtn.getAttribute('data-pin-type') || 'article';
    const title = pinToggleBtn.getAttribute('data-pin-title') || '';
    const tgt = pinToggleBtn.getAttribute('data-pin-target') || '';
    togglePinItem(type, title, tgt);
    return;
  }

  const clearBtn = target.closest('[data-clear-search]');
  if (clearBtn) {
    clearSearchAndFilters();
    return;
  }

  const ruleBtn = target.closest('[data-select-rule]');
  if (ruleBtn) {
    const code = ruleBtn.getAttribute('data-select-rule');
    if (code) applyRuleFilter(code);
    return;
  }

  const filterDomBtn = target.closest('[data-filter-domain]');
  if (filterDomBtn) {
    event.stopPropagation();
    const dom = filterDomBtn.getAttribute('data-filter-domain');
    if (dom) filterSearchByDomain(dom);
    return;
  }

  const dossierBtn = target.closest('[data-dossier-domain]');
  if (dossierBtn) {
    event.stopPropagation();
    const dom = dossierBtn.getAttribute('data-dossier-domain');
    if (dom) viewSourceDossier(dom, true);
    return;
  }

  const selectArticleBtn = target.closest('[data-select-article-url]');
  if (selectArticleBtn) {
    event.stopPropagation();
    const url = selectArticleBtn.getAttribute('data-select-article-url');
    if (url) selectSearchResultArticle(url);
    return;
  }

  const inspectEl = target.closest('[data-inspect-url]');
  if (inspectEl) {
    if (target.closest('a[href]')) return;
    const url = inspectEl.getAttribute('data-inspect-url');
    if (url) evaluateSource(url, true);
  }
}

function handleLocationRouting() {
  const hash = (window.location.hash || '').replace(/^#/, '').trim();
  const urlParams = new URLSearchParams(window.location.search);

  if (hash) {
    if (hash.startsWith('analytics/') || hash.startsWith('dossier/') || hash.startsWith('publisher/')) {
      const domain = decodeURIComponent(hash.split('/')[1] || '');
      if (domain) {
        viewSourceDossier(domain, false);
        return;
      }
    } else if (hash.startsWith('report/') || hash.startsWith('inspect/') || hash.startsWith('audit/')) {
      const rawTarget = hash.substring(hash.indexOf('/') + 1);
      if (rawTarget) {
        let decoded = rawTarget;
        try {
          decoded = decodeURIComponent(rawTarget);
        } catch (_) {}
        if (window.CredenceWS && window.CredenceWS.switchTab) {
          window.CredenceWS.switchTab('search', false);
        }
        evaluateSource(decoded, false);
        return;
      }
    } else if (hash === 'browse' || hash.startsWith('browse/')) {
      if (window.CredenceWS && window.CredenceWS.switchTab) window.CredenceWS.switchTab('browse');
      if (hash === 'browse/publishers' || hash === 'browse/sources') {
        switchBrowseSubview('sources');
      } else {
        switchBrowseSubview('articles');
      }
      return;
    } else if (hash === 'dci' || hash.startsWith('leaderboard') || hash.startsWith('honor-roll')) {
      if (window.CredenceWS && window.CredenceWS.switchTab) window.CredenceWS.switchTab('dci');
      return;
    } else if (hash === 'sifter' || hash.startsWith('stream')) {
      if (window.CredenceWS && window.CredenceWS.switchTab) window.CredenceWS.switchTab('sifter');
      return;
    } else if (hash === 'search' || hash.startsWith('search?')) {
      if (window.CredenceWS && window.CredenceWS.switchTab) window.CredenceWS.switchTab('search');
      const prompt = document.getElementById('search-landing-prompt');
      const card = document.getElementById('inspector-forensic-card');
      if (prompt) prompt.style.display = 'flex';
      if (card) card.style.display = 'none';
      if (hash.includes('?')) {
        const hParams = new URLSearchParams(hash.substring(hash.indexOf('?') + 1));
        const q = hParams.get('q') || hParams.get('query');
        if (q) {
          const qInput = document.getElementById('query');
          if (qInput) qInput.value = q;
          performMultiCriteriaSearch(true);
        }
      }
      return;
    } else if (hash.startsWith('rule/')) {
      const ruleCode = hash.split('/')[1];
      applyRuleFilter(ruleCode);
      return;
    }
  }

  const incomingRule = urlParams.get('rule');
  const incomingUrl = urlParams.get('url');
  const incomingQuery = urlParams.get('query') || urlParams.get('subject');
  const incomingDomain = urlParams.get('domain');
  const incomingTab = urlParams.get('tab');

  if (incomingTab && window.CredenceWS && window.CredenceWS.switchTab) {
    window.CredenceWS.switchTab(incomingTab);
  }

  if (incomingDomain) {
    viewSourceDossier(incomingDomain);
  } else if (incomingRule) {
    applyRuleFilter(incomingRule);
  } else if (incomingQuery) {
    if (window.CredenceWS && window.CredenceWS.switchTab) window.CredenceWS.switchTab('search');
    const qInput = document.getElementById('query');
    if (qInput) qInput.value = incomingQuery;
    performMultiCriteriaSearch(true);
  } else if (incomingUrl) {
    evaluateSource(incomingUrl);
  } else {
    showDiscoveryHub();
  }
}

// Expose window callbacks expected by static HTML controls and governance suites
Object.assign(window, {
  currentAudit: null,
  currentDomain: '',
  isItemPinned,
  togglePinItem,
  unpinSource,
  syncAllPinStates,
  renderPinnedSources,
  searchByAuthor,
  togglePinCurrentAudit,
  updateInspPinBtn,
  togglePinDossierDomain,
  updateDossierPinBtn,
  setLensMode,
  cycleLensMode,
  verifyCurrentReportCrypto,
  runCryptoVerification: verifyCurrentReportCrypto,
  loadRandomAudit,
  showDiscoveryHub,
  updateCategoryCounts,
  filterSelectionHub,
  renderSelectionHub,
  evaluateSource,
  handleInspectorBack,
  renderDossierDom,
  syncLivePublisherStats,
  switchBrowseSubview,
  renderPublishersCatalog,
  filterPublishersCatalog,
  closePublisherDetail,
  sortDossierTable,
  filterDossierArticles,
  setDossierFilterCategory,
  renderDossierTable,
  viewSourceDossier,
  filterSearchByDomain,
  filterByDomain: filterSearchByDomain,
  sortDciTable,
  renderDciTable,
  filterDciTable,
  handleSearchFocus,
  handleSearchInput,
  closeSearchDrawer,
  applyCriteriaFilters,
  clearSearchAndFilters,
  handleSearchSubmit,
  performMultiCriteriaSearch,
  selectSearchResultArticle,
  selectSearchResultRule: applyRuleFilter,
  applyRuleFilter,
  applyQuickFilter,
  renderSifterStream,
  refreshSifterStream,
  handleLocationRouting,
  showToast,
  openInfoModal,
});

function bindStaticListeners() {
  document.addEventListener('click', handleDelegatedClick);

  const inspDomTag = document.getElementById('insp-domain-tag');
  if (inspDomTag) {
    inspDomTag.addEventListener('click', () => {
      if (window.currentDomain) viewSourceDossier(window.currentDomain);
    });
  }
  const inspDossierBtn = document.getElementById('insp-surface-dossier-btn');
  if (inspDossierBtn) {
    inspDossierBtn.addEventListener('click', () => {
      if (window.currentDomain) viewSourceDossier(window.currentDomain);
    });
  }
  const dossierFilterBtn = document.getElementById('btn-dossier-search-filter');
  if (dossierFilterBtn) {
    dossierFilterBtn.addEventListener('click', () => {
      if (window.currentDomain) filterSearchByDomain(window.currentDomain);
    });
  }

  window.addEventListener('hashchange', handleLocationRouting);
  window.addEventListener('keydown', (e) => {
    const tag = document.activeElement ? document.activeElement.tagName : '';
    if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) return;
    if (e.key.toLowerCase() === 'v') {
      cycleLensMode();
    } else if (e.key.toLowerCase() === 'r') {
      loadRandomAudit();
    }
  });
}

async function initReportWorkstation() {
  bindStaticListeners();
  initWorkstation({
    defaultTab: 'search',
    onTabChange: (tab) => {
      if (tab === 'browse') {
        renderSelectionHub('ALL');
      } else if (tab === 'dossier') {
        const pubs = getAllPublishers();
        const dom = window.currentDomain || (pubs[0] ? pubs[0].domain : '');
        if (dom) viewSourceDossier(dom);
      } else if (tab === 'dci') {
        renderDciTable();
      } else if (tab === 'sifter') {
        void renderSifterStream();
      }
    },
  });

  renderPinnedSources();
  window._catalogReportsReady = loadCatalogReports();
  await window._catalogReportsReady;

  renderLandingHighlights();
  renderSelectionHub('ALL');
  renderPublishersCatalog();
  renderDciTable();
  void renderSifterStream();
  handleLocationRouting();
}

if (document.readyState === 'loading') {
  window.addEventListener('DOMContentLoaded', () => {
    void initReportWorkstation();
  });
} else {
  void initReportWorkstation();
}
