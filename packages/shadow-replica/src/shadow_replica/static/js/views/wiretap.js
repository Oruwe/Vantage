'use strict';

import { S, h, ini, chCfg, badge, ago, fmt, WT, WT_CAP, WT_INTENT_LABEL, api } from '../core.js';
import { showModal } from '../components/modal.js';

/* ══ Wiretap View ════════════════════════════════════════════════════════ */

export async function renderWiretap() {
  const el = document.getElementById('content');
  el.innerHTML = `
    <div class="ph"><div class="ph-title">Agent Activity</div><div class="ph-sub">Live wiretap of agent-to-agent envelopes</div></div>
    <div class="wt-toolbar">
      <div class="wt-filter">
        <button class="wt-filter-btn${WT.filter.has('all') ? ' active' : ''}" data-intent="all" onclick="wtSetFilter('all')">All</button>
        <button class="wt-filter-btn${WT.filter.has('intent_discovery') ? ' active' : ''}" data-intent="intent_discovery" onclick="wtSetFilter('intent_discovery')">Discovery</button>
        <button class="wt-filter-btn${WT.filter.has('context_negotiation') ? ' active' : ''}" data-intent="context_negotiation" onclick="wtSetFilter('context_negotiation')">Negotiate</button>
        <button class="wt-filter-btn${WT.filter.has('policy_challenge') ? ' active' : ''}" data-intent="policy_challenge" onclick="wtSetFilter('policy_challenge')">Policy</button>
        <button class="wt-filter-btn${WT.filter.has('artifact_push') ? ' active' : ''}" data-intent="artifact_push" onclick="wtSetFilter('artifact_push')">Push</button>
        <button class="wt-filter-btn${WT.filter.has('redaction_report') ? ' active' : ''}" data-intent="redaction_report" onclick="wtSetFilter('redaction_report')">Redact</button>
      </div>
      <div class="wt-actions">
        <button class="wt-btn${WT.paused ? ' paused' : ''}" onclick="wtTogglePause()">${WT.paused ? '▶' : '⏸'} Pause</button>
        <button class="wt-btn" onclick="wtClear()">Clear</button>
      </div>
    </div>
    <div class="wt-stats" id="wt-stats"></div>
    <div class="wt-list" id="wt-list"></div>`;

  wtConnect();
  wtPaintList();
  wtPaintStats();
}

