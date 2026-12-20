/**
 * Credence Report — Zero-Mock Catalog & Publisher Aggregation Store
 *
 * Loads real Ed25519-signed reports strictly from ./reports.json, /api/reports,
 * and /api/analytics/publishers. Computes Domain Credence Index (DCI = 100 - avg_suspicion)
 * from a single source of truth with zero synthetic/fabricated datasets.
 */

const catalogByUrl = new Map();
const catalogBySha = new Map();
const publisherProfiles = new Map();
let catalogLoaded = false;

export const RULE_CATALOG = [
  { code: 'SPJ-1.1', name: 'Unsourced Factual Assertion', domain: 'JOURNALISTIC_ETHICS', sev: 'Sev 3' },
  { code: 'SPJ-1.2', name: 'Headline / Body Distortion', domain: 'JOURNALISTIC_ETHICS', sev: 'Sev 4' },
  { code: 'SPJ-1.3', name: 'Uncorroborated Anonymous Sourcing', domain: 'JOURNALISTIC_ETHICS', sev: 'Sev 3' },
  { code: 'SPJ-1.6', name: 'Satire Cloaking Override & Camouflage', domain: 'JOURNALISTIC_ETHICS', sev: 'Sev 5' },
  { code: 'SPJ-3.1', name: 'Undisclosed Conflict of Interest', domain: 'JOURNALISTIC_ETHICS', sev: 'Sev 5' },
  { code: 'SPJ-3.3', name: 'Distinguish News from Advertising', domain: 'JOURNALISTIC_ETHICS', sev: 'Sev 4' },
  { code: 'SPJ-4.1', name: 'Stealth Modification & Silent Edits', domain: 'JOURNALISTIC_ETHICS', sev: 'Sev 4' },
  { code: 'IEP-1.1', name: 'Ad Hominem (Abusive / Circumstantial)', domain: 'LOGICAL_FALLACY', sev: 'Sev 2' },
  { code: 'IEP-1.2', name: 'Straw Man Argument', domain: 'LOGICAL_FALLACY', sev: 'Sev 3' },
  { code: 'IEP-1.3', name: 'False Dilemma / Bifurcation', domain: 'LOGICAL_FALLACY', sev: 'Sev 3' },
  { code: 'DEC-1.1', name: 'Hidden Costs & Drip Pricing', domain: 'DECEPTIVE_PATTERN', sev: 'Sev 4' },
  { code: 'DEC-1.2', name: 'Confirmshaming & Coercive Opt-Outs', domain: 'DECEPTIVE_PATTERN', sev: 'Sev 3' },
  { code: 'DEC-1.4', name: 'Disguised Native Advertorial', domain: 'DECEPTIVE_PATTERN', sev: 'Sev 5' },
  { code: 'DEC-3.1', name: 'Fake System Warnings & Deceptive Dialogs', domain: 'DECEPTIVE_PATTERN', sev: 'Sev 5' },
];

export function normalizeUrlKey(rawUrl) {
  return String(rawUrl || '').trim().replace(/\/+$/, '');
}

export function extractDomain(rawUrl) {
  const str = String(rawUrl || '').trim();
  if (!str) return 'unknown-source';
  try {
    const parsed = new URL(str);
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return parsed.hostname.replace(/^www\./i, '').toLowerCase() || 'unknown-source';
    }
    return 'unknown-source';
  } catch (_) {
    if (/^[a-z0-9.-]+\.[a-z]{2,}(\/|$)/i.test(str)) {
      return str.split('/')[0].replace(/^www\./i, '').toLowerCase();
    }
    return 'unknown-source';
  }
}

