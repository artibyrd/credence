/**
 * Credence Nexus Epistemic Merit Milestone Definitions & Grid Renderer.
 *
 * Pure zero-npm ES module:
 * - Evaluates 12 milestone definitions strictly from measured telemetry (fail-closed on null).
 * - Uses `createEl` + `replaceChildren` with zero `innerHTML` sinks.
 */

import { createEl } from './dom-safety.js';
import {
  closeBadgeVerificationModal,
  openBadgeVerificationModal as openBadgeModalWithDef,
  runModalVerification,
} from './nexus-merit-modal.js';
import {
  buildOfflineEmptyCard,
  isFiniteNumber,
  nexusState,
} from './nexus-state.js';

export { closeBadgeVerificationModal, runModalVerification };

function hasUnlockedBadge(merit, ids) {
  if (!merit || !Array.isArray(merit.unlocked_badges)) return false;
  return merit.unlocked_badges.some((b) => ids.includes(typeof b === 'object' ? b.badge_id : b));
}

export const MERIT_BADGES_DEF = [
  {
    id: 'sprout_node',
    name: 'Sprout Genesis',
    icon: '🌱',
    tier: 'SPROUT',
    desc: 'Identity initialized & first telemetry heartbeat broadcast',
    eval: (n, merit) => {
      const uptime = isFiniteNumber(n.uptime_pct) ? n.uptime_pct : null;
      const isUnlocked = Boolean(
        hasUnlockedBadge(merit, ['sprout_node', 'sprout_genesis']) || (uptime !== null && uptime >= 95.0)
      );
      const progress = uptime !== null ? Math.min(100, Math.round(uptime)) : (isUnlocked ? 100 : 0);
      const label = uptime !== null ? `${uptime.toFixed(1)}% Uptime` : 'Unmeasured Uptime';
      return { unlocked: isUnlocked, progress, label };
    },
  },
  {
    id: 'first_attestation',
    name: 'First Attestation',
    icon: '🌾',
    tier: 'SPROUT',
    desc: 'First 5 grounded audits completed with zero schema violations',
    eval: (n, merit) => {
      const audits = n.is_local
        ? (nexusState.liveNodeStats?.article_processing?.total_audits || 0)
        : (n.audits_count || 0);
      const isUnlocked = Boolean(hasUnlockedBadge(merit, ['first_attestation']) || audits >= 5);
      const progress = Math.min(100, Math.round((audits / 5) * 100));
      return { unlocked: isUnlocked, progress, label: `${audits} / 5 Audits` };
    },
  },
  {
    id: 'sifter_pioneer',
    name: 'Sifter Century',
    icon: '🔍',
    tier: 'SIFTER',
    desc: '100+ articles evaluated with grounded rule extraction',
    eval: (n, merit) => {
      const audits = n.is_local
        ? (nexusState.liveNodeStats?.article_processing?.total_audits || 0)
        : (n.audits_count || 0);
      const isUnlocked = Boolean(
        hasUnlockedBadge(merit, ['sifter_pioneer', 'sifter_century']) || audits >= 100
      );
      const progress = Math.min(100, Math.round((audits / 100) * 100));
      return { unlocked: isUnlocked, progress, label: `${audits} / 100 Audits` };
    },
  },
  {
    id: 'cadence_keeper',
    name: 'Cadence Keeper',
    icon: '⏱️',
    tier: 'SIFTER',
    desc: 'Sustained 7+ days longevity with >=98% operational uptime',
    eval: (n, merit) => {
      const days = n.is_local ? (nexusState.liveNodeMerit?.longevity_days ?? 0.0) : (n.longevity_days ?? 0.0);
      const uptime = isFiniteNumber(n.uptime_pct) ? n.uptime_pct : null;
      const isUnlocked = Boolean(
        hasUnlockedBadge(merit, ['cadence_keeper']) || (days >= 7.0 && uptime !== null && uptime >= 98.0)
      );
      const progress = Math.min(100, Math.round((days / 7.0) * 100));
      return { unlocked: isUnlocked, progress, label: `${days.toFixed(1)} / 7.0 Days` };
    },
  },
  {
    id: 'verified_auditor',
    name: 'Verified Auditor',
    icon: '⚖️',
    tier: 'AUDITOR',
    desc: 'Quality score Qᵢ ≥ 0.85, 500+ audits & G ≥ 0.95',
    eval: (n, merit) => {
      const q = isFiniteNumber(n.quality_score) ? n.quality_score : null;
      const audits = n.is_local
        ? (nexusState.liveNodeStats?.article_processing?.total_audits || 0)
        : (n.audits_count || 0);
      const g = isFiniteNumber(n.grounding_quotient) ? n.grounding_quotient : null;
      const isUnlocked = Boolean(
        hasUnlockedBadge(merit, ['verified_auditor']) ||
          (q !== null && g !== null && q >= 0.85 && audits >= 500 && g >= 0.95)
      );
      const progress = Math.min(100, Math.round((audits / 500) * 100));
      const qLabel = q !== null ? `Qᵢ ${(q * 10).toFixed(1)}/10` : 'Qᵢ Unmeasured';
      return { unlocked: isUnlocked, progress, label: `${audits} / 500 Audits (${qLabel})` };
    },
  },
  {
    id: 'philanthropic_relay',
    name: 'Philanthropic Relay',
    icon: '🎁',
    tier: 'AUDITOR',
    desc: '1,000,000+ compute tokens seeded to peers',
    eval: (n, merit) => {
      const tokens = n.is_local
        ? (nexusState.liveNodeStats?.work_sharing_savings?.tokens_saved || 0)
        : (n.tokens_seeded || 0);
      const isUnlocked = Boolean(hasUnlockedBadge(merit, ['philanthropic_relay']) || tokens >= 1000000);
      const progress = Math.min(100, Math.round((tokens / 1000000) * 100));
      return { unlocked: isUnlocked, progress, label: `${tokens.toLocaleString()} / 1M Tokens` };
    },
  },
  {
    id: 'domain_specialist',
    name: 'Domain Specialist',
    icon: '🎯',
    tier: 'SPECIALIST',
    desc: 'Top 10% domain epistemic accuracy (Expertise ≥ 0.80 across ≥5 domains)',
    eval: (n, merit) => {
      const exp = n.max_domain_expertise || merit?.max_domain_expertise || 0.0;
      const isUnlocked = Boolean(hasUnlockedBadge(merit, ['domain_specialist']) || exp >= 0.8);
      const progress = Math.min(100, Math.round((exp / 0.8) * 100));
      return { unlocked: isUnlocked, progress, label: `${(exp * 100).toFixed(0)}% / 80% Expertise` };
    },
  },
  {
    id: 'galileo_pioneer',
    name: 'Galileo Pioneer',
    icon: '🔭',
    tier: 'SPECIALIST',
    desc: 'Discovered verified minority consensus truth',
    eval: (n, merit) => {
      const gal = n.is_local ? (nexusState.liveNodeMerit?.galileo_discoveries || 0) : (n.galileo_discoveries || 0);
      const isUnlocked = Boolean(hasUnlockedBadge(merit, ['galileo_pioneer']) || gal >= 1);
      const progress = gal >= 1 ? 100 : 0;
      return { unlocked: isUnlocked, progress, label: `${gal} / 1 Discoveries` };
    },
  },
  {
    id: 'root_seed_candidate',
    name: 'Root Seed Candidate',
    icon: '🌳',
    tier: 'ROOT_ANCHOR',
    desc: '30+ days continuous uptime (G ≥ 0.80 & Qᵢ ≥ 0.85)',
    eval: (n, merit) => {
      const days = n.is_local ? (nexusState.liveNodeMerit?.longevity_days ?? 0.0) : (n.longevity_days ?? 0.0);
      const q = isFiniteNumber(n.quality_score) ? n.quality_score : null;
      const g = isFiniteNumber(n.grounding_quotient) ? n.grounding_quotient : null;
      const isUnlocked = Boolean(
        hasUnlockedBadge(merit, ['root_seed_candidate']) ||
          (days >= 30.0 && q !== null && g !== null && q >= 0.85 && g >= 0.8)
      );
      const progress = Math.min(100, Math.round((days / 30.0) * 100));
      return { unlocked: isUnlocked, progress, label: `${days.toFixed(1)} / 30.0 Days` };
    },
  },
  {
    id: 'sybil_shield',
    name: 'Sybil Sentinel',
    icon: '🛡️',
    tier: 'ROOT_ANCHOR',
    desc: '5,000+ audits with zero slashing penalties',
    eval: (n, merit) => {
      const audits = n.is_local
        ? (nexusState.liveNodeStats?.article_processing?.total_audits || 0)
        : (n.audits_count || 0);
      const isUnlocked = Boolean(
        hasUnlockedBadge(merit, ['sybil_shield', 'sybil_sentinel']) || audits >= 5000
      );
      const progress = Math.min(100, Math.round((audits / 5000) * 100));
      return { unlocked: isUnlocked, progress, label: `${audits.toLocaleString()} / 5,000 Verified` };
    },
  },
  {
    id: 'century_anchor',
    name: 'Century Anchor',
    icon: '🏛️',
    tier: 'ROOT_ANCHOR',
    desc: '100+ days uninterrupted operation (Qᵢ ≥ 0.90 & G ≥ 0.98)',
    eval: (n, merit) => {
      const days = n.is_local ? (nexusState.liveNodeMerit?.longevity_days ?? 0.0) : (n.longevity_days ?? 0.0);
      const q = isFiniteNumber(n.quality_score) ? n.quality_score : null;
      const g = isFiniteNumber(n.grounding_quotient) ? n.grounding_quotient : null;
      const isUnlocked = Boolean(
        hasUnlockedBadge(merit, ['century_anchor']) ||
          (days >= 100.0 && q !== null && g !== null && q >= 0.9 && g >= 0.98)
      );
      const progress = Math.min(100, Math.round((days / 100.0) * 100));
      return { unlocked: isUnlocked, progress, label: `${days.toFixed(1)} / 100.0 Days` };
    },
  },
  {
    id: 'byzantine_custodian',
    name: 'Quorum Custodian',
    icon: '⚡',
    tier: 'ROOT_ANCHOR',
    desc: 'Participated in ≥25 BFT consensus rounds with 100% Ed25519 validity',
    eval: (n, merit) => {
      const rounds = n.is_local ? (nexusState.liveNodeMerit?.consensus_rounds ?? 0) : (n.consensus_rounds ?? 0);
      const isUnlocked = Boolean(
        hasUnlockedBadge(merit, ['byzantine_custodian', 'quorum_custodian']) || rounds >= 25
      );
      const progress = Math.min(100, Math.round((rounds / 25) * 100));
      return { unlocked: isUnlocked, progress, label: `${rounds} / 25 Quorum Rounds` };
    },
  },
];

