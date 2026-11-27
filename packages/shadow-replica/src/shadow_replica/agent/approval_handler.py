"""Manager approval handling for dangerous tool calls.

Handles the pause/resume flow when a tool requires confirmation.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, TYPE_CHECKING

from vantage.a2a import A2AAgentRef, A2AEnvelope, A2AIntent

from shadow_replica.agent import tools as toolmod
from shadow_replica.agent.chat_memory import hash_manager_token

if TYPE_CHECKING:
    from shadow_replica.wiretap.bus import WiretapBus
    from shadow_replica.agent.tools.base import ToolContext
    from shadow_replica.agent.chat_memory import ChatMemory

logger = logging.getLogger(__name__)


@dataclass
class PendingApproval:
    """State for a tool call awaiting manager approval."""
    conversation_id: str
    manager_token_hash: str
    tool_use_id: str
    tool_name: str
    tool_input: dict
    messages_before_results: list[dict]
    tool_results_so_far: list[dict]
    remaining_tool_uses: list[dict]
    last_text: str = ""
    loops: int = 0


class ApprovalHandler:
    """Manages pending approvals and the resume-after-approval flow."""

    def __init__(self, tool_ctx: "ToolContext", memory: "ChatMemory", bus: "WiretapBus | None" = None):
        self._tool_ctx = tool_ctx
        self._memory = memory
        self._bus = bus
        self._pending: dict[str, PendingApproval] = {}

    # ─── Public API ──────────────────────────────────────────────────────────

    def set_pending(self, approval: PendingApproval) -> None:
        """Register a tool call awaiting approval."""
        self._pending[approval.tool_use_id] = approval

    def get_pending(self, manager_token: str, tool_use_id: str) -> dict | None:
        """Peek at a pending approval (for the UI to show tool/args before confirming)."""
        p = self._pending.get(tool_use_id)
        if p is None:
            return None
        if p.manager_token_hash != hash_manager_token(manager_token):
            return None
        return {
            "tool_use_id": tool_use_id,
            "tool_name": p.tool_name,
            "tool_input": p.tool_input,
            "conversation_id": p.conversation_id,
        }

    async def resume_after_approval(
        self,
        manager_token: str,
        tool_use_id: str,
        approved: bool,
        anthropic_client: Any,
        model: str,
    ):
        """Finish a tool call that was paused for manager confirmation.

        Yields chunk dicts with types: tool_result, tool_call, message_delta, done, error.
        """
        pending = self._pending.pop(tool_use_id, None)
        if pending is None:
            yield {"type": "error", "detail": f"no pending approval for {tool_use_id}"}
            return

        if pending.manager_token_hash != hash_manager_token(manager_token):
            # Replay-attack guard
            self._pending[tool_use_id] = pending
            yield {"type": "error", "detail": "not authorized for this pending approval"}
            return

        if anthropic_client is None:
            yield {"type": "error", "detail": "Anthropic client not configured"}
            return

        convo = self._memory.get_or_create(
            pending.manager_token_hash,
            conversation_id=pending.conversation_id,
        )
        messages: list[dict] = list(pending.messages_before_results)
        tool_results_payload: list[dict] = list(pending.tool_results_so_far)
        tool_name = pending.tool_name
        tool_input = pending.tool_input
        last_text = pending.last_text
        loops = pending.loops

        # Resolve the paused tool.
        t0 = time.monotonic()
        if approved:
            try:
                result = await toolmod.invoke(self._tool_ctx, tool_name, tool_input)
            except Exception as exc:
                result = {"error": f"tool failed: {exc}"}
        else:
            result = {
                "status": "denied_by_manager",
                "message": (
                    "The manager declined to execute this tool call. "
                    "Explain what you'd learn from it and ask again, or try a "
                    "safe read-only alternative."
                ),
            }
        latency_ms = int((time.monotonic() - t0) * 1000)

        try:
            result_json = json.dumps(result, default=str)
        except Exception:
            result_json = json.dumps({"error": "unserializable tool result"})
        preview = result_json[:400]

        self._memory.append_turn(
            convo.conversation_id,
            role="tool",
            content=result_json,
            tool_name=tool_name,
            tool_call_id=tool_use_id,
            tool_input_json=json.dumps(tool_input, default=str),
        )
        tool_results_payload.append({
            "type": "tool_result",
            "tool_use_id": tool_use_id,
            "content": result_json,
        })

        yield {
            "type": "tool_result",
            "id": tool_use_id,
            "tool": tool_name,
            "preview": preview,
            "latency_ms": latency_ms,
            "approved": bool(approved),
        }

        if self._bus is not None:
            try:
                agent_ref = A2AAgentRef(kind="manager-agent", label="Manager Agent")
                tool_ref = A2AAgentRef(kind="shadow-replica", label=tool_name)
                self._bus.publish(A2AEnvelope(
                    intent=A2AIntent.AGENT_TOOL_RESULT,
                    from_agent=tool_ref,
                    to_agent=agent_ref,
                    session_id=convo.conversation_id,
                    latency_ms=latency_ms,
                    summary=f"{tool_name} → {'approved' if approved else 'denied'}",
                    payload={"tool": tool_name, "preview": preview, "approved": bool(approved)},
                ))
            except Exception as exc:
                logger.debug("Wiretap publish on resume failed: %s", exc)

        # If more dangerous tools were queued behind this one, re-pause on the
        # next one. Otherwise push the accumulated results back to the model.
        remaining = list(pending.remaining_tool_uses)
        while remaining:
            tu = remaining.pop(0)
            tu_id = tu.get("id") or ""
            tu_name = tu.get("name") or ""
            tu_input = tu.get("input") or {}
            if toolmod.requires_confirmation(tu_name):
                yield {
                    "type": "tool_call",
                    "id": tu_id,
                    "tool": tu_name,
                    "args": _coerce_jsonable(tu_input),
                    "requires_confirmation": True,
                }
                self._pending[tu_id] = PendingApproval(
                    conversation_id=convo.conversation_id,
                    manager_token_hash=pending.manager_token_hash,
                    tool_use_id=tu_id,
                    tool_name=tu_name,
                    tool_input=tu_input,
                    messages_before_results=messages,
                    tool_results_so_far=tool_results_payload,
                    remaining_tool_uses=remaining,
                    last_text=last_text,
                    loops=loops,
                )
                yield {
                    "type": "done",
                    "conversation_id": convo.conversation_id,
                    "loops": loops,
                    "stop_reason": "awaiting_approval",
                    "budget_exhausted": False,
                    "pending_approval": True,
                    "pending_tool_use_id": tu_id,
                    "model": model,
                }
                return
            # Safe tool left over from the paused round — execute inline.
            yield {"type": "tool_call", "id": tu_id, "tool": tu_name, "args": _coerce_jsonable(tu_input)}
            t0 = time.monotonic()
            try:
                r2 = await toolmod.invoke(self._tool_ctx, tu_name, tu_input)
            except Exception as exc:
                r2 = {"error": str(exc)}
            latency_ms2 = int((time.monotonic() - t0) * 1000)
            try:
                r2_json = json.dumps(r2, default=str)
            except Exception:
                r2_json = json.dumps({"error": "unserializable"})
            self._memory.append_turn(
                convo.conversation_id, role="tool", content=r2_json,
                tool_name=tu_name, tool_call_id=tu_id,
                tool_input_json=json.dumps(tu_input, default=str),
            )
            tool_results_payload.append({
                "type": "tool_result", "tool_use_id": tu_id, "content": r2_json,
            })
            yield {
                "type": "tool_result", "id": tu_id, "tool": tu_name,
                "preview": r2_json[:400], "latency_ms": latency_ms2,
            }

        # All of this round's tool uses have been resolved — hand the results
        # back to the model and continue the loop.
        messages.append({"role": "user", "content": tool_results_payload})
        # Note: the caller should continue the agent loop from here
        yield {
            "type": "continue_loop",
            "conversation_id": convo.conversation_id,
            "messages": messages,
            "tool_results_payload": tool_results_payload,
            "last_text": last_text,
            "loops": loops,
        }


from .anthropic_helpers import _coerce_jsonable