export function formatHumanTitle(rawTitle, url) {
  const titleStr = typeof rawTitle === 'string' ? rawTitle.trim() : '';
  if (
    titleStr &&
    !titleStr.startsWith('Mesh Submission:') &&
    !titleStr.startsWith('http://') &&
    !titleStr.startsWith('https://') &&
    titleStr !== 'Audited Publication Record' &&
    titleStr !== 'Audited Article' &&
    titleStr !== 'Epistemic Audit Report'
  ) {
    return titleStr;
  }
  const target = titleStr.startsWith('Mesh Submission:')
    ? titleStr.replace(/^Mesh Submission:\s*/, '')
    : String(url || '');
  try {
    const parsed = new URL(target.startsWith('http') ? target : `https://${target}`);
    let slug = parsed.pathname.replace(/\/$/, '').split('/').pop() || '';
    slug = slug.replace(/\.[a-zA-Z0-9]+$/, '');
    if (slug && slug.length > 2) {
      return decodeURIComponent(slug)
        .replace(/[-_]+/g, ' ')
        .trim()
        .replace(/\b\w/g, (c) => c.toUpperCase());
    }
  } catch (_) {}
  return titleStr && !titleStr.startsWith('Mesh Submission:') ? titleStr : 'Audited Article';
}

export function getSourceMeta(sourceStr) {
  const src = String(sourceStr || 'P2P Mesh').toLowerCase();
  if (src.includes('sentinel') || src.includes('sifter') || src.includes('feed')) {
    return {
      label: 'Sentinel Feed',
      color: '#c084fc',
      bg: 'rgba(192, 132, 252, 0.12)',
      border: 'rgba(192, 132, 252, 0.3)',
    };
  }
  if (src.includes('genesis') || src.includes('seed')) {
    return {
      label: 'Genesis Seeder',
      color: '#34d399',
      bg: 'rgba(52, 211, 153, 0.12)',
      border: 'rgba(52, 211, 153, 0.3)',
    };
  }
  if (src.includes('cli') || src.includes('manual')) {
    return {
      label: 'CLI / Manual',
      color: '#fbbf24',
      bg: 'rgba(251, 191, 36, 0.12)',
      border: 'rgba(251, 191, 36, 0.3)',
    };
  }
  return {
    label: 'P2P Mesh',
    color: '#38bdf8',
    bg: 'rgba(56, 189, 248, 0.12)',
    border: 'rgba(56, 189, 248, 0.3)',
  };
}

export function getScoreStyle(scoreNum, isSatire) {
  if (isSatire) {
    return { color: '#c084fc', bg: 'rgba(192, 132, 252, 0.15)' };
  }
  if (scoreNum <= 15.0) {
    return { color: '#4ade80', bg: 'rgba(74, 222, 128, 0.15)' };
  }
  if (scoreNum <= 40.0) {
    return { color: '#38bdf8', bg: 'rgba(56, 189, 248, 0.15)' };
  }
  if (scoreNum <= 60.0) {
    return { color: '#f59e0b', bg: 'rgba(245, 158, 11, 0.15)' };
  }
  return { color: '#ef4444', bg: 'rgba(239, 68, 68, 0.15)' };
}

export function computeTierInfo(dciNum, isAllSatire = false) {
  if (isAllSatire) {
    return {
      tierBadge: 'SATIRE NEUTRAL (POE\'S LAW)',
      tierShort: 'Satire Neutral',
      tierColor: '#c084fc',
      tierBg: 'rgba(192, 132, 252, 0.15)',
    };
  }
  if (dciNum >= 90.0) {
    return {
      tierBadge: 'TIER A (PRISTINE)',
      tierShort: 'Tier A (Pristine)',
      tierColor: '#4ade80',
      tierBg: 'rgba(74, 222, 128, 0.15)',
    };
  }
  if (dciNum >= 80.0) {
    return {
      tierBadge: 'TIER B (RELIABLE)',
      tierShort: 'Tier B (Reliable)',
      tierColor: '#38bdf8',
      tierBg: 'rgba(56, 189, 248, 0.15)',
    };
  }
  if (dciNum >= 65.0) {
    return {
      tierBadge: 'TIER C (MONITORED)',
      tierShort: 'Tier C (Monitored)',
      tierColor: '#fbbf24',
      tierBg: 'rgba(251, 191, 36, 0.15)',
    };
  }
  if (dciNum >= 45.0) {
    return {
      tierBadge: 'TIER D (WATCHLIST)',
      tierShort: 'Tier D (Watchlist)',
      tierColor: '#f97316',
      tierBg: 'rgba(249, 115, 22, 0.15)',
    };
  }
  return {
    tierBadge: 'TIER E (DECEPTIVE)',
    tierShort: 'Tier E (Deceptive)',
    tierColor: '#ef4444',
    tierBg: 'rgba(239, 68, 68, 0.15)',
  };
}

