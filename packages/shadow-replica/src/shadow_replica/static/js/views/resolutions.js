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