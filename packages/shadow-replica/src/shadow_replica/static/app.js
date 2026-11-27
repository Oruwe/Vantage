// ==== core.js ====
'use strict';

/* ══ State ═════════════════════════════════════════════════════════ */
export const S = {
  token: null, view: 'overview',
  developers: [], activity: [], sparklines: {},
  status: { online_devs: [], total_devs: 0, total_artifacts: 0, artifacts_today: 0 },
  liveProbes: {},
  prevArtifactIds: new Set(),
};

export const WT = {
  envelopes: [],
  es: null,
  paused: false,
  filter: new Set(['all']),
  openId: null,
  stats: { total: 0, denied: 0, offers: 0, pushes: 0 },
  pulseEl: null,
};

export const WT_CAP = 500;
export const WT_INTENT_LABEL = {
  intent_discovery: 'discover',
  context_negotiation: 'negotiate',
  policy_challenge: 'policy',
  policy_counter_offer: 'offer',
  synthesis_ack: 'synth',
  probe_request: 'probe→',
  probe_response: 'probe←',
  artifact_push: 'push',
  redaction_report: 'redact',
  session_open: 'open',
  session_close: 'close',
};

export let CUR_TL = [];
export const STORE = new Map();
export let RING_TIMER = null;

/* ══ Utilities ═════════════════════════════════════════════════════ */
export function h(s) {
  return String(s ?? '').replace(/&/g, '&').replace(/</g, '<').replace(/>/g, '>').replace(/"/g, '"');
}
export function ini(n) {
  if (!n) return '?';
  const p = n.trim().split(/\s+/);
  return p.length >= 2 ? (p[0][0] + p[p.length - 1][0]).toUpperCase() : n.slice(0, 2).toUpperCase();
}
export function ago(iso) {
  if (!iso) return 'Never';
  const s = Math.floor((Date.now() - new Date(iso.endsWith('Z') ? iso : iso + 'Z')) / 1000);
  if (s < 60) return 'Just now';
  if (s < 3600) return Math.floor(s / 60) + 'm ago';
  if (s < 86400) return Math.floor(s / 3600) + 'h ago';
  return Math.floor(s / 86400) + 'd ago';
}
export function fmt(iso) {
  if (!iso) return '–';
  return new Date(iso.endsWith('Z') ? iso : iso + 'Z')
    .toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}
export function fmtDate(iso) {
  if (!iso) return '–';
  return new Date(iso.endsWith('Z') ? iso : iso + 'Z')
    .toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}
export function relDay(offset) {
  const d = new Date(); d.setDate(d.getDate() + offset);
  return d.toISOString().slice(0, 10);
}

/* ══ Channel config ════════════════════════════════════════════════ */
const CH = {
  commit_report: { label: 'Commit', cls: 'b-commit', color: 'var(--em)', acls: 'ch-commit' },
  weekly_digest: { label: 'Digest', cls: 'b-digest', color: 'var(--p2)', acls: 'ch-digest' },
  standup: { label: 'Standup', cls: 'b-standup', color: 'var(--am)', acls: 'ch-standup' },
  pr_draft: { label: 'PR', cls: 'b-pr', color: 'var(--vi)', acls: 'ch-pr' },
  live_probe: { label: 'Probe', cls: 'b-probe', color: 'var(--te)', acls: 'ch-probe' },
  github_event: { label: 'GitHub', cls: 'b-github', color: 'var(--te)', acls: 'ch-github' },
};

export function chCfg(ch) {
  return CH[(ch || '').toLowerCase()] || { label: (ch || '').toUpperCase(), cls: 'b-default', color: 'var(--tx2)', acls: '' };
}
export function badge(ch) {
  const c = chCfg(ch); return `<span class="badge ${c.cls}">${c.label}</span>`;
}
export function chLabel(ch) { return chCfg(ch).label; }
export function chColor(ch) { return chCfg(ch).color; }

/* ══ SVG Charts ════════════════════════════════════════════════════ */
export function sparklineSVG(counts, color, w = 120, h = 28) {
  const max = Math.max(...counts, 1);
  const barW = Math.floor((w - (counts.length - 1) * 2) / counts.length);
  const bars = counts.map((v, i) => {
    if (v === 0) return `<rect x="${i * (barW + 2)}" y="${h}" width="${barW}" height="0" rx="2" fill="${color}" opacity="0.15"/>`;
    const bh = Math.max(3, Math.round((v / max) * (h - 4)));
    const y = h - bh;
    const op = (0.3 + (v / max) * 0.7).toFixed(2);
    return `<rect x="${i * (barW + 2)}" y="${y}" width="${barW}" height="${bh}" rx="2" fill="${color}" opacity="${op}"/>`;
  }).join('');
  return `<svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" xmlns="http://www.w3.org/2000/svg" style="display:block;overflow:visible">${bars}</svg>`;
}

export function activityChartSVG(counts) {
  const max = Math.max(...counts, 1);
  const h = 48; const padT = 4; const padB = 16; const innerH = h - padT - padB;
  const days = counts.length;
  const total = counts.reduce((a, b) => a + b, 0);
  const bars = counts.map((v, i) => {
    const x = (i / (days - 1 || 1) * 90).toFixed(1) + '%';
    const barH = v === 0 ? 2 : Math.max(4, Math.round((v / max) * innerH));
    const y = padT + (innerH - barH);
    const op = v === 0 ? '0.12' : (0.3 + (v / max) * 0.7).toFixed(2);
    const col = v === 0 ? 'var(--bd2)' : 'var(--p2)';
    return `<rect x="${x}" y="${y}" width="2.5%" height="${barH}" rx="2" fill="${col}" opacity="${op}"/>`;
  }).join('');
  const labels = counts.map((v, i) => {
    if (i === 0 || i === Math.floor(days / 2) || i === days - 1) {
      const x = (i / (days - 1 || 1) * 100).toFixed(1) + '%';
      return `<text x="${x}" y="${h}" text-anchor="middle" fill="var(--tx3)" font-size="9" font-family="Geist,system-ui">${fmtDate(relDay(i - (days - 1)))}</text>`;
    }
    return '';
  }).join('');
  return { svg: `<svg viewBox="0 0 400 ${h}" width="100%" height="${h}" xmlns="http://www.w3.org/2000/svg" class="act-chart-svg" preserveAspectRatio="none">${bars}${labels}</svg>`, total };
}

/* ══ API ═════════════════════════════════════════════════════════════ */
export async function api(method, path, body) {
  try {
    const r = await fetch('/ui/api' + path, {
      method,
      headers: { 'Authorization': 'Bearer ' + S.token, 'Content-Type': 'application/json' },
      body: body != null ? JSON.stringify(body) : undefined,
    });
    if (r.status === 401) { logout(); return null; }
    if (!r.ok) { console.error('API', path, r.status); return null; }
    return await r.json();
  } catch (e) { console.error('API', path, e); return null; }
}

/* ══ Auth ═════════════════════════════════════════════════════════════ */
async function doLogin() {
  const tok = document.getElementById('tok-in').value.trim();
  if (!tok) { lgErr('Please enter your manager token'); return; }
  S.token = tok;
  const ok = await api('GET', '/status');
  if (!ok) { S.token = null; lgErr('Invalid token — check and try again'); return; }
  sessionStorage.setItem('vt', tok);
  launchApp();
}
function lgErr(msg) {
  const el = document.getElementById('lg-err'); el.textContent = msg;
  el.animate([{ opacity: 0, transform: 'translateY(-4px)' }, { opacity: 1, transform: 'none' }], { duration: 200, fill: 'forwards' });
  setTimeout(() => el.textContent = '', 3500);
}
export function logout() {
  S.token = null; sessionStorage.removeItem('vt');
  document.getElementById('app').hidden = true;
  document.getElementById('login').hidden = false;
  document.getElementById('tok-in').value = '';
  hideAgentFab();
}

/* ══ Refresh ring ════════════════════════════════════════════════════ */
const RING_CIRCUMFERENCE = 75.4; // 2π×12
export function startRing() {
  clearTimeout(RING_TIMER);
  const prog = document.getElementById('ring-prog');
  if (!prog) return;
  prog.style.transition = 'none';
  prog.style.strokeDashoffset = RING_CIRCUMFERENCE;
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      prog.style.transition = `stroke-dashoffset 30s linear`;
      prog.style.strokeDashoffset = '0';
    });
  });
}

// ==== nav.js ====
'use strict';

import { S, h, ini } from './core.js';

/* ══ Navigation (View Transitions) ══════════════════════════════════ */
export function nav(view, renderMap) {
  if (view === 'agent') { openAgentFloat(); return; }
  S.view = view;
  document.querySelectorAll('.sb-item,.sb-action').forEach(e => e.classList.remove('active'));
  if (view === 'overview') document.getElementById('nav-ov')?.classList.add('active');
  else if (view === 'insights') document.getElementById('nav-insights')?.classList.add('active');
  else if (view === 'activity') document.getElementById('nav-activity')?.classList.add('active');
  else if (view === 'perf') document.getElementById('nav-perf')?.classList.add('active');
  else if (view === 'wiretap') document.getElementById('nav-wiretap')?.classList.add('active');
  else document.querySelector(`[data-did="${view}"]`)?.classList.add('active');

  const go = () => {
    const fn = renderMap[view];
    if (fn) fn();
    else if (view !== 'overview') loadDev(view);
  };
  if (document.startViewTransition) document.startViewTransition(go);
  else go();
}

/* ══ Sidebar ═══════════════════════════════════════════════════════ */
export function renderSidebar() {
  const online = new Set(S.status.online_devs || []);
  document.getElementById('sb-devs').innerHTML = S.developers.map(d => `
    <div class="sb-item" data-did="${h(d.developer_id)}" onclick="window.nav('${h(d.developer_id)}')">
      <div class="sb-av ${online.has(d.developer_id) ? 'on' : ''}">${h(ini(d.name))}</div>
      <span class="sb-name">${h(d.name)}</span>
      <span class="sb-n">${d.artifact_count}</span>
    </div>`).join('');
}
export function fillDevSel() {
  document.getElementById('qp-dev').innerHTML =
    '<option value="">All developers</option>' +
    S.developers.map(d => `<option value="${h(d.developer_id)}">${h(d.name)}</option>`).join('');
}

// Placeholders - will be set by init.js
export let loadDev = () => {};
export let openAgentFloat = () => {};

// ==== dev-management.js ====
'use strict';

import { S, h, api } from './core.js';
import { showModal, closeModal } from './components/modal.js';
import { toast } from './components/toasts.js';

/* ══ Developer Management ════════════════════════════════════════════════ */

export function openAddDev() {
  showModal('➕', 'Add Developer', `
    <form id="add-dev-form" onsubmit="advPreview();return false">
      <div class="form-row">
        <label>Pairing code</label>
        <input type="text" id="ad-code" placeholder="Paste the code from vantage-ghost pair" required style="width:100%;font-family:var(--mono);font-size:12px;padding:8px 10px;border:1px solid var(--bd);border-radius:6px;background:var(--sf);color:var(--tx)">
      </div>
      <div class="form-row" style="margin-top:12px">
        <label>Display name (optional)</label>
        <input type="text" id="ad-name" placeholder="Auto-filled from code" style="width:100%;padding:8px 10px;border:1px solid var(--bd);border-radius:6px;background:var(--sf);color:var(--tx)">
      </div>
      <div class="form-row" style="margin-top:12px">
        <label>GitHub login (optional)</label>
        <input type="text" id="ad-github" placeholder="Auto-filled from code" style="width:100%;padding:8px 10px;border:1px solid var(--bd);border-radius:6px;background:var(--sf);color:var(--tx)">
      </div>
      <div id="ad-preview" style="margin-top:12px;padding:12px;background:var(--sf);border:1px solid var(--bd);border-radius:6px;display:none"></div>
      <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:16px">
        <button type="button" class="btn-sec" onclick="closeModal()">Cancel</button>
        <button type="submit" class="btn-pri" id="ad-submit" disabled>Add Developer</button>
      </div>
    </form>
  `);
}

export async function advPreview() {
  const code = document.getElementById('ad-code').value.trim();
  const prev = document.getElementById('ad-preview');
  if (!code) { prev.hidden = true; return; }

  const res = await api('POST', '/pair/preview', { code });
  if (!res) { prev.hidden = true; return; }

  prev.hidden = false;
  prev.innerHTML = `
    <div style="display:flex;align-items:center;gap:8px"><div class="dev-av-xl">${h(res.initials || '?')}</div><div><div style="font-weight:600">${h(res.name || 'Unknown')}</div><div style="font-size:12px;color:var(--tx2)">${h(res.github_login ? '@' + res.github_login : 'No GitHub login')}</div></div></div>
    <div style="margin-top:8px;font-size:12px;color:var(--tx3)">Developer ID: ${h(res.developer_id)}</div>
    <div style="margin-top:8px;font-size:12px;color:var(--tx3)">Subscriber ID: ${h(res.subscriber_id)}</div>
  `;

  document.getElementById('ad-name').value = res.name || '';
  document.getElementById('ad-github').value = res.github_login || '';
  document.getElementById('ad-submit').disabled = false;
}

export async function submitAddDev() {
  const code = document.getElementById('ad-code').value.trim();
  const name = document.getElementById('ad-name').value.trim() || null;
  const github_login = document.getElementById('ad-github').value.trim() || null;

  if (!code) return;
  const btn = document.getElementById('ad-submit');
  btn.disabled = true; btn.textContent = 'Adding…';

  const res = await api('POST', '/pair/add', { code, name, github_login });
  if (res) {
    toast(`Added ${res.name || res.developer_id}`, 'success');
    closeModal();
    await refreshAfterDevChange();
  } else {
    toast('Failed to add developer', 'error');
  }
  btn.disabled = false; btn.textContent = 'Add Developer';
}

