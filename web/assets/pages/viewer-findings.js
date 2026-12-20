/**
 * Credence Report Viewer — Executive Summary, Trust Dimensions, Reader & Violations Renderer
 *
 * Strictly zero-mock and XSS-hardened via dom-safety.js. Preserves heuristic suspicion
 * safeguards and delegated click handling for in-context highlighted markers.
 */

import { escapeHtml } from './dom-safety.js';
import { sanitizeRuleUri } from './viewer-catalog.js';

let currentFilter = 'ALL';
let currentSearchTerm = '';

function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = String(value);
}

export function generateExecutiveSummary(report) {
  const summaryEl = document.getElementById('exec-summary-text');
  const signalsEl = document.getElementById('trust-signals-container');
  if (!summaryEl || !signalsEl) return;

  if (report.is_satire) {
    summaryEl.innerHTML = `<strong>Legitimate Satire / Parody:</strong> This publication contains humor, parody, or caricature. Under Poe's Law neutrality safeguards, legitimate satire is neutralized to 0.0 suspicion score.`;
    signalsEl.innerHTML = `
      <span class="signal-tag signal-pass">✓ Legitimate Parody / Humor</span>
      <span class="signal-tag signal-pass">✓ Poe's Law Safeguards Active</span>
    `;
    return;
  }

  const suspScore = typeof report.suspicion_score === 'number' ? report.suspicion_score : 0.0;
  if (suspScore <= 15.0) {
    summaryEl.innerHTML = `<strong>High Epistemic Integrity:</strong> This content demonstrates sound logical reasoning, verified factual sourcing, and transparent authorship with zero deceptive design patterns.`;
    signalsEl.innerHTML = `
      <span class="signal-tag signal-pass">✓ High Journalistic Sourcing</span>
      <span class="signal-tag signal-pass">✓ Sound Logical Coherence</span>
      <span class="signal-tag signal-pass">✓ Transparent Interface Design</span>
    `;
    return;
  }

  const violations = report.violations || [];
  const fallacies = violations.filter((v) => v && v.domain === 'LOGICAL_FALLACY');
  const ethics = violations.filter((v) => v && v.domain === 'JOURNALISTIC_ETHICS');
  const deceptive = violations.filter((v) => v && v.domain === 'DECEPTIVE_PATTERN');

  const findings = [];
  if (deceptive.length) {
    findings.push(`<strong>${deceptive.length} deceptive pattern(s)</strong> (${deceptive.map((d) => escapeHtml(d.rule_id)).join(', ')})`);
  }
  if (fallacies.length) {
    findings.push(`<strong>${fallacies.length} logical fallacy(ies)</strong> (${fallacies.map((f) => escapeHtml(f.rule_id)).join(', ')})`);
  }
  if (ethics.length) {
    findings.push(`<strong>${ethics.length} journalistic sourcing issue(s)</strong> (${ethics.map((e) => escapeHtml(e.rule_id)).join(', ')})`);
  }

  if (findings.length > 0) {
    summaryEl.innerHTML = `Credence multi-agent auditors evaluated this snapshot and identified ${findings.join(' and ')}. Readers should exercise caution before citing or sharing these claims without independent secondary verification.`;
    let signalPills = '';
    signalPills += ethics.length
      ? `<span class="signal-tag signal-warn">⚠️ ${ethics.length} Ethics Violations</span>`
      : `<span class="signal-tag signal-pass">✓ Clean Sourcing</span>`;
    signalPills += fallacies.length
      ? `<span class="signal-tag signal-warn">⚠️ ${fallacies.length} Logical Fallacies</span>`
      : `<span class="signal-tag signal-pass">✓ Valid Logic</span>`;
    signalPills += deceptive.length
      ? `<span class="signal-tag signal-fail">🛑 ${deceptive.length} Deceptive Patterns</span>`
      : `<span class="signal-tag signal-pass">✓ Clean Design</span>`;
    signalsEl.innerHTML = signalPills;
  } else {
    const scoreVal = suspScore.toFixed(1);
    const verdict = String(report.classification || (suspScore >= 70.0 ? 'HIGH DECEPTION' : 'SUSPICIOUS'));
    summaryEl.innerHTML = `Credence multi-agent auditors evaluated this snapshot and identified <strong>elevated heuristic suspicion (${escapeHtml(scoreVal)} / 100)</strong> with <strong>${escapeHtml(verdict)}</strong> risk indicators. Readers should exercise caution before citing or sharing these claims without independent secondary verification.`;
    signalsEl.innerHTML =
      suspScore >= 60.0 || verdict.includes('DECEPT')
        ? `<span class="signal-tag signal-fail">🛑 High Deception Risk</span><span class="signal-tag signal-warn">⚠️ Elevated Heuristic Penalty</span><span class="signal-tag signal-warn">⚠️ Sourcing Scrutiny Required</span>`
        : `<span class="signal-tag signal-warn">⚠️ Elevated Suspicion (${escapeHtml(scoreVal)})</span><span class="signal-tag signal-warn">⚠️ Unverified Claims</span><span class="signal-tag signal-pass">✓ Interface Clear</span>`;
  }
}

