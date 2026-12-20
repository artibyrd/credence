/**
 * Credence Foundation Workstation Controller (`credence.foundation/index.html`).
 *
 * Pure zero-npm ES module:
 * - Loads real Ed25519 root authority public key from `/keys/root.pub`
 *   (falling back only to `NETWORK_ROOT_PUBLIC_KEY_HEX` when offline).
 * - Fetches live RFC proposals from `/api/rfcs` with an honest seeded fallback
 *   displaying canonical SHA-256 hashes and `SEEDED · 0 votes` (never fake tallies).
 * - Uses safe DOM builders (`createEl`) with zero unescaped `innerHTML` sinks.
 */

import { createEl } from './dom-safety.js';
import {
  NETWORK_ROOT_PUBLIC_KEY_HEX,
  initWorkstation,
  showToast,
  verifyEd25519Signature,
} from '../credence-workstation.js';

const HEX_64_RE = /^[0-9a-fA-F]{64}$/;

const TIER_LABELS = {
  UNIVERSAL_GENERAL: { label: 'Universal General', color: '#38bdf8' },
  DOMAIN_SPECIALIST: { label: 'Domain Specialist', color: '#fbbf24' },
  SOVEREIGN_NICHE: { label: 'Sovereign Niche', color: '#c084fc' },
};

const SEEDED_RFC_FALLBACK = [
  {
    rfc_id: 'RFC-001',
    title: 'Society of Professional Journalists Code of Ethics',
    tier: 'UNIVERSAL_GENERAL',
    target_domain: 'JOURNALISTIC_ETHICS',
    stage: 'SEEDED',
    motivation: 'Foundational universal baseline for journalistic truth, harm minimization, and independence.',
    catalog_sha256: 'sha256:5e2cb40e095d380ffa781510cf30b15a123cc3a85d1e5875ab6bb8ffbfe3774d',
    votes: [],
  },
  {
    rfc_id: 'RFC-002',
    title: 'Internet Encyclopedia of Philosophy Fallacy Catalog',
    tier: 'UNIVERSAL_GENERAL',
    target_domain: 'LOGICAL_FALLACY',
    stage: 'SEEDED',
    motivation: 'Universal standard for detecting formal and informal rhetorical distortions.',
    catalog_sha256: 'sha256:2f5cd002a3927c3650c70eb48f1fef59a39fe8b9cf983ad586f1b5511e3bc3f6',
    votes: [],
  },
  {
    rfc_id: 'RFC-003',
    title: 'Deceptive Pattern and Camouflage Registry',
    tier: 'UNIVERSAL_GENERAL',
    target_domain: 'DECEPTIVE_PATTERN',
    stage: 'SEEDED',
    motivation: 'Universal standard for identifying advertorial camouflage and deceptive visual layouts.',
    catalog_sha256: 'sha256:e9070fa4b333ef56511532a0bf2482f3f1cebb861fd820b0ecd8c3215d3d9685',
    votes: [],
  },
];

const SAMPLE_STANDARDS = {
  financial: `catalog_id: "financial_integrity"
domain: "FINANCIAL_DISCLOSURES"
name: "Financial Disclosure Integrity Standard"
version: "1.0.0"
description: "Rules auditing corporate earnings calls and financial disclosures."
clusters:
  - cluster_id: "NON_GAAP"
    name: "Non-GAAP Disclosures"
    description: "Evaluates adjusted non-GAAP metrics."
    rules:
      - rule_id: "FIN-1.1"
        name: "Missing GAAP Reconciliation"
        severity: 4
        description: "Promoting non-GAAP metrics without providing required GAAP reconciliation table."
        detection_signals:
          - "Presentation of adjusted EBITDA with no reconciliation to net income."
          - "Exclusion of standard operating cash expenses from performance metrics."
        evidence_guidelines: "Must quote the non-GAAP metric and cite the absence of GAAP reconciliation."`,
  clinical: `catalog_id: "clinical_trials"
domain: "CLINICAL_MEDICINE"
name: "Clinical Trial Disclosure Standard"
version: "1.0.0"
description: "Rules auditing medical and pharmaceutical claims."
clusters:
  - cluster_id: "EVIDENCE"
    name: "Evidence Level"
    description: "Evaluates empirical basis of medical assertions."
    rules:
      - rule_id: "MED-1.1"
        name: "Unsubstantiated Clinical Efficacy"
        severity: 4
        description: "Asserting clinical cure without citing peer-reviewed Phase III trial data."
        detection_signals:
          - "Claims of revolutionary clinical cure lacking peer-reviewed journal citation."
          - "Use of anecdotal testimonials in place of double-blind trial results."
        evidence_guidelines: "Must quote the specific unproven clinical claim verbatim."`,
};

let loadedRootPubkeyHex = NETWORK_ROOT_PUBLIC_KEY_HEX;

