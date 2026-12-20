/**
 * Credence Nexus Workstation Bootstrap & Coordinator (`credence.nexus/index.html`).
 *
 * Pure zero-npm ES module:
 * - Coordinates live telemetry fetching, fail-closed offline state, tab routing,
 *   leaderboard subtabs, merit grid, and Badge Studio initialization.
 * - Zero synthetic offline fallback nodes.
 */

import { createEl } from './dom-safety.js';
import {
  authState,
  initWorkstation,
  showToast,
} from '../credence-workstation.js';
import {
  closeBadgeVerificationModal,
  openBadgeVerificationModal,
  renderMeritGrid,
  runModalVerification,
} from './nexus-merit.js';
import { nexusState } from './nexus-state.js';
import {
  initBadgeStudioEvents,
  populateBadgeNodeSelect,
  setStudioModality,
  switchEmbedSnippet,
  updateBadgeMilestoneOptions,
  updateBadgeStudioPreview,
} from './nexus-studio.js';
import {
  loadPeersManifest,
  renderNexusSentinels,
  renderOfflineTelemetryState,
  renderVitalsForSelectedNode,
  updateDomMetrics,
} from './nexus-telemetry.js';
import { initMeshCanvas } from './nexus-topology.js';

function renderAdminView() {
  const locked = document.getElementById('admin-locked-view');
  const unlocked = document.getElementById('admin-unlocked-view');
  const badge = document.getElementById('admin-tab-badge');
  const isAuth = Boolean(authState && authState.authenticated);
  if (isAuth) {
    if (locked) locked.style.display = 'none';
    if (unlocked) unlocked.style.display = 'block';
    if (badge) {
      badge.textContent = 'Active';
      badge.style.background = 'rgba(74, 222, 128, 0.2)';
      badge.style.color = '#4ade80';
    }
  } else {
    if (locked) locked.style.display = 'block';
    if (unlocked) unlocked.style.display = 'none';
    if (badge) {
      badge.textContent = 'Operator';
      badge.style.background = 'rgba(245, 158, 11, 0.2)';
      badge.style.color = '#f59e0b';
    }
  }
}

export function selectNodeForVitals(nodeId) {
  nexusState.selectedNodeId = nodeId;
  const selectEl = document.getElementById('vitals-node-select');
  if (selectEl && selectEl.value !== nodeId) {
    selectEl.value = nodeId;
  }
  if (nexusState.liveTopologyData) {
    renderVitalsForSelectedNode(nexusState.liveTopologyData, nexusState.liveNodeStats);
  }
}

function handleNodeSelection(nodeId) {
  selectNodeForVitals(nodeId);
  if (window.CredenceWS && window.CredenceWS.switchTab) {
    window.CredenceWS.switchTab('vitals');
  }
}

export async function fetchTelemetryData() {
  let meshData = null;
  let nodeStats = null;
  let meritData = null;
  let sentinelsData = null;

  try {
    const [resMesh, resStats, resMerit, resSentinels] = await Promise.all([
      fetch('/api/mesh/health').catch(() => null),
      fetch('/api/node/stats').catch(() => null),
      fetch('/api/merit').catch(() => null),
      fetch('/api/feeds/sentinels').catch(() => null),
    ]);
    if (resMesh && resMesh.ok) meshData = await resMesh.json();
    if (resStats && resStats.ok) nodeStats = await resStats.json();
    if (resMerit && resMerit.ok) meritData = await resMerit.json();
    if (resSentinels && resSentinels.ok) sentinelsData = await resSentinels.json();
  } catch (_) {
    // Handled fail-closed below
  }

  nexusState.liveNodeMerit = meritData;
  nexusState.liveNodeStats = nodeStats;

  if (sentinelsData && Array.isArray(sentinelsData.sentinels)) {
    renderNexusSentinels(sentinelsData.sentinels);
  }

  // Fail closed when /api/mesh/health is unavailable or returns zero nodes (never synthesize HEALTHY 100%)
  if (!meshData || !Array.isArray(meshData.nodes) || meshData.nodes.length === 0) {
    renderOfflineTelemetryState(fetchTelemetryData);
    populateBadgeNodeSelect();
    updateBadgeMilestoneOptions(null);
    updateBadgeStudioPreview();
    return;
  }

  nexusState.telemetryOnline = true;
  nexusState.liveTopologyData = meshData;
  if (!nexusState.selectedNodeId || !meshData.nodes.some((n) => n.node_id === nexusState.selectedNodeId)) {
    nexusState.selectedNodeId = meshData.nodes[0].node_id;
  }

  const selectEl = document.getElementById('vitals-node-select');
  if (selectEl) {
    const frag = document.createDocumentFragment();
    meshData.nodes.forEach((n) => {
      const suffix = n.is_local ? '(Local Node)' : `(${n.role || 'Peer'})`;
      frag.appendChild(
        createEl(
          'option',
          { value: n.node_id, selected: n.node_id === nexusState.selectedNodeId },
          `${n.alias || n.node_id} ${suffix}`
        )
      );
    });
    selectEl.replaceChildren(frag);
  }

  populateBadgeNodeSelect();
  const badgeNodeSel = document.getElementById('badge-node-select');
  const selectedBadgeNode = meshData.nodes.find((n) => n.node_id === badgeNodeSel?.value) || meshData.nodes[0];
  updateBadgeMilestoneOptions(selectedBadgeNode);
  updateBadgeStudioPreview();

  updateDomMetrics(meshData, nodeStats, handleNodeSelection);
  renderMeritGrid(meshData, updateBadgeStudioPreview, fetchTelemetryData);
  initMeshCanvas(meshData, fetchTelemetryData);
}