export function renderTrustDimensions(report) {
  const violations = report.violations || [];
  const ethicsCount = violations.filter((v) => v && v.domain === 'JOURNALISTIC_ETHICS').length;
  const fallacyCount = violations.filter((v) => v && v.domain === 'LOGICAL_FALLACY').length;
  const deceptiveCount = violations.filter((v) => v && v.domain === 'DECEPTIVE_PATTERN').length;
  const suspScore = typeof report.suspicion_score === 'number' ? report.suspicion_score : 0.0;

  let ethScore;
  let falScore;
  let decScore;

  if (violations.length > 0) {
    ethScore = Math.max(0, 100 - ethicsCount * 25);
    falScore = Math.max(0, 100 - fallacyCount * 20);
    decScore = Math.max(0, 100 - deceptiveCount * 35);

    if (suspScore >= 60.0) {
      if (report.classification === 'DECEPTIVE' || deceptiveCount > 0) {
        decScore = Math.min(decScore, Math.max(0, Math.round(100 - suspScore)));
      }
      if (report.classification === 'SUSPICIOUS' || ethicsCount > 0 || fallacyCount > 0) {
        falScore = Math.min(falScore, Math.max(0, Math.round(100 - suspScore * 0.8)));
        ethScore = Math.min(ethScore, Math.max(0, Math.round(100 - suspScore * 0.7)));
      }
    }
  } else if (suspScore > 15.0 && !report.is_satire) {
    if (report.classification === 'DECEPTIVE' || suspScore >= 70.0) {
      decScore = Math.max(0, Math.round(100 - suspScore));
      ethScore = Math.max(20, Math.round(100 - suspScore * 0.5));
      falScore = Math.max(20, Math.round(100 - suspScore * 0.5));
    } else if (report.classification === 'SUSPICIOUS' || suspScore >= 40.0) {
      falScore = Math.max(15, Math.round(100 - suspScore * 0.9));
      ethScore = Math.max(20, Math.round(100 - suspScore * 0.8));
      decScore = Math.max(40, Math.round(100 - suspScore * 0.4));
    } else {
      const base = Math.max(0, Math.round(100 - suspScore));
      ethScore = base;
      falScore = base;
      decScore = base;
    }
  } else {
    ethScore = 100;
    falScore = 100;
    decScore = 100;
  }

  setText('dim-ethics-score', `${ethScore} / 100`);
  setText('dim-fallacy-score', `${falScore} / 100`);
  setText('dim-deceptive-score', `${decScore} / 100`);

  const setBar = (id, score) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.style.width = `${score}%`;
    el.className = 'progress-fill ' + (score >= 80 ? 'fill-clean' : score >= 50 ? 'fill-warn' : 'fill-danger');
  };
  setBar('dim-ethics-bar', ethScore);
  setBar('dim-fallacy-bar', falScore);
  setBar('dim-deceptive-bar', decScore);
}