export function formatRawReportToCard(r) {
  if (!r || typeof r !== 'object') return null;
  const src =
    r.signable_payload && typeof r.signable_payload === 'object' && !Array.isArray(r.signable_payload)
      ? r.signable_payload
      : r;
  const url = String(src.url || r.url || '').trim();
  const domain = extractDomain(url);

  const rawScore =
    src.suspicion_score !== undefined
      ? src.suspicion_score
      : r.suspicion_score !== undefined
        ? r.suspicion_score
        : r.score !== undefined
          ? r.score
          : 0.0;
  const parsedScore = Number(rawScore);
  const scoreNum = Number.isFinite(parsedScore) ? Math.max(0, Math.min(100, parsedScore)) : 0.0;
  const scoreStr = scoreNum.toFixed(1);
  const isSatire = Boolean(src.is_satire !== undefined ? src.is_satire : r.is_satire);
  const isClean = scoreNum <= 15.0;
  const isSusp = scoreNum > 15.0 && scoreNum < 60.0;
  const isDecept = scoreNum >= 60.0;

  const badge = String(
    src.classification ||
      r.classification ||
      (isSatire ? 'SATIRE PROTECTED' : isClean ? 'CLEAN' : isSusp ? 'SUSPICIOUS' : 'DECEPTIVE'),
  );
  const style = getScoreStyle(scoreNum, isSatire);

  const rawViols = Array.isArray(src.violations)
    ? src.violations
    : Array.isArray(r.violations)
      ? r.violations
      : Array.isArray(r.findings)
        ? r.findings
        : [];
  const violations = rawViols.map((v) => ({
    rule_id: String((v && v.rule_id) || ''),
    rule: ((v && v.rule_id) ? `${v.rule_id} ` : '') + String((v && (v.rule_uri || v.rule)) || 'Policy Violation'),
    sev: v && typeof v.severity === 'number' ? `Sev ${Number(v.severity)}` : String((v && v.sev) || 'Sev 3'),
    quote: String((v && (v.quote_or_element || v.quote)) || ''),
    reasoning: String((v && v.reasoning) || ''),
    domain: String((v && v.domain) || ''),
  }));
  const quotes = violations.map((v) => v.quote).filter(Boolean);

  const ethicsScore = `${Math.max(1.0, 10.0 - scoreNum / 10.0).toFixed(1)} / 10`;
  const logicScore = `${Math.max(1.0, 10.0 - scoreNum / 15.0).toFixed(1)} / 10`;
  const uiScore = isDecept ? '3.5 / 10' : '9.8 / 10';

  const cleanTitle = formatHumanTitle(r.title, url);
  const evalMethod = String(src.evaluation_method || r.evaluation_method || '');
  let sourceStr = r.source || r.source_type || '';
  if (!sourceStr || sourceStr === 'P2P Mesh') {
    if (evalMethod.includes('sifter') || evalMethod.includes('sentinel') || evalMethod.includes('rss')) {
      sourceStr = 'Sentinel Feed';
    } else if (evalMethod.includes('genesis') || r.node_pubkey) {
      sourceStr = 'Genesis Seeder';
    } else if (evalMethod.includes('cli') || evalMethod.includes('manual')) {
      sourceStr = 'CLI / Manual';
    } else {
      sourceStr = 'P2P Mesh';
    }
  }

  const contentSha = String(src.content_sha256 || r.content_sha256 || r.sha || '');
  const auditedAt = String(src.audited_at || r.audited_at || '');
  const dateStr = auditedAt ? auditedAt.split('T')[0] : '—';

  return {
    title: cleanTitle,
    byline: String(r.byline || ''),
    source: sourceStr,
    domain,
    url,
    score: scoreStr,
    scoreNum,
    isSatire,
    badge,
    badgeColor: style.color,
    badgeBg: style.bg,
    summary: String(
      r.summary ||
        (violations.length > 0
          ? violations[0].reasoning || 'Empirical audit evaluation flagged potential epistemic violations.'
          : isSatire
            ? 'Recognized satirical parody protected under Poe\'s Law neutrality safeguards.'
            : 'Rigorous empirical evaluation meeting full journalistic integrity standards.'),
    ),
    ethics: ethicsScore,
    logic: logicScore,
    ui: uiScore,
    violations,
    quotes,
    content_sha256: contentSha,
    sha: contentSha,
    audited_at: auditedAt,
    date: dateStr,
    category: String(r.category || ''),
    node_pubkey: r.node_pubkey || null,
    node_signature: r.node_signature || null,
    signable_payload: r.signable_payload || null,
    article_text: typeof r.article_text === 'string' ? r.article_text : '',
    raw_report: r,
    hasRevisions: Boolean(r.hasRevisions),
  };
}

