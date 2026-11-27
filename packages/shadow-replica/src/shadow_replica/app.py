from __future__ import annotations

import logging
import json
import time
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from vantage.retry import RetryPolicy, with_retry

from shadow_replica.agent.chat_memory import ChatMemory
from shadow_replica.agent.subscriber_agent import SubscriberAgent
from shadow_replica.api.dashboard import make_router as make_dashboard_router
from shadow_replica.api.github_webhook import make_router as make_github_webhook_router
from shadow_replica.api.probe import make_router as make_probe_router
from shadow_replica.api.receive import make_router as make_receive_router
from shadow_replica.api.timeline import make_router as make_timeline_router
from shadow_replica.api.ui_api import make_ui_router
from shadow_replica.api.wiretap import make_router as make_wiretap_router
from shadow_replica.auth.token_verify import verify_request
from shadow_replica.collision.detector import CollisionDetector
from shadow_replica.config import ReplicaConfig
from shadow_replica.connections.ws_hub import WSHub
from shadow_replica.models.embedder import Embedder
from shadow_replica.observability import (
    RequestIdLogFilter, RequestIdMiddleware, maybe_setup_otel,
)
from shadow_replica.observability.http_metrics import MetricsMiddleware
from shadow_replica.storage.received_store import ReceivedStore
from shadow_replica.wiretap.bus import WiretapBus

_STATIC_DIR = Path(__file__).parent / "static"

logger = logging.getLogger(__name__)


def _rate_key(request: Request) -> str:
    """Rate-limit key: prefer bearer token identity, fall back to IP."""
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        # Use a hash of the token so we don't log the raw token.
        import hashlib
        return "token:" + hashlib.sha256(auth.removeprefix("Bearer ").strip().encode()).hexdigest()[:16]
    return f"ip:{get_remote_address(request)}"


limiter = Limiter(key_func=_rate_key, default_limits=["200/minute", "20/second"])

_STATIC_DIR = Path(__file__).parent / "static"

logger = logging.getLogger(__name__)


class _LLMWrapper:
    """Thin async LLM wrapper exposing a uniform complete() interface.

    Instrumented with the ``vantage_llm_*`` series — every call lands a
    latency sample, a per-outcome counter, and (where the SDK exposes it)
    an input/output token tally. The labels keep provider+model+operation
    low-cardinality so Grafana groupings stay cheap.

    Includes exponential backoff retry for transient failures.
    """

    def __init__(
        self,
        client,
        model: str,
        is_anthropic: bool = False,
        provider: str = "",
        retry_policy: "RetryPolicy | None" = None,
    ) -> None:
        self._client = client
        self._model = model
        self._is_anthropic = is_anthropic
        self._provider = provider or ("anthropic" if is_anthropic else "openai_compat")
        self._retry_policy = retry_policy or RetryPolicy(
            max_attempts=3,
            base_delay=1.0,
            max_delay=30.0,
            jitter=0.2,
            retry_exceptions=(
                ConnectionError,
                TimeoutError,
                IOError,
            ),
        )

    async def complete(self, messages: list[dict], max_tokens: int = 500) -> str:
        from shadow_replica.metrics import (
            llm_call_duration_seconds, llm_calls_total, llm_tokens_total,
        )

        operation = "messages.create" if self._is_anthropic else "chat.completions.create"
        provider, model = self._provider, self._model

        async def _call() -> str:
            t0 = time.monotonic()
            try:
                if self._is_anthropic:
                    resp = await self._client.messages.create(
                        model=model, max_tokens=max_tokens, messages=messages,
                    )
                    text = resp.content[0].text
                    usage = getattr(resp, "usage", None)
                    if usage is not None:
                        in_tok = int(getattr(usage, "input_tokens", 0) or 0)
                        out_tok = int(getattr(usage, "output_tokens", 0) or 0)
                        if in_tok:
                            llm_tokens_total.labels(provider=provider, model=model, kind="input").inc(in_tok)
                        if out_tok:
                            llm_tokens_total.labels(provider=provider, model=model, kind="output").inc(out_tok)
                else:
                    resp = await self._client.chat.completions.create(
                        model=model, messages=messages, max_tokens=max_tokens,
                    )
                    text = resp.choices[0].message.content or ""
                    usage = getattr(resp, "usage", None)
                    if usage is not None:
                        in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
                        out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
                        if in_tok:
                            llm_tokens_total.labels(provider=provider, model=model, kind="input").inc(in_tok)
                        if out_tok:
                            llm_tokens_total.labels(provider=provider, model=model, kind="output").inc(out_tok)
                llm_calls_total.labels(
                    provider=provider, model=model, operation=operation, outcome="ok",
                ).inc()
                return text
            except Exception:
                llm_calls_total.labels(
                    provider=provider, model=model, operation=operation, outcome="error",
                ).inc()
                raise
            finally:
                llm_call_duration_seconds.labels(
                    provider=provider, model=model, operation=operation,
                ).observe(time.monotonic() - t0)

        return await with_retry(_call, policy=self._retry_policy)


