/**
 * Credence Nexus Universal Badge Studio & Safe Preview/Snippet Generator.
 *
 * Pure zero-npm ES module:
 * - Zero `innerHTML` sinks (uses `createEl` and `document.createElementNS` for SVG).
 * - Fails closed when telemetry is offline or a milestone is unearned.
 */

import { createEl, safeHttpUrl } from './dom-safety.js';
import { showToast } from '../credence-workstation.js';
import { MERIT_BADGES_DEF } from './nexus-merit.js';
import { nexusState } from './nexus-state.js';

const SVG_NS = 'http://www.w3.org/2000/svg';

function svgEl(tag, attrs = {}, text = null) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== null && v !== undefined) {
      el.setAttribute(k, String(v));
    }
  }
  if (text !== null && text !== undefined) {
    el.textContent = String(text);
  }
  return el;
}

function buildShieldSvg(icon, badgeTitle, badgeVal, isUnlocked) {
  const wTitle = Math.max(32, Math.floor(badgeTitle.length * 7.2));
  const wVal = Math.max(24, Math.floor(badgeVal.length * 7.8));
  const wLeft = wTitle + 32;
  const wRight = wVal + 20;
  const totalW = wLeft + wRight;
  const strokeColor = isUnlocked ? 'rgba(52, 211, 153, 0.45)' : 'rgba(148, 163, 184, 0.3)';

  const svg = svgEl('svg', {
    xmlns: SVG_NS,
    width: totalW,
    height: 28,
    viewBox: `0 0 ${totalW} 28`,
    fill: 'none',
  });

  const defs = svgEl('defs');
  const gLeft = svgEl('linearGradient', {
    id: 'shield-bg-left',
    x1: '0',
    y1: '0',
    x2: '0',
    y2: '28',
    gradientUnits: 'userSpaceOnUse',
  });
  gLeft.appendChild(svgEl('stop', { offset: '0%', 'stop-color': '#0d121f' }));
  gLeft.appendChild(svgEl('stop', { offset: '100%', 'stop-color': '#07090e' }));
  defs.appendChild(gLeft);

  const gRight = svgEl('linearGradient', {
    id: 'shield-bg-right',
    x1: '0',
    y1: '0',
    x2: '0',
    y2: '28',
    gradientUnits: 'userSpaceOnUse',
  });
  gRight.appendChild(svgEl('stop', { offset: '0%', 'stop-color': isUnlocked ? '#34d399' : '#475569' }));
  gRight.appendChild(svgEl('stop', { offset: '100%', 'stop-color': isUnlocked ? '#059669' : '#334155' }));
  defs.appendChild(gRight);

  const clip = svgEl('clipPath', { id: 'shield-clip' });
  clip.appendChild(svgEl('rect', { width: totalW, height: 28, rx: 6, fill: '#fff' }));
  defs.appendChild(clip);
  svg.appendChild(defs);

  const bg = svgEl('g', { 'clip-path': 'url(#shield-clip)' });
  bg.appendChild(svgEl('rect', { width: wLeft, height: 28, fill: 'url(#shield-bg-left)' }));
  bg.appendChild(svgEl('rect', { x: wLeft, width: wRight, height: 28, fill: 'url(#shield-bg-right)' }));
  bg.appendChild(
    svgEl('rect', { width: totalW, height: 28, rx: 6, fill: 'none', stroke: strokeColor, 'stroke-width': '1' })
  );
  svg.appendChild(bg);

  const leftTextGroup = svgEl('g', {
    fill: '#f8fafc',
    'font-family': "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif",
    'font-size': '11',
    'font-weight': '600',
  });
  leftTextGroup.appendChild(svgEl('text', { x: 10, y: 18 }, `${icon} ${badgeTitle}`));
  svg.appendChild(leftTextGroup);

  const rightTextGroup = svgEl('g', {
    fill: '#ffffff',
    'font-family': "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif",
    'font-size': '11',
    'font-weight': '700',
    'text-anchor': 'middle',
  });
  rightTextGroup.appendChild(svgEl('text', { x: wLeft + wRight / 2, y: 18 }, badgeVal));
  svg.appendChild(rightTextGroup);

  return svg;
}