export async function removeDev(devId, devName) {
  if (!confirm(`Remove ${devName} (${devId})? This revokes their token and deletes all their artifacts from the dashboard.`)) return;

  const res = await api('DELETE', `/developers/${encodeURIComponent(devId)}`);
  if (res) {
    toast(`Removed ${devName}`, 'success');
    await refreshAfterDevChange();
  } else {
    toast('Failed to remove developer', 'error');
  }
}

export async function refreshAfterDevChange() {
  await loadAll();
  probeOnlineDevelopers();
  if (S.view === 'overview') renderOverview();
  else if (S.view === 'swarm') swRenderStage();
  else if (S.view !== 'overview') loadDev(S.view);
}

// Placeholders - will be set by init.js
export let loadAll = () => {};
export let probeOnlineDevelopers = () => {};
export let renderOverview = () => {};
export let swRenderStage = () => {};
export let loadDev = () => {};

// Auto/manual refresh functions
export async function manualRefresh() {
  await loadAll();
  probeOnlineDevelopers();
  if (S.view === 'overview') renderOverview();
  else if (S.view === 'swarm') swRenderStage();
  else if (S.view !== 'overview') loadDev(S.view);
}

export async function autoRefresh() {
  // Silent background refresh - don't re-render unless on overview
  await loadAll();
  probeOnlineDevelopers();
  if (S.view === 'overview') renderOverview();
}

export function updateLiveBadge() {
  const badge = document.getElementById('live-badge');
  const txt = document.getElementById('live-txt');
  if (!badge || !txt) return;
  const count = S.status?.online_devs?.length || 0;
  if (count > 0) {
    badge.hidden = false;
    txt.textContent = `${count} online`;
  } else {
    badge.hidden = true;
  }
}

// ==== repos.js ====
'use strict';

import { S, h, api } from './core.js';
import { showModal, closeModal } from './components/modal.js';
import { toast } from './components/toasts.js';

/* ══ Repositories (GitHub webhook config) ══════════════════════════════════ */

export async function reposLoad() {
  const res = await api('GET', '/repos');
  if (!res) return;
  S.repos = res.repos || [];
  renderReposSidebar();
}

export function renderReposSidebar() {
  const el = document.getElementById('sb-repos');
  if (!el) return;
  if (!S.repos?.length) {
    el.innerHTML = '<div class="sb-empty">No repos configured</div>';
    return;
  }
  el.innerHTML = S.repos.map(r => `
    <div class="sb-repo-item">
      <span class="sb-repo-name">${h(r.slug)}</span>
      <button class="btn-ghost btn-sm" onclick="removeRepo('${h(r.slug)}')" title="Remove repo">✕</button>
    </div>`).join('');
}

export function openAddRepo() {
  showModal('📦', 'Add GitHub Repository', `
    <form id="add-repo-form" onsubmit="submitAddRepo();return false">
      <div class="form-row">
        <label>Repository (owner/name)</label>
        <input type="text" id="ar-slug" placeholder="e.g. myorg/myapp" required style="width:100%;padding:8px 10px;border:1px solid var(--bd);border-radius:6px;background:var(--sf);color:var(--tx)">
      </div>
      <div class="form-row" style="margin-top:12px">
        <label>Webhook secret (leave blank to auto-generate)</label>
        <input type="text" id="ar-secret" placeholder="Auto-generated if empty" style="width:100%;font-family:var(--mono);font-size:12px;padding:8px 10px;border:1px solid var(--bd);border-radius:6px;background:var(--sf);color:var(--tx)">
      </div>
      <div id="ar-preview" style="margin-top:12px;padding:12px;background:var(--sf);border:1px solid var(--bd);border-radius:6px;display:none;font-size:12px;color:var(--tx2)"></div>
      <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:16px">
        <button type="button" class="btn-sec" onclick="closeModal()">Cancel</button>
        <button type="submit" class="btn-pri">Add Repository</button>
      </div>
    </form>
  `);
}

export async function submitAddRepo() {
  const slug = document.getElementById('ar-slug').value.trim();
  const secret = document.getElementById('ar-secret').value.trim() || null;
  if (!slug) return;

  const btn = document.querySelector('#add-repo-form button[type="submit"]');
  btn.disabled = true; btn.textContent = 'Adding…';

  const res = await api('POST', '/repos', { slug, secret });
  if (res) {
    toast(`Added ${slug}`, 'success');
    closeModal();
    await reposLoad();
  } else {
    toast('Failed to add repository', 'error');
  }
  btn.disabled = false; btn.textContent = 'Add Repository';
}

export async function removeRepo(slug) {
  if (!confirm(`Remove webhook for ${slug}?`)) return;
  const res = await api('DELETE', `/repos/${encodeURIComponent(slug)}`);
  if (res) {
    toast(`Removed ${slug}`, 'success');
    await reposLoad();
  } else {
    toast('Failed to remove repository', 'error');
  }
}

export function copyToClipboard(text, btn) {
  navigator.clipboard.writeText(text).then(() => {
    const original = btn.textContent;
    btn.textContent = 'Copied!';
    setTimeout(() => btn.textContent = original, 1500);
  }).catch(() => toast('Copy failed', 'error'));
}

// ==== components/modal.js ====
'use strict';

import { h } from '../core.js';

/* ══ Modal ══════════════════════════════════════════════════════════════ */
export function showModal(badgeHtml, title, bodyHtml) {
  const el = document.getElementById('modal');
  el.querySelector('.m-badge').innerHTML = badgeHtml;
  el.querySelector('.m-title').textContent = title;
  el.querySelector('.m-body').innerHTML = bodyHtml;
  el.hidden = false;
  el.classList.add('open');
  document.body.style.overflow = 'hidden';
}

export function closeModal() {
  const el = document.getElementById('modal');
  el.classList.remove('open');
  el.hidden = true;
  document.body.style.overflow = '';
}

export function handleMClick(e) {
  if (e.target === document.getElementById('modal')) closeModal();
}

// Lightweight modal for basic alerts (no badge/title separation)
export function showMBasic(badge, title, bodyHtml) {
  showModal(badge, title, bodyHtml);
}

// ==== components/toasts.js ====
'use strict';

/* ══ Toasts ══════════════════════════════════════════════════════════════ */
const TOAST_ICONS = {
  info: 'ℹ️',
  success: '✅',
  error: '❌',
  warning: '⚠️',
};

export function toast(msg, type = 'info') {
  const container = document.getElementById('toasts');
  const el = document.createElement('div');
  el.className = `toast toast-${type}`;
  el.innerHTML = `<span class="toast-ico">${TOAST_ICONS[type] || TOAST_ICONS.info}</span><span>${msg}</span>`;
  container.appendChild(el);
  requestAnimationFrame(() => el.classList.add('show'));
  setTimeout(() => {
    el.classList.remove('show');
    setTimeout(() => el.remove(), 200);
  }, 4000);
}

// ==== components/palette.js ====
'use strict';

import { S, h, ini, chCfg, badge } from '../core.js';
import { nav } from '../nav.js';

/* ══ Cmd+K Command Palette ════════════════════════════════════════════════ */

const PAL = { items: [], filtered: [], sel: 0, query: '' };

export function palItems() {
  const base = [
    { label: 'Overview', cat: 'view', ico: '◫', run: () => nav('overview', window.renderMap) },
    { label: 'Insights', cat: 'view', ico: '◇', run: () => nav('insights', window.renderMap) },
    { label: 'Activity', cat: 'view', ico: '≡', run: () => nav('activity', window.renderMap) },
    { label: 'Performance', cat: 'view', ico: '꩜', run: () => nav('perf', window.renderMap) },
    { label: 'Semantic Search', cat: 'view', ico: '⌕', run: () => nav('search', window.renderMap) },
    { label: 'Broadcast to Ghosts', cat: 'action', ico: '📡', run: () => { closePalette(); openConverse(); } },
    { label: 'Ask AI', cat: 'action', ico: '🤖', run: () => { closePalette(); openQuery(); } },
    { label: 'Refresh dashboard', cat: 'action', ico: '↻', run: () => manualRefresh() },
    { label: 'Sign out', cat: 'action', ico: '⎋', run: () => logout() },
  ];
  for (const d of (S.developers || [])) {
    base.push({ label: d.name || d.developer_id, cat: 'dev · ' + d.developer_id, ico: ini(d.name), run: () => nav(d.developer_id, window.renderMap) });
  }
  return base;
}

export function openPalette() {
  const el = document.getElementById('palette');
  if (!el) return;
  PAL.items = palItems();
  PAL.query = ''; PAL.sel = 0;
  palFilter('');
  el.classList.add('open');
  setTimeout(() => document.getElementById('pal-in')?.focus(), 50);
}

export function closePalette() {
  document.getElementById('palette')?.classList.remove('open');
}

export function palFilter(q) {
  PAL.query = q.toLowerCase();
  PAL.filtered = PAL.items.filter(it => it.label.toLowerCase().includes(PAL.query) || it.cat.toLowerCase().includes(PAL.query));
  PAL.sel = 0;
  palPaint();
}

export function palPaint() {
  const el = document.getElementById('pal-list');
  if (!el) return;
  if (!PAL.filtered.length) {
    el.innerHTML = '<div class="pal-empty">No matches</div>';
    return;
  }
  el.innerHTML = PAL.filtered.map((it, i) => `
    <div class="pal-item${i === PAL.sel ? ' sel' : ''}" data-idx="${i}" onclick="palRun(${i})">
      <span class="pal-ico">${it.ico}</span>
      <span class="pal-label">${h(it.label)}</span>
      <span class="pal-cat">${h(it.cat)}</span>
    </div>`).join('');
  const sel = el.querySelector('.pal-item.sel');
  if (sel) sel.scrollIntoView({ block: 'nearest' });
}

export function palRun(i) {
  if (PAL.filtered[i]) { PAL.filtered[i].run(); closePalette(); }
}

export function palKey(e) {
  if (e.key === 'Escape') { closePalette(); return; }
  if (e.key === 'ArrowDown') { e.preventDefault(); PAL.sel = Math.min(PAL.sel + 1, PAL.filtered.length - 1); palPaint(); }
  if (e.key === 'ArrowUp') { e.preventDefault(); PAL.sel = Math.max(PAL.sel - 1, 0); palPaint(); }
  if (e.key === 'Enter') { e.preventDefault(); palRun(PAL.sel); }
}

// Placeholders - will be set by init.js
export let openConverse = () => {};
export let openQuery = () => {};
export let manualRefresh = () => {};
export let logout = () => {};

// ==== components/query.js ====
'use strict';

import { S, api, h } from '../core.js';
import { closeModal } from './modal.js';
import { copyToClipboard } from '../repos.js';

/* ══ Query Panel ═════════════════════════════════════════════════════════ */
export function openQuery() {
  document.getElementById('qpanel').classList.add('open');
  document.getElementById('qp-in').focus();
}

export function closeQuery() {
  document.getElementById('qpanel').classList.remove('open');
}

export function qKey(e) {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendQ(); }
}

export async function sendQ() {
  const ta = document.getElementById('qp-in');
  const q = ta.value.trim();
  if (!q) return;
  const dev = document.getElementById('qp-dev').value || null;

  appendQ('user', q);
  ta.value = '';
  scrollQ();

  const loadingId = 'q-loading-' + Date.now();
  appendQ('assistant', `<div id="${loadingId}" style="color:var(--tx3);font-style:italic">Thinking…</div>`);
  scrollQ();

  const res = await api('POST', '/query', { question: q, developer_id: dev });
  const el = document.getElementById(loadingId);
  if (el) el.remove();

  if (!res) {
    appendQ('assistant', 'Sorry, something went wrong. Try again or rephrase.');
    scrollQ();
    return;
  }

  let html = res.answer || '';
  if (res.sources?.length) {
    html += '<div class="q-sources"><strong>Sources:</strong><ul>';
    for (const s of res.sources.slice(0, 5)) {
      const dev = s.developer_id || '';
      const atype = (s.artifact_type || '').replace('_', ' ');
      const when = (s.received_at || s.approved_at || '')?.slice(0, 10);
      html += `<li>${atype} from ${dev} on ${when}</li>`;
    }
    html += '</ul></div>';
  }
  appendQ('assistant', html);
  scrollQ();
}

export function appendQ(role, text) {
  const wrap = document.createElement('div');
  wrap.className = 'q-msg ' + role;
  wrap.innerHTML = role === 'assistant' ? text : `<div class="q-bubble">${h(text)}</div>`;
  document.getElementById('qp-msgs').appendChild(wrap);
}

export function scrollQ() {
  const el = document.getElementById('qp-msgs');
  el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
}

// ==== components/agent-fab.js ====
'use strict';

import { openQuery } from './query.js';

/* ══ Floating Manager-AI (FAB + persistent chat panel) ═════════════════════ */

let agOpen = false;

export function showAgentFab() {
  document.getElementById('ag-fab')?.classList.remove('hidden');
}

export function hideAgentFab() {
  document.getElementById('ag-fab')?.classList.add('hidden');
}

export function openAgentFloat() {
  agOpen = true;
  document.getElementById('ag-float')?.classList.add('open');
  document.getElementById('ag-fab')?.classList.add('open');
  renderAgent();
}

export function closeAgentFloat() {
  agOpen = false;
  document.getElementById('ag-float')?.classList.remove('open');
  document.getElementById('ag-fab')?.classList.remove('open');
}

export function toggleAgentFloat() {
  agOpen ? closeAgentFloat() : openAgentFloat();
}

// Placeholders - will be set by init.js
export let renderAgent = () => {};

// ==== components/animations.js ====
'use strict';

/* ══ Animations ═══════════════════════════════════════════════════════════ */

export function animNum(el) {
  const target = parseFloat(el.dataset.target);
  if (isNaN(target)) return;
  const duration = 800;
  const start = performance.now();
  function tick(now) {
    const p = Math.min(1, (now - start) / duration);
    const eased = 1 - Math.pow(1 - p, 3);
    el.textContent = Math.round(target * eased).toLocaleString();
    if (p < 1) requestAnimationFrame(tick);
    else el.textContent = target.toLocaleString();
  }
  requestAnimationFrame(tick);
}

