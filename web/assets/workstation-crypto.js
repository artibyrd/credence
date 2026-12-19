/**
 * Credence Workstation WebCrypto Ed25519 Verification & RFC 8785 JCS Canonicalizer
 * Zero-npm native ES module. Works in browsers (window.crypto.subtle) and Node.js (globalThis.crypto.subtle).
 */

const HEX_PUBKEY_RE = /^[0-9a-fA-F]{64}$/;
const HEX_SIG_RE = /^[0-9a-fA-F]{128}$/;

// Canonical Network Root Authority Public Key (pinned in root.pub and keys.credence.foundation/root.pub).
export const NETWORK_ROOT_PUBLIC_KEY_HEX =
  '9580dc91601992b33e3fd76718fcf94a69c76bf233b634221a9ae2ee59974cd0';

// Genesis Node Identity Public Key (bootstrap seeder node identity; architecturally distinct from root authority).
export const GENESIS_NODE_PUBLIC_KEY_HEX =
  '9580dc91601992b33e3fd76718fcf94a69c76bf233b634221a9ae2ee59974cd0';

// Complete set of signable AuditReport fields enforced for envelope consistency.
const AUDIT_REPORT_SCHEMA_FIELDS = [
  'audited_at',
  'classification',
  'confidence_score',
  'content_sha256',
  'content_type',
  'evaluation_method',
  'evaluation_model',
  'is_satire',
  'is_taxonomy_stale',
  'quota_preserved',
  'satire_notes',
  'simhash_64',
  'sourcing_ratios',
  'suspicion_density',
  'suspicion_score',
  'taxonomies_used',
  'taxonomy_root_hash',
  'url',
  'violations',
];

function getSubtleCrypto() {
  if (typeof globalThis !== 'undefined' && globalThis.crypto && globalThis.crypto.subtle) {
    return globalThis.crypto.subtle;
  }
  if (typeof window !== 'undefined' && window.crypto && window.crypto.subtle) {
    return window.crypto.subtle;
  }
  return null;
}

function hexToBytes(hexStr) {
  const bytes = new Uint8Array(hexStr.length / 2);
  for (let i = 0; i < hexStr.length; i += 2) {
    bytes[i / 2] = parseInt(hexStr.slice(i, i + 2), 16);
  }
  return bytes;
}

function bytesToHex(uint8) {
  return Array.from(uint8, (b) => b.toString(16).padStart(2, '0')).join('');
}

function assertValidUnicodeScalarString(str) {
  for (let i = 0; i < str.length; i += 1) {
    const code = str.charCodeAt(i);
    if (code >= 0xd800 && code <= 0xdbff) {
      const next = i + 1 < str.length ? str.charCodeAt(i + 1) : 0;
      if (next < 0xdc00 || next > 0xdfff) {
        throw new TypeError('RFC 8785 JCS strings must not contain lone high surrogates');
      }
      i += 1;
    } else if (code >= 0xdc00 && code <= 0xdfff) {
      throw new TypeError('RFC 8785 JCS strings must not contain lone low surrogates');
    }
  }
}