class _MockReplicaLLM:
    """Deterministic stand-in LLM for the offline demo.

    Mirrors the ``complete(messages, max_tokens=...)`` contract of
    ``_LLMWrapper``. Used when ``cfg.llm.provider == "mock"`` so the demo
    can exercise the subscriber-agent path without an API key.
    """
    model_id = "mock-replica"

    async def complete(self, messages: list[dict], max_tokens: int = 500) -> str:
        user = next((m.get("content", "") for m in messages if m.get("role") == "user"), "")
        q = user.strip().lower()[:400]
        if not q:
            return "Demo mode: ask a question about what the team shipped recently."
        return (
            f"Demo mode answer for {q!r}: in a real deployment this would be a "
            "grounded summary over the artifacts in the store."
        )


def _build_llm(cfg: "ReplicaConfig") -> "_LLMWrapper | _MockReplicaLLM | None":
    """Build a lightweight LLM wrapper for the subscriber agent, or None."""
    if cfg.llm.provider.lower() == "mock":
        return _MockReplicaLLM()
    try:
        import os
        from openai import AsyncOpenAI

        provider = cfg.llm.provider.lower()
        model = cfg.llm.model or "gpt-4o-mini"
        api_key = os.environ.get(cfg.llm.api_key_env, "") if cfg.llm.api_key_env else ""

        # Shared retry policy for all providers
        retry_policy = RetryPolicy(
            max_attempts=3,
            base_delay=1.0,
            max_delay=30.0,
            jitter=0.2,
            retry_exceptions=(
                ConnectionError,
                TimeoutError,
                IOError,
            ),
        )

        if provider == "ollama":
            client = AsyncOpenAI(base_url=f"{cfg.llm.endpoint}/v1", api_key="ollama")
            return _LLMWrapper(client, model, provider="ollama", retry_policy=retry_policy)
        if provider in ("openrouter", "openai_compat", "groq", "grok"):
            endpoint = cfg.llm.endpoint or {
                "groq": "https://api.groq.com/openai/v1",
                "grok": "https://api.x.ai/v1",
                "openrouter": "https://openrouter.ai/api/v1",
            }.get(provider, cfg.llm.endpoint)
            client = AsyncOpenAI(base_url=endpoint, api_key=api_key or "x")
            return _LLMWrapper(client, model, provider=provider, retry_policy=retry_policy)
        if provider == "anthropic":
            from anthropic import AsyncAnthropic
            client = AsyncAnthropic(api_key=api_key)
            return _LLMWrapper(
                client, model or "claude-haiku-4-5-20251001",
                is_anthropic=True, provider="anthropic", retry_policy=retry_policy,
            )
        client = AsyncOpenAI(api_key=api_key)
        return _LLMWrapper(client, model, provider=provider or "openai", retry_policy=retry_policy)
    except Exception as exc:
        logger.warning("Could not build replica LLM client: %s", exc)
        return None


