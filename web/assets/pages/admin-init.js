/**
 * Credence Operator Admin Cockpit Controller (`admin.credence.run/index.html`).
 *
 * Pure zero-npm ES module (<500 LOC):
 * - Zero `innerHTML` sinks: all dynamic DOM nodes constructed via `createEl` (`dom-safety.js`).
 * - Dynamic telemetry hydration from `/api/mesh/status`, `/api/node/stats`,
 *   `/api/sifter/status`, `/api/boredom/status`, and `/api/feeds/sentinels`.
 * - Strict `if (!res.ok)` error handling on all operator mutations and `POST /api/db/export-pack`.
 */

import { createEl } from './dom-safety.js';
import {
  authState,
  clearStoredToken,
  fetchWithAuth,
  initWorkstation,
  showToast,
} from '../credence-workstation.js';

const PILL_STYLES = {
  ok: { bg: 'rgba(74, 222, 128, 0.15)', color: '#4ade80' },
  info: { bg: 'rgba(56, 189, 248, 0.15)', color: '#38bdf8' },
  warn: { bg: 'rgba(245, 158, 11, 0.15)', color: '#f59e0b' },
  error: { bg: 'rgba(244, 63, 94, 0.15)', color: '#f43f5e' },
  muted: { bg: 'rgba(148, 163, 184, 0.15)', color: '#94a3b8' },
};

let lastAuthenticatedState = false;
let telemetryInFlight = null;

async function extractApiError(res) {
  try {
    const data = await res.json();
    const detail = data && (data.error || data.message || data.detail);
    if (detail) return `HTTP ${res.status}: ${String(detail)}`;
  } catch (_) {}
  return `HTTP ${res.status}${res.statusText ? ` ${res.statusText}` : ''}`;
}

async function reportApiError(res, label) {
  const errDetail = await extractApiError(res);
  showToast(`❌ ${label} (${errDetail})`, 'error');
  appendLog(`${label} (${errDetail})`, 'error');
}

function setText(id, text) {
  const el = document.getElementById(id);
  if (el) el.textContent = String(text);
}

function setDaemonPill(id, text, tone = 'muted') {
  const el = document.getElementById(id);
  if (!el) return;
  const palette = PILL_STYLES[tone] || PILL_STYLES.muted;
  el.textContent = String(text);
  el.style.background = palette.bg;
  el.style.color = palette.color;
}

export function appendLog(msg, type = 'info') {
  const feed = document.getElementById('operator-telemetry-feed');
  if (!feed) return;
  const ts = new Date().toISOString().substring(11, 19);
  feed.appendChild(createEl('div', { className: `log-entry ${type}` }, `[${ts}] ${msg}`));
  feed.scrollTop = feed.scrollHeight;
}

async function fetchJsonOrNull(url) {
  try {
    const res = await fetch(url);
    return res.ok ? await res.json() : null;
  } catch (_) {
    return null;
  }
}

export function renderPublicSentinels(sentinels, unavailable = false) {
  const list = Array.isArray(sentinels) ? sentinels : [];
  const tbody = document.getElementById('locked-sentinels-tbody');
  const countEl = document.getElementById('locked-sentinel-count-pill');
  if (countEl) countEl.textContent = `${list.length} Active Sentinel${list.length === 1 ? '' : 's'}`;
  if (!tbody) return;

  if (unavailable || list.length === 0) {
    const msg = unavailable ? 'Sentinel telemetry unavailable.' : 'No active sentinel sources on this node.';
    const tr = createEl('tr');
    tr.appendChild(createEl('td', { colspan: '5', style: 'padding:1rem; text-align:center; color:var(--text-muted);' }, msg));
    tbody.replaceChildren(tr);
    return;
  }

  const rows = list.map((s) => {
    const tr = createEl('tr', { style: 'border-bottom:1px solid rgba(255,255,255,0.05);' });
    const intervalSec = Number(s && s.interval_seconds) || 300;
    const statusRaw = String((s && s.quarantine_status) || 'NEUTRAL');
    const qColor = statusRaw !== 'NEUTRAL' && statusRaw !== 'CLEAN' ? '#f43f5e' : '#4ade80';
    const repVal = s && typeof s.reputation_score === 'number' && Number.isFinite(s.reputation_score)
      ? s.reputation_score.toFixed(1)
      : '50.0';

    const tdDomain = createEl('td', { style: 'padding:0.6rem 0.75rem; font-weight:700;' }, (s && s.domain) || '');
    const tdUrl = createEl('td', { style: 'padding:0.6rem 0.75rem;' });
    tdUrl.appendChild(createEl('code', { style: 'font-size:0.75rem; color:#94a3b8;' }, (s && s.feed_url) || ''));

    const tdInterval = createEl('td', { style: 'padding:0.6rem 0.75rem;' });
    tdInterval.append(createEl('span', { style: 'color:#38bdf8;' }, `${intervalSec}s`), document.createTextNode(` (${Math.round(intervalSec / 60)}m)`));

    const tdStatus = createEl('td', { style: 'padding:0.6rem 0.75rem;' });
    tdStatus.appendChild(createEl('span', { style: `color:${qColor}; font-weight:600;` }, statusRaw));

    const tdRep = createEl('td', { style: 'padding:0.6rem 0.75rem; font-family:monospace;' }, `Q = ${repVal}`);
    tr.append(tdDomain, tdUrl, tdInterval, tdStatus, tdRep);
    return tr;
  });

  tbody.replaceChildren(...rows);
}