function serializeRfc8785(value, seen) {
  if (value === null) {
    return 'null';
  }
  const valueType = typeof value;
  if (valueType === 'boolean') {
    return value ? 'true' : 'false';
  }
  if (valueType === 'number') {
    if (!Number.isFinite(value)) {
      throw new TypeError('RFC 8785 JCS does not permit NaN or Infinity values');
    }
    if (Object.is(value, -0) || value === 0) {
      return '0';
    }
    return JSON.stringify(value);
  }
  if (valueType === 'string') {
    assertValidUnicodeScalarString(value);
    return JSON.stringify(value);
  }
  if (valueType === 'object') {
    if (seen.has(value)) {
      throw new TypeError('Circular reference detected during RFC 8785 JCS canonicalization');
    }
    if (typeof value.toJSON === 'function') {
      seen.add(value);
      try {
        return serializeRfc8785(value.toJSON(), seen);
      } finally {
        seen.delete(value);
      }
    }
    if (Array.isArray(value)) {
      seen.add(value);
      try {
        const items = value.map((item) => serializeRfc8785(item, seen));
        return `[${items.join(',')}]`;
      } finally {
        seen.delete(value);
      }
    }
    seen.add(value);
    try {
      const keys = Object.keys(value).filter((k) => value[k] !== undefined);
      // RFC 8785 Section 3.2.3: sort object property keys by UTF-16 code units
      keys.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
      const members = keys.map((k) => `${serializeRfc8785(k, seen)}:${serializeRfc8785(value[k], seen)}`);
      return `{${members.join(',')}}`;
    } finally {
      seen.delete(value);
    }
  }
  throw new TypeError(`Unsupported value type for RFC 8785 JCS canonicalization: ${valueType}`);
}

/**
 * Deterministic RFC 8785 JCS canonical JSON serializer matching Python's `canonical_json_bytes` byte-for-byte.
 *
 * @param {unknown} obj
 * @returns {string}
 */
export function canonicalizeJson(obj) {
  return serializeRfc8785(obj, new Set());
}

/**
 * Validate required core AuditReport fields and types on a signable payload before Ed25519 verification.
 * Prevents partial-payload / unsigned-outer-field smuggling attacks.
 *
 * @param {object} payload
 * @returns {string | null} Error message, or null if valid.
 */
function validateAuditReportPayload(payload) {
  for (const field of ['url', 'content_sha256', 'audited_at', 'classification']) {
    if (typeof payload[field] !== 'string' || payload[field].trim().length === 0) {
      return `Invalid or missing required AuditReport field "${field}" (expected non-empty string)`;
    }
  }
  if (
    typeof payload.suspicion_score !== 'number' ||
    !Number.isFinite(payload.suspicion_score) ||
    payload.suspicion_score < 0 ||
    payload.suspicion_score > 100
  ) {
    return 'Invalid or missing required AuditReport field "suspicion_score" (expected finite number 0..100)';
  }
  if (
    typeof payload.suspicion_density !== 'number' ||
    !Number.isFinite(payload.suspicion_density) ||
    payload.suspicion_density < 0
  ) {
    return 'Invalid or missing required AuditReport field "suspicion_density" (expected finite number >= 0)';
  }
  if (!Array.isArray(payload.violations)) {
    return 'Invalid or missing required AuditReport field "violations" (expected array)';
  }
  for (let i = 0; i < payload.violations.length; i += 1) {
    const v = payload.violations[i];
    if (!v || typeof v !== 'object' || Array.isArray(v)) {
      return `Invalid AuditReport violation entry at index ${i} (expected object)`;
    }
  }
  if (
    Object.prototype.hasOwnProperty.call(payload, 'simhash_64') &&
    payload.simhash_64 !== undefined &&
    typeof payload.simhash_64 !== 'string'
  ) {
    return 'Invalid AuditReport field "simhash_64" (expected string)';
  }
  if (
    Object.prototype.hasOwnProperty.call(payload, 'confidence_score') &&
    payload.confidence_score !== undefined &&
    (typeof payload.confidence_score !== 'number' ||
      !Number.isFinite(payload.confidence_score) ||
      payload.confidence_score < 0 ||
      payload.confidence_score > 1)
  ) {
    return 'Invalid AuditReport field "confidence_score" (expected finite number 0..1)';
  }
  if (
    Object.prototype.hasOwnProperty.call(payload, 'is_satire') &&
    payload.is_satire !== undefined &&
    typeof payload.is_satire !== 'boolean'
  ) {
    return 'Invalid AuditReport field "is_satire" (expected boolean)';
  }
  return null;
}

