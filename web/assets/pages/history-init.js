/**
 * Credence Report — Temporal History & Revision Trajectory Controller
 *
 * Strictly zero-mock and XSS-hardened via dom-safety.js. Queries /api/v1/history/{url}
 * and falls back only to real signed snapshots in ./reports.json, rendering an authentic
 * .ws-empty-card for un-audited or parameterless requests.
 */

import '../credence-workstation.js';
import { escapeHtml, escapeAttr, safeHref } from './dom-safety.js';

let catalogReports = [];

export function getApiBaseUrl() {
  if (typeof window !== 'undefined' && window.CREDENCE_API_BASE) {
    return String(window.CREDENCE_API_BASE).replace(/\/$/, '');
  }
  if (typeof window !== 'undefined' && window.location.protocol === 'file:') {
    return 'http://localhost:8000';
  }
  return '';
}

function setText(id, val) {
  const el = document.getElementById(id);
  if (el) el.textContent = String(val);
}

function formatDateLabel(rawDate) {
  if (rawDate === null || rawDate === undefined) return '—';
  const str = String(rawDate).trim();
  if (!str) return '—';
  return str.includes('T') ? str.split('T')[0] : str;
}

function formatHumanTitle(rawTitle, url) {
  const titleStr = typeof rawTitle === 'string' ? rawTitle.trim() : '';
  if (titleStr && !titleStr.startsWith('Mesh Submission:') && !/^https?:\/\//i.test(titleStr)) {
    return titleStr;
  }
  const target = titleStr.startsWith('Mesh Submission:')
    ? titleStr.replace(/^Mesh Submission:\s*/, '')
    : String(url || '');
  try {
    const parsed = new URL(target.startsWith('http') ? target : `https://${target}`);
    const slug = parsed.pathname.split('/').filter(Boolean).pop() || parsed.hostname;
    return decodeURIComponent(slug.replace(/\.[a-zA-Z0-9]+$/, ''))
      .replace(/[-_]+/g, ' ')
      .replace(/\b\w/g, (c) => c.toUpperCase());
  } catch (_) {
    return titleStr || String(url || 'Temporal Revision Explorer');
  }
}

async function loadCatalogIndex() {
  try {
    const res = await fetch('./reports.json');
    if (res.ok) {
      const data = await res.json();
      catalogReports = Array.isArray(data) ? data : data.reports || [];
    }
  } catch (_) {
    catalogReports = [];
  }
}

function findCatalogReport(urlParam) {
  const raw = String(urlParam || '').trim();
  if (!raw) return null;
  const norm = raw.replace(/\/+$/, '');
  const cleanSha = raw.replace(/^sha256:/i, '').toLowerCase();
  return (
    catalogReports.find((r) => {
      if (!r || typeof r !== 'object') return false;
      const rUrl = String(r.url || '').trim();
      const rSha = String(r.content_sha256 || '').replace(/^sha256:/i, '').toLowerCase();
      return (
        rUrl === raw ||
        rUrl.replace(/\/+$/, '') === norm ||
        (rSha && rSha === cleanSha)
      );
    }) || null
  );
}

function renderQuickPills() {
  const container = document.getElementById('history-quick-pills');
  if (!container) return;
  if (catalogReports.length === 0) {
    container.innerHTML = `<span style="font-size: 11px; color: #64748b;">No audited snapshots indexed</span>`;
    return;
  }

  const picked = [];
  const used = new Set();
  const add = (r) => {
    if (r && r.url && !used.has(r.url)) {
      used.add(r.url);
      picked.push(r);
    }
  };
  add(catalogReports.find((r) => String(r.url || '').includes('copper-sky-land-sale-is-no-scandal')));
  add(catalogReports.find((r) => Number(r.suspicion_score) >= 75));
  add(catalogReports.find((r) => Number(r.suspicion_score) <= 5));
  for (const r of catalogReports) {
    if (picked.length >= 4) break;
    add(r);
  }

  container.innerHTML = picked
    .map((r) => {
      const score = Number(r.suspicion_score);
      const color = !Number.isFinite(score) ? '#94a3b8' : score <= 15 ? '#34d399' : score < 60 ? '#fbbf24' : '#f87171';
      const shortTitle = formatHumanTitle(r.title, r.url).slice(0, 38);
      return `
        <button type="button" class="chip-btn" data-history-url="${escapeAttr(r.url)}" style="background: #1e293b; border: 1px solid #334155; color: ${color}; border-radius: 9999px; padding: 3px 10px; font-size: 11px; cursor: pointer;">
          ${escapeHtml(shortTitle)} (${Number.isFinite(score) ? score.toFixed(1) : '—'})
        </button>
      `;
    })
    .join('');
}

