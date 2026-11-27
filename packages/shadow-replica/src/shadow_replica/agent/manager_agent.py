"""Tool-calling manager agent with conversation memory.

Drives the Anthropic tool-use loop: send user turn → model emits text or
tool_use → run the tool → send tool_result back → loop until the model stops
or we hit the budget. Prompt caching keeps the system + tool defs free on
every turn after the first.

Phase 1: non-streaming. The endpoint builds the final response in one shot and
also emits one A2AEnvelope per tool call so the wiretap stays live.
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, TYPE_CHECKING


from shadow_replica.agent.chat_memory import ChatMemory, hash_manager_token
from shadow_replica.agent import tools as toolmod
from shadow_replica.observability import current_trace_id

from .anthropic_helpers import (
    _cached_system_blocks,
    _cached_tool_blocks,
    _turns_to_anthropic_messages,
    _extract_text,
    _serialize_blocks,
    _block_type,
    _attr,
    _coerce_jsonable,
    _tu_to_dict,
)
from .approval_handler import ApprovalHandler, PendingApproval
from .wiretap_integration import WiretapPublisher

if TYPE_CHECKING:
    from shadow_replica.wiretap.bus import WiretapBus
    from shadow_replica.agent.tools.base import ToolContext

logger = logging.getLogger(__name__)

_MAX_LOOPS = 8
_MAX_OUTPUT_TOKENS = 4096
_DEFAULT_MODEL = "claude-sonnet-4-6"
_HAIKU_MODEL = "claude-haiku-4-5-20251001"


@dataclass
class ToolCallRecord:
    tool_use_id: str
    tool_name: str
    tool_input: dict
    tool_output_preview: str = ""
    latency_ms: int = 0


@dataclass
class AgentTurnResult:
    conversation_id: str
    assistant_message: str
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    stop_reason: str = ""
    loops: int = 0
    model: str = ""
    budget_exhausted: bool = False


class ManagerAgent:
    """Owns one agent instance; call `run_turn` per user message."""

    def __init__(
        self,
        tool_ctx: "ToolContext",
        memory: ChatMemory,
        anthropic_client: Any | None = None,
        model: str = _DEFAULT_MODEL,
        bus: "WiretapBus | None" = None,
    ) -> None:
        self._tool_ctx = tool_ctx
        self._memory = memory
        self._client = anthropic_client
        self._model = model
        self._bus = bus
        self._approvals = ApprovalHandler(tool_ctx, memory, bus)
        self._wiretap = WiretapPublisher(bus)

    # ── Public API ────────────────────────────────────────────────────────────

    async def run_turn(
        self,
        manager_token: str,
        message: str,
        conversation_id: str | None = None,
    ) -> AgentTurnResult:
        if not message.strip():
            raise ValueError("message is required")
        if self._client is None:
            raise RuntimeError("Anthropic client not configured; set [llm] in replica.toml with provider=anthropic")

        mgr_hash = hash_manager_token(manager_token)
        convo = self._memory.get_or_create(mgr_hash, conversation_id=conversation_id, title_seed=message)

        self._memory.append_turn(convo.conversation_id, role="user", content=message)
        if not convo.title:
            self._memory.update_title_if_blank(convo.conversation_id, message)

        history_turns = self._memory.list_turns(convo.conversation_id)
        messages = _turns_to_anthropic_messages(history_turns)

        tool_calls: list[ToolCallRecord] = []
        last_text = ""
        stop_reason = ""
        loops = 0
        budget_exhausted = False

        for _ in range(_MAX_LOOPS):
            loops += 1
            resp = await self._client.messages.create(
                model=self._model,
                max_tokens=_MAX_OUTPUT_TOKENS,
                system=_cached_system_blocks(),
                tools=_cached_tool_blocks(),
                messages=messages,
            )
            stop_reason = getattr(resp, "stop_reason", "") or ""
            blocks = list(getattr(resp, "content", []) or [])

            text_this_round = _extract_text(blocks)
            tool_uses = [b for b in blocks if _block_type(b) == "tool_use"]

            if text_this_round:
                last_text = text_this_round

            messages.append({"role": "assistant", "content": _serialize_blocks(blocks)})

            if not tool_uses:
                if last_text:
                    self._memory.append_turn(convo.conversation_id, role="assistant", content=last_text)
                break

            tool_results_payload: list[dict] = []
            for tu in tool_uses:
                tu_id = _attr(tu, "id") or ""
                tu_name = _attr(tu, "name") or ""
                tu_input = _attr(tu, "input") or {}
                if not isinstance(tu_input, dict):
                    try:
                        tu_input = dict(tu_input)
                    except Exception:
                        tu_input = {}

                requires_confirmation = toolmod.requires_confirmation(tu_name)
                latency_ms = 0

                if requires_confirmation:
                    # Non-streaming endpoint can't prompt for confirmation
                    result = {
                        "status": "requires_streaming_endpoint",
                        "message": (
                            f"The tool '{tu_name}' requires manager confirmation. "
                            "Use the streaming endpoint (/ui/api/chat/stream) so "
                            "the manager can approve or deny this call interactively."
                        ),
                    }
                else:
                    t0 = time.monotonic()
                    try:
                        result = await toolmod.invoke(self._tool_ctx, tu_name, tu_input)
                    except Exception as exc:
                        result = {"error": str(exc)}
                    latency_ms = int((time.monotonic() - t0) * 1000)

                try:
                    result_json = json.dumps(result, default=str)
                except Exception:
                    result_json = json.dumps({"error": "unserializable tool result"})
                preview = result_json[:400]

                tool_calls.append(ToolCallRecord(
                    tool_use_id=tu_id,
                    tool_name=tu_name,
                    tool_input=tu_input,
                    tool_output_preview=preview,
                    latency_ms=latency_ms,
                ))

                self._memory.append_turn(
                    convo.conversation_id,
                    role="tool",
                    content=result_json,
                    tool_name=tu_name,
                    tool_call_id=tu_id,
                    tool_input_json=json.dumps(tu_input, default=str),
                )

                tool_results_payload.append({
                    "type": "tool_result",
                    "tool_use_id": tu_id,
                    "content": result_json,
                })

                # Wiretap
                self._wiretap.publish_tool_result(
                    session_id=convo.conversation_id,
                    tool_name=tu_name,
                    tool_input=tu_input,
                    result_preview=preview,
                    latency_ms=latency_ms,
                )

            messages.append({"role": "user", "content": tool_results_payload})

            if stop_reason != "tool_use":
                pass
        else:
            budget_exhausted = True
            notice = (
                "I hit the per-turn investigation budget (8 tool steps). "
                "Here's what I found so far:\n\n" + (last_text or "(no partial text)")
            )
            self._memory.append_turn(convo.conversation_id, role="assistant", content=notice)
            last_text = notice

        self._wiretap.publish_response(convo.conversation_id, last_text, loops)

        return AgentTurnResult(
            conversation_id=convo.conversation_id,
            assistant_message=last_text,
            tool_calls=tool_calls,
            stop_reason=stop_reason,
            loops=loops,
            model=self._model,
            budget_exhausted=budget_exhausted,
        )

    async def run_turn_stream(
        self,
        manager_token: str,
        message: str,
        conversation_id: str | None = None,
    ) -> AsyncGenerator[dict, None]:
        """Streaming variant of run_turn — yields chunk dicts round by round.

        Chunk shapes:
          {"type": "started", "conversation_id": "...", "trace_id": "..."}
          {"type": "tool_call", "id": "...", "tool": "...", "args": {...},
                                "requires_confirmation": bool}
          {"type": "tool_result", "id": "...", "tool": "...", "preview": "...",
                                "latency_ms": N, "approved": bool}
          {"type": "message_delta", "content": "..."}
          {"type": "done", "conversation_id": "...", "loops": N, "stop_reason": "...",
                                "budget_exhausted": bool, "pending_approval": bool,
                                "pending_tool_use_id": "..."}
          {"type": "error", "detail": "..."}
          {"type": "continue_loop", ...}

        Round-level streaming, not token-level. For dangerous tools (those with
        requires_confirmation=True) the stream pauses after yielding the
        tool_call chunk and emits a done chunk with pending_approval=True; the
        caller must invoke resume_after_approval() to continue.
        """
        if not message.strip():
            yield {"type": "error", "detail": "message is required"}
            return
        if self._client is None:
            yield {"type": "error", "detail": "Anthropic client not configured"}
            return

        mgr_hash = hash_manager_token(manager_token)
        convo = self._memory.get_or_create(mgr_hash, conversation_id=conversation_id, title_seed=message)
        self._memory.append_turn(convo.conversation_id, role="user", content=message)
        if not convo.title:
            self._memory.update_title_if_blank(convo.conversation_id, message)

        trace_id = current_trace_id()
        logger.info(
            "Manager agent run_turn_stream starting (convo=%s, loops_cap=%d)",
            convo.conversation_id, _MAX_LOOPS,
        )
        yield {
            "type": "started",
            "conversation_id": convo.conversation_id,
            "trace_id": trace_id,
        }

        history_turns = self._memory.list_turns(convo.conversation_id)
        messages = _turns_to_anthropic_messages(history_turns)

        async for chunk in self._run_loop(
            convo=convo,
            mgr_hash=mgr_hash,
            messages=messages,
            loops_so_far=0,
            last_text="",
        ):
            yield chunk

    async def resume_after_approval(
        self,
        manager_token: str,
        tool_use_id: str,
        approved: bool,
    ) -> AsyncGenerator[dict, None]:
        """Finish a tool call that was paused for manager confirmation."""
        async for chunk in self._approvals.resume_after_approval(
            manager_token=manager_token,
            tool_use_id=tool_use_id,
            approved=approved,
            anthropic_client=self._client,
            model=self._model,
        ):
            if chunk.get("type") == "continue_loop":
                # Continue the agent loop with the resolved tool result
                async for sub_chunk in self._run_loop(
                    convo=self._memory.get_or_create(
                        hash_manager_token(manager_token),
                        conversation_id=chunk["conversation_id"],
                    ),
                    mgr_hash=hash_manager_token(manager_token),
                    messages=chunk["messages"],
                    loops_so_far=chunk["loops"],
                    last_text=chunk["last_text"],
                ):
                    yield sub_chunk
            else:
                yield chunk

    def pending_approval(self, manager_token: str, tool_use_id: str) -> dict | None:
        """Peek at a pending approval (for the UI to show tool/args before confirming)."""
        return self._approvals.get_pending(manager_token, tool_use_id)

    async def _run_loop(
        self,
        convo,
        mgr_hash: str,
        messages: list[dict],
        loops_so_far: int,
        last_text: str,
    ) -> AsyncGenerator[dict, None]:
        """Shared agent-loop body. Yields chunks until a terminal state."""
        loops = loops_so_far
        stop_reason = ""
        budget_exhausted = False
        pending_tool_use_id: str | None = None

        while loops < _MAX_LOOPS:
            loops += 1
            try:
                resp = await self._client.messages.create(
                    model=self._model,
                    max_tokens=_MAX_OUTPUT_TOKENS,
                    system=_cached_system_blocks(),
                    tools=_cached_tool_blocks(),
                    messages=messages,
                )
            except Exception as exc:
                yield {"type": "error", "detail": f"model call failed: {exc}"}
                return

            stop_reason = getattr(resp, "stop_reason", "") or ""
            blocks = list(getattr(resp, "content", []) or [])
            text_this_round = _extract_text(blocks)
            tool_uses = [b for b in blocks if _block_type(b) == "tool_use"]

            if text_this_round:
                last_text = text_this_round
                yield {"type": "message_delta", "content": text_this_round}

            messages.append({"role": "assistant", "content": _serialize_blocks(blocks)})

            if not tool_uses:
                if last_text:
                    self._memory.append_turn(convo.conversation_id, role="assistant", content=last_text)
                break

            tool_results_payload: list[dict] = []
            paused = False
            for i, tu in enumerate(tool_uses):
                tu_id = _attr(tu, "id") or ""
                tu_name = _attr(tu, "name") or ""
                tu_input = _attr(tu, "input") or {}
                if not isinstance(tu_input, dict):
                    try:
                        tu_input = dict(tu_input)
                    except Exception:
                        tu_input = {}

                requires_confirmation = toolmod.requires_confirmation(tu_name)

                if requires_confirmation:
                    yield {
                        "type": "tool_call",
                        "id": tu_id,
                        "tool": tu_name,
                        "args": _coerce_jsonable(tu_input),
                        "requires_confirmation": True,
                    }
                    self._approvals.set_pending(PendingApproval(
                        conversation_id=convo.conversation_id,
                        manager_token_hash=mgr_hash,
                        tool_use_id=tu_id,
                        tool_name=tu_name,
                        tool_input=tu_input,
                        messages_before_results=messages,
                        tool_results_so_far=tool_results_payload,
                        remaining_tool_uses=[_tu_to_dict(x) for x in tool_uses[i+1:]],
                        last_text=last_text,
                        loops=loops,
                    ))
                    # Wiretap for pending approval
                    self._wiretap.publish_tool_call_pending(
                        session_id=convo.conversation_id,
                        tool_name=tu_name,
                        tool_input=tu_input,
                        tool_use_id=tu_id,
                    )
                    pending_tool_use_id = tu_id
                    paused = True
                    break

                # Safe tool — execute inline.
                yield {
                    "type": "tool_call",
                    "id": tu_id,
                    "tool": tu_name,
                    "args": _coerce_jsonable(tu_input),
                }

                t0 = time.monotonic()
                try:
                    result = await toolmod.invoke(self._tool_ctx, tu_name, tu_input)
                except Exception as exc:
                    result = {"error": str(exc)}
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
                    tool_name=tu_name,
                    tool_call_id=tu_id,
                    tool_input_json=json.dumps(tu_input, default=str),
                )

                tool_results_payload.append({
                    "type": "tool_result",
                    "tool_use_id": tu_id,
                    "content": result_json,
                })

                yield {
                    "type": "tool_result",
                    "id": tu_id,
                    "tool": tu_name,
                    "preview": preview,
                    "latency_ms": latency_ms,
                }

                # Wiretap
                self._wiretap.publish_tool_result(
                    session_id=convo.conversation_id,
                    tool_name=tu_name,
                    tool_input=tu_input,
                    result_preview=preview,
                    latency_ms=latency_ms,
                )

            if paused:
                yield {
                    "type": "done",
                    "conversation_id": convo.conversation_id,
                    "loops": loops,
                    "stop_reason": "awaiting_approval",
                    "budget_exhausted": False,
                    "pending_approval": True,
                    "pending_tool_use_id": pending_tool_use_id,
                    "model": self._model,
                }
                return

            messages.append({"role": "user", "content": tool_results_payload})
        else:
            budget_exhausted = True
            notice = (
                "I hit the per-turn investigation budget (8 tool steps). "
                "Here's what I found so far:\n\n" + (last_text or "(no partial text)")
            )
            self._memory.append_turn(convo.conversation_id, role="assistant", content=notice)
            last_text = notice
            yield {"type": "message_delta", "content": notice}

        self._wiretap.publish_response(convo.conversation_id, last_text, loops)

        yield {
            "type": "done",
            "conversation_id": convo.conversation_id,
            "loops": loops,
            "stop_reason": stop_reason,
            "budget_exhausted": budget_exhausted,
            "model": self._model,
        }

    # ── Conversation Management ─────────────────────────────────────────────

    def list_conversations(self, manager_token: str, limit: int = 20) -> list[dict]:
        mgr_hash = hash_manager_token(manager_token)
        convos = self._memory.list_conversations(mgr_hash, limit=limit)
        return [
            {
                "conversation_id": c.conversation_id,
                "title": c.title,
                "created_at": c.created_at.isoformat(),
                "last_turn_at": c.last_turn_at.isoformat(),
                "turn_count": c.turn_count,
            }
            for c in convos
        ]

    def list_turns(self, manager_token: str, conversation_id: str) -> list[dict]:
        mgr_hash = hash_manager_token(manager_token)
        convo = self._memory.get_or_create(mgr_hash, conversation_id=conversation_id)
        if convo.conversation_id != conversation_id:
            return []
        turns = self._memory.list_turns(conversation_id)
        return [
            {
                "turn_id": t.turn_id,
                "role": t.role,
                "content": t.content,
                "tool_name": t.tool_name,
                "tool_call_id": t.tool_call_id,
                "created_at": t.created_at.isoformat(),
            }
            for t in turns
        ]

    def delete_conversation(self, manager_token: str, conversation_id: str) -> bool:
        return self._memory.delete_conversation(hash_manager_token(manager_token), conversation_id)


# ── Factory ──────────────────────────────────────────────────────────────────

def build_manager_agent(
    tool_ctx: "ToolContext",
    memory: ChatMemory,
    cfg,
    bus=None,
) -> "ManagerAgent | None":
    """Try to build a ManagerAgent from `cfg.llm`. Returns None if not configured."""
    provider = (cfg.llm.provider or "").lower()
    if provider != "anthropic":
        logger.info("Manager agent disabled: provider=%r (needs 'anthropic')", provider)
        return None
    api_key_env = cfg.llm.api_key_env or "ANTHROPIC_API_KEY"
    api_key = os.environ.get(api_key_env, "")
    if not api_key:
        logger.info("Manager agent disabled: %s not set", api_key_env)
        return None
    try:
        from anthropic import AsyncAnthropic
        client = AsyncAnthropic(api_key=api_key)
    except Exception as exc:
        logger.warning("anthropic SDK import failed: %s", exc)
        return None
    model = cfg.llm.model or _DEFAULT_MODEL
    return ManagerAgent(tool_ctx=tool_ctx, memory=memory, anthropic_client=client, model=model, bus=bus)