function buildTrustedPubkeySet(options) {
  if (options && Object.prototype.hasOwnProperty.call(options, 'trustedPubkeys') && options.trustedPubkeys !== undefined) {
    const trusted = new Set();
    if (options.trustedPubkeys && typeof options.trustedPubkeys[Symbol.iterator] === 'function') {
      for (const key of options.trustedPubkeys) {
        if (typeof key === 'string' && HEX_PUBKEY_RE.test(key)) {
          trusted.add(key.toLowerCase());
        }
      }
    }
    return trusted;
  }
  return new Set([GENESIS_NODE_PUBLIC_KEY_HEX.toLowerCase()]);
}

function failResult(error, canonicalSha256 = null, signerPubkey = null) {
  return {
    valid: false,
    error,
    canonicalSha256,
    signerPubkey,
    trustedSigner: false,
    payload: null,
  };
}

// WEBCRYPTO ED25519 VERIFICATION UTILITY
// -----------------------------------------------------------------------------

export async function verifyEd25519Signature(canonicalJsonString, signatureHex, pubkeyHex) {
  try {
    const subtle = getSubtleCrypto();
    if (!subtle) {
      return { valid: false, error: 'WebCrypto unavailable' };
    }
    if (typeof canonicalJsonString !== 'string' || canonicalJsonString.length === 0) {
      return { valid: false, error: 'Invalid canonical JSON payload string' };
    }
    if (typeof pubkeyHex !== 'string' || !HEX_PUBKEY_RE.test(pubkeyHex)) {
      return { valid: false, error: 'Invalid Ed25519 public key (expected 64 hex chars)' };
    }
    if (typeof signatureHex !== 'string' || !HEX_SIG_RE.test(signatureHex)) {
      return { valid: false, error: 'Invalid Ed25519 signature (expected 128 hex chars)' };
    }

    const pubKeyBytes = hexToBytes(pubkeyHex);
    const sigBytes = hexToBytes(signatureHex);
    const msgBytes = new TextEncoder().encode(canonicalJsonString);

    const cryptoKey = await subtle.importKey(
      'raw',
      pubKeyBytes,
      { name: 'Ed25519' },
      false,
      ['verify'],
    );

    const isValid = await subtle.verify(
      { name: 'Ed25519' },
      cryptoKey,
      sigBytes,
      msgBytes,
    );

    return isValid === true
      ? { valid: true, error: null }
      : { valid: false, error: 'Ed25519 signature mismatch' };
  } catch (e) {
    return { valid: false, error: e && e.message ? e.message : String(e) };
  }
}

/**
 * Deep, fail-closed single-entrypoint cryptographic verifier for Credence audit reports.
 *
 * Accepts either:
 * 1. A catalog/wrapped report containing `signable_payload`, `node_pubkey`, and `node_signature`
 *    (validating core AuditReport schema fields and envelope consistency against outer fields), or
 * 2. A raw AuditReport JSON object (constructing the signable payload by excluding
 *    `node_pubkey` and `node_signature`).
 *
 * @param {object} report
 * @param {{ trustedPubkeys?: Iterable<string> }} [options]
 * @returns {Promise<{
 *   valid: boolean,
 *   error: string | null,
 *   canonicalSha256: string | null,
 *   signerPubkey: string | null,
 *   trustedSigner: boolean,
 *   payload: object | null,
 * }>}
 */
