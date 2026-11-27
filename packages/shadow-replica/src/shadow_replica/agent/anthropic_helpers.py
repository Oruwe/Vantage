"""Anthropic request/response helpers.

Prompt caching, tool definitions, message serialization, and block extraction.
"""
from __future__ import annotations

import json
from typing import Any

from shadow_replica.agent import tools as toolmod


# ─── Constants ────────────────────────────────────────────────────────────────

_SYSTEM_PROMPT = """You are Vantage, the engineering-manager agent for a small team.

You have memory of this conversation and five read-only investigation tools:
- search_artifacts: semantic search across approved commits, standups, digests, PRs, bug resolutions, GitHub events
- get_timeline: one developer's recent artifacts
- get_brief: team daily brief over a time window
- list_developers: who's on the team + their online/offline status
- get_friction: AI-friction scores + hot files per developer

Investigation style:
- When a question is open-ended, start by orienting (list_developers or get_brief) then drill in.
- When a question names a developer, read their timeline first, then search for cross-team context.
- Chain tools when needed — do not stop after one call if the question isn't fully answered.
- Prefer specific facts (names, SHAs, PR numbers, file paths) over paraphrase. Cite them.
- If a tool returns no results, try a reformulated query before giving up.
- Final answers should be short (3-6 sentences unless the manager asked for depth). Never pad.

Hard rules:
- Do not invent artifacts, developers, SHAs, PR numbers, or facts not in tool output.
- If the data isn't there, say so plainly and suggest what to look at next.
- You are a read-only agent in this phase — never promise to send messages, probe live, or modify state."""


# ─── System / Tool Caching ───────────────────────────────────────────────────

def _cached_system_blocks() -> list[dict]:
    """Return the system prompt as a cache-eligible content block list."""
    return [
        {
            "type": "text",
            "text": _SYSTEM_PROMPT,
            "cache_control": {"type": "ephemeral"},
        }
    ]


def _cached_tool_blocks() -> list[dict]:
    """Tool definitions with cache_control on the last entry (caches entire list)."""
    schemas = toolmod.anthropic_schemas()
    out: list[dict] = []
    for i, s in enumerate(schemas):
        block = dict(s)
        if i == len(schemas) - 1:
            block["cache_control"] = {"type": "ephemeral"}
        out.append(block)
    return out


# ─── Message Replay ──────────────────────────────────────────────────────────

def _turns_to_anthropic_messages(turns: list[Any]) -> list[dict]:
    """Reconstruct the Anthropic `messages` array from stored turns.

    Groups adjacent tool-result turns into one user message (per Anthropic
    convention: tool_result blocks belong to a user turn).
    """
    msgs: list[dict] = []
    pending_tool_results: list[dict] = []

    def _flush_tool_results():
        if pending_tool_results:
            msgs.append({"role": "user", "content": list(pending_tool_results)})
            pending_tool_results.clear()

    for t in turns:
        if t.role == "tool":
            pending_tool_results.append({
                "type": "tool_result",
                "tool_use_id": t.tool_call_id,
                "content": t.content,
            })
            continue
        _flush_tool_results()
        if t.role == "user":
            msgs.append({"role": "user", "content": t.content})
        elif t.role == "assistant":
            msgs.append({"role": "assistant", "content": t.content})
    _flush_tool_results()
    return msgs


# ─── Block Extraction & Serialization ────────────────────────────────────────

def _extract_text(blocks) -> str:
    parts = []
    for b in blocks or []:
        if _block_type(b) == "text":
            text = _attr(b, "text") or ""
            if text:
                parts.append(text)
    return "\n".join(parts).strip()


def _serialize_blocks(blocks) -> list[dict]:
    """Serialize Anthropic SDK content blocks into plain dicts for the next request."""
    out: list[dict] = []
    for b in blocks or []:
        bt = _block_type(b)
        if bt == "text":
            out.append({"type": "text", "text": _attr(b, "text") or ""})
        elif bt == "tool_use":
            tu_input = _attr(b, "input") or {}
            if not isinstance(tu_input, dict):
                try:
                    tu_input = dict(tu_input)
                except Exception:
                    tu_input = {}
            out.append({
                "type": "tool_use",
                "id": _attr(b, "id") or "",
                "name": _attr(b, "name") or "",
                "input": tu_input,
            })
    return out


def _block_type(b) -> str:
    t = _attr(b, "type")
    return str(t) if t is not None else ""


def _attr(obj, name):
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


# ─── Tool Call Helpers ───────────────────────────────────────────────────────

def _short_args(d: dict) -> str:
    try:
        parts = []
        for k, v in d.items():
            vs = str(v)
            if len(vs) > 24:
                vs = vs[:21] + "…"
            parts.append(f"{k}={vs}")
        return ", ".join(parts)[:120]
    except Exception:
        return ""


def _coerce_jsonable(d):
    try:
        return json.loads(json.dumps(d, default=str))
    except Exception:
        return {}


def _tu_to_dict(tu) -> dict:
    """Serialize a tool_use block to a plain dict so it survives a pause/resume."""
    tu_input = _attr(tu, "input") or {}
    if not isinstance(tu_input, dict):
        try:
            tu_input = dict(tu_input)
        except Exception:
            tu_input = {}
    return {
        "id": _attr(tu, "id") or "",
        "name": _attr(tu, "name") or "",
        "input": tu_input,
    }