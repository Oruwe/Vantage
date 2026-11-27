"""Shared state for the local approval UI routers.

``build_app`` used to be one 700-line factory whose route handlers closed over
the store, gate, registries, and optional integrations. Splitting the routes
out means that bundle needs a home; ``LocalState`` is it.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ghost_daemon.approval.gate import ApprovalGate
    from ghost_daemon.audit.log import AuditLog
    from ghost_daemon.config import Config
    from ghost_daemon.daemon import PairingStatus
    from ghost_daemon.insights.collision_poller import CollisionPoller
    from ghost_daemon.insights.edit_store import EditDiffStore
    from ghost_daemon.insights.scrubber_hits import ScrubberHitStore
    from ghost_daemon.models.registry import LLMProvider
    from ghost_daemon.storage.outbox import PushOutbox
    from ghost_daemon.storage.qdrant_store import QdrantStore
    from ghost_daemon.storage.sqlite_store import SQLiteStore
    from ghost_daemon.subscribers.registry import SubscriberRegistry

logger = logging.getLogger(__name__)


@dataclass
class LocalState:
    store: "SQLiteStore"
    gate: "ApprovalGate"
    audit_log: "AuditLog"
    subscriber_registry: "SubscriberRegistry"
    cfg: "Config"
    qdrant: "QdrantStore | None" = None
    llm: "LLMProvider | None" = None
    pairing_status: "PairingStatus | None" = None
    scrubber_hits: "ScrubberHitStore | None" = None
    edits: "EditDiffStore | None" = None
    collisions: "CollisionPoller | None" = None
    outbox: "PushOutbox | None" = None
    background_tasks: set[asyncio.Task] = field(default_factory=set)

    def spawn(self, coro, *, name: str | None = None) -> asyncio.Task:
        """Schedule a fire-and-forget task, keeping a strong reference.

        ``asyncio.create_task`` only keeps a weak loop ref — without this set a
        mid-flight GC could drop the push or the Qdrant index, and the
        approval would silently leave no trace on the replica or the local
        vector store. Failures are logged instead of vanishing into the loop.
        """
        task = asyncio.create_task(coro, name=name)
        self.background_tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task) -> None:
        self.background_tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error(
                "Background task %s failed: %s",
                task.get_name(),
                exc,
                exc_info=exc,
            )