export function renderInContextReader(report) {
  const bodyEl = document.getElementById('reader-article-body');
  if (!bodyEl) return;
  bodyEl.textContent = '';

  if (!report.article_text) {
    const emptyP = document.createElement('p');
    emptyP.style.color = 'var(--text-dim)';
    emptyP.textContent = 'No verbatim text extracted for this snapshot.';
    bodyEl.appendChild(emptyP);
    return;
  }

  const heading = document.createElement('h2');
  heading.textContent = String(report.title || '');
  bodyEl.appendChild(heading);

  const violations = Array.isArray(report.violations) ? report.violations : [];
  const indexedViolations = violations
    .map((v, idx) => ({ v, idx, quote: v && typeof v.quote_or_element === 'string' ? v.quote_or_element.trim() : '' }))
    .filter((entry) => entry.quote.length > 0)
    .sort((a, b) => b.quote.length - a.quote.length);
  const paragraphs = String(report.article_text).split('\n\n');

  for (const paraText of paragraphs) {
    const pEl = document.createElement('p');
    pEl.appendChild(document.createTextNode(paraText));

    for (const { v, idx, quote } of indexedViolations) {
      const hlClass =
        v.domain === 'JOURNALISTIC_ETHICS'
          ? 'hl-ethics'
          : v.domain === 'LOGICAL_FALLACY'
            ? 'hl-fallacy'
            : 'hl-deceptive';
      const titleText = `${v.rule_id || ''}: ${v.reasoning || ''}`;

      const textNodes = Array.from(pEl.childNodes).filter((n) => n.nodeType === Node.TEXT_NODE);
      for (const textNode of textNodes) {
        const content = textNode.nodeValue || '';
        if (!content.includes(quote)) continue;
        const parts = content.split(quote);
        const frag = document.createDocumentFragment();
        parts.forEach((part, partIdx) => {
          if (part) frag.appendChild(document.createTextNode(part));
          if (partIdx < parts.length - 1) {
            const mark = document.createElement('mark');
            mark.className = `hl-marker ${hlClass}`;
            mark.dataset.findingIdx = String(Number(idx));
            mark.title = titleText;
            mark.textContent = quote;
            frag.appendChild(mark);
          }
        });
        pEl.replaceChild(frag, textNode);
      }
    }

    bodyEl.appendChild(pEl);
  }
}

export function renderFindingDetailCard(activeReport, idx) {
  if (!activeReport || !activeReport.violations || !activeReport.violations[idx]) return;
  const v = activeReport.violations[idx];
  const card = document.getElementById('reader-active-card');
  if (!card) return;

  const badgeClass =
    v.domain === 'JOURNALISTIC_ETHICS'
      ? 'badge-ethics'
      : v.domain === 'LOGICAL_FALLACY'
        ? 'badge-fallacy'
        : 'badge-deceptive';
  const sev = Number(v.severity) || 0;
  const sevClass = sev >= 4 ? 'sev-high' : sev === 3 ? 'sev-med' : 'sev-low';

  card.innerHTML = `
    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 0.5rem;">
      <span class="domain-badge ${badgeClass}">${escapeHtml(v.domain)}</span>
      <span class="severity-pill ${sevClass}">Severity ${sev}/5</span>
    </div>
    <div style="font-family: var(--font-mono); font-weight: 700; color: #fff; margin-bottom: 0.5rem;">${escapeHtml(v.rule_id)}</div>
    <div class="v-quote-box">"${escapeHtml(v.quote_or_element)}"</div>
    <p style="color: var(--text-main); font-size: 0.9rem; line-height: 1.5;">${escapeHtml(v.reasoning)}</p>
  `;
}

