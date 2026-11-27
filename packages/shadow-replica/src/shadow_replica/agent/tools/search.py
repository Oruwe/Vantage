"""Search and timeline tools - read-only queries."""
from __future__ import annotations

from typing import TYPE_CHECKING

from shadow_replica.agent.tools.base import tool, ToolContext

if TYPE_CHECKING:
    pass


def _summary_from(channel: str, payload: dict) -> str:
    """Extract a one-line summary from an artifact payload."""
    try:
        ch = (channel or "").lower()
        if ch == "commit_report":
            msg = payload.get("author_msg") or payload.get("generated_summary", "")
            return str(msg)[:160]
        if ch == "weekly_digest":
            highlights = payload.get("highlights", [])
            return (highlights[0] if highlights else "Weekly digest")[:160]
        if ch == "standup":
            today = payload.get("today", [])
            return (today[0] if today else "Standup")[:160]
        if ch == "pr_draft":
            return str(payload.get("title", "PR draft"))[:160]
        if ch == "bug_resolution":
            sig = str(payload.get("error_signature", ""))[:80]
            fix = str(payload.get("fix_summary", ""))[:60]
            return f"{sig} → {fix}" if sig else "bug resolution"
        if ch == "github_event":
            base = str(payload.get("summary") or payload.get("title") or "")[:160]
            return base or "GitHub event"
        if ch == "live_probe":
            return str(payload.get("fallback_summary", "probe"))[:160]
        if ch == "quick_note":
            return str(payload.get("message", ""))[:160]
    except Exception:
        pass
    return channel


@tool(
    name="search_artifacts",
    description=(
        "Semantic search over all approved artifacts (commits, standups, "
        "digests, PR drafts, bug resolutions, GitHub events). Use this for "
        "'why did we...' or 'what happened with...' questions. Returns ranked "
        "results with a short summary per hit."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Natural-language search query"},
            "developer_id": {"type": "string", "description": "Optional — filter to one developer"},
            "channel": {
                "type": "string",
                "description": "Optional — one of commit_report, standup, pr_draft, weekly_digest, bug_resolution, github_event, quick_note",
            },
            "limit": {"type": "integer", "description": "Max results (1-20, default 8)"},
        },
        "required": ["query"],
    },
)
async def search_artifacts(ctx: ToolContext, args: dict) -> dict:
    query = str(args.get("query", "")).strip()
    developer_id = args.get("developer_id") or None
    channel = args.get("channel") or None
    limit = int(args.get("limit") or 8)
    limit = max(1, min(limit, 20))
    if not query:
        return {"error": "query is required"}

    results = await ctx.store.semantic_search(
        query=query,
        developer_id=developer_id,
        channel=channel,
        limit=limit,
    )
    dev_name_map = {d.developer_id: d.name for d in ctx.cfg.trusted_devs}
    out = []
    for r in results:
        payload = r.get("payload", {}) or {}
        out.append({
            "approval_id": r.get("approval_id", ""),
            "developer_id": r.get("developer_id", ""),
            "developer_name": dev_name_map.get(r.get("developer_id", ""), r.get("developer_id", "")),
            "artifact_type": r.get("artifact_type", ""),
            "channel": r.get("channel", ""),
            "received_at": r.get("received_at", ""),
            "score": r.get("score"),
            "summary": _summary_from(r.get("channel", ""), payload),
        })
    return {"query": query, "count": len(out), "results": out}


@tool(
    name="get_timeline",
    description=(
        "Return one developer's most recent artifacts in reverse-chronological "
        "order. Use this when the manager asks what a specific person has been "
        "doing. Optionally filter to one channel."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "developer_id": {"type": "string"},
            "channel": {"type": "string"},
            "limit": {"type": "integer", "description": "Max items (1-100, default 20)"},
        },
        "required": ["developer_id"],
    },
)
async def get_timeline(ctx: ToolContext, args: dict) -> dict:
    import json
    developer_id = str(args.get("developer_id", "")).strip()
    if not developer_id:
        return {"error": "developer_id is required"}
    channel = args.get("channel") or None
    limit = int(args.get("limit") or 20)
    limit = max(1, min(limit, 100))

    rows = ctx.store.list_for_developer(developer_id, channel=channel, limit=limit)
    dev_name_map = {d.developer_id: d.name for d in ctx.cfg.trusted_devs}
    items = []
    for row in rows:
        try:
            payload = json.loads(row.payload_json)
        except Exception:
            payload = {}
        items.append({
            "approval_id": row.approval_id,
            "artifact_type": row.artifact_type,
            "channel": row.channel,
            "received_at": row.received_at,
            "summary": _summary_from(row.channel, payload),
        })
    return {
        "developer_id": developer_id,
        "developer_name": dev_name_map.get(developer_id, developer_id),
        "count": len(items),
        "items": items,
    }


@tool(
    name="list_developers",
    description=(
        "List all trusted developers with their online/offline status and "
        "last-received-at timestamp. Use at the start of broad investigations "
        "to find the right person to drill into."
    ),
    input_schema={"type": "object", "properties": {}},
)
async def list_developers(ctx: ToolContext, args: dict) -> dict:
    seen = set(ctx.store.list_developers())
    online = set(ctx.hub.online_developer_ids())
    dev_name_map = {d.developer_id: d.name for d in ctx.cfg.trusted_devs}
    out = []
    for dev in ctx.cfg.trusted_devs:
        seen.add(dev.developer_id)
    for dev_id in sorted(seen):
        rows = ctx.store.list_for_developer(dev_id, limit=1)
        out.append({
            "developer_id": dev_id,
            "name": dev_name_map.get(dev_id, dev_id),
            "is_online": dev_id in online,
            "last_received_at": rows[0].received_at if rows else None,
        })
    return {"count": len(out), "developers": out}