function renderEmptyOrUnaudited(urlParam) {
  const hasUrl = Boolean(urlParam && String(urlParam).trim());
  const displayUrl = hasUrl ? String(urlParam).trim() : '';

  setText('articleTitle', hasUrl ? 'Un-Audited Source' : 'Temporal Revision Trajectory Explorer');
  setText('articleUrl', hasUrl ? displayUrl : 'Select an audited article above or pass ?url=<article-url> to inspect revision history.');

  const statusPill = document.getElementById('headerStatusPill');
  if (statusPill) {
    statusPill.textContent = hasUrl ? '⚠️ UN-AUDITED' : '⏳ AWAITING URL';
    statusPill.style.color = '#94a3b8';
    statusPill.style.background = 'rgba(148, 163, 184, 0.15)';
  }

  const backBtn = document.getElementById('btnBackToViewer');
  if (backBtn) {
    const href = hasUrl ? `viewer.html?q=${encodeURIComponent(displayUrl)}` : 'viewer.html';
    backBtn.setAttribute('href', safeHref(href, { allowRelative: true }));
  }

  const slider = document.getElementById('timelineSlider');
  if (slider) {
    slider.min = '1';
    slider.max = '1';
    slider.value = '1';
    slider.oninput = null;
  }

  const nodesContainer = document.getElementById('timelineNodesContainer');
  if (nodesContainer) {
    nodesContainer.innerHTML = `<span style="color: #64748b;">No recorded revisions available.</span>`;
  }

  const impactList = document.getElementById('impactDecompositionList');
  if (impactList) {
    impactList.innerHTML = `
      <div class="ws-empty-card" style="padding: 12px; color: #94a3b8; font-size: 12px; line-height: 1.5;">
        <strong style="color: #f8fafc;">${hasUrl ? 'Un-Audited Source' : 'No Source Selected'}</strong>
        <div style="margin-top: 4px;">
          ${
            hasUrl
              ? `No temporal revision history or signed snapshot was found for <code>${escapeHtml(displayUrl)}</code>.`
              : 'Choose an audited snapshot above to inspect its recorded temporal metadata.'
          }
        </div>
      </div>
    `;
  }

  setText('totalLifetimeDelta', '—');
  setText('totalLifetimeSummary', hasUrl ? '0 recorded snapshots' : 'Awaiting selection');
  setText('diffComparisonHeader', hasUrl ? 'Un-Audited Source (0 snapshots)' : 'No revision selected');
  setText('diffLeftTitle', 'Baseline Snapshot');
  setText('diffRightTitle', 'Current Snapshot');

  const leftEl = document.getElementById('diffLeftContent');
  const rightEl = document.getElementById('diffRightContent');
  if (leftEl) {
    leftEl.innerHTML = `
      <div class="ws-empty-card" style="padding: 12px; color: #94a3b8;">
        ${hasUrl ? `No baseline snapshot captured for <code>${escapeHtml(displayUrl)}</code>.` : 'Select a URL to view baseline snapshot details.'}
      </div>
    `;
  }
  if (rightEl) {
    rightEl.innerHTML = `
      <div class="ws-empty-card" style="padding: 12px; color: #94a3b8;">
        ${hasUrl ? 'Run <code>credence audit &lt;url&gt;</code> on a node to capture and sign a snapshot.' : 'No active snapshot loaded.'}
      </div>
    `;
  }

  setText('forensicParentSha', '—');
  setText('forensicCurrentSha', '—');
  setText('forensicDistance', '—');
}

