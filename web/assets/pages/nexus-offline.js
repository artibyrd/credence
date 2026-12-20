/**
 * Credence Nexus Offline Fail-Closed Renderer, Sentinel Table & Seed Manifest Loader.
 * Pure zero-npm ES module (zero innerHTML sinks).
 */

import { createEl } from './dom-safety.js';
import {
  buildOfflineEmptyCard,
  isFiniteNumber,
  nexusState,
} from './nexus-state.js';
import { initMeshCanvas } from './nexus-topology.js';

function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = value;
  return el;
}

export function renderOfflineTelemetryState(onRetry = null) {
  nexusState.telemetryOnline = false;
  nexusState.liveTopologyData = null;

  setText('ribbon-mesh-status', '● TELEMETRY UNREACHABLE');
  setText('rib-nodes-val', '0 Active');
  setText('rib-byz-val', 'Offline');

  setText('m-nodes', '—');
  setText('m-faults', '—');
  const mMode = setText('m-mode', 'OFFLINE');
  if (mMode) mMode.style.color = 'var(--accent-amber)';
  setText('m-sybil', '—');

  const statusPill = setText('leaderboard-status-pill', 'Telemetry Offline');
  if (statusPill) statusPill.className = 'ribbon-pill neutral';

  initMeshCanvas(null, onRetry);

  const lBody = document.getElementById('leaderboard-body');
  if (lBody) {
    const tr = createEl('tr');
    const td = createEl('td', { colspan: '8', style: 'padding:1.75rem; text-align:center;' });
    td.appendChild(
      buildOfflineEmptyCard(
        'Node telemetry unreachable — retry or configure endpoint',
        'Primary mesh node leaderboard requires a live /api/mesh/health response.',
        onRetry
      )
    );
    tr.appendChild(td);
    lBody.replaceChildren(tr);
  }

  const streamEl = document.getElementById('gossip-stream');
  if (streamEl) {
    streamEl.replaceChildren(
      buildOfflineEmptyCard(
        'Node telemetry unreachable — retry or configure endpoint',
        'Live gossip stream is unavailable while /api/mesh/health is offline.',
        onRetry
      )
    );
  }

  const meritGrid = document.getElementById('merit-showcase-grid');
  if (meritGrid) {
    const wrapper = createEl('div', { style: 'grid-column: 1 / -1; padding:1rem 0;' });
    wrapper.appendChild(
      buildOfflineEmptyCard(
        'Node telemetry unreachable — retry or configure endpoint',
        'Epistemic merit milestones require live node telemetry from /api/mesh/health and /api/merit.',
        onRetry
      )
    );
    meritGrid.replaceChildren(wrapper);
  }

  const vitalsSelect = document.getElementById('vitals-node-select');
  if (vitalsSelect) {
    vitalsSelect.replaceChildren(
      createEl('option', { value: '', disabled: true, selected: true }, 'No live nodes available')
    );
  }
  const meritSelect = document.getElementById('merit-node-select');
  if (meritSelect) {
    meritSelect.replaceChildren(
      createEl('option', { value: '', disabled: true, selected: true }, 'No live nodes available')
    );
  }

  setText('v-node-role-pill', 'UNREACHABLE');
  setText('v-node-region-pill', 'offline');
  const vStatus = setText('v-status', 'UNREACHABLE');
  if (vStatus) vStatus.style.color = 'var(--accent-amber)';
  setText('v-audits', '—');
  setText('v-eval-rate', '—');
  setText('v-storage', 'Unmeasured');
  setText('v-today-audits', 'Unmeasured');
  setText('v-throughput-rate', '—');
  setText('v-avg-suspicion', '—');
  setText('db-size-mb', 'Unmeasured');
  setText('db-retained-count', 'Unmeasured');
  setText('db-backend-badge', 'Offline');
  setText('boredom-status-badge', 'Unmeasured');
  setText('boredom-excitement', '—');
  setText('boredom-cadence', '—');
  setText('worksharing-tokens', '—');
  setText('v-p50-val', '—');
  setText('v-p95-val', '—');

  setText(
    'telemetry-json',
    JSON.stringify(
      {
        service: 'credence-nexus',
        status: 'UNREACHABLE',
        error: 'Node telemetry unreachable — retry or configure endpoint',
        uptime_pct: null,
        memory_mb: null,
        grounding_quotient: null,
        score_delta_stdev: null,
        galileo_convergence_pct: null,
        signature_verified: null,
        timestamp: new Date().toISOString(),
      },
      null,
      2
    )
  );
}

