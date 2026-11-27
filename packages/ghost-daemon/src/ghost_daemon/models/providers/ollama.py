from __future__ import annotations

import time

import httpx

from ghost_daemon.metrics import (
    embedder_duration_seconds, llm_calls_total,
    llm_tokens_total,
)
from vantage.retry import with_retry, RetryPolicy


class OllamaProvider:
    def __init__(
        self,
        model: str,
        endpoint: str = "http://localhost:11434",
        embed_model: str = "nomic-embed-text",
        retry_policy: RetryPolicy | None = None,
    ) -> None:
        self._model = model
        self._embed_model = embed_model
        self._endpoint = endpoint.rstrip("/")
        self._retry_policy = retry_policy or RetryPolicy(
            max_attempts=3,
            base_delay=1.0,
            max_delay=30.0,
            jitter=0.2,
            retry_exceptions=(
                ConnectionError,
                TimeoutError,
                IOError,
                httpx.ConnectError,
                httpx.TimeoutException,
                httpx.HTTPStatusError,
            ),
        )

    @property
    def model_id(self) -> str:
        return f"ollama/{self._model}"

    async def complete(self, messages: list[dict], *, max_tokens: int = 600) -> str:
        provider, model, operation = "ollama", self._model, "chat"

        async def _call() -> str:
            async with httpx.AsyncClient(timeout=120.0) as client:
                r = await client.post(
                    f"{self._endpoint}/api/chat",
                    json={"model": model, "messages": messages, "stream": False},
                )
                r.raise_for_status()
                data = r.json()
            # Ollama reports token counts under *_count fields.
            in_tok = int(data.get("prompt_eval_count", 0) or 0)
            out_tok = int(data.get("eval_count", 0) or 0)
            if in_tok:
                llm_tokens_total.labels(provider=provider, model=model, kind="input").inc(in_tok)
            if out_tok:
                llm_tokens_total.labels(provider=provider, model=model, kind="output").inc(out_tok)
            llm_calls_total.labels(
                provider=provider, model=model, operation=operation, outcome="ok",
            ).inc()
            return data["message"]["content"]

        return await with_retry(_call, policy=self._retry_policy)

    async def embed(self, text: str) -> list[float]:
        async def _call() -> list[float]:
            async with httpx.AsyncClient(timeout=60.0) as client:
                r = await client.post(
                    f"{self._endpoint}/api/embeddings",
                    json={"model": self._embed_model, "prompt": text},
                )
                r.raise_for_status()
                return r.json()["embedding"]

        t0 = time.monotonic()
        try:
            vec = await with_retry(_call, policy=self._retry_policy)
            embedder_duration_seconds.labels(backend="ollama", outcome="ok").observe(
                time.monotonic() - t0,
            )
            return vec
        except Exception:
            embedder_duration_seconds.labels(backend="ollama", outcome="error").observe(
                time.monotonic() - t0,
            )
            raise
