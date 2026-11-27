'use strict';

import { S, h, ini, chCfg, badge, api } from '../core.js';
import { showArtifact } from './artifacts.js';
import { openProbeModal } from './probe.js';

/* ══ Swarm Topology View ═════════════════════════════════════════════════ */

const SW = { stage: 'overview', selNode: null, nodes: [], edges: [] };

const SW_KIND = {
  ghost: { label: 'Ghost', color: 'var(--em)' },
  replica: { label: 'Replica', color: 'var(--p2)' },
  manager: { label: 'Manager', color: 'var(--te)' },
  subscriber_agent: { label: 'Subscriber', color: 'var(--vi)' },
};

export async function renderSwarm() {
  const el = document.getElementById('content');
  el.innerHTML = `
    <div class="ph"><div class="ph-title">Team Map</div><div class="ph-sub">Live topology of agents, probes & artifact flow</div></div>
    <div class="sw-toolbar">
      <div class="sw-stage-tabs">
        <button class="sw-tab${SW.stage === 'overview' ? ' active' : ''}" onclick="swRenderStage('overview')">Overview</button>
        <button class="sw-tab${SW.stage === 'probes' ? ' active' : ''}" onclick="swRenderStage('probes')">Live Probes</button>
        <button class="sw-tab${SW.stage === 'friction' ? ' active' : ''}" onclick="swRenderStage('friction')">Friction</button>
      </div>
      <button class="btn-sm" onclick="frictionRefresh()">↻ Refresh Friction</button>
    </div>
    <div id="sw-canvas" class="sw-canvas"></div>
    <div id="sw-detail" class="sw-detail"></div>`;

  await swLayout();
  swRenderStage(SW.stage);
}

async function swLayout() {
  // Fetch wiretap data for topology
  const res = await api('GET', '/wiretap/recent?limit=200');
  if (!res) return;
  const envelopes = res.items || [];

  // Build nodes: developers + agents
  const devMap = new Map();
  for (const d of S.developers) {
    devMap.set(d.developer_id, {
      id: `dev:${d.developer_id}`,
      label: d.name || d.developer_id,
      kind: 'ghost',
      dev: d,
      x: 0, y: 0,
    });
  }

  // Add agent nodes from wiretap
  const agentMap = new Map();
  for (const env of envelopes) {
    if (env.agent_kind && !agentMap.has(env.agent_kind)) {
      agentMap.set(env.agent_kind, {
        id: `agent:${env.agent_kind}`,
        label: SW_KIND[env.agent_kind]?.label || env.agent_kind,
        kind: env.agent_kind,
        color: SW_KIND[env.agent_kind]?.color || 'var(--tx2)',
        x: 0, y: 0,
      });
    }
  }

  SW.nodes = [...devMap.values(), ...agentMap.values()];

  // Build edges: dev -> agent (from wiretap), dev -> dev (from collisions/mentions)
  SW.edges = [];
  for (const env of envelopes) {
    if (env.developer_id && env.agent_kind) {
      SW.edges.push({ from: `dev:${env.developer_id}`, to: `agent:${env.agent_kind}`, type: 'probe' });
    }
  }

  // Simple force-directed layout (very basic)
  const cx = 400, cy = 300;
  SW.nodes.forEach((n, i) => {
    const angle = (i / SW.nodes.length) * Math.PI * 2;
    const r = 180;
    n.x = cx + Math.cos(angle) * r;
    n.y = cy + Math.sin(angle) * r;
  });
}

export function swRenderStage(stage) {
  SW.stage = stage;
  document.querySelectorAll('.sw-tab').forEach(b => b.classList.toggle('active', b.dataset.stage === stage));

  const canvas = document.getElementById('sw-canvas');
  if (!canvas) return;

  if (stage === 'overview') {
    swRenderOverview(canvas);
  } else if (stage === 'probes') {
    swRenderProbes(canvas);
  } else if (stage === 'friction') {
    swRenderFriction(canvas);
  }
}