export function populateBadgeNodeSelect() {
  const nodeSel = document.getElementById('badge-node-select');
  if (!nodeSel) return;

  const nodes = Array.isArray(nexusState.liveTopologyData?.nodes) ? nexusState.liveTopologyData.nodes : [];
  if (nodes.length === 0) {
    const opt = createEl('option', { value: '', disabled: true, selected: true }, 'Node telemetry offline');
    nodeSel.replaceChildren(opt);
    return;
  }

  const cur = nodeSel.value;
  const frag = document.createDocumentFragment();
  nodes.forEach((n) => {
    const label = `${n.alias || n.node_id} ${n.is_local ? '(Local Primary Root)' : '(Peer Node)'}`;
    frag.appendChild(
      createEl('option', { value: n.node_id, selected: n.node_id === cur || (!cur && Boolean(n.is_local)) }, label)
    );
  });
  nodeSel.replaceChildren(frag);
}

export function updateBadgeMilestoneOptions(node) {
  const badgeIdSel = document.getElementById('badge-id-select');
  if (!badgeIdSel) return;
  const curVal = badgeIdSel.value;

  if (!node) {
    const group = createEl('optgroup', { label: '🔒 Telemetry Offline (Unearned)' });
    MERIT_BADGES_DEF.forEach((b) => {
      group.appendChild(createEl('option', { value: b.id, selected: b.id === curVal }, `${b.icon} ${b.name} [🔒 Offline]`));
    });
    badgeIdSel.replaceChildren(group);
    return;
  }

  const earned = [];
  const locked = [];
  MERIT_BADGES_DEF.forEach((b) => {
    const status = b.eval(node, node.is_local ? nexusState.liveNodeMerit : null);
    if (status.unlocked) earned.push({ ...b, status });
    else locked.push({ ...b, status });
  });

  const frag = document.createDocumentFragment();
  if (earned.length > 0) {
    const grp = createEl('optgroup', { label: '✅ Earned & Verified Milestones' });
    earned.forEach((b) => {
      grp.appendChild(createEl('option', { value: b.id, selected: b.id === curVal }, `${b.icon} ${b.name} [✓ EARNED]`));
    });
    frag.appendChild(grp);
  }
  if (locked.length > 0) {
    const grp = createEl('optgroup', { label: '🔒 Locked / In Progress (Unearned)' });
    locked.forEach((b) => {
      grp.appendChild(
        createEl('option', { value: b.id, selected: b.id === curVal }, `${b.icon} ${b.name} [🔒 ${b.status.label}]`)
      );
    });
    frag.appendChild(grp);
  }

  badgeIdSel.replaceChildren(frag);
  if (!curVal && earned.length > 0) {
    badgeIdSel.value = earned[0].id;
  }
}

export function setStudioModality(modality) {
  nexusState.currentStudioModality = modality;
  ['node', 'publisher', 'attestation'].forEach((m) => {
    const btn = document.getElementById(`tab-btn-studio-${m}`);
    if (btn) btn.className = m === modality ? 'studio-modality-card active' : 'studio-modality-card';
    const pane = document.getElementById(`studio-pane-${m}`);
    if (pane) pane.style.display = m === modality ? 'block' : 'none';
  });
  updateBadgeStudioPreview();
}

