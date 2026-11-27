'use strict';

import { S, h, ini, chCfg, badge, ago, fmt, api } from '../core.js';
import { showModal, closeModal } from '../components/modal.js';

/* ══ Probe ═════════════════════════════════════════════════════════════ */
export async function openProbeModal(devId) {
  const dev = S.developers.find(d => d.developer_id === devId);
  if (!dev) return;

  const res = await api('POST', `/probe/${encodeURIComponent(devId)}`, {});
  if (!res) { toast('Probe failed — developer may be offline', 'error'); return; }

  const p = res;
  S.liveProbes[devId] = p;

  showModal('⚡ ' + h(dev.name), 'Live Session Probe', buildProbeHtml(p));
}

function buildProbeHtml(p) {
  const s = p.snapshot;
  const decision = (p.policy_decision || '').toLowerCase();
  const allowed = decision.includes('allow');
  const snap = allowed && s ? s : null;

  const header = `
    <div class="probe-hdr">
      <div class="probe-status ${allowed ? 'allow' : 'deny'}">${allowed ? '✓ Allowed' : '✗ Denied'}</div>
      <div class="probe-decision">${h(p.policy_decision || 'No policy decision')}</div>
    </div>`;

  if (!snap) {
    return header + `<div class="probe-empty">No session snapshot available (policy denied or no data).</div>`;
  }

  const as = s.activity_signals;
  const turns = s.last_turns || [];
  const lastTurn = turns[turns.length - 1];
  const cwd = s.cwd || '';
  const cwdShort = cwd ? cwd.split(/[\\/]/).slice(-2).join('/') : '';
  const agentKind = s.agent_kind || '';
  const excerpt = lastTurn?.content_excerpt || p.fallback_summary || '';

  const sections = [];

  if (agentKind) sections.push(`<div class="p-row"><span class="p-lbl">Agent</span><span class="p-val">${h(agentKind)}</span></div>`);
  if (cwdShort) sections.push(`<div class="p-row"><span class="p-lbl">Directory</span><span class="p-val"><code>${h(cwdShort)}</code></span></div>`);
  if (as?.primary_activity && as.primary_activity !== 'unknown') {
    sections.push(`<div class="p-row"><span class="p-lbl">Activity</span><span class="p-val"><span class="act-badge act-${as.primary_activity}">${h(as.primary_activity)}</span>${as.inferred_branch ? ` <code>${h(as.inferred_branch)}</code>` : ''}</span></div>`);
  }
  if (as?.files_recently_touched?.length) {
    sections.push(`<div class="p-row"><span class="p-lbl">Recent Files</span><span class="p-val" style="font-family:var(--mono);font-size:11.5px;color:var(--tx2)">${h(as.files_recently_touched.slice(0, 5).join(', '))}</span></div>`);
  }
  if (as?.last_user_intent) {
    sections.push(`<div class="p-row"><span class="p-lbl">Last Intent</span><span class="p-val" style="color:var(--tx3);font-style:italic">"${h(as.last_user_intent.slice(0, 120))}${as.last_user_intent.length > 120 ? '…' : ''}"</span></div>`);
  } else if (excerpt) {
    sections.push(`<div class="p-row"><span class="p-lbl">Last Turn</span><span class="p-val" style="color:var(--tx2)">${h(excerpt.slice(0, 120))}${excerpt.length > 120 ? '…' : ''}</span></div>`);
  }

  if (turns.length) {
    const turnsHtml = turns.slice(-5).map(t => `
      <div class="p-turn">
        <div class="p-turn-role">${h(t.role)}</div>
        <div class="p-turn-content">${h(t.content_excerpt || '')}</div>
      </div>`).join('');
    sections.push(`<div class="p-row"><span class="p-lbl">Recent Turns</span><div class="p-turns">${turnsHtml}</div></div>`);
  }

  return header + `<div class="probe-body">${sections.join('')}</div>`;
}