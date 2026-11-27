"""Brief and overview tools - team-wide summaries."""
from __future__ import annotations

from typing import TYPE_CHECKING

from shadow_replica.agent.tools.base import tool, ToolContext

if TYPE_CHECKING:
    pass


@tool(
    name="get_brief",
    description=(
        "Synthesize a team daily brief covering the last N hours. Returns "
        "shipped/in-flight/bottlenecks/unresolved + a one-line headline. "
        "Use this when the manager wants a cross-team overview."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "hours": {"type": "integer", "description": "Lookback window (1-168, default 24)"},
        },
    },
)
async def get_brief(ctx: ToolContext, args: dict) -> dict:
    from shadow_replica.api.brief import build_brief
    hours = int(args.get("hours") or 24)
    hours = max(1, min(hours, 168))
    payload = await build_brief(ctx.store, ctx.agent, ctx.cfg, hours=hours, bus=None)
    # Strip collision envelopes to keep the tool-result compact; agent can call
    # get_collisions() for details.
    collisions = payload.get("collisions") or []
    return {
        "period_start": payload.get("period_start"),
        "period_end": payload.get("period_end"),
        "headline": payload.get("headline", ""),
        "shipped": payload.get("shipped", [])[:12],
        "in_flight": payload.get("in_flight", [])[:12],
        "bottlenecks": payload.get("bottlenecks", [])[:10],
        "unresolved_questions": payload.get("unresolved_questions", [])[:10],
        "collision_count": len(collisions),
        "developer_count": payload.get("developer_count", 0),
        "artifact_count": payload.get("artifact_count", 0),
    }


@tool(
    name="get_friction",
    description=(
        "Return the latest AI-friction report per developer, or for one dev "
        "if `developer_id` is given. Score is 0-1 (higher = more stuck). "
        "Use this to find who may need help."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "developer_id": {"type": "string", "description": "Optional — single-dev lookup"},
        },
    },
)
async def get_friction(ctx: ToolContext, args: dict) -> dict:
    developer_id = (args.get("developer_id") or "").strip()
    reports = ctx.hub.friction_all()
    dev_name_map = {d.developer_id: d.name for d in ctx.cfg.trusted_devs}
    if developer_id:
        r = reports.get(developer_id)
        if r is None:
            return {"developer_id": developer_id, "report": None}
        return {
            "developer_id": developer_id,
            "developer_name": dev_name_map.get(developer_id, developer_id),
            "report": r.model_dump(mode="json"),
        }
    out = []
    for dev_id, r in reports.items():
        out.append({
            "developer_id": dev_id,
            "developer_name": dev_name_map.get(dev_id, dev_id),
            "score": r.score,
            "summary": r.summary,
            "minutes_since_commit": r.minutes_since_commit,
            "hot_files": r.hot_files[:5],
        })
    out.sort(key=lambda x: x["score"], reverse=True)
    return {"count": len(out), "friction": out}