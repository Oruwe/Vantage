'use strict';

import { S, h, api } from './core.js';
import { showModal, closeModal } from './components/modal.js';
import { toast } from './components/toasts.js';

/* ══ Developer Management ════════════════════════════════════════════════ */

export function openAddDev() {
  showModal('➕', 'Add Developer', `
    <form id="add-dev-form" onsubmit="advPreview();return false">
      <div class="form-row">
        <label>Pairing code</label>
        <input type="text" id="ad-code" placeholder="Paste the code from vantage-ghost pair" required style="width:100%;font-family:var(--mono);font-size:12px;padding:8px 10px;border:1px solid var(--bd);border-radius:6px;background:var(--sf);color:var(--tx)">
      </div>
      <div class="form-row" style="margin-top:12px">
        <label>Display name (optional)</label>
        <input type="text" id="ad-name" placeholder="Auto-filled from code" style="width:100%;padding:8px 10px;border:1px solid var(--bd);border-radius:6px;background:var(--sf);color:var(--tx)">
      </div>
      <div class="form-row" style="margin-top:12px">
        <label>GitHub login (optional)</label>
        <input type="text" id="ad-github" placeholder="Auto-filled from code" style="width:100%;padding:8px 10px;border:1px solid var(--bd);border-radius:6px;background:var(--sf);color:var(--tx)">
      </div>
      <div id="ad-preview" style="margin-top:12px;padding:12px;background:var(--sf);border:1px solid var(--bd);border-radius:6px;display:none"></div>
      <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:16px">
        <button type="button" class="btn-sec" onclick="closeModal()">Cancel</button>
        <button type="submit" class="btn-pri" id="ad-submit" disabled>Add Developer</button>
      </div>
    </form>
  `);
}

export async function advPreview() {
  const code = document.getElementById('ad-code').value.trim();
  const prev = document.getElementById('ad-preview');
  if (!code) { prev.hidden = true; return; }

  const res = await api('POST', '/pair/preview', { code });
  if (!res) { prev.hidden = true; return; }

  prev.hidden = false;
  prev.innerHTML = `
    <div style="display:flex;align-items:center;gap:8px"><div class="dev-av-xl">${h(res.initials || '?')}</div><div><div style="font-weight:600">${h(res.name || 'Unknown')}</div><div style="font-size:12px;color:var(--tx2)">${h(res.github_login ? '@' + res.github_login : 'No GitHub login')}</div></div></div>
    <div style="margin-top:8px;font-size:12px;color:var(--tx3)">Developer ID: ${h(res.developer_id)}</div>
    <div style="margin-top:8px;font-size:12px;color:var(--tx3)">Subscriber ID: ${h(res.subscriber_id)}</div>
  `;

  document.getElementById('ad-name').value = res.name || '';
  document.getElementById('ad-github').value = res.github_login || '';
  document.getElementById('ad-submit').disabled = false;
}

export async function submitAddDev() {
  const code = document.getElementById('ad-code').value.trim();
  const name = document.getElementById('ad-name').value.trim() || null;
  const github_login = document.getElementById('ad-github').value.trim() || null;

  if (!code) return;
  const btn = document.getElementById('ad-submit');
  btn.disabled = true; btn.textContent = 'Adding…';

  const res = await api('POST', '/pair/add', { code, name, github_login });
  if (res) {
    toast(`Added ${res.name || res.developer_id}`, 'success');
    closeModal();
    await refreshAfterDevChange();
  } else {
    toast('Failed to add developer', 'error');
  }
  btn.disabled = false; btn.textContent = 'Add Developer';
}

export async function removeDev(devId, devName) {
  if (!confirm(`Remove ${devName} (${devId})? This revokes their token and deletes all their artifacts from the dashboard.`)) return;

  const res = await api('DELETE', `/developers/${encodeURIComponent(devId)}`);
  if (res) {
    toast(`Removed ${devName}`, 'success');
    await refreshAfterDevChange();
  } else {
    toast('Failed to remove developer', 'error');
  }
}

export async function refreshAfterDevChange() {
  await loadAll();
  probeOnlineDevelopers();
  if (S.view === 'overview') renderOverview();
  else if (S.view === 'swarm') swRenderStage();
  else if (S.view !== 'overview') loadDev(S.view);
}

// Placeholders - will be set by init.js
export let loadAll = () => {};
export let probeOnlineDevelopers = () => {};
export let renderOverview = () => {};
export let swRenderStage = () => {};
export let loadDev = () => {};

// Auto/manual refresh functions
export async function manualRefresh() {
  await loadAll();
  probeOnlineDevelopers();
  if (S.view === 'overview') renderOverview();
  else if (S.view === 'swarm') swRenderStage();
  else if (S.view !== 'overview') loadDev(S.view);
}

export async function autoRefresh() {
  // Silent background refresh - don't re-render unless on overview
  await loadAll();
  probeOnlineDevelopers();
  if (S.view === 'overview') renderOverview();
}

export function updateLiveBadge() {
  const badge = document.getElementById('live-badge');
  const txt = document.getElementById('live-txt');
  if (!badge || !txt) return;
  const count = S.status?.online_devs?.length || 0;
  if (count > 0) {
    badge.hidden = false;
    txt.textContent = `${count} online`;
  } else {
    badge.hidden = true;
  }
}