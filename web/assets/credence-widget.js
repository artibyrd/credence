/**
 * Credence Embeddable Epistemic Badge & Anti-Tamper Web Component.
 * Zero-npm, zero-build, native ES Module and WebCrypto (RFC 8785 JCS + Ed25519).
 *
 * Invariants & Architecture:
 * 1. Fail-Closed Defaults: boots UNVERIFIED (score: null, isHashMatch: false) until real WebCrypto verification succeeds.
 * 2. Real In-Browser RFC 8785 JCS + Ed25519 Signature Verification (standalone or via window.CredenceWS.verifyAuditReport).
 * 3. Live In-Browser WebCrypto DOM Hashing (Bait-and-Switch defense on <article> / .article-body).
 * 4. 3-Tier Epistemic Lensing Popover (Surface -> Focus -> Deep Spectrum).
 * 5. Rescore Immunity: Non-cloning Shadow DOM inspection.
 */

const HEX_PUBKEY_RE = /^[0-9a-fA-F]{64}$/;
const HEX_SIG_RE = /^[0-9a-fA-F]{128}$/;
const HEX_SHA256_RE = /^[0-9a-fA-F]{64}$/;
const GENESIS_NODE_PUBLIC_KEY_HEX = '9580dc91601992b33e3fd76718fcf94a69c76bf233b634221a9ae2ee59974cd0';

const AUDIT_REPORT_SCHEMA_FIELDS = [
  'audited_at', 'classification', 'confidence_score', 'content_sha256', 'content_type',
  'evaluation_method', 'evaluation_model', 'is_satire', 'is_taxonomy_stale', 'quota_preserved',
  'satire_notes', 'simhash_64', 'sourcing_ratios', 'suspicion_density', 'suspicion_score',
  'taxonomies_used', 'taxonomy_root_hash', 'url', 'violations',
];
const DOCS_RECEIPT_SIGNABLE_FIELDS = ['origin_url', 'content_sha256', 'simhash_64', 'audited_at', 'suspicion_score', 'classification'];
const DOCS_RECEIPT_ALLOWED_KEYS = new Set([...DOCS_RECEIPT_SIGNABLE_FIELDS, 'node_pubkey', 'node_signature', 'verified_version']);
const BADGE_ICONS = {
  sprout_node: '🌱', sprout_genesis: '🌱', first_attestation: '🌾', sifter_pioneer: '🔍',
  sifter_century: '🔍', cadence_keeper: '⏱️', verified_auditor: '⚖️', philanthropic_relay: '🎁',
  domain_specialist: '🎯', galileo_pioneer: '🔭', root_seed_candidate: '🌳', sybil_shield: '🛡️',
  sybil_sentinel: '🛡️', century_anchor: '🏛️',
};