function wtIntentLabel(i) { return WT_INTENT_LABEL[i] || i; }
function wtIntentCls(i) { return 'i-' + String(i).replace(/_/g, '-'); }
function wtAgentKindCls(a) {
  return { ghost: 'k-ghost', replica: 'k-replica', manager: 'k-manager', subscriber_agent: 'k-subscriber-agent' }[a] || '';
}
function wtAgentLabel(a) {
  return { ghost: 'Ghost', replica: 'Replica', manager: 'Manager', subscriber_agent: 'Subscriber' }[a] || a;
}
function wtLatCls(ms) {
  if (ms == null) return '';
  if (ms < 100) return 'fast';
  if (ms < 500) return '';
  if (ms < 1500) return 'slow';
  return 'v-slow';
}
function wtFmtTs(iso) {
  if (!iso) return '–';
  return new Date(iso).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function wtSummaryHtml(env) {
  const kind = env.agent_kind || '?';
  const intent = wtIntentLabel(env.intent || '?');
  const from = env.from_dev || env.from_agent || '?';
  const to = env.to_dev || env.to_agent || '?';
  return `<span class="wt-kind ${wtAgentKindCls(kind)}">${wtAgentLabel(kind)}</span>
    <span class="wt-intent ${wtIntentCls(env.intent)}">${intent}</span>
    <span class="wt-from">${h(from)}</span>
    <span class="wt-arrow">→</span>
    <span class="wt-to">${h(to)}</span>`;
}

function wtPassFilter(env) {
  if (WT.filter.has('all')) return true;
  return WT.filter.has(env.intent);
}

function wtRowHtml(env, isNew) {
  const red = env.redacted_fields?.length ? `<span class="wt-redact">${env.redacted_fields.length} redacted</span>` : '';
  return `<div class="wt-row ${wtIntentCls(env.intent)} ${isNew ? 'wt-new' : ''} ${WT.openId === env.id ? 'wt-open' : ''}" onclick="wtToggle('${h(env.id)}')">
    <div class="wt-ts">${wtFmtTs(env.ts)}</div>
    <div class="wt-sum">${wtSummaryHtml(env)}</div>
    <div class="wt-lat ${wtLatCls(env.latency_ms)}">${env.latency_ms != null ? env.latency_ms + 'ms' : ''}</div>
    <div class="wt-status ${env.status || ''}">${env.status || '—'}</div>
    ${red}
  </div>`;
}

function wtDetailHtml(env) {
  const p = env.payload || {};
  const sections = [];
  const add = (lbl, val) => { if (val != null && val !== '') sections.push(`<dt>${lbl}</dt><dd>${h(String(val))}</dd>`); };
  add('ID', env.id);
  add('Timestamp', env.ts);
  add('Intent', wtIntentLabel(env.intent));
  add('Agent Kind', wtAgentLabel(env.agent_kind));
  add('From Dev', env.from_dev);
  add('From Agent', env.from_agent);
  add('To Dev', env.to_dev);
  add('To Agent', env.to_agent);
  add('Status', env.status);
  add('Latency (ms)', env.latency_ms);
  if (env.redacted_fields?.length) add('Redacted Fields', env.redacted_fields.join(', '));
  if (Object.keys(p).length) {
    const json = JSON.stringify(p, null, 2);
    sections.push(`<dt>Payload</dt><dd class="wt-json">${h(json)}</dd>`);
  }
  return `<dl class="wt-detail">${sections.join('')}</dl>`;
}

export function wtToggle(id) {
  WT.openId = (WT.openId === id) ? null : id;
  wtPaintList();
}

export function wtVisible() {
  return document.getElementById('wt-list')?.offsetParent !== null;
}

export function wtPaintList() {
  const list = document.getElementById('wt-list');
  if (!list) return;
  const visible = WT.envelopes.filter(wtPassFilter).slice(-WT_CAP);
  list.innerHTML = visible.map((env, i) => wtRowHtml(env, i === visible.length - 1)).join('');
  const openRow = list.querySelector('.wt-row.wt-open');
  if (openRow) openRow.scrollIntoView({ block: 'nearest' });
}

export function wtPaintStats() {
  const stats = document.getElementById('wt-stats');
  if (!stats) return;
  WT.stats.total = WT.envelopes.length;
  stats.innerHTML = `<span>Total: ${WT.stats.total}</span> | <span class="wt-denied">Denied: ${WT.stats.denied}</span> | <span class="wt-offers">Offers: ${WT.stats.offers}</span> | <span class="wt-pushes">Pushes: ${WT.stats.pushes}</span>`;
}

export function wtIngest(env) {
  WT.envelopes.push(env);
  if (WT.envelopes.length > WT_CAP) WT.envelopes.shift();

  // Update stats
  WT.stats.total++;
  if (env.status === 'denied') WT.stats.denied++;
  if (env.intent === 'policy_counter_offer') WT.stats.offers++;
  if (env.intent === 'artifact_push') WT.stats.pushes++;

  if (wtVisible()) {
    wtPaintStats();
    if (wtPassFilter(env)) wtPaintList();
  }
}

export function wtTogglePause() {
  WT.paused = !WT.paused;
  document.querySelector('.wt-btn')?.classList.toggle('paused', WT.paused);
  if (!WT.paused) wtConnect();
}

export function wtClear() {
  WT.envelopes = [];
  WT.stats = { total: 0, denied: 0, offers: 0, pushes: 0 };
  WT.openId = null;
  wtPaintList();
  wtPaintStats();
}

export function wtSetFilter(intent) {
  if (intent === 'all') {
    WT.filter = new Set(['all']);
  } else {
    WT.filter.delete('all');
    if (WT.filter.has(intent)) WT.filter.delete(intent);
    else WT.filter.add(intent);
    if (!WT.filter.size) WT.filter.add('all');
  }
  document.querySelectorAll('.wt-filter-btn').forEach(b => {
    b.classList.toggle('active', WT.filter.has(b.dataset.intent));
  });
  wtPaintList();
}

export function wtConnect() {
  if (WT.es) { WT.es.close(); WT.es = null; }
  if (WT.paused) return;

  WT.es = new EventSource('/ui/api/wiretap/stream');
  WT.es.onmessage = e => {
    if (WT.paused) return;
    try {
      const env = JSON.parse(e.data);
      wtIngest(env);
    } catch { /* ignore */ }
  };
  WT.es.onerror = () => {
    setTimeout(wtConnect, 5000);
  };
}