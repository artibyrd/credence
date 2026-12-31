/**
 * Credence Report Viewer — Zero-Mock Corpus Loader & Lookup Utilities
 *
 * Loads real Ed25519-signed reports strictly from ./reports.json and live /api/reports.
 * Strictly zero-mock: never injects hardcoded registries or fabricated report shells.
 */

let dynamicCorpus = [];

export function getQueryParam(name) {
  const urlParams = new URLSearchParams(window.location.search);
  return urlParams.get(name);
}

export function getApiBaseUrl() {
  if (typeof window !== 'undefined' && window.CREDENCE_API_BASE) {
    return String(window.CREDENCE_API_BASE).replace(/\/$/, '');
  }
  if (typeof window !== 'undefined' && window.location.protocol === 'file:') {
    return 'http://localhost:8000';
  }
  return '';
}

export function showToast(msg) {
  const toast = document.getElementById('toast');
  if (!toast) return;
  toast.textContent = String(msg || '');
  toast.classList.add('show');
  setTimeout(() => toast.classList.remove('show'), 2500);
}

export function sanitizeRuleUri(uri) {
  if (typeof uri !== 'string') return 'N/A';
  const trimmed = uri.trim();
  if (!trimmed) return 'N/A';
  const lower = trimmed.toLowerCase();
  if (lower.startsWith('javascript:') || lower.startsWith('data:') || lower.startsWith('vbscript:')) {
    return '[blocked-uri]';
  }
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed) && !/^https?:\/\//i.test(trimmed)) {
    return '[blocked-uri]';
  }
  return trimmed;
}

export function getDynamicCorpus() {
  return dynamicCorpus;
}

export function setDynamicCorpus(list) {
  dynamicCorpus = Array.isArray(list) ? list : [];
}

export function prependToCorpus(report) {
  if (report && typeof report === 'object') {
    dynamicCorpus.unshift(report);
  }
}

function mergeCorpusList(corpusMap, list) {
  if (!Array.isArray(list)) return;
  list.forEach((c) => {
    if (c && (c.content_sha256 || c.url || c.id)) {
      const key = c.content_sha256 || c.url || c.id;
      const existing = corpusMap.get(key);
      const merged =
        c.signable_payload || (c.node_signature && c.node_pubkey)
          ? {
              ...c,
              title: c.title || (existing && existing.title) || '',
              article_text: c.article_text || (existing && existing.article_text) || '',
            }
          : { ...existing, ...c };
      corpusMap.set(key, merged);
    }
  });
}

function mergeIntoDynamicCorpus(list) {
  if (!Array.isArray(list) || list.length === 0) return dynamicCorpus;
  const corpusMap = new Map();
  mergeCorpusList(corpusMap, dynamicCorpus);
  mergeCorpusList(corpusMap, list);
  dynamicCorpus = Array.from(corpusMap.values());
  return dynamicCorpus;
}

export async function fetchStaticCorpus() {
  try {
    const resStatic = await fetch('./reports.json');
    if (resStatic.ok) {
      const dataStatic = await resStatic.json();
      const list = Array.isArray(dataStatic) ? dataStatic : dataStatic.reports || [];
      mergeIntoDynamicCorpus(list);
    }
  } catch (_) {}
  return dynamicCorpus;
}

export async function fetchLiveCorpus(timeoutMs = 2500) {
  const apiBase = getApiBaseUrl();
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const timerId =
    controller && Number.isFinite(timeoutMs) && timeoutMs > 0
      ? setTimeout(() => controller.abort(), timeoutMs)
      : null;

  try {
    const res = await fetch(
      `${apiBase}/api/reports?limit=50`,
      controller ? { signal: controller.signal } : undefined,
    );
    if (res.ok) {
      const data = await res.json();
      const liveList = Array.isArray(data) ? data : data.reports || [];
      mergeIntoDynamicCorpus(liveList);
    }
  } catch (_) {
    // Ignore timeouts (AbortError) or offline API errors; static corpus remains active.
  } finally {
    if (timerId !== null) clearTimeout(timerId);
  }

  return dynamicCorpus;
}

