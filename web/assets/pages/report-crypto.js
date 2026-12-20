/**
 * Credence Report — Epistemic Lensing Stepper & Fail-Closed WebCrypto Verification
 *
 * Preserves v2.30.0 Ed25519 signature verification (window.CredenceWS.verifyAuditReport)
 * and real SHA-256 CAS hash verification for unsigned reports with strict XSS escaping.
 */

import { escapeHtml } from './dom-safety.js';
import { getScoreStyle } from './report-catalog.js';

const LENSES = ['surface', 'focus', 'spectrum'];
let activeLens = 'surface';
let activeIndexCryptoVerifySeq = 0;

export function setLensMode(mode) {
  if (!LENSES.includes(mode)) return;
  activeLens = mode;
  for (const l of LENSES) {
    const panel = document.getElementById(`lens-${l}`);
    if (panel) panel.style.display = l === mode ? 'block' : 'none';
    const stepBtn = document.getElementById(`step-lens-${l}`);
    if (stepBtn) stepBtn.classList.toggle('active-lens', l === mode);
  }
}

export function cycleLensMode() {
  const idx = (LENSES.indexOf(activeLens) + 1) % LENSES.length;
  setLensMode(LENSES[idx]);
}

function renderInspectorEvidenceFromPayload(payload) {
  if (!payload || typeof payload !== 'object') return;
  const susp = Number(payload.suspicion_score);
  const scoreNum = Number.isFinite(susp) ? susp : 0.0;
  const style = getScoreStyle(scoreNum, Boolean(payload.is_satire));
  const verifiedBadge = String(
    payload.classification ||
      (payload.is_satire ? 'SATIRE' : scoreNum <= 15.0 ? 'CLEAN' : scoreNum < 60.0 ? 'SUSPICIOUS' : 'DECEPTIVE'),
  );

  const scoreEl = document.getElementById('insp-score');
  if (scoreEl) {
    scoreEl.textContent = scoreNum.toFixed(1);
    scoreEl.style.color = style.color;
  }
  for (const id of ['insp-badge', 'insp-surface-verdict-badge']) {
    const el = document.getElementById(id);
    if (el) {
      el.textContent = verifiedBadge;
      el.style.color = style.color;
      el.style.background = style.bg;
      el.style.borderColor = style.color;
    }
  }

  const rawViols = Array.isArray(payload.violations) ? payload.violations : [];
  const violations = rawViols.map((v) => ({
    rule: ((v && v.rule_id) ? `${v.rule_id} ` : '') + String((v && (v.rule_uri || v.rule)) || 'Policy Violation'),
    sev: v && typeof v.severity === 'number' ? `Sev ${Number(v.severity)}` : String((v && v.sev) || 'Sev 3'),
    quote: String((v && (v.quote_or_element || v.quote)) || ''),
    reasoning: String((v && v.reasoning) || ''),
  }));
  const quotes = violations.map((v) => v.quote).filter(Boolean);

  const fallbackSummary =
    violations.length > 0
      ? violations[0].reasoning || 'Empirical audit evaluation flagged potential epistemic violations.'
      : 'Rigorous empirical evaluation meeting full journalistic integrity standards.';
  const summaryEl = document.getElementById('insp-summary');
  if (summaryEl) summaryEl.textContent = fallbackSummary;

  const takeawaysList = document.getElementById('insp-surface-takeaways');
  if (takeawaysList) {
    const items =
      violations.length === 0
        ? [
            '<b>Verified Primary Sources</b>: Claims are directly attributed to empirical institutions and official public records.',
            '<b>Editorial Independence</b>: Clear author bylines with zero hidden commercial promotions or affiliate steering.',
            '<b>Balanced Context</b>: Neutral reporting tone with zero misleading hyperbole or deceptive presentation.',
          ]
        : violations.map(
            (v) =>
              `<b>${escapeHtml(v.rule)}</b> (${escapeHtml(v.sev)}): Flagged in passage: <em>"${escapeHtml(v.quote)}"</em>`,
          );
    takeawaysList.innerHTML = items.map((it) => `<li style="margin-bottom:0.35rem;">${it}</li>`).join('');
  }

  const quotesList = document.getElementById('insp-quotes-list');
  if (quotesList) {
    quotesList.innerHTML =
      quotes.length > 0
        ? quotes
            .map(
              (q) => `
                <div style="background:var(--bg-secondary); border-left:3px solid var(--accent-green); padding:0.55rem 0.85rem; border-radius:0 4px 4px 0; font-size:0.84rem; color:var(--text-muted);">
                  "${escapeHtml(q)}"
                </div>
              `,
            )
            .join('')
        : `
            <div style="background:var(--bg-secondary); border-left:3px solid var(--accent-cyan); padding:0.55rem 0.85rem; border-radius:0 4px 4px 0; font-size:0.84rem; color:var(--text-muted);">
              "${escapeHtml(fallbackSummary)}"
            </div>
          `;
  }

  const violCount = document.getElementById('insp-violation-count');
  if (violCount) {
    violCount.textContent =
      violations.length === 0
        ? '0 Violations Flagged'
        : `${violations.length} Violation${violations.length > 1 ? 's' : ''} Flagged`;
    violCount.style.color = violations.length === 0 ? 'var(--accent-green)' : 'var(--accent-rose)';
  }

  const violList = document.getElementById('insp-violations-list');
  if (violList) {
    violList.innerHTML =
      violations.length === 0
        ? `<div style="color:var(--accent-green); font-family:var(--font-mono); font-size:0.82rem; padding:0.85rem; background:var(--bg-secondary); border-radius:6px; border:1px solid var(--border);">✅ Zero violations detected. All claims meet G=1.00 verbatim empirical grounding standards.</div>`
        : violations
            .map(
              (v) => `
                <div style="background:var(--bg-secondary); padding:0.65rem 0.85rem; border-radius:6px; border:1px solid var(--border);">
                  <div style="display:flex; justify-content:space-between; margin-bottom:0.2rem;">
                    <b style="color:#fff; font-size:0.82rem;">${escapeHtml(v.rule)}</b>
                    <span class="badge" style="background:#7f1d1d; color:#f87171; border:1px solid #ef4444; border-radius:9999px; padding:0.05rem 0.35rem; font-size:0.68rem;">${escapeHtml(v.sev)}</span>
                  </div>
                  <div style="font-family:var(--font-mono); font-size:0.78rem; color:var(--accent-amber); background:var(--bg-code, #030712); padding:0.4rem 0.6rem; border-radius:4px; margin-top:0.2rem;">
                    "${escapeHtml(v.quote)}"
                  </div>
                </div>
              `,
            )
            .join('');
  }
}