def build_app(
    cfg: ReplicaConfig,
    chat_memory: "ChatMemory | None" = None,
) -> FastAPI:
    embedder = Embedder(
        provider=cfg.embeddings.provider,
        model=cfg.embeddings.model,
        endpoint=cfg.embeddings.endpoint,
    ) if cfg.qdrant.enabled else None

    store = ReceivedStore(
        qdrant_url=cfg.qdrant.url,
        embedder=embedder,
        enabled=cfg.qdrant.enabled,
    )
    bus = WiretapBus()
    collision = CollisionDetector()
    hub = WSHub(bus=bus, collision=collision)

    llm = _build_llm(cfg) if cfg.llm.provider.strip() else None
    agent = SubscriberAgent(store, llm=llm, embedder=embedder)

    # Manager agent (M13) — tool-calling investigation surface. Requires
    # provider=anthropic + ANTHROPIC_API_KEY; otherwise /ui/api/chat 503s.
    from shadow_replica.agent.manager_agent import build_manager_agent
    from shadow_replica.agent.tools import ToolContext
    if chat_memory is None:
        # Use unique DB per process+worker+random to avoid parallel test collisions on Windows.
        # In production this is a single process so the suffix is harmless.
        import os
        import uuid
        worker_id = os.environ.get("PYTEST_XDIST_WORKER", "")
        pid = os.getpid()
        suffix_parts = []
        if worker_id:
            suffix_parts.append(worker_id)
        if pid > 1:
            suffix_parts.append(str(pid))
        # Add random component for per-test uniqueness within same worker
        suffix_parts.append(uuid.uuid4().hex[:8])
        suffix = "." + ".".join(suffix_parts) if suffix_parts else ""
        chat_memory = ChatMemory(cfg.config_dir / f"chat_memory{suffix}.db")
    tool_ctx = ToolContext(store=store, hub=hub, cfg=cfg, agent=agent)
    manager_agent = build_manager_agent(tool_ctx, chat_memory, cfg, bus=bus)

    app = FastAPI(title="Vantage Shadow Replica", docs_url="/docs", redoc_url=None, openapi_url="/openapi.json")
    # Store chat_memory on app.state for test fixture access
    app.state.chat_memory = chat_memory
    # Rate limiting — added first so it wraps everything.
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    # Metrics middleware is added BEFORE RequestIdMiddleware so it becomes
    # the inner middleware — its ``dispatch`` sees the final status_code
    # emitted by downstream handlers. RequestIdMiddleware then wraps it so
    # its own 4xx/5xx would also be counted if it ever started rejecting.
    app.add_middleware(MetricsMiddleware)
    app.add_middleware(RequestIdMiddleware)

    # Opt-in OTel wiring. Registering the OTel middleware AFTER our own means
    # OTel's span wraps our middleware — so when RequestIdMiddleware consults
    # ``otel_trace_id_hex()`` it sees the just-opened span. Flag-gated and
    # dep-optional: no-op when ``VANTAGE_OTEL_ENABLED`` is unset or the OTel
    # packages aren't installed.
    maybe_setup_otel(app)

    # Make every log record carry the current request-id so operators can
    # correlate a push → receive → notify → agent-tool-call chain. Installed
    # on the root logger so handlers set up by uvicorn/pytest see it too.
    _root = logging.getLogger()
    if not any(isinstance(f, RequestIdLogFilter) for f in _root.filters):
        _root.addFilter(RequestIdLogFilter())

    app.include_router(make_receive_router(store, cfg.trusted_devs, bus=bus, notifications=cfg.notifications))
    app.include_router(make_timeline_router(store, cfg.trusted_devs))
    app.include_router(make_probe_router(hub, store, cfg.trusted_devs, bus=bus))
    app.include_router(make_dashboard_router(store, cfg.trusted_devs))
    app.include_router(make_ui_router(store, hub, cfg, agent=agent, bus=bus, manager_agent=manager_agent))
    app.include_router(make_wiretap_router(bus, cfg))
    app.include_router(make_github_webhook_router(cfg, store, bus=bus, notifications=cfg.notifications, hub=hub))

    @app.get("/", include_in_schema=False)
    async def serve_dashboard():
        return FileResponse(_STATIC_DIR / "index.html")

    @app.get("/health")
    async def health():
        return JSONResponse({"status": "ok", "trusted_devs": len(cfg.trusted_devs)})

    @app.get("/metrics")
    async def metrics(request: Request):
        """Prometheus scrape endpoint — protected by manager token."""
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
        provided = auth.removeprefix("Bearer ").strip()
        import hmac
        if not cfg.manager_token or not hmac.compare_digest(provided, cfg.manager_token):
            return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/v1/collisions/for-me")
    async def collisions_for_me(request: Request, hours: int = 48, limit: int = 20):
        """Dev-facing collision heads-up.

        Returns the subset of recent semantic/file collisions that involve
        the developer identified by the bearer token. The ghost UI polls
        this to show a pre-push "someone else is near this file" warning.

        Auth: Bearer token = the same subscriber token the dev uses to push.
        No body signature required (GET).
        """
        matched = verify_request(request, b"", cfg.trusted_devs)
        hours = max(1, min(int(hours), 24 * 14))
        limit = max(1, min(int(limit), 50))

        from shadow_replica.collision.semantic import SemanticCollisionDetector
        detector = SemanticCollisionDetector(store)
        dev_name_map = {d.developer_id: d.name for d in cfg.trusted_devs}
        all_items = await detector.scan_recent(
            hours=hours,
            max_collisions=100,
            dev_name_map=dev_name_map,
        )
        mine = [
            c for c in all_items
            if c.developer_a == matched.developer_id or c.developer_b == matched.developer_id
        ][:limit]
        return JSONResponse({
            "developer_id": matched.developer_id,
            "hours": hours,
            "count": len(mine),
            "collisions": [c.model_dump(mode="json") for c in mine],
        })

    @app.post("/v1/agent/query")
    async def agent_query(request: Request):
        body = await request.body()
        verify_request(request, body, cfg.trusted_devs)
        try:
            data = json.loads(body)
        except Exception:
            return JSONResponse({"error": "invalid JSON"}, status_code=400)
        query = data.get("query", "")
        developer_id = data.get("developer_id")
        channel = data.get("channel")
        if not query:
            return JSONResponse({"error": "query required"}, status_code=400)
        result = await agent.run_async(query, developer_id=developer_id, channel=channel)
        return JSONResponse(result)

    # ── Dev-daemon WebSocket endpoint ─────────────────────────────────────────

    @app.websocket("/v1/ws/{developer_id}")
    async def ws_endpoint(developer_id: str, websocket: WebSocket, machine_id: str = ""):
        auth = websocket.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            await websocket.close(code=4001)
            return

        token = auth.removeprefix("Bearer ").strip()
        matched = None
        for dev in cfg.trusted_devs:
            import hmac as _hmac
            if _hmac.compare_digest(dev.token_value, token) and dev.developer_id == developer_id:
                matched = dev
                break

        if matched is None:
            logger.warning("WS auth failed for developer_id=%s", developer_id)
            await websocket.close(code=4001)
            return

        effective_machine_id = machine_id or websocket.headers.get("X-Vantage-Developer-Id", developer_id)
        await hub.handle_connection(developer_id, effective_machine_id, websocket)

    # Shutdown: close chat_memory to release SQLite file locks (Windows).
    @app.on_event("shutdown")
    async def _shutdown_chat_memory():
        try:
            chat_memory.close()
        except Exception:
            pass

    return app
