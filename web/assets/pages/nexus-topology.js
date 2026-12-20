/**
 * Credence Nexus Mesh Topology Canvas Renderer.
 * Renders live peered/standalone topology nodes or a fail-closed `.ws-empty-card` when offline.
 */

import { showToast } from '../credence-workstation.js';
import { buildOfflineEmptyCard } from './nexus-state.js';

export function initMeshCanvas(data, onRetry = null) {
  const canvas = document.getElementById('mesh-canvas');
  const emptyContainer = document.getElementById('topology-empty-container');
  if (!canvas) return;

  const nodes = Array.isArray(data?.nodes) ? data.nodes : [];
  const edges = Array.isArray(data?.edges) ? data.edges : [];

  if (nodes.length === 0) {
    canvas.style.display = 'none';
    const ctx = canvas.getContext('2d');
    if (ctx) {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
    }
    if (emptyContainer) {
      emptyContainer.style.display = 'flex';
      emptyContainer.replaceChildren(
        buildOfflineEmptyCard(
          'Node telemetry unreachable — retry or configure endpoint',
          'Mesh topology requires live /api/mesh/health data. No synthetic fallback nodes will be displayed.',
          onRetry
        )
      );
    }
    return;
  }

  canvas.style.display = 'block';
  if (emptyContainer) {
    emptyContainer.style.display = 'none';
    emptyContainer.replaceChildren();
  }

  const ctx = canvas.getContext('2d');
  if (!ctx) return;

  function resize() {
    canvas.width = canvas.parentElement?.clientWidth || 720;
    canvas.height = canvas.parentElement?.clientHeight || 480;
  }
  resize();

  const nodeCount = nodes.length;
  const cx = canvas.width / 2;
  const cy = canvas.height / 2;

  let animPhase = 0;
  const posMap = {};

  canvas.style.cursor = 'pointer';
  canvas.onclick = (evt) => {
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const mouseX = (evt.clientX - rect.left) * (canvas.width / rect.width);
    const mouseY = (evt.clientY - rect.top) * (canvas.height / rect.height);

    if (nodeCount === 1) {
      const dist = Math.hypot(mouseX - cx, mouseY - cy);
      if (dist <= 45) {
        if (typeof window.selectNodeForVitals === 'function') {
          window.selectNodeForVitals(nodes[0].node_id);
        }
        if (window.CredenceWS && window.CredenceWS.switchTab) {
          window.CredenceWS.switchTab('vitals');
        }
        showToast(`Inspecting node: ${nodes[0].alias || nodes[0].node_id}`, 'info');
      }
    } else {
      for (const p of Object.values(posMap)) {
        const dist = Math.hypot(mouseX - p.x, mouseY - p.y);
        if (dist <= 25) {
          if (typeof window.selectNodeForVitals === 'function') {
            window.selectNodeForVitals(p.node.node_id);
          }
          if (window.CredenceWS && window.CredenceWS.switchTab) {
            window.CredenceWS.switchTab('vitals');
          }
          showToast(`Inspecting node: ${p.node.alias || p.node.node_id}`, 'info');
          break;
        }
      }
    }
  };

  function renderFrame() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    animPhase += 0.02;

    if (nodeCount === 1) {
      const n = nodes[0];
      const pulse1 = animPhase % 2;
      const pulse2 = (animPhase + 1) % 2;

      ctx.strokeStyle = `rgba(56, 189, 248, ${Math.max(0, 0.5 - pulse1 * 0.25)})`;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(cx, cy, 40 + pulse1 * 60, 0, 2 * Math.PI);
      ctx.stroke();

      ctx.strokeStyle = `rgba(74, 222, 128, ${Math.max(0, 0.5 - pulse2 * 0.25)})`;
      ctx.beginPath();
      ctx.arc(cx, cy, 40 + pulse2 * 60, 0, 2 * Math.PI);
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(cx, cy, 14, 0, 2 * Math.PI);
      ctx.fillStyle = '#38bdf8';
      ctx.shadowBlur = 20;
      ctx.shadowColor = '#38bdf8';
      ctx.fill();
      ctx.shadowBlur = 0;

      ctx.fillStyle = '#f8fafc';
      ctx.font = 'bold 13px ui-monospace, monospace';
      ctx.textAlign = 'center';
      ctx.fillText(`🛡️ ${n.alias || n.node_id || 'local-node'} [PRIMARY]`, cx, cy - 26);

      ctx.fillStyle = '#94a3b8';
      ctx.font = '11px ui-monospace, monospace';
      ctx.fillText('STANDALONE MODE • Click node to view vitals', cx, cy + 34);
      ctx.fillText('Quorum Formulation: N=1 (f=0 Faults)', cx, cy + 50);
    } else {
      const radius = Math.max(60, Math.min(cx, cy) - 50);

      nodes.forEach((n, idx) => {
        const angle = (idx / nodeCount) * 2 * Math.PI;
        posMap[n.node_id] = {
          x: cx + radius * Math.cos(angle),
          y: cy + radius * Math.sin(angle),
          node: n,
        };
      });

      edges.forEach((e) => {
        const p1 = posMap[e.source];
        const p2 = posMap[e.target];
        if (p1 && p2) {
          ctx.strokeStyle = 'rgba(56, 189, 248, 0.3)';
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(p1.x, p1.y);
          ctx.lineTo(p2.x, p2.y);
          ctx.stroke();
        }
      });

      Object.values(posMap).forEach((p) => {
        const isLocal = Boolean(p.node.is_local);
        ctx.beginPath();
        ctx.arc(p.x, p.y, isLocal ? 10 : 7, 0, 2 * Math.PI);
        ctx.fillStyle = isLocal ? '#38bdf8' : '#4ade80';
        ctx.shadowBlur = isLocal ? 14 : 8;
        ctx.shadowColor = isLocal ? '#38bdf8' : '#4ade80';
        ctx.fill();
        ctx.shadowBlur = 0;

        ctx.fillStyle = '#cbd5e1';
        ctx.font = '10px ui-monospace, monospace';
        ctx.textAlign = 'center';
        ctx.fillText(String(p.node.alias || p.node.node_id || 'peer'), p.x, p.y - 12);
      });
    }
  }

  renderFrame();
}
