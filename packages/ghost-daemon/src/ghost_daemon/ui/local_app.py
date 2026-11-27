"""Local approval UI application assembly.

Historically this module was a single ~740-line factory with every route
handler nested inside ``build_app``. It now wires the per-domain routers in
``ghost_daemon.ui.routes`` together. The public entry point (``build_app``)
and every route path are unchanged — pinned by ``tests/test_api_contract.py``.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from ghost_daemon.approval.gate import ApprovalGate
from ghost_daemon.audit.log import AuditLog
from ghost_daemon.storage.qdrant_store import QdrantStore
from ghost_daemon.storage.sqlite_store import SQLiteStore
from ghost_daemon.ui.local_guard import install_local_guard
from ghost_daemon.ui.routes import api, drafts, flow, privacy, subscribers
from ghost_daemon.ui.state import LocalState

# Compatibility re-exports: these helpers used to be defined here and are
# imported from this module by tests and by other in-tree callers.
from ghost_daemon.ui.views import _RAW_KIND_SHAPES as _RAW_KIND_SHAPES
from ghost_daemon.ui.views import _edit_rate_rows as _edit_rate_rows
from ghost_daemon.ui.views import _edit_rate_trend as _edit_rate_trend
from ghost_daemon.ui.views import _empty_totals as _empty_totals
from ghost_daemon.ui.views import _flow_snapshot as _flow_snapshot
from ghost_daemon.ui.views import _raw_shape_for as _raw_shape_for
from ghost_daemon.ui.views import _render as _render
from ghost_daemon.ui.views import _sparkline_svg as _sparkline_svg

if TYPE_CHECKING:
    from ghost_daemon.config import Config
    from ghost_daemon.daemon import PairingStatus
    from ghost_daemon.insights.collision_poller import CollisionPoller
    from ghost_daemon.insights.edit_store import EditDiffStore
    from ghost_daemon.insights.scrubber_hits import ScrubberHitStore
    from ghost_daemon.models.registry import LLMProvider
    from ghost_daemon.storage.outbox import PushOutbox
    from ghost_daemon.subscribers.registry import SubscriberRegistry

logger = logging.getLogger(__name__)


def _local_rate_key(request: Request) -> str:
    """Rate-limit key for local UI: use IP since it's localhost-only."""
    return f"ip:{get_remote_address(request)}"


_local_limiter = Limiter(key_func=_local_rate_key, default_limits=["100/minute", "10/second"])


def build_app(
    store: SQLiteStore,
    gate: ApprovalGate,
    audit_log: AuditLog,
    subscriber_registry: "SubscriberRegistry",
    cfg: "Config",
    qdrant: QdrantStore | None = None,
    llm: "LLMProvider | None" = None,
    pairing_status: "PairingStatus | None" = None,
    scrubber_hits: "ScrubberHitStore | None" = None,
    edits: "EditDiffStore | None" = None,
    collisions: "CollisionPoller | None" = None,
    outbox: "PushOutbox | None" = None,
) -> FastAPI:
    app = FastAPI(title="Vantage", docs_url=None, redoc_url=None, openapi_url=None)
    install_local_guard(app, cfg.ui.bind_address)

    # Rate limiting for the local UI.
    app.state.limiter = _local_limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

    # Strong refs for fire-and-forget tasks the approve route schedules.
    # asyncio.create_task only keeps a weak loop ref — without this set a
    # mid-flight GC could drop the push or the Qdrant index, and the
    # approval would silently leave no trace on the replica or the
    # local vector store.
    state = LocalState(
        store=store,
        gate=gate,
        audit_log=audit_log,
        subscriber_registry=subscriber_registry,
        cfg=cfg,
        qdrant=qdrant,
        llm=llm,
        pairing_status=pairing_status,
        scrubber_hits=scrubber_hits,
        edits=edits,
        collisions=collisions,
        outbox=outbox,
    )
    app.state._background_tasks = state.background_tasks

    @app.exception_handler(Exception)
    async def _debug_handler(request: Request, exc: Exception):
        # Log the full traceback for operators; show the user only a short
        # error id + human-readable message. Stack traces leak file paths
        # and sometimes session content — we keep them in the log, not the
        # response body.
        import secrets as _secrets
        err_id = _secrets.token_hex(4)
        logger.exception("Unhandled error [%s] on %s", err_id, request.url)
        return HTMLResponse(
            f"""<div style="font-family:system-ui,-apple-system,sans-serif;max-width:40rem;margin:4rem auto;padding:2rem;background:#121216;border:1px solid #27272e;border-radius:10px;color:#ededf0">
<div style="font-size:1.1rem;font-weight:600;margin-bottom:0.5rem">Something went wrong.</div>
<div style="color:#a0a0a8;line-height:1.55;font-size:0.9rem">The daemon hit an error handling this request. Details are in your local Vantage log; no data was sent anywhere.</div>
<div style="color:#6c6c76;font-family:'Geist Mono',monospace;font-size:0.78rem;margin-top:1rem">error id: {err_id}</div>
<div style="margin-top:1.25rem"><a href="/" style="color:#c4b5fd;text-decoration:none;font-size:0.9rem">← Back to drafts</a></div>
</div>""",
            status_code=500,
        )

    @app.get("/metrics", include_in_schema=False)
    async def metrics():
        """Prometheus scrape endpoint. Same contract as the replica — a
        single process-wide registry exposed over plain text."""
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

        # Touch the ghost metrics module so its series are registered even
        # if no code path has imported it yet. Idempotent.
        import ghost_daemon.metrics  # noqa: F401
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    for module in (drafts, privacy, flow, subscribers, api):
        app.include_router(module.make_router(state))

    return app
