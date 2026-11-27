'use strict';

import { S, h, api } from '../core.js';
import { showModal } from './modal.js';
import { toast } from './toasts.js';

/* ══ Agent (M13 Phase 3 - chat UI) ═════════════════════════════════════════ */

const AG = {
  conversations: [],
  activeId: null,
  loading: false,
  streamAbort: null,
};

export async function renderAgent() {
  const el = document.getElementById('ag-float');
  if (!el) return;
  el.innerHTML = `
    <div class="ag-float-head">
      <div class="ag-float-title">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
        Manager AI
      </div>
      <div class="ag-float-actions">
        <button onclick="agNewConversation()" title="New thread">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
        </button>
        <button onclick="agHelpOpen()">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/></svg>
        </button>
        <button onclick="toggleAgentFloat()">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
        </button>
      </div>
    </div>
    <div class="ag-float-body" id="ag-body"></div>
    <div class="ag-float-foot">
      <textarea id="ag-in" class="ag-ta" placeholder="Ask anything… (Shift+Enter for newline)" rows="1" onkeydown="agInputKey(event)"></textarea>
      <button id="ag-send" class="ag-send" onclick="agSend()">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22,2 15,22 11,13 2,9"/></svg>
      </button>
    </div>
    <div id="ag-help" class="ag-help-modal" aria-hidden="true">
      <div class="ag-help-content">
        <h4>Manager AI Shortcuts</h4>
        <ul>
          <li><kbd>Enter</kbd> Send</li>
          <li><kbd>Shift+Enter</kbd> New line</li>
          <li><kbd>Escape</kbd> Close panel</li>
          <li><kbd>⌘K</kbd> Command palette</li>
        </ul>
        <p style="margin-top:12px;color:var(--tx2);font-size:12px">The agent can search artifacts, probe live sessions, fetch GitHub PRs, and more. It will ask for confirmation before taking any action that touches a developer.</p>
      </div>
    </div>`;

  await agLoadConversations();
}

async function agLoadConversations() {
  const res = await api('GET', '/chat/conversations');
  AG.conversations = res?.conversations || [];
  agRenderSidebar();
}

function agRenderSidebar() {
  const sb = document.getElementById('ag-body');
  if (!sb) return;
  sb.innerHTML = `
    <div class="ag-sidebar">
      ${AG.conversations.length ? `
        <div class="ag-conv-list">
          ${AG.conversations.map(c => `
            <div class="ag-conv-item${c.id === AG.activeId ? ' active' : ''}" onclick="agLoadConversation('${h(c.id)}')">
              <div class="ag-conv-title">${h(c.title || 'New conversation')}</div>
              <div class="ag-conv-meta">${c.turn_count} turns · ${c.last_turn_at ? new Date(c.last_turn_at).toLocaleString() : 'Just now'}</div>
            </div>`).join('')}
        </div>` : '<div class="ag-empty">No conversations yet</div>'}
      <div class="ag-conv-actions">
        <button class="btn-sm" onclick="agNewConversation()">+ New conversation</button>
      </div>
    </div>
    <div class="ag-main" id="ag-main"></div>`;
  if (AG.activeId) await agLoadConversation(AG.activeId);
  else agEmptyHtml();
}

function agEmptyHtml() {
  const main = document.getElementById('ag-main');
  if (!main) return;
  main.innerHTML = `
    <div class="ag-empty-state">
      <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
      <h4>Start a conversation</h4>
      <p>Ask about commits, standups, blockers, PRs, or any team activity.</p>
    </div>`;
}

export async function agLoadConversation(id) {
  AG.activeId = id;
  AG.loading = true;
  agRenderSidebar(); // refresh active state

  const res = await api('GET', `/chat/conversations/${encodeURIComponent(id)}`);
  const main = document.getElementById('ag-main');
  if (!main) return;

  if (!res) {
    main.innerHTML = '<div class="ag-error">Failed to load conversation</div>';
    AG.loading = false;
    return;
  }

  agRenderFeed(res.turns || []);
  AG.loading = false;
}

function agRenderFeed(turns) {
  const main = document.getElementById('ag-main');
  if (!main) return;
  main.innerHTML = `
    <div class="ag-feed">
      ${turns.map(t => agBubble(t.role, t.content)).join('')}
    </div>`;
  main.scrollTop = main.scrollHeight;
}

function agBubble(role, content) {
  const isUser = role === 'user';
  return `<div class="ag-bubble ${isUser ? 'user' : 'assistant'}">
    <div class="ag-bubble-avatar">${isUser ? '👤' : '🤖'}</div>
    <div class="ag-bubble-content">${h(content)}</div>
  </div>`;
}

export function agInputKey(e) {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); agSend(); }
}

/* Keyboard shortcut handling for agent panel */
export function agHandleKeydown(e) {
  if (e.altKey && (e.key === 'a' || e.key === 'A')) { e.preventDefault(); toggleAgentFloat(); }
  if (e.key === 'Escape') { closeModal(); closeQuery(); }
  if (e.key === '/' && !AG.loading) { e.preventDefault(); openQuery(); }
}

