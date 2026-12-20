/**
 * Credence Report — DCI Honor Roll Table & Syndicated Sifter Stream
 *
 * Strictly zero-mock: computes DCI table rows directly from real loaded publisher
 * profiles (DCI = 100 - avg_suspicion) and populates Sifter Stream from /api/feeds/stream
 * or latest real catalog records, failing closed to .ws-empty-card when offline/empty.
 */

import { showToast } from '../credence-workstation.js';
import { escapeHtml, escapeAttr, safeHref } from './dom-safety.js';
import {
  formatHumanTitle,
  getAllPublishers,
  getAllReports,
  getScoreStyle,
} from './report-catalog.js';

let dciSortCol = 'suspicion';
let dciSortAsc = true;
let dciFilterQuery = '';

export function sortDciTable(col) {
  if (dciSortCol === col) {
    dciSortAsc = !dciSortAsc;
  } else {
    dciSortCol = col;
    dciSortAsc = col === 'domain' || col === 'tier' || col === 'suspicion';
  }
  renderDciTable();
}

export function filterDciTable(query) {
  dciFilterQuery = String(query || '').trim();
  const input = document.getElementById('dci-filter-input');
  if (input && input.value !== dciFilterQuery) {
    input.value = dciFilterQuery;
  }
  renderDciTable();
}