function renderDataset(data) {
  setText('articleTitle', data.title);
  setText('articleUrl', data.url);

  const statusPill = document.getElementById('headerStatusPill');
  if (statusPill) {
    statusPill.textContent = data.statusPill;
    statusPill.style.color = data.statusPillColor;
    statusPill.style.background = data.statusPillBg;
  }

  const backBtn = document.getElementById('btnBackToViewer');
  if (backBtn) {
    const qTarget = data.currentSha && data.currentSha !== '—' ? data.currentSha : data.url;
    backBtn.setAttribute('href', safeHref(`viewer.html?q=${encodeURIComponent(qTarget)}`, { allowRelative: true }));
  }

  const slider = document.getElementById('timelineSlider');
  if (slider) {
    slider.min = '1';
    slider.max = String(Math.max(1, data.revisions.length));
    slider.value = String(data.revisions.length);
  }

  const nodesContainer = document.getElementById('timelineNodesContainer');
  if (nodesContainer) {
    nodesContainer.innerHTML = data.revisions
      .map((r) => {
        const scoreStr = typeof r.score === 'number' && Number.isFinite(r.score) ? r.score.toFixed(1) : '—';
        return `
          <span id="revNode${Number(r.rev)}" style="cursor: pointer; ${r.current ? 'color: #34d399; font-weight: 700;' : ''}">
            ● Rev ${Number(r.rev)} (${escapeHtml(r.date)}) · Score: ${escapeHtml(scoreStr)} ${r.current ? '(Current)' : ''}
          </span>
        `;
      })
      .join('');
  }

  const impactList = document.getElementById('impactDecompositionList');
  if (impactList) {
    impactList.innerHTML =
      data.impacts.length > 0
        ? data.impacts
            .map((imp) => {
              const bg = imp.positive ? 'rgba(16, 185, 129, 0.1)' : 'rgba(239, 68, 68, 0.1)';
              const border = imp.positive ? 'rgba(16, 185, 129, 0.3)' : 'rgba(239, 68, 68, 0.3)';
              const fg = imp.positive ? '#34d399' : '#f87171';
              return `
                <div style="background: ${bg}; border: 1px solid ${border}; border-radius: 6px; padding: 8px;">
                  <div style="display: flex; justify-content: space-between; font-weight: 600; color: ${fg};">
                    <span>${escapeHtml(imp.title)}</span>
                    <span>${escapeHtml(imp.delta)}</span>
                  </div>
                  <div style="font-size: 10px; color: #94a3b8; margin-top: 2px;">${escapeHtml(imp.desc)}</div>
                </div>
              `;
            })
            .join('')
        : `<div class="ws-empty-card" style="padding: 10px; color: #94a3b8; font-size: 11px;">Single baseline snapshot recorded; no cross-revision score delta yet.</div>`;
  }

  setText('totalLifetimeDelta', data.lifetimeDelta);
  setText('totalLifetimeSummary', data.lifetimeSummary);

  const lastRevIdx = data.revisions.length - 1;
  const prevRevNum = lastRevIdx >= 1 ? data.revisions[lastRevIdx - 1].rev : 1;
  const curRevNum = data.revisions[lastRevIdx] ? data.revisions[lastRevIdx].rev : 1;
  const diffHeader = document.getElementById('diffComparisonHeader');
  if (diffHeader) {
    diffHeader.innerHTML =
      data.revisions.length > 1
        ? `Comparing <strong>Rev ${Number(prevRevNum)}</strong> ➔ <strong>Rev ${Number(curRevNum)} (Current)</strong>`
        : `Inspecting <strong>Rev ${Number(curRevNum)} (Single Snapshot)</strong>`;
  }

  setText('diffLeftTitle', data.diffLeftTitle);
  setText('diffRightTitle', data.diffRightTitle);

  const leftEl = document.getElementById('diffLeftContent');
  if (leftEl) {
    leftEl.textContent = '';
    const p = document.createElement('p');
    p.style.color = '#94a3b8';
    p.style.margin = '0';
    p.textContent = data.diffLeftText;
    leftEl.appendChild(p);
  }

  const rightEl = document.getElementById('diffRightContent');
  if (rightEl) {
    rightEl.textContent = '';
    const box = document.createElement('div');
    box.style.background = 'rgba(56, 189, 248, 0.1)';
    box.style.borderLeft = '3px solid #38bdf8';
    box.style.padding = '8px 10px';
    box.style.color = '#e2e8f0';
    box.textContent = data.diffRightText;
    rightEl.appendChild(box);
  }

  setText('forensicParentSha', data.parentSha);
  setText('forensicCurrentSha', data.currentSha);
  setText('forensicDistance', data.distance);

  if (slider) {
    slider.oninput = function onSliderInput() {
      const val = parseInt(this.value, 10);
      data.revisions.forEach((r) => {
        const el = document.getElementById(`revNode${Number(r.rev)}`);
        if (el) {
          el.style.fontWeight = r.rev === val ? '700' : 'normal';
          el.style.color = r.rev === val ? '#38bdf8' : r.current ? '#34d399' : '#94a3b8';
        }
      });
    };
  }
}