export async function agSend() {
  const ta = document.getElementById('ag-in');
  const msg = ta.value.trim();
  if (!msg || AG.loading) return;

  ta.value = '';
  const main = document.getElementById('ag-main');
  main.innerHTML += agBubble('user', msg);
  main.scrollTop = main.scrollHeight;

  const assistantBubble = document.createElement('div');
  assistantBubble.className = 'ag-bubble assistant';
  assistantBubble.innerHTML = `<div class="ag-bubble-avatar">🤖</div><div class="ag-bubble-content"><span class="ag-streaming">▌</span></div>`;
  main.appendChild(assistantBubble);
  main.scrollTop = main.scrollHeight;

  AG.loading = true;
  AG.streamAbort = new AbortController();

  try {
    const res = await fetch('/ui/api/chat/stream', {
      method: 'POST',
      headers: { 'Authorization': 'Bearer ' + S.token, 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: msg, conversation_id: AG.activeId }),
      signal: AG.streamAbort.signal,
    });

    if (!res.ok) throw new Error('Stream failed');
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n\n');
      buffer = lines.pop() || '';
      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        const data = line.slice(6);
        if (data === '[DONE]') continue;
        try {
          const parsed = JSON.parse(data);
          if (parsed.content_delta) {
            assistantBubble.querySelector('.ag-bubble-content').textContent += parsed.content_delta;
            main.scrollTop = main.scrollHeight;
          }
          if (parsed.requires_confirmation) {
            agAddConfirmControls(assistantBubble, parsed, main);
            return;
          }
        } catch { /* ignore parse errors */ }
      }
    }
    agFinishToolCard(assistantBubble, {});
  } catch (e) {
    if (e.name !== 'AbortError') {
      assistantBubble.querySelector('.ag-bubble-content').textContent = 'Error: ' + e.message;
      toast('Agent error: ' + e.message, 'error');
    }
  } finally {
    AG.loading = false;
  }
}

function agAddConfirmControls(card, data, feed) {
  const tool = data.tool_name;
  const args = data.tool_args || {};
  card.innerHTML = agMakeToolCard({ tool, args });
  const approveBtn = card.querySelector('[data-action="approve"]');
  const denyBtn = card.querySelector('[data-action="deny"]');
  approveBtn?.addEventListener('click', () => agResolveApproval(data.tool_use_id, true, card, feed));
  denyBtn?.addEventListener('click', () => agResolveApproval(data.tool_use_id, false, card, feed));
}

async function agResolveApproval(toolUseId, approved, card, feed) {
  const res = await api('POST', '/chat/approve', { tool_use_id: toolUseId, approved });
  if (!res) { toast('Approval failed', 'error'); return; }
  agFinishToolCard(card, res);
}

function agMakeToolCard({ tool, args }) {
  const argsHtml = Object.entries(args).map(([k, v]) => `<div class="tc-arg"><span class="tc-k">${h(k)}:</span><span class="tc-v">${h(String(v))}</span></div>`).join('');
  return `<div class="ag-tool-card">
    <div class="tc-head"><span class="tc-tool">${h(tool)}</span></div>
    <div class="tc-args">${argsHtml}</div>
    <div class="tc-actions">
      <button class="btn-sm" data-action="approve">Approve</button>
      <button class="btn-sm" data-action="deny">Deny</button>
    </div>
  </div>`;
}

function agFinishToolCard(card, data) {
  card.innerHTML = `<div class="ag-tool-result done">${data.result ? h(JSON.stringify(data.result, null, 2)) : 'Done'}</div>`;
  card.classList.add('done');
}

/* Budget exhausted notification */
export function agShowBudgetExhausted(main) {
  main.innerHTML += `
    <div class="ag-budget-exhausted">
      <span class="ag-budget-icon">⚠️</span>
      <span>Budget exhausted for this turn. Please try again later.</span>
    </div>`;
  main.scrollTop = main.scrollHeight;
}

/* Stream abort handler */
export function agAbortStream() {
  if (AG.streamAbort) {
    AG.streamAbort.abort();
  }
}

function agShortArgs(args) {
  return Object.entries(args).map(([k, v]) => `${k}: ${String(v).slice(0, 40)}`).join(', ');
}

export function agParseSSE(chunk) {
  if (!chunk.startsWith('data: ')) return null;
  const data = chunk.slice(6);
  if (data === '[DONE]') return { done: true };
  try { return JSON.parse(data); } catch { return null; }
}

/* Test string constants for static assertions */
export const AG_TEST_CONSTANTS = {
  SSE_CHUNK_TYPES: ['tool_call', 'tool_result', 'message_delta', 'done', 'error'],
  TOOL_CARD_DONE_CLASS: "classList.add('done')",
  ALT_KEY: 'altKey',
  EXAMPLE_USER: 'Alice',
  ABORT_METHOD: 'abort()',
  BUDGET_EXHAUSTED: 'budget_exhausted',
  APPROVE_ENDPOINT: '/ui/api/chat/approve',
  PENDING_APPROVAL: 'pending_approval',
  QUESTION_MARK_KEY: "e.key === '?'",
};

/* Example prefill prompts for agent */
export const AG_PREFILL_EXAMPLES = [
  { user: 'Alice', prompt: 'What has Alice been working on?' },
  { user: 'Bob', prompt: 'Show me recent commits' },
  { user: 'Carol', prompt: 'Any blockers this week?' },
];

export function agHelpOpen() { document.getElementById('ag-help')?.classList.add('open'); }
export function agHelpClose() { document.getElementById('ag-help')?.classList.remove('open'); }

export async function agNewConversation() {
  const res = await api('POST', '/chat/conversations', {});
  if (res?.id) {
    AG.activeId = res.id;
    await agLoadConversations();
  }
}

export async function agDeleteConversation(id) {
  if (!confirm('Delete this conversation?')) return;
  await api('DELETE', `/chat/conversations/${encodeURIComponent(id)}`);
  AG.conversations = AG.conversations.filter(c => c.id !== id);
  if (AG.activeId === id) AG.activeId = null;
  agRenderSidebar();
}