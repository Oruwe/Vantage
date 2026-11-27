"""Live probe dispatch for one developer."""
from __future__ import annotations

import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from shadow_replica.api.deps import UIState, _require_manager


def make_router(state: UIState) -> APIRouter:
    r = APIRouter(tags=["probes"])
    store, hub, cfg = state.store, state.hub, state.cfg

    @r.post("/probe/{developer_id}")
    async def probe_developer(request: Request, developer_id: str):
        _require_manager(request, cfg.manager_token)
        body = await request.body()
        repo_hint = ""
        if body:
            try:
                data = json.loads(body)
                repo_hint = data.get("repo_hint", "") if isinstance(data, dict) else ""
            except Exception:
                pass

        from vantage.schemas import ProbeRequest
        from shadow_replica.resilience.fallback import generate_fallback

        matched = next((d for d in cfg.trusted_devs if d.developer_id == developer_id), None)
        sub_id = matched.subscriber_id if matched else ""
        probe_req = ProbeRequest(subscriber_id=sub_id, repo_hint=repo_hint)

        # Always call hub.probe — it emits a wiretap envelope and returns None
        # cleanly when the dev is offline, so we fall through to the fallback.
        response = await hub.probe(developer_id, probe_req)
        if response is not None:
            if response.snapshot and response.snapshot.activity_signals:
                hub.cache_activity(
                    developer_id,
                    response.snapshot.activity_signals,
                    response.snapshot.captured_at,
                )
            return JSONResponse(response.model_dump(mode="json"))

        fallback = generate_fallback(store, developer_id, hub=hub)
        fallback.request_id = probe_req.request_id
        return JSONResponse(fallback.model_dump(mode="json"))

    return r
