"""Operational views: perf, status, stats, sparklines."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from shadow_replica.api.deps import UIState, _require_manager


def make_router(state: UIState) -> APIRouter:
    r = APIRouter(tags=["observability"])
    store, hub, cfg = state.store, state.hub, state.cfg

    @r.get("/perf")
    async def get_perf(request: Request):
        """At-a-glance performance snapshot (p50/p95/p99 across key histograms).

        Manager-token gated to match the rest of /ui/api. Backed by the live
        prometheus_client registry — same numbers Prometheus would scrape,
        just pre-aggregated into one JSON response for the dashboard card.
        """
        _require_manager(request, cfg.manager_token)
        from shadow_replica.observability.perf import build_perf_summary
        return JSONResponse(build_perf_summary())

    @r.get("/status")
    async def get_status(request: Request):
        _require_manager(request, cfg.manager_token)
        online = hub.online_developer_ids()
        devs = store.list_developers()
        all_rows = store.list_all(limit=10000)
        today = datetime.now(timezone.utc).date().isoformat()
        today_count = sum(1 for row in all_rows if row.received_at and row.received_at[:10] == today)
        return JSONResponse({
            "online_devs": online,
            "total_devs": len(devs),
            "total_artifacts": len(all_rows),
            "artifacts_today": today_count,
        })

    @r.get("/stats")
    async def stats(request: Request):
        """Storage statistics."""
        _require_manager(request, cfg.manager_token)
        total = store.count()
        devs = store.list_developers()
        return JSONResponse({
            "total_artifacts": total,
            "total_developers": len(devs),
            "storage_backend": "qdrant",
        })

    @r.get("/sparklines")
    async def get_sparklines(request: Request, days: int = 14):
        _require_manager(request, cfg.manager_token)
        from datetime import date as _date
        today = _date.today()
        all_rows = store.list_all(limit=50000)
        result: dict[str, list[int]] = {dev_id: [0] * days for dev_id in store.list_developers()}
        for dev in cfg.trusted_devs:
            if dev.developer_id not in result:
                result[dev.developer_id] = [0] * days
        for row in all_rows:
            if not row.received_at:
                continue
            try:
                row_date = _date.fromisoformat(row.received_at[:10])
                idx = (today - row_date).days
                if 0 <= idx < days:
                    dev = row.developer_id
                    if dev not in result:
                        result[dev] = [0] * days
                    result[dev][days - 1 - idx] += 1
            except Exception:
                pass
        return JSONResponse(result)

    return r