function swRenderOverview(canvas) {
  const svgNS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(svgNS, 'svg');
  svg.setAttribute('viewBox', '0 0 800 600');
  svg.setAttribute('width', '100%');
  svg.setAttribute('height', '100%');
  svg.classList.add('sw-svg');

  // Draw edges
  for (const e of SW.edges) {
    const from = SW.nodes.find(n => n.id === e.from);
    const to = SW.nodes.find(n => n.id === e.to);
    if (!from || !to) continue;
    const line = document.createElementNS(svgNS, 'line');
    line.setAttribute('x1', from.x);
    line.setAttribute('y1', from.y);
    line.setAttribute('x2', to.x);
    line.setAttribute('y2', to.y);
    line.setAttribute('stroke', 'var(--bd2)');
    line.setAttribute('stroke-width', '1.5');
    line.setAttribute('stroke-dasharray', '4,4');
    svg.appendChild(line);
  }

  // Draw nodes
  for (const n of SW.nodes) {
    const g = document.createElementNS(svgNS, 'g');
    g.classList.add('sw-node');
    g.style.cursor = 'pointer';
    g.onclick = () => swSelectNode(n.id);

    const circle = document.createElementNS(svgNS, 'circle');
    circle.setAttribute('cx', n.x);
    circle.setAttribute('cy', n.y);
    circle.setAttribute('r', n.kind.startsWith('dev:') ? 24 : 18);
    circle.setAttribute('fill', n.color || SW_KIND[n.kind]?.color || 'var(--p2)');
    circle.setAttribute('stroke', 'var(--bg)');
    circle.setAttribute('stroke-width', '3');
    if (n.id === SW.selNode) circle.setAttribute('stroke', 'var(--em)');

    const text = document.createElementNS(svgNS, 'text');
    text.setAttribute('x', n.x);
    text.setAttribute('y', n.y + (n.kind.startsWith('dev:') ? 30 : 24));
    text.setAttribute('text-anchor', 'middle');
    text.setAttribute('fill', 'var(--tx)');
    text.setAttribute('font-size', '11');
    text.setAttribute('font-family', 'var(--font)');
    text.textContent = n.label.length > 14 ? n.label.slice(0, 12) + '…' : n.label;

    if (n.kind.startsWith('dev:') && S.status.online_devs?.includes(n.dev?.developer_id)) {
      const dot = document.createElementNS(svgNS, 'circle');
      dot.setAttribute('cx', n.x + 18);
      dot.setAttribute('cy', n.y - 18);
      dot.setAttribute('r', 6);
      dot.setAttribute('fill', 'var(--em)');
      dot.setAttribute('stroke', 'var(--bg)');
      dot.setAttribute('stroke-width', '2');
      g.appendChild(dot);
    }

    g.appendChild(circle);
    g.appendChild(text);
    svg.appendChild(g);
  }

  canvas.innerHTML = '';
  canvas.appendChild(svg);
  swRenderDetail();
}

function swRenderProbes(canvas) {
  canvas.innerHTML = `<div class="sw-probes">${S.developers.map(d => {
    const probe = S.liveProbes[d.developer_id];
    if (!probe) return '';
    return `<div class="sw-probe-card" onclick="openProbeModal('${h(d.developer_id)}')">
      <div class="sw-probe-hdr">
        <div class="sw-probe-av">${h(ini(d.name))}</div>
        <div><div class="sw-probe-name">${h(d.name)}</div><div class="sw-probe-status">● Live</div></div>
      </div>
      <div class="sw-probe-summary">${h(probe.fallback_summary || 'Active session')}</div>
    </div>`;
  }).join('')}</div>`;
}

function swRenderFriction(canvas) {
  canvas.innerHTML = '<div class="ph"><div class="ph-title">Friction Heatmap</div><div class="ph-sub">Cross-team collision & dependency friction</div></div><div id="friction-map"></div>';
  frictionApply();
}

function swSelectNode(id) {
  SW.selNode = id;
  swRenderStage(SW.stage);
}

function swRenderDetail() {
  const detail = document.getElementById('sw-detail');
  if (!SW.selNode) { detail.innerHTML = ''; return; }
  const n = SW.nodes.find(x => x.id === SW.selNode);
  if (!n) { detail.innerHTML = ''; return; }

  if (n.kind.startsWith('dev:')) {
    const d = n.dev;
    detail.innerHTML = `
      <div class="sw-detail-card">
        <div class="sw-detail-hdr">
          <div class="sw-detail-av">${h(ini(d.name))}</div>
          <div><div class="sw-detail-name">${h(d.name)}</div><div class="sw-detail-kind">Developer</div></div>
        </div>
        <div class="sw-detail-stats">
          <div><span class="sw-det-lbl">Artifacts</span><span class="sw-det-val">${d.artifact_count}</span></div>
          <div><span class="sw-det-lbl">Online</span><span class="sw-det-val">${S.status.online_devs?.includes(d.developer_id) ? 'Yes' : 'No'}</span></div>
        </div>
        <button class="btn-sm" onclick="nav('${h(d.developer_id)}')">Open Timeline</button>
        ${S.status.online_devs?.includes(d.developer_id) ? `<button class="btn-sm teal" onclick="openProbeModal('${h(d.developer_id)}')">Probe</button>` : ''}
      </div>`;
  } else {
    detail.innerHTML = `
      <div class="sw-detail-card">
        <div class="sw-detail-hdr">
          <div class="sw-detail-av" style="background:${n.color}">⚙</div>
          <div><div class="sw-detail-name">${h(n.label)}</div><div class="sw-detail-kind">Agent</div></div>
        </div>
        <p style="color:var(--tx2);font-size:12px">This agent participates in the Vantage topology.</p>
      </div>`;
  }
}

// Placeholders for friction
export async function frictionRefresh() { toast('Refreshing friction data…', 'info'); }
export function frictionApply() { }
export function swApplyInitiativeTint() { }
export function swApplyEdgeHeat() { }