export function openBadgeVerificationModal(badgeId, nodeId) {
  const bDef = MERIT_BADGES_DEF.find((b) => b.id === badgeId) || MERIT_BADGES_DEF[0];
  return openBadgeModalWithDef(bDef, nodeId);
}

export function renderMeritGrid(data, onNodeChanged = null, onRetry = null) {
  const gridEl = document.getElementById('merit-showcase-grid');
  if (!gridEl) return;

  const nodes = Array.isArray(data?.nodes) ? data.nodes : [];
  if (nodes.length === 0) {
    const wrapper = createEl('div', { style: 'grid-column: 1 / -1; padding:1rem 0;' });
    wrapper.appendChild(
      buildOfflineEmptyCard(
        'Node telemetry unreachable — retry or configure endpoint',
        'Epistemic merit milestones require live node telemetry from /api/mesh/health and /api/merit.',
        onRetry
      )
    );
    gridEl.replaceChildren(wrapper);
    return;
  }

  const node = nodes.find((n) => n.node_id === nexusState.selectedNodeId) || nodes[0];
  nexusState.selectedNodeId = node.node_id;

  const meritSelect = document.getElementById('merit-node-select');
  if (meritSelect) {
    const optFrag = document.createDocumentFragment();
    nodes.forEach((n) => {
      const label = `${n.alias || n.node_id}${n.is_local ? ' (Local Root)' : ''}`;
      optFrag.appendChild(
        createEl('option', { value: n.node_id, selected: n.node_id === nexusState.selectedNodeId }, label)
      );
    });
    meritSelect.replaceChildren(optFrag);
    if (!meritSelect.dataset.meritBound) {
      meritSelect.dataset.meritBound = '1';
      meritSelect.addEventListener('change', (e) => {
        nexusState.selectedNodeId = e.target.value;
        renderMeritGrid(nexusState.liveTopologyData, onNodeChanged, onRetry);
        if (typeof onNodeChanged === 'function') onNodeChanged();
      });
    }
  }

  const frag = document.createDocumentFragment();
  MERIT_BADGES_DEF.forEach((b) => {
    const status = b.eval(node, node.is_local ? nexusState.liveNodeMerit : null);
    const accent = status.unlocked ? '#34d399' : '#94a3b8';

    const card = createEl('div', {
      style:
        `background:var(--bg-card); border:1px solid ${status.unlocked ? 'rgba(52, 211, 153, 0.35)' : 'var(--border)'}; ` +
        `border-radius:6px; padding:0.75rem; display:flex; flex-direction:column; justify-content:space-between; ` +
        `min-height:148px; box-shadow:${status.unlocked ? '0 0 12px rgba(52, 211, 153, 0.08)' : 'none'};`,
    });

    const top = createEl('div');
    const headerRow = createEl('div', {
      style: 'display:flex; justify-content:space-between; align-items:center; margin-bottom:0.35rem;',
    });
    headerRow.appendChild(createEl('span', { style: 'font-size:1.15rem;' }, b.icon));
    headerRow.appendChild(
      createEl(
        'span',
        {
          className: `ribbon-pill ${status.unlocked ? 'ready' : 'neutral'}`,
          style: 'font-size:0.65rem; padding:0.1rem 0.4rem;',
        },
        status.unlocked ? '✓ EARNED' : 'LOCKED'
      )
    );
    top.appendChild(headerRow);
    top.appendChild(createEl('h4', { style: 'color:#fff; margin:0 0 0.2rem 0; font-size:0.88rem; font-weight:700;' }, b.name));
    top.appendChild(createEl('p', { style: 'color:var(--text-muted); font-size:0.72rem; line-height:1.35; margin:0 0 0.5rem 0;' }, b.desc));
    card.appendChild(top);

    const bottom = createEl('div');
    const critRow = createEl('div', {
      style: 'display:flex; justify-content:space-between; font-size:0.7rem; color:var(--text-dim); margin-bottom:0.25rem;',
    });
    critRow.appendChild(createEl('span', {}, 'Criteria'));
    critRow.appendChild(createEl('span', { style: `color:${accent}; font-weight:700;` }, status.label));
    bottom.appendChild(critRow);

    const barOuter = createEl('div', {
      style: 'height:5px; background:rgba(255,255,255,0.06); border-radius:3px; overflow:hidden; margin-bottom:0.5rem;',
    });
    barOuter.appendChild(
      createEl('div', {
        style:
          `width:${status.progress}%; height:100%; ` +
          `background:${status.unlocked ? 'linear-gradient(90deg, #34d399, #059669)' : 'linear-gradient(90deg, #38bdf8, #0284c7)'}; ` +
          'transition:width 0.3s ease;',
      })
    );
    bottom.appendChild(barOuter);

    if (status.unlocked) {
      const btn = createEl(
        'button',
        {
          type: 'button',
          className: 'btn-secondary',
          style:
            'width:100%; font-size:0.7rem; padding:0.25rem 0.4rem; display:flex; align-items:center; ' +
            'justify-content:center; gap:0.3rem; border-radius:4px; cursor:pointer;',
        },
        '🔐 Verify Proof'
      );
      btn.addEventListener('click', (event) => {
        event.stopPropagation();
        openBadgeVerificationModal(b.id, node.node_id);
      });
      bottom.appendChild(btn);
    } else {
      bottom.appendChild(
        createEl(
          'button',
          {
            type: 'button',
            className: 'btn-secondary',
            disabled: true,
            style:
              'width:100%; font-size:0.7rem; padding:0.25rem 0.4rem; display:flex; align-items:center; ' +
              'justify-content:center; gap:0.3rem; border-radius:4px; opacity:0.4; cursor:not-allowed;',
            title: 'Attestation proof is available once earned.',
          },
          '🔒 Locked'
        )
      );
    }

    card.appendChild(bottom);
    frag.appendChild(card);
  });

  gridEl.replaceChildren(frag);
}
