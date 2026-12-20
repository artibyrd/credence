/**
 * Credence Report Viewer — Report Display, Empty/Un-Audited States & Export Helpers
 *
 * Strictly zero-mock and XSS-hardened via dom-safety.js. Renders Human, Compact, and
 * Raw JSON views, clean parameterless empty state, and authentic .ws-empty-card for
 * un-audited sources.
 */

import { escapeHtml, safeHref } from './dom-safety.js';
import { resolveDisplayTitle, showToast } from './viewer-catalog.js';
import { resetViewerCryptoBadge, verifyViewerReport } from './viewer-crypto.js';
import {
  generateExecutiveSummary,
  renderFindingDetailCard,
  renderInContextReader,
  renderTrustDimensions,
  renderViolationsList,
  setFindingsFilter,
  setFindingsSearchTerm,
} from './viewer-findings.js';

let activeReport = null;
let isJsonMinified = false;

export function getActiveReport() {
  return activeReport;
}

function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = String(value);
}

export function renderEmptyState() {
  activeReport = null;
  document.title = 'Epistemic Audit Viewer — Credence Trust Network';
  resetViewerCryptoBadge('⏳ READY FOR INPUT', 'idle');

  const histLink = document.getElementById('header-history-link');
  if (histLink) histLink.setAttribute('href', 'history.html');

  setText('page-title', 'Epistemic Audit Viewer');
  setText('target-url', 'No URL specified — enter a URL/hash above or select from Explore');

  const scoreEl = document.getElementById('suspicion-score');
  const badgeEl = document.getElementById('classification-badge');
  if (scoreEl) {
    scoreEl.className = 'score-big';
    scoreEl.textContent = '--';
  }
  if (badgeEl) {
    badgeEl.className = 'verdict-tag';
    badgeEl.textContent = 'READY FOR AUDIT';
  }

  setText('density-index', 'Density: -- / 1k words');
  setText('eval-method-badge', 'LLM Multi-Agent Evaluator • Ready for Input');

  const summaryEl = document.getElementById('exec-summary-text');
  if (summaryEl) {
    summaryEl.textContent =
      'Enter a webpage URL or SHA-256 content hash in the search bar above to inspect a verified attestation, or explore audited reports from the toolbar (Recent, Top Clean, Most Flagged, Satire).';
  }
  const signalsEl = document.getElementById('trust-signals-container');
  if (signalsEl) {
    signalsEl.innerHTML = `
      <span class="signal-tag" style="background: rgba(148,163,184,0.1); border-color: rgba(148,163,184,0.3); color: #cbd5e1;">ℹ️ Awaiting URL Input</span>
      <span class="signal-tag" style="background: rgba(148,163,184,0.1); border-color: rgba(148,163,184,0.3); color: #cbd5e1;">🔒 RFC 8785 Ed25519 Ready</span>
    `;
  }

  for (const id of ['dim-ethics-score', 'dim-fallacy-score', 'dim-deceptive-score']) setText(id, '-- / 100');
  for (const id of ['dim-ethics-bar', 'dim-fallacy-bar', 'dim-deceptive-bar']) {
    const bar = document.getElementById(id);
    if (bar) bar.style.width = '0%';
  }

  for (const id of ['meta-sha256', 'meta-simhash', 'meta-node-pubkey', 'meta-timestamp', 'crypto-pubkey', 'crypto-signature']) {
    setText(id, '--');
  }

  setText('tab-findings-count', '0');
  const violContainer = document.getElementById('violations-container');
  if (violContainer) {
    violContainer.innerHTML = `
      <li class="ws-empty-card" style="padding: 2.25rem 1rem; text-align: center; color: var(--text-muted);">
        <div style="font-size: 1.5rem; margin-bottom: 0.5rem;">🔍</div>
        <strong>No Report Loaded</strong>
        <p style="font-size: 0.85rem; margin-top: 0.35rem;">Enter a URL or content hash above to inspect itemized ethical and logical findings.</p>
      </li>
    `;
  }
  const readerBody = document.getElementById('reader-article-body');
  if (readerBody) {
    readerBody.innerHTML = `
      <div class="ws-empty-card" style="padding: 2.25rem 1rem; text-align: center; color: var(--text-muted);">
        <div style="font-size: 1.5rem; margin-bottom: 0.5rem;">📖</div>
        <strong>No Article Ingested</strong>
        <p style="font-size: 0.85rem; margin-top: 0.35rem;">Enter a URL in the search bar above to read verified source text with highlighted forensic findings.</p>
      </div>
    `;
  }

  setText('export-md-preview', '# Credence Epistemic Audit\n\nNo report loaded. Enter a URL or SHA-256 above to generate a summary.');
  setText('export-json-preview', '{\n  "status": "waiting_for_input",\n  "message": "Enter URL or content SHA-256 above to view RFC 8785 signed JSON attestation"\n}');
  setText('raw-json-display', '{\n  "status": "waiting_for_input",\n  "message": "Enter URL or content SHA-256 above to view raw attestation envelope"\n}');

  setText('compact-title', 'Epistemic Audit Viewer');
  setText('compact-url', 'No URL specified');
  const cPill = document.getElementById('compact-verdict-pill');
  if (cPill) {
    cPill.className = 'sig-pill';
    cPill.textContent = 'WAITING';
  }
  setText('compact-score', '-- / 100.0');
  setText('compact-density', '--');
  setText('compact-conf', '--');
  setText('compact-sha', '--');
  setText('compact-exec-text', 'Enter a URL or content SHA-256 above to inspect an audit report.');
  const cBody = document.getElementById('compact-findings-body');
  if (cBody) {
    cBody.innerHTML = `<tr><td colspan="5" style="color: var(--text-muted); padding: 1.5rem; text-align: center;">No audit report loaded.</td></tr>`;
  }

  const hq = document.getElementById('header-query');
  if (hq) hq.value = '';
}

