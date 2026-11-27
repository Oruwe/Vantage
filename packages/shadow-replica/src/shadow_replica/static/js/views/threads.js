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