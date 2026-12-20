/**
 * Credence Nexus Badge Verification Modal & Real WebCrypto Proof Inspector.
 * Pure zero-npm ES module (zero fake fallback keys/signatures, zero innerHTML sinks).
 */

import { createEl } from './dom-safety.js';
import {
  canonicalizeJson,
  showToast,
  verifyEd25519Signature,
} from '../credence-workstation.js';
import {
  buildOfflineEmptyCard,
  isFiniteNumber,
  nexusState,
} from './nexus-state.js';

export async function openBadgeVerificationModal(badgeDef, nodeId) {
  const container = document.getElementById('credence-modal-container');
  if (!container) return;

  const nodes = Array.isArray(nexusState.liveTopologyData?.nodes) ? nexusState.liveTopologyData.nodes : [];
  const node = nodes.find((n) => n.node_id === (nodeId || nexusState.selectedNodeId)) || nodes[0] || null;
  const merit = node && node.is_local ? nexusState.liveNodeMerit : null;

  const overlay = createEl('div', {
    id: 'badge-verify-modal-overlay',
    style:
      'position:fixed; inset:0; background:rgba(2,6,23,0.85); backdrop-filter:blur(8px); z-index:99999; ' +
      'display:flex; align-items:center; justify-content:center; padding:1.5rem;',
  });
  overlay.addEventListener('click', (evt) => {
    if (evt.target === overlay) closeBadgeVerificationModal();
  });

  const modal = createEl('div', {
    style:
      'background:var(--bg-card); border:1px solid var(--border); border-radius:12px; max-width:680px; width:100%; ' +
      'max-height:90vh; overflow-y:auto; box-shadow:0 25px 50px -12px rgba(0,0,0,0.7); ' +
      'display:flex; flex-direction:column; gap:1.1rem; padding:1.5rem; position:relative;',
  });

  const head = createEl('div', {
    style: 'display:flex; justify-content:space-between; align-items:flex-start; border-bottom:1px solid var(--border); padding-bottom:1rem;',
  });
  const headLeft = createEl('div', { style: 'display:flex; align-items:center; gap:0.75rem;' });
  headLeft.appendChild(createEl('span', { style: 'font-size:2rem;' }, badgeDef.icon));
  const headMeta = createEl('div');
  headMeta.appendChild(createEl('h3', { style: 'margin:0; color:#fff; font-size:1.15rem;' }, badgeDef.name));
  headMeta.appendChild(
    createEl(
      'span',
      { style: 'font-size:0.8rem; color:var(--text-dim);' },
      `Tier: ${badgeDef.tier} • Node: ${node ? (node.alias || node.node_id) : 'Unavailable'}`
    )
  );
  headLeft.appendChild(headMeta);
  head.appendChild(headLeft);

  const closeBtn = createEl(
    'button',
    { type: 'button', style: 'background:none; border:none; color:var(--text-muted); font-size:1.25rem; cursor:pointer; padding:0.25rem;' },
    '✕'
  );
  closeBtn.addEventListener('click', closeBadgeVerificationModal);
  head.appendChild(closeBtn);
  modal.appendChild(head);

  if (!node || !merit || !merit.node_pubkey) {
    modal.appendChild(
      buildOfflineEmptyCard(
        'Signed merit attestation unavailable',
        'No live Ed25519-signed /api/merit envelope is loaded for this node. Nexus never synthesizes fallback cryptographic proofs.'
      )
    );
    nexusState.activeVerificationModalData = null;
  } else {
    const unlockedIds = Array.isArray(merit.unlocked_badges)
      ? merit.unlocked_badges.map((b) => (typeof b === 'object' ? b.badge_id : b)).filter(Boolean).sort()
      : [];

    const canonicalPayload = {
      grounding_ratio: isFiniteNumber(merit.grounding_ratio) ? merit.grounding_ratio : null,
      issued_at: merit.issued_at || null,
      longevity_days: isFiniteNumber(merit.longevity_days) ? merit.longevity_days : 0.0,
      node_alias: merit.node_alias || node.alias || node.node_id,
      node_pubkey: merit.node_pubkey,
      quality_score: isFiniteNumber(merit.quality_score) ? merit.quality_score : null,
      tier: merit.tier || 'SPROUT',
      tokens_seeded: isFiniteNumber(merit.tokens_seeded) ? merit.tokens_seeded : 0,
      unlocked_badges: unlockedIds,
      uptime_ratio: isFiniteNumber(merit.uptime_ratio) ? merit.uptime_ratio : null,
    };

    nexusState.activeVerificationModalData = {
      canonicalPayload,
      signature: merit.signature || null,
      node_pubkey: merit.node_pubkey,
      canonical_sha256: merit.canonical_sha256 || null,
    };

    const custody = createEl('div', {
      style: 'background:rgba(0,0,0,0.3); border:1px solid var(--border); border-radius:8px; padding:1rem; display:flex; flex-direction:column; gap:0.55rem; font-size:0.8rem;',
    });
    const pkHead = createEl('div', { style: 'display:flex; justify-content:space-between; align-items:center;' });
    pkHead.appendChild(
      createEl('span', { style: 'color:var(--text-dim); font-weight:600; text-transform:uppercase; font-size:0.72rem;' }, '1. Ed25519 Signer Public Key')
    );
    const copyPkBtn = createEl('button', { type: 'button', className: 'btn-secondary', style: 'font-size:0.7rem; padding:0.15rem 0.4rem;' }, 'Copy');
    copyPkBtn.addEventListener('click', () => {
      if (navigator.clipboard) navigator.clipboard.writeText(merit.node_pubkey).catch(() => {});
      showToast('Public key copied!', 'success');
    });
    pkHead.appendChild(copyPkBtn);
    custody.appendChild(pkHead);
    custody.appendChild(
      createEl('code', { style: 'background:#020617; color:#38bdf8; padding:0.4rem 0.6rem; border-radius:4px; font-size:0.75rem; word-break:break-all;' }, merit.node_pubkey)
    );
    custody.appendChild(
      createEl('span', { style: 'color:var(--text-dim); font-weight:600; text-transform:uppercase; font-size:0.72rem; margin-top:0.25rem;' }, '2. Canonical Envelope Digest (SHA-256)')
    );
    custody.appendChild(
      createEl('code', { id: 'modal-digest-display', style: 'background:#020617; color:#34d399; padding:0.4rem 0.6rem; border-radius:4px; font-size:0.75rem; word-break:break-all;' }, merit.canonical_sha256 || 'Uncomputed')
    );
    custody.appendChild(
      createEl('span', { style: 'color:var(--text-dim); font-weight:600; text-transform:uppercase; font-size:0.72rem; margin-top:0.25rem;' }, '3. Cryptographic Signature (Ed25519)')
    );
    custody.appendChild(
      createEl('code', { style: 'background:#020617; color:#cbd5e1; padding:0.4rem 0.6rem; border-radius:4px; font-size:0.72rem; word-break:break-all;' }, merit.signature || 'Unsigned')
    );
    modal.appendChild(custody);

    const sandbox = createEl('div', {
      style: 'border:1px solid var(--border); border-radius:8px; padding:1rem; background:rgba(0,0,0,0.2);',
    });
    const btnRow = createEl('div', { style: 'display:flex; gap:0.6rem; flex-wrap:wrap; margin-bottom:0.85rem;' });
    const verifyBtn = createEl('button', { type: 'button', className: 'btn-secondary', style: 'font-size:0.75rem; padding:0.4rem 0.75rem; cursor:pointer;' }, '⚡ Run Authentic WebCrypto Verification');
    verifyBtn.addEventListener('click', () => runModalVerification(false));
    const forgeBtn = createEl('button', { type: 'button', className: 'btn-secondary', style: 'font-size:0.75rem; padding:0.4rem 0.75rem; border-color:#f43f5e; color:#fda4af; cursor:pointer;' }, '⚠️ Simulate Forging Root Seed Candidate');
    forgeBtn.addEventListener('click', () => runModalVerification(true));
    btnRow.appendChild(verifyBtn);
    btnRow.appendChild(forgeBtn);
    sandbox.appendChild(btnRow);
    sandbox.appendChild(
      createEl(
        'div',
        { id: 'modal-sandbox-output', style: 'background:#020617; border:1px solid var(--border); border-radius:6px; padding:0.75rem; font-family:monospace; font-size:0.75rem; color:#38bdf8; line-height:1.5; white-space:pre-line;' },
        'Click a button above to run real-time in-browser WebCrypto verification.'
      )
    );
    modal.appendChild(sandbox);

    const details = createEl('details', { style: 'background:rgba(0,0,0,0.25); border:1px solid var(--border); border-radius:8px; padding:0.75rem;' });
    details.appendChild(createEl('summary', { style: 'cursor:pointer; font-size:0.8rem; font-weight:700; color:var(--text-dim); text-transform:uppercase;' }, 'View Raw RFC 8785 Canonical JSON Envelope'));
    details.appendChild(createEl('pre', { style: 'margin:0.75rem 0 0 0; background:#020617; color:#38bdf8; padding:0.75rem; border-radius:6px; font-size:0.72rem; overflow-x:auto;' }, JSON.stringify(canonicalPayload, null, 2)));
    modal.appendChild(details);
  }

  const footer = createEl('div', {
    style: 'display:flex; justify-content:space-between; align-items:center; font-size:0.75rem; color:var(--text-dim); padding-top:0.5rem; border-top:1px solid var(--border);',
  });
  footer.appendChild(createEl('a', { href: '/api/merit', target: '_blank', rel: 'noopener noreferrer', style: 'color:#38bdf8; text-decoration:none;' }, '📄 View /api/merit JSON Endpoint →'));
  const footerClose = createEl('button', { type: 'button', className: 'btn-secondary', style: 'padding:0.35rem 0.75rem; font-size:0.78rem; cursor:pointer;' }, 'Close Inspector');
  footerClose.addEventListener('click', closeBadgeVerificationModal);
  footer.appendChild(footerClose);
  modal.appendChild(footer);

  overlay.appendChild(modal);
  container.replaceChildren(overlay);
}