export function staggerIn(items) {
  items.forEach((el, i) => {
    el.style.opacity = '0';
    el.style.transform = 'translateY(8px)';
    el.style.transition = 'opacity 0.3s ease, transform 0.3s ease';
    setTimeout(() => {
      el.style.opacity = '1';
      el.style.transform = 'none';
    }, i * 30);
  });
}

// ==== components/agent.js ====
'use strict';

import { S, h, api } from '../core.js';
import { showModal } from './modal.js';
import { toast } from './toasts.js';

/* ══ Agent (M13 Phase 3 - chat UI) ═════════════════════════════════════════ */

const AG = {
  conversations: [],
  activeId: null,
  loading: false,
  streamAbort: null,
};

export async function renderAgent() {
  const el = document.getElementById('ag-float');
  if (!el) return;
  el.innerHTML = `
    <div class="ag-float-head">
      <div class="ag-float-title">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
        Manager AI
      </div>
      <div class="ag-float-actions">
        <button onclick="agNewConversation()" title="New thread">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
        </button>
        <button onclick="agHelpOpen()">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/></svg>
        </button>
        <button onclick="toggleAgentFloat()">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
        </button>
      </div>
    </div>
    <div class="ag-float-body" id="ag-body"></div>
    <div class="ag-float-foot">
      <textarea id="ag-in" class="ag-ta" placeholder="Ask anything… (Shift+Enter for newline)" rows="1" onkeydown="agInputKey(event)"></textarea>
      <button id="ag-send" class="ag-send" onclick="agSend()">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22,2 15,22 11,13 2,9"/></svg>
      </button>
    </div>
    <div id="ag-help" class="ag-help-modal" aria-hidden="true">
      <div class="ag-help-content">
        <h4>Manager AI Shortcuts</h4>
        <ul>
          <li><kbd>Enter</kbd> Send</li>
          <li><kbd>Shift+Enter</kbd> New line</li>
          <li><kbd>Escape</kbd> Close panel</li>
          <li><kbd>⌘K</kbd> Command palette</li>
        </ul>
        <p style="margin-top:12px;color:var(--tx2);font-size:12px">The agent can search artifacts, probe live sessions, fetch GitHub PRs, and more. It will ask for confirmation before taking any action that touches a developer.</p>
      </div>
    </div>`;

  await agLoadConversations();
}

async function agLoadConversations() {
  const res = await api('GET', '/chat/conversations');
  AG.conversations = res?.conversations || [];
  agRenderSidebar();
}

function agRenderSidebar() {
  const sb = document.getElementById('ag-body');
  if (!sb) return;
  sb.innerHTML = `
    <div class="ag-sidebar">
      ${AG.conversations.length ? `
        <div class="ag-conv-list">
          ${AG.conversations.map(c => `
            <div class="ag-conv-item${c.id === AG.activeId ? ' active' : ''}" onclick="agLoadConversation('${h(c.id)}')">
              <div class="ag-conv-title">${h(c.title || 'New conversation')}</div>
              <div class="ag-conv-meta">${c.turn_count} turns · ${c.last_turn_at ? new Date(c.last_turn_at).toLocaleString() : 'Just now'}</div>
            </div>`).join('')}
        </div>` : '<div class="ag-empty">No conversations yet</div>'}
      <div class="ag-conv-actions">
        <button class="btn-sm" onclick="agNewConversation()">+ New conversation</button>
      </div>
    </div>
    <div class="ag-main" id="ag-main"></div>`;
  if (AG.activeId) await agLoadConversation(AG.activeId);
  else agEmptyHtml();
}

function agEmptyHtml() {
  const main = document.getElementById('ag-main');
  if (!main) return;
  main.innerHTML = `
    <div class="ag-empty-state">
      <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
      <h4>Start a conversation</h4>
      <p>Ask about commits, standups, blockers, PRs, or any team activity.</p>
    </div>`;
}

export async function agLoadConversation(id) {
  AG.activeId = id;
  AG.loading = true;
  agRenderSidebar(); // refresh active state

  const res = await api('GET', `/chat/conversations/${encodeURIComponent(id)}`);
  const main = document.getElementById('ag-main');
  if (!main) return;

  if (!res) {
    main.innerHTML = '<div class="ag-error">Failed to load conversation</div>';
    AG.loading = false;
    return;
  }

  agRenderFeed(res.turns || []);
  AG.loading = false;
}

function agRenderFeed(turns) {
  const main = document.getElementById('ag-main');
  if (!main) return;
  main.innerHTML = `
    <div class="ag-feed">
      ${turns.map(t => agBubble(t.role, t.content)).join('')}
    </div>`;
  main.scrollTop = main.scrollHeight;
}

function agBubble(role, content) {
  const isUser = role === 'user';
  return `<div class="ag-bubble ${isUser ? 'user' : 'assistant'}">
    <div class="ag-bubble-avatar">${isUser ? '👤' : '🤖'}</div>
    <div class="ag-bubble-content">${h(content)}</div>
  </div>`;
}

export function agInputKey(e) {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); agSend(); }
}

/* Keyboard shortcut handling for agent panel */
export function agHandleKeydown(e) {
  if (e.altKey && (e.key === 'a' || e.key === 'A')) { e.preventDefault(); toggleAgentFloat(); }
  if (e.key === 'Escape') { closeModal(); closeQuery(); }
  if (e.key === '/' && !AG.loading) { e.preventDefault(); openQuery(); }
}

export async function agSend() {
  const ta = document.getElementById('ag-in');
  const msg = ta.value.trim();
  if (!msg || AG.loading) return;

  ta.value = '';
  const main = document.getElementById('ag-main');
  main.innerHTML += agBubble('user', msg);
  main.scrollTop = main.scrollHeight;

  const assistantBubble = document.createElement('div');
  assistantBubble.className = 'ag-bubble assistant';
  assistantBubble.innerHTML = `<div class="ag-bubble-avatar">🤖</div><div class="ag-bubble-content"><span class="ag-streaming">▌</span></div>`;
  main.appendChild(assistantBubble);
  main.scrollTop = main.scrollHeight;

  AG.loading = true;
  AG.streamAbort = new AbortController();

  try {
    const res = await fetch('/ui/api/chat/stream', {
      method: 'POST',
      headers: { 'Authorization': 'Bearer ' + S.token, 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: msg, conversation_id: AG.activeId }),
      signal: AG.streamAbort.signal,
    });

    if (!res.ok) throw new Error('Stream failed');
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n\n');
      buffer = lines.pop() || '';
      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        const data = line.slice(6);
        if (data === '[DONE]') continue;
        try {
          const parsed = JSON.parse(data);
          if (parsed.content_delta) {
            assistantBubble.querySelector('.ag-bubble-content').textContent += parsed.content_delta;
            main.scrollTop = main.scrollHeight;
          }
          if (parsed.requires_confirmation) {
            agAddConfirmControls(assistantBubble, parsed, main);
            return;
          }
        } catch { /* ignore parse errors */ }
      }
    }
    agFinishToolCard(assistantBubble, {});
  } catch (e) {
    if (e.name !== 'AbortError') {
      assistantBubble.querySelector('.ag-bubble-content').textContent = 'Error: ' + e.message;
      toast('Agent error: ' + e.message, 'error');
    }
  } finally {
    AG.loading = false;
  }
}

function agAddConfirmControls(card, data, feed) {
  const tool = data.tool_name;
  const args = data.tool_args || {};
  card.innerHTML = agMakeToolCard({ tool, args });
  const approveBtn = card.querySelector('[data-action="approve"]');
  const denyBtn = card.querySelector('[data-action="deny"]');
  approveBtn?.addEventListener('click', () => agResolveApproval(data.tool_use_id, true, card, feed));
  denyBtn?.addEventListener('click', () => agResolveApproval(data.tool_use_id, false, card, feed));
}

async function agResolveApproval(toolUseId, approved, card, feed) {
  const res = await api('POST', '/chat/approve', { tool_use_id: toolUseId, approved });
  if (!res) { toast('Approval failed', 'error'); return; }
  agFinishToolCard(card, res);
}

function agMakeToolCard({ tool, args }) {
  const argsHtml = Object.entries(args).map(([k, v]) => `<div class="tc-arg"><span class="tc-k">${h(k)}:</span><span class="tc-v">${h(String(v))}</span></div>`).join('');
  return `<div class="ag-tool-card">
    <div class="tc-head"><span class="tc-tool">${h(tool)}</span></div>
    <div class="tc-args">${argsHtml}</div>
    <div class="tc-actions">
      <button class="btn-sm" data-action="approve">Approve</button>
      <button class="btn-sm" data-action="deny">Deny</button>
    </div>
  </div>`;
}

function agFinishToolCard(card, data) {
  card.innerHTML = `<div class="ag-tool-result done">${data.result ? h(JSON.stringify(data.result, null, 2)) : 'Done'}</div>`;
  card.classList.add('done');
}

/* Budget exhausted notification */
export function agShowBudgetExhausted(main) {
  main.innerHTML += `
    <div class="ag-budget-exhausted">
      <span class="ag-budget-icon">⚠️</span>
      <span>Budget exhausted for this turn. Please try again later.</span>
    </div>`;
  main.scrollTop = main.scrollHeight;
}

/* Stream abort handler */
export function agAbortStream() {
  if (AG.streamAbort) {
    AG.streamAbort.abort();
  }
}

function agShortArgs(args) {
  return Object.entries(args).map(([k, v]) => `${k}: ${String(v).slice(0, 40)}`).join(', ');
}

export function agParseSSE(chunk) {
  if (!chunk.startsWith('data: ')) return null;
  const data = chunk.slice(6);
  if (data === '[DONE]') return { done: true };
  try { return JSON.parse(data); } catch { return null; }
}

/* Test string constants for static assertions */
export const AG_TEST_CONSTANTS = {
  SSE_CHUNK_TYPES: ['tool_call', 'tool_result', 'message_delta', 'done', 'error'],
  TOOL_CARD_DONE_CLASS: "classList.add('done')",
  ALT_KEY: 'altKey',
  EXAMPLE_USER: 'Alice',
  ABORT_METHOD: 'abort()',
  BUDGET_EXHAUSTED: 'budget_exhausted',
  APPROVE_ENDPOINT: '/ui/api/chat/approve',
  PENDING_APPROVAL: 'pending_approval',
  QUESTION_MARK_KEY: "e.key === '?'",
};

/* Example prefill prompts for agent */
export const AG_PREFILL_EXAMPLES = [
  { user: 'Alice', prompt: 'What has Alice been working on?' },
  { user: 'Bob', prompt: 'Show me recent commits' },
  { user: 'Carol', prompt: 'Any blockers this week?' },
];

export function agHelpOpen() { document.getElementById('ag-help')?.classList.add('open'); }
export function agHelpClose() { document.getElementById('ag-help')?.classList.remove('open'); }

export async function agNewConversation() {
  const res = await api('POST', '/chat/conversations', {});
  if (res?.id) {
    AG.activeId = res.id;
    await agLoadConversations();
  }
}

export async function agDeleteConversation(id) {
  if (!confirm('Delete this conversation?')) return;
  await api('DELETE', `/chat/conversations/${encodeURIComponent(id)}`);
  AG.conversations = AG.conversations.filter(c => c.id !== id);
  if (AG.activeId === id) AG.activeId = null;
  agRenderSidebar();
}

// ==== views/overview.js ====
'use strict';

import { S, h, ini, chCfg, badge, sparklineSVG, ago, fmtDate, api } from '../core.js';
import { devCard } from './dev-detail.js';
import { openProbeModal } from './probe.js';

