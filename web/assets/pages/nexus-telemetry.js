/**
 * Credence Nexus Live Telemetry, Node Vitals & Leaderboard Renderers.
 *
 * Pure zero-npm ES module:
 * - Zero `innerHTML` sinks (uses `createEl` + `replaceChildren` + delegated listeners).
 * - Gracefully formats `null` measured-or-null backend telemetry fields as `—` / `Unmeasured` / `Unverified`.
 */

import { createEl } from './dom-safety.js';
import {
  loadPeersManifest,
  renderNexusSentinels,
  renderOfflineTelemetryState,
} from './nexus-offline.js';
import {
  formatDecimal,
  formatMb,
  formatPercent,
  formatQualityOutOfTen,
  formatSignatureStatus,
  isFiniteNumber,
  nexusState,
} from './nexus-state.js';

export { loadPeersManifest, renderNexusSentinels, renderOfflineTelemetryState };

function setText(id, value) {
  const el = document.getElementById(id);
  if (el) {
    el.textContent = value;
  }
  return el;
}

export function renderVitalsForSelectedNode(data, stats) {
  const nodes = Array.isArray(data?.nodes) ? data.nodes : [];
  if (nodes.length === 0) {
    renderOfflineTelemetryState(window.fetchTelemetryData);
    return;
  }

  const node = nodes.find((n) => n.node_id === nexusState.selectedNodeId) || nodes[0];
  nexusState.selectedNodeId = node.node_id;

  const isLocal = Boolean(node.is_local);
  const rolePill = document.getElementById('v-node-role-pill');
  const regionPill = document.getElementById('v-node-region-pill');
  if (rolePill) {
    rolePill.textContent = node.role || (isLocal ? 'LOCAL_PRIMARY_ROOT' : 'PEER_VALIDATOR');
    rolePill.style.color = isLocal ? 'var(--accent-cyan)' : 'var(--accent-green)';
    rolePill.style.background = isLocal ? 'rgba(56,189,248,0.15)' : 'rgba(74,222,128,0.15)';
  }
  if (regionPill) {
    regionPill.textContent = node.region || (isLocal ? 'local-instance' : 'discovered-peer');
  }

  const vStatus = setText('v-status', node.status ? String(node.status).toUpperCase() : 'UNMEASURED');
  if (vStatus) {
    vStatus.style.color =
      String(node.status || '').toUpperCase() === 'HEALTHY' ? 'var(--accent-green)' : 'var(--accent-amber)';
  }

  if (isLocal && stats) {
    const proc = stats.article_processing || {};
    const stor = stats.storage_gravity || {};
    const bored = stats.boredom_engine || {};
    const sav = stats.work_sharing_savings || {};
    const lats = stats.latencies_ms || {};

    const totalAudits = isFiniteNumber(proc.total_audits) ? proc.total_audits : null;
    const evalDuration = isFiniteNumber(proc.avg_eval_duration_ms) && proc.avg_eval_duration_ms > 0
      ? Math.round(proc.avg_eval_duration_ms)
      : null;

    setText('v-audits', totalAudits !== null ? `${totalAudits} Audits` : '—');
    setText('v-eval-rate', evalDuration !== null ? `~${evalDuration}ms / audit` : '— / idle');
    const memMb = isFiniteNumber(stats.memory_mb) ? stats.memory_mb : node.memory_mb;
    setText('v-storage', formatMb(memMb, 0, 'Unmeasured'));
    setText('v-today-audits', isFiniteNumber(proc.audits_today) ? `${proc.audits_today} Evaluated Today` : 'Unmeasured');

    const throughput = isFiniteNumber(proc.evaluations_per_minute)
      ? Math.round(proc.evaluations_per_minute)
      : (evalDuration ? Math.round(60000 / evalDuration) : null);
    setText('v-throughput-rate', throughput !== null ? `${throughput} audits/min` : '—');
    setText('v-avg-suspicion', formatDecimal(proc.avg_suspicion_score, 2, '—'));

    setText('db-size-mb', formatMb(stor.database_size_mb, 2, 'Unmeasured'));
    setText(
      'db-retained-count',
      isFiniteNumber(stor.retained_backups_count) ? `${stor.retained_backups_count} Archive` : 'Unmeasured'
    );
    setText('db-backend-badge', 'SQLite WAL');

    const mode = bored.excitement_mode || bored.state || 'STANDBY';
    const scoreText = formatDecimal(bored.excitement_score, 2, '—');
    const boredomBadge = setText('boredom-status-badge', `Curiosity ${mode}`);
    if (boredomBadge) {
      boredomBadge.className =
        mode === 'HYPER_EXCITED'
          ? 'ribbon-pill warning'
          : (mode === 'ACTIVE_BURST' ? 'ribbon-pill ready' : 'ribbon-pill neutral');
    }

    const vExcitement = document.getElementById('boredom-excitement');
    if (vExcitement) {
      if (mode === 'HYPER_EXCITED') vExcitement.textContent = `🔥 HYPER (E:${scoreText})`;
      else if (mode === 'ACTIVE_BURST') vExcitement.textContent = `⚡ ACTIVE (E:${scoreText})`;
      else if (mode === 'STEADY_MAINTENANCE') vExcitement.textContent = `🌱 STEADY (E:${scoreText})`;
      else if (mode === 'ADAPTIVE_BACKOFF') vExcitement.textContent = `💤 BACKOFF (E:${scoreText})`;
      else vExcitement.textContent = '🛑 PRESERVED';
    }
    setText('boredom-cadence', bored.burst_size ? `10m (${bored.burst_size} burst)` : '10m Heartbeat');
    const tokensSaved = isFiniteNumber(sav.tokens_saved) ? sav.tokens_saved : null;
    const usdAvoided = isFiniteNumber(sav.usd_avoided) ? sav.usd_avoided : null;
    setText(
      'worksharing-tokens',
      tokensSaved !== null && usdAvoided !== null
        ? `${tokensSaved.toLocaleString()} ($${usdAvoided.toFixed(2)})`
        : 'Unmeasured'
    );

    setText('v-p50-val', isFiniteNumber(lats.p50) ? `${lats.p50}ms` : '—');
    setText('v-p95-val', isFiniteNumber(lats.p95) ? `${lats.p95}ms` : '—');
  } else {
    setText('v-audits', isFiniteNumber(node.audits_count) ? `${node.audits_count} Attestations` : '—');
    setText('v-eval-rate', '—');
    setText('v-storage', formatMb(node.memory_mb, 0, 'Unmeasured'));
    setText('v-today-audits', 'Remote Peer');
    setText('v-throughput-rate', '—');
    setText('v-avg-suspicion', '—');
    setText(
      'db-size-mb',
      isFiniteNumber(node.tokens_seeded) ? `${node.tokens_seeded.toLocaleString()} Seeded` : 'Unmeasured'
    );
    setText('db-retained-count', node.region || 'Remote Relay');
    setText('db-backend-badge', node.ws_url ? 'WebSocket WSS' : 'Peer Relay');
    setText('v-p50-val', '—');
    setText('v-p95-val', '—');
  }

  const consensus = data?.cluster_topology?.epistemic_consensus || {};
  const seedFed = data?.seed_federation || {};
  setText(
    'telemetry-json',
    JSON.stringify(
      {
        service: 'credence-nexus',
        inspected_node: node.node_id,
        alias: node.alias || node.node_id,
        role: node.role || (isLocal ? 'LOCAL_PRIMARY_ROOT' : 'PEER_VALIDATOR'),
        is_local: isLocal,
        status: node.status ?? null,
        region: node.region ?? null,
        pubkey: node.pubkey ?? null,
        quality_score: isFiniteNumber(node.quality_score) ? node.quality_score : null,
        uptime_pct: isFiniteNumber(node.uptime_pct) ? node.uptime_pct : null,
        memory_mb: isFiniteNumber(node.memory_mb) ? node.memory_mb : null,
        grounding_quotient: isFiniteNumber(node.grounding_quotient) ? node.grounding_quotient : null,
        score_delta_stdev: isFiniteNumber(consensus.score_delta_stdev) ? consensus.score_delta_stdev : null,
        galileo_convergence_pct: isFiniteNumber(consensus.galileo_convergence_pct)
          ? consensus.galileo_convergence_pct
          : null,
        signature_verified: typeof seedFed.signature_verified === 'boolean' ? seedFed.signature_verified : null,
        signature_status: formatSignatureStatus(seedFed.signature_verified),
        latencies: node.latencies_ms ?? null,
        article_processing: isLocal
          ? (stats?.article_processing ?? null)
          : { attestations_evaluated: node.audits_count ?? null },
        storage_gravity: isLocal
          ? (stats?.storage_gravity ?? null)
          : { tokens_seeded: node.tokens_seeded ?? null },
        timestamp: new Date().toISOString(),
      },
      null,
      2
    )
  );
}

