"""Shared dependencies for the manager UI routers.

The original ``ui_api.py`` was a single 1,100-line factory whose nested
handlers closed over ``store``/``hub``/``cfg``/``agent``/``bus``/
``manager_agent``. Splitting it into per-domain routers needs a way to pass
that bundle without re-plumbing every handler, so it lives in ``UIState``.
"""
from __future__ import annotations

import hmac as _hmac
from dataclasses import dataclass
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request

if TYPE_CHECKING:
    from shadow_replica.agent.manager_agent import ManagerAgent
    from shadow_replica.agent.subscriber_agent import SubscriberAgent
    from shadow_replica.config import ReplicaConfig
    from shadow_replica.connections.ws_hub import WSHub
    from shadow_replica.storage.received_store import ReceivedStore


@dataclass
class UIState:
    """Everything the ``/ui/api`` handlers need, in one object."""

    store: "ReceivedStore"
    hub: "WSHub"
    cfg: "ReplicaConfig"
    agent: "SubscriberAgent | None" = None
    bus: object | None = None
    manager_agent: "ManagerAgent | None" = None


def _require_manager(request: Request, manager_token: str) -> None:
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Manager token required")
    provided = auth.removeprefix("Bearer ").strip()
    if not manager_token or not _hmac.compare_digest(provided, manager_token):
        raise HTTPException(status_code=401, detail="Invalid manager token")


def _extract_summary(channel: str, payload: dict) -> str:
    try:
        ch = channel.lower()
        if ch == "commit_report":
            return payload.get("author_msg", "")[:120]
        elif ch == "weekly_digest":
            highlights = payload.get("highlights", [])
            return highlights[0][:120] if highlights else "Weekly digest"
        elif ch == "standup":
            today = payload.get("today", [])
            return today[0][:120] if today else "Standup update"
        elif ch == "pr_draft":
            return payload.get("title", "PR draft")[:120]
        elif ch == "live_probe":
            summary = payload.get("fallback_summary", "")
            return summary[:120] if summary else f"Probe: {payload.get('policy_decision', 'unknown')}"
        elif ch == "bug_resolution":
            sig = payload.get("error_signature", "")[:80]
            fix = payload.get("fix_summary", "")[:40]
            return f"{sig} → {fix}" if sig else "bug resolution"
        elif ch == "github_event":
            base = (payload.get("summary") or payload.get("title") or "")[:120]
            followup = (payload.get("followup_summary") or "").strip()
            if followup:
                return f"{base} · {followup[:120]}"
            return base or "GitHub event"
    except Exception:
        pass
    return channel
