"""Background work scheduled by the approve route: push + vector indexing."""
from __future__ import annotations

import logging

from vantage.schemas import Channel

logger = logging.getLogger(__name__)

# Artifact type → push channel. Every artifact type the daemon can approve
# must appear here, otherwise the push silently falls back to weekly_digest
# and subscribers of the real channel never see it.
_ARTIFACT_CHANNELS: dict[str, Channel] = {
    "weekly_digest": Channel.WEEKLY_DIGEST,
    "commit_report": Channel.COMMIT_REPORT,
    "standup": Channel.STANDUP,
    "pr_draft": Channel.PR_DRAFT,
    "quick_note": Channel.QUICK_NOTE,
    "bug_resolution": Channel.BUG_RESOLUTION,
    "github_event": Channel.GITHUB_EVENT,
}


async def index_in_qdrant(approved, *, llm, qdrant) -> None:
    """Embed and store an approved artifact so it shows up in history/search."""
    from ghost_daemon.daemon import _artifact_text

    if llm is None or qdrant is None:
        return
    try:
        text = _artifact_text(approved.artifact_type, approved.payload)
        vec = await llm.embed(text)
        payload_dict = approved.payload.model_dump(mode="json") if hasattr(approved.payload, "model_dump") else {}
        await qdrant.upsert_approved(
            approved_id=approved.approval_id,
            developer_id=approved.developer_id,
            artifact_type=approved.artifact_type,
            payload=payload_dict,
            text=text,
            vector=vec,
            approved_at=approved.approved_at.isoformat(),
        )
    except Exception as exc:
        logger.debug("Qdrant index skipped: %s", exc)


async def push_to_subscribers(
    approved,
    artifact_type: str,
    *,
    subscriber_registry,
    cfg,
    outbox,
) -> None:
    """Push an approved artifact to every subscriber of its channel."""
    from ghost_daemon.transport.push import push_body

    channel = _ARTIFACT_CHANNELS.get(artifact_type, Channel.WEEKLY_DIGEST)
    targets = subscriber_registry.subscribers_for_channel(channel.value)

    # Serialize once so retries can reuse the exact same bytes (and
    # therefore the exact same approval_id) — see the ApprovalPayload
    # schema: approval_id uses default_factory=uuid4, so rebuilding from
    # the store would break the replica's dedupe on retry.
    body = approved.model_dump_json().encode("utf-8")

    for row in targets:
        identity = subscriber_registry.to_identity(row)
        ok = await push_body(body, identity, cfg.developer_id)
        if ok:
            continue
        logger.warning("Push to %s (%s) failed", row.name, row.id)
        if outbox is not None:
            outbox.enqueue(
                approval_id=approved.approval_id,
                subscriber_id=identity.subscriber_id,
                body=body,
                last_error="initial push failed",
            )
