from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import uvicorn


@dataclass
class PairingState:
    """Live connection state for one subscriber's outbound WS link."""
    subscriber_id: str
    name: str
    connected: bool = False
    connected_at: str = ""         # ISO timestamp of current connection (if connected)
    last_disconnect_at: str = ""   # ISO timestamp of most recent disconnect
    last_error: str = ""           # last error message, empty when healthy
    attempt_count: int = 0         # total attempt count — bumps on each (re)connect try


class PairingStatus:
    """Thread-safe-ish mutable record of each subscriber's WS state.

    Mutated from WSClient callbacks (async context) and read by the local UI
    endpoint. Mutations here are single-attribute dict writes under the GIL,
    so no explicit lock is needed for the small surface we expose.
    """

    def __init__(self) -> None:
        self._states: dict[str, PairingState] = {}

    def register(self, subscriber_id: str, name: str) -> None:
        if subscriber_id not in self._states:
            self._states[subscriber_id] = PairingState(subscriber_id=subscriber_id, name=name)

    def mark_connected(self, subscriber_id: str) -> None:
        s = self._states.get(subscriber_id)
        if not s:
            return
        s.connected = True
        s.connected_at = datetime.now(timezone.utc).isoformat()
        s.last_error = ""
        s.attempt_count += 1

    def mark_disconnected(self, subscriber_id: str, error: str = "") -> None:
        s = self._states.get(subscriber_id)
        if not s:
            return
        s.connected = False
        s.last_disconnect_at = datetime.now(timezone.utc).isoformat()
        if error:
            s.last_error = error[:200]

    def mark_attempt(self, subscriber_id: str) -> None:
        s = self._states.get(subscriber_id)
        if s:
            s.attempt_count += 1

    def snapshot(self) -> list[dict]:
        return [
            {
                "subscriber_id": s.subscriber_id,
                "name": s.name,
                "connected": s.connected,
                "connected_at": s.connected_at,
                "last_disconnect_at": s.last_disconnect_at,
                "last_error": s.last_error,
                "attempt_count": s.attempt_count,
            }
            for s in self._states.values()
        ]

from ghost_daemon.audit.log import AuditLog
from ghost_daemon.approval.gate import ApprovalGate
from ghost_daemon.config import Config
from ghost_daemon.insights.collision_poller import CollisionPoller
from ghost_daemon.insights.edit_store import EditDiffStore
from ghost_daemon.insights.scrubber_hits import ScrubberHitStore
from ghost_daemon.models.registry import build_from_config
from ghost_daemon.storage.outbox import PushOutbox
from ghost_daemon.storage.sqlite_store import SQLiteStore
from ghost_daemon.storage.qdrant_store import QdrantStore
from ghost_daemon.subscribers.registry import SubscriberRegistry
from ghost_daemon.ui.local_app import build_app
from ghost_daemon.watchers.project_map import ProjectMap
from ghost_daemon.watchers.session_tail import SessionTailer
from ghost_daemon.watchers.opencode_tail import OpenCodeTailer, AiderTailer
from vantage.schemas import Turn

logger = logging.getLogger(__name__)


def _artifact_text(artifact_type: str, payload) -> str:
    """Extract a text representation of an artifact for embedding."""
    try:
        if artifact_type == "weekly_digest":
            highlights = getattr(payload, "highlights", [])
            commits = getattr(payload, "commits", [])
            return " ".join(highlights[:5] + commits[:3])
        if artifact_type == "commit_report":
            return (
                f"{getattr(payload, 'author_msg', '')} "
                f"{getattr(payload, 'generated_summary', '')} "
                f"{' '.join(getattr(payload, 'files_touched', [])[:5])}"
            )
        if artifact_type == "standup":
            return " ".join(
                getattr(payload, "yesterday", [])[:3]
                + getattr(payload, "today", [])[:3]
            )
        if artifact_type == "pr_draft":
            return (
                f"{getattr(payload, 'title', '')} "
                f"{getattr(payload, 'summary', '')} "
                f"{getattr(payload, 'rationale', '')}"
            )
        if artifact_type == "quick_note":
            return getattr(payload, "message", str(payload))
    except Exception:
        pass
    return str(payload)[:500]


