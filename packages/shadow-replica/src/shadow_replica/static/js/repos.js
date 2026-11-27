'use strict';

import { S, h, api } from './core.js';
import { showModal, closeModal } from './components/modal.js';
import { toast } from './components/toasts.js';

/* ══ Repositories (GitHub webhook config) ══════════════════════════════════ */

export async function reposLoad() {
  const res = await api('GET', '/repos');
  if (!res) return;
  S.repos = res.repos || [];
  renderReposSidebar();
}

export function renderReposSidebar() {
  const el = document.getElementById('sb-repos');
  if (!el) return;
  if (!S.repos?.length) {
    el.innerHTML = '<div class="sb-empty">No repos configured</div>';
    return;
  }
  el.innerHTML = S.repos.map(r => `
    <div class="sb-repo-item">
      <span class="sb-repo-name">${h(r.slug)}</span>
      <button class="btn-ghost btn-sm" onclick="removeRepo('${h(r.slug)}')" title="Remove repo">✕</button>
    </div>`).join('');
}

export function openAddRepo() {
  showModal('📦', 'Add GitHub Repository', `
    <form id="add-repo-form" onsubmit="submitAddRepo();return false">
      <div class="form-row">
        <label>Repository (owner/name)</label>
        <input type="text" id="ar-slug" placeholder="e.g. myorg/myapp" required style="width:100%;padding:8px 10px;border:1px solid var(--bd);border-radius:6px;background:var(--sf);color:var(--tx)">
      </div>
      <div class="form-row" style="margin-top:12px">
        <label>Webhook secret (leave blank to auto-generate)</label>
        <input type="text" id="ar-secret" placeholder="Auto-generated if empty" style="width:100%;font-family:var(--mono);font-size:12px;padding:8px 10px;border:1px solid var(--bd);border-radius:6px;background:var(--sf);color:var(--tx)">
      </div>
      <div id="ar-preview" style="margin-top:12px;padding:12px;background:var(--sf);border:1px solid var(--bd);border-radius:6px;display:none;font-size:12px;color:var(--tx2)"></div>
      <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:16px">
        <button type="button" class="btn-sec" onclick="closeModal()">Cancel</button>
        <button type="submit" class="btn-pri">Add Repository</button>
      </div>
    </form>
  `);
}

export async function submitAddRepo() {
  const slug = document.getElementById('ar-slug').value.trim();
  const secret = document.getElementById('ar-secret').value.trim() || null;
  if (!slug) return;

  const btn = document.querySelector('#add-repo-form button[type="submit"]');
  btn.disabled = true; btn.textContent = 'Adding…';

  const res = await api('POST', '/repos', { slug, secret });
  if (res) {
    toast(`Added ${slug}`, 'success');
    closeModal();
    await reposLoad();
  } else {
    toast('Failed to add repository', 'error');
  }
  btn.disabled = false; btn.textContent = 'Add Repository';
}

export async function removeRepo(slug) {
  if (!confirm(`Remove webhook for ${slug}?`)) return;
  const res = await api('DELETE', `/repos/${encodeURIComponent(slug)}`);
  if (res) {
    toast(`Removed ${slug}`, 'success');
    await reposLoad();
  } else {
    toast('Failed to remove repository', 'error');
  }
}

export function copyToClipboard(text, btn) {
  navigator.clipboard.writeText(text).then(() => {
    const original = btn.textContent;
    btn.textContent = 'Copied!';
    setTimeout(() => btn.textContent = original, 1500);
  }).catch(() => toast('Copy failed', 'error'));
}