export function renderNexusSentinels(sentinels) {
  const tbody = document.getElementById('nexus-sentinels-tbody');
  const countEl = document.getElementById('nexus-sentinel-count-pill');
  const list = Array.isArray(sentinels) ? sentinels : [];
  if (countEl) {
    countEl.textContent = `${list.length} Active Sentinel${list.length === 1 ? '' : 's'}`;
  }
  if (!tbody) return;

  if (list.length === 0) {
    const tr = createEl('tr');
    tr.appendChild(
      createEl(
        'td',
        { colspan: '7', style: 'padding:1rem; text-align:center; color:var(--text-dim);' },
        'No active sentinel sources on this node.'
      )
    );
    tbody.replaceChildren(tr);
    return;
  }

  const frag = document.createDocumentFragment();
  list.forEach((s) => {
    const tr = createEl('tr', { style: 'border-bottom:1px solid var(--border);' });
    const isQuarantined = s.quarantine_status && s.quarantine_status !== 'NEUTRAL' && s.quarantine_status !== 'CLEAN';
    const qColor = isQuarantined ? 'var(--accent-red, #f43f5e)' : 'var(--accent-green, #4ade80)';

    const domTd = createEl('td', { style: 'padding:0.5rem 0.75rem;' });
    domTd.appendChild(createEl('strong', { style: 'color:#fff;' }, s.domain || ''));
    tr.appendChild(domTd);

    const urlTd = createEl('td', { style: 'padding:0.5rem 0.75rem;' });
    urlTd.appendChild(createEl('code', { style: 'font-size:0.75rem; color:var(--text-dim);' }, s.feed_url || ''));
    tr.appendChild(urlTd);

    const tierTd = createEl('td', { style: 'padding:0.5rem 0.75rem;' });
    tierTd.appendChild(
      createEl('span', { className: 'ribbon-pill', style: 'color:var(--accent-cyan);' }, `Tier ${s.priority_tier ?? 1}`)
    );
    tr.appendChild(tierTd);

    const intervalSec = isFiniteNumber(s.interval_seconds) ? s.interval_seconds : 300;
    const intTd = createEl('td', { style: 'padding:0.5rem 0.75rem;' });
    intTd.appendChild(createEl('strong', { style: 'color:var(--accent-cyan);' }, `${intervalSec}s`));
    intTd.appendChild(document.createTextNode(` (${Math.round(intervalSec / 60)}m)`));
    tr.appendChild(intTd);

    const qTd = createEl('td', { style: 'padding:0.5rem 0.75rem;' });
    qTd.appendChild(createEl('span', { style: `color:${qColor}; font-weight:600;` }, s.quarantine_status || 'NEUTRAL'));
    tr.appendChild(qTd);

    const repText = isFiniteNumber(s.reputation_score) ? `Q = ${s.reputation_score.toFixed(1)}` : 'Unmeasured';
    tr.appendChild(createEl('td', { style: 'padding:0.5rem 0.75rem; font-family:var(--font-mono);' }, repText));

    const polledText = s.last_polled_at ? new Date(s.last_polled_at).toLocaleTimeString() : 'Pending';
    tr.appendChild(
      createEl('td', { style: 'padding:0.5rem 0.75rem; font-size:0.75rem; color:var(--text-dim);' }, polledText)
    );
    frag.appendChild(tr);
  });
  tbody.replaceChildren(frag);
}

export async function loadPeersManifest() {
  const codeEl = document.getElementById('peers-json');
  if (!codeEl) return;
  for (const url of ['./peers.json', '/peers.json']) {
    try {
      const resp = await fetch(url, { cache: 'no-store' });
      if (!resp.ok) continue;
      const data = await resp.json();
      codeEl.textContent = JSON.stringify(data, null, 2);
      return;
    } catch (_) {
      // Try next path
    }
  }
  codeEl.textContent = JSON.stringify({ status: 'unavailable', message: 'peers.json unreachable' }, null, 2);
}
