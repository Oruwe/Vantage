"""Initiatives, threads, and clustering tools."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from shadow_replica.agent.tools.base import tool, ToolContext

if TYPE_CHECKING:
    pass


@tool(
    name="get_initiatives",
    description=(
        "Return clustered team initiatives from the last N days — groups of "
        "artifacts that share semantic/lexical overlap (e.g. 'auth refactor', "
        "'payments migration'). Each initiative has contributors, momentum "
        "score, and shipped / in-flight / blockers. Use for cross-cutting "
        "themes."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "days": {"type": "integer", "description": "Lookback window in days (1-60, default 7)"},
        },
    },
)
async def get_initiatives(ctx: ToolContext, args: dict) -> dict:
    from shadow_replica.initiatives.clusterer import cluster_recent

    days = int(args.get("days") or 7)
    days = max(1, min(days, 60))
    period_end = datetime.now(timezone.utc)
    period_start = period_end - timedelta(days=days)
    rows = ctx.store.list_all(limit=5000)
    kept = []
    for row in rows:
        ts_s = getattr(row, "received_at", "") or ""
        try:
            s2 = ts_s.replace("Z", "+00:00") if ts_s.endswith("Z") else ts_s
            dt = datetime.fromisoformat(s2)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if dt >= period_start:
            kept.append(row)
    dev_name_map = {d.developer_id: d.name for d in ctx.cfg.trusted_devs}
    inits = await cluster_recent(
        kept, dev_name_map,
        period_start=period_start, period_end=period_end,
        embedder=ctx.store._embedder,
    )
    # Compress each initiative to a scannable summary for the agent.
    out = []
    for i in inits[:15]:
        out.append({
            "initiative_id": i.initiative_id,
            "label": i.label,
            "contributors": i.contributor_names or i.contributors,
            "artifact_count": i.artifact_count,
            "shipped": i.shipped[:3],
            "in_flight": i.in_flight[:3],
            "blockers": i.blockers[:3],
            "momentum_score": round(i.momentum_score, 2),
            "risk_flag": i.risk_flag,
        })
    return {
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "artifact_count": len(kept),
        "count": len(out),
        "initiatives": out,
    }


@tool(
    name="get_threads",
    description=(
        "Return 'engineering threads' from the last N hours — bundles of "
        "github_events, commit_reports, and pr_drafts grouped by shared "
        "branch or commit SHA. Use to see one story per branch (PR + commits "
        "+ CI result as a unit)."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "hours": {"type": "integer", "description": "Lookback window in hours (1-720, default 72)"},
            "limit": {"type": "integer", "description": "Max threads (1-50, default 10)"},
        },
    },
)
async def get_threads(ctx: ToolContext, args: dict) -> dict:
    from shadow_replica.api.threads import build_threads

    hours = int(args.get("hours") or 72)
    hours = max(1, min(hours, 24 * 30))
    limit = int(args.get("limit") or 10)
    limit = max(1, min(limit, 50))
    period_end = datetime.now(timezone.utc)
    period_start = period_end - timedelta(hours=hours)
    rows = ctx.store.list_all(limit=5000)
    dev_name_map = {d.developer_id: d.name for d in ctx.cfg.trusted_devs}
    threads = build_threads(rows, dev_name_map, period_start, limit)
    # Trim the item list per thread so the tool-result stays readable.
    for t in threads:
        t["items"] = t["items"][:5]
    return {
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "count": len(threads),
        "threads": threads,
    }