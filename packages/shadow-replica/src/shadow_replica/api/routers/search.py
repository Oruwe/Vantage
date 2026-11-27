"""Query, semantic search, and broadcast converse."""
from __future__ import annotations

import json
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from shadow_replica.api.deps import UIState, _extract_summary, _require_manager


def make_router(state: UIState) -> APIRouter:
    r = APIRouter(tags=["search"])
    store, hub, cfg = state.store, state.hub, state.cfg
    agent, bus = state.agent, state.bus

    @r.post("/query")
    async def query(request: Request):
        _require_manager(request, cfg.manager_token)
        body = await request.body()
        try:
            data = json.loads(body)
        except Exception:
            raise HTTPException(400, "Invalid JSON")
        q = data.get("query", "")
        developer_id = data.get("developer_id") or None
        channel = data.get("channel") or None
        if not q:
            raise HTTPException(400, "query required")
        _agent = agent
        if _agent is None:
            from shadow_replica.agent.subscriber_agent import SubscriberAgent
            _agent = SubscriberAgent(store, embedder=store._embedder)

        req_env = None
        if bus is not None:
            from vantage.a2a import A2AAgentRef, A2AEnvelope, A2AIntent
            req_env = A2AEnvelope(
                intent=A2AIntent.INTENT_DISCOVERY,
                from_agent=A2AAgentRef(kind="manager-ui", label="Manager"),
                to_agent=A2AAgentRef(kind="subscriber-agent", label="Subscriber Agent"),
                summary=f"query: {q[:120]}",
                payload={"query": q, "developer_id": developer_id, "channel": channel},
            )
            try:
                bus.publish(req_env)
            except Exception:
                pass

        t0 = time.monotonic()
        result = await _agent.run_async(q, developer_id=developer_id, channel=channel)
        if bus is not None and req_env is not None:
            from vantage.a2a import A2AAgentRef, A2AEnvelope, A2AIntent
            latency_ms = int((time.monotonic() - t0) * 1000)
            ans = result.get("answer", "") if isinstance(result, dict) else ""
            try:
                bus.publish(A2AEnvelope(
                    session_id=req_env.turn_id,
                    parent_turn_id=req_env.turn_id,
                    intent=A2AIntent.SYNTHESIS_ACK,
                    from_agent=A2AAgentRef(kind="subscriber-agent", label="Subscriber Agent"),
                    to_agent=A2AAgentRef(kind="manager-ui", label="Manager"),
                    latency_ms=latency_ms,
                    summary=f"answer: {str(ans)[:120]}",
                    payload={"answer_preview": str(ans)[:400]},
                ))
            except Exception:
                pass
        return JSONResponse(result)

    @r.get("/search")
    async def search(
        request: Request,
        q: str,
        developer_id: str | None = None,
        channel: str | None = None,
        limit: int = 10,
    ):
        """Semantic search over received artifacts."""
        _require_manager(request, cfg.manager_token)
        if not q:
            raise HTTPException(400, "q required")
        results = await store.semantic_search(
            query=q,
            developer_id=developer_id or None,
            channel=channel or None,
            limit=min(limit, 50),
        )
        dev_name_map = {d.developer_id: d.name for d in cfg.trusted_devs}
        for r in results:
            r["developer_name"] = dev_name_map.get(r.get("developer_id", ""), r.get("developer_id", ""))
            r["summary"] = _extract_summary(r.get("channel", ""), r.get("payload", {}))
        return JSONResponse({"query": q, "results": results})

    @r.post("/converse")
    async def converse(request: Request):
        """Broadcast a question to online ghosts in parallel; return their answers."""
        _require_manager(request, cfg.manager_token)
        body = await request.body()
        try:
            data = json.loads(body)
        except Exception:
            raise HTTPException(400, "Invalid JSON")
        prompt = (data.get("prompt") or "").strip()
        dev_ids = data.get("developer_ids") or None
        if not prompt:
            raise HTTPException(400, "prompt required")
        results = await hub.converse(prompt, developer_ids=dev_ids)
        return JSONResponse({"prompt": prompt, "results": results})

    return r
