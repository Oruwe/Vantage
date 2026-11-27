"""Dev-only privacy surface: scrubber totals, edit rates, false-positive overrides."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

from ghost_daemon.ui.state import LocalState
from ghost_daemon.ui.views import _edit_rate_rows, _edit_rate_trend, _empty_totals, _render


def make_router(state: LocalState) -> APIRouter:
    r = APIRouter()
    store, edits, scrubber_hits = state.store, state.edits, state.scrubber_hits

    @r.get("/privacy", response_class=HTMLResponse)
    async def privacy(request: Request):
        totals = scrubber_hits.weekly_totals() if scrubber_hits else None
        recent_edits = edits.read_recent(limit=20) if edits else []
        edit_count = edits.count_in_shard() if edits else 0
        rate_rows = _edit_rate_rows(store, edits, days=30)
        trend = _edit_rate_trend(store, edits, weeks=8)
        return HTMLResponse(_render(
            "privacy.html",
            request=request,
            totals=totals or _empty_totals(),
            edits=recent_edits,
            edit_count=edit_count,
            rate_rows=rate_rows,
            trend=trend,
        ))

    @r.get("/api/privacy/edit-rate")
    async def api_edit_rate(days: int = 30):
        rate_rows = _edit_rate_rows(store, edits, days=days)
        return JSONResponse({"days": days, "rows": rate_rows})

    @r.get("/api/privacy/edit-rate-trend")
    async def api_edit_rate_trend(weeks: int = 8):
        weeks = max(2, min(int(weeks), 26))
        trend = _edit_rate_trend(store, edits, weeks=weeks)
        return JSONResponse({"weeks": weeks, "trend": trend})

    @r.get("/api/privacy/totals")
    async def api_privacy_totals():
        totals = scrubber_hits.weekly_totals() if scrubber_hits else _empty_totals()
        return JSONResponse({
            "by_kind": totals.by_kind,
            "total": totals.total,
            "window_start": totals.window_start,
            "window_end": totals.window_end,
        })

    @r.post("/api/privacy/override")
    async def api_privacy_override(request: Request):
        """Record a dev-reported false positive.

        Request body: ``{"pattern": "<string>", "kind": "<redaction_kind>"}``.
        Returns whether the current scrubber actually redacts the pattern
        (so the UI can confirm the regression target is real).
        """
        if scrubber_hits is None:
            return JSONResponse({"error": "override surface unavailable"}, status_code=503)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid JSON body"}, status_code=400)
        pattern = (body.get("pattern") or "").strip()
        kind = (body.get("kind") or "").strip()
        if not pattern:
            return JSONResponse({"error": "pattern is required"}, status_code=400)
        if not kind:
            return JSONResponse({"error": "kind is required"}, status_code=400)
        if len(pattern) > 500:
            return JSONResponse({"error": "pattern too long (max 500 chars)"}, status_code=400)

        # Confirm the current scrubber *would* redact this pattern — otherwise
        # the dev is reporting against a kind that already doesn't match, and
        # the override is a no-op.
        from ghost_daemon.redaction.scrubber import scrub
        ctx = scrub(pattern)
        still_redacted = any(r.kind == kind for r in ctx.redactions)

        scrubber_hits.record_override(pattern, kind)
        return JSONResponse({
            "recorded": True,
            "still_redacted_by_current_scrubber": still_redacted,
            "kind": kind,
        })

    @r.get("/api/privacy/overrides")
    async def api_privacy_overrides(limit: int = 50):
        if scrubber_hits is None:
            return JSONResponse({"overrides": []})
        rows = scrubber_hits.recent_overrides(limit=limit)
        return JSONResponse({
            "overrides": [
                {"pattern": p, "kind": k, "overridden_at": at}
                for p, k, at in rows
            ],
        })

    return r
