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