function renderLiveTrajectory(traj, urlParam) {
  const rawRevs = Array.isArray(traj.revisions) ? traj.revisions : [];
  const revs = rawRevs.map((r, i) => {
    const score = typeof r.suspicion_score === 'number' && Number.isFinite(r.suspicion_score) ? r.suspicion_score : null;
    return {
      rev: i + 1,
      date: formatDateLabel(r.captured_at),
      score,
      label: i === rawRevs.length - 1 ? 'Current Snapshot' : `Revision ${i + 1}`,
      current: i === rawRevs.length - 1,
    };
  });

  const firstRev = revs[0] || { score: null, date: '—' };
  const lastRev = revs[revs.length - 1] || { score: null, date: '—' };
  const hasDelta = firstRev.score !== null && lastRev.score !== null;
  const delta = hasDelta ? lastRev.score - firstRev.score : null;
  const scoreForColor = lastRev.score !== null ? lastRev.score : 0;

  const statusPill =
    lastRev.score === null
      ? 'RECORDED'
      : lastRev.score < 25
        ? `🛡️ CLEAN (${lastRev.score.toFixed(1)} pts)`
        : lastRev.score < 60
          ? `⚠️ MODERATE (${lastRev.score.toFixed(1)} pts)`
          : `🛑 SUSPICIOUS (${lastRev.score.toFixed(1)} pts)`;

  const hamming =
    typeof traj.simhash_hamming_distance === 'number' && Number.isFinite(traj.simhash_hamming_distance)
      ? `Distance: ${traj.simhash_hamming_distance} bits`
      : '—';

  renderDataset({
    title: formatHumanTitle(traj.title, urlParam),
    url: String(traj.url || urlParam),
    statusPill,
    statusPillColor: lastRev.score === null ? '#94a3b8' : scoreForColor < 25 ? '#34d399' : scoreForColor < 60 ? '#f59e0b' : '#f87171',
    statusPillBg: lastRev.score === null ? 'rgba(148, 163, 184, 0.15)' : scoreForColor < 25 ? 'rgba(16, 185, 129, 0.2)' : 'rgba(245, 158, 11, 0.2)',
    revisions: revs,
    impacts:
      revs.length > 1 && delta !== null
        ? [
            {
              title: 'Revision Score Delta',
              delta: `${delta >= 0 ? '+' : ''}${delta.toFixed(1)} pts`,
              desc: `Measured suspicion delta across ${revs.length} recorded snapshots`,
              positive: delta <= 0,
            },
          ]
        : [],
    lifetimeDelta: delta !== null ? `ΔS: ${delta >= 0 ? '+' : ''}${delta.toFixed(1)} pts` : '—',
    lifetimeSummary: hasDelta ? `Suspicion: ${firstRev.score.toFixed(1)} → ${lastRev.score.toFixed(1)}` : `${revs.length} snapshot(s)`,
    diffLeftTitle: 'Revision 1 (Baseline)',
    diffLeftText: `Baseline snapshot recorded on ${firstRev.date}.`,
    diffRightTitle: `Revision ${revs.length} (Current)`,
    diffRightText: `Latest snapshot recorded on ${lastRev.date} (${revs.length} total revision${revs.length === 1 ? '' : 's'}). Open in Audit Viewer to run live WebCrypto Ed25519 signature verification.`,
    parentSha: traj.parent_sha256 ? String(traj.parent_sha256) : 'None (Initial Snapshot)',
    currentSha: traj.current_sha256
      ? String(traj.current_sha256)
      : traj.content_sha256
        ? String(traj.content_sha256)
        : '—',
    distance: hamming,
  });
}

