"""History and semantic search over approved artifacts (Qdrant-backed)."""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from ghost_daemon.ui.state import LocalState


def make_router(state: LocalState) -> APIRouter:
    r = APIRouter()
    cfg, qdrant, llm = state.cfg, state.qdrant, state.llm

    @r.get("/api/history")
    async def api_history(artifact_type: str | None = None, limit: int = 20):
        """Recent approved artifacts from Qdrant for context inspection."""
        if qdrant is None:
            return JSONResponse([])
        items = await qdrant.list_approved(cfg.developer_id, artifact_type=artifact_type, limit=limit)
        return JSONResponse(items)

    @r.get("/api/search")
    async def api_search(q: str, artifact_type: str | None = None, limit: int = 10):
        """Semantic search over approved artifacts."""
        if qdrant is None or llm is None:
            return JSONResponse({"error": "Qdrant or embedder not configured"}, status_code=503)
        vec = await llm.embed(q)
        results = await qdrant.search_approved(vec, cfg.developer_id, artifact_type=artifact_type, top_k=limit)
        return JSONResponse({"query": q, "results": results})

    return r
