'use strict';

import { h } from '../core.js';

/* ══ Modal ══════════════════════════════════════════════════════════════ */
export function showModal(badgeHtml, title, bodyHtml) {
  const el = document.getElementById('modal');
  el.querySelector('.m-badge').innerHTML = badgeHtml;
  el.querySelector('.m-title').textContent = title;
  el.querySelector('.m-body').innerHTML = bodyHtml;
  el.hidden = false;
  el.classList.add('open');
  document.body.style.overflow = 'hidden';
}

export function closeModal() {
  const el = document.getElementById('modal');
  el.classList.remove('open');
  el.hidden = true;
  document.body.style.overflow = '';
}

export function handleMClick(e) {
  if (e.target === document.getElementById('modal')) closeModal();
}

// Lightweight modal for basic alerts (no badge/title separation)
export function showMBasic(badge, title, bodyHtml) {
  showModal(badge, title, bodyHtml);
}