export function renderDciTable() {
  const tbody = document.getElementById('dci-table-body');
  if (!tbody) return;

  ['domain', 'tier', 'dci', 'suspicion', 'audits'].forEach((c) => {
    const icon = document.getElementById(`sort-icon-${c}`);
    if (icon) {
      if (dciSortCol === c) {
        icon.textContent = dciSortAsc ? '▲' : '▼';
        icon.style.color = 'var(--accent-cyan)';
      } else {
        icon.textContent = '↕';
        icon.style.color = 'var(--text-dim)';
      }
    }
  });

  let pubs = getAllPublishers().map((p) => ({
    ...p,
    inspectUrl: p.articles && p.articles[0] ? p.articles[0].url : `https://${p.domain}`,
  }));

  if (dciFilterQuery) {
    const q = dciFilterQuery.toLowerCase();
    pubs = pubs.filter(
      (p) =>
        p.domain.toLowerCase().includes(q) ||
        p.title.toLowerCase().includes(q) ||
        p.tierBadge.toLowerCase().includes(q),
    );
  }

  pubs.sort((a, b) => {
    let vA;
    let vB;
    if (dciSortCol === 'dci') {
      vA = a.dciNum;
      vB = b.dciNum;
    } else if (dciSortCol === 'suspicion') {
      vA = a.avgSuspNum;
      vB = b.avgSuspNum;
    } else if (dciSortCol === 'audits') {
      vA = a.auditsCount;
      vB = b.auditsCount;
    } else if (dciSortCol === 'tier') {
      vA = a.tierBadge.toLowerCase();
      vB = b.tierBadge.toLowerCase();
    } else {
      vA = a.domain.toLowerCase();
      vB = b.domain.toLowerCase();
    }
    if (vA < vB) return dciSortAsc ? -1 : 1;
    if (vA > vB) return dciSortAsc ? 1 : -1;
    return 0;
  });

  if (pubs.length === 0) {
    tbody.innerHTML = `
      <tr>
        <td colspan="6" style="padding:1rem;">
          <div class="ws-empty-card" style="text-align:center; padding:1.25rem; color:var(--text-muted);">
            No audited publishers match the current filter criteria.
          </div>
        </td>
      </tr>
    `;
    return;
  }

  tbody.innerHTML = pubs
    .map((p) => {
      const suspColor =
        p.avgSuspNum <= 15.0 ? '#4ade80' : p.avgSuspNum <= 40.0 ? '#38bdf8' : p.avgSuspNum <= 70.0 ? '#f59e0b' : '#f43f5e';
      return `
        <tr data-domain="${escapeAttr(p.domain)}" data-tier="${escapeAttr(p.tierBadge)}" data-dci="${escapeAttr(p.dciScore)}" data-suspicion="${escapeAttr(p.avgSusp)}" data-audits="${Number(p.auditsCount)}">
          <td><strong>${escapeHtml(p.domain)}</strong><br/><span style="font-size:0.75rem; color:var(--text-dim);">${escapeHtml(p.desc)}</span></td>
          <td><span class="badge" style="background:${p.tierBg}; color:${p.tierColor}; border:1px solid ${p.tierColor}; font-size:0.7rem;">${escapeHtml(p.tierBadge)}</span></td>
          <td style="font-family:var(--font-mono); color:${p.tierColor}; font-weight:700;">${escapeHtml(p.dciScore)} / 100</td>
          <td style="font-family:var(--font-mono); color:${suspColor}; font-weight:600;">${escapeHtml(p.avgSusp)} / 100</td>
          <td>${Number(p.auditsCount)} ${p.auditsCount === 1 ? 'Audit' : 'Audits'}</td>
          <td>
            <div style="display:flex; gap:0.35rem;">
              <button type="button" class="btn-secondary" style="font-size:0.75rem; padding:0.25rem 0.5rem;" data-inspect-url="${escapeAttr(p.inspectUrl)}">Inspect</button>
              <button type="button" class="btn-secondary" style="font-size:0.75rem; padding:0.25rem 0.5rem; color:var(--accent-cyan);" data-dossier-domain="${escapeAttr(p.domain)}">Dossier ↗</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join('');
}

export async function renderSifterStream() {
  const container = document.getElementById('sifter-stream-container');
  const badge = document.getElementById('sifter-status-badge');
  if (!container) return;

  let streamItems = [];
  let isLive = false;
  try {
    const res = await fetch('/api/feeds/stream');
    if (res.ok) {
      const data = await res.json();
      const list = Array.isArray(data) ? data : Array.isArray(data.items) ? data.items : [];
      if (list.length > 0) {
        streamItems = list.map((item) => {
          const scoreNum = Number(item.score !== undefined ? item.score : item.suspicion_score || 0);
          const safeScore = Number.isFinite(scoreNum) ? scoreNum : 0;
          const style = getScoreStyle(safeScore, Boolean(item.is_satire));
          return {
            title: String(item.title || formatHumanTitle('', item.url)),
            url: String(item.url || ''),
            domain: String(item.domain || 'syndicated'),
            sha256: String(item.sha256 || item.content_sha256 || ''),
            score: safeScore.toFixed(1),
            verdict: String(item.verdict || item.classification || (safeScore <= 15 ? 'CLEAN' : 'AUDITED')),
            badgeColor: style.color,
            badgeBg: style.bg,
            timeLabel: String(item.timeAgo || item.audited_at || 'Live Stream'),
          };
        });
        isLive = true;
      }
    }
  } catch (_) {}

  if (streamItems.length === 0) {
    const recentCatalog = [...getAllReports()]
      .sort((a, b) => String(b.audited_at || '').localeCompare(String(a.audited_at || '')))
      .slice(0, 20);
    streamItems = recentCatalog.map((r) => ({
      title: r.title,
      url: r.url,
      domain: r.domain,
      sha256: r.content_sha256 || '',
      score: r.score,
      verdict: r.badge.split(' • ')[0],
      badgeColor: r.badgeColor,
      badgeBg: r.badgeBg,
      timeLabel: r.date || 'Catalog Snapshot',
    }));
  }

  if (badge) {
    badge.textContent = isLive ? '● SIFTER LIVE' : streamItems.length > 0 ? '● CATALOG SNAPSHOT' : '○ STREAM OFFLINE';
    badge.style.color = isLive ? '#4ade80' : streamItems.length > 0 ? '#38bdf8' : '#94a3b8';
  }

  if (streamItems.length === 0) {
    container.innerHTML = `
      <div class="ws-empty-card" style="padding:1.5rem; text-align:center;">
        <div style="font-weight:700; color:#fff; margin-bottom:0.25rem;">Sifter Stream Offline</div>
        <div style="font-size:0.8rem; color:var(--text-muted);">No live syndicated feed items or catalog audits available.</div>
      </div>
    `;
    return;
  }

  container.innerHTML = streamItems
    .map((item) => {
      const viewerHref = safeHref(`viewer.html?q=${encodeURIComponent(item.sha256 || item.url)}`, {
        allowRelative: true,
      });
      const historyHref = safeHref(`history.html?url=${encodeURIComponent(item.url)}`, { allowRelative: true });
      const shortSha = item.sha256 ? item.sha256.replace(/^sha256:/i, '').slice(0, 16) : 'unsigned';
      return `
        <div style="display:flex; justify-content:space-between; align-items:center; background:var(--bg-secondary); padding:0.75rem 1rem; border-radius:6px; border:1px solid var(--border); flex-wrap:wrap; gap:0.5rem;">
          <div style="flex:1; min-width:240px;">
            <strong style="color:#fff; font-size:0.88rem;">${escapeHtml(item.title)}</strong>
            <div style="font-size:0.72rem; color:var(--text-dim); font-family:var(--font-mono); margin-top:0.15rem;">
              ${escapeHtml(item.domain)} &bull; ${escapeHtml(item.timeLabel)} &bull; SHA-256: ${escapeHtml(shortSha)}
            </div>
          </div>
          <div style="display:flex; align-items:center; gap:0.4rem; flex-wrap:wrap;">
            <span class="badge" style="background:${item.badgeBg}; color:${item.badgeColor}; border:1px solid ${item.badgeColor}; font-size:0.7rem;">
              Score: ${escapeHtml(item.score)} (${escapeHtml(item.verdict)})
            </span>
            <a href="${escapeAttr(viewerHref)}" target="_blank" rel="noopener" class="btn-action btn-secondary" title="Open in Standalone Report Viewer">🔗 Viewer ↗</a>
            <a href="${escapeAttr(historyHref)}" target="_blank" rel="noopener" class="btn-action btn-secondary" title="View Temporal History & Diff">📜 History ↗</a>
            <button type="button" class="btn-action btn-secondary" style="color:var(--accent-cyan);" data-dossier-domain="${escapeAttr(item.domain)}">🏛️ Dossier</button>
            <button type="button" class="btn-action btn-primary" data-inspect-url="${escapeAttr(item.url)}">🔬 Inspect</button>
          </div>
        </div>
      `;
    })
    .join('');
}

export function refreshSifterStream() {
  showToast('Refreshing Syndicated Sifter Ingestion Stream', 'info');
  void renderSifterStream();
}
