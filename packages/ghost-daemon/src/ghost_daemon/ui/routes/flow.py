"""Flow-state and collision heads-up views."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

from ghost_daemon.ui.state import LocalState
from ghost_daemon.ui.views import _flow_snapshot, _render


def make_router(state: LocalState) -> APIRouter:
    r = APIRouter()
    cfg, collisions = state.cfg, state.collisions

    @r.get("/flow", response_class=HTMLResponse)
    async def flow(request: Request, days: int = 7):
        snap = _flow_snapshot(cfg, days=days)
        return HTMLResponse(_render(
            "flow.html",
            request=request,
            snap=snap,
            days=days,
        ))

    @r.get("/api/collisions")
    async def api_collisions(force: bool = False):
        """Dev-facing collision heads-up.

        Aggregates recent collisions reported by every manager the dev
        pushes to. Cached by the poller so this endpoint is cheap to poll
        from the browser.
        """
        if collisions is None:
            return JSONResponse({"count": 0, "collisions": [], "errors": []})
        bundle = await collisions.get(force=bool(force))
        return JSONResponse({
            "fetched_at": bundle.fetched_at,
            "count": bundle.count,
            "collisions": [
                {
                    "collision_id": c.collision_id,
                    "other_developer": c.other_developer,
                    "other_developer_name": c.other_developer_name,
                    "files": c.files,
                    "kind": c.kind,
                    "score": c.score,
                    "detected_at": c.detected_at,
                    "source_subscriber": c.source_subscriber,
                }
                for c in bundle.collisions
            ],
            "errors": bundle.errors,
        })

    @r.get("/api/flow")
    async def api_flow(days: int = 7):
        snap = _flow_snapshot(cfg, days=days)
        return JSONResponse({
            "days": snap.days,
            "total_turns": snap.total_turns,
            "active_hours": snap.active_hours,
            "total_stuck_attempts": snap.total_stuck_attempts,
            "heatmap": [
                {"day_offset": c.day_offset, "hour": c.hour, "turn_count": c.turn_count}
                for c in snap.heatmap
            ],
            "deep_windows": [
                {
                    "start": w.start.isoformat(),
                    "end": w.end.isoformat(),
                    "turn_count": w.turn_count,
                    "duration_minutes": w.duration_minutes,
                }
                for w in snap.deep_windows
            ],
            "recent_approvals": [
                {
                    "draft_id": e.draft_id,
                    "artifact_type": e.artifact_type,
                    "reviewed_at": e.reviewed_at.isoformat(),
                    "status": e.status,
                }
                for e in snap.recent_approvals
            ],
            "stuck_patterns": [
                {
                    "resolution_id": p.resolution_id,
                    "error_signature": p.error_signature,
                    "fix_summary": p.fix_summary,
                    "attempt_count": p.attempt_count,
                    "files_touched": p.files_touched,
                    "created_at": p.created_at.isoformat(),
                }
                for p in snap.stuck_patterns
            ],
        })

    return r