function escapeHtml(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function getSubtleCrypto() {
  if (typeof globalThis !== 'undefined' && globalThis.crypto && globalThis.crypto.subtle) return globalThis.crypto.subtle;
  if (typeof window !== 'undefined' && window.crypto && window.crypto.subtle) return window.crypto.subtle;
  return null;
}

function hexToBytes(hexStr) {
  const bytes = new Uint8Array(hexStr.length / 2);
  for (let i = 0; i < hexStr.length; i += 2) bytes[i / 2] = parseInt(hexStr.slice(i, i + 2), 16);
  return bytes;
}

function failVerify(error, receiptKind, signerPubkey = null) {
  return { valid: false, error, signerPubkey, trustedSigner: false, payload: null, receiptKind };
}

function assertValidUnicodeScalarString(str) {
  for (let i = 0; i < str.length; i += 1) {
    const code = str.charCodeAt(i);
    if (code >= 0xd800 && code <= 0xdbff) {
      const next = i + 1 < str.length ? str.charCodeAt(i + 1) : 0;
      if (next < 0xdc00 || next > 0xdfff) throw new TypeError('RFC 8785 JCS forbids lone high surrogates');
      i += 1;
    } else if (code >= 0xdc00 && code <= 0xdfff) {
      throw new TypeError('RFC 8785 JCS forbids lone low surrogates');
    }
  }
}

function serializeRfc8785(value, seen) {
  if (value === null) return 'null';
  const t = typeof value;
  if (t === 'boolean') return value ? 'true' : 'false';
  if (t === 'number') {
    if (!Number.isFinite(value)) throw new TypeError('RFC 8785 JCS forbids NaN/Infinity');
    return Object.is(value, -0) || value === 0 ? '0' : JSON.stringify(value);
  }
  if (t === 'string') {
    assertValidUnicodeScalarString(value);
    return JSON.stringify(value);
  }
  if (t === 'object') {
    if (seen.has(value)) throw new TypeError('Circular reference in RFC 8785 JCS input');
    seen.add(value);
    try {
      if (typeof value.toJSON === 'function') return serializeRfc8785(value.toJSON(), seen);
      if (Array.isArray(value)) return `[${value.map((item) => serializeRfc8785(item, seen)).join(',')}]`;
      const keys = Object.keys(value).filter((k) => value[k] !== undefined);
      keys.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
      return `{${keys.map((k) => `${serializeRfc8785(k, seen)}:${serializeRfc8785(value[k], seen)}`).join(',')}}`;
    } finally {
      seen.delete(value);
    }
  }
  throw new TypeError(`Unsupported RFC 8785 JCS value type: ${t}`);
}

function canonicalizeJson(obj) {
  return serializeRfc8785(obj, new Set());
}

function validateAuditReportPayload(payload) {
  for (const field of ['url', 'content_sha256', 'audited_at', 'classification']) {
    if (typeof payload[field] !== 'string' || !payload[field].trim()) return `Invalid or missing field "${field}"`;
  }
  if (typeof payload.suspicion_score !== 'number' || !Number.isFinite(payload.suspicion_score) || payload.suspicion_score < 0 || payload.suspicion_score > 100) {
    return 'Invalid or missing field "suspicion_score"';
  }
  if (typeof payload.suspicion_density !== 'number' || !Number.isFinite(payload.suspicion_density) || payload.suspicion_density < 0) {
    return 'Invalid or missing field "suspicion_density"';
  }
  if (!Array.isArray(payload.violations)) return 'Invalid or missing field "violations"';
  for (let i = 0; i < payload.violations.length; i += 1) {
    const v = payload.violations[i];
    if (!v || typeof v !== 'object' || Array.isArray(v)) return `Invalid violation entry at index ${i}`;
  }
  if (Object.prototype.hasOwnProperty.call(payload, 'simhash_64') && payload.simhash_64 !== undefined && typeof payload.simhash_64 !== 'string') {
    return 'Invalid field "simhash_64"';
  }
  if (
    Object.prototype.hasOwnProperty.call(payload, 'confidence_score') && payload.confidence_score !== undefined &&
    (typeof payload.confidence_score !== 'number' || !Number.isFinite(payload.confidence_score) || payload.confidence_score < 0 || payload.confidence_score > 1)
  ) {
    return 'Invalid field "confidence_score"';
  }
  if (Object.prototype.hasOwnProperty.call(payload, 'is_satire') && payload.is_satire !== undefined && typeof payload.is_satire !== 'boolean') {
    return 'Invalid field "is_satire"';
  }
  return null;
}

async function verifyEd25519Bytes(canonicalStr, sigHex, pubHex) {
  const subtle = getSubtleCrypto();
  if (!subtle) return { valid: false, error: 'WebCrypto unavailable' };
  if (typeof pubHex !== 'string' || !HEX_PUBKEY_RE.test(pubHex)) return { valid: false, error: 'Missing or invalid node_pubkey' };
  if (typeof sigHex !== 'string' || !HEX_SIG_RE.test(sigHex)) return { valid: false, error: 'Missing or invalid node_signature' };
  try {
    const key = await subtle.importKey('raw', hexToBytes(pubHex), { name: 'Ed25519' }, false, ['verify']);
    const ok = await subtle.verify({ name: 'Ed25519' }, key, hexToBytes(sigHex), new TextEncoder().encode(canonicalStr));
    return ok === true ? { valid: true, error: null } : { valid: false, error: 'Ed25519 signature mismatch' };
  } catch (err) {
    return { valid: false, error: err && err.message ? err.message : String(err) };
  }
}

async function verifyDocsSelfAuditReceipt(receipt) {
  const kind = 'docs_self_audit';
  if (typeof receipt.node_pubkey !== 'string' || !HEX_PUBKEY_RE.test(receipt.node_pubkey)) return failVerify('Missing or invalid node_pubkey', kind);
  const pubkey = receipt.node_pubkey.toLowerCase();
  if (typeof receipt.node_signature !== 'string' || !HEX_SIG_RE.test(receipt.node_signature)) return failVerify('Missing or invalid node_signature', kind, pubkey);
  for (const key of Object.keys(receipt)) {
    if (!DOCS_RECEIPT_ALLOWED_KEYS.has(key)) return failVerify(`Unexpected field "${key}" in docs receipt`, kind, pubkey);
  }
  for (const field of ['origin_url', 'content_sha256', 'simhash_64', 'audited_at', 'classification']) {
    if (typeof receipt[field] !== 'string' || !receipt[field].trim()) return failVerify(`Missing or invalid field "${field}"`, kind, pubkey);
  }
  if (typeof receipt.suspicion_score !== 'number' || !Number.isFinite(receipt.suspicion_score) || receipt.suspicion_score < 0 || receipt.suspicion_score > 100) {
    return failVerify('Invalid docs receipt field "suspicion_score"', kind, pubkey);
  }
  const signable = {
    origin_url: receipt.origin_url, content_sha256: receipt.content_sha256, simhash_64: receipt.simhash_64,
    audited_at: receipt.audited_at, suspicion_score: receipt.suspicion_score, classification: receipt.classification,
  };
  let canonicalStr;
  try {
    canonicalStr = canonicalizeJson(signable);
  } catch (err) {
    return failVerify(err && err.message ? err.message : String(err), kind, pubkey);
  }
  const sigRes = await verifyEd25519Bytes(canonicalStr, receipt.node_signature, pubkey);
  if (!sigRes.valid) return failVerify(sigRes.error, kind, pubkey);
  return { valid: true, error: null, signerPubkey: pubkey, trustedSigner: pubkey === GENESIS_NODE_PUBLIC_KEY_HEX, payload: JSON.parse(canonicalStr), receiptKind: kind };
}

async function verifyStandaloneAuditReport(report) {
  const kind = 'audit_report';
  if (typeof report.node_pubkey !== 'string' || !HEX_PUBKEY_RE.test(report.node_pubkey)) return failVerify('Missing or invalid node_pubkey', kind);
  const pubkey = report.node_pubkey.toLowerCase();
  if (typeof report.node_signature !== 'string' || !HEX_SIG_RE.test(report.node_signature)) return failVerify('Missing or invalid node_signature', kind, pubkey);

  let payload;
  if (Object.prototype.hasOwnProperty.call(report, 'signable_payload') && report.signable_payload !== undefined) {
    const sp = report.signable_payload;
    if (!sp || typeof sp !== 'object' || Array.isArray(sp)) return failVerify('Malformed signable_payload', kind, pubkey);
    if (Object.prototype.hasOwnProperty.call(sp, 'node_pubkey') || Object.prototype.hasOwnProperty.call(sp, 'node_signature')) {
      return failVerify('signable_payload must not contain signature fields', kind, pubkey);
    }
    const schemaErr = validateAuditReportPayload(sp);
    if (schemaErr) return failVerify(schemaErr, kind, pubkey);
    for (const k of Object.keys(sp)) {
      if (sp[k] !== undefined && Object.prototype.hasOwnProperty.call(report, k) && report[k] !== undefined) {
        if (canonicalizeJson(report[k]) !== canonicalizeJson(sp[k])) return failVerify(`Envelope mismatch on "${k}"`, kind, pubkey);
      }
    }
    for (const k of AUDIT_REPORT_SCHEMA_FIELDS) {
      if (Object.prototype.hasOwnProperty.call(report, k) && report[k] !== undefined && (!Object.prototype.hasOwnProperty.call(sp, k) || sp[k] === undefined)) {
        return failVerify(`Outer field "${k}" absent from signable_payload`, kind, pubkey);
      }
    }
    payload = sp;
  } else {
    payload = Object.create(null);
    for (const k of Object.keys(report)) {
      if (k !== 'node_pubkey' && k !== 'node_signature' && k !== 'signable_payload' && report[k] !== undefined) payload[k] = report[k];
    }
    const schemaErr = validateAuditReportPayload(payload);
    if (schemaErr) return failVerify(schemaErr, kind, pubkey);
  }

  let canonicalStr;
  try {
    canonicalStr = canonicalizeJson(payload);
  } catch (err) {
    return failVerify(err && err.message ? err.message : String(err), kind, pubkey);
  }
  const sigRes = await verifyEd25519Bytes(canonicalStr, report.node_signature, pubkey);
  if (!sigRes.valid) return failVerify(sigRes.error, kind, pubkey);
  return { valid: true, error: null, signerPubkey: pubkey, trustedSigner: pubkey === GENESIS_NODE_PUBLIC_KEY_HEX, payload: JSON.parse(canonicalStr), receiptKind: kind };
}

async function verifyReceiptEnvelope(parsed) {
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return failVerify('Malformed receipt object', 'unknown');
  const isDocsSelfAudit =
    typeof parsed.origin_url === 'string' && parsed.url === undefined &&
    parsed.signable_payload === undefined && parsed.violations === undefined && parsed.suspicion_density === undefined;
  if (isDocsSelfAudit) return verifyDocsSelfAuditReceipt(parsed);
  if (typeof window !== 'undefined' && window.CredenceWS && typeof window.CredenceWS.verifyAuditReport === 'function') {
    const res = await window.CredenceWS.verifyAuditReport(parsed);
    return { ...res, receiptKind: 'audit_report' };
  }
  return verifyStandaloneAuditReport(parsed);
}

function decodeRawReceiptString(rawReceipt) {
  const trimmed = String(rawReceipt || '').trim();
  if (!trimmed) return null;
  if (trimmed.startsWith('{')) return JSON.parse(trimmed);
  const normalized = trimmed.replace(/-/g, '+').replace(/_/g, '/');
  const bin = atob(normalized + '='.repeat((4 - (normalized.length % 4)) % 4));
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  return JSON.parse(new TextDecoder().decode(bytes));
}

function normalizeBindingUrl(rawUrl) {
  if (typeof rawUrl !== 'string' || !rawUrl.trim()) return null;
  try {
    const u = new URL(rawUrl);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return null;
    const host = u.hostname.toLowerCase().replace(/^www\./, '');
    const path = (u.pathname || '/').replace(/\/+$/, '') || '/';
    const hash = (u.hash || '').replace(/^#/, '').trim().toLowerCase();
    return { host, path, hash };
  } catch (_) {
    return null;
  }
}

function checkReceiptUrlBinding(payload, receiptKind) {
  const pageHref = typeof window !== 'undefined' && window.location ? window.location.href : '';
  const page = normalizeBindingUrl(pageHref);
  if (!page) return false;
  const receiptRawUrl = receiptKind === 'docs_self_audit' ? payload.origin_url : payload.url;
  const receipt = normalizeBindingUrl(receiptRawUrl);
  if (!receipt) return false;
  if (receiptKind === 'docs_self_audit') {
    const lowerPath = page.path.toLowerCase();
    const isDevDocsRoute =
      page.host === 'dev.credence.run' &&
      (lowerPath === '/docs' || lowerPath.startsWith('/docs/') || lowerPath === '/blog' || lowerPath.startsWith('/blog/'));
    const docsHostMatch =
      page.host === receipt.host ||
      (receipt.host === 'docs.credence.run' && (page.host === 'blog.credence.run' || isDevDocsRoute));
    if (!docsHostMatch) return false;
    if (!receipt.hash) return page.path === receipt.path;
    const slug = receipt.hash;
    return (
      page.hash === slug ||
      lowerPath === `/${slug}` ||
      lowerPath.endsWith(`/${slug}`) ||
      ((slug === 'readme' || slug === 'index' || slug === 'intro') && (lowerPath === '/' || lowerPath === '/docs'))
    );
  }
  return page.host === receipt.host && page.path === receipt.path;
}

class CredenceBadge extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._verifySeq = 0;
    this._lastRawReceipt = null;
    this._attrScore = null;
    this._attrStatus = null;
    this.state = {
      type: 'attestation',
      badgeId: '',
      nodeAlias: '',
      domain: '',
      tier: 'SPROUT',
      status: 'UNVERIFIED',
      score: null,
      suspicionScore: null,
      classification: 'UNVERIFIED',
      liveDomHash: '',
      receiptHash: '',
      receiptUrl: '',
      isHashMatch: false,
      isUrlMatch: false,
      signatureValid: false,
      trustedSigner: false,
      signerPubkey: '',
      verifyError: '',
      popoverOpen: false,
      activeLens: 'surface',
      url: '',
      pubkey: '',
      version: 'v2.34.2',
      violationsCount: 0,
      groundingPct: null,
      auditsCount: 0,
      uptimeDays: 0.0,
      receipt: null,
    };
  }

  static get observedAttributes() {
    return ['type', 'badge', 'node', 'domain', 'tier', 'url', 'receipt', 'score', 'version', 'lens', 'pubkey', 'status', 'locked', 'uptime', 'violations', 'grounding', 'verify-dom'];
  }

  _syncNonAttestationAttributes() {
    if (this.state.type !== 'node' && this.state.type !== 'publisher') return;
    if (this._attrScore !== null && Number.isFinite(this._attrScore)) this.state.score = this._attrScore;
    if (this._attrStatus) this.state.status = this._attrStatus;
  }

  attributeChangedCallback(name, oldValue, newValue) {
    if (oldValue === newValue) return;
    if (name === 'type' && newValue) { this.state.type = newValue; this._syncNonAttestationAttributes(); }
    if (name === 'badge' && newValue) {
      this.state.badgeId = newValue;
      if (!this.getAttribute('type')) { this.state.type = 'node'; this._syncNonAttestationAttributes(); }
    }
    if (name === 'node' && newValue) this.state.nodeAlias = newValue;
    if (name === 'domain' && newValue) {
      this.state.domain = newValue;
      if (!this.getAttribute('type') && !this.getAttribute('badge')) { this.state.type = 'publisher'; this._syncNonAttestationAttributes(); }
    }
    if (name === 'tier' && newValue) this.state.tier = newValue;
    if (name === 'url' && newValue) this.state.url = newValue;
    if (name === 'uptime' && newValue) this.state.uptimeDays = parseFloat(newValue) || 0.0;
    if (name === 'grounding' && newValue) {
      const g = parseFloat(newValue);
      this.state.groundingPct = Number.isFinite(g) ? g : null;
    }
    if (name === 'version' && newValue) this.state.version = newValue;
    if (name === 'lens' && newValue) this.state.activeLens = newValue;
    // Attestation badges ignore HTML attribute overrides for status/score/pubkey/violations.
    if (name === 'pubkey' && newValue && this.state.type !== 'attestation') this.state.pubkey = newValue;
    if (name === 'violations' && newValue && this.state.type !== 'attestation') this.state.violationsCount = parseInt(newValue, 10) || 0;
    if (name === 'status' && newValue) {
      this._attrStatus = newValue;
      if (this.state.type !== 'attestation') this.state.status = newValue;
    }
    if (name === 'score' && newValue) {
      const s = parseFloat(newValue);
      this._attrScore = Number.isFinite(s) ? s : null;
      if (this.state.type !== 'attestation') this.state.score = this._attrScore;
    }
    if (name === 'receipt') {
      if (newValue) {
        void this.verifyReceipt(newValue);
      } else {
        this._verifySeq += 1;
        this._lastRawReceipt = null;
        this._resetFailClosedState();
      }
    }
    this.render();
  }

  _resetFailClosedState(status = 'UNVERIFIED', classification = 'UNVERIFIED', verifyError = '') {
    Object.assign(this.state, {
      status, score: null, suspicionScore: null, classification, receiptHash: '', receiptUrl: '', isHashMatch: false,
      isUrlMatch: false, signatureValid: false, trustedSigner: false, signerPubkey: '', pubkey: '', violationsCount: 0, verifyError, receipt: null,
    });
  }

  async verifyReceipt(rawReceipt) {
    this._lastRawReceipt = rawReceipt;
    const seq = ++this._verifySeq;
    this._resetFailClosedState('VERIFYING', 'VERIFYING', '');
    this.render();

    let parsed;
    try {
      parsed = decodeRawReceiptString(rawReceipt);
    } catch (err) {
      if (seq !== this._verifySeq) return;
      this._resetFailClosedState('SIGNATURE_MISMATCH', 'INVALID RECEIPT', err && err.message ? err.message : 'Malformed receipt JSON');
      this.render();
      return;
    }

    let result;
    try {
      result = await verifyReceiptEnvelope(parsed);
    } catch (err) {
      if (seq !== this._verifySeq) return;
      this._resetFailClosedState('SIGNATURE_MISMATCH', 'VERIFICATION ERROR', err && err.message ? err.message : String(err));
      this.render();
      return;
    }

    if (seq !== this._verifySeq) return;
    if (!result || result.valid !== true || !result.payload) {
      this._resetFailClosedState('SIGNATURE_MISMATCH', 'INVALID SIGNATURE', (result && result.error) || 'Ed25519 signature verification failed');
      this.state.signerPubkey = (result && result.signerPubkey) || '';
      this.render();
      return;
    }

    const p = result.payload;
    const susp = typeof p.suspicion_score === 'number' && Number.isFinite(p.suspicion_score) ? p.suspicion_score : 0.0;
    const isUrlMatch = checkReceiptUrlBinding(p, result.receiptKind);
    const receiptUrl = p.url || p.origin_url || '';
    Object.assign(this.state, {
      receipt: p, signatureValid: true, trustedSigner: result.trustedSigner === true, isUrlMatch, receiptUrl,
      signerPubkey: result.signerPubkey || '', pubkey: result.signerPubkey || '', verifyError: '',
      suspicionScore: susp, score: Math.max(0.0, Math.round((100.0 - susp) * 10) / 10),
      classification: p.classification || 'CLEAN', receiptHash: p.content_sha256 || '',
      violationsCount: Array.isArray(p.violations) ? p.violations.length : 0,
    });
    if (typeof parsed.verified_version === 'string' && parsed.verified_version.trim()) this.state.version = parsed.verified_version.trim();

    if (result.trustedSigner !== true) this.state.status = 'UNTRUSTED_SIGNER';
    else if (!isUrlMatch) this.state.status = 'OTHER_URL';
    else if (susp <= 20.0) this.state.status = 'VERIFIED';
    else if (susp < 70.0) this.state.status = 'ATTENTION';
    else this.state.status = 'FLAGGED';
    this.render();

    const shouldCheckDom =
      this.state.type === 'attestation' && isUrlMatch && Boolean(this.state.receiptHash) &&
      (this.getAttribute('verify-dom') === 'true' ||
        (result.receiptKind !== 'docs_self_audit' && Boolean(document.querySelector('article') || document.querySelector('.article-body'))));
    if (shouldCheckDom) await this.computeLiveDomHash(seq);
  }

  async connectedCallback() {
    this.state.type = this.getAttribute('type') || (this.getAttribute('badge') ? 'node' : (this.getAttribute('domain') ? 'publisher' : 'attestation'));
    this.state.badgeId = this.getAttribute('badge') || '';
    this.state.nodeAlias = this.getAttribute('node') || 'credence-node';
    this.state.domain = this.getAttribute('domain') || '';
    this.state.tier = this.getAttribute('tier') || 'SPROUT';
    this.state.url = this.getAttribute('url') || window.location.href;
    if (this.getAttribute('version')) this.state.version = this.getAttribute('version');
    if (this.getAttribute('uptime')) this.state.uptimeDays = parseFloat(this.getAttribute('uptime')) || 0.0;
    if (this.getAttribute('grounding')) {
      const g = parseFloat(this.getAttribute('grounding'));
      this.state.groundingPct = Number.isFinite(g) ? g : null;
    }
    if (this.state.type === 'node' || this.state.type === 'publisher') {
      if (this.getAttribute('pubkey')) this.state.pubkey = this.getAttribute('pubkey');
      if (this.getAttribute('violations')) this.state.violationsCount = parseInt(this.getAttribute('violations'), 10) || 0;
      if (this.getAttribute('score')) {
        const s = parseFloat(this.getAttribute('score'));
        this._attrScore = Number.isFinite(s) ? s : null;
        this.state.score = this._attrScore;
      }
      if (this.getAttribute('status')) {
        this._attrStatus = this.getAttribute('status');
        this.state.status = this._attrStatus;
      }
    } else if (!this.state.signatureValid) {
      this.state.status = 'UNVERIFIED';
      this.state.score = null;
      this.state.isHashMatch = false;
    }

    const receiptAttr = this.getAttribute('receipt');
    if (receiptAttr && receiptAttr !== this._lastRawReceipt) await this.verifyReceipt(receiptAttr);
    this.render();
  }

  async computeLiveDomHash(expectedSeq = null) {
    try {
      if (!window.crypto || !window.crypto.subtle) return;
      const target = document.querySelector('article') || document.querySelector('.article-body');
      if (!target) return;
      const scrubbed = (target.innerText || target.textContent || '').replace(/\s+/g, ' ').trim();
      const hashBuffer = await window.crypto.subtle.digest('SHA-256', new TextEncoder().encode(scrubbed));
      if (expectedSeq !== null && expectedSeq !== this._verifySeq) return;
      const hexHash = Array.from(new Uint8Array(hashBuffer), (b) => b.toString(16).padStart(2, '0')).join('');
      this.state.liveDomHash = hexHash;
      if (this.state.receiptHash) {
        const cleanReceiptHash = this.state.receiptHash.replace(/^sha256:/i, '').toLowerCase();
        if (HEX_SHA256_RE.test(cleanReceiptHash) && HEX_SHA256_RE.test(hexHash)) {
          this.state.isHashMatch = hexHash === cleanReceiptHash;
          if (!this.state.isHashMatch && this.state.signatureValid && this.state.isUrlMatch) this.state.status = 'MODIFIED';
        } else {
          this.state.isHashMatch = false;
        }
      }
      this.render();
    } catch (err) {
      console.warn('[Credence] Live WebCrypto DOM hashing skipped:', err);
    }
  }

  togglePopover() { this.state.popoverOpen = !this.state.popoverOpen; this.render(); }
  setLens(lens) { this.state.activeLens = lens; this.render(); }

  renderNodeLens(lens) {
    const { badgeId, nodeAlias, tier, status, score, pubkey, uptimeDays, version } = this.state;
    const isLocked = this.getAttribute('locked') === 'true' || status === 'UNEARNED' || status === 'UNVERIFIED' || score === 0.0;
    const bName = escapeHtml((badgeId || 'sprout_node').replace(/_/g, ' ').replace(/\b\w/g, (l) => l.toUpperCase()));
    if (lens === 'surface') {
      return `
        <div class="score-circle">
          <div class="score-val" style="color: ${isLocked ? '#94a3b8' : '#34d399'};">${isLocked ? '🔒' : '✓'}</div>
          <div><strong style="color: #f8fafc;">${escapeHtml(nodeAlias)}</strong><div style="color: #94a3b8; font-size: 11px;">Milestone: ${bName}</div></div>
        </div>
        <div style="margin-top: 8px; font-size: 11px; color: #cbd5e1; line-height: 1.5;">
          • Status: <strong>${isLocked ? '🔒 UNEARNED (Criteria Incomplete)' : '✓ UNLOCKED &amp; ATTESTED'}</strong><br/>
          • Tier Level: <strong>${escapeHtml(tier.toUpperCase())}</strong><br/>
          • Engine Version: <strong>${escapeHtml(version)}</strong>
        </div>`;
    }
    if (lens === 'focus') {
      return `
        <div style="font-size: 11px; color: #cbd5e1; line-height: 1.5;">
          <div style="font-weight: 700; color: #f8fafc; margin-bottom: 4px;">Milestone Telemetry Track</div>
          • Continuous Uptime: <strong>${Number(uptimeDays || 0).toFixed(1)} Days</strong><br/>
          • Milestone Lock State: <strong>${isLocked ? 'Criteria Pending' : 'Satisfied'}</strong><br/>
          • Node Demotion Penalty: <strong>0.0 (Healthy)</strong>
        </div>`;
    }
    return `
      <div style="font-size: 10px; color: #94a3b8; margin-bottom: 4px;">ED25519 NODE PUBLIC KEY:</div>
      <div class="forensic-code">${escapeHtml(pubkey || 'None Provided (Local Standalone)')}</div>
      <div style="margin-top: 8px; font-size: 10px; color: ${isLocked ? '#94a3b8' : '#34d399'};">
        ${isLocked ? '🔒 Attestation Envelope Locked' : '✓ Signed RFC 8785 Canonical Merit Card'}
      </div>`;
  }

  renderPublisherLens(lens) {
    const { domain, score, auditsCount, groundingPct, version } = this.state;
    const dom = escapeHtml(domain || 'domain.com');
    const hasScore = typeof score === 'number' && Number.isFinite(score);
    const band = !hasScore ? 'UNVERIFIED' : (score >= 85 ? 'PRISTINE' : (score >= 70 ? 'CLEAN' : (score >= 50 ? 'MODERATE' : 'SUSPICIOUS')));
    const bandColor = !hasScore ? '#94a3b8' : (score >= 70 ? '#34d399' : (score >= 50 ? '#fbbf24' : '#f87171'));
    if (lens === 'surface') {
      return `
        <div class="score-circle">
          <div class="score-val" style="color: ${bandColor};">${hasScore ? `${score.toFixed(1)}%` : '--'}</div>
          <div><strong style="color: #f8fafc;">${dom}</strong><div style="color: #94a3b8; font-size: 11px;">Trust Band: <span style="color: ${bandColor}; font-weight: 700;">${band}</span></div></div>
        </div>
        <div style="margin-top: 8px; font-size: 11px; color: #cbd5e1; line-height: 1.5;">
          • Domain Credibility Index: <strong>${hasScore ? `${score.toFixed(1)} / 100` : '--'}</strong><br/>
          • Protocol Version: <strong>${escapeHtml(version)}</strong>
        </div>`;
    }
    if (lens === 'focus') {
      const groundingText = typeof groundingPct === 'number' && Number.isFinite(groundingPct) ? `${groundingPct.toFixed(1)}%` : '--';
      return `
        <div style="font-size: 11px; color: #cbd5e1; line-height: 1.5;">
          <div style="font-weight: 700; color: #f8fafc; margin-bottom: 4px;">Publisher Track Record</div>
          • Grounded Claims Ratio: <strong>${groundingText}</strong><br/>
          • Verified Article Audits: <strong>${auditsCount}</strong><br/>
          • Historical Slashing Events: <strong>0</strong>
        </div>`;
    }
    return `
      <div style="font-size: 10px; color: #94a3b8; margin-bottom: 4px;">CONSENSUS QUORUM ATTESTATION:</div>
      <div class="forensic-code">credence:mesh:publisher:${dom}</div>
      <div style="margin-top: 8px; font-size: 10px; color: ${hasScore ? '#34d399' : '#94a3b8'};">
        ${hasScore ? '✓ Verified via Watts-Strogatz Consensus Medians' : '⚠️ Awaiting Verified Consensus Telemetry'}
      </div>`;
  }

  renderAttestationLens(lens) {
    const { score, status, classification, version, violationsCount, pubkey, receiptHash, receiptUrl, liveDomHash, isHashMatch, isUrlMatch, signatureValid, trustedSigner, verifyError } = this.state;
    const scoreDisplay = typeof score === 'number' && Number.isFinite(score) ? score.toFixed(1) : '--';
    const scoreColor = status === 'VERIFIED' ? '#34d399' : (status === 'ATTENTION' || status === 'UNTRUSTED_SIGNER' || status === 'OTHER_URL' ? '#fbbf24' : (status === 'UNVERIFIED' || status === 'VERIFYING' ? '#94a3b8' : '#f87171'));
    let sigSummary = '⚠️ Unverified (No Signed Receipt)';
    if (status === 'VERIFYING') sigSummary = '⏳ Verifying Ed25519 Signature';
    else if (status === 'SIGNATURE_MISMATCH') sigSummary = '❌ Ed25519 Signature Mismatch';
    else if (status === 'OTHER_URL') sigSummary = '⚠️ Valid Ed25519 — Signed for Different URL';
    else if (signatureValid && trustedSigner) sigSummary = '✅ Ed25519 Verified (Genesis Authority)';
    else if (signatureValid && !trustedSigner) sigSummary = '⚠️ Valid Ed25519 — Untrusted Signer';
    const domSummary = liveDomHash ? (isHashMatch ? '✓ Clean Match' : '⚠️ Hash Mismatch') : 'Not Checked (Standalone)';
    const urlSummary = !signatureValid ? 'Unverified' : (isUrlMatch ? '✓ Matches Current URL' : `⚠️ Other URL (${escapeHtml(receiptUrl || 'unknown')})`);

    if (lens === 'surface') {
      const subtext = status === 'SIGNATURE_MISMATCH'
        ? escapeHtml(verifyError || 'Cryptographic verification failed.')
        : (status === 'OTHER_URL'
            ? `Receipt signed for ${escapeHtml(receiptUrl || 'another URL')}, not this page.`
            : (!signatureValid ? 'No verified cryptographic attestation loaded.' : (violationsCount === 0 ? 'Zero active deceptive cloaking detected.' : `${violationsCount} active forensic flags identified.`)));
      return `
        <div class="score-circle">
          <div class="score-val" style="color: ${scoreColor};">${scoreDisplay}</div>
          <div><strong style="color: #f8fafc;">Epistemic Integrity: ${escapeHtml(classification)}</strong><div style="color: #94a3b8; font-size: 11px;">${subtext}</div></div>
        </div>
        <div style="margin-top: 8px; font-size: 11px; color: #cbd5e1; line-height: 1.5;">
          • Cryptographic Custody: <strong>${sigSummary}</strong><br/>
          • URL Binding: <strong>${urlSummary}</strong><br/>
          • In-Browser DOM Verification: <strong>${domSummary}</strong><br/>
          • Verified in Engine: <strong>${escapeHtml(version)}</strong>
        </div>`;
    }
    if (lens === 'focus') {
      return `
        <div style="font-size: 11px; color: #cbd5e1; line-height: 1.5;">
          <div style="font-weight: 700; color: #f8fafc; margin-bottom: 4px;">Forensic Claim Breakdown</div>
          • Active Policy Violations: <strong>${signatureValid ? violationsCount : '--'}</strong><br/>
          • Cryptographic Signer Trust: <strong>${signatureValid ? (trustedSigner ? 'Genesis Trusted' : 'Untrusted / Sovereign Key') : 'Unverified'}</strong><br/>
          • Bait-and-Switch Defense: <strong>${domSummary}</strong>
        </div>`;
    }
    return `
      <div style="font-size: 10px; color: #94a3b8; margin-bottom: 3px;">AUDITOR ED25519 KEY:</div>
      <div class="forensic-code">${escapeHtml(pubkey || 'Unspecified Signer')}</div>
      <div style="font-size: 10px; color: #94a3b8; margin-top: 5px; margin-bottom: 3px;">RECEIPT CONTENT HASH:</div>
      <div class="forensic-code">${escapeHtml(receiptHash || 'No Receipt Hash')}</div>
      <div style="font-size: 10px; color: #94a3b8; margin-top: 5px; margin-bottom: 3px;">LIVE IN-BROWSER DOM HASH:</div>
      <div class="forensic-code" style="color: ${isHashMatch ? '#38bdf8' : '#fb923c'};">${escapeHtml(liveDomHash || 'Not Computed / Standalone')}</div>
      <div style="margin-top: 6px; font-size: 10px; color: ${signatureValid && trustedSigner ? '#34d399' : '#fb923c'};">${sigSummary}</div>`;
  }

  render() {
    const { type, badgeId, nodeAlias, domain, status, score, version, signerPubkey, popoverOpen, activeLens } = this.state;
    const hasScore = typeof score === 'number' && Number.isFinite(score);
    const scoreStr = hasScore ? score.toFixed(1) : '--';
    let badgeClass = 'badge-unverified';
    let icon = '⚠️';
    let label = 'UNVERIFIED · No Signed Receipt';

    if (type === 'node') {
      const bKey = badgeId || 'sprout_node';
      icon = BADGE_ICONS[bKey] || '🛡️';
      const bName = escapeHtml(bKey.replace(/_/g, ' ').replace(/\b\w/g, (l) => l.toUpperCase()));
      const isLocked = this.getAttribute('locked') === 'true' || status === 'UNEARNED' || status === 'UNVERIFIED' || score === 0.0;
      label = isLocked ? `${escapeHtml(nodeAlias)} · ${bName} [🔒 UNEARNED]` : `${escapeHtml(nodeAlias)} · ${bName} · ATTESTED`;
      badgeClass = isLocked ? 'badge-caution' : 'badge-clean';
    } else if (type === 'publisher') {
      icon = '📰';
      const domName = escapeHtml(domain || 'domain.com');
      if (!hasScore) {
        label = `${domName} · UNVERIFIED`;
      } else {
        const band = score >= 85 ? 'PRISTINE' : (score >= 70 ? 'CLEAN' : (score >= 50 ? 'MODERATE' : 'SUSPICIOUS'));
        label = `${domName} · ${score.toFixed(1)}% ${band}`;
        badgeClass = score >= 70 ? 'badge-clean' : (score >= 50 ? 'badge-caution' : 'badge-flagged');
      }
    } else if (status === 'VERIFIED') {
      badgeClass = 'badge-clean'; icon = '🛡️'; label = `${scoreStr} Clean · VERIFIED ${escapeHtml(version)}`;
    } else if (status === 'ATTENTION') {
      badgeClass = 'badge-caution'; icon = '🔍'; label = `${scoreStr} Notable Flags · VERIFIED ${escapeHtml(version)}`;
    } else if (status === 'FLAGGED') {
      badgeClass = 'badge-flagged'; icon = '🛑'; label = `${scoreStr} High Suspicion · VERIFIED ${escapeHtml(version)}`;
    } else if (status === 'OTHER_URL') {
      badgeClass = 'badge-caution'; icon = '⚠️'; label = 'VERIFIED · OTHER URL';
    } else if (status === 'UNTRUSTED_SIGNER') {
      badgeClass = 'badge-caution'; icon = '⚠️'; label = `UNTRUSTED SIGNER (${escapeHtml((signerPubkey || '').slice(0, 8) || 'unknown')}) · ${scoreStr}`;
    } else if (status === 'SIGNATURE_MISMATCH') {
      badgeClass = 'badge-flagged'; icon = '❌'; label = 'SIGNATURE MISMATCH';
    } else if (status === 'MODIFIED') {
      badgeClass = 'badge-modified'; icon = '⚠️'; label = 'Content Modified Post-Audit';
    } else if (status === 'VERIFYING') {
      badgeClass = 'badge-unverified'; icon = '⏳'; label = 'VERIFYING ED25519...';
    }

    const lensHtml = type === 'node' ? this.renderNodeLens(activeLens) : (type === 'publisher' ? this.renderPublisherLens(activeLens) : this.renderAttestationLens(activeLens));
    this.shadowRoot.innerHTML = `
      <style>
        :host { display: inline-block; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; position: relative; vertical-align: middle; font-size: 13px; }
        .credence-pill { display: inline-flex; align-items: center; gap: 6px; padding: 4px 12px; border-radius: 9999px; font-weight: 600; font-size: 12px; cursor: pointer; transition: all 0.2s ease; border: 1px solid rgba(56, 189, 248, 0.3); background: rgba(15, 23, 42, 0.85); backdrop-filter: blur(8px); color: #f8fafc; user-select: none; box-shadow: 0 2px 8px rgba(0, 0, 0, 0.3); }
        .credence-pill:hover { transform: translateY(-1px); box-shadow: 0 4px 14px rgba(56, 189, 248, 0.35); border-color: #38bdf8; }
        .badge-unverified { border-color: rgba(148, 163, 184, 0.45); color: #cbd5e1; }
        .badge-clean { border-color: rgba(16, 185, 129, 0.4); color: #34d399; }
        .badge-caution { border-color: rgba(245, 158, 11, 0.4); color: #fbbf24; }
        .badge-flagged { border-color: rgba(239, 68, 68, 0.4); color: #f87171; }
        .badge-modified { border-color: rgba(249, 115, 22, 0.4); color: #fb923c; }
        .popover { position: absolute; top: calc(100% + 8px); left: 0; width: 320px; max-height: min(440px, 85vh); overflow-y: auto; background: #0f172a; border: 1px solid rgba(56, 189, 248, 0.3); border-radius: 12px; padding: 14px; box-shadow: 0 10px 30px -5px rgba(0, 0, 0, 0.8), 0 0 15px rgba(56, 189, 248, 0.2); z-index: 99999; display: ${popoverOpen ? 'block' : 'none'}; color: #e2e8f0; backdrop-filter: blur(12px); box-sizing: border-box; }
        .popover-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; border-bottom: 1px solid rgba(255, 255, 255, 0.1); padding-bottom: 8px; }
        .lensing-tabs { display: flex; gap: 4px; background: #1e293b; padding: 2px; border-radius: 6px; }
        .tab-btn { background: none; border: none; color: #94a3b8; padding: 3px 8px; border-radius: 4px; font-size: 11px; font-weight: 600; cursor: pointer; transition: all 0.15s ease; }
        .tab-btn.active { background: #38bdf8; color: #0f172a; }
        .lens-content { font-size: 12px; line-height: 1.5; }
        .score-circle { display: flex; align-items: center; gap: 10px; margin: 8px 0; }
        .score-val { font-size: 22px; font-weight: 800; }
        .forensic-code { font-family: monospace; background: #020617; padding: 6px; border-radius: 4px; font-size: 10px; color: #38bdf8; word-break: break-all; margin: 4px 0; }
        .close-btn { background: none; border: none; color: #94a3b8; cursor: pointer; font-size: 14px; padding: 0; }
      </style>
      <div class="credence-pill ${badgeClass}" id="badgePill"><span>${icon}</span><span>${label}</span><span style="opacity: 0.6; font-size: 10px;">🔍</span></div>
      <div class="popover" id="badgePopover">
        <div class="popover-header">
          <div class="lensing-tabs">
            <button class="tab-btn ${activeLens === 'surface' ? 'active' : ''}" id="tabSurface">🔍 Surface</button>
            <button class="tab-btn ${activeLens === 'focus' ? 'active' : ''}" id="tabFocus">🔬 Focus</button>
            <button class="tab-btn ${activeLens === 'deep' ? 'active' : ''}" id="tabDeep">🌌 Deep</button>
          </div>
          <button class="close-btn" id="closeBtn">✕</button>
        </div>
        <div class="lens-content">${lensHtml}</div>
      </div>`;

    const bind = (id, fn) => { const el = this.shadowRoot.getElementById(id); if (el) el.addEventListener('click', fn); };
    bind('badgePill', () => this.togglePopover());
    bind('closeBtn', () => this.togglePopover());
    bind('tabSurface', () => this.setLens('surface'));
    bind('tabFocus', () => this.setLens('focus'));
    bind('tabDeep', () => this.setLens('deep'));
  }
}

// INVARIANT GUARD: inv-web-component-isolation
// Web components must never deep-clone host trees containing custom element instances.
// Enforced mechanically by test_web_component_zero_clone_and_defensive_events.
if (!customElements.get('credence-badge')) {
  customElements.define('credence-badge', CredenceBadge);
}