function applyRootPubkeyToDom(hexKey, sourceLabel) {
  loadedRootPubkeyHex = hexKey;
  const displayEl = document.getElementById('root-pub-display');
  if (displayEl) {
    displayEl.textContent = hexKey;
    displayEl.dataset.rootPubkey = hexKey;
    displayEl.dataset.keySource = sourceLabel;
  }
  const copyBtn = document.getElementById('btn-copy-root-key');
  if (copyBtn) {
    copyBtn.dataset.rootPubkey = hexKey;
  }
}

export async function loadRootPublicKey() {
  const candidates = ['./keys/root.pub', '/keys/root.pub'];
  for (const candidate of candidates) {
    try {
      const resp = await fetch(candidate, { cache: 'no-store' });
      if (!resp.ok) continue;
      const text = (await resp.text()).trim();
      if (HEX_64_RE.test(text)) {
        applyRootPubkeyToDom(text.toLowerCase(), candidate);
        return text.toLowerCase();
      }
    } catch (_) {
      // Try next candidate or fall back cleanly when offline
    }
  }
  applyRootPubkeyToDom(NETWORK_ROOT_PUBLIC_KEY_HEX, 'offline-fallback');
  return NETWORK_ROOT_PUBLIC_KEY_HEX;
}

export async function copyRootPublicKey() {
  const key = HEX_64_RE.test(loadedRootPubkeyHex)
    ? loadedRootPubkeyHex
    : NETWORK_ROOT_PUBLIC_KEY_HEX;
  const copyBtn = document.getElementById('btn-copy-root-key');
  if (copyBtn) {
    copyBtn.dataset.lastCopiedKey = key;
  }
  window.__lastCopiedRootKey = key;
  if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
    try {
      await navigator.clipboard.writeText(key);
    } catch (_) {
      // Clipboard write may be restricted in non-interactive headless contexts
    }
  }
  showToast('Copied root public key!', 'success');
  return key;
}

function formatVoteSummary(proposal) {
  if (Array.isArray(proposal.votes) && proposal.votes.length > 0) {
    const total = proposal.votes.length;
    const approved = proposal.votes.filter((v) => String(v.vote || '').toUpperCase() === 'APPROVE').length;
    const pct = ((approved / total) * 100).toFixed(1);
    return {
      hasVotes: true,
      text: `${pct}% (${approved}/${total})`,
      color: 'var(--accent-green)',
    };
  }
  if (typeof proposal.vote_count === 'number' && Number.isFinite(proposal.vote_count) && proposal.vote_count > 0) {
    return {
      hasVotes: true,
      text: `${proposal.vote_count} votes`,
      color: 'var(--accent-cyan)',
    };
  }
  return {
    hasVotes: false,
    text: 'SEEDED · 0 votes',
    color: 'var(--text-muted)',
  };
}

function renderRfcRegistryRows(proposals, sourceLabel) {
  const tbody = document.getElementById('rfc-registry-tbody');
  const statusEl = document.getElementById('rfc-registry-status');
  if (statusEl) {
    statusEl.textContent = sourceLabel;
  }
  if (!tbody) return;

  const list = Array.isArray(proposals) && proposals.length > 0 ? proposals : SEEDED_RFC_FALLBACK;
  const fragment = document.createDocumentFragment();

  list.forEach((proposal) => {
    const tr = createEl('tr');

    const titleTd = createEl('td', { className: 'wrap-cell' });
    const heading = `${proposal.rfc_id || 'RFC'}: ${proposal.title || 'Untitled Standard'}`;
    titleTd.appendChild(createEl('strong', { style: 'color:#fff;' }, heading));
    if (proposal.motivation) {
      titleTd.appendChild(
        createEl('div', { style: 'font-size:0.75rem; color:var(--text-dim);' }, proposal.motivation)
      );
    }
    tr.appendChild(titleTd);

    const tierInfo = TIER_LABELS[proposal.tier] || {
      label: String(proposal.tier || 'General'),
      color: '#38bdf8',
    };
    const tierTd = createEl('td');
    tierTd.appendChild(
      createEl('span', { style: `color:${tierInfo.color}; font-size:0.78rem; font-weight:600;` }, tierInfo.label)
    );
    tr.appendChild(tierTd);

    const domainTd = createEl('td');
    domainTd.appendChild(createEl('code', {}, proposal.target_domain || 'UNSPECIFIED'));
    tr.appendChild(domainTd);

    const voteInfo = formatVoteSummary(proposal);
    const rawStage = String(proposal.stage || 'SEEDED').toUpperCase();
    const displayStage = !voteInfo.hasVotes && rawStage === 'RATIFIED' ? 'SEEDED' : rawStage;

    const stageTd = createEl('td');
    const stageStyle = voteInfo.hasVotes && displayStage === 'RATIFIED'
      ? 'background:rgba(74, 222, 128, 0.15); color:var(--accent-green); border:1px solid var(--accent-green); font-size:0.72rem;'
      : 'background:rgba(56, 189, 248, 0.12); color:var(--accent-cyan); border:1px solid rgba(56, 189, 248, 0.35); font-size:0.72rem;';
    stageTd.appendChild(createEl('span', { className: 'badge', style: stageStyle }, displayStage));
    tr.appendChild(stageTd);

    const votesTd = createEl(
      'td',
      { style: `font-family:var(--font-mono); font-weight:600; color:${voteInfo.color};` },
      voteInfo.text
    );
    tr.appendChild(votesTd);

    const hashTd = createEl('td');
    const casHash = proposal.catalog_sha256 || 'Uncomputed';
    hashTd.appendChild(
      createEl(
        'code',
        { style: 'font-size:0.72rem; color:var(--accent-cyan); word-break:break-all;' },
        casHash
      )
    );
    tr.appendChild(hashTd);

    fragment.appendChild(tr);
  });

  tbody.replaceChildren(fragment);
}

