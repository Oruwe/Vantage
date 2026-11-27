"""Team insights: friction, resolutions, initiatives, brief, collisions."""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from shadow_replica.api.deps import UIState, _require_manager

logger = logging.getLogger(__name__)


def make_router(state: UIState) -> APIRouter:
    r = APIRouter(tags=["insights"])
    store, hub, cfg = state.store, state.hub, state.cfg
    agent, bus = state.agent, state.bus

    @r.get("/friction")
    async def friction(request: Request):
        """Latest friction report for each developer the hub has heard from."""
        _require_manager(request, cfg.manager_token)
        reports = hub.friction_all()
        return JSONResponse({
            dev_id: r.model_dump(mode="json") for dev_id, r in reports.items()
        })

    @r.get("/resolutions")
    async def resolutions(
        request: Request,
        q: str = "",
        limit: int = 50,
    ):
        """List or search bug_resolution artifacts shared across the team.

        - `q=""` → latest resolutions regardless of signature.
        - `q=<text>` → semantic search over resolutions when embeddings available;
          otherwise plain substring match on error_signature + fix_summary.
        """
        _require_manager(request, cfg.manager_token)
        dev_name_map = {d.developer_id: d.name for d in cfg.trusted_devs}
        limit = max(1, min(limit, 200))
        items = []
        if q.strip():
            try:
                hits = await store.semantic_search(
                    query=q.strip(), channel="bug_resolution", limit=limit,
                )
                for hit in hits:
                    payload = hit.get("payload", {}) or {}
                    items.append({
                        "approval_id": hit.get("approval_id"),
                        "developer_id": hit.get("developer_id"),
                        "developer_name": dev_name_map.get(hit.get("developer_id", ""), hit.get("developer_id", "")),
                        "received_at": hit.get("received_at"),
                        "score": hit.get("score"),
                        "resolution": payload,
                    })
                if items:
                    return JSONResponse({"query": q, "items": items})
            except Exception as exc:
                logger.debug("semantic_search for resolutions failed: %s", exc)
        rows = store.list_all(limit=1000, channel="bug_resolution")
        q_low = q.strip().lower()
        for row in rows[:limit if not q_low else 1000]:
            try:
                payload = json.loads(row.payload_json)
            except Exception:
                continue
            if q_low:
                hay = " ".join([
                    str(payload.get("error_signature", "")),
                    str(payload.get("fix_summary", "")),
                    str(payload.get("error_sample", "")),
                ]).lower()
                if q_low not in hay:
                    continue
            items.append({
                "approval_id": row.approval_id,
                "developer_id": row.developer_id,
                "developer_name": dev_name_map.get(row.developer_id, row.developer_id),
                "received_at": row.received_at,
                "resolution": payload,
            })
            if len(items) >= limit:
                break
        return JSONResponse({"query": q, "items": items})

    @r.get("/initiatives")
    async def initiatives(request: Request, days: int = 7, limit: int = 500):
        """List clustered initiatives across the whole team."""
        _require_manager(request, cfg.manager_token)
        from datetime import datetime, timedelta, timezone
        from shadow_replica.initiatives.clusterer import cluster_recent
        period_end = datetime.now(timezone.utc)
        period_start = period_end - timedelta(days=max(1, min(days, 60)))
        rows = store.list_all(limit=max(1, min(limit, 5000)))
        # Keep only rows inside the window (store.list_all is newest-first)
        kept = []
        for row in rows:
            ts_s = getattr(row, "received_at", "")
            if not ts_s:
                continue
            try:
                s2 = ts_s.replace("Z", "+00:00") if ts_s.endswith("Z") else ts_s
                dt = datetime.fromisoformat(s2)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            except Exception:
                continue
            if dt >= period_start:
                kept.append(row)
        dev_name_map = {d.developer_id: d.name for d in cfg.trusted_devs}
        inits = await cluster_recent(
            kept, dev_name_map,
            period_start=period_start, period_end=period_end,
            embedder=store._embedder,
        )
        return JSONResponse({
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "artifact_count": len(kept),
            "initiatives": [i.model_dump(mode="json") for i in inits],
        })

    @r.get("/initiatives/{initiative_id}")
    async def initiative_detail(request: Request, initiative_id: str, days: int = 14):
        """Detail view for one initiative (re-runs clustering so the ID stays stable."""
        _require_manager(request, cfg.manager_token)
        from datetime import datetime, timedelta, timezone
        from shadow_replica.initiatives.clusterer import cluster_recent
        period_end = datetime.now(timezone.utc)
        period_start = period_end - timedelta(days=max(1, min(days, 60)))
        rows = store.list_all(limit=5000)
        kept = []
        for row in rows:
            ts_s = getattr(row, "received_at", "")
            if not ts_s:
                continue
            try:
                s2 = ts_s.replace("Z", "+00:00") if ts_s.endswith("Z") else ts_s
                dt = datetime.fromisoformat(s2)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            except Exception:
                continue
            if dt >= period_start:
                kept.append(row)
        dev_name_map = {d.developer_id: d.name for d in cfg.trusted_devs}
        inits = await cluster_recent(
            kept, dev_name_map,
            period_start=period_start, period_end=period_end,
            embedder=store._embedder,
        )
        for i in inits:
            if i.initiative_id == initiative_id:
                return JSONResponse(i.model_dump(mode="json"))
        raise HTTPException(404, "Initiative not found (may have fallen out of window)")

    @r.get("/brief")
    async def brief(request: Request, hours: int = 24):
        """Synthesize a cross-team daily briefing over the last `hours` window."""
        _require_manager(request, cfg.manager_token)
        from shadow_replica.api.brief import build_brief
        _agent = agent
        if _agent is None:
            from shadow_replica.agent.subscriber_agent import SubscriberAgent
            _agent = SubscriberAgent(store, embedder=store._embedder)
        payload = await build_brief(store, _agent, cfg, hours=max(1, min(hours, 168)), bus=bus)
        return JSONResponse(payload)

    @r.get("/collisions")
    async def collisions(request: Request, hours: int = 48, limit: int = 20):
        """Pre-commit semantic collision radar.

        Returns pairs of developers whose recent artifacts are either:
            - semantically similar (cosine ≥ threshold) + share key terms, or
            - share one or more file paths (regardless of similarity)
        Catches overlapping AI-assisted refactors before merge conflicts land.
        """
        _require_manager(request, cfg.manager_token)
        from shadow_replica.collision.semantic import SemanticCollisionDetector
        detector = SemanticCollisionDetector(store)
        dev_name_map = {d.developer_id: d.name for d in cfg.trusted_devs}
        items = await detector.scan_recent(
            hours=max(1, min(hours, 24 * 14)),
            max_collisions=max(1, min(limit, 100)),
            dev_name_map=dev_name_map,
        )
        return JSONResponse({
            "hours": hours,
            "count": len(items),
            "collisions": [c.model_dump(mode="json") for c in items],
        })

    return r