function hydrateDaemonSentinels(sentinelsData) {
  if (!sentinelsData || !Array.isArray(sentinelsData.sentinels)) {
    setDaemonPill('daemon-sentinel-status', '0 Active Sentinels', 'muted');
    setText('daemon-sentinel-detail', 'Sentinel telemetry unavailable');
    return;
  }
  const sentinels = sentinelsData.sentinels;
  const count = sentinels.length;
  if (count === 0) {
    setDaemonPill('daemon-sentinel-status', '0 Active Sentinels', 'muted');
    setText('daemon-sentinel-detail', 'No prioritized sentinel feeds configured on this node');
    return;
  }
  const domains = sentinels.map((s) => String((s && s.domain) || '').trim()).filter(Boolean);
  const minInterval = Math.min(...sentinels.map((s) => Number(s && s.interval_seconds) || 300));
  const summary = domains.length > 0 ? domains.slice(0, 3).join(', ') : `${count} feed(s)`;
  const suffix = domains.length > 3 ? ` +${domains.length - 3} more` : '';
  setDaemonPill('daemon-sentinel-status', `${count} Active Sentinel${count === 1 ? '' : 's'}`, 'ok');
  setText('daemon-sentinel-detail', `Monitoring ${summary}${suffix} (${minInterval}s cadence)`);
}

function hydrateDaemonStatuses(sifterData, boredomData, sentinelsData) {
  if (sifterData && typeof sifterData === 'object') {
    const statusText = String(sifterData.status || 'online').toUpperCase();
    const subs = Number(sifterData.active_feed_subscriptions || 0);
    const pending = Number(sifterData.pending_feed_items || 0);
    setDaemonPill('daemon-sifter-status', statusText, statusText === 'ONLINE' ? 'ok' : 'warn');
    setText('daemon-sifter-detail', `${subs} active feed${subs === 1 ? '' : 's'} • ${pending} pending items`);
  } else {
    setDaemonPill('daemon-sifter-status', 'Unavailable', 'muted');
    setText('daemon-sifter-detail', 'Sifter telemetry unavailable');
  }

  if (boredomData && typeof boredomData === 'object') {
    const queue = boredomData.queue || {};
    const headroom = boredomData.token_headroom || {};
    const activeRoots = Number(queue.active_roots_count || 0);
    const pendingItems = Number(queue.pending_items || 0);

    if (activeRoots > 0) {
      setDaemonPill('daemon-roots-status', `${activeRoots} ACTIVE ROOTS`, 'info');
      setText('daemon-roots-detail', `Tracking ${activeRoots} active root feed subscription${activeRoots === 1 ? '' : 's'}`);
    } else {
      setDaemonPill('daemon-roots-status', 'IDLE (0 ROOTS)', 'muted');
      setText('daemon-roots-detail', 'No active root subscriptions discovered yet');
    }

    if (headroom.circuit_breaker_tripped) {
      setDaemonPill('daemon-boredom-status', 'HALTED', 'error');
      setText('daemon-boredom-detail', 'Circuit breaker tripped — opportunistic auditing paused');
    } else if (boredomData.status === 'opportunistic_ready') {
      setDaemonPill('daemon-boredom-status', `READY (${pendingItems} pending)`, 'ok');
      setText('daemon-boredom-detail', `Daily token headroom: ${Number(headroom.daily_pct ?? 0).toFixed(0)}%`);
    } else {
      setDaemonPill('daemon-boredom-status', 'IDLE', 'warn');
      setText('daemon-boredom-detail', `Queue clear (${pendingItems} pending)`);
    }
  } else {
    setDaemonPill('daemon-roots-status', 'Unavailable', 'muted');
    setText('daemon-roots-detail', 'Crawler telemetry unavailable');
    setDaemonPill('daemon-boredom-status', 'Unavailable', 'muted');
    setText('daemon-boredom-detail', 'Boredom daemon telemetry unavailable');
  }

  hydrateDaemonSentinels(sentinelsData);
}