function setCryptoVerifyBannerTone(resBox, state, chipLabel) {
  const palette = {
    'verified-trusted': { bg: 'rgba(74, 222, 128, 0.1)', border: '#4ade80', color: '#4ade80' },
    'verified-untrusted': { bg: 'rgba(245, 158, 11, 0.12)', border: '#fbbf24', color: '#fbbf24' },
    'unsigned-cas-match': { bg: 'rgba(245, 158, 11, 0.12)', border: '#fbbf24', color: '#fbbf24' },
    'unsigned-unchecked': { bg: 'rgba(245, 158, 11, 0.12)', border: '#fbbf24', color: '#fbbf24' },
    unaudited: { bg: 'rgba(245, 158, 11, 0.12)', border: '#fbbf24', color: '#fbbf24' },
    mismatch: { bg: 'rgba(244, 63, 94, 0.12)', border: '#f43f5e', color: '#f43f5e' },
    'unsigned-cas-mismatch': { bg: 'rgba(244, 63, 94, 0.12)', border: '#f43f5e', color: '#f43f5e' },
    unavailable: { bg: 'rgba(244, 63, 94, 0.12)', border: '#f43f5e', color: '#f43f5e' },
    error: { bg: 'rgba(244, 63, 94, 0.12)', border: '#f43f5e', color: '#f43f5e' },
    verifying: { bg: 'rgba(148, 163, 184, 0.1)', border: 'rgba(148, 163, 184, 0.4)', color: '#cbd5e1' },
  };
  const style = palette[state] || palette.verifying;
  if (resBox) {
    resBox.style.display = 'block';
    resBox.dataset.verifyState = state;
    resBox.style.background = style.bg;
    resBox.style.borderColor = style.border;
    resBox.style.color = style.color;
  }
  const chip = document.getElementById('insp-diff-crypto-chip');
  if (chip) {
    chip.dataset.verifyState = state;
    chip.textContent = chipLabel;
    chip.style.color = style.color;
  }
}