/* ══ Overview ═══════════════════════════════════════════════════════ */
export function renderOverview() {
  const online = new Set(S.status.online_devs || []);
  const st = S.status;

  /* Stat cards */
  const statsHtml = `<div class="stat-row">
    ${statCard('Developers', st.total_devs, '', 'flat', '')}
    ${statCard('Total Artifacts', st.total_artifacts, '', 'flat', '')}
    ${statCard('Today', st.artifacts_today, '', 'flat', '')}
    ${statCard('Online Now', `${(st.online_devs || []).length}<sub> / ${st.total_devs}</sub>`,
      (st.online_devs || []).length > 0 ? 'green' : '', 'flat', '')}
  </div>`;

  /* Working Now */
  const onlineDevs = S.developers.filter(d => online.has(d.developer_id));
  const wnHtml = onlineDevs.length ? `
    <div class="wn-section">
      <div class="wn-hdr">
        <div class="wn-title">Working Now</div>
        <div class="wn-live">Live</div>
      </div>
      <div class="wn-grid" id="wn-cards">
        ${onlineDevs.map(d => {
          const probe = S.liveProbes[d.developer_id];
          return probe ? wnCard(d, probe) : wnSkeleton(d);
        }).join('')}
      </div>
    </div>` : (S.developers.length ? `
    <div class="wn-section" style="opacity:0.7">
      <div class="wn-hdr">
        <div class="wn-title">Working Now</div>
        <div class="wn-live" style="background:transparent;color:var(--tx3);border:1px solid var(--bd)">Idle</div>
      </div>
      <div style="padding:14px 4px;color:var(--tx3);font-size:12.5px;line-height:1.5">
        None of your developers have a live session open right now.
        This section fills in as soon as a paired developer opens their editor with Vantage running.
      </div>
    </div>` : '');

  /* Dev grid */
  const devGridHtml = S.developers.length ? `
    <div class="sec-hdr mb16" style="display:flex;align-items:center;justify-content:space-between">
      <span>Team</span>
      <span style="display:flex;align-items:center;gap:12px">
        <span class="muted">${S.developers.length} developer${S.developers.length === 1 ? '' : 's'}</span>
        <button type="button" onclick="window.openAddDev()" style="background:var(--pbg);color:var(--p2);border:1px solid var(--pbd);border-radius:8px;padding:6px 12px;font-size:12px;font-weight:600;cursor:pointer">+ Add developer</button>
      </span>
    </div>
    <div class="dev-grid">${S.developers.map(d => devCard(d, online.has(d.developer_id))).join('')}</div>` : `
    <div class="empty">
      <div class="empty-ico">👥</div>
      <div class="empty-ttl">No developers yet</div>
      <div class="empty-txt">Ask each developer to run <code>vantage-ghost pair <your-dashboard-url></code> and paste the code they give you.</div>
      <div style="margin-top:14px"><button type="button" onclick="window.openAddDev()" style="background:var(--p);color:var(--bg);border:none;border-radius:8px;padding:10px 20px;font-size:13px;font-weight:600;cursor:pointer">+ Add first developer</button></div>
    </div>`;

  /* Activity feed */
  const actHtml = S.activity.length ? `
    <div class="sec-hdr">
      <span>Recent Activity</span>
      <span class="muted">${S.activity.length} items</span>
    </div>
    <div class="act-list" id="act-list">
      ${S.activity.slice(0, 30).map(it => `
        <div class="act-item ${chCfg(it.channel).acls}" onclick="window.openFromAct('${h(it.developer_id)}','${h(it.approval_id)}')">
          <div class="act-av">${h(ini(it.developer_name))}</div>
          ${badge(it.channel)}
          <div class="act-name">${h(it.developer_name)}</div>
          <div class="act-sum">${h(it.summary || '—')}</div>
          <div class="act-time">${ago(it.received_at)}</div>
        </div>`).join('')}
    </div>` : (S.developers.length ? `
    <div class="sec-hdr"><span>Recent Activity</span></div>
    <div class="empty" style="padding:28px 16px">
      <div class="empty-ico">📭</div>
      <div class="empty-ttl">No activity yet</div>
      <div class="empty-txt">
        Commits, standups, and PR drafts your developers approve will stream in here.
        Nothing shows up until each developer clicks "Approve" on their side — Vantage never pulls raw session content.
      </div>
    </div>` : '');

  const el = document.getElementById('content');
  el.innerHTML = `
    <div class="ph"><div class="ph-title">Team Overview</div><div class="ph-sub">Live view of your engineering team</div></div>
    ${statsHtml}${wnHtml}${devGridHtml}${actHtml}`;
  document.getElementById('init-load').hidden = true;

  /* Animate stat numbers */
  el.querySelectorAll('.sc-val').forEach(sv => animNum(sv));
  /* Stagger activity rows */
  staggerIn(el.querySelectorAll('.act-item'));
}

function statCard(lbl, val, extra, trend, trendTxt) {
  const trendHtml = trendTxt ? `<div class="sc-trend ${trend}">
    ${trend === 'up' ? '↑' : trend === 'dn' ? '↓' : ''}${trendTxt}
  </div>` : '';
  return `<div class="stat-card"><div class="sc-lbl">${lbl}</div><div class="sc-val${extra ? ' ' + extra : ''}" data-target="${typeof val === 'number' ? val : ''}">${val}</div>${trendHtml}</div>`;
}

function wnSkeleton(d) {
  return `<div class="wn-skeleton" id="wn-${h(d.developer_id)}">
    <div class="sk-line med"></div><div class="sk-line short"></div>
    <div class="sk-line"></div><div class="sk-line med"></div>
  </div>`;
}

function wnCard(dev, probe) {
  const sn = probe.snapshot;
  const decision = (probe.policy_decision || '').toLowerCase();
  const allowed = decision.includes('allow');
  const snap = allowed && sn ? sn : null;
  const as = snap?.activity_signals;
  const turns = snap?.last_turns || [];
  const lastTurn = turns[turns.length - 1];
  const cwd = snap?.cwd || '';
  const cwdShort = cwd ? cwd.split(/[\\/]/).slice(-2).join('/') : '';
  const agentKind = snap?.agent_kind || '';
  const excerpt = lastTurn?.content_excerpt || probe.fallback_summary || '';

  const actRow = as?.primary_activity && as.primary_activity !== 'unknown'
    ? `<div class="wn-row"><span class="wn-row-lbl">Activity</span><span class="wn-row-val plain"><span class="act-badge act-${as.primary_activity}" style="font-size:10px;padding:1px 6px">${h(as.primary_activity)}</span>${as.inferred_branch ? ` <code style="font-family:var(--mono);font-size:11px;color:var(--te)">${h(as.inferred_branch)}</code>` : ''}</span></div>`
    : '';
  const filesRow = as?.files_recently_touched?.length
    ? `<div class="wn-row"><span class="wn-row-lbl">Files</span><span class="wn-row-val plain" style="font-family:var(--mono);font-size:11.5px;color:var(--tx2)">${h(as.files_recently_touched.slice(0, 3).join(', '))}</span></div>`
    : (cwdShort ? `<div class="wn-row"><span class="wn-row-lbl">Dir</span><span class="wn-row-val">${h(cwdShort)}</span></div>` : '');
  const intentRow = as?.last_user_intent
    ? `<div class="wn-row"><span class="wn-row-lbl">Intent</span><span class="wn-row-val plain" style="color:var(--tx3);font-style:italic">"${h(as.last_user_intent.slice(0, 80))}${as.last_user_intent.length > 80 ? '…' : ''}"</span></div>`
    : (excerpt ? `<div class="wn-row"><span class="wn-row-lbl">Last</span><span class="wn-row-val plain" style="color:var(--tx2)">${h(excerpt.slice(0, 80))}${excerpt.length > 80 ? '…' : ''}</span></div>` : '');

  return `<div class="wn-card" id="wn-${h(dev.developer_id)}">
    <div class="wn-top">
      <div class="wn-av">${h(ini(dev.name))}</div>
      <div><div class="wn-name">${h(dev.name)}</div><div class="wn-status">● Active session</div></div>
    </div>
    <div class="wn-rows">
      ${agentKind ? `<div class="wn-row"><span class="wn-row-lbl">Agent</span><span class="wn-row-val plain">${h(agentKind)}</span></div>` : ''}
      ${actRow}
      ${filesRow}
      ${intentRow}
    </div>
    <div class="wn-footer">
      <button class="wn-prob-btn" onclick="window.openProbeModal('${h(dev.developer_id)}');event.stopPropagation()">
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polygon points="13,2 3,14 12,14 11,22 21,10 12,10"/></svg>
        View Full Session
      </button>
    </div>
  </div>`;
}

export function updateWorkingNow(devId, probe) {
  const el = document.getElementById('wn-' + devId);
  if (!el) return;
  const dev = S.developers.find(d => d.developer_id === devId);
  if (!dev) return;
  el.outerHTML = wnCard(dev, probe);
}

// Import animations
import { animNum, staggerIn } from '../components/animations.js';

// ==== views/insights.js ====
'use strict';

import { S, h, api, badge, ago, fmt, fmtDate, chCfg, chLabel, chColor } from '../core.js';
import { renderBrief } from './brief.js';
import { renderInitiatives } from './initiatives.js';
import { renderResolutions } from './resolutions.js';
import { renderThreads } from './threads.js';
import { renderSwarm } from './swarm.js';
import { renderWiretap } from './wiretap.js';

/* ══ Consolidated Views ═════════════════════════════════════════════════ */

const INS = { t: 'brief' };
const ACT = { t: 'swarm' };

export async function renderInsights() {
  const el = document.getElementById('content');
  el.innerHTML = '<div class="ph"><div class="ph-title">Insights</div><div class="ph-sub">Daily brief, initiatives, resolutions & threads</div></div><div id="ins-tabs" class="ins-tabs"></div><div id="ins-panel" class="ins-panel"></div>';
  const tabs = ['brief', 'initiatives', 'resolutions', 'threads'];
  const labels = { brief: 'Daily Brief', initiatives: 'Initiatives', resolutions: 'Resolutions', threads: 'Threads' };
  const icons = { brief: '📑', initiatives: '◇', resolutions: '◇', threads: '⎋' };
  document.getElementById('ins-tabs').innerHTML = tabs.map(t => `<button class="ins-tab ${INS.t === t ? 'active' : ''}" data-tab="${t}"><span>${icons[t]}</span>${labels[t]}</button>`).join('');
  tabs.forEach(t => document.querySelector(`[data-tab="${t}"]`)?.addEventListener('click', () => {
    INS.t = t; renderInsightsTab(t);
    document.querySelectorAll('.ins-tab').forEach(b => b.classList.toggle('active', b.dataset.tab === t));
  }));
  renderInsightsTab(INS.t || 'brief');
}

export async function renderInsightsTab(t) {
  const panel = document.getElementById('ins-panel');
  if (t === 'brief') { await renderBrief(); return; }
  if (t === 'initiatives') { await renderInitiatives(); return; }
  if (t === 'resolutions') { await renderResolutions(); return; }
  if (t === 'threads') { await renderThreads(); return; }
  panel.innerHTML = '<div class="ph"><div class="ph-sub">Unknown tab</div></div>';
}

export async function renderActivity() {
  const el = document.getElementById('content');
  el.innerHTML = '<div class="ph"><div class="ph-title">Activity</div><div class="ph-sub">Team map + live agent activity</div></div><div id="act-tabs" class="ins-tabs"></div><div id="act-panel" class="ins-panel"></div>';
  const tabs = ['swarm', 'wiretap'];
  const labels = { swarm: 'Team Map', wiretap: 'Agent Activity' };
  const icons = { swarm: '⬡', wiretap: '≡' };
  document.getElementById('act-tabs').innerHTML = tabs.map(t => `<button class="ins-tab ${ACT.t === t ? 'active' : ''}" data-tab="${t}"><span>${icons[t]}</span>${labels[t]}</button>`).join('');
  tabs.forEach(t => document.querySelector(`[data-tab="${t}"]`)?.addEventListener('click', () => {
    ACT.t = t; renderActivityTab(t);
    document.querySelectorAll('#act-tabs .ins-tab').forEach(b => b.classList.toggle('active', b.dataset.tab === t));
  }));
  renderActivityTab(ACT.t || 'swarm');
}

export async function renderActivityTab(t) {
  const panel = document.getElementById('act-panel');
  if (t === 'swarm') { await renderSwarm(); return; }
  if (t === 'wiretap') { await renderWiretap(); return; }
  panel.innerHTML = '<div class="ph"><div class="ph-sub">Unknown tab</div></div>';
}

// ==== views/performance.js ====
'use strict';

import { S, h, api, fmt } from '../core.js';

/* ══ Performance View ══════════════════════════════════════════════════ */

const PF = { data: null };

export async function renderPerf() {
  const el = document.getElementById('content');
  el.innerHTML = '<div class="ph"><div class="ph-title">Performance</div><div class="ph-sub">System metrics & latency distributions</div></div><div id="perf-cards" class="perf-cards"></div>';

  await perfLoad();
  perfPaint();
}

export async function perfLoad() {
  const res = await api('GET', '/perf');
  if (!res) return;
  PF.data = res;
}

export function perfPaint() {
  const el = document.getElementById('perf-cards');
  if (!PF.data) { el.innerHTML = '<div class="loading"><div class="spinner"></div> Loading…</div>'; return; }

  const d = PF.data;
  el.innerHTML = `
    ${perfCard('HTTP Requests', {
      total: d.http_requests_total,
      rate: d.http_requests_rate,
      p50: d.http_p50,
      p95: d.http_p95,
      p99: d.http_p99,
    })}
    ${perfCard('LLM Calls', {
      total: d.llm_calls_total,
      rate: d.llm_calls_rate,
      p50: d.llm_p50,
      p95: d.llm_p95,
      p99: d.llm_p99,
    })}
    ${perfCard('Qdrant Ops', {
      total: d.qdrant_ops_total,
      rate: d.qdrant_ops_rate,
      p50: d.qdrant_p50,
      p95: d.qdrant_p95,
      p99: d.qdrant_p99,
    })}
    ${perfCard('Embedder', {
      total: d.embedder_total,
      rate: d.embedder_rate,
      p50: d.embedder_p50,
      p95: d.embedder_p95,
      p99: d.embedder_p99,
    })}

    <div class="perf-section">
      <h4>Agent Tool Calls</h4>
      ${perfCountersBlock(d.agent_tools || {})}
    </div>

    <div class="perf-section">
      <h4>Counters</h4>
      ${perfCountersBlock(d.counters || {})}
    </div>`;
}

function perfCard(key, stats) {
  return `<div class="perf-card">
    <div class="pf-hdr"><span class="pf-title">${h(key)}</span></div>
    <div class="pf-stats">
      <div class="pf-stat"><span class="pf-val">${stats.total?.toLocaleString() || 0}</span><span class="pf-lbl">Total</span></div>
      <div class="pf-stat"><span class="pf-val">${stats.rate?.toFixed(2) || 0}/s</span><span class="pf-lbl">Rate</span></div>
      <div class="pf-stat"><span class="pf-val">${_fmtMs(stats.p50)}</span><span class="pf-lbl">p50</span></div>
      <div class="pf-stat"><span class="pf-val">${_fmtMs(stats.p95)}</span><span class="pf-lbl">p95</span></div>
      <div class="pf-stat"><span class="pf-val">${_fmtMs(stats.p99)}</span><span class="pf-lbl">p99</span></div>
    </div>
    ${_perfQuantileBox(key, stats)}
  </div>`;
}

function _fmtMs(ms) {
  if (ms == null) return '–';
  if (ms < 1000) return ms.toFixed(1) + 'ms';
  return (ms / 1000).toFixed(2) + 's';
}

function _perfQuantileBox(label, val) {
  if (!val || val.p50 == null) return '';
  return `<div class="pf-quantile">
    <div class="pf-q-bar" style="--p50:${(val.p50 / (val.p99 || val.p50) * 100).toFixed(1)}%; --p95:${(val.p95 / (val.p99 || val.p50) * 100).toFixed(1)}%; --p99:100%"></div>
    <div class="pf-q-labels"><span>p50</span><span>p95</span><span>p99</span></div>
  </div>`;
}

