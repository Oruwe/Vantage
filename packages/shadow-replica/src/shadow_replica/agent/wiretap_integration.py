"""Wiretap event publishing for the manager agent.

Handles publishing A2A envelopes for tool calls, results, and responses.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from vantage.a2a import A2AAgentRef, A2AEnvelope, A2AIntent

if TYPE_CHECKING:
    from shadow_replica.wiretap.bus import WiretapBus

logger = logging.getLogger(__name__)


AGENT_REF = A2AAgentRef(kind="manager-agent", label="Manager Agent")
UI_REF = A2AAgentRef(kind="manager-ui", label="Manager")


class WiretapPublisher:
    """Publishes manager agent events to the wiretap bus."""

    def __init__(self, bus: "WiretapBus | None"):
        self._bus = bus

    def is_active(self) -> bool:
        return self._bus is not None

    # ─── Tool Call Events ──────────────────────────────────────────────────

    def publish_tool_call(
        self,
        session_id: str,
        tool_name: str,
        tool_input: dict,
        requires_confirmation: bool = False,
    ) -> None:
        """Publish AGENT_TOOL_CALL envelope."""
        if not self._bus:
            return
        try:
            tool_ref = A2AAgentRef(kind="shadow-replica", label=tool_name)
            self._bus.publish(A2AEnvelope(
                intent=A2AIntent.AGENT_TOOL_CALL,
                from_agent=AGENT_REF,
                to_agent=tool_ref,
                session_id=session_id,
                summary=f"{tool_name}({_short_args(tool_input)})"
                         + (" — needs approval" if requires_confirmation else ""),
                payload={"tool": tool_name, "input": _coerce_jsonable(tool_input),
                         "requires_confirmation": requires_confirmation},
            ))
        except Exception as exc:
            logger.debug("Wiretap publish tool call failed: %s", exc)

    def publish_tool_call_pending(
        self,
        session_id: str,
        tool_name: str,
        tool_input: dict,
        tool_use_id: str,
    ) -> None:
        """Publish AGENT_TOOL_CALL with awaiting_approval status."""
        if not self._bus:
            return
        try:
            tool_ref = A2AAgentRef(kind="manager-ui", label="Manager")
            self._bus.publish(A2AEnvelope(
                intent=A2AIntent.AGENT_TOOL_CALL,
                from_agent=AGENT_REF,
                to_agent=tool_ref,
                session_id=session_id,
                status="awaiting_approval",
                summary=f"{tool_name}({_short_args(tool_input)}) — needs approval",
                payload={"tool": tool_name, "input": _coerce_jsonable(tool_input),
                         "requires_confirmation": True,
                         "tool_use_id": tool_use_id},
            ))
        except Exception as exc:
            logger.debug("Wiretap publish pending tool failed: %s", exc)

    def publish_tool_result(
        self,
        session_id: str,
        tool_name: str,
        tool_input: dict,
        result_preview: str,
        latency_ms: int,
        parent_turn_id: str | None = None,
    ) -> None:
        """Publish AGENT_TOOL_RESULT envelope."""
        if not self._bus:
            return
        try:
            tool_ref = A2AAgentRef(kind="shadow-replica", label=tool_name)
            call_env = A2AEnvelope(
                intent=A2AIntent.AGENT_TOOL_CALL,
                from_agent=AGENT_REF,
                to_agent=tool_ref,
                session_id=session_id,
                summary=f"{tool_name}({_short_args(tool_input)})",
                payload={"tool": tool_name, "input": _coerce_jsonable(tool_input)},
            )
            self._bus.publish(call_env)
            self._bus.publish(A2AEnvelope(
                intent=A2AIntent.AGENT_TOOL_RESULT,
                from_agent=tool_ref,
                to_agent=AGENT_REF,
                session_id=session_id,
                parent_turn_id=call_env.turn_id if parent_turn_id is None else parent_turn_id,
                latency_ms=latency_ms,
                summary=f"{tool_name} → {result_preview[:120]}",
                payload={"tool": tool_name, "preview": result_preview},
            ))
        except Exception as exc:
            logger.debug("Wiretap publish tool result failed: %s", exc)

    def publish_tool_result_resume(
        self,
        session_id: str,
        tool_name: str,
        result_preview: str,
        latency_ms: int,
        approved: bool,
    ) -> None:
        """Publish AGENT_TOOL_RESULT for a resumed (approved/denied) tool."""
        if not self._bus:
            return
        try:
            tool_ref = A2AAgentRef(kind="shadow-replica", label=tool_name)
            self._bus.publish(A2AEnvelope(
                intent=A2AIntent.AGENT_TOOL_RESULT,
                from_agent=tool_ref,
                to_agent=AGENT_REF,
                session_id=session_id,
                latency_ms=latency_ms,
                summary=f"{tool_name} → {'approved' if approved else 'denied'}",
                payload={"tool": tool_name, "preview": result_preview, "approved": approved},
            ))
        except Exception as exc:
            logger.debug("Wiretap publish resume failed: %s", exc)

    # ─── Response Events ──────────────────────────────────────────────────

    def publish_response(
        self,
        session_id: str,
        response_text: str,
        loops: int,
    ) -> None:
        """Publish AGENT_RESPONSE envelope."""
        if not self._bus:
            return
        try:
            self._bus.publish(A2AEnvelope(
                intent=A2AIntent.AGENT_RESPONSE,
                from_agent=AGENT_REF,
                to_agent=UI_REF,
                session_id=session_id,
                summary=response_text[:160],
                payload={"text": response_text[:1200], "loops": loops},
            ))
        except Exception as exc:
            logger.debug("Wiretap publish response failed: %s", exc)


# ─── Helpers ────────────────────────────────────────────────────────────────

def _short_args(d: dict) -> str:
    try:
        parts = []
        for k, v in d.items():
            vs = str(v)
            if len(vs) > 24:
                vs = vs[:21] + "…"
            parts.append(f"{k}={vs}")
        return ", ".join(parts)[:120]
    except Exception:
        return ""


def _coerce_jsonable(d):
    import json
    try:
        return json.loads(json.dumps(d, default=str))
    except Exception:
        return {}