export async function fetchDynamicCorpus(timeoutMs = 2500) {
  await fetchStaticCorpus();
  await fetchLiveCorpus(timeoutMs);
  return dynamicCorpus;
}

export function findCorpusReport(hashOrUrl) {
  const hashStr = String(hashOrUrl || '').trim();
  if (!hashStr) return null;
  const cleanHash = hashStr.replace(/^sha256:/i, '').toLowerCase();
  const normTarget = hashStr.replace(/\/+$/, '');

  return (
    dynamicCorpus.find((c) => {
      if (!c) return false;
      const cSha = String(c.content_sha256 || c.sha || '')
        .replace(/^sha256:/i, '')
        .toLowerCase();
      if (cSha && (cSha === cleanHash || cSha === hashStr.toLowerCase())) return true;
      if (c.url && (c.url === hashStr || c.url.replace(/\/+$/, '') === normTarget)) return true;
      if (c.id && String(c.id).toLowerCase() === hashStr.toLowerCase()) return true;
      return false;
    }) || null
  );
}

export async function fetchReportByHashOrUrl(hashStr) {
  const raw = String(hashStr || '').trim();
  if (!raw) return null;

  const localMatch = findCorpusReport(raw);
  if (localMatch) return localMatch;

  const apiBase = getApiBaseUrl();
  const cleanHash = raw.replace(/^sha256:/i, '').toLowerCase();
  const candidates = cleanHash !== raw ? [raw, cleanHash] : [raw];

  for (const candidate of candidates) {
    try {
      const res = await fetch(`${apiBase}/api/reports/${encodeURIComponent(candidate)}`);
      if (res.ok) {
        const fullReport = await res.json();
        if (fullReport && (fullReport.content_sha256 || fullReport.url || fullReport.title)) {
          return fullReport;
        }
      }
    } catch (_) {}
  }

  return null;
}

export function resolveDisplayTitle(report) {
  const rawT = String((report && report.title) || '');
  if (
    rawT &&
    !rawT.startsWith('Mesh Submission:') &&
    !rawT.startsWith('http://') &&
    !rawT.startsWith('https://') &&
    rawT !== 'Epistemic Audit Report' &&
    rawT !== 'Audited Article'
  ) {
    return rawT;
  }
  if ((report && report.url) || rawT) {
    const target =
      rawT && rawT.startsWith('Mesh Submission:')
        ? rawT.replace(/^Mesh Submission:\s*/, '')
        : String((report && report.url) || '');
    const matchCorpus = dynamicCorpus.find(
      (c) =>
        c &&
        (c.url === target ||
          c.url === (report && report.url) ||
          (report && report.content_sha256 && c.content_sha256 === report.content_sha256)),
    );
    if (matchCorpus && matchCorpus.title && !matchCorpus.title.startsWith('Mesh Submission:')) {
      return matchCorpus.title;
    }
    try {
      const u = new URL(target.startsWith('http') ? target : `https://${target}`);
      const slug = u.pathname.replace(/^\/|\/$/g, '').split('/').pop();
      if (slug && slug.length > 2) {
        const cleanSlug = slug.replace(/\.[a-zA-Z0-9]+$/, '');
        return decodeURIComponent(cleanSlug)
          .replace(/[-_]/g, ' ')
          .replace(/\b\w/g, (l) => l.toUpperCase());
      }
    } catch (_) {}
  }
  return rawT && !rawT.startsWith('Mesh Submission:') ? rawT : 'Epistemic Audit Report';
}

export function decodeBase64UrlUtf8(raw) {
  const normalized = String(raw || '')
    .replace(/-/g, '+')
    .replace(/_/g, '/');
  const padLen = (4 - (normalized.length % 4)) % 4;
  const padded = normalized + '='.repeat(padLen);
  const bin = atob(padded);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) {
    bytes[i] = bin.charCodeAt(i);
  }
  return new TextDecoder().decode(bytes);
}