export async function loadPublicSentinels() {
  const data = await fetchJsonOrNull('/api/feeds/sentinels');
  renderPublicSentinels(data ? data.sentinels : [], !(data && Array.isArray(data.sentinels)));
  hydrateDaemonSentinels(data);
}

export function hydrateAdminTelemetry() {
  if (telemetryInFlight) return telemetryInFlight;
  telemetryInFlight = (async () => {
    const [meshData, statsData, sifterData, boredomData, sentinelsData] = await Promise.all([
      fetchJsonOrNull('/api/mesh/status'),
      fetchJsonOrNull('/api/node/stats'),
      fetchJsonOrNull('/api/sifter/status'),
      fetchJsonOrNull('/api/boredom/status'),
      fetchJsonOrNull('/api/feeds/sentinels'),
    ]);

    const pubkey = (meshData && (meshData.node_pubkey || (meshData.my_node && meshData.my_node.node_pubkey))) || null;
    setText('node-pubkey-display', pubkey || 'Unavailable');

    if (statsData && (statsData.article_processing || statsData.storage_gravity)) {
      const totalAudits = Number(statsData.article_processing?.total_audits ?? 0);
      const dbSizeMb = Number(statsData.storage_gravity?.database_size_mb ?? 0);
      setText('germination-cache-status', `${totalAudits} Root Snapshots | ${dbSizeMb} MB SQLite Database`);
      if (statsData.storage_gravity?.storage_engine) {
        setText('adm-db-backend', statsData.storage_gravity.storage_engine);
      }
      if (statsData.storage_gravity?.retained_backups_count !== undefined) {
        setText('adm-db-backups-count', `${Number(statsData.storage_gravity.retained_backups_count)} Retained`);
      }
    } else {
      setText('germination-cache-status', 'Cache telemetry unavailable');
      setText('adm-db-backups-count', 'Unavailable');
    }

    hydrateDaemonStatuses(sifterData, boredomData, sentinelsData);
    renderPublicSentinels(sentinelsData ? sentinelsData.sentinels : [], !sentinelsData);
  })().finally(() => {
    telemetryInFlight = null;
  });
  return telemetryInFlight;
}

export function renderAdminView() {
  const locked = document.getElementById('admin-locked-view');
  const unlocked = document.getElementById('admin-unlocked-view');
  const isAuth = Boolean(authState && authState.authenticated);

  if (isAuth) {
    if (locked) locked.style.display = 'none';
    if (unlocked) unlocked.style.display = 'block';
    if (!lastAuthenticatedState) {
      appendLog('Operator Cockpit unlocked for current session', 'success');
      void hydrateAdminTelemetry();
    }
    lastAuthenticatedState = true;
  } else {
    if (locked) locked.style.display = 'block';
    if (unlocked) unlocked.style.display = 'none';
    lastAuthenticatedState = false;
  }
}

export function lockOperatorConsole() {
  clearStoredToken();
  appendLog('Operator session terminated. Console locked.', 'warn');
}

