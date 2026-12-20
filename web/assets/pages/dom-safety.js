/**
 * Shared DOM & URL Safety Primitives for Credence Zero-Build Web Surfaces.
 *
 * Pure zero-npm ES module usable in both browsers and Node.js ESM tests.
 * Neutralizes client-side XSS sinks across credence.report, viewer, nexus,
 * and foundation by centralizing HTML escaping, strict URL protocol allowlists,
 * and safe DOM node construction.
 */

const ASCII_CONTROL_RE = /[\u0000-\u001f\u007f]/g;

/**
 * Escape HTML special characters for safe interpolation in text nodes and
 * quoted HTML attributes.
 *
 * @param {unknown} value
 * @returns {string}
 */
export function escapeHtml(value) {
  if (value === null || value === undefined) {
    return '';
  }
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * Semantic alias for escaping values placed inside quoted HTML attributes.
 *
 * @param {unknown} value
 * @returns {string}
 */
export function escapeAttr(value) {
  return escapeHtml(value);
}

/**
 * Percent-encode characters that could break out of single- or double-quoted
 * HTML href attributes while keeping valid RFC 3986 URLs intact.
 *
 * @param {string} urlStr
 * @returns {string}
 */
function encodeAttrUnsafeUrlChars(urlStr) {
  return urlStr
    .replace(/"/g, '%22')
    .replace(/'/g, '%27')
    .replace(/</g, '%3C')
    .replace(/>/g, '%3E');
}

/**
 * Validate that a raw URL uses an explicit http:// or https:// scheme.
 * Strips nothing silently from dangerous schemes: returns null for javascript:,
 * data:, vbscript:, file:, blob:, protocol-relative //, or malformed inputs.
 *
 * @param {unknown} rawUrl
 * @returns {string | null}
 */
export function safeHttpUrl(rawUrl) {
  if (typeof rawUrl !== 'string') {
    return null;
  }
  // Reject strings containing embedded control characters (e.g. java\tscript:)
  if (ASCII_CONTROL_RE.test(rawUrl)) {
    ASCII_CONTROL_RE.lastIndex = 0;
    return null;
  }
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return null;
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return encodeAttrUnsafeUrlChars(parsed.href);
    }
  } catch (_) {
    return null;
  }
  return null;
}

/**
 * Return a safe URL suitable for an `<a href="...">` attribute.
 *
 * By default only explicit `http://` and `https://` URLs are allowed; any
 * unsafe or unparseable input resolves to `fallback` (default `'#'`).
 * Set `{ allowRelative: true }` to additionally allow same-page `#fragment`
 * anchors, single-slash root-relative paths (`/viewer.html?...`), and
 * scheme-less relative paths (`viewer.html?q=...`, `history.html?url=...`).
 * Note: callers interpolating the result into an `innerHTML` attribute template
 * MUST wrap it with `escapeAttr(...)` to neutralize HTML entity decoding.
 *
 * @param {unknown} rawUrl
 * @param {{ allowRelative?: boolean, fallback?: string }} [options]
 * @returns {string}
 */
export function safeHref(rawUrl, options = {}) {
  const { allowRelative = false, fallback = '#' } = options;
  const httpUrl = safeHttpUrl(rawUrl);
  if (httpUrl) {
    return httpUrl;
  }

  if (allowRelative && typeof rawUrl === 'string') {
    if (ASCII_CONTROL_RE.test(rawUrl)) {
      ASCII_CONTROL_RE.lastIndex = 0;
      return fallback;
    }
    const trimmed = rawUrl.trim();
    if (!trimmed) {
      return fallback;
    }
    if (trimmed.startsWith('#')) {
      return encodeAttrUnsafeUrlChars(trimmed);
    }
    if (
      trimmed.startsWith('//') ||
      trimmed.startsWith('/\\') ||
      trimmed.startsWith('\\')
    ) {
      return fallback;
    }
    const firstDelimIdx = trimmed.search(/[/?#]/);
    const headSegment = firstDelimIdx === -1 ? trimmed : trimmed.slice(0, firstDelimIdx);
    if (headSegment.includes(':')) {
      return fallback;
    }
    try {
      const parsed = new URL(trimmed, 'https://credence.invalid/base/');
      if (parsed.origin === 'https://credence.invalid') {
        return encodeAttrUnsafeUrlChars(trimmed);
      }
    } catch (_) {
      return fallback;
    }
  }

  return fallback;
}

/**
 * Safe DOM element builder using `document.createElement` and `textContent`.
 * Blocks inline `on*` event handler attributes and sanitizes `href` values.
 *
 * @param {string} tag
 * @param {Record<string, unknown>} [attrs]
 * @param {unknown} [text]
 * @returns {HTMLElement}
 */
export function createEl(tag, attrs = {}, text = null) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) {
      continue;
    }
    const lowerKey = key.toLowerCase();
    if (lowerKey.startsWith('on')) {
      continue;
    }
    if (key === 'className') {
      node.className = String(value);
    } else if (lowerKey === 'href') {
      node.setAttribute('href', safeHref(String(value), { allowRelative: true }));
    } else if (value === true) {
      node.setAttribute(key, '');
    } else {
      node.setAttribute(key, String(value));
    }
  }
  if (text !== null && text !== undefined) {
    node.textContent = String(text);
  }
  return node;
}
