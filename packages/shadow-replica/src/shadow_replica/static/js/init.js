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