class GhostDaemon:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.store = SQLiteStore(cfg.sqlite_path)
        self.qdrant = QdrantStore(url=cfg.qdrant.url) if cfg.qdrant.enabled else QdrantStore()
        self.audit_log = AuditLog(cfg.audit_dir, cfg.audit.retention_days)
        self.project_map = ProjectMap(cfg)
        self.tailer = SessionTailer(cfg.state_dir)
        self.opencode_tailer = OpenCodeTailer(cfg.state_dir)
        self.aider_tailer = AiderTailer(cfg.state_dir)
        self.llm = build_from_config(cfg)
        self.edits = EditDiffStore(cfg.vantage_dir / "edits")
        self.scrubber_hits = ScrubberHitStore(cfg.sqlite_path)
        from ghost_daemon.redaction.scrubber import register_hit_sink
        register_hit_sink(self.scrubber_hits.record_context)
        self.gate = ApprovalGate(self.store, cfg.developer_id, edits=self.edits)
        self.subscriber_registry = SubscriberRegistry(cfg.sqlite_path)
        self.outbox = PushOutbox(cfg.sqlite_path)
        self.pairing_status = PairingStatus()
        self.collisions = CollisionPoller(
            subscribers=self.subscriber_registry,
            developer_id=cfg.developer_id,
        )
        self._app = build_app(
            self.store, self.gate, self.audit_log, self.subscriber_registry, cfg,
            qdrant=self.qdrant, llm=self.llm,
            pairing_status=self.pairing_status,
            scrubber_hits=self.scrubber_hits,
            edits=self.edits,
            collisions=self.collisions,
            outbox=self.outbox,
        )
        # Strong references for the fire-and-forget outbox-flush tasks the
        # WS client kicks off on reconnect. ``asyncio.create_task`` only
        # keeps a weak ref in the loop, so without this set the GC could
        # drop a mid-flight flush and the retry would silently vanish.
        self._on_connect_tasks: set[asyncio.Task] = set()

    async def start(self) -> None:
        self.cfg.state_dir.mkdir(parents=True, exist_ok=True)
        self.cfg.audit_dir.mkdir(parents=True, exist_ok=True)
        self.project_map.refresh()
        logger.info(
            "Ghost daemon started (developer_id=%s, ui=http://%s:%d)",
            self.cfg.developer_id,
            self.cfg.ui.bind_address,
            self.cfg.ui.port,
        )

    async def collect_recent_turns(self, limit_per_source: int = 60) -> list[Turn]:
        """Collect recent turns from all supported session sources.

        Sources:
        - JSONL files in resolved_session_dirs (Claude Code, Codex)
        - Open Code SQLite database
        - Aider chat history JSONL files
        """
        turns: list[Turn] = []

        # 1. JSONL files (Claude Code, Codex)
        for session_dir in self.cfg.resolved_session_dirs:
            jsonl_files = sorted(
                session_dir.rglob("*.jsonl"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for jsonl in jsonl_files[:3]:
                try:
                    turns.extend(await self.tailer.tail_recent(jsonl, n=limit_per_source))
                except Exception as exc:
                    logger.warning("Could not tail %s: %s", jsonl.name, exc)
                if len(turns) >= limit_per_source:
                    break
            if len(turns) >= limit_per_source:
                break

        # 2. Open Code sessions
        try:
            session_ids = self.opencode_tailer.list_sessions()
            for session_id in session_ids:
                turns.extend(await self.opencode_tailer.tail_recent(session_id, n=limit_per_source))
                if len(turns) >= limit_per_source:
                    break
        except Exception as exc:
            logger.warning("Could not read Open Code sessions: %s", exc)

        # 3. Aider chat history files (look in project roots)
        # Aider typically stores history in .aider.chat.history.json or similar
        for project_root in self.cfg.project_roots:
            project_path = Path(project_root).expanduser()
            if not project_path.exists():
                continue
            for history_file in project_path.rglob("*.aider.chat.history.json"):
                try:
                    turns.extend(await self.aider_tailer.tail_recent(history_file, n=limit_per_source))
                except Exception as exc:
                    logger.warning("Could not tail Aider history %s: %s", history_file.name, exc)
                if len(turns) >= limit_per_source:
                    break
            # Also check for .aider.history.json
            for history_file in project_path.rglob(".aider.history.json"):
                try:
                    turns.extend(await self.aider_tailer.tail_recent(history_file, n=limit_per_source))
                except Exception as exc:
                    logger.warning("Could not tail Aider history %s: %s", history_file.name, exc)
                if len(turns) >= limit_per_source:
                    break

        return turns

    async def run_forever(self) -> None:
        await self.start()

        tasks: list[asyncio.Task] = []

        live_probe_subs = self.subscriber_registry.subscribers_for_channel("live_probe")
        if live_probe_subs:
            from ghost_daemon.agents.discovery_agent import DiscoveryAgent
            from ghost_daemon.agents.probe_agent import ProbeAgent
            from ghost_daemon.transport.ws_client import WSClient

            probe_agent = ProbeAgent(self.cfg, self.llm, self.collect_recent_turns, store=self.store)
            discovery_agent = DiscoveryAgent(self.cfg, self.llm, self.collect_recent_turns)
            machine_id = self.cfg.machine_id

            for row in live_probe_subs:
                identity = self.subscriber_registry.to_identity(row)
                self.pairing_status.register(identity.subscriber_id, identity.name)

                def _on_disconnect(err="", sid=identity.subscriber_id):
                    self.pairing_status.mark_disconnected(sid, err)

                client = WSClient(
                    identity, self.cfg.developer_id, machine_id,
                    probe_agent, discovery_agent=discovery_agent,
                    turn_collector=self.collect_recent_turns, cfg=self.cfg,
                    on_connect=self._make_on_connect(identity.subscriber_id),
                    on_disconnect=_on_disconnect,
                )
                tasks.append(asyncio.create_task(
                    client.run_forever(),
                    name=f"ws_client:{row.id}",
                ))
            logger.info(
                "Started %d WS client(s) for live_probe subscribers",
                len(live_probe_subs),
            )

        if self.cfg.schedule.standup or self.cfg.schedule.digest:
            from ghost_daemon.scheduler import Scheduler
            scheduler = Scheduler(self.cfg, self)
            tasks.append(asyncio.create_task(scheduler.run(), name="scheduler"))
            logger.info("Scheduler task started")

        tasks.append(asyncio.create_task(self._dejavu_scan_loop(), name="dejavu_scan"))
        logger.info("Deja-Vu scanner started")

        tasks.append(asyncio.create_task(self._outbox_retry_loop(), name="outbox_retry"))
        logger.info("Outbox retry worker started")

        config = uvicorn.Config(
            app=self._app,
            host=self.cfg.ui.bind_address,
            port=self.cfg.ui.port,
            log_level="warning",
        )
        server = uvicorn.Server(config)
        try:
            await server.serve()
        finally:
            for t in tasks:
                t.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

    async def index_approved(self, approved) -> None:
        """Embed and store an approved artifact in Qdrant for historical context retrieval."""
        try:
            payload = approved.payload
            text = _artifact_text(approved.artifact_type, payload)
            vec = await self.llm.embed(text)
            payload_dict = payload.model_dump(mode="json") if hasattr(payload, "model_dump") else {}
            await self.qdrant.upsert_approved(
                approved_id=approved.approval_id,
                developer_id=approved.developer_id,
                artifact_type=approved.artifact_type,
                payload=payload_dict,
                text=text,
                vector=vec,
                approved_at=approved.approved_at.isoformat(),
            )
        except Exception as exc:
            logger.debug("Qdrant index_approved skipped: %s", exc)

    def get_app(self):
        return self._app

    async def _retry_outbox_row(self, row) -> None:
        """Attempt one retry for a single outbox row. Deletes on 2xx, bumps
        attempts on failure, drops after MAX_AGE with a warning.
        """
        from ghost_daemon.transport.push import push_body

        if self.outbox.is_expired(row):
            logger.warning(
                "Dropping outbox row %s (approval_id=%s, subscriber=%s): "
                "older than retention window (%d attempts, last_error=%s)",
                row.id, row.approval_id, row.subscriber_id,
                row.attempts, row.last_error[:80],
            )
            self.outbox.drop_row(row.id)
            return

        sub_row = self.subscriber_registry.get(row.subscriber_id)
        if sub_row is None or sub_row.revoked_at:
            # Subscriber vanished — don't keep retrying forever.
            logger.info(
                "Dropping outbox row %s: subscriber %s revoked or missing",
                row.id, row.subscriber_id,
            )
            self.outbox.drop_row(row.id)
            return

        identity = self.subscriber_registry.to_identity(sub_row)
        body = row.body_json.encode("utf-8")
        ok = await push_body(body, identity, self.cfg.developer_id)
        if ok:
            self.outbox.mark_sent(row.id)
        else:
            self.outbox.mark_failed(row.id, error="retry failed")

    async def flush_outbox_for_subscriber(self, subscriber_id: str) -> None:
        """Retry every queued row for one subscriber, ignoring backoff.

        Called from the WSClient on_connect callback: if the subscriber is
        reachable again we don't want the dev waiting out 30 minutes before
        the retry fires.
        """
        rows = self.outbox.list_due_for_subscriber(subscriber_id)
        if not rows:
            return
        logger.info(
            "Flushing %d outbox row(s) for subscriber %s on reconnect",
            len(rows), subscriber_id,
        )
        for row in rows:
            try:
                await self._retry_outbox_row(row)
            except Exception as exc:
                logger.warning("Outbox flush blip for row %s: %s", row.id, exc)

    async def _drain_outbox_once(self) -> None:
        """One pass over ``outbox.list_due()``. Extracted from the retry loop
        so tests can drive the drain logic deterministically.
        """
        due = self.outbox.list_due()
        if not due:
            return
        for row in due:
            try:
                await self._retry_outbox_row(row)
            except Exception as exc:
                logger.warning("Outbox retry blip for row %s: %s", row.id, exc)

    async def _outbox_retry_loop(self) -> None:
        """Periodically drain due outbox rows.

        Wakes every 30s to match the first backoff step, so a failure can be
        retried as soon as it's eligible.
        """
        interval_s = 30
        while True:
            try:
                await asyncio.sleep(interval_s)
                await self._drain_outbox_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Outbox loop blip: %s", exc)

    def _make_on_connect(self, sid: str):
        """Build the WS client's on-connect callback for one subscriber id.

        The flush task is tracked in ``self._on_connect_tasks`` and removed
        via ``add_done_callback`` so the event loop keeps a strong ref
        until the flush is actually finished. Without this the asyncio GC
        could reap the task mid-flight (the loop holds only weak refs to
        tasks it wasn't awaited on) and the reconnect-drain would silently
        disappear.
        """
        def _on_connect() -> None:
            self.pairing_status.mark_connected(sid)
            # The replica just came back. Flush anything queued for it
            # without waiting for the 30s–30min backoff clock.
            try:
                task = asyncio.create_task(
                    self.flush_outbox_for_subscriber(sid),
                    name=f"outbox_flush:{sid}",
                )
            except RuntimeError:
                # No running loop — drop silently.
                return
            self._on_connect_tasks.add(task)
            task.add_done_callback(self._on_connect_tasks.discard)

        return _on_connect

    async def _dejavu_scan_loop(self) -> None:
        """Every 15 minutes, scan recent session turns for struggle-then-success
        patterns and submit any new BugResolution to the gate.

        De-dupes by error_signature against the recent-drafts table so we don't
        resubmit the same resolution over and over.
        """
        from ghost_daemon.agents.dejavu_detector import detect_resolutions
        from vantage.schemas import DraftPayload

        interval_s = 900  # 15 minutes
        while True:
            try:
                await asyncio.sleep(interval_s)
                turns = []
                for session_dir in self.cfg.resolved_session_dirs:
                    jsonl_files = sorted(
                        session_dir.rglob("*.jsonl"),
                        key=lambda p: p.stat().st_mtime,
                        reverse=True,
                    )
                    for jsonl in jsonl_files[:3]:
                        try:
                            turns.extend(await self.tailer.tail_recent(jsonl, n=60))
                        except Exception:
                            continue
                    if len(turns) >= 60:
                        break
                turns = turns[:60]
                if not turns:
                    continue

                # Pull recent drafts to de-dupe
                recent = self.store.list_recent(limit=50)
                recent_sigs: set[str] = set()
                for r in recent:
                    if r.artifact_type != "bug_resolution":
                        continue
                    try:
                        import json as _j
                        src = r.edited_payload_json or r.payload_json
                        payload = _j.loads(src)
                        sig = payload.get("error_signature", "")
                        if sig:
                            recent_sigs.add(sig)
                    except Exception:
                        continue

                resolutions = detect_resolutions(
                    turns, developer_id=self.cfg.developer_id, repo="",
                )
                for res in resolutions:
                    if res.error_signature in recent_sigs:
                        continue
                    draft = DraftPayload(
                        artifact_type="bug_resolution",
                        payload=res,
                        developer_id=self.cfg.developer_id,
                    )
                    self.gate.submit(draft)
                    logger.info(
                        "Deja-Vu: submitted bug_resolution draft for sig=%r (attempts=%d)",
                        res.error_signature[:60], res.attempt_count,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Deja-Vu scan blip: %s", exc)
