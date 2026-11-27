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