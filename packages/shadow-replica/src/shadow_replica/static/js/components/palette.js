'use strict';

import { S, h, ini, chCfg, badge } from '../core.js';
import { nav } from '../nav.js';

/* ══ Cmd+K Command Palette ════════════════════════════════════════════════ */

const PAL = { items: [], filtered: [], sel: 0, query: '' };

export function palItems() {
  const base = [
    { label: 'Overview', cat: 'view', ico: '◫', run: () => nav('overview', window.renderMap) },
    { label: 'Insights', cat: 'view', ico: '◇', run: () => nav('insights', window.renderMap) },
    { label: 'Activity', cat: 'view', ico: '≡', run: () => nav('activity', window.renderMap) },
    { label: 'Performance', cat: 'view', ico: '꩜', run: () => nav('perf', window.renderMap) },
    { label: 'Semantic Search', cat: 'view', ico: '⌕', run: () => nav('search', window.renderMap) },
    { label: 'Broadcast to Ghosts', cat: 'action', ico: '📡', run: () => { closePalette(); openConverse(); } },
    { label: 'Ask AI', cat: 'action', ico: '🤖', run: () => { closePalette(); openQuery(); } },
    { label: 'Refresh dashboard', cat: 'action', ico: '↻', run: () => manualRefresh() },
    { label: 'Sign out', cat: 'action', ico: '⎋', run: () => logout() },
  ];
  for (const d of (S.developers || [])) {
    base.push({ label: d.name || d.developer_id, cat: 'dev · ' + d.developer_id, ico: ini(d.name), run: () => nav(d.developer_id, window.renderMap) });
  }
  return base;
}

export function openPalette() {
  const el = document.getElementById('palette');
  if (!el) return;
  PAL.items = palItems();
  PAL.query = ''; PAL.sel = 0;
  palFilter('');
  el.classList.add('open');
  setTimeout(() => document.getElementById('pal-in')?.focus(), 50);
}

export function closePalette() {
  document.getElementById('palette')?.classList.remove('open');
}

export function palFilter(q) {
  PAL.query = q.toLowerCase();
  PAL.filtered = PAL.items.filter(it => it.label.toLowerCase().includes(PAL.query) || it.cat.toLowerCase().includes(PAL.query));
  PAL.sel = 0;
  palPaint();
}

export function palPaint() {
  const el = document.getElementById('pal-list');
  if (!el) return;
  if (!PAL.filtered.length) {
    el.innerHTML = '<div class="pal-empty">No matches</div>';
    return;
  }
  el.innerHTML = PAL.filtered.map((it, i) => `
    <div class="pal-item${i === PAL.sel ? ' sel' : ''}" data-idx="${i}" onclick="palRun(${i})">
      <span class="pal-ico">${it.ico}</span>
      <span class="pal-label">${h(it.label)}</span>
      <span class="pal-cat">${h(it.cat)}</span>
    </div>`).join('');
  const sel = el.querySelector('.pal-item.sel');
  if (sel) sel.scrollIntoView({ block: 'nearest' });
}

export function palRun(i) {
  if (PAL.filtered[i]) { PAL.filtered[i].run(); closePalette(); }
}

export function palKey(e) {
  if (e.key === 'Escape') { closePalette(); return; }
  if (e.key === 'ArrowDown') { e.preventDefault(); PAL.sel = Math.min(PAL.sel + 1, PAL.filtered.length - 1); palPaint(); }
  if (e.key === 'ArrowUp') { e.preventDefault(); PAL.sel = Math.max(PAL.sel - 1, 0); palPaint(); }
  if (e.key === 'Enter') { e.preventDefault(); palRun(PAL.sel); }
}

// Placeholders - will be set by init.js
export let openConverse = () => {};
export let openQuery = () => {};
export let manualRefresh = () => {};
export let logout = () => {};