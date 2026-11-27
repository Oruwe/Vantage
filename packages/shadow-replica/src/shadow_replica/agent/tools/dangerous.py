"""Dangerous tools requiring manager confirmation.

These tools interact with live developer sessions and require explicit
manager approval before execution.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from shadow_replica.agent.tools.base import tool, ToolContext

if TYPE_CHECKING:
    pass


@tool(
    name="probe_live",
    description=(
        "Fire a live WebSocket probe at a developer's ghost to see what "
        "files they're actively touching, their inferred current intent, "
        "and recent session turns. REQUIRES manager confirmation — this is "
        "visible to the developer in their local UI. Use when a stale "
        "timeline isn't enough and real-time context would unblock the "
        "manager's question."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "developer_id": {"type": "string"},
            "repo_hint": {"type": "string", "description": "Optional — scope the probe to one repo"},
        },
        "required": ["developer_id"],
    },
    requires_confirmation=True,
)
async def probe_live(ctx: ToolContext, args: dict) -> dict:
    """Fire a live WebSocket probe at a developer's ghost."""
    from vantage.schemas import ProbeRequest
    from shadow_replica.resilience.fallback import generate_fallback

    developer_id = (args.get("developer_id") or "").strip()
    repo_hint = (args.get("repo_hint") or "").strip()
    if not developer_id:
        return {"error": "developer_id required"}

    matched = next((d for d in ctx.cfg.trusted_devs if d.developer_id == developer_id), None)
    sub_id = matched.subscriber_id if matched else ""
    req = ProbeRequest(subscriber_id=sub_id, repo_hint=repo_hint)
    try:
        resp = await ctx.hub.probe(developer_id, req)
    except Exception as exc:
        return {"error": f"probe failed: {exc}"}

    if resp is not None:
        if resp.snapshot and resp.snapshot.activity_signals:
            try:
                ctx.hub.cache_activity(
                    developer_id,
                    resp.snapshot.activity_signals,
                    resp.snapshot.captured_at,
                )
            except Exception:
                pass
        payload = resp.model_dump(mode="json")
        return {
            "developer_id": developer_id,
            "status": "probed",
            "policy_decision": payload.get("policy_decision"),
            "snapshot": payload.get("snapshot"),
            "fallback_summary": payload.get("fallback_summary", ""),
            "staleness_seconds": payload.get("staleness_seconds", 0),
        }

    try:
        fb = generate_fallback(ctx.store, developer_id, hub=ctx.hub)
        fb.request_id = req.request_id
        payload = fb.model_dump(mode="json")
    except Exception as exc:
        return {"developer_id": developer_id, "status": "offline", "error": f"fallback failed: {exc}"}
    return {
        "developer_id": developer_id,
        "status": "offline",
        "policy_decision": payload.get("policy_decision"),
        "fallback_summary": payload.get("fallback_summary", ""),
        "staleness_seconds": payload.get("staleness_seconds", 0),
    }


@tool(
    name="ask_dev",
    description=(
        "Ask one developer's ghost a free-form question. The question "
        "surfaces in their local X-Ray Studio and their ghost LLM composes "
        "an answer scoped to approved content. REQUIRES manager confirmation."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "developer_id": {"type": "string"},
            "question": {"type": "string"},
        },
        "required": ["developer_id", "question"],
    },
    requires_confirmation=True,
)
async def ask_dev(ctx: ToolContext, args: dict) -> dict:
    """Fan a free-form question to one developer's ghost."""
    developer_id = (args.get("developer_id") or "").strip()
    question = (args.get("question") or "").strip()
    if not developer_id:
        return {"error": "developer_id required"}
    if not question:
        return {"error": "question required"}
    try:
        results = await ctx.hub.converse(question, developer_ids=[developer_id])
    except Exception as exc:
        return {"error": f"ask_dev failed: {exc}"}
    answer = results[0] if results else {"developer_id": developer_id, "status": "offline", "answer": ""}
    return {
        "developer_id": developer_id,
        "question": question,
        "status": answer.get("status", ""),
        "answer": answer.get("answer", ""),
        "latency_ms": answer.get("latency_ms"),
    }