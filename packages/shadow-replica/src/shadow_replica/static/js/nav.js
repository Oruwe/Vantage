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