function renderCatalogSnapshot(report) {
  const score = typeof report.suspicion_score === 'number' && Number.isFinite(report.suspicion_score) ? report.suspicion_score : null;
  const dateLabel = formatDateLabel(report.audited_at);
  const cls = String(report.classification || 'AUDITED');
  const violations = Array.isArray(report.violations) ? report.violations : [];

  renderDataset({
    title: formatHumanTitle(report.title, report.url),
    url: String(report.url || ''),
    statusPill: score !== null ? `${cls} (${score.toFixed(1)} pts)` : cls,
    statusPillColor: score === null ? '#94a3b8' : score <= 15 ? '#34d399' : score < 60 ? '#f59e0b' : '#f87171',
    statusPillBg: score === null ? 'rgba(148, 163, 184, 0.15)' : score <= 15 ? 'rgba(16, 185, 129, 0.2)' : 'rgba(245, 158, 11, 0.2)',
    revisions: [{ rev: 1, date: dateLabel, score, label: 'Catalog Snapshot', current: true }],
    impacts: violations.slice(0, 4).map((v) => ({
      title: String((v && v.rule_id) || 'Finding'),
      delta: v && v.severity !== undefined ? `Sev ${Number(v.severity)}/5` : 'Flagged',
      desc: String((v && v.reasoning) || 'Recorded taxonomy finding'),
      positive: false,
    })),
    lifetimeDelta: 'ΔS: 0.0 pts (1 Snapshot)',
    lifetimeSummary: score !== null ? `Baseline suspicion: ${score.toFixed(1)} / 100` : 'Single snapshot',
    diffLeftTitle: `Catalog Snapshot (Rev 1 · ${dateLabel})`,
    diffLeftText: `Single immutable snapshot recorded on ${dateLabel}. No subsequent revisions have been observed yet.`,
    diffRightTitle: 'Current Snapshot Metadata',
    diffRightText: `Classification: ${cls} · ${violations.length} flagged finding${violations.length === 1 ? '' : 's'}. Open in Audit Viewer to run live WebCrypto Ed25519 signature verification.`,
    parentSha: 'None (Initial Snapshot)',
    currentSha: report.content_sha256 ? String(report.content_sha256) : '—',
    distance: '0 bits (Single Snapshot)',
  });
}

export async function loadHistory(urlParam) {
  const trimmed = String(urlParam || '').trim();
  if (!trimmed) {
    renderEmptyOrUnaudited('');
    return;
  }

  const apiBase = getApiBaseUrl();
  try {
    const resp = await fetch(`${apiBase}/api/v1/history/${encodeURIComponent(trimmed)}`);
    if (resp.ok) {
      const liveTrajectory = await resp.json();
      if (liveTrajectory && Number(liveTrajectory.total_revisions) > 0) {
        renderLiveTrajectory(liveTrajectory, trimmed);
        return;
      }
    }
  } catch (_) {}

  const catalogMatch = findCatalogReport(trimmed);
  if (catalogMatch) {
    renderCatalogSnapshot(catalogMatch);
    return;
  }

  renderEmptyOrUnaudited(trimmed);
}

export function switchUrl(url) {
  const clean = String(url || '').trim();
  if (!clean) return;
  window.history.pushState({}, '', `?url=${encodeURIComponent(clean)}`);
  void loadHistory(clean);
}

Object.assign(window, {
  getApiBaseUrl,
  loadHistory,
  switchUrl,
});

async function initHistoryPage() {
  document.addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    const pill = target.closest('[data-history-url]');
    if (pill) {
      const url = pill.getAttribute('data-history-url');
      if (url) switchUrl(url);
    }
  });

  await loadCatalogIndex();
  renderQuickPills();

  const params = new URLSearchParams(window.location.search);
  const targetUrl = params.get('url') || params.get('q') || '';
  await loadHistory(targetUrl);
}

if (document.readyState === 'loading') {
  window.addEventListener('DOMContentLoaded', () => {
    void initHistoryPage();
  });
} else {
  void initHistoryPage();
}