export function updateBadgeStudioPreview() {
  const mode = nexusState.currentStudioModality || 'node';
  const nodeSelect = document.getElementById('badge-node-select');
  const badgeIdSelect = document.getElementById('badge-id-select');
  const pubInput = document.getElementById('badge-publisher-input');
  const attInput = document.getElementById('badge-attestation-input');
  const styleSelect = document.getElementById('badge-style-select');
  const previewContainer = document.getElementById('badge-live-preview-container');
  const snippetInput = document.getElementById('badge-embed-snippet');
  const warningEl = document.getElementById('badge-studio-locked-warning');
  const copyBtn = document.getElementById('btn-copy-embed');

  if (!previewContainer || !snippetInput) return;

  const style = styleSelect?.value || 'component';
  const nodes = Array.isArray(nexusState.liveTopologyData?.nodes) ? nexusState.liveTopologyData.nodes : [];
  const selectedNode = nodes.find((n) => n.node_id === nodeSelect?.value) || nodes[0] || null;
  const badgeId = badgeIdSelect?.value || 'sprout_node';

  let badgeTitle = 'Credence Badge';
  let badgeVal = 'UNVERIFIED';
  let icon = '🛡️';
  let isUnlocked = false;
  let svgUrl = '';
  let pageUrl = '';
  const nodeAlias = selectedNode ? (selectedNode.alias || selectedNode.node_id) : 'offline';

  if (mode === 'node') {
    const bDef = MERIT_BADGES_DEF.find((b) => b.id === badgeId) || MERIT_BADGES_DEF[0];
    const status = selectedNode
      ? bDef.eval(selectedNode, selectedNode.is_local ? nexusState.liveNodeMerit : null)
      : { unlocked: false };
    badgeTitle = bDef.name;
    icon = bDef.icon || '🛡️';
    isUnlocked = Boolean(status.unlocked);
    badgeVal = isUnlocked ? 'VERIFIED' : 'UNEARNED';
    svgUrl = `https://credence.nexus/api/badge/${encodeURIComponent(badgeId)}?node=${encodeURIComponent(nodeAlias)}&style=shield`;
    pageUrl = 'https://credence.nexus/#merit';
  } else if (mode === 'publisher') {
    const rawPub = (pubInput?.value || 'reuters.com').trim();
    const dom = rawPub.replace(/^https?:\/\//, '').split('/')[0].replace(/[^a-zA-Z0-9.-]/g, '') || 'reuters.com';
    badgeTitle = `Credence • ${dom}`;
    icon = '📰';
    isUnlocked = true;
    badgeVal = 'DCI LIVE';
    svgUrl = `https://credence.nexus/api/badge/publisher/${encodeURIComponent(dom)}?style=shield`;
    pageUrl = `https://credence.report/domain/${encodeURIComponent(dom)}`;
  } else {
    const rawAtt = (attInput?.value || 'https://reuters.com/article').trim();
    const validAtt = safeHttpUrl(rawAtt) || 'https://reuters.com/article';
    badgeTitle = 'Credence Attestation';
    icon = '📄';
    isUnlocked = true;
    badgeVal = 'WEBCRYPTO';
    svgUrl = `https://credence.nexus/api/badge/attestation?url=${encodeURIComponent(validAtt)}&style=shield`;
    pageUrl = `https://credence.report/viewer.html?url=${encodeURIComponent(validAtt)}`;
  }

  const tagEl = document.getElementById('preview-mode-tag');
  if (style === 'component') {
    if (tagEl) {
      tagEl.textContent = isUnlocked
        ? '⚡ Web Component (Interactive Lensing)'
        : '🔒 Web Component (Unearned Locked)';
    }
    const badgeEl = createEl('credence-badge', { type: mode });
    if (mode === 'node') {
      badgeEl.setAttribute('badge', badgeId);
      badgeEl.setAttribute('node', nodeAlias);
      badgeEl.setAttribute('locked', String(!isUnlocked));
    } else if (mode === 'publisher') {
      const rawPub = (pubInput?.value || 'reuters.com').trim();
      const dom = rawPub.replace(/^https?:\/\//, '').split('/')[0].replace(/[^a-zA-Z0-9.-]/g, '') || 'reuters.com';
      badgeEl.setAttribute('domain', dom);
    } else {
      const validAtt = safeHttpUrl((attInput?.value || '').trim()) || 'https://reuters.com/article';
      badgeEl.setAttribute('url', validAtt);
    }
    previewContainer.replaceChildren(badgeEl);
  } else {
    if (tagEl) {
      tagEl.textContent = isUnlocked
        ? '🛡️ Modern Shield Vector SVG'
        : '🔒 Modern Shield (Unearned Locked)';
    }
    previewContainer.replaceChildren(buildShieldSvg(icon, badgeTitle, badgeVal, isUnlocked));
  }

  if (mode === 'node' && !isUnlocked) {
    if (warningEl) warningEl.style.display = 'block';
    if (copyBtn) {
      copyBtn.disabled = true;
      copyBtn.style.opacity = '0.45';
      copyBtn.style.cursor = 'not-allowed';
      copyBtn.textContent = '🔒 Unearned';
    }
    snippetInput.value = `<!-- 🔒 Milestone Not Earned: ${badgeTitle} has not yet been unlocked by ${nodeAlias}. Only earned badges can be embedded. -->`;
  } else {
    if (warningEl) warningEl.style.display = 'none';
    if (copyBtn) {
      copyBtn.disabled = false;
      copyBtn.style.opacity = '1';
      copyBtn.style.cursor = 'pointer';
      copyBtn.textContent = 'Copy';
    }
    const snippetType = nexusState.currentSnippetType || 'md';
    if (snippetType === 'md') {
      snippetInput.value = `[![${badgeTitle}](${svgUrl})](${pageUrl})`;
    } else if (snippetType === 'html') {
      snippetInput.value = `<a href="${pageUrl}"><img src="${svgUrl}" alt="${badgeTitle}" /></a>`;
    } else if (mode === 'node') {
      snippetInput.value = `<credence-badge type="node" badge="${badgeId}" node="${nodeAlias}"></credence-badge>\n<script type="module" src="https://credence.run/assets/credence-widget.js"></script>`;
    } else if (mode === 'publisher') {
      const rawPub = (pubInput?.value || 'reuters.com').trim();
      const dom = rawPub.replace(/^https?:\/\//, '').split('/')[0].replace(/[^a-zA-Z0-9.-]/g, '') || 'reuters.com';
      snippetInput.value = `<credence-badge type="publisher" domain="${dom}"></credence-badge>\n<script type="module" src="https://credence.run/assets/credence-widget.js"></script>`;
    } else {
      const validAtt = safeHttpUrl((attInput?.value || '').trim()) || 'https://reuters.com/article';
      snippetInput.value = `<credence-badge type="attestation" url="${validAtt}"></credence-badge>\n<script type="module" src="https://credence.run/assets/credence-widget.js"></script>`;
    }
  }
}

export function switchEmbedSnippet(type) {
  nexusState.currentSnippetType = type;
  ['md', 'html', 'wc'].forEach((t) => {
    const b = document.getElementById(`btn-snippet-${t}`);
    if (b) b.className = t === type ? 'tab-btn active' : 'tab-btn';
  });
  updateBadgeStudioPreview();
}

export function initBadgeStudioEvents() {
  const nodeSelect = document.getElementById('badge-node-select');
  if (nodeSelect) {
    nodeSelect.addEventListener('change', () => {
      const nodes = Array.isArray(nexusState.liveTopologyData?.nodes) ? nexusState.liveTopologyData.nodes : [];
      const selected = nodes.find((n) => n.node_id === nodeSelect.value) || nodes[0] || null;
      updateBadgeMilestoneOptions(selected);
      updateBadgeStudioPreview();
    });
  }

  ['badge-id-select', 'badge-style-select', 'badge-publisher-input', 'badge-attestation-input'].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener('input', updateBadgeStudioPreview);
  });

  const copyBtn = document.getElementById('btn-copy-embed');
  if (copyBtn) {
    copyBtn.addEventListener('click', () => {
      const input = document.getElementById('badge-embed-snippet');
      if (input) {
        if (navigator.clipboard) navigator.clipboard.writeText(input.value).catch(() => {});
        showToast('Copied embed snippet to clipboard', 'success');
      }
    });
  }

  const snippetMd = document.getElementById('btn-snippet-md');
  if (snippetMd) snippetMd.addEventListener('click', () => switchEmbedSnippet('md'));
  const snippetHtml = document.getElementById('btn-snippet-html');
  if (snippetHtml) snippetHtml.addEventListener('click', () => switchEmbedSnippet('html'));
  const snippetWc = document.getElementById('btn-snippet-wc');
  if (snippetWc) snippetWc.addEventListener('click', () => switchEmbedSnippet('wc'));

  populateBadgeNodeSelect();
  const nodes = Array.isArray(nexusState.liveTopologyData?.nodes) ? nexusState.liveTopologyData.nodes : [];
  updateBadgeMilestoneOptions(nodes[0] || null);
  updateBadgeStudioPreview();
}