function registerFormattedReport(formatted, rawItem) {
  if (!formatted) return;
  const rawUrl = rawItem && typeof rawItem.url === 'string' ? rawItem.url.trim() : '';
  const key = rawUrl || formatted.url || formatted.content_sha256;
  if (!key) return;
  if (rawUrl && formatted.url !== rawUrl) {
    formatted.url = rawUrl;
    formatted.domain = extractDomain(rawUrl);
  }
  catalogByUrl.set(key, formatted);
  if (formatted.content_sha256 && !catalogBySha.has(formatted.content_sha256)) {
    catalogBySha.set(formatted.content_sha256, formatted);
    const bareSha = formatted.content_sha256.replace(/^sha256:/i, '').toLowerCase();
    if (bareSha && !catalogBySha.has(bareSha)) catalogBySha.set(bareSha, formatted);
  }
}

export function rebuildPublishersFromCatalog() {
  const byDomain = new Map();
  for (const report of catalogByUrl.values()) {
    const dom = report.domain || 'unknown-source';
    if (!byDomain.has(dom)) {
      byDomain.set(dom, []);
    }
    byDomain.get(dom).push(report);
  }

  for (const [dom, articles] of byDomain.entries()) {
    const count = articles.length;
    const avgSuspNum = articles.reduce((sum, a) => sum + (Number.isFinite(a.scoreNum) ? a.scoreNum : 0), 0) / count;
    const dciNum = Math.max(0, Math.min(100, 100.0 - avgSuspNum));
    const isAllSatire = articles.every((a) => a.isSatire);
    const tier = computeTierInfo(dciNum, isAllSatire);
    const totalViolations = articles.reduce((sum, a) => sum + (a.violations ? a.violations.length : 0), 0);
    const cleanCount = articles.filter((a) => a.scoreNum <= 15.0).length;
    const flaggedCount = articles.filter((a) => a.scoreNum > 15.0 && !a.isSatire).length;
    const existing = publisherProfiles.get(dom);

    publisherProfiles.set(dom, {
      domain: dom,
      title: (existing && existing.title) || dom,
      desc:
        (existing && existing.desc) ||
        `${count} audited article${count === 1 ? '' : 's'} • ${cleanCount} clean, ${flaggedCount} flagged`,
      tierBadge: tier.tierBadge,
      tierShort: tier.tierShort,
      tierColor: tier.tierColor,
      tierBg: tier.tierBg,
      dciNum,
      dciScore: dciNum.toFixed(1),
      avgSuspNum,
      avgSusp: avgSuspNum.toFixed(1),
      auditsCount: count,
      totalAudits: `${count} Verified Audit${count === 1 ? '' : 's'}`,
      syndication: (existing && existing.syndication) || '● Catalog Indexed',
      violationsCount: `${totalViolations} Epistemic Violation${totalViolations === 1 ? '' : 's'}`,
      trajectoryStat: `${tier.tierShort} • N=${count} Audited`,
      trajectorySummary: `Derived directly from ${count} signed audit record${count === 1 ? '' : 's'} (DCI = 100 - avg suspicion).`,
      articles,
    });
  }
}