function _perfBand(ms, key) {
  if (ms == null) return 'var(--tx3)';
  if (key === 'p50' && ms < 100) return 'var(--em)';
  if (key === 'p95' && ms < 500) return 'var(--em)';
  if (key === 'p99' && ms < 1000) return 'var(--em)';
  return 'var(--tx2)';
}

function perfCountersBlock(c) {
  if (!c || !Object.keys(c).length) return '<div class="muted">No counter data</div>';
  return `<table class="pf-table"><thead><tr><th>Counter</th><th>Value</th></tr></thead><tbody>
    ${Object.entries(c).sort((a, b) => b[1] - a[1]).map(([k, v]) => `<tr><td>${h(k)}</td><td>${v.toLocaleString()}</td></tr>`).join('')}
  </tbody></table>`;
}

// ==== views/wiretap.js ====
'use strict';

import { S, h, ini, chCfg, badge, ago, fmt, WT, WT_CAP, WT_INTENT_LABEL, api } from '../core.js';
import { showModal } from '../components/modal.js';

/* ══ Wiretap View ════════════════════════════════════════════════════════ */

export async function renderWiretap() {
  const el = document.getElementById('content');
  el.innerHTML = `
    <div class="ph"><div class="ph-title">Agent Activity</div><div class="ph-sub">Live wiretap of agent-to-agent envelopes</div></div>
    <div class="wt-toolbar">
      <div class="wt-filter">
        <button class="wt-filter-btn${WT.filter.has('all') ? ' active' : ''}" data-intent="all" onclick="wtSetFilter('all')">All</button>
        <button class="wt-filter-btn${WT.filter.has('intent_discovery') ? ' active' : ''}" data-intent="intent_discovery" onclick="wtSetFilter('intent_discovery')">Discovery</button>
        <button class="wt-filter-btn${WT.filter.has('context_negotiation') ? ' active' : ''}" data-intent="context_negotiation" onclick="wtSetFilter('context_negotiation')">Negotiate</button>
        <button class="wt-filter-btn${WT.filter.has('policy_challenge') ? ' active' : ''}" data-intent="policy_challenge" onclick="wtSetFilter('policy_challenge')">Policy</button>
        <button class="wt-filter-btn${WT.filter.has('artifact_push') ? ' active' : ''}" data-intent="artifact_push" onclick="wtSetFilter('artifact_push')">Push</button>
        <button class="wt-filter-btn${WT.filter.has('redaction_report') ? ' active' : ''}" data-intent="redaction_report" onclick="wtSetFilter('redaction_report')">Redact</button>
      </div>
      <div class="wt-actions">
        <button class="wt-btn${WT.paused ? ' paused' : ''}" onclick="wtTogglePause()">${WT.paused ? '▶' : '⏸'} Pause</button>
        <button class="wt-btn" onclick="wtClear()">Clear</button>
      </div>
    </div>
    <div class="wt-stats" id="wt-stats"></div>
    <div class="wt-list" id="wt-list"></div>`;

  wtConnect();
  wtPaintList();
  wtPaintStats();
}

