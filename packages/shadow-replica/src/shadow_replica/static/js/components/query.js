'use strict';

import { S, api, h } from '../core.js';
import { closeModal } from './modal.js';
import { copyToClipboard } from '../repos.js';

/* ══ Query Panel ═════════════════════════════════════════════════════════ */
export function openQuery() {
  document.getElementById('qpanel').classList.add('open');
  document.getElementById('qp-in').focus();
}

export function closeQuery() {
  document.getElementById('qpanel').classList.remove('open');
}

export function qKey(e) {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendQ(); }
}

export async function sendQ() {
  const ta = document.getElementById('qp-in');
  const q = ta.value.trim();
  if (!q) return;
  const dev = document.getElementById('qp-dev').value || null;

  appendQ('user', q);
  ta.value = '';
  scrollQ();

  const loadingId = 'q-loading-' + Date.now();
  appendQ('assistant', `<div id="${loadingId}" style="color:var(--tx3);font-style:italic">Thinking…</div>`);
  scrollQ();

  const res = await api('POST', '/query', { question: q, developer_id: dev });
  const el = document.getElementById(loadingId);
  if (el) el.remove();

  if (!res) {
    appendQ('assistant', 'Sorry, something went wrong. Try again or rephrase.');
    scrollQ();
    return;
  }

  let html = res.answer || '';
  if (res.sources?.length) {
    html += '<div class="q-sources"><strong>Sources:</strong><ul>';
    for (const s of res.sources.slice(0, 5)) {
      const dev = s.developer_id || '';
      const atype = (s.artifact_type || '').replace('_', ' ');
      const when = (s.received_at || s.approved_at || '')?.slice(0, 10);
      html += `<li>${atype} from ${dev} on ${when}</li>`;
    }
    html += '</ul></div>';
  }
  appendQ('assistant', html);
  scrollQ();
}

export function appendQ(role, text) {
  const wrap = document.createElement('div');
  wrap.className = 'q-msg ' + role;
  wrap.innerHTML = role === 'assistant' ? text : `<div class="q-bubble">${h(text)}</div>`;
  document.getElementById('qp-msgs').appendChild(wrap);
}

export function scrollQ() {
  const el = document.getElementById('qp-msgs');
  el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
}