"""Subscriber management pages plus queue/pairing status JSON."""
from __future__ import annotations

import json

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from ghost_daemon.ui.state import LocalState
from ghost_daemon.ui.views import _render


def make_router(state: LocalState) -> APIRouter:
    r = APIRouter()
    gate, subscriber_registry = state.gate, state.subscriber_registry
    pairing_status = state.pairing_status

    @r.get("/subscribers", response_class=HTMLResponse)
    async def subscribers_page(request: Request):
        rows = subscriber_registry.list_all()
        subs = [subscriber_registry.to_identity(r) for r in rows]
        return HTMLResponse(_render("subscribers.html", request=request, subscribers=subs))

    @r.post("/subscribers/{subscriber_id}/revoke")
    async def revoke_subscriber(subscriber_id: str):
        subscriber_registry.revoke(subscriber_id)
        return RedirectResponse("/subscribers", status_code=303)

    @r.get("/api/subscribers")
    async def api_subscribers():
        rows = subscriber_registry.list_all()
        return JSONResponse([
            {
                "subscriber_id": r.id,
                "name": r.name,
                "receive_url": r.receive_url,
                "channels": json.loads(r.channels_json),
                "revoked": r.revoked_at is not None,
            }
            for r in rows
        ])

    @r.get("/api/pairing-status")
    async def api_pairing_status():
        """Live WS connection state for each subscriber with live_probe enabled.

        Powers the connection pill in the local UI header. Returns an empty
        list when no subscribers have live_probe enabled (nothing to connect).
        """
        if pairing_status is None:
            return JSONResponse([])
        snap = pairing_status.snapshot()
        total = len(snap)
        connected = sum(1 for s in snap if s["connected"])
        return JSONResponse({
            "total": total,
            "connected": connected,
            "subscribers": snap,
        })

    @r.get("/api/pending-drafts")
    async def api_pending_drafts():
        """Lightweight JSON view of the pending queue — used by keyboard nav JS."""
        pending = gate.list_pending()  # list of dicts, not models
        return JSONResponse([
            {
                "draft_id": d.get("draft_id", ""),
                "artifact_type": d.get("artifact_type", ""),
                "period_start": (d.get("period_start") or "")[:10],
                "created_at": (d.get("created_at") or "")[:16],
            }
            for d in pending
        ])

    return r
