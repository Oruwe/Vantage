"""Manager UI API router assembly.

Historically this module was a single ~1,100-line factory with every handler
nested inside ``make_ui_router``. It now just wires the per-domain routers in
``shadow_replica.api.routers`` together. The public entry point
(``make_ui_router``) and every route path are unchanged — pinned by
``tests/test_api_contract.py``.
"""
from __future__ import annotations

from fastapi import APIRouter

from shadow_replica.api.deps import UIState
from shadow_replica.api.routers import (
    chat,
    developers,
    insights,
    observability,
    probes,
    repos,
    search,
)

__all__ = ["make_ui_router"]


def make_ui_router(
    store,
    hub,
    cfg,
    agent=None,
    bus=None,
    manager_agent=None,
) -> APIRouter:
    # `bus` accepted so manager-initiated probes/queries can emit envelopes.
    state = UIState(
        store=store,
        hub=hub,
        cfg=cfg,
        agent=agent,
        bus=bus,
        manager_agent=manager_agent,
    )
    r = APIRouter(tags=["ui"])
    for module in (
        observability,
        developers,
        probes,
        search,
        insights,
        chat,
        repos,
    ):
        r.include_router(module.make_router(state), prefix="/ui/api")
    return r
