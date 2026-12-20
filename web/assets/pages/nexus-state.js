/**
 * Shared state and measured-or-null telemetry formatting primitives for Credence Nexus.
 * Pure zero-npm ES module.
 */

import { createEl } from './dom-safety.js';

export const nexusState = {
  wsController: null,
  liveTopologyData: null,
  liveNodeStats: null,
  liveNodeMerit: null,
  selectedNodeId: null,
  telemetryOnline: false,
  telemetryError: null,
  currentStudioModality: 'node',
  currentSnippetType: 'md',
  activeVerificationModalData: null,
};

export function isFiniteNumber(value) {
  return typeof value === 'number' && Number.isFinite(value);
}

export function formatPercent(value, decimals = 1, fallback = 'Unmeasured') {
  if (!isFiniteNumber(value)) {
    return fallback;
  }
  return `${value.toFixed(decimals)}%`;
}

export function formatMb(value, decimals = 0, fallback = 'Unmeasured') {
  if (!isFiniteNumber(value)) {
    return fallback;
  }
  return `${value.toFixed(decimals)} MB`;
}

export function formatDecimal(value, decimals = 2, fallback = 'Unmeasured') {
  if (!isFiniteNumber(value)) {
    return fallback;
  }
  return value.toFixed(decimals);
}

export function formatQualityOutOfTen(value, fallback = '—') {
  if (!isFiniteNumber(value)) {
    return fallback;
  }
  return `${(value * 10).toFixed(2)} / 10`;
}

export function formatSignatureStatus(value) {
  if (value === true) return 'Verified';
  if (value === false) return 'Unverified';
  return 'Unmeasured';
}

export function buildOfflineEmptyCard(
  heading = 'Node telemetry unreachable — retry or configure endpoint',
  detail = 'Live /api/mesh/health telemetry could not be reached. Nexus fails closed instead of rendering synthetic node metrics.',
  onRetry = null
) {
  const card = createEl('div', {
    className: 'ws-empty-card',
    style:
      'max-width:560px; margin:0 auto; padding:1.35rem 1.5rem; border:1px solid var(--border); ' +
      'border-radius:10px; background:var(--bg-secondary); color:var(--text-muted); text-align:center;',
  });

  card.appendChild(
    createEl(
      'div',
      { style: 'font-size:0.75rem; font-family:var(--font-mono); color:var(--accent-amber); margin-bottom:0.4rem; text-transform:uppercase; letter-spacing:0.06em;' },
      'OFFLINE · FAIL-CLOSED TELEMETRY'
    )
  );
  card.appendChild(
    createEl('div', { style: 'font-weight:700; color:#fff; font-size:0.98rem; margin-bottom:0.45rem;' }, heading)
  );
  card.appendChild(
    createEl('p', { style: 'font-size:0.82rem; line-height:1.5; margin:0 0 0.9rem 0; color:var(--text-muted);' }, detail)
  );

  if (typeof onRetry === 'function') {
    const actions = createEl('div', { style: 'display:flex; justify-content:center; gap:0.5rem; flex-wrap:wrap;' });
    const retryBtn = createEl(
      'button',
      { type: 'button', className: 'btn-primary', style: 'font-size:0.78rem; padding:0.35rem 0.85rem;' },
      '🔄 Retry Telemetry'
    );
    retryBtn.addEventListener('click', () => onRetry());
    actions.appendChild(retryBtn);
    card.appendChild(actions);
  }

  return card;
}
