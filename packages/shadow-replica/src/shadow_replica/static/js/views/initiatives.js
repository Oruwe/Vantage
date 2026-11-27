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