export function updateDomMetrics(data, stats, onSelectNode) {
  const top = data?.cluster_topology || {};
  const byz = top.byzantine_resilience || {};
  const consensus = top.epistemic_consensus || {};
  const nodes = Array.isArray(data?.nodes) ? data.nodes : [];
  const nodeCount = nodes.length;
  const faults = isFiniteNumber(byz.max_byzantine_faults) ? byz.max_byzantine_faults : 0;
  const mode = data?.mode || 'STANDALONE';

  setText('ribbon-mesh-status', mode === 'STANDALONE' ? '● MESH STANDALONE' : '● MESH NOC ONLINE');
  setText('rib-nodes-val', nodeCount === 1 ? '1 Local Active' : `${nodeCount} Nodes Active`);
  setText('rib-byz-val', mode === 'STANDALONE' ? 'Standalone (f=0)' : `f=${faults} Tolerated (3f+1)`);

  setText('m-nodes', String(nodeCount));
  setText('m-faults', String(faults));
  const mMode = setText('m-mode', mode);
  if (mMode) {
    mMode.style.color = mode === 'STANDALONE' ? 'var(--accent-amber)' : 'var(--accent-green)';
  }
  setText('m-sybil', formatPercent(consensus.galileo_convergence_pct, 1, 'Unmeasured'));

  const statusPill = setText(
    'leaderboard-status-pill',
    mode === 'STANDALONE' ? 'Local Primary Active' : `${nodeCount} Nodes Active`
  );
  if (statusPill) statusPill.className = 'ribbon-pill ready';

  const streamEl = document.getElementById('gossip-stream');
  const gossipList = Array.isArray(data?.recent_gossip_stream) ? data.recent_gossip_stream : [];
  if (streamEl) {
    if (gossipList.length === 0) {
      const box = createEl('div', {
        style: 'color:var(--text-dim); padding:0.5rem; background:rgba(255,255,255,0.02); border-radius:4px;',
      });
      box.appendChild(document.createTextNode('📡 '));
      box.appendChild(createEl('b', {}, 'Standalone Local Mode'));
      box.appendChild(
        document.createTextNode(' • Local node active. Awaiting remote peer gossips on WebSocket port 8765.')
      );
      streamEl.replaceChildren(box);
    } else {
      const frag = document.createDocumentFragment();
      gossipList.forEach((g) => {
        const row = createEl('div', { style: 'color:var(--text-muted);' });
        const ts = typeof g.timestamp === 'string' && g.timestamp.length >= 19
          ? g.timestamp.substring(11, 19)
          : 'LIVE';
        row.appendChild(createEl('span', { style: 'color:var(--accent-cyan);' }, `[${ts}] `));
        row.appendChild(document.createTextNode('Node '));
        row.appendChild(createEl('b', { style: 'color:#fff;' }, g.origin_node || 'local'));
        row.appendChild(document.createTextNode(' attested '));
        row.appendChild(createEl('code', {}, g.domain || 'unknown'));
        const gText = isFiniteNumber(g.grounding_quotient)
          ? ` (G=${g.grounding_quotient.toFixed(2)}, RFC 8785 signed)`
          : ' (RFC 8785 signed)';
        row.appendChild(document.createTextNode(gText));
        frag.appendChild(row);
      });
      streamEl.replaceChildren(frag);
    }
  }

  const lBody = document.getElementById('leaderboard-body');
  if (lBody) {
    if (!lBody.dataset.nexusDelegated) {
      lBody.dataset.nexusDelegated = '1';
      lBody.addEventListener('click', (event) => {
        const target = event.target.closest('[data-node-id]');
        if (!target) return;
        const nid = target.dataset.nodeId;
        if (nid && typeof onSelectNode === 'function') {
          event.stopPropagation();
          onSelectNode(nid);
        }
      });
    }

    const frag = document.createDocumentFragment();
    nodes.forEach((n, idx) => {
      const nid = String(n.node_id || `node_${idx + 1}`);
      const tr = createEl('tr', {
        style: 'cursor:pointer;',
        title: 'Click to inspect node vitals',
        'data-node-id': nid,
      });

      const rankTd = createEl('td');
      rankTd.appendChild(createEl('b', { style: 'color:var(--accent-amber);' }, `#${idx + 1}`));
      tr.appendChild(rankTd);

      const nameTd = createEl('td');
      nameTd.appendChild(createEl('b', { style: 'color:#fff;' }, n.alias || nid));
      if (n.is_local) {
        nameTd.appendChild(document.createTextNode(' '));
        nameTd.appendChild(
          createEl('span', { style: 'color:var(--accent-cyan); font-size:0.75rem;' }, '(Local Root)')
        );
      }
      tr.appendChild(nameTd);

      const qTd = createEl('td');
      qTd.appendChild(
        createEl('b', { style: 'color:var(--accent-green);' }, formatQualityOutOfTen(n.quality_score, '—'))
      );
      tr.appendChild(qTd);

      tr.appendChild(createEl('td', {}, formatPercent(n.uptime_pct, 2, 'Unmeasured')));
      tr.appendChild(createEl('td', {}, formatPercent(consensus.galileo_convergence_pct, 1, '—')));

      const roleTd = createEl('td');
      roleTd.appendChild(createEl('span', { className: 'ribbon-pill ready' }, n.role || 'NODE'));
      tr.appendChild(roleTd);

      const statusTd = createEl('td');
      const statusLabel = n.status || 'UNMEASURED';
      const statusColor = String(statusLabel).toUpperCase() === 'HEALTHY'
        ? 'var(--accent-green)'
        : 'var(--accent-amber)';
      statusTd.appendChild(createEl('span', { style: `color:${statusColor}; font-weight:700;` }, `● ${statusLabel}`));
      tr.appendChild(statusTd);

      const actionTd = createEl('td', { style: 'text-align:center;' });
      actionTd.appendChild(
        createEl(
          'button',
          {
            type: 'button',
            className: 'btn-secondary',
            style: 'font-size:0.72rem; padding:0.2rem 0.5rem; color:var(--accent-cyan);',
            'data-node-id': nid,
          },
          '👤 Vitals ↗'
        )
      );
      tr.appendChild(actionTd);
      frag.appendChild(tr);
    });
    lBody.replaceChildren(frag);
  }

  renderVitalsForSelectedNode(data, stats);
}
