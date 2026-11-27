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