export async function saveBudgetLimits() {
  const budget = parseFloat(document.getElementById('adm-daily-budget')?.value || '5');
  const maxTokens = parseInt(document.getElementById('adm-max-tokens')?.value || '100000', 10);
  const profile = document.getElementById('adm-profile-select')?.value || 'balanced';
  const role = document.getElementById('adm-node-role')?.value || 'hybrid';
  const strategy = document.getElementById('adm-exhaustion-strategy')?.value || 'heuristic_fallback';
  const autoRescore = document.getElementById('adm-auto-rescore')?.checked ?? true;

  appendLog(`Applying budget & role settings: $${budget.toFixed(2)}/day, ${maxTokens} tokens/hr, role: ${role}, strategy: ${strategy}`, 'info');
  try {
    const budgetRes = await fetchWithAuth('/api/cost/budget', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ daily_budget_usd: budget, max_tokens_per_hour: maxTokens, profile }),
    });
    if (!budgetRes.ok) return await reportApiError(budgetRes, 'Failed to save budget limits');

    const roleRes = await fetchWithAuth('/api/admin/node-role', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role, exhaustion_strategy: strategy, auto_rescore: autoRescore }),
    });
    if (!roleRes.ok) return await reportApiError(roleRes, 'Failed to update node role');

    showToast('✅ Spend limits and Node Role saved successfully', 'success');
    appendLog(`Node role updated to ${role.toUpperCase()} (Strategy: ${strategy})`, 'success');
  } catch (e) {
    showToast('❌ Network error saving settings', 'error');
    appendLog(`Error saving settings: ${e.message}`, 'error');
  }
}

export async function triggerImmediateRescore() {
  appendLog('Triggering manual re-scoring sweep on low-confidence heuristic fallback audits', 'info');
  try {
    const res = await fetchWithAuth('/api/admin/rescore', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ limit: 20 }),
    });
    if (!res.ok) return await reportApiError(res, 'Re-score sweep failed');
    const data = await res.json();
    if (data.rescored_count > 0) {
      showToast(`⚡ Successfully re-scored ${data.rescored_count} audits with LLM pipeline`, 'success');
      appendLog(`Evaluator sweep completed: ${data.rescored_count} audits upgraded to multi-agent LLM consensus`, 'success');
    } else {
      showToast('ℹ️ No pending heuristic audits required re-scoring', 'info');
      appendLog('Evaluator sweep: All stored audits are up-to-date or governor throttled', 'info');
    }
  } catch (e) {
    showToast('❌ Network error during evaluator sweep', 'error');
    appendLog(`Evaluator sweep error: ${e.message}`, 'error');
  }
}

export async function triggerEmergencyBrake() {
  if (!confirm('🛑 WARNING: Are you sure you want to trigger the EMERGENCY STOP? All external model inference will be halted immediately.')) {
    return;
  }
  appendLog('TRIPPING EMERGENCY BRAKE', 'error');
  try {
    const res = await fetchWithAuth('/api/cost/emergency-stop', { method: 'POST' });
    if (!res.ok) return await reportApiError(res, 'Emergency stop failed');
    showToast('🛑 EMERGENCY STOP ACTIVATED', 'error');
    appendLog('EMERGENCY BRAKE TRIPPED: All LLM inference suspended (QUOTA_PRESERVED)', 'error');
  } catch (e) {
    showToast('❌ Network error tripping emergency stop', 'error');
    appendLog(`Emergency Stop network error: ${e.message}`, 'error');
  }
}