export function renderUnauditedState(targetQuery) {
  renderEmptyState();
  const safeQuery = String(targetQuery || '');
  resetViewerCryptoBadge('⚠️ UN-AUDITED SOURCE', 'unaudited');

  setText('page-title', 'Un-Audited Source');
  setText('target-url', safeQuery);
  const badgeEl = document.getElementById('classification-badge');
  if (badgeEl) badgeEl.textContent = 'UN-AUDITED';

  const summaryEl = document.getElementById('exec-summary-text');
  if (summaryEl) {
    summaryEl.innerHTML = `
      <div class="ws-empty-card" style="padding: 1rem 1.25rem; margin-top: 0.25rem;">
        <strong style="color:#fff;">Un-Audited Source</strong>
        <p style="margin: 0.35rem 0 0; color: var(--text-muted); font-size: 0.88rem;">
          No signed audit attestation was found in <code>reports.json</code> or the live compute API for <code>${escapeHtml(safeQuery)}</code>.
          Run <code>credence audit &lt;url&gt;</code> on a local node to evaluate and sign this source.
        </p>
      </div>
    `;
  }
  const hq = document.getElementById('header-query');
  if (hq) hq.value = safeQuery;
}

export function generateExportPreviews(report) {
  const suspScore = typeof report.suspicion_score === 'number' ? report.suspicion_score : 0.0;
  const sha = report.content_sha256 || (report.id ? String(report.id) : '');
  const violations = report.violations || [];
  const hasElevatedSuspicion = suspScore > 15.0 && !report.is_satire;

  let summaryContent = '';
  if (violations.length > 0) {
    summaryContent = violations
      .map((v, i) => `${i + 1}. **[${v.rule_id}]** (Sev ${v.severity}/5): "${v.quote_or_element}" — *${v.reasoning}*`)
      .join('\n');
  } else if (hasElevatedSuspicion) {
    summaryContent = `⚠️ Elevated heuristic suspicion (\`${suspScore.toFixed(1)} / 100.0\`). Summary catalog snapshot.`;
  } else {
    summaryContent = `✓ High epistemic integrity. No grounded violations detected.`;
  }

  const hasConf = typeof report.confidence_score === 'number' && Number.isFinite(report.confidence_score);
  const confLabel = hasConf ? `${Math.round(report.confidence_score * 100)}% Confidence` : 'Confidence: —';
  const md = `# Credence Epistemic Audit Report

- **Target URL:** \`${report.url || ''}\`
- **Verdict:** **${report.is_satire ? 'SATIRE / PARODY' : report.classification || 'AUDITED'}** (\`${suspScore.toFixed(1)} / 100.0\`)
- **Evaluation Method:** ${report.evaluation_method || 'LLM Multi-Agent Pipeline'} (${confLabel})
- **Content SHA-256:** \`${sha}\`
- **Node PubKey:** \`${report.node_pubkey || 'Unsigned'}\`

## Summary & Findings
${summaryContent}

*Verified via Credence Decentralized Trust Network (RFC 8785 Ed25519)*`;

  setText('export-md-preview', md);
  setText('export-json-preview', JSON.stringify(report, null, 2));

  const badgeHtml = `<a href="https://credence.report/viewer.html?q=${encodeURIComponent(sha)}" target="_blank" rel="noopener"><img src="https://credence.report/badge.svg?score=${suspScore.toFixed(0)}&verdict=${encodeURIComponent(report.is_satire ? 'SATIRE' : report.classification || 'AUDITED')}" alt="Credence Epistemic Audit" /></a>`;
  setText('export-badge-preview', badgeHtml);
}