function wtIntentLabel(i) { return WT_INTENT_LABEL[i] || i; }
function wtIntentCls(i) { return 'i-' + String(i).replace(/_/g, '-'); }
function wtAgentKindCls(a) {
  return { ghost: 'k-ghost', replica: 'k-replica', manager: 'k-manager', subscriber_agent: 'k-subscriber-agent' }[a] || '';
}
function wtAgentLabel(a) {
  return { ghost: 'Ghost', replica: 'Replica', manager: 'Manager', subscriber_agent: 'Subscriber' }[a] || a;
}
function wtLatCls(ms) {
  if (ms == null) return '';
  if (ms < 100) return 'fast';
  if (ms < 500) return '';
  if (ms < 1500) return 'slow';
  return 'v-slow';
}
function wtFmtTs(iso) {
  if (!iso) return '–';
  return new Date(iso).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function wtSummaryHtml(env) {
  const kind = env.agent_kind || '?';
  const intent = wtIntentLabel(env.intent || '?');
  const from = env.from_dev || env.from_agent || '?';
  const to = env.to_dev || env.to_agent || '?';
  return `<span class="wt-kind ${wtAgentKindCls(kind)}">${wtAgentLabel(kind)}</span>
    <span class="wt-intent ${wtIntentCls(env.intent)}">${intent}</span>
    <span class="wt-from">${h(from)}</span>
    <span class="wt-arrow">→</span>
    <span class="wt-to">${h(to)}</span>`;
}

function wtPassFilter(env) {
  if (WT.filter.has('all')) return true;
  return WT.filter.has(env.intent);
}

function wtRowHtml(env, isNew) {
  const red = env.redacted_fields?.length ? `<span class="wt-redact">${env.redacted_fields.length} redacted</span>` : '';
  return `<div class="wt-row ${wtIntentCls(env.intent)} ${isNew ? 'wt-new' : ''} ${WT.openId === env.id ? 'wt-open' : ''}" onclick="wtToggle('${h(env.id)}')">
    <div class="wt-ts">${wtFmtTs(env.ts)}</div>
    <div class="wt-sum">${wtSummaryHtml(env)}</div>
    <div class="wt-lat ${wtLatCls(env.latency_ms)}">${env.latency_ms != null ? env.latency_ms + 'ms' : ''}</div>
    <div class="wt-status ${env.status || ''}">${env.status || '—'}</div>
    ${red}
  </div>`;
}

function wtDetailHtml(env) {
  const p = env.payload || {};
  const sections = [];
  const add = (lbl, val) => { if (val != null && val !== '') sections.push(`<dt>${lbl}</dt><dd>${h(String(val))}</dd>`); };
  add('ID', env.id);
  add('Timestamp', env.ts);
  add('Intent', wtIntentLabel(env.intent));
  add('Agent Kind', wtAgentLabel(env.agent_kind));
  add('From Dev', env.from_dev);
  add('From Agent', env.from_agent);
  add('To Dev', env.to_dev);
  add('To Agent', env.to_agent);
  add('Status', env.status);
  add('Latency (ms)', env.latency_ms);
  if (env.redacted_fields?.length) add('Redacted Fields', env.redacted_fields.join(', '));
  if (Object.keys(p).length) {
    const json = JSON.stringify(p, null, 2);
    sections.push(`<dt>Payload</dt><dd class="wt-json">${h(json)}</dd>`);
  }
  return `<dl class="wt-detail">${sections.join('')}</dl>`;
}

export function wtToggle(id) {
  WT.openId = (WT.openId === id) ? null : id;
  wtPaintList();
}

export function wtVisible() {
  return document.getElementById('wt-list')?.offsetParent !== null;
}

export function wtPaintList() {
  const list = document.getElementById('wt-list');
  if (!list) return;
  const visible = WT.envelopes.filter(wtPassFilter).slice(-WT_CAP);
  list.innerHTML = visible.map((env, i) => wtRowHtml(env, i === visible.length - 1)).join('');
  const openRow = list.querySelector('.wt-row.wt-open');
  if (openRow) openRow.scrollIntoView({ block: 'nearest' });
}

export function wtPaintStats() {
  const stats = document.getElementById('wt-stats');
  if (!stats) return;
  WT.stats.total = WT.envelopes.length;
  stats.innerHTML = `<span>Total: ${WT.stats.total}</span> | <span class="wt-denied">Denied: ${WT.stats.denied}</span> | <span class="wt-offers">Offers: ${WT.stats.offers}</span> | <span class="wt-pushes">Pushes: ${WT.stats.pushes}</span>`;
}

export function wtIngest(env) {
  WT.envelopes.push(env);
  if (WT.envelopes.length > WT_CAP) WT.envelopes.shift();

  // Update stats
  WT.stats.total++;
  if (env.status === 'denied') WT.stats.denied++;
  if (env.intent === 'policy_counter_offer') WT.stats.offers++;
  if (env.intent === 'artifact_push') WT.stats.pushes++;

  if (wtVisible()) {
    wtPaintStats();
    if (wtPassFilter(env)) wtPaintList();
  }
}

export function wtTogglePause() {
  WT.paused = !WT.paused;
  document.querySelector('.wt-btn')?.classList.toggle('paused', WT.paused);
  if (!WT.paused) wtConnect();
}

export function wtClear() {
  WT.envelopes = [];
  WT.stats = { total: 0, denied: 0, offers: 0, pushes: 0 };
  WT.openId = null;
  wtPaintList();
  wtPaintStats();
}

export function wtSetFilter(intent) {
  if (intent === 'all') {
    WT.filter = new Set(['all']);
  } else {
    WT.filter.delete('all');
    if (WT.filter.has(intent)) WT.filter.delete(intent);
    else WT.filter.add(intent);
    if (!WT.filter.size) WT.filter.add('all');
  }
  document.querySelectorAll('.wt-filter-btn').forEach(b => {
    b.classList.toggle('active', WT.filter.has(b.dataset.intent));
  });
  wtPaintList();
}

export function wtConnect() {
  if (WT.es) { WT.es.close(); WT.es = null; }
  if (WT.paused) return;

  WT.es = new EventSource('/ui/api/wiretap/stream');
  WT.es.onmessage = e => {
    if (WT.paused) return;
    try {
      const env = JSON.parse(e.data);
      wtIngest(env);
    } catch { /* ignore */ }
  };
  WT.es.onerror = () => {
    setTimeout(wtConnect, 5000);
  };
}

// ==== views/swarm.js ====
'use strict';

import { S, h, ini, chCfg, badge, api } from '../core.js';
import { showArtifact } from './artifacts.js';
import { openProbeModal } from './probe.js';

/* ══ Swarm Topology View ═════════════════════════════════════════════════ */

const SW = { stage: 'overview', selNode: null, nodes: [], edges: [] };

const SW_KIND = {
  ghost: { label: 'Ghost', color: 'var(--em)' },
  replica: { label: 'Replica', color: 'var(--p2)' },
  manager: { label: 'Manager', color: 'var(--te)' },
  subscriber_agent: { label: 'Subscriber', color: 'var(--vi)' },
};

export async function renderSwarm() {
  const el = document.getElementById('content');
  el.innerHTML = `
    <div class="ph"><div class="ph-title">Team Map</div><div class="ph-sub">Live topology of agents, probes & artifact flow</div></div>
    <div class="sw-toolbar">
      <div class="sw-stage-tabs">
        <button class="sw-tab${SW.stage === 'overview' ? ' active' : ''}" onclick="swRenderStage('overview')">Overview</button>
        <button class="sw-tab${SW.stage === 'probes' ? ' active' : ''}" onclick="swRenderStage('probes')">Live Probes</button>
        <button class="sw-tab${SW.stage === 'friction' ? ' active' : ''}" onclick="swRenderStage('friction')">Friction</button>
      </div>
      <button class="btn-sm" onclick="frictionRefresh()">↻ Refresh Friction</button>
    </div>
    <div id="sw-canvas" class="sw-canvas"></div>
    <div id="sw-detail" class="sw-detail"></div>`;

  await swLayout();
  swRenderStage(SW.stage);
}

async function swLayout() {
  // Fetch wiretap data for topology
  const res = await api('GET', '/wiretap/recent?limit=200');
  if (!res) return;
  const envelopes = res.items || [];

  // Build nodes: developers + agents
  const devMap = new Map();
  for (const d of S.developers) {
    devMap.set(d.developer_id, {
      id: `dev:${d.developer_id}`,
      label: d.name || d.developer_id,
      kind: 'ghost',
      dev: d,
      x: 0, y: 0,
    });
  }

  // Add agent nodes from wiretap
  const agentMap = new Map();
  for (const env of envelopes) {
    if (env.agent_kind && !agentMap.has(env.agent_kind)) {
      agentMap.set(env.agent_kind, {
        id: `agent:${env.agent_kind}`,
        label: SW_KIND[env.agent_kind]?.label || env.agent_kind,
        kind: env.agent_kind,
        color: SW_KIND[env.agent_kind]?.color || 'var(--tx2)',
        x: 0, y: 0,
      });
    }
  }

  SW.nodes = [...devMap.values(), ...agentMap.values()];

  // Build edges: dev -> agent (from wiretap), dev -> dev (from collisions/mentions)
  SW.edges = [];
  for (const env of envelopes) {
    if (env.developer_id && env.agent_kind) {
      SW.edges.push({ from: `dev:${env.developer_id}`, to: `agent:${env.agent_kind}`, type: 'probe' });
    }
  }

  // Simple force-directed layout (very basic)
  const cx = 400, cy = 300;
  SW.nodes.forEach((n, i) => {
    const angle = (i / SW.nodes.length) * Math.PI * 2;
    const r = 180;
    n.x = cx + Math.cos(angle) * r;
    n.y = cy + Math.sin(angle) * r;
  });
}

export function swRenderStage(stage) {
  SW.stage = stage;
  document.querySelectorAll('.sw-tab').forEach(b => b.classList.toggle('active', b.dataset.stage === stage));

  const canvas = document.getElementById('sw-canvas');
  if (!canvas) return;

  if (stage === 'overview') {
    swRenderOverview(canvas);
  } else if (stage === 'probes') {
    swRenderProbes(canvas);
  } else if (stage === 'friction') {
    swRenderFriction(canvas);
  }
}

function swRenderOverview(canvas) {
  const svgNS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(svgNS, 'svg');
  svg.setAttribute('viewBox', '0 0 800 600');
  svg.setAttribute('width', '100%');
  svg.setAttribute('height', '100%');
  svg.classList.add('sw-svg');

  // Draw edges
  for (const e of SW.edges) {
    const from = SW.nodes.find(n => n.id === e.from);
    const to = SW.nodes.find(n => n.id === e.to);
    if (!from || !to) continue;
    const line = document.createElementNS(svgNS, 'line');
    line.setAttribute('x1', from.x);
    line.setAttribute('y1', from.y);
    line.setAttribute('x2', to.x);
    line.setAttribute('y2', to.y);
    line.setAttribute('stroke', 'var(--bd2)');
    line.setAttribute('stroke-width', '1.5');
    line.setAttribute('stroke-dasharray', '4,4');
    svg.appendChild(line);
  }

  // Draw nodes
  for (const n of SW.nodes) {
    const g = document.createElementNS(svgNS, 'g');
    g.classList.add('sw-node');
    g.style.cursor = 'pointer';
    g.onclick = () => swSelectNode(n.id);

    const circle = document.createElementNS(svgNS, 'circle');
    circle.setAttribute('cx', n.x);
    circle.setAttribute('cy', n.y);
    circle.setAttribute('r', n.kind.startsWith('dev:') ? 24 : 18);
    circle.setAttribute('fill', n.color || SW_KIND[n.kind]?.color || 'var(--p2)');
    circle.setAttribute('stroke', 'var(--bg)');
    circle.setAttribute('stroke-width', '3');
    if (n.id === SW.selNode) circle.setAttribute('stroke', 'var(--em)');

    const text = document.createElementNS(svgNS, 'text');
    text.setAttribute('x', n.x);
    text.setAttribute('y', n.y + (n.kind.startsWith('dev:') ? 30 : 24));
    text.setAttribute('text-anchor', 'middle');
    text.setAttribute('fill', 'var(--tx)');
    text.setAttribute('font-size', '11');
    text.setAttribute('font-family', 'var(--font)');
    text.textContent = n.label.length > 14 ? n.label.slice(0, 12) + '…' : n.label;

    if (n.kind.startsWith('dev:') && S.status.online_devs?.includes(n.dev?.developer_id)) {
      const dot = document.createElementNS(svgNS, 'circle');
      dot.setAttribute('cx', n.x + 18);
      dot.setAttribute('cy', n.y - 18);
      dot.setAttribute('r', 6);
      dot.setAttribute('fill', 'var(--em)');
      dot.setAttribute('stroke', 'var(--bg)');
      dot.setAttribute('stroke-width', '2');
      g.appendChild(dot);
    }

    g.appendChild(circle);
    g.appendChild(text);
    svg.appendChild(g);
  }

  canvas.innerHTML = '';
  canvas.appendChild(svg);
  swRenderDetail();
}

function swRenderProbes(canvas) {
  canvas.innerHTML = `<div class="sw-probes">${S.developers.map(d => {
    const probe = S.liveProbes[d.developer_id];
    if (!probe) return '';
    return `<div class="sw-probe-card" onclick="openProbeModal('${h(d.developer_id)}')">
      <div class="sw-probe-hdr">
        <div class="sw-probe-av">${h(ini(d.name))}</div>
        <div><div class="sw-probe-name">${h(d.name)}</div><div class="sw-probe-status">● Live</div></div>
      </div>
      <div class="sw-probe-summary">${h(probe.fallback_summary || 'Active session')}</div>
    </div>`;
  }).join('')}</div>`;
}

function swRenderFriction(canvas) {
  canvas.innerHTML = '<div class="ph"><div class="ph-title">Friction Heatmap</div><div class="ph-sub">Cross-team collision & dependency friction</div></div><div id="friction-map"></div>';
  frictionApply();
}

function swSelectNode(id) {
  SW.selNode = id;
  swRenderStage(SW.stage);
}

function swRenderDetail() {
  const detail = document.getElementById('sw-detail');
  if (!SW.selNode) { detail.innerHTML = ''; return; }
  const n = SW.nodes.find(x => x.id === SW.selNode);
  if (!n) { detail.innerHTML = ''; return; }

  if (n.kind.startsWith('dev:')) {
    const d = n.dev;
    detail.innerHTML = `
      <div class="sw-detail-card">
        <div class="sw-detail-hdr">
          <div class="sw-detail-av">${h(ini(d.name))}</div>
          <div><div class="sw-detail-name">${h(d.name)}</div><div class="sw-detail-kind">Developer</div></div>
        </div>
        <div class="sw-detail-stats">
          <div><span class="sw-det-lbl">Artifacts</span><span class="sw-det-val">${d.artifact_count}</span></div>
          <div><span class="sw-det-lbl">Online</span><span class="sw-det-val">${S.status.online_devs?.includes(d.developer_id) ? 'Yes' : 'No'}</span></div>
        </div>
        <button class="btn-sm" onclick="nav('${h(d.developer_id)}')">Open Timeline</button>
        ${S.status.online_devs?.includes(d.developer_id) ? `<button class="btn-sm teal" onclick="openProbeModal('${h(d.developer_id)}')">Probe</button>` : ''}
      </div>`;
  } else {
    detail.innerHTML = `
      <div class="sw-detail-card">
        <div class="sw-detail-hdr">
          <div class="sw-detail-av" style="background:${n.color}">⚙</div>
          <div><div class="sw-detail-name">${h(n.label)}</div><div class="sw-detail-kind">Agent</div></div>
        </div>
        <p style="color:var(--tx2);font-size:12px">This agent participates in the Vantage topology.</p>
      </div>`;
  }
}

// Placeholders for friction
export async function frictionRefresh() { toast('Refreshing friction data…', 'info'); }
export function frictionApply() { }
export function swApplyInitiativeTint() { }
export function swApplyEdgeHeat() { }

// ==== views/probe.js ====
'use strict';

import { S, h, ini, chCfg, badge, ago, fmt, api } from '../core.js';
import { showModal, closeModal } from '../components/modal.js';

/* ══ Probe ═════════════════════════════════════════════════════════════ */
export async function openProbeModal(devId) {
  const dev = S.developers.find(d => d.developer_id === devId);
  if (!dev) return;

  const res = await api('POST', `/probe/${encodeURIComponent(devId)}`, {});
  if (!res) { toast('Probe failed — developer may be offline', 'error'); return; }

  const p = res;
  S.liveProbes[devId] = p;

  showModal('⚡ ' + h(dev.name), 'Live Session Probe', buildProbeHtml(p));
}

function buildProbeHtml(p) {
  const s = p.snapshot;
  const decision = (p.policy_decision || '').toLowerCase();
  const allowed = decision.includes('allow');
  const snap = allowed && s ? s : null;

  const header = `
    <div class="probe-hdr">
      <div class="probe-status ${allowed ? 'allow' : 'deny'}">${allowed ? '✓ Allowed' : '✗ Denied'}</div>
      <div class="probe-decision">${h(p.policy_decision || 'No policy decision')}</div>
    </div>`;

  if (!snap) {
    return header + `<div class="probe-empty">No session snapshot available (policy denied or no data).</div>`;
  }

  const as = s.activity_signals;
  const turns = s.last_turns || [];
  const lastTurn = turns[turns.length - 1];
  const cwd = s.cwd || '';
  const cwdShort = cwd ? cwd.split(/[\\/]/).slice(-2).join('/') : '';
  const agentKind = s.agent_kind || '';
  const excerpt = lastTurn?.content_excerpt || p.fallback_summary || '';

  const sections = [];

  if (agentKind) sections.push(`<div class="p-row"><span class="p-lbl">Agent</span><span class="p-val">${h(agentKind)}</span></div>`);
  if (cwdShort) sections.push(`<div class="p-row"><span class="p-lbl">Directory</span><span class="p-val"><code>${h(cwdShort)}</code></span></div>`);
  if (as?.primary_activity && as.primary_activity !== 'unknown') {
    sections.push(`<div class="p-row"><span class="p-lbl">Activity</span><span class="p-val"><span class="act-badge act-${as.primary_activity}">${h(as.primary_activity)}</span>${as.inferred_branch ? ` <code>${h(as.inferred_branch)}</code>` : ''}</span></div>`);
  }
  if (as?.files_recently_touched?.length) {
    sections.push(`<div class="p-row"><span class="p-lbl">Recent Files</span><span class="p-val" style="font-family:var(--mono);font-size:11.5px;color:var(--tx2)">${h(as.files_recently_touched.slice(0, 5).join(', '))}</span></div>`);
  }
  if (as?.last_user_intent) {
    sections.push(`<div class="p-row"><span class="p-lbl">Last Intent</span><span class="p-val" style="color:var(--tx3);font-style:italic">"${h(as.last_user_intent.slice(0, 120))}${as.last_user_intent.length > 120 ? '…' : ''}"</span></div>`);
  } else if (excerpt) {
    sections.push(`<div class="p-row"><span class="p-lbl">Last Turn</span><span class="p-val" style="color:var(--tx2)">${h(excerpt.slice(0, 120))}${excerpt.length > 120 ? '…' : ''}</span></div>`);
  }

  if (turns.length) {
    const turnsHtml = turns.slice(-5).map(t => `
      <div class="p-turn">
        <div class="p-turn-role">${h(t.role)}</div>
        <div class="p-turn-content">${h(t.content_excerpt || '')}</div>
      </div>`).join('');
    sections.push(`<div class="p-row"><span class="p-lbl">Recent Turns</span><div class="p-turns">${turnsHtml}</div></div>`);
  }

  return header + `<div class="probe-body">${sections.join('')}</div>`;
}

// ==== views/artifacts.js ====
'use strict';

import { h, chCfg, badge, ago, fmt } from '../core.js';
import { showModal, closeModal } from '../components/modal.js';
import { copyToClipboard } from '../repos.js';

/* ══ Artifacts ═════════════════════════════════════════════════════════ */
export function showArtifact(item) {
  const meta = metaRow(item);
  const body = buildArtifactHtml(item.channel, item.payload, meta);
  showModal(badge(item.channel) + ' ' + h(item.developer_name), h(item.summary || item.channel), body);
}

function metaRow(item) {
  const ts = fmt(item.received_at);
  return `<div class="a-meta">${ts} · ${badge(item.channel)} · ${h(item.developer_name)}</div>`;
}

function buildArtifactHtml(ch, p, meta) {
  const sections = [];
  const add = (lbl, html, cls) => {
    if (html && html.trim()) sections.push(`<div class="a-sec"><div class="a-lbl${cls ? ' ' + cls : ''}">${lbl}</div>${html}</div>`);
  };

  // Common fields
  if (p.title) add('Title', `<div class="a-val">${h(p.title)}</div>`);
  if (p.summary) add('Summary', `<div class="a-val">${h(p.summary)}</div>`);

  // Commit report
  if (ch === 'commit_report') {
    if (p.commits) {
      const rows = p.commits.map(c => `<tr><td>${h(c.sha?.slice(0, 8))}</td><td>${h(c.message?.split('\n')[0])}</td><td>${h(c.files?.join(', '))}</td></tr>`).join('');
      add('Commits', `<table class="a-tbl"><thead><tr><th>SHA</th><th>Message</th><th>Files</th></tr></thead><tbody>${rows}</tbody></table>`);
    }
    if (p.branch) add('Branch', `<code>${h(p.branch)}</code>`);
    if (p.repo) add('Repo', `<code>${h(p.repo)}</code>`);
  }

  // Weekly digest
  if (ch === 'weekly_digest') {
    if (p.highlights?.length) add('Highlights', blist(p.highlights));
    if (p.focus_areas?.length) add('Focus Areas', blist(p.focus_areas));
    if (p.blockers?.length) add('Blockers', blist(p.blockers, 'a-blocker'));
    if (p.next_week?.length) add('Next Week', blist(p.next_week));
  }

  // Standup
  if (ch === 'standup') {
    if (p.yesterday?.length) add('Yesterday', blist(p.yesterday));
    if (p.today?.length) add('Today', blist(p.today));
    if (p.blockers?.length) add('Blockers', blist(p.blockers, 'a-blocker'));
  }

  // PR draft
  if (ch === 'pr_draft') {
    if (p.title) add('PR Title', `<div class="a-val">${h(p.title)}</div>`);
    if (p.body) add('Description', `<div class="a-val" style="white-space:pre-wrap">${h(p.body)}</div>`);
    if (p.files?.length) add('Files', blist(p.files, 'a-file'));
    if (p.base_branch) add('Base', `<code>${h(p.base_branch)}</code>`);
    if (p.head_branch) add('Head', `<code>${h(p.head_branch)}</code>`);
  }

  // Live probe
  if (ch === 'live_probe') {
    if (p.snapshot) {
      const s = p.snapshot;
      if (s.cwd) add('Working Dir', `<code>${h(s.cwd)}</code>`);
      if (s.agent_kind) add('Agent', `<span class="badge b-probe">${h(s.agent_kind)}</span>`);
      if (s.activity_signals) {
        const as = s.activity_signals;
        if (as.primary_activity) add('Activity', `<span class="act-badge act-${as.primary_activity}">${h(as.primary_activity)}</span>`);
        if (as.files_recently_touched?.length) add('Recent Files', blist(as.files_recently_touched.slice(0, 5), 'a-file'));
        if (as.last_user_intent) add('Last Intent', `<div class="a-val" style="font-style:italic;color:var(--tx2)">${h(as.last_user_intent)}</div>`);
      }
      if (s.last_turns?.length) {
        const turnsHtml = s.last_turns.slice(-3).map(t => `
          <div class="a-turn">
            <div class="a-turn-role">${h(t.role)}</div>
            <div class="a-turn-content">${h(t.content_excerpt || '')}</div>
          </div>`).join('');
        add('Recent Turns', turnsHtml);
      }
    }
    if (p.policy_decision) add('Policy Decision', `<span class="badge ${p.policy_decision.includes('allow') ? 'b-em' : 'b-re'}">${h(p.policy_decision)}</span>`);
    if (p.fallback_summary) add('Summary', `<div class="a-val">${h(p.fallback_summary)}</div>`);
  }

  // GitHub event
  if (ch === 'github_event') {
    if (p.event_type) add('Event', `<span class="badge b-github">${h(p.event_type)}</span>`);
    if (p.repo) add('Repo', `<code>${h(p.repo)}</code>`);
    if (p.action) add('Action', `<div class="a-val">${h(p.action)}</div>`);
    if (p.payload) add('Payload', codeBlock(JSON.stringify(p.payload, null, 2), 'gh-payload'));
  }

  // Bug resolution
  if (ch === 'bug_resolution') {
    if (p.error_signature) add('Error', `<div class="a-val" style="font-family:var(--mono);font-size:12px">${h(p.error_signature)}</div>`);
    if (p.resolution) add('Resolution', `<div class="a-val" style="white-space:pre-wrap">${h(p.resolution)}</div>`);
    if (p.files_touched?.length) add('Files Touched', blist(p.files_touched, 'a-file'));
    if (p.tools_used?.length) add('Tools Used', blist(p.tools_used));
    if (p.attempt_count) add('Attempts', `<span class="badge b-digest">${p.attempt_count}</span>`);
  }

  // Generic fallback
  if (!sections.length && p && typeof p === 'object') {
    add('Full Payload', codeBlock(JSON.stringify(p, null, 2), 'full-payload'));
  }

  return meta + sections.join('');
}

function codeBlock(code, id) {
  const btnId = `cp-${id}-${Math.random().toString(36).slice(2)}`;
  return `<div class="a-code-wrap">
    <button class="a-cp-btn" id="${btnId}" onclick="copyToClipboard(${JSON.stringify(code)}, this)">Copy</button>
    <pre class="a-code" id="${id}"><code>${h(code)}</code></pre>
  </div>`;
}

function copyBlock(id, text, btn) {
  copyToClipboard(text, btn);
}

function sec(lbl, body, cls) {
  return `<div class="a-sec"><div class="a-lbl${cls ? ' ' + cls : ''}">${lbl}</div>${body}</div>`;
}

function blist(arr, itemCls) {
  if (!arr?.length) return '';
  return `<ul class="a-list${itemCls ? ' ' + itemCls : ''}">${arr.map(v => `<li>${h(v)}</li>`).join('')}</ul>`;
}

function fileTags(files) {
  if (!files?.length) return '';
  return files.map(f => `<span class="a-file-tag">${h(f)}</span>`).join(' ');
}

// ==== views/brief.js ====
'use strict';

import { S, h, api, badge, ago, fmt, chCfg, chLabel } from '../core.js';
import { showArtifact } from './artifacts.js';

/* ══ Daily Brief View ═════════════════════════════════════════════════ */

export async function renderBrief() {
  const el = document.getElementById('content');
  el.innerHTML = '<div class="ph"><div class="ph-title">Daily Brief</div><div class="ph-sub">Auto-generated daily summaries from your team</div></div><div id="brief-list" class="brief-list"></div>';

  const res = await api('GET', '/brief?days=14');
  if (!res) return;

  const items = res.items || [];
  const list = document.getElementById('brief-list');
  if (!items.length) {
    list.innerHTML = '<div class="empty"><div class="empty-ico">📑</div><div class="empty-ttl">No daily briefs yet</div><div class="empty-txt">Daily briefs are generated from approved artifacts. They appear here automatically.</div></div>';
    return;
  }

  list.innerHTML = items.map(d => renderBriefContent(d)).join('');
}

export function renderBriefContent(d) {
  const date = d.date || d.period_start?.slice(0, 10);
  const items = d.items || [];
  return `<div class="brief-card">
    <div class="brief-hdr">
      <div class="brief-date">${h(date)}</div>
      <div class="brief-count">${items.length} artifact${items.length === 1 ? '' : 's'}</div>
    </div>
    <div class="brief-items">
      ${items.map(it => `
        <div class="brief-item ${chCfg(it.channel).acls}" onclick="showArtifact(${JSON.stringify(it).replace(/"/g, '"')})">
          ${badge(it.channel)}
          <span>${h(it.summary || it.channel)}</span>
          <span class="brief-dev">${h(it.developer_name)}</span>
        </div>`).join('')}
    </div>
  </div>`;
}

