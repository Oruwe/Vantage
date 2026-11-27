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