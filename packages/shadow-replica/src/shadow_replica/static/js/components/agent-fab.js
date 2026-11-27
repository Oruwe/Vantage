'use strict';

import { openQuery } from './query.js';

/* ══ Floating Manager-AI (FAB + persistent chat panel) ═════════════════════ */

let agOpen = false;

export function showAgentFab() {
  document.getElementById('ag-fab')?.classList.remove('hidden');
}

export function hideAgentFab() {
  document.getElementById('ag-fab')?.classList.add('hidden');
}

export function openAgentFloat() {
  agOpen = true;
  document.getElementById('ag-float')?.classList.add('open');
  document.getElementById('ag-fab')?.classList.add('open');
  renderAgent();
}

export function closeAgentFloat() {
  agOpen = false;
  document.getElementById('ag-float')?.classList.remove('open');
  document.getElementById('ag-fab')?.classList.remove('open');
}

export function toggleAgentFloat() {
  agOpen ? closeAgentFloat() : openAgentFloat();
}

// Placeholders - will be set by init.js
export let renderAgent = () => {};