export function applyReportDisplayFields(report, displayTitle) {
  document.title = `${displayTitle} — Credence Epistemic Audit`;

  const histLink = document.getElementById('header-history-link');
  if (histLink && report.url) {
    histLink.setAttribute('href', safeHref(`history.html?url=${encodeURIComponent(report.url)}`, { allowRelative: true }));
  }

  const suspScore = typeof report.suspicion_score === 'number' ? report.suspicion_score : 0.0;
  const density = typeof report.suspicion_density === 'number' ? report.suspicion_density : 0.0;
  const hasConf = typeof report.confidence_score === 'number' && Number.isFinite(report.confidence_score);
  const confText = hasConf ? `${Math.round(report.confidence_score * 100)}%` : '—';
  const sha =
    report.content_sha256 ||
    (report.id ? (String(report.id).startsWith('sha256:') ? String(report.id) : `sha256:${report.id}`) : '--');
  const simhash =
    report.simhash_64 || (report.content_sha256 ? `0x${report.content_sha256.replace(/^sha256:/, '').slice(0, 16)}` : '--');

  setText('page-title', displayTitle);
  setText('target-url', report.url || 'N/A');

  const scoreEl = document.getElementById('suspicion-score');
  const badgeEl = document.getElementById('classification-badge');
  let scoreClass = 'clean';
  let verdictLabel = 'CLEAN';
  if (report.is_satire) {
    scoreClass = 'satire';
    verdictLabel = 'SATIRE / PARODY';
  } else if (suspScore <= 15.0) {
    scoreClass = 'clean';
    verdictLabel = 'CLEAN';
  } else if (suspScore <= 40.0) {
    scoreClass = 'low_suspicion';
    verdictLabel = 'LOW SUSPICION';
  } else if (suspScore <= 70.0) {
    scoreClass = 'suspicious';
    verdictLabel = 'SUSPICIOUS';
  } else {
    scoreClass = 'deceptive';
    verdictLabel = 'HIGH DECEPTION';
  }

  if (scoreEl) {
    scoreEl.className = `score-big ${scoreClass}`;
    scoreEl.textContent = suspScore.toFixed(1);
  }
  if (badgeEl) {
    badgeEl.className = `verdict-tag ${scoreClass}`;
    badgeEl.textContent = verdictLabel;
  }

  setText('density-index', `Density: ${density.toFixed(1)} / 1k words`);
  setText(
    'eval-method-badge',
    `Evaluated via ${report.evaluation_method || 'LLM Multi-Agent Pipeline'} • ${hasConf ? `${confText} Confidence` : 'Confidence: —'}`,
  );

  const advisoryBanner = document.getElementById('heuristic-advisory-banner');
  if (advisoryBanner) {
    if (report.evaluation_method && String(report.evaluation_method).includes('offline_structural_heuristic')) {
      advisoryBanner.style.display = 'block';
      advisoryBanner.innerHTML =
        '⚠️ <strong>Offline Structural Heuristic Engine (v1.1.0)</strong>: Confidence bounded at 25% max. Extracted quotes are grounded verbatim (<em>G=1.00</em>) against source DOM. Deep multi-agent LLM evaluations provide complete 42-rule taxonomy depth.';
    } else {
      advisoryBanner.style.display = 'none';
    }
  }

  generateExecutiveSummary(report);
  renderTrustDimensions(report);

  setText('meta-sha256', sha);
  setText('meta-simhash', simhash);
  setText('meta-node-pubkey', report.node_pubkey || '--');
  setText('meta-timestamp', report.audited_at || '--');
  setText('crypto-pubkey', report.node_pubkey || 'Not Signed');
  setText('crypto-signature', report.node_signature || 'Not Signed');

  renderInContextReader(report);
  renderViolationsList(report);
  generateExportPreviews(report);

  setText('compact-title', displayTitle || 'Epistemic Audit');
  setText('compact-url', report.url || 'N/A');
  const cPill = document.getElementById('compact-verdict-pill');
  if (cPill) {
    cPill.className = `sig-pill ${scoreClass}`;
    cPill.textContent = `${verdictLabel} (${suspScore.toFixed(1)})`;
  }
  setText('compact-score', `${suspScore.toFixed(1)} / 100.0`);
  setText('compact-density', `${density.toFixed(1)} / 1k words`);
  setText('compact-conf', confText);
  setText('compact-sha', sha);
  const execEl = document.getElementById('exec-summary-text');
  setText('compact-exec-text', execEl ? execEl.textContent : '');

  const compactBody = document.getElementById('compact-findings-body');
  if (compactBody) {
    if (!report.violations || report.violations.length === 0) {
      compactBody.innerHTML =
        suspScore > 15.0 && !report.is_satire
          ? `<tr><td colspan="5" style="color: var(--accent-amber); padding: 1rem; text-align: center;">⚠️ Elevated heuristic suspicion (${escapeHtml(suspScore.toFixed(1))} / 100). Summary catalog view.</td></tr>`
          : `<tr><td colspan="5" style="color: var(--accent-green); padding: 1rem; text-align: center;">✓ No grounded violations detected on this page. High epistemic integrity.</td></tr>`;
    } else {
      compactBody.innerHTML = report.violations
        .map((v) => {
          const sev = Number(v.severity) || 0;
          return `
            <tr>
              <td><code style="color: var(--accent-cyan);">${escapeHtml(v.rule_id)}</code></td>
              <td style="color: var(--text-dim); font-size: 0.8rem;">${escapeHtml(v.domain)}</td>
              <td style="text-align: center;"><span class="severity-pill ${sev >= 4 ? 'sev-high' : sev === 3 ? 'sev-med' : 'sev-low'}">${sev}/5</span></td>
              <td style="font-style: italic; color: #cbd5e1; font-size: 0.85rem;">"${escapeHtml(v.quote_or_element)}"</td>
              <td style="color: var(--text-muted); font-size: 0.85rem;">${escapeHtml(v.reasoning)}</td>
            </tr>
          `;
        })
        .join('');
    }
  }

  setText('raw-json-display', JSON.stringify(report, null, isJsonMinified ? 0 : 2));
  setText('api-curl-snippet', `curl -s "https://credence.report/viewer.html?q=${encodeURIComponent(sha)}&view=raw"`);

  const schemaScript = document.getElementById('schema-claim-review');
  if (schemaScript) {
    const ldData = {
      '@context': 'https://schema.org',
      '@type': 'ClaimReview',
      url: window.location.href,
      claimReviewed: displayTitle || 'Webpage Content Integrity',
      itemReviewed: { '@type': 'WebPage', url: report.url || '', name: displayTitle },
      author: { '@type': 'Organization', name: 'Credence Trust Network', url: 'https://credence.run' },
      reviewRating: {
        '@type': 'Rating',
        ratingValue: String(suspScore.toFixed(1)),
        bestRating: '100.0',
        worstRating: '0.0',
        alternateName: verdictLabel,
      },
    };
    schemaScript.textContent = JSON.stringify(ldData, null, 2).replace(/</g, '\\u003c');
  }
}