export function renderViolationsList(report) {
  const container = document.getElementById('violations-container');
  const countEl = document.getElementById('tab-findings-count');
  if (!container) return;

  const violations = report.violations || [];
  const suspScore = typeof report.suspicion_score === 'number' ? report.suspicion_score : 0.0;
  const hasElevatedSuspicion = suspScore > 15.0 && !report.is_satire;

  if (countEl) {
    countEl.textContent =
      violations.length ||
      (report.violations_count !== undefined ? String(report.violations_count) : hasElevatedSuspicion ? '⚠️' : '0');
  }

  if (violations.length === 0) {
    container.innerHTML = hasElevatedSuspicion
      ? `
        <li class="panel-card" style="text-align: center; padding: 2rem;">
          <div style="font-size: 2rem; margin-bottom: 0.5rem;">⚠️</div>
          <h3 style="color: var(--accent-amber); margin-bottom: 0.25rem;">Heuristic Deception Signals Detected</h3>
          <p style="color: var(--text-muted); font-size: 0.9rem; max-width: 580px; margin: 0 auto; line-height: 1.6;">
            This audit holds an elevated suspicion score of <strong>${escapeHtml(suspScore.toFixed(1))} / 100</strong> (${escapeHtml(report.classification || 'HIGH DECEPTION')}).
            Summary catalog view loaded. Trigger a live on-demand re-audit above to inspect granular DOM-grounded violation markers.
          </p>
        </li>
      `
      : `
        <li class="panel-card" style="text-align: center; padding: 2rem;">
          <div style="font-size: 2rem; margin-bottom: 0.5rem;">🛡️</div>
          <h3 style="color: var(--accent-green); margin-bottom: 0.25rem;">No Violations Detected</h3>
          <p style="color: var(--text-muted); font-size: 0.9rem;">This article adheres to SPJ ethical standards, demonstrates valid logical structures, and contains zero deceptive dark patterns.</p>
        </li>
      `;
    return;
  }

  const filtered = violations.filter((v) => {
    if (!v || typeof v !== 'object') return false;
    const sev = Number(v.severity) || 0;
    const matchesCategory =
      currentFilter === 'ALL' ||
      (currentFilter === 'ETHICS' && v.domain === 'JOURNALISTIC_ETHICS') ||
      (currentFilter === 'FALLACY' && v.domain === 'LOGICAL_FALLACY') ||
      (currentFilter === 'DECEPTIVE' && v.domain === 'DECEPTIVE_PATTERN') ||
      (currentFilter === 'CRITICAL' && sev >= 4);
    const matchesSearch =
      !currentSearchTerm ||
      String(v.rule_id || '').toLowerCase().includes(currentSearchTerm) ||
      String(v.reasoning || '').toLowerCase().includes(currentSearchTerm) ||
      String(v.quote_or_element || '').toLowerCase().includes(currentSearchTerm);
    return matchesCategory && matchesSearch;
  });

  if (filtered.length === 0) {
    container.innerHTML = `<li style="color: var(--text-dim); text-align: center; padding: 2rem;">No violations match the selected filter.</li>`;
    return;
  }

  container.innerHTML = filtered
    .map((v) => {
      const badgeClass =
        v.domain === 'JOURNALISTIC_ETHICS'
          ? 'badge-ethics'
          : v.domain === 'LOGICAL_FALLACY'
            ? 'badge-fallacy'
            : 'badge-deceptive';
      const sev = Number(v.severity) || 0;
      const sevClass = sev >= 4 ? 'sev-high' : sev === 3 ? 'sev-med' : 'sev-low';
      const safeRuleUri = sanitizeRuleUri(v.rule_uri);
      return `
        <li class="violation-card">
          <div class="v-header">
            <div class="v-rule-id">
              <span>${escapeHtml(v.rule_id)}</span>
              <span class="domain-badge ${badgeClass}">${escapeHtml(v.domain)}</span>
            </div>
            <span class="severity-pill ${sevClass}">Severity ${sev}/5</span>
          </div>
          <div class="v-quote-box">"${escapeHtml(v.quote_or_element)}"</div>
          <div class="v-reasoning">${escapeHtml(v.reasoning)}</div>
          <div class="v-footer">
            <span>Rule URI: ${escapeHtml(safeRuleUri)}</span>
            <span>Grounding: Verbatim Match (G=1.0)</span>
          </div>
        </li>
      `;
    })
    .join('');
}

export function setFindingsFilter(cat, btn, activeReport) {
  currentFilter = cat;
  document.querySelectorAll('.filter-chip').forEach((el) => el.classList.remove('active'));
  if (btn) btn.classList.add('active');
  if (activeReport) renderViolationsList(activeReport);
}

export function setFindingsSearchTerm(term, activeReport) {
  currentSearchTerm = String(term || '').toLowerCase().trim();
  if (activeReport) renderViolationsList(activeReport);
}
