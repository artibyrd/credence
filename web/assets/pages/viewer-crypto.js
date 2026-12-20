/**
 * Credence Report Viewer — Fail-Closed WebCrypto Ed25519 & CAS SHA-256 Verifier
 *
 * Preserves v2.30.0 fail-closed cryptographic verification via window.CredenceWS.verifyAuditReport
 * (RFC 8785 Canonical JSON + Ed25519) and real WebCrypto SHA-256 CAS hash verification for
 * unsigned snapshots. Always requires explicit cryptographic or SHA-256 digest matching.
 */

let activeCryptoVerifySeq = 0;

function applyPillState(el, { className, bg, border, color, state, text, title = '' }) {
  el.className = className;
  el.style.background = bg;
  el.style.borderColor = border;
  el.style.color = color;
  el.dataset.verifyState = state;
  el.textContent = text;
  if (title) {
    el.title = title;
  } else {
    el.removeAttribute('title');
  }
}

/**
 * Run fail-closed cryptographic or CAS hash verification on a raw report envelope.
 *
 * @param {object} rawReport
 * @param {object} displayReport
 * @param {string} displayTitle
 * @param {(verifiedReport: object, displayTitle: string) => void} onVerifiedPayload
 */
export function verifyViewerReport(rawReport, displayReport, displayTitle, onVerifiedPayload) {
  const verifySeq = ++activeCryptoVerifySeq;
  const sigStatusEl = document.getElementById('signature-status');
  if (!sigStatusEl) return;

  const hasSignatureFields = Boolean(rawReport && (rawReport.node_signature || rawReport.node_pubkey));

  if (!hasSignatureFields) {
    const expectedSha = String((rawReport && (rawReport.content_sha256 || rawReport.sha)) || '')
      .replace(/^sha256:/i, '')
      .trim();
    const sourceText = rawReport && typeof rawReport.article_text === 'string' ? rawReport.article_text : '';

    if (!sourceText) {
      applyPillState(sigStatusEl, {
        className: 'sig-pill',
        bg: 'rgba(245, 158, 11, 0.15)',
        border: 'rgba(245, 158, 11, 0.4)',
        color: '#fbbf24',
        state: 'unsigned-unchecked',
        text: '⚠️ UNSIGNED — HASH NOT CHECKED',
      });
      return;
    }

    if (!/^[0-9a-fA-F]{64}$/.test(expectedSha)) {
      applyPillState(sigStatusEl, {
        className: 'sig-pill sig-invalid',
        bg: 'rgba(244, 63, 94, 0.15)',
        border: 'rgba(244, 63, 94, 0.4)',
        color: '#f43f5e',
        state: 'unsigned-cas-mismatch',
        text: '❌ CAS HASH MISMATCH',
      });
      return;
    }

    if (window.crypto && window.crypto.subtle) {
      applyPillState(sigStatusEl, {
        className: 'sig-pill',
        bg: '',
        border: '',
        color: '',
        state: 'verifying',
        text: '⏳ CHECKING CAS HASH',
      });
      window.crypto.subtle
        .digest('SHA-256', new TextEncoder().encode(sourceText))
        .then((buf) => {
          if (verifySeq !== activeCryptoVerifySeq) return;
          const computedHex = Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, '0')).join('');
          if (computedHex.toLowerCase() === expectedSha.toLowerCase()) {
            applyPillState(sigStatusEl, {
              className: 'sig-pill',
              bg: 'rgba(245, 158, 11, 0.15)',
              border: 'rgba(245, 158, 11, 0.4)',
              color: '#fbbf24',
              state: 'unsigned-cas-match',
              text: '⚠️ UNSIGNED — CAS HASH MATCH',
            });
          } else {
            applyPillState(sigStatusEl, {
              className: 'sig-pill sig-invalid',
              bg: 'rgba(244, 63, 94, 0.15)',
              border: 'rgba(244, 63, 94, 0.4)',
              color: '#f43f5e',
              state: 'unsigned-cas-mismatch',
              text: '❌ CAS HASH MISMATCH',
            });
          }
        })
        .catch(() => {
          if (verifySeq !== activeCryptoVerifySeq) return;
          applyPillState(sigStatusEl, {
            className: 'sig-pill sig-invalid',
            bg: 'rgba(244, 63, 94, 0.15)',
            border: 'rgba(244, 63, 94, 0.4)',
            color: '#f43f5e',
            state: 'unavailable',
            text: '❌ VERIFICATION UNAVAILABLE',
          });
        });
      return;
    }

    applyPillState(sigStatusEl, {
      className: 'sig-pill sig-invalid',
      bg: 'rgba(244, 63, 94, 0.15)',
      border: 'rgba(244, 63, 94, 0.4)',
      color: '#f43f5e',
      state: 'unavailable',
      text: '❌ VERIFICATION UNAVAILABLE',
    });
    return;
  }

  if (window.CredenceWS && typeof window.CredenceWS.verifyAuditReport === 'function') {
    applyPillState(sigStatusEl, {
      className: 'sig-pill',
      bg: '',
      border: '',
      color: '',
      state: 'verifying',
      text: '⏳ VERIFYING ED25519',
    });
    window.CredenceWS.verifyAuditReport(rawReport)
      .then((result) => {
        if (verifySeq !== activeCryptoVerifySeq) return;
        if (result && result.valid === true && result.payload) {
          const verifiedDisplay = {
            ...displayReport,
            ...result.payload,
            title: displayTitle,
            node_pubkey: rawReport.node_pubkey,
            node_signature: rawReport.node_signature,
            signable_payload: result.payload,
          };
          if (typeof onVerifiedPayload === 'function') {
            onVerifiedPayload(verifiedDisplay, displayTitle);
          }
          if (result.trustedSigner === true) {
            applyPillState(sigStatusEl, {
              className: 'sig-pill sig-valid',
              bg: '',
              border: '',
              color: '',
              state: 'verified-trusted',
              text: '✅ ED25519 VERIFIED (RFC 8785)',
              title: `Trusted Genesis signer (${(result.signerPubkey || '').slice(0, 16)}...)`,
            });
          } else {
            const fp = (result.signerPubkey || String(rawReport.node_pubkey || '')).slice(0, 8);
            applyPillState(sigStatusEl, {
              className: 'sig-pill',
              bg: 'rgba(245, 158, 11, 0.15)',
              border: 'rgba(245, 158, 11, 0.4)',
              color: '#fbbf24',
              state: 'verified-untrusted',
              text: `⚠️ ED25519 VALID — UNTRUSTED SIGNER (${fp})`,
              title: `Valid signature from non-Genesis key ${result.signerPubkey || ''}`,
            });
          }
        } else {
          applyPillState(sigStatusEl, {
            className: 'sig-pill sig-invalid',
            bg: 'rgba(244, 63, 94, 0.15)',
            border: 'rgba(244, 63, 94, 0.4)',
            color: '#f43f5e',
            state: 'mismatch',
            text: '❌ SIGNATURE MISMATCH',
            title: (result && result.error) || 'Cryptographic verification failed',
          });
        }
      })
      .catch((err) => {
        if (verifySeq !== activeCryptoVerifySeq) return;
        applyPillState(sigStatusEl, {
          className: 'sig-pill sig-invalid',
          bg: 'rgba(244, 63, 94, 0.15)',
          border: 'rgba(244, 63, 94, 0.4)',
          color: '#f43f5e',
          state: 'error',
          text: '❌ VERIFICATION ERROR',
          title: err && err.message ? err.message : String(err),
        });
      });
    return;
  }

  applyPillState(sigStatusEl, {
    className: 'sig-pill sig-invalid',
    bg: 'rgba(244, 63, 94, 0.15)',
    border: 'rgba(244, 63, 94, 0.4)',
    color: '#f43f5e',
    state: 'unavailable',
    text: '❌ VERIFICATION UNAVAILABLE',
  });
}

export function resetViewerCryptoBadge(text = '⏳ AWAITING INPUT', state = 'idle') {
  activeCryptoVerifySeq += 1;
  const sigStatusEl = document.getElementById('signature-status');
  if (!sigStatusEl) return;
  applyPillState(sigStatusEl, {
    className: 'sig-pill',
    bg: 'rgba(148, 163, 184, 0.12)',
    border: 'rgba(148, 163, 184, 0.35)',
    color: '#cbd5e1',
    state,
    text,
  });
}
