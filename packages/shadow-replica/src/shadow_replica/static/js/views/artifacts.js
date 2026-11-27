'use strict';

import { h, chCfg, badge, ago, fmt } from '../core.js';
import { showModal, closeModal } from '../components/modal.js';
import { copyToClipboard } from '../repos.js';

/* ══ Artifacts ═════════════════════════════════════════════════════════ */
export function showArtifact(item) {
  const meta = metaRow(item);
  const body = buildArtifactHtml(item.channel, item.payload, meta);
  showModal(badge(item.channel) + ' ' + h(item.developer_name), h(item.summary || item.channel), body);
}

function metaRow(item) {
  const ts = fmt(item.received_at);
  return `<div class="a-meta">${ts} · ${badge(item.channel)} · ${h(item.developer_name)}</div>`;
}

function buildArtifactHtml(ch, p, meta) {
  const sections = [];
  const add = (lbl, html, cls) => {
    if (html && html.trim()) sections.push(`<div class="a-sec"><div class="a-lbl${cls ? ' ' + cls : ''}">${lbl}</div>${html}</div>`);
  };

  // Common fields
  if (p.title) add('Title', `<div class="a-val">${h(p.title)}</div>`);
  if (p.summary) add('Summary', `<div class="a-val">${h(p.summary)}</div>`);

  // Commit report
  if (ch === 'commit_report') {
    if (p.commits) {
      const rows = p.commits.map(c => `<tr><td>${h(c.sha?.slice(0, 8))}</td><td>${h(c.message?.split('\n')[0])}</td><td>${h(c.files?.join(', '))}</td></tr>`).join('');
      add('Commits', `<table class="a-tbl"><thead><tr><th>SHA</th><th>Message</th><th>Files</th></tr></thead><tbody>${rows}</tbody></table>`);
    }
    if (p.branch) add('Branch', `<code>${h(p.branch)}</code>`);
    if (p.repo) add('Repo', `<code>${h(p.repo)}</code>`);
  }

  // Weekly digest
  if (ch === 'weekly_digest') {
    if (p.highlights?.length) add('Highlights', blist(p.highlights));
    if (p.focus_areas?.length) add('Focus Areas', blist(p.focus_areas));
    if (p.blockers?.length) add('Blockers', blist(p.blockers, 'a-blocker'));
    if (p.next_week?.length) add('Next Week', blist(p.next_week));
  }

  // Standup
  if (ch === 'standup') {
    if (p.yesterday?.length) add('Yesterday', blist(p.yesterday));
    if (p.today?.length) add('Today', blist(p.today));
    if (p.blockers?.length) add('Blockers', blist(p.blockers, 'a-blocker'));
  }

  // PR draft
  if (ch === 'pr_draft') {
    if (p.title) add('PR Title', `<div class="a-val">${h(p.title)}</div>`);
    if (p.body) add('Description', `<div class="a-val" style="white-space:pre-wrap">${h(p.body)}</div>`);
    if (p.files?.length) add('Files', blist(p.files, 'a-file'));
    if (p.base_branch) add('Base', `<code>${h(p.base_branch)}</code>`);
    if (p.head_branch) add('Head', `<code>${h(p.head_branch)}</code>`);
  }

  // Live probe
  if (ch === 'live_probe') {
    if (p.snapshot) {
      const s = p.snapshot;
      if (s.cwd) add('Working Dir', `<code>${h(s.cwd)}</code>`);
      if (s.agent_kind) add('Agent', `<span class="badge b-probe">${h(s.agent_kind)}</span>`);
      if (s.activity_signals) {
        const as = s.activity_signals;
        if (as.primary_activity) add('Activity', `<span class="act-badge act-${as.primary_activity}">${h(as.primary_activity)}</span>`);
        if (as.files_recently_touched?.length) add('Recent Files', blist(as.files_recently_touched.slice(0, 5), 'a-file'));
        if (as.last_user_intent) add('Last Intent', `<div class="a-val" style="font-style:italic;color:var(--tx2)">${h(as.last_user_intent)}</div>`);
      }
      if (s.last_turns?.length) {
        const turnsHtml = s.last_turns.slice(-3).map(t => `
          <div class="a-turn">
            <div class="a-turn-role">${h(t.role)}</div>
            <div class="a-turn-content">${h(t.content_excerpt || '')}</div>
          </div>`).join('');
        add('Recent Turns', turnsHtml);
      }
    }
    if (p.policy_decision) add('Policy Decision', `<span class="badge ${p.policy_decision.includes('allow') ? 'b-em' : 'b-re'}">${h(p.policy_decision)}</span>`);
    if (p.fallback_summary) add('Summary', `<div class="a-val">${h(p.fallback_summary)}</div>`);
  }

  // GitHub event
  if (ch === 'github_event') {
    if (p.event_type) add('Event', `<span class="badge b-github">${h(p.event_type)}</span>`);
    if (p.repo) add('Repo', `<code>${h(p.repo)}</code>`);
    if (p.action) add('Action', `<div class="a-val">${h(p.action)}</div>`);
    if (p.payload) add('Payload', codeBlock(JSON.stringify(p.payload, null, 2), 'gh-payload'));
  }

  // Bug resolution
  if (ch === 'bug_resolution') {
    if (p.error_signature) add('Error', `<div class="a-val" style="font-family:var(--mono);font-size:12px">${h(p.error_signature)}</div>`);
    if (p.resolution) add('Resolution', `<div class="a-val" style="white-space:pre-wrap">${h(p.resolution)}</div>`);
    if (p.files_touched?.length) add('Files Touched', blist(p.files_touched, 'a-file'));
    if (p.tools_used?.length) add('Tools Used', blist(p.tools_used));
    if (p.attempt_count) add('Attempts', `<span class="badge b-digest">${p.attempt_count}</span>`);
  }

  // Generic fallback
  if (!sections.length && p && typeof p === 'object') {
    add('Full Payload', codeBlock(JSON.stringify(p, null, 2), 'full-payload'));
  }

  return meta + sections.join('');
}

function codeBlock(code, id) {
  const btnId = `cp-${id}-${Math.random().toString(36).slice(2)}`;
  return `<div class="a-code-wrap">
    <button class="a-cp-btn" id="${btnId}" onclick="copyToClipboard(${JSON.stringify(code)}, this)">Copy</button>
    <pre class="a-code" id="${id}"><code>${h(code)}</code></pre>
  </div>`;
}

function copyBlock(id, text, btn) {
  copyToClipboard(text, btn);
}

function sec(lbl, body, cls) {
  return `<div class="a-sec"><div class="a-lbl${cls ? ' ' + cls : ''}">${lbl}</div>${body}</div>`;
}

function blist(arr, itemCls) {
  if (!arr?.length) return '';
  return `<ul class="a-list${itemCls ? ' ' + itemCls : ''}">${arr.map(v => `<li>${h(v)}</li>`).join('')}</ul>`;
}

function fileTags(files) {
  if (!files?.length) return '';
  return files.map(f => `<span class="a-file-tag">${h(f)}</span>`).join(' ');
}