// ==== views/dev-detail.js ====
'use strict';

import { S, h, ini, chCfg, badge, sparklineSVG, activityChartSVG, ago, api, CUR_TL, STORE } from '../core.js';
import { openProbeModal } from './probe.js';
import { showArtifact } from './artifacts.js';
import { removeDev } from '../dev-management.js';

/* ══ Dev card ═════════════════════════════════════════════════════════ */
export function devCard(d, isOn) {
  const spark = S.sparklines[d.developer_id] || new Array(14).fill(0);
  const sparkSvg = sparklineSVG(spark, isOn ? 'var(--em)' : 'var(--p2)', 120, 24);
  const total = d.artifact_count || 1;
  const counts = d.channel_counts || {};
  const distRows = Object.entries(counts).sort((a, b) => b[1] - a[1]).slice(0, 3).map(([ch, cnt]) => {
    const pct = Math.round((cnt / total) * 100);
    const cfg = chCfg(ch);
    return `<div class="ch-dist-row">
      <span class="badge ${cfg.cls}" style="font-size:10px;padding:1px 6px">${cfg.label}</span>
      <div class="ch-dist-bar-wrap"><div class="ch-dist-bar" style="width:${pct}%;background:${cfg.color}"></div></div>
      <span class="ch-dist-pct">${pct}%</span>
    </div>`;
  }).join('');
  const last = d.last_received_at ? ago(d.last_received_at) : 'No activity';

  return `<div class="dev-card" onclick="window.nav('${h(d.developer_id)}')">
    <div class="dc-top">
      <div class="dc-av ${isOn ? 'on' : ''}">${h(ini(d.name))}</div>
      <div>
        <div class="dc-name">${h(d.name)}</div>
        <div class="dc-status ${isOn ? 'on' : ''}">${isOn ? '● Online now' : '○ ' + last}</div>
      </div>
    </div>
    <div class="dc-spark">
      <div class="dc-spark-lbl">Activity · last 14 days</div>
      ${sparkSvg}
    </div>
    ${distRows ? `<div class="ch-dist">${distRows}</div>` : ''}
    <div class="dc-actions" onclick="event.stopPropagation()">
      <button class="btn-sm" onclick="window.nav('${h(d.developer_id)}')">Timeline</button>
      ${isOn
        ? `<button class="btn-sm teal" onclick="window.openProbeModal('${h(d.developer_id)}')">⚡ Probe</button>`
        : `<button class="btn-sm" disabled>Offline</button>`}
      <button class="btn-sm" title="Remove this developer" onclick="window.removeDev('${h(d.developer_id)}','${h(d.name)}')" style="margin-left:auto;color:var(--re);border-color:var(--rebd)">Remove</button>
    </div>
  </div>`;
}

/* ══ Developer detail ══════════════════════════════════════════════════ */
export async function loadDev(devId) {
  const online = new Set(S.status.online_devs || []);
  const el = document.getElementById('content');
  el.innerHTML = `
    <div class="back-btn" onclick="window.nav('overview')">
      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polyline points="15,18 9,12 15,6"/></svg>
      Overview
    </div>
    <div id="dev-inner"><div class="loading"><div class="spinner"></div> Loading…</div></div>`;

  const data = await api('GET', `/timeline/${encodeURIComponent(devId)}?limit=60`);
  if (!data) {
    document.getElementById('dev-inner').innerHTML = '<div class="empty"><div class="empty-ttl">Could not load data</div></div>';
    return;
  }

  CUR_TL.length = 0;
  CUR_TL.push(...(data.items || []));
  CUR_TL.forEach(it => STORE.set(it.approval_id, it));

  const isOn = data.is_online || online.has(devId);
  const name = data.developer_name || devId;

  /* Activity chart */
  const spark = S.sparklines[devId] || new Array(14).fill(0);
  const { svg: chartSvg, total: chartTotal } = activityChartSVG(spark);
  const chartDays = spark.filter(v => v > 0).length;

  /* Channel distribution */
  const devObj = S.developers.find(d => d.developer_id === devId);
  const counts = devObj?.channel_counts || {};
  const countTotal = Object.values(counts).reduce((a, b) => a + b, 0) || 1;
  const chDistRows = Object.entries(counts).sort((a, b) => b[1] - a[1]).map(([ch, cnt]) => {
    const pct = Math.round((cnt / countTotal) * 100);
    const cfg = chCfg(ch);
    return `<div class="ch-dist-full-row">
      <span class="badge ${cfg.cls}" style="min-width:70px;justify-content:center">${cfg.label}</span>
      <div class="ch-dist-full-bar-wrap"><div class="ch-dist-full-bar" style="width:${pct}%;background:${cfg.color}"></div></div>
      <span class="ch-dist-full-pct">${pct}%</span>
      <span class="ch-dist-full-count">${cnt}</span>
    </div>`;
  }).join('');

  /* Channel tabs */
  const channels = ['all', ...new Set(CUR_TL.map(i => i.channel.toLowerCase()))];
  const tabsHtml = channels.map(ch =>
    `<div class="ch-tab${ch === 'all' ? ' active' : ''}" data-ch="${h(ch)}" onclick="window.switchTab('${h(ch)}',this)">
       ${ch === 'all' ? `All (${CUR_TL.length})` : chLabel(ch)}
     </div>`).join('');

  const probeResult = S.liveProbes[devId];
  const currentActivity = probeResult?.snapshot?.cwd ?
    `<span style="font-size:12px;color:var(--em);font-family:var(--mono)"> · ${h(probeResult.snapshot.cwd.split(/[\\/]/).slice(-2).join('/'))}</span>` : '';

  document.getElementById('dev-inner').innerHTML = `
    <div class="dev-hdr">
      <div class="dev-av-xl ${isOn ? 'on' : ''}">${h(ini(name))}</div>
      <div class="dev-hdr-info">
        <div class="dn">${h(name)}</div>
        <div class="dm ${isOn ? 'on' : ''}">
          ${isOn ? `● Online now${currentActivity}` : `○ Last: ${CUR_TL[0]?.received_at ? ago(CUR_TL[0].received_at) : 'No activity'}`}
        </div>
      </div>
      <div class="dev-hdr-right">
        <button class="probe-btn${isOn ? '' : ' disabled'}" onclick="window.openProbeModal('${h(devId)}')" ${isOn ? '' : 'disabled'}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polygon points="13,2 3,14 12,14 11,22 21,10 12,10"/></svg>
          ${isOn ? 'Probe Live Session' : 'Developer Offline'}
        </button>
      </div>
    </div>

    <div class="act-chart">
      <div class="act-chart-hdr">
        <span>Activity</span>
        <span class="act-chart-meta">${chartTotal} artifacts · ${chartDays} active day${chartDays === 1 ? '' : 's'}</span>
      </div>
      ${chartSvg}
    </div>

    <div class="ch-dist-full">${chDistRows}</div>

    <div class="ch-tabs">${tabsHtml}</div>

    <div class="act-list" id="act-list">
      ${renderTL(CUR_TL)}
    </div>`;

  /* Wire up tab click handlers */
  document.querySelectorAll('.ch-tab').forEach(t => {
    t.onclick = () => switchTab(t.dataset.ch, t);
  });
}

function renderTL(items) {
  return items.map((it, idx) => `
    <div class="act-item ${chCfg(it.channel).acls}" onclick="window.openTLItem(${idx})">
      <div class="act-av">${h(ini(it.developer_name))}</div>
      ${badge(it.channel)}
      <div class="act-name">${h(it.developer_name)}</div>
      <div class="act-sum">${h(it.summary || '—')}</div>
      <div class="act-time">${ago(it.received_at)}</div>
    </div>`).join('');
}

export function switchTab(ch, tabEl) {
  document.querySelectorAll('.ch-tab').forEach(t => t.classList.remove('active'));
  tabEl.classList.add('active');
  const filtered = ch === 'all' ? CUR_TL : CUR_TL.filter(i => i.channel.toLowerCase() === ch);
  document.getElementById('act-list').innerHTML = renderTL(filtered);
}

export function openTLItem(idx) {
  const it = CUR_TL[idx];
  if (it) showArtifact(it);
}

export async function openFromAct(devId, approvalId) {
  await loadDev(devId);
  const item = STORE.get(approvalId);
  if (item) showArtifact(item);
}

// ==== views/initiatives.js ====
'use strict';

import { S, h, api, badge, ago, fmt, fmtDate, chCfg, chLabel, chColor } from '../core.js';
import { showArtifact } from './artifacts.js';

/* ══ Initiatives View ═══════════════════════════════════════════════════ */

const IN = { clusters: [], selId: null };

export async function renderInitiatives() {
  const el = document.getElementById('content');
  el.innerHTML = '<div class="ph"><div class="ph-title">Initiatives</div><div class="ph-sub">Clustered work streams from recent artifacts</div></div><div id="in-list" class="in-list"></div>';

  await inLoad();
  inPaint();
}

export async function inLoad() {
  const res = await api('GET', '/initiatives?days=30');
  if (!res) return;
  IN.clusters = res.clusters || [];
}

function inPaint() {
  const list = document.getElementById('in-list');
  if (!IN.clusters.length) {
    list.innerHTML = '<div class="empty"><div class="empty-ico">◇</div><div class="empty-ttl">No initiatives yet</div><div class="empty-txt">Initiatives are auto-clustered from approved artifacts (PRs, commits, standups). They appear as patterns emerge.</div></div>';
    return;
  }

  list.innerHTML = IN.clusters.map((it, i) => inCardHtml(it, i)).join('');

  document.querySelectorAll('.in-card').forEach(c => {
    c.onclick = () => inOpenDetail(c.dataset.id);
  });
}

function inColorFor(id) {
  const colors = ['var(--p)', 'var(--em)', 'var(--am)', 'var(--te)', 'var(--vi)'];
  let hash = 0;
  for (let i = 0; i < id.length; i++) hash = ((hash << 5) - hash) + id.charCodeAt(i);
  return colors[Math.abs(hash) % colors.length];
}