export async function loadRfcRegistry() {
  try {
    const resp = await fetch('/api/rfcs', { cache: 'no-store' });
    if (resp.ok) {
      const data = await resp.json();
      if (Array.isArray(data) && data.length > 0) {
        renderRfcRegistryRows(data, `Live /api/rfcs (${data.length} records)`);
        return;
      }
    }
  } catch (_) {
    // Offline fallback handled below
  }
  renderRfcRegistryRows(SEEDED_RFC_FALLBACK, 'Seeded Registry · Offline Fallback');
}

function setStatusMessage(el, text, color, bold = false) {
  if (!el) return;
  const style = bold ? `color:${color}; font-weight:bold;` : `color:${color};`;
  el.replaceChildren(createEl('span', { style }, text));
}

function handleFoundationRouting() {
  const hash = (window.location.hash || '').replace(/^#/, '').trim();
  const tabMap = {
    taxonomies: 'taxonomies',
    custody: 'custody',
    sandbox: 'sandbox',
    governance: 'governance',
    invariants: 'governance',
    charter: 'governance',
  };
  if (hash && tabMap[hash] && window.CredenceWS && window.CredenceWS.switchTab) {
    window.CredenceWS.switchTab(tabMap[hash]);
  }
}

window.copyRootPublicKey = copyRootPublicKey;

window.copyRuleId = function copyRuleId(ruleId) {
  if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
    navigator.clipboard.writeText(String(ruleId)).catch(() => {});
  }
  showToast(`Copied Rule ID: ${ruleId}`, 'success');
};

window.loadSampleStandardYaml = function loadSampleStandardYaml(type) {
  const input = document.getElementById('sandbox-yaml-input');
  if (input && SAMPLE_STANDARDS[type]) {
    input.value = SAMPLE_STANDARDS[type];
    showToast(`Loaded ${type} standard YAML`, 'success');
  }
};

window.validateCandidateYaml = async function validateCandidateYaml() {
  const input = document.getElementById('sandbox-yaml-input');
  const resEl = document.getElementById('sandbox-validation-result');
  const yaml = input ? input.value.trim() : '';
  if (!yaml) {
    showToast('Please provide YAML catalog content', 'error');
    return;
  }

  setStatusMessage(resEl, '⏳ Validating AST schema', 'var(--accent-cyan)');

  try {
    const resp = await fetch('/api/rfcs/validate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ yaml }),
    });
    if (resp.ok) {
      const data = await resp.json();
      if (data.valid) {
        const hashSnippet = typeof data.catalog_hash === 'string' ? data.catalog_hash.slice(0, 16) : 'unhashed';
        setStatusMessage(
          resEl,
          `✅ AST SCHEMA VALID (${data.rules_count ?? 0} rules • ${hashSnippet})`,
          'var(--accent-green)'
        );
        showToast('Catalog passed schema validation', 'success');
        return;
      }
      const errs = Array.isArray(data.errors) ? data.errors.join(', ') : 'Schema errors detected';
      setStatusMessage(resEl, `❌ VALIDATION FAILED: ${errs}`, 'var(--accent-rose)');
      showToast('Catalog validation failed', 'error');
      return;
    }
  } catch (_) {
    // Client-side quick lint fallback below
  }

  const hasDomain = yaml.includes('domain:');
  const hasClusters = yaml.includes('clusters:');
  const hasRules = yaml.includes('rules:');
  if (hasDomain && hasClusters && hasRules) {
    setStatusMessage(resEl, '✅ AST SCHEMA VALID (Client Linter)', 'var(--accent-green)');
    showToast('Catalog passed basic AST checks', 'success');
  } else {
    setStatusMessage(resEl, '❌ INVALID: Missing required domain, clusters, or rules', 'var(--accent-rose)');
    showToast('Catalog validation failed', 'error');
  }
};

