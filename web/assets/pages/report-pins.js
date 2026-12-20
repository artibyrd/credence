/**
 * Credence Report — Pinned Items Manager (localStorage-backed, XSS-safe)
 *
 * Uses button elements with data-* attributes and delegated click handlers
 * instead of inline onclick or javascript: hrefs.
 */

import { showToast } from '../credence-workstation.js';
import { escapeHtml, escapeAttr } from './dom-safety.js';

export function getPinnedSources() {
  try {
    const stored = localStorage.getItem('credence_pinned_sources');
    if (stored) {
      const parsed = JSON.parse(stored);
      if (Array.isArray(parsed)) return parsed;
    }
  } catch (_) {}
  return [];
}

function savePinnedSources(sources) {
  try {
    localStorage.setItem('credence_pinned_sources', JSON.stringify(sources));
  } catch (_) {}
  syncAllPinStates();
}

export function isItemPinned(type, target) {
  const sources = getPinnedSources();
  return sources.some((s) => s && s.type === type && (s.target === target || s.name === target));
}

export function togglePinItem(type, name, target, note = '') {
  const sources = getPinnedSources();
  const existingIdx = sources.findIndex((s) => s && s.type === type && (s.target === target || s.name === target));
  if (existingIdx !== -1) {
    const removed = sources.splice(existingIdx, 1);
    savePinnedSources(sources);
    showToast(`Unpinned ${type}: ${(removed[0] && removed[0].name) || name}`, 'info');
  } else {
    sources.unshift({ type, name, target, note: note || 'Pinned Item' });
    savePinnedSources(sources);
    showToast(`Pinned ${type}: ${name}`, 'success');
  }
  syncAllPinStates();
}

export function unpinSource(idx) {
  const sources = getPinnedSources();
  if (idx >= 0 && idx < sources.length) {
    const removed = sources.splice(idx, 1);
    savePinnedSources(sources);
    showToast(`Unpinned ${(removed[0] && removed[0].name) || 'item'}`, 'info');
    syncAllPinStates();
  }
}

export function syncAllPinStates() {
  renderPinnedSources();
  if (typeof window.renderSelectionHub === 'function') {
    const activeChip = document.querySelector('.active-chip');
    const cat = activeChip ? activeChip.id.replace('chip-cat-', '').toUpperCase() : 'ALL';
    window.renderSelectionHub(cat);
  }
  if (typeof window.renderPublishersCatalog === 'function') {
    const filterInput = document.getElementById('publishers-filter-input');
    window.renderPublishersCatalog(filterInput ? filterInput.value : '');
  }
  updateInspPinBtn();
  updateDossierPinBtn();
  if (window.currentDomain && typeof window.renderDossierDom === 'function') {
    const detBox = document.getElementById('publisher-detail-container');
    if (detBox && detBox.style.display !== 'none') {
      window.renderDossierDom(window.currentDomain);
    }
  }
}

export function renderPinnedSources() {
  const container = document.getElementById('pinned-sources-container');
  if (!container) return;
  const sources = getPinnedSources();
  if (sources.length === 0) {
    container.innerHTML = `
      <div style="font-size:0.75rem; color:var(--text-dim); padding:0.45rem 0.5rem; text-align:center; background:rgba(0,0,0,0.2); border:1px dashed var(--border); border-radius:4px; line-height:1.4;">
        No pinned items.<br>
        <span style="font-size:0.68rem; color:var(--text-muted);">Pin articles or sources below to monitor.</span>
      </div>
    `;
    return;
  }

  container.innerHTML = sources
    .map((s, idx) => {
      const safeType = String((s && s.type) || 'article');
      const safeName = String((s && s.name) || '');
      const safeTarget = String((s && s.target) || '');
      const icon = safeType === 'domain' || safeType === 'publisher' ? '🏛️' : safeType === 'author' ? '✍️' : '📄';
      return `
        <div class="pinned-source-item" style="display:flex; justify-content:space-between; align-items:center; background:rgba(0,0,0,0.25); border:1px solid var(--border); border-radius:4px; padding:0.25rem 0.45rem; margin-bottom:0.25rem;">
          <button type="button" class="pinned-link" data-pin-open-type="${escapeAttr(safeType)}" data-pin-open-target="${escapeAttr(safeTarget)}" data-pin-open-name="${escapeAttr(safeName)}" title="${escapeAttr(`${safeType.toUpperCase()}: ${safeName} (${safeTarget})`)}" style="background:none; border:none; cursor:pointer; text-align:left; color:var(--text); font-size:0.78rem; display:flex; align-items:center; gap:0.35rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; flex:1; padding:0;">
            <span>${icon}</span>
            <span style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${escapeHtml(safeName)}</span>
          </button>
          <button type="button" class="btn-unpin" data-unpin-idx="${Number(idx)}" title="Unpin item" style="background:none; border:none; color:var(--text-dim); cursor:pointer; font-size:0.85rem; padding:0 0.25rem;">×</button>
        </div>
      `;
    })
    .join('');
}

export function togglePinCurrentAudit() {
  if (!window.currentAudit || window.currentAudit.isUnaudited) return;
  togglePinItem('article', window.currentAudit.title, window.currentAudit.url);
}

export function updateInspPinBtn() {
  const btn = document.getElementById('insp-pin-btn');
  if (!btn || !window.currentAudit) return;
  const isPinned = isItemPinned('article', window.currentAudit.url);
  btn.textContent = isPinned ? '📍 Pinned' : '📌 Pin';
  btn.style.background = isPinned ? 'rgba(56,189,248,0.2)' : '';
  btn.style.color = isPinned ? '#7dd3fc' : '';
  btn.style.borderColor = isPinned ? '#38bdf8' : '';
}

export function togglePinDossierDomain() {
  if (!window.currentDomain) return;
  togglePinItem('domain', window.currentDomain, window.currentDomain);
}

export function updateDossierPinBtn() {
  const btn = document.getElementById('dossier-pin-btn');
  if (!btn || !window.currentDomain) return;
  const isPinned = isItemPinned('domain', window.currentDomain);
  btn.textContent = isPinned ? '📍 Pinned' : '📌 Pin';
  btn.style.background = isPinned ? 'rgba(34,197,94,0.2)' : '';
  btn.style.color = isPinned ? '#86efac' : '';
  btn.style.borderColor = isPinned ? '#22c55e' : '';
}