function switchLeaderboardSubtab(subtab) {
  const btnNodes = document.getElementById('btn-subtab-nodes');
  const btnWorkers = document.getElementById('btn-subtab-workers');
  const vNodes = document.getElementById('view-nodes-leaderboard');
  const vWorkers = document.getElementById('view-workers-leaderboard');
  const filters = document.getElementById('worker-filters');

  if (subtab === 'workers') {
    if (btnNodes) btnNodes.className = 'lens-stepper-btn';
    if (btnWorkers) btnWorkers.className = 'lens-stepper-btn active-lens';
    if (vNodes) vNodes.style.display = 'none';
    if (vWorkers) vWorkers.style.display = 'block';
    if (filters) filters.style.display = 'flex';
    if (window.CredenceWS && window.CredenceWS.fetchWorkerLeaderboard) {
      window.CredenceWS.fetchWorkerLeaderboard();
    }
  } else {
    if (btnNodes) btnNodes.className = 'lens-stepper-btn active-lens';
    if (btnWorkers) btnWorkers.className = 'lens-stepper-btn';
    if (vNodes) vNodes.style.display = 'block';
    if (vWorkers) vWorkers.style.display = 'none';
    if (filters) filters.style.display = 'none';
  }
}

function handleNexusRouting() {
  const hash = (window.location.hash || '').replace(/^#/, '').trim();
  const ctrl = nexusState.wsController;
  if (hash.startsWith('worker/')) {
    const pubkey = hash.replace('worker/', '').trim();
    if (ctrl && ctrl.switchTab) ctrl.switchTab('leaderboard');
    switchLeaderboardSubtab('workers');
    if (pubkey && window.CredenceWS && window.CredenceWS.openWorkerDossier) {
      window.CredenceWS.openWorkerDossier(pubkey);
    }
    return;
  }
  const tabMap = {
    merit: 'merit',
    badges: 'merit',
    studio: 'studio',
    admin: 'admin',
    nodes: 'nodes',
    mesh: 'topology',
    topology: 'topology',
    leaderboard: 'leaderboard',
    workers: 'leaderboard',
  };
  if (hash && tabMap[hash] && ctrl && ctrl.switchTab) {
    ctrl.switchTab(tabMap[hash]);
    if (hash === 'workers') {
      switchLeaderboardSubtab('workers');
    }
  }
}

window.renderAdminView = renderAdminView;
window.selectNodeForVitals = selectNodeForVitals;
window.fetchTelemetryData = fetchTelemetryData;
window.switchLeaderboardSubtab = switchLeaderboardSubtab;
window.openBadgeVerificationModal = openBadgeVerificationModal;
window.runModalVerification = runModalVerification;
window.closeBadgeVerificationModal = closeBadgeVerificationModal;
window.setStudioModality = setStudioModality;
window.updateBadgeStudioPreview = updateBadgeStudioPreview;
window.switchEmbedSnippet = switchEmbedSnippet;
window.showToast = showToast;
window.addEventListener('credence-auth-changed', renderAdminView);

window.addEventListener('DOMContentLoaded', () => {
  nexusState.wsController = initWorkstation({
    defaultTab: 'topology',
    onTabChange: (tab) => {
      if (tab === 'admin') renderAdminView();
      if (tab === 'merit' || tab === 'badges') {
        renderMeritGrid(nexusState.liveTopologyData, updateBadgeStudioPreview, fetchTelemetryData);
      }
      if (tab === 'studio') updateBadgeStudioPreview();
      if (tab === 'leaderboard') {
        if (window.CredenceWS && window.CredenceWS.fetchWorkerLeaderboard) {
          window.CredenceWS.fetchWorkerLeaderboard();
        }
      }
    },
  });

  renderAdminView();
  initBadgeStudioEvents();
  fetchTelemetryData();
  loadPeersManifest();
  handleNexusRouting();
  window.addEventListener('hashchange', handleNexusRouting);
});