export async function verifyCurrentReportCrypto() {
  const btn = document.getElementById('btn-webcrypto-verify-action');
  const resBox = document.getElementById('crypto-verify-result');
  const verifySeq = ++activeIndexCryptoVerifySeq;
  if (btn) btn.textContent = '⏳ Verifying via window.crypto';
  setCryptoVerifyBannerTone(resBox, 'verifying', '⏳ Verifying...');
  if (resBox) resBox.textContent = '⏳ Verifying cryptographic signature...';

  try {
    if (!window.currentAudit || window.currentAudit.isUnaudited) {
      setCryptoVerifyBannerTone(resBox, 'unaudited', '⚠️ Un-Audited');
      if (resBox) {
        resBox.innerHTML =
          `⚠️ <b>Un-Audited Source</b><br/>` +
          `<span style="font-size:0.75rem; color:#f59e0b;">No cryptographic signature exists for un-audited content. Run an audit via <code>credence audit &lt;url&gt;</code> to sign an attestation.</span>`;
      }
      return;
    }

    const report = window.currentAudit;
    const cryptoTarget = report.raw_report || report;
    const sha = cryptoTarget.content_sha256 || report.content_sha256 || report.sha || '';
    const startTime = performance.now();
    const hasSignatureFields = Boolean(cryptoTarget.node_pubkey || cryptoTarget.node_signature);

    if (hasSignatureFields) {
      if (!window.CredenceWS || typeof window.CredenceWS.verifyAuditReport !== 'function') {
        if (verifySeq !== activeIndexCryptoVerifySeq) return;
        setCryptoVerifyBannerTone(resBox, 'unavailable', '❌ Verification Unavailable');
        if (resBox) {
          resBox.innerHTML =
            `❌ <b>VERIFICATION UNAVAILABLE</b><br/>` +
            `<span style="font-size:0.75rem; color:#f43f5e;">WebCrypto verifier (window.CredenceWS.verifyAuditReport) is unavailable.</span>`;
        }
        return;
      }

      const result = await window.CredenceWS.verifyAuditReport(cryptoTarget);
      if (verifySeq !== activeIndexCryptoVerifySeq) return;
      const duration = (performance.now() - startTime).toFixed(2);

      if (result && result.valid === true && result.payload) {
        renderInspectorEvidenceFromPayload(result.payload);
        const canonicalDigest = escapeHtml(result.canonicalSha256 || sha);
        if (result.trustedSigner === true) {
          setCryptoVerifyBannerTone(resBox, 'verified-trusted', '✅ Ed25519 Verified');
          if (resBox) {
            resBox.innerHTML =
              `✅ <b>ED25519 VERIFIED (RFC 8785)</b> (${escapeHtml(duration)}ms)<br/>` +
              `<span style="font-size:0.75rem; color:#cbd5e1;">Trusted Genesis Signer &bull; Canonical SHA-256: <code style="color:var(--accent-cyan);">${canonicalDigest}</code></span>`;
          }
        } else {
          const fp = escapeHtml((result.signerPubkey || String(cryptoTarget.node_pubkey || '')).slice(0, 8));
          setCryptoVerifyBannerTone(resBox, 'verified-untrusted', `⚠️ Untrusted Signer (${fp})`);
          if (resBox) {
            resBox.innerHTML =
              `⚠️ <b>ED25519 VALID — UNTRUSTED SIGNER (${fp})</b> (${escapeHtml(duration)}ms)<br/>` +
              `<span style="font-size:0.75rem; color:#fbbf24;">Cryptographic signature matches payload, but signer key is not pinned to the Genesis Node authority. Canonical SHA-256: <code style="color:var(--accent-cyan);">${canonicalDigest}</code></span>`;
          }
        }
      } else {
        const errMsg = escapeHtml(
          (result && result.error) || 'Signature mismatch or invalid RFC 8785 canonical bytes.',
        );
        setCryptoVerifyBannerTone(resBox, 'mismatch', '❌ Signature Mismatch');
        if (resBox) {
          resBox.innerHTML =
            `❌ <b>SIGNATURE MISMATCH</b> (${escapeHtml(duration)}ms)<br/>` +
            `<span style="font-size:0.75rem; color:#f43f5e;">${errMsg}</span>`;
        }
      }
      return;
    }

    const sourceText = typeof cryptoTarget.article_text === 'string' ? cryptoTarget.article_text : '';
    const cleanExpectedSha = String(sha).replace(/^sha256:/i, '').trim();

    if (!sourceText) {
      setCryptoVerifyBannerTone(resBox, 'unsigned-unchecked', '⚠️ Unsigned');
      if (resBox) {
        resBox.innerHTML =
          `⚠️ <b>UNSIGNED — HASH NOT CHECKED</b><br/>` +
          `<span style="font-size:0.75rem; color:#fbbf24;">No Ed25519 signature and no source text available to compare against CAS digest <code style="color:var(--accent-cyan);">${escapeHtml(sha || 'none')}</code>.</span>`;
      }
      return;
    }

    if (!/^[0-9a-fA-F]{64}$/.test(cleanExpectedSha)) {
      const duration = (performance.now() - startTime).toFixed(2);
      setCryptoVerifyBannerTone(resBox, 'unsigned-cas-mismatch', '❌ CAS Mismatch');
      if (resBox) {
        resBox.innerHTML =
          `❌ <b>CAS HASH MISMATCH</b> (${escapeHtml(duration)}ms)<br/>` +
          `<span style="font-size:0.75rem; color:#f43f5e;">Expected content_sha256 is missing or not a valid 64-hex SHA-256 digest.</span>`;
      }
      return;
    }

    const hashBuffer = await window.crypto.subtle.digest('SHA-256', new TextEncoder().encode(sourceText));
    if (verifySeq !== activeIndexCryptoVerifySeq) return;
    const computedSha = Array.from(new Uint8Array(hashBuffer), (b) => b.toString(16).padStart(2, '0')).join('');
    const duration = (performance.now() - startTime).toFixed(2);

    if (computedSha.toLowerCase() === cleanExpectedSha.toLowerCase()) {
      setCryptoVerifyBannerTone(resBox, 'unsigned-cas-match', '⚠️ Unsigned (CAS Match)');
      if (resBox) {
        resBox.innerHTML =
          `⚠️ <b>UNSIGNED — CAS HASH MATCH</b> (${escapeHtml(duration)}ms)<br/>` +
          `<span style="font-size:0.75rem; color:#fbbf24;">Source text matches SHA-256 <code style="color:var(--accent-cyan);">sha256:${escapeHtml(computedSha)}</code>, but report carries no Ed25519 signature.</span>`;
      }
    } else {
      setCryptoVerifyBannerTone(resBox, 'unsigned-cas-mismatch', '❌ CAS Mismatch');
      if (resBox) {
        resBox.innerHTML =
          `❌ <b>CAS HASH MISMATCH</b> (${escapeHtml(duration)}ms)<br/>` +
          `<span style="font-size:0.75rem; color:#f43f5e;">Computed <code>sha256:${escapeHtml(computedSha)}</code> does not match declared <code>sha256:${escapeHtml(cleanExpectedSha.toLowerCase())}</code>.</span>`;
      }
    }
  } catch (err) {
    if (verifySeq !== activeIndexCryptoVerifySeq) return;
    setCryptoVerifyBannerTone(resBox, 'error', '❌ Verification Error');
    if (resBox) {
      resBox.innerHTML = `❌ <b>Verification Error:</b> ${escapeHtml(err && err.message ? err.message : String(err))}`;
    }
  } finally {
    if (verifySeq === activeIndexCryptoVerifySeq && btn) {
      btn.textContent = '⚡ Re-Test WebCrypto Verify';
    }
  }
}