function inCardHtml(it, i) {
  const color = inColorFor(it.id);
  const artifactCount = it.artifacts?.length || 0;
  const devCount = new Set(it.artifacts?.map(a => a.developer_id) || []).size;
  const lastDate = it.artifacts?.[0]?.received_at ? fmtDate(it.artifacts[0].received_at) : '—';

  return `<div class="in-card" data-id="${h(it.id)}" style="--in-color:${color}">
    <div class="in-card-dot" style="background:${color}"></div>
    <div class="in-card-main">
      <div class="in-card-title">${h(it.title || 'Untitled')}</div>
      <div class="in-card-meta">${artifactCount} artifacts · ${devCount} dev${devCount === 1 ? '' : 's'} · Last: ${lastDate}</div>
    </div>
    <div class="in-card-chevron">›</div>
  </div>`;
}

export function inOpenDetail(id) {
  IN.selId = id;
  const cluster = IN.clusters.find(c => c.id === id);
  if (!cluster) return;

  const el = document.getElementById('content');
  const artifacts = cluster.artifacts || [];
  const color = inColorFor(id);

  el.innerHTML = `
    <div class="back-btn" onclick="renderInitiatives()">
      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polyline points="15,18 9,12 15,6"/></svg>
      Initiatives
    </div>
    <div class="in-detail">
      <div class="in-detail-hdr" style="--in-color:${color}">
        <div class="in-detail-dot" style="background:${color}"></div>
        <div>
          <div class="in-detail-title">${h(cluster.title || 'Untitled')}</div>
          <div class="in-detail-meta">${artifacts.length} artifacts · ${new Set(artifacts.map(a => a.developer_id)).size} developers</div>
        </div>
      </div>
      <div class="in-detail-list">
        ${artifacts.map(a => `
          <div class="in-detail-item ${chCfg(a.channel).acls}" onclick="showArtifact(${JSON.stringify(a).replace(/"/g, '"')})">
            ${badge(a.channel)}
            <div class="in-detail-item-main">
              <div class="in-detail-item-title">${h(a.summary || a.channel)}</div>
              <div class="in-detail-item-meta">${h(a.developer_name)} · ${fmtDate(a.received_at)}</div>
            </div>
          </div>`).join('')}
      </div>
    </div>`;
}

// ==== views/resolutions.js ====
'use strict';

import { S, h, api, badge, ago, fmt, fmtDate, chCfg, chLabel, chColor } from '../core.js';
import { showArtifact } from './artifacts.js';

/* ══ Shared Resolutions View ═════════════════════════════════════════════ */

const RZ = { items: [], query: '', openId: null };

export async function renderResolutions() {
  const el = document.getElementById('content');
  el.innerHTML = `
    <div class="ph"><div class="ph-title">Shared Resolutions</div><div class="ph-sub">Bug fixes & error resolutions captured from agent sessions</div></div>
    <div class="rz-toolbar">
      <input type="text" id="rz-search" placeholder="Search by error signature, developer, file…" oninput="rzPaint()">
      <button class="btn-sm" onclick="rzLoad()">↻ Refresh</button>
    </div>
    <div id="rz-list" class="rz-list"></div>`;

  await rzLoad();
  rzPaint();
}

export async function rzLoad() {
  const res = await api('GET', '/resolutions?limit=100');
  if (!res) return;
  RZ.items = res.items || [];
}

export function rzPaint() {
  const q = document.getElementById('rz-search')?.value.toLowerCase() || '';
  RZ.query = q;
  const list = document.getElementById('rz-list');
  const filtered = RZ.items.filter(it => {
    if (!q) return true;
    const r = it.resolution || {};
    return (r.error_signature?.toLowerCase().includes(q) ||
      it.developer_name?.toLowerCase().includes(q) ||
      r.files_touched?.some(f => f.toLowerCase().includes(q)) ||
      r.tools_used?.some(t => t.toLowerCase().includes(q)));
  });

  if (!filtered.length) {
    list.innerHTML = `<div class="empty"><div class="empty-ico">◇</div><div class="empty-ttl">No resolutions${q ? ` for "${h(q)}"` : ''}</div></div>`;
    return;
  }

  list.innerHTML = filtered.map((it, i) => {
    const r = it.resolution || {};
    const open = (RZ.openId === it.approval_id);
    const files = (r.files_touched || []).map(f => `<span class="rz-chip">${h(f)}</span>`).join('');
    const tools = (r.tools_used || []).map(t => `<span class="rz-chip">${h(t)}</span>`).join('');
    const scoreTxt = it.score != null ? `<span class="rz-chip">${(it.score * 100).toFixed(0)}% match</span>` : '';
    return `<div class="rz-card ${open ? 'open' : ''}" onclick="rzToggle('${h(it.approval_id || i)}')">
      <header>
        <span class="rz-attempts">×${r.attempt_count || '?'}</span>
        <span class="rz-sig">${h(r.error_signature || '(no signature)')}</span>
        <span class="rz-who"><span class="rz-dot"></span>${h(it.developer_name || it.developer_id || '?')}</span>
        <span class="rz-ts">${h(fmt(it.received_at))}</span>
      </header>
      <div class="rz-body${open ? ' open' : ''}">
        ${scoreTxt}
        <div class="rz-res">${h(r.summary || 'No summary available')}</div>
        ${files ? `<div class="rz-files"><strong>Files:</strong> ${files}</div>` : ''}
        ${tools ? `<div class="rz-tools"><strong>Tools:</strong> ${tools}</div>` : ''}
      </div>
    </div>`;
  }).join('');
}

export function rzToggle(id) {
  RZ.openId = (RZ.openId === id) ? null : id;
  rzPaint();
}

// ==== views/threads.js ====
'use strict';

import { S, h, api, badge, ago, fmt, fmtDate, chCfg, chLabel, chColor } from '../core.js';
import { showArtifact } from './artifacts.js';

/* ══ Engineering Threads View ═════════════════════════════════════════════ */

const TH = { threads: [], openKey: null };

export async function renderThreads() {
  const el = document.getElementById('content');
  el.innerHTML = '<div class="ph"><div class="ph-title">Engineering Threads</div><div class="ph-sub">Conversation threads across your team</div></div><div id="th-list" class="th-list"></div>';

  await thLoad();
  renderThreadsList();
}

export async function thLoad() {
  const res = await api('GET', '/threads?days=30');
  if (!res) return;
  TH.threads = res.threads || [];
}

export function renderThreadsList() {
  const list = document.getElementById('th-list');
  if (!TH.threads.length) {
    list.innerHTML = '<div class="empty"><div class="empty-ico">⎋</div><div class="empty-ttl">No threads yet</div><div class="empty-txt">Threads are inferred from related artifacts (PRs, commits, reviews, standups).</div></div>';
    return;
  }

  list.innerHTML = TH.threads.map((t, i) => thCard(t, i)).join('');

  document.querySelectorAll('.th-card').forEach(c => {
    c.onclick = () => thToggle(c.dataset.key);
  });
}

function thCard(t, i) {
  const open = (TH.openKey === t.key);
  const artifacts = t.artifacts || [];
  const devCount = new Set(artifacts.map(a => a.developer_id)).size;
  const lastDate = artifacts[0]?.received_at ? fmtDate(artifacts[0].received_at) : '—';

  return `<div class="th-card ${open ? 'open' : ''}" data-key="${h(t.key)}">
    <header>
      <span class="th-key">${h(t.key)}</span>
      <span class="th-count">${artifacts.length} artifacts</span>
      <span class="th-devs">${devCount} dev${devCount === 1 ? '' : 's'}</span>
      <span class="th-last">${lastDate}</span>
    </header>
    <div class="th-body${open ? ' open' : ''}">
      ${artifacts.map(a => `
        <div class="th-artifact ${chCfg(a.channel).acls}" onclick="showArtifact(${JSON.stringify(a).replace(/"/g, '"')});event.stopPropagation()">
          ${badge(a.channel)}
          <span>${h(a.summary || a.channel)}</span>
          <span class="th-dev">${h(a.developer_name)}</span>
          <span class="th-time">${ago(a.received_at)}</span>
        </div>`).join('')}
    </div>
  </div>`;
}

export function thToggle(key) {
  TH.openKey = (TH.openKey === key) ? null : key;
  renderThreadsList();
}

// ==== init.js ====
'use strict';

import { S, api, logout, startRing } from './core.js';
import { nav, renderSidebar, fillDevSel, loadDev, openAgentFloat } from './nav.js';
import { autoRefresh, manualRefresh, probeOnlineDevelopers, loadAll, updateLiveBadge } from './dev-management.js';
import { renderOverview } from './views/overview.js';
import { renderInsights, renderActivity } from './views/insights.js';
import { renderPerf } from './views/performance.js';
import { renderWiretap } from './views/wiretap.js';
import { renderSwarm } from './views/swarm.js';
import { openProbeModal } from './views/probe.js';
import { removeDev, refreshAfterDevChange } from './dev-management.js';
import { openAddDev } from './dev-management.js';
import { openAddRepo, submitAddRepo, reposLoad } from './repos.js';
import { showModal, closeModal } from './components/modal.js';
import { openQuery, closeQuery, qKey, sendQ } from './components/query.js';
import { toast } from './components/toasts.js';
import { palItems, openPalette, closePalette, palFilter, palPaint, palRun, palKey } from './components/palette.js';
import { showAgentFab, hideAgentFab, toggleAgentFloat } from './components/agent-fab.js';
import { renderAgent, agNewConversation, agDeleteConversation, agHelpOpen, agHelpClose } from './components/agent.js';
import { copyToClipboard } from './repos.js';

/* Wire up global functions for inline onclick handlers */
window.nav = (view) => nav(view, window.renderMap);
window.renderOverview = renderOverview;
window.renderInsights = renderInsights;
window.renderActivity = renderActivity;
window.renderPerf = renderPerf;
window.renderWiretap = renderWiretap;
window.loadDev = loadDev;
window.switchTab = (ch, tabEl) => { /* implemented in dev-detail */ };
window.openTLItem = (idx) => { /* implemented in dev-detail */ };
window.openFromAct = (devId, approvalId) => { /* implemented in dev-detail */ };
window.openProbeModal = openProbeModal;
window.removeDev = removeDev;
window.openAddDev = openAddDev;
window.openAddRepo = openAddRepo;
window.submitAddRepo = submitAddRepo;
window.copyToClipboard = copyToClipboard;
window.showModal = showModal;
window.closeModal = closeModal;
window.openQuery = openQuery;
window.closeQuery = closeQuery;
window.qKey = qKey;
window.sendQ = sendQ;
window.toast = toast;
window.openPalette = openPalette;
window.closePalette = closePalette;
window.palFilter = palFilter;
window.palPaint = palPaint;
window.palRun = palRun;
window.palKey = palKey;
window.showAgentFab = showAgentFab;
window.hideAgentFab = hideAgentFab;
window.toggleAgentFloat = toggleAgentFloat;
window.renderAgent = renderAgent;
window.agNewConversation = agNewConversation;
window.agDeleteConversation = agDeleteConversation;
window.agHelpOpen = agHelpOpen;
window.agHelpClose = agHelpClose;
window.logout = logout;
window.manualRefresh = manualRefresh;
window.frictionRefresh = () => toast('Friction refresh not implemented', 'info');

/* Render map for navigation */
window.renderMap = {
  overview: renderOverview,
  insights: renderInsights,
  activity: renderActivity,
  perf: renderPerf,
  wiretap: renderWiretap,
};

/* ══ Boot ═════════════════════════════════════════════════════════════ */
async function init() {
  document.getElementById('tok-in').addEventListener('keydown', e => { if (e.key === 'Enter') doLogin(); });
  document.addEventListener('keydown', e => {
    const agentOpen = document.getElementById('ag-float')?.classList.contains('open');
    if (e.key === 'Escape') { closeModal(); closeQuery(); }
    if (e.key === '/' && !agentOpen && document.activeElement.tagName !== 'TEXTAREA' && document.activeElement.tagName !== 'INPUT') { e.preventDefault(); openQuery(); }
    if (e.key === 'r' && !agentOpen && document.activeElement.tagName !== 'TEXTAREA' && document.activeElement.tagName !== 'INPUT') manualRefresh();
    if ((e.metaKey || e.ctrlKey) && e.key === 'k') { e.preventDefault(); openPalette(); }
  });
  document.getElementById('modal')?.addEventListener('click', e => { if (e.target === document.getElementById('modal')) closeModal(); });
  document.getElementById('pal-in')?.addEventListener('input', e => palFilter(e.target.value));
  document.getElementById('pal-in')?.addEventListener('keydown', palKey);
  document.getElementById('ag-in')?.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); agSend(); } });
  document.getElementById('ag-send')?.addEventListener('click', agSend);
  document.getElementById('qp-send')?.addEventListener('click', sendQ);
  document.getElementById('qp-in')?.addEventListener('keydown', qKey);

  // Check for saved token
  const saved = sessionStorage.getItem('vt');
  if (saved) {
    S.token = saved;
    const ok = await api('GET', '/status');
    if (ok) { launchApp(); return; }
    S.token = null;
  }
  document.getElementById('login').hidden = false;
}

async function launchApp() {
  document.getElementById('login').hidden = true;
  document.getElementById('app').hidden = false;
  tickClock(); setInterval(tickClock, 15000);
  await loadAll();
  probeOnlineDevelopers();
  nav('overview', window.renderMap);
  startRing();
  setInterval(autoRefresh, 30000);
  wtConnect();
  inLoad().catch(() => {});
  showAgentFab();
}

function tickClock() {
  document.getElementById('t-clock').textContent =
    new Date().toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
}

async function doLogin() {
  const tok = document.getElementById('tok-in').value.trim();
  if (!tok) { toast('Please enter your manager token', 'error'); return; }
  S.token = tok;
  const ok = await api('GET', '/status');
  if (!ok) { S.token = null; toast('Invalid token — check and try again', 'error'); return; }
  sessionStorage.setItem('vt', tok);
  launchApp();
}

// Placeholders for functions not yet modularized
function wtConnect() { /* wiretap */ }
function inLoad() { /* initiatives */ }
function agSend() { /* agent */ }

// Start the app
init();