export function renderReport(rawReport) {
  const displayTitle = resolveDisplayTitle(rawReport);
  const displayReport = {
    ...rawReport,
    title: displayTitle,
    violations: rawReport.violations || rawReport.findings || [],
  };
  activeReport = displayReport;
  applyReportDisplayFields(displayReport, displayTitle);

  verifyViewerReport(rawReport, displayReport, displayTitle, (verifiedDisplay, title) => {
    activeReport = verifiedDisplay;
    applyReportDisplayFields(verifiedDisplay, title);
  });
}

export function inspectFinding(idx) {
  renderFindingDetailCard(activeReport, idx);
}

export function filterFindings(cat, btn) {
  setFindingsFilter(cat, btn, activeReport);
}

export function searchFindings(term) {
  setFindingsSearchTerm(term, activeReport);
}

export function copyMarkdownSummary() {
  const el = document.getElementById('export-md-preview');
  if (el && navigator.clipboard) {
    navigator.clipboard.writeText(el.textContent || '').then(() => showToast('Markdown summary copied!'));
  }
}

export function copyJsonAttestation() {
  if (!activeReport || !navigator.clipboard) return;
  const text = JSON.stringify(activeReport, null, isJsonMinified ? 0 : 2);
  navigator.clipboard.writeText(text).then(() => showToast('Signed JSON attestation copied!'));
}

export function copyBadgeSnippet() {
  const el = document.getElementById('export-badge-preview');
  if (el && navigator.clipboard) {
    navigator.clipboard.writeText(el.textContent || '').then(() => showToast('HTML badge snippet copied!'));
  }
}

export function copyCurlSnippet() {
  const el = document.getElementById('api-curl-snippet');
  if (el && navigator.clipboard) {
    navigator.clipboard.writeText(el.textContent || '').then(() => showToast('cURL command copied!'));
  }
}

export function toggleJsonMinify(btn) {
  isJsonMinified = !isJsonMinified;
  if (btn) btn.textContent = isJsonMinified ? 'Pretty Print' : 'Minify';
  if (activeReport) {
    setText('raw-json-display', JSON.stringify(activeReport, null, isJsonMinified ? 0 : 2));
  }
}
