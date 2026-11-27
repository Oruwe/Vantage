"""Collisions, resolutions, and GitHub events tools."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
from typing import TYPE_CHECKING

from shadow_replica.agent.tools.base import tool, ToolContext

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)


@tool(
    name="get_collisions",
    description=(
        "Pre-commit semantic collision radar. Returns pairs of developers "
        "whose recent work is either semantically similar (embedding cosine) "
        "or shares file paths. Severity: high / medium / low. Use when the "
        "manager asks about overlapping work or merge-conflict risk."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "hours": {"type": "integer", "description": "Lookback window in hours (1-336, default 48)"},
            "limit": {"type": "integer", "description": "Max collisions returned (1-50, default 10)"},
        },
    },
)
async def get_collisions(ctx: ToolContext, args: dict) -> dict:
    from shadow_replica.collision.semantic import SemanticCollisionDetector
    hours = int(args.get("hours") or 48)
    hours = max(1, min(hours, 24 * 14))
    limit = int(args.get("limit") or 10)
    limit = max(1, min(limit, 50))
    dev_name_map = {d.developer_id: d.name for d in ctx.cfg.trusted_devs}
    det = SemanticCollisionDetector(ctx.store)
    items = await det.scan_recent(
        hours=hours,
        max_collisions=limit,
        dev_name_map=dev_name_map,
    )
    return {
        "hours": hours,
        "count": len(items),
        "collisions": [c.model_dump(mode="json") for c in items],
    }


@tool(
    name="get_resolutions",
    description=(
        "Search bug_resolution artifacts — captured struggle-then-success "
        "patterns from developer sessions. With a query, performs semantic "
        "search; without, returns the latest. Each result has an error "
        "signature + a one-line fix summary. Use for 'has anyone hit this "
        "error before?' questions."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Optional — error text or symptom to search for"},
            "limit": {"type": "integer", "description": "Max results (1-50, default 10)"},
        },
    },
)
async def get_resolutions(ctx: ToolContext, args: dict) -> dict:
    q = str(args.get("query") or "").strip()
    limit = int(args.get("limit") or 10)
    limit = max(1, min(limit, 50))
    dev_name_map = {d.developer_id: d.name for d in ctx.cfg.trusted_devs}
    items = []
    if q:
        try:
            hits = await ctx.store.semantic_search(
                query=q, channel="bug_resolution", limit=limit,
            )
            for hit in hits:
                payload = hit.get("payload", {}) or {}
                items.append({
                    "approval_id": hit.get("approval_id", ""),
                    "developer_id": hit.get("developer_id", ""),
                    "developer_name": dev_name_map.get(hit.get("developer_id", ""), hit.get("developer_id", "")),
                    "received_at": hit.get("received_at", ""),
                    "score": hit.get("score"),
                    "error_signature": payload.get("error_signature", "")[:120],
                    "fix_summary": payload.get("fix_summary", "")[:200],
                    "repo": payload.get("repo", ""),
                })
            if items:
                return {"query": q, "count": len(items), "resolutions": items}
        except Exception as exc:
            logger.debug("resolutions semantic_search failed: %s", exc)
    rows = ctx.store.list_all(limit=500, channel="bug_resolution")
    q_low = q.lower()
    for row in rows:
        try:
            payload = json.loads(row.payload_json)
        except Exception:
            continue
        if q_low:
            hay = " ".join([
                str(payload.get("error_signature", "")),
                str(payload.get("fix_summary", "")),
            ]).lower()
            if q_low not in hay:
                continue
        items.append({
            "approval_id": row.approval_id,
            "developer_id": row.developer_id,
            "developer_name": dev_name_map.get(row.developer_id, row.developer_id),
            "received_at": row.received_at,
            "error_signature": payload.get("error_signature", "")[:120],
            "fix_summary": payload.get("fix_summary", "")[:200],
            "repo": payload.get("repo", ""),
        })
        if len(items) >= limit:
            break
    return {"query": q, "count": len(items), "resolutions": items}


@tool(
    name="get_github_events",
    description=(
        "Return recent GitHub events (PR open/close/review, pushes, CI "
        "results) over the last N days, optionally filtered to one developer. "
        "Each event includes event_type, PR number, summary, and a followup "
        "summary when the replica probed the dev's live session."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "developer_id": {"type": "string", "description": "Optional — filter to one dev"},
            "days": {"type": "integer", "description": "Lookback window in days (1-60, default 7)"},
            "limit": {"type": "integer", "description": "Max events (1-100, default 20)"},
        },
    },
)
async def get_github_events(ctx: ToolContext, args: dict) -> dict:
    developer_id = (args.get("developer_id") or "").strip() or None
    days = int(args.get("days") or 7)
    days = max(1, min(days, 60))
    limit = int(args.get("limit") or 20)
    limit = max(1, min(limit, 100))
    period_start = datetime.now(timezone.utc) - timedelta(days=days)

    if developer_id:
        rows = ctx.store.list_for_developer(developer_id, channel="github_event", limit=limit * 2)
    else:
        rows = ctx.store.list_all(channel="github_event", limit=limit * 4)

    dev_name_map = {d.developer_id: d.name for d in ctx.cfg.trusted_devs}
    out = []
    for row in rows:
        ts_s = getattr(row, "received_at", "") or ""
        try:
            s2 = ts_s.replace("Z", "+00:00") if ts_s.endswith("Z") else ts_s
            dt = datetime.fromisoformat(s2)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if dt < period_start:
            continue
        try:
            payload = json.loads(row.payload_json)
        except Exception:
            continue
        out.append({
            "approval_id": row.approval_id,
            "developer_id": row.developer_id,
            "developer_name": dev_name_map.get(row.developer_id, row.developer_id),
            "event_type": payload.get("event_type", ""),
            "action": payload.get("action", ""),
            "repo": payload.get("repo", ""),
            "pr_number": payload.get("pr_number"),
            "title": payload.get("title", "")[:200],
            "summary": payload.get("summary", "")[:200],
            "url": payload.get("url", ""),
            "received_at": row.received_at,
            "followup_summary": payload.get("followup_summary", "")[:200],
            "followup_status": payload.get("followup_status", ""),
        })
        if len(out) >= limit:
            break
    return {"count": len(out), "events": out}