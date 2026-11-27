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