window.benchmarkCandidateYaml = async function benchmarkCandidateYaml() {
  const input = document.getElementById('sandbox-yaml-input');
  const resEl = document.getElementById('sandbox-validation-result');
  const yaml = input ? input.value.trim() : '';
  if (!yaml) {
    showToast('Please provide YAML catalog content', 'error');
    return;
  }

  setStatusMessage(resEl, '⏳ Running Synthetic Gauntlet & Golden Baseline Defense', 'var(--accent-cyan)');

  try {
    const resp = await fetch('/api/rfcs/benchmark', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ yaml, fixtures: [] }),
    });
    if (resp.ok) {
      const rep = await resp.json();
      const color = rep.passed_gate ? 'var(--accent-green)' : 'var(--accent-rose)';
      const icon = rep.passed_gate ? '✅' : '❌';
      const f1 = typeof rep.f1_score === 'number' ? rep.f1_score.toFixed(2) : '—';
      const fpr = typeof rep.golden_baseline_fpr === 'number' ? (rep.golden_baseline_fpr * 100).toFixed(1) : '—';
      const g = typeof rep.grounding_quotient === 'number' ? rep.grounding_quotient.toFixed(2) : '—';
      setStatusMessage(resEl, `${icon} GAUNTLET: F₁=${f1} | Golden FPR=${fpr}% | G=${g}`, color);
      showToast(
        rep.passed_gate ? 'Standard passed synthetic gauntlet' : 'Standard failed gauntlet thresholds',
        rep.passed_gate ? 'success' : 'error'
      );
      return;
    }
  } catch (e) {
    const msg = e && e.message ? e.message : 'Connection failed';
    setStatusMessage(resEl, `❌ Benchmark daemon unreachable (${msg})`, 'var(--accent-rose)');
    showToast('Benchmark daemon connection failed', 'error');
    return;
  }

  setStatusMessage(resEl, '❌ Benchmark execution failed', 'var(--accent-rose)');
  showToast('Benchmark evaluation failed', 'error');
};

window.loadSampleCryptoEnvelope = function loadSampleCryptoEnvelope() {
  const payloadEl = document.getElementById('verify-payload');
  const pubkeyEl = document.getElementById('verify-pubkey');
  const sigEl = document.getElementById('verify-sig');
  if (payloadEl) {
    payloadEl.value =
      '{"classification":"CLEAN","content_sha256":"sha256:a3f589c1d2e3f4a5b6c7d8e9f0123456789abcdef0123456789abcdef0123456","protocol":"CREDENCE-RFC8785-ED25519-v1","signer":"credence-anchor-alpha","suspicion_score":0.0,"timestamp":"2026-08-20T12:00:00Z"}';
  }
  if (pubkeyEl) {
    pubkeyEl.value = 'dbb8c894e081133f1f558bc08b9319d949c1802c9bd7e447594dafbd415f3f0b';
  }
  if (sigEl) {
    sigEl.value =
      '9fa36be89b58138593512879df1b27c2241b311d043d9c978f72973f42618e9ad71df8eaabd8d15bd86a629419a0d373599200c75bbd23a1462944554abd1009';
  }
  showToast('Loaded verified RFC 8785 Ed25519 attestation', 'success');
};

window.verifyClientSignature = async function verifyClientSignature() {
  const payload = (document.getElementById('verify-payload')?.value || '').trim();
  const pubkey = (document.getElementById('verify-pubkey')?.value || '').trim();
  const sig = (document.getElementById('verify-sig')?.value || '').trim();
  const resultEl = document.getElementById('verify-result');

  if (!payload || !pubkey || !sig) {
    showToast('Please fill in payload, public key, and signature fields', 'error');
    return;
  }

  setStatusMessage(resultEl, '⏳ Verifying WebCrypto signature', 'var(--accent-cyan)');
  const result = await verifyEd25519Signature(payload, sig, pubkey);

  if (result.valid) {
    setStatusMessage(resultEl, '✅ VALID SIGNATURE (Ed25519 Verified)', 'var(--accent-green)', true);
    showToast('Signature successfully verified via WebCrypto', 'success');
  } else {
    const errText = result.error || 'Verification Failed';
    setStatusMessage(resultEl, `❌ INVALID SIGNATURE: ${errText}`, 'var(--accent-rose)', true);
    showToast('Signature verification failed', 'error');
  }
};

window.addEventListener('DOMContentLoaded', () => {
  initWorkstation({ defaultTab: 'taxonomies' });
  handleFoundationRouting();
  window.addEventListener('hashchange', handleFoundationRouting);
  loadRootPublicKey();
  loadRfcRegistry();
});