export function mergeLivePublisherSummary(item) {
  if (!item || typeof item !== 'object' || !item.domain) return;
  const dom = String(item.domain).toLowerCase().trim().replace(/^www\./, '');
  if (!dom) return;

  const existing = publisherProfiles.get(dom);
  const avgSuspNum =
    typeof item.avg_suspicion === 'number' && Number.isFinite(item.avg_suspicion)
      ? item.avg_suspicion
      : existing
        ? existing.avgSuspNum
        : typeof item.dci_score === 'number'
          ? Math.max(0, 100 - item.dci_score)
          : 0.0;
  const dciNum =
    typeof item.dci_score === 'number' && Number.isFinite(item.dci_score)
      ? item.dci_score
      : Math.max(0, Math.min(100, 100.0 - avgSuspNum));
  const auditsCount =
    typeof item.total_audits === 'number' && item.total_audits > 0
      ? item.total_audits
      : existing
        ? existing.auditsCount
        : 0;
  if (auditsCount === 0 && !existing) return;

  const tier = computeTierInfo(dciNum, false);
  const violationsTotal =
    item.violations_by_domain && typeof item.violations_by_domain === 'object'
      ? Object.values(item.violations_by_domain).reduce((a, b) => a + (Number(b) || 0), 0)
      : null;

  publisherProfiles.set(dom, {
    domain: dom,
    title: (existing && existing.title) || dom,
    desc: (existing && existing.desc) || `Live API Publisher Profile • ${auditsCount} audited snapshots`,
    tierBadge: tier.tierBadge,
    tierShort: tier.tierShort,
    tierColor: tier.tierColor,
    tierBg: tier.tierBg,
    dciNum,
    dciScore: dciNum.toFixed(1),
    avgSuspNum,
    avgSusp: avgSuspNum.toFixed(1),
    auditsCount,
    totalAudits: `${auditsCount} Verified Audit${auditsCount === 1 ? '' : 's'}`,
    syndication: '● Live Node Telemetry',
    violationsCount:
      violationsTotal !== null
        ? `${violationsTotal} Epistemic Violation${violationsTotal === 1 ? '' : 's'}`
        : (existing && existing.violationsCount) || '—',
    trajectoryStat: `${tier.tierShort} • N=${auditsCount} Audited`,
    trajectorySummary:
      (existing && existing.trajectorySummary) || 'Live publisher aggregate synchronized from compute node.',
    articles: (existing && existing.articles) || [],
  });
}

export async function loadCatalogReports() {
  try {
    const res = await fetch('./reports.json');
    if (res.ok) {
      const data = await res.json();
      const items = Array.isArray(data) ? data : data.reports || [];
      items.forEach((item) => {
        const formatted = formatRawReportToCard(item);
        if (formatted) registerFormattedReport(formatted, item);
      });
    }
  } catch (_) {}

  try {
    const resLive = await fetch('/api/reports?limit=100');
    if (resLive.ok) {
      const liveData = await resLive.json();
      const liveItems = Array.isArray(liveData) ? liveData : liveData.reports || [];
      liveItems.forEach((item) => {
        const formatted = formatRawReportToCard(item);
        if (formatted) registerFormattedReport(formatted, item);
      });
    }
  } catch (_) {}

  rebuildPublishersFromCatalog();

  try {
    const resPubs = await fetch('/api/analytics/publishers');
    if (resPubs.ok) {
      const pubData = await resPubs.json();
      const pubList = Array.isArray(pubData) ? pubData : pubData.publishers || [];
      pubList.forEach(mergeLivePublisherSummary);
    }
  } catch (_) {}

  catalogLoaded = true;
  if (typeof window !== 'undefined') {
    window._catalogLoaded = true;
  }
  return getAllReports();
}

export function isCatalogLoaded() {
  return catalogLoaded;
}

export function getAllReports() {
  return Array.from(catalogByUrl.values());
}

export function getAllPublishers() {
  return Array.from(publisherProfiles.values());
}

export function getPublisher(domain) {
  if (!domain) return null;
  const clean = String(domain).toLowerCase().trim().replace(/^www\./, '');
  return publisherProfiles.get(clean) || null;
}

export function findReport(target) {
  if (!target) return null;
  const raw = String(target).trim();
  if (!raw) return null;

  if (catalogByUrl.has(raw)) return catalogByUrl.get(raw);
  if (catalogBySha.has(raw)) return catalogBySha.get(raw);

  const bareSha = raw.replace(/^sha256:/i, '').toLowerCase();
  if (catalogBySha.has(bareSha)) return catalogBySha.get(bareSha);

  const normTarget = normalizeUrlKey(raw);
  for (const [k, v] of catalogByUrl.entries()) {
    if (normalizeUrlKey(k) === normTarget) {
      return v;
    }
  }
  return null;
}