async function runButtonMutation({ btnId, busyText, idleText, url, body, startLog, okToast, okLog, failLabel }) {
  const btn = btnId ? document.getElementById(btnId) : null;
  if (btn) {
    btn.disabled = true;
    btn.textContent = busyText;
  }
  appendLog(startLog, 'info');
  try {
    const res = await fetchWithAuth(url, {
      method: 'POST',
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) return await reportApiError(res, failLabel);
    const data = await res.json().catch(() => ({}));
    showToast(okToast(data), 'success');
    appendLog(okLog(data), 'success');
    void hydrateAdminTelemetry();
  } catch (e) {
    showToast(`❌ Network error: ${failLabel}`, 'error');
    appendLog(`${failLabel}: ${e.message}`, 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = idleText;
    }
  }
}

export async function executeGerminationBurst() {
  const burstSize = parseInt(document.getElementById('adm-burst-count')?.value || '5', 10) || 5;
  await runButtonMutation({
    btnId: 'btn-exec-germination',
    busyText: '⏳ Germinating SeedTests',
    idleText: '🚀 Execute Germination Burst',
    url: '/api/germinate',
    body: { burst: burstSize, sync_mesh: true },
    startLog: `Starting Miracle-Gro seed germination burst (size=${burstSize})`,
    okToast: (d) => `🌱 Germination burst complete (${d.germinated_count || burstSize} items)`,
    okLog: (d) => `Miracle-Gro burst completed successfully. Seeded ${d.germinated_count || burstSize} items.`,
    failLabel: 'Germination burst failed',
  });
}

export async function triggerSifterLoop() {
  await runButtonMutation({
    url: '/api/sifter/cycle',
    startLog: 'Triggering Sifter RSS feed ingestion loop',
    okToast: (d) => `📡 Sifter cycle complete (${d.summary?.total_feeds_polled ?? d.polled_count ?? 0} feeds polled)`,
    okLog: (d) => `Sifter cycle complete: ${d.summary?.total_feeds_polled ?? d.polled_count ?? 0} feeds polled, ${d.summary?.items_evaluated_locally ?? d.audited_count ?? 0} audits executed`,
    failLabel: 'Sifter cycle failed',
  });
}

export async function triggerBoredomLoop() {
  await runButtonMutation({
    url: '/api/boredom/cycle',
    startLog: 'Triggering Boredom opportunistic audit pass',
    okToast: (d) => `💤 Boredom cycle complete (${d.pending_items_audited ?? d.audits_executed ?? 0} audits executed)`,
    okLog: (d) => `Boredom cycle complete: ${d.pending_items_audited ?? d.audits_executed ?? 0} audits executed`,
    failLabel: 'Boredom cycle failed',
  });
}

export function copyNodePubKey() {
  const pubkey = (document.getElementById('node-pubkey-display')?.textContent || '').trim();
  if (!pubkey || pubkey === 'Unavailable') {
    showToast('❌ Node Public Key unavailable', 'error');
    return;
  }
  navigator.clipboard.writeText(pubkey).then(() => {
    showToast('📋 Node Public Key copied to clipboard', 'success');
    appendLog('Node public key copied to clipboard', 'info');
  });
}

export async function executeDatabaseBackup() {
  await runButtonMutation({
    btnId: 'btn-exec-backup',
    busyText: '⏳ Backing up',
    idleText: '💾 Create Backup',
    url: '/api/db/backup',
    body: { upload_cloud: true },
    startLog: 'Creating atomic database snapshot and compressing with gzip',
    okToast: () => '💾 Database backup created successfully',
    okLog: (d) => `Backup created: ${d.backup?.file_name} (sha256: ${d.backup?.sha256_hash})`,
    failLabel: 'Backup failed',
  });
}

export async function executeDatabaseRestore() {
  if (!confirm('🔄 Restore database from latest backup? Active state will be refreshed.')) return;
  await runButtonMutation({
    btnId: 'btn-exec-restore',
    busyText: '⏳ Restoring',
    idleText: '🔄 Restore Latest',
    url: '/api/db/restore',
    body: { force: true },
    startLog: 'Restoring database from latest verified archive',
    okToast: () => '🔄 Database restored successfully',
    okLog: () => 'Database restored and verified cleanly via SHA-256 manifest',
    failLabel: 'Restore failed',
  });
}

export async function exportAttestationPack() {
  appendLog('Exporting signed RFC 8785 attestation bundle', 'info');
  try {
    const res = await fetchWithAuth('/api/db/export-pack', { method: 'POST' });
    if (!res.ok) return await reportApiError(res, 'Failed to export attestation pack');
    const data = await res.json();
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = createEl('a', { download: 'genesis_attestations.json' });
    a.href = url;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    showToast('📦 Attestation pack downloaded', 'success');
    appendLog(`Exported ${data.total_attestations || 0} signed attestations`, 'success');
  } catch (e) {
    showToast('❌ Network error exporting attestation pack', 'error');
    appendLog(`Export error: ${e.message}`, 'error');
  }
}

export function clearTelemetryLog() {
  const feed = document.getElementById('operator-telemetry-feed');
  if (!feed) return;
  feed.replaceChildren(createEl('div', { className: 'log-entry info' }, '[SYSTEM] Log feed cleared'));
}

Object.assign(window, {
  renderAdminView,
  lockOperatorConsole,
  saveBudgetLimits,
  triggerImmediateRescore,
  triggerEmergencyBrake,
  executeGerminationBurst,
  triggerSifterLoop,
  triggerBoredomLoop,
  copyNodePubKey,
  executeDatabaseBackup,
  executeDatabaseRestore,
  exportAttestationPack,
  clearTelemetryLog,
});

window.addEventListener('credence-auth-changed', renderAdminView);

function bootstrapAdminCockpit() {
  initWorkstation('budget');
  renderAdminView();
  void loadPublicSentinels();
}

if (document.readyState === 'loading') {
  window.addEventListener('DOMContentLoaded', bootstrapAdminCockpit);
} else {
  bootstrapAdminCockpit();
}