export async function verifyAuditReport(report, options = {}) {
  try {
    if (!report || typeof report !== 'object' || Array.isArray(report)) {
      return failResult('Invalid report object');
    }

    const pubkeyHex = report.node_pubkey;
    const signatureHex = report.node_signature;

    if (typeof pubkeyHex !== 'string' || !HEX_PUBKEY_RE.test(pubkeyHex)) {
      return failResult('Missing or invalid node_pubkey (expected 64 hex chars)');
    }
    const normalizedPubkey = pubkeyHex.toLowerCase();

    if (typeof signatureHex !== 'string' || !HEX_SIG_RE.test(signatureHex)) {
      return failResult('Missing or invalid node_signature (expected 128 hex chars)', null, normalizedPubkey);
    }

    let payload;
    const hasSignablePayload =
      Object.prototype.hasOwnProperty.call(report, 'signable_payload') &&
      report.signable_payload !== undefined;

    if (hasSignablePayload) {
      const sp = report.signable_payload;
      if (!sp || typeof sp !== 'object' || Array.isArray(sp)) {
        return failResult('Malformed signable_payload (expected plain object)', null, normalizedPubkey);
      }
      if (
        Object.prototype.hasOwnProperty.call(sp, 'node_pubkey') ||
        Object.prototype.hasOwnProperty.call(sp, 'node_signature')
      ) {
        return failResult(
          'Malformed signable_payload (must not contain signature fields)',
          null,
          normalizedPubkey,
        );
      }
      const spKeys = Object.keys(sp).filter((k) => sp[k] !== undefined);
      if (spKeys.length === 0) {
        return failResult('Empty signable_payload', null, normalizedPubkey);
      }

      const schemaError = validateAuditReportPayload(sp);
      if (schemaError) {
        return failResult(schemaError, null, normalizedPubkey);
      }

      // Guard against split-view & partial-payload smuggling:
      // 1) Any outer field overlapping signable_payload must match canonical bytes.
      for (const k of spKeys) {
        if (Object.prototype.hasOwnProperty.call(report, k) && report[k] !== undefined) {
          if (canonicalizeJson(report[k]) !== canonicalizeJson(sp[k])) {
            return failResult(
              `Envelope mismatch: outer field "${k}" differs from signable_payload`,
              null,
              normalizedPubkey,
            );
          }
        }
      }
      // 2) Any outer AuditReport schema field MUST be covered by signable_payload.
      for (const k of AUDIT_REPORT_SCHEMA_FIELDS) {
        if (Object.prototype.hasOwnProperty.call(report, k) && report[k] !== undefined) {
          if (!Object.prototype.hasOwnProperty.call(sp, k) || sp[k] === undefined) {
            return failResult(
              `Envelope mismatch: outer AuditReport field "${k}" is absent from signable_payload`,
              null,
              normalizedPubkey,
            );
          }
        }
      }
      payload = sp;
    } else {
      payload = Object.create(null);
      for (const k of Object.keys(report)) {
        if (k === 'node_pubkey' || k === 'node_signature' || k === 'signable_payload') {
          continue;
        }
        if (report[k] !== undefined) {
          payload[k] = report[k];
        }
      }
      if (Object.keys(payload).length === 0) {
        return failResult('Report contains no signable payload fields', null, normalizedPubkey);
      }
      const schemaError = validateAuditReportPayload(payload);
      if (schemaError) {
        return failResult(schemaError, null, normalizedPubkey);
      }
    }

    const subtle = getSubtleCrypto();
    if (!subtle) {
      return failResult('WebCrypto unavailable', null, normalizedPubkey);
    }

    const canonicalStr = canonicalizeJson(payload);
    const msgBytes = new TextEncoder().encode(canonicalStr);
    const digestBuffer = await subtle.digest('SHA-256', msgBytes);
    const canonicalSha256 = `sha256:${bytesToHex(new Uint8Array(digestBuffer))}`;

    const sigResult = await verifyEd25519Signature(canonicalStr, signatureHex, pubkeyHex);
    if (sigResult && sigResult.valid === true) {
      const trustedSet = buildTrustedPubkeySet(options);
      return {
        valid: true,
        error: null,
        canonicalSha256,
        signerPubkey: normalizedPubkey,
        trustedSigner: trustedSet.has(normalizedPubkey),
        payload: JSON.parse(canonicalStr),
      };
    }
    return failResult(
      (sigResult && sigResult.error) || 'Ed25519 signature mismatch',
      canonicalSha256,
      normalizedPubkey,
    );
  } catch (e) {
    return failResult(e && e.message ? e.message : String(e));
  }
}
