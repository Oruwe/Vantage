'use strict';

import { S, h, api, fmt } from '../core.js';

/* ══ Performance View ══════════════════════════════════════════════════ */

const PF = { data: null };

export async function renderPerf() {
  const el = document.getElementById('content');
  el.innerHTML = '<div class="ph"><div class="ph-title">Performance</div><div class="ph-sub">System metrics & latency distributions</div></div><div id="perf-cards" class="perf-cards"></div>';

  await perfLoad();
  perfPaint();
}

export async function perfLoad() {
  const res = await api('GET', '/perf');
  if (!res) return;
  PF.data = res;
}

export function perfPaint() {
  const el = document.getElementById('perf-cards');
  if (!PF.data) { el.innerHTML = '<div class="loading"><div class="spinner"></div> Loading…</div>'; return; }

  const d = PF.data;
  el.innerHTML = `
    ${perfCard('HTTP Requests', {
      total: d.http_requests_total,
      rate: d.http_requests_rate,
      p50: d.http_p50,
      p95: d.http_p95,
      p99: d.http_p99,
    })}
    ${perfCard('LLM Calls', {
      total: d.llm_calls_total,
      rate: d.llm_calls_rate,
      p50: d.llm_p50,
      p95: d.llm_p95,
      p99: d.llm_p99,
    })}
    ${perfCard('Qdrant Ops', {
      total: d.qdrant_ops_total,
      rate: d.qdrant_ops_rate,
      p50: d.qdrant_p50,
      p95: d.qdrant_p95,
      p99: d.qdrant_p99,
    })}
    ${perfCard('Embedder', {
      total: d.embedder_total,
      rate: d.embedder_rate,
      p50: d.embedder_p50,
      p95: d.embedder_p95,
      p99: d.embedder_p99,
    })}

    <div class="perf-section">
      <h4>Agent Tool Calls</h4>
      ${perfCountersBlock(d.agent_tools || {})}
    </div>

    <div class="perf-section">
      <h4>Counters</h4>
      ${perfCountersBlock(d.counters || {})}
    </div>`;
}

function perfCard(key, stats) {
  return `<div class="perf-card">
    <div class="pf-hdr"><span class="pf-title">${h(key)}</span></div>
    <div class="pf-stats">
      <div class="pf-stat"><span class="pf-val">${stats.total?.toLocaleString() || 0}</span><span class="pf-lbl">Total</span></div>
      <div class="pf-stat"><span class="pf-val">${stats.rate?.toFixed(2) || 0}/s</span><span class="pf-lbl">Rate</span></div>
      <div class="pf-stat"><span class="pf-val">${_fmtMs(stats.p50)}</span><span class="pf-lbl">p50</span></div>
      <div class="pf-stat"><span class="pf-val">${_fmtMs(stats.p95)}</span><span class="pf-lbl">p95</span></div>
      <div class="pf-stat"><span class="pf-val">${_fmtMs(stats.p99)}</span><span class="pf-lbl">p99</span></div>
    </div>
    ${_perfQuantileBox(key, stats)}
  </div>`;
}

function _fmtMs(ms) {
  if (ms == null) return '–';
  if (ms < 1000) return ms.toFixed(1) + 'ms';
  return (ms / 1000).toFixed(2) + 's';
}

function _perfQuantileBox(label, val) {
  if (!val || val.p50 == null) return '';
  return `<div class="pf-quantile">
    <div class="pf-q-bar" style="--p50:${(val.p50 / (val.p99 || val.p50) * 100).toFixed(1)}%; --p95:${(val.p95 / (val.p99 || val.p50) * 100).toFixed(1)}%; --p99:100%"></div>
    <div class="pf-q-labels"><span>p50</span><span>p95</span><span>p99</span></div>
  </div>`;
}

function _perfBand(ms, key) {
  if (ms == null) return 'var(--tx3)';
  if (key === 'p50' && ms < 100) return 'var(--em)';
  if (key === 'p95' && ms < 500) return 'var(--em)';
  if (key === 'p99' && ms < 1000) return 'var(--em)';
  return 'var(--tx2)';
}

function perfCountersBlock(c) {
  if (!c || !Object.keys(c).length) return '<div class="muted">No counter data</div>';
  return `<table class="pf-table"><thead><tr><th>Counter</th><th>Value</th></tr></thead><tbody>
    ${Object.entries(c).sort((a, b) => b[1] - a[1]).map(([k, v]) => `<tr><td>${h(k)}</td><td>${v.toLocaleString()}</td></tr>`).join('')}
  </tbody></table>`;
}