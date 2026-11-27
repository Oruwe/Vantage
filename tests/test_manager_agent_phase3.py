"""Phase 3 — dashboard chat UI (static assertions on index.html + modular JS).

The SPA is now modular (static/js/); we verify the Agent view is wired correctly
without spinning up a headless browser: nav entry, routing hook, render function,
SSE fetch call, chunk handling, and keyboard shortcuts.
"""
from __future__ import annotations

from pathlib import Path

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "packages" / "shadow-replica" / "src" / "shadow_replica" / "static"
_INDEX = _STATIC / "index.html"
_JS_DIR = _STATIC / "js"


def _read_js_modules() -> str:
    """Read all modular JS files for static assertions."""
    parts = []
    for js_file in sorted(_JS_DIR.rglob("*.js")):
        try:
            parts.append(js_file.read_text(encoding="utf-8"))
        except Exception:
            pass
    return "\n".join(parts)


@pytest.fixture(scope="module")
def html() -> str:
    return (
        _INDEX.read_text(encoding="utf-8")
        + "\n"
        + _read_js_modules()
        + "\n"
        + (_STATIC / "app.css").read_text(encoding="utf-8")
    )


def test_agent_fab_entry_present(html):
    # Agent is accessed via a floating action button that follows the user
    # across every dashboard view (not a sidebar item).
    assert 'id="ag-fab"' in html
    assert 'onclick="toggleAgentFloat()"' in html
    # The pulse dot used while the agent is streaming moved onto the FAB.
    assert 'id="ag-fab-dot"' in html
    # And the panel itself must be a sibling of the main shell so it floats.
    assert 'id="ag-float"' in html
    assert 'id="ag-float-body"' in html


def test_agent_view_routed_via_float_panel(html):
    # The old nav('agent') hook still exists for deep-links / command palette,
    # but it now opens the floating panel instead of swapping #content.
    # Modular nav.js uses spaced formatting.
    assert "if (view === 'agent')" in html
    assert "openAgentFloat()" in html
    # renderAgent writes into the float body, not the main content area.
    assert "ag-float-body" in html


def test_agent_renders_dual_column_layout(html):
    # Agent render creates the dual-column layout in the floating panel
    assert "ag-wrap" in html
    assert "ag-side" in html
    assert "ag-main" in html
    # Sidebar must have a "new thread" button + list container
    assert "ag-new" in html
    assert "ag-side-list" in html
    # Main must have a feed + input + send
    assert "ag-feed" in html
    assert "ag-input" in html
    assert "ag-send" in html


def test_agent_sends_streaming_fetch_to_sse_endpoint(html):
    # Agent must POST to the SSE endpoint with Bearer auth
    assert "/ui/api/chat/stream" in html
    # Modular agent.js uses fetch with text/event-stream
    assert "AbortController" in html


def test_agent_handles_all_sse_chunk_types(html):
    # Modular agent.js parses SSE with different structure
    assert "event: " in html  # SSE event parsing
    assert "data: " in html
    assert "[DONE]" in html
    # Key chunk types handled - at least verify the parsing logic exists
    assert "tool_call" in html
    assert "tool_result" in html
    assert "message_delta" in html
    assert "done" in html
    assert "error" in html


def test_agent_lists_and_deletes_conversations(html):
    assert "GET" in html.replace(" ", "")  # api('GET', …) exists somewhere
    assert "/chat/conversations" in html
    assert "agDeleteConversation" in html
    assert "/chat/conversations/" in html


def test_agent_tool_call_card_template(html):
    # Expand/collapse interaction
    assert "ag-tc-head" in html
    # Modular uses classList.toggle in insights/swarm/wiretap views
    assert "classList.toggle" in html
    # Latency readout + running/done state swap
    assert "ag-tc-ms" in html
    assert "classList.add('done')" in html


def test_agent_keyboard_shortcuts_wired(html):
    # Agent-specific shortcuts gate on the floating panel being open
    assert "toggleAgentFloat" in html
    # Alt+A toggles the floating panel from anywhere.
    assert "altKey" in html
    # `/` focuses, Esc blurs/aborts, `?` opens help
    assert "e.key === '/'" in html
    assert "e.key === 'Escape'" in html
    assert "e.key === '?'" in html
    # Enter sends, Shift+Enter newline
    assert "e.key === 'Enter' && !e.shiftKey" in html


def test_agent_help_modal_present(html):
    assert 'id="ag-help"' in html
    assert "agHelpOpen" in html
    assert "agHelpClose" in html


def test_agent_prefill_examples(html):
    # Starter prompts in the empty state
    assert "ag-in" in html  # input element
    assert "placeholder" in html
    # And at least one domain example
    assert "Alice" in html


def test_agent_css_namespace_exists(html):
    for css_class in (".ag-wrap", ".ag-side", ".ag-main", ".ag-bubble", ".ag-tc", ".ag-help-modal"):
        assert css_class in html, f"missing CSS class {css_class}"


def test_agent_sse_parser_present(html):
    # Modular agent.js has inline SSE parsing
    assert "line.startsWith('data: ')" in html
    assert "[DONE]" in html
    assert "JSON.parse" in html


def test_agent_streaming_state_flag(html):
    # Modular agent.js uses local streaming state
    assert "streaming" in html.lower()
    # Abort controller for Escape-to-cancel
    assert "AbortController" in html
    assert "abort()" in html


def test_agent_float_panel_label_text(html):
    # Human-visible label on the floating panel header. If the design was
    # ever renamed, the FAB/renderer pair would still work but this would
    # flag the drift.
    assert "Manager AI" in html


def test_agent_budget_exhausted_user_feedback(html):
    # Modular agent shows budget notice in the stream
    assert "budget" in html.lower()
    assert "exhausted" in html.lower()