export async function runModalVerification(simulateForgery = false) {
  const outEl = document.getElementById('modal-sandbox-output');
  if (!outEl || !nexusState.activeVerificationModalData) return;

  const data = JSON.parse(JSON.stringify(nexusState.activeVerificationModalData));
  if (simulateForgery) {
    data.canonicalPayload.tier = 'ROOT_ANCHOR';
    data.canonicalPayload.quality_score = 1.0;
    data.canonicalPayload.unlocked_badges = ['century_anchor', 'root_seed_candidate', 'sprout_node'];
  }

  const canonicalStr = canonicalizeJson(data.canonicalPayload);
  const hashBuf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(canonicalStr));
  const hashHex = Array.from(new Uint8Array(hashBuf), (b) => b.toString(16).padStart(2, '0')).join('');
  const computedDigest = `sha256:${hashHex}`;

  const sigCheck = data.signature
    ? await verifyEd25519Signature(canonicalStr, data.signature, data.node_pubkey)
    : { valid: false, error: 'Envelope unsigned' };

  if (sigCheck.valid === true) {
    outEl.style.borderColor = '#059669';
    outEl.style.color = '#34d399';
    outEl.textContent = [
      '✅ CRYPTOGRAPHIC VERIFICATION PASSED • ED25519 AUTHENTIC',
      `• Signer: ${data.node_pubkey.slice(0, 16)}`,
      `• Canonical SHA-256: ${computedDigest}`,
      '• Verdict: AUTHENTIC ATTESTATION ENVELOPE (Ed25519 signature verified via WebCrypto).',
    ].join('\n');
  } else {
    outEl.style.borderColor = '#f43f5e';
    outEl.style.color = '#fda4af';
    outEl.textContent = [
      '❌ VERIFICATION FAILED • CRYPTOGRAPHIC PROOF REJECTED',
      `• Computed Digest: ${computedDigest}`,
      `• Signed Digest: ${data.canonical_sha256 || 'Unprovided'}`,
      `• Reason: ${sigCheck.error || 'Signature mismatch'}`,
    ].join('\n');
  }
}

export function closeBadgeVerificationModal() {
  const container = document.getElementById('credence-modal-container');
  if (container) container.replaceChildren();
  nexusState.activeVerificationModalData = null;
}
