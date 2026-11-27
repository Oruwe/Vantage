"""Manager agent chat: one-shot, SSE streaming, approval resume, conversations."""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from shadow_replica.api.deps import UIState, _require_manager

logger = logging.getLogger(__name__)


def make_router(state: UIState) -> APIRouter:
    r = APIRouter(tags=["chat"])
    cfg = state.cfg
    manager_agent = state.manager_agent

    @r.post("/chat")
    async def chat(request: Request):
        """Send a message to the tool-calling manager agent.

        Body: {"message": str, "conversation_id": str?}
        Returns: {"conversation_id", "assistant_message", "tool_calls": [...], ...}
        """
        _require_manager(request, cfg.manager_token)
        if manager_agent is None:
            raise HTTPException(503, "Manager agent not configured. Set [llm] provider=anthropic in replica.toml and export ANTHROPIC_API_KEY.")
        try:
            data = await request.json()
        except Exception:
            raise HTTPException(400, "Invalid JSON")
        message = (data.get("message") or "").strip()
        conversation_id = (data.get("conversation_id") or "").strip() or None
        if not message:
            raise HTTPException(400, "message required")

        auth_token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        try:
            result = await manager_agent.run_turn(
                manager_token=auth_token,
                message=message,
                conversation_id=conversation_id,
            )
        except RuntimeError as exc:
            raise HTTPException(503, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))

        return JSONResponse({
            "conversation_id": result.conversation_id,
            "assistant_message": result.assistant_message,
            "tool_calls": [
                {
                    "tool_use_id": tc.tool_use_id,
                    "tool_name": tc.tool_name,
                    "tool_input": tc.tool_input,
                    "tool_output_preview": tc.tool_output_preview,
                    "latency_ms": tc.latency_ms,
                }
                for tc in result.tool_calls
            ],
            "stop_reason": result.stop_reason,
            "loops": result.loops,
            "model": result.model,
            "budget_exhausted": result.budget_exhausted,
        })

    @r.post("/chat/stream")
    async def chat_stream(request: Request):
        """SSE variant of /chat. Yields chunks per round of the agent loop.

        Response is `text/event-stream`. Each event is a JSON object:
            event: started    data: {"conversation_id": "..."}
            event: tool_call  data: {"id": "...", "tool": "...", "args": {...}}
            event: tool_result data: {"id": "...", "preview": "...", "latency_ms": N}
            event: message_delta data: {"content": "..."}
            event: done       data: {"conversation_id": "...", "loops": N, ...}
            event: error      data: {"detail": "..."}
        """
        _require_manager(request, cfg.manager_token)
        if manager_agent is None:
            raise HTTPException(503, "Manager agent not configured. Set [llm] provider=anthropic in replica.toml and export ANTHROPIC_API_KEY.")
        try:
            data = await request.json()
        except Exception:
            raise HTTPException(400, "Invalid JSON")
        message = (data.get("message") or "").strip()
        conversation_id = (data.get("conversation_id") or "").strip() or None
        if not message:
            raise HTTPException(400, "message required")
        auth_token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()

        async def _event_stream():
            try:
                async for chunk in manager_agent.run_turn_stream(
                    manager_token=auth_token,
                    message=message,
                    conversation_id=conversation_id,
                ):
                    event_name = chunk.get("type", "message")
                    payload = {k: v for k, v in chunk.items() if k != "type"}
                    yield f"event: {event_name}\ndata: {json.dumps(payload, default=str)}\n\n"
            except Exception as exc:
                logger.exception("chat stream failed")
                yield f"event: error\ndata: {json.dumps({'detail': str(exc)})}\n\n"

        return StreamingResponse(
            _event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @r.post("/chat/approve")
    async def chat_approve(request: Request):
        """Resume a paused agent run after the manager says yes/no on a
        dangerous tool call. Streams the continuation as SSE."""
        _require_manager(request, cfg.manager_token)
        if manager_agent is None:
            raise HTTPException(503, "Manager agent not configured.")
        try:
            data = await request.json()
        except Exception:
            raise HTTPException(400, "Invalid JSON")
        tool_use_id = (data.get("tool_use_id") or "").strip()
        if not tool_use_id:
            raise HTTPException(400, "tool_use_id required")
        approved = bool(data.get("approved"))
        auth_token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()

        async def _event_stream():
            try:
                async for chunk in manager_agent.resume_after_approval(
                    manager_token=auth_token,
                    tool_use_id=tool_use_id,
                    approved=approved,
                ):
                    event_name = chunk.get("type", "message")
                    payload = {k: v for k, v in chunk.items() if k != "type"}
                    yield f"event: {event_name}\ndata: {json.dumps(payload, default=str)}\n\n"
            except Exception as exc:
                logger.exception("chat approve stream failed")
                yield f"event: error\ndata: {json.dumps({'detail': str(exc)})}\n\n"

        return StreamingResponse(
            _event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @r.get("/chat/pending/{tool_use_id}")
    async def chat_pending(request: Request, tool_use_id: str):
        """Peek at a pending approval so the UI can show the full args to the manager."""
        _require_manager(request, cfg.manager_token)
        if manager_agent is None:
            raise HTTPException(503, "Manager agent not configured")
        auth_token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        pending = manager_agent.pending_approval(auth_token, tool_use_id)
        if pending is None:
            raise HTTPException(404, "No pending approval with that id")
        return JSONResponse(pending)

    @r.get("/chat/conversations")
    async def list_chat_conversations(request: Request, limit: int = 20):
        _require_manager(request, cfg.manager_token)
        if manager_agent is None:
            return JSONResponse({"conversations": []})
        auth_token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        return JSONResponse({
            "conversations": manager_agent.list_conversations(auth_token, limit=limit),
        })

    @r.get("/chat/conversations/{conversation_id}")
    async def get_chat_conversation(request: Request, conversation_id: str):
        _require_manager(request, cfg.manager_token)
        if manager_agent is None:
            raise HTTPException(503, "Manager agent not configured")
        auth_token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        turns = manager_agent.list_turns(auth_token, conversation_id)
        return JSONResponse({"conversation_id": conversation_id, "turns": turns})

    @r.delete("/chat/conversations/{conversation_id}")
    async def delete_chat_conversation(request: Request, conversation_id: str):
        _require_manager(request, cfg.manager_token)
        if manager_agent is None:
            raise HTTPException(503, "Manager agent not configured")
        auth_token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        ok = manager_agent.delete_conversation(auth_token, conversation_id)
        if not ok:
            raise HTTPException(404, "Conversation not found")
        return JSONResponse({"ok": True, "conversation_id": conversation_id})

    return r
