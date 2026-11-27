"""Test-suite fast-path and shared fixtures.

The default dev-loop goal is <2 min for the full suite. Two things dominated
the slow run:

  1. QdrantStore / ReceivedStore / Embedder probe their backends (Qdrant,
     Ollama) on first use. Each probe eats a 5–10s timeout when the backend
     is down. Dozens of tests hit this.
  2. No parallelism — single-process pytest on Windows is slow per-test.

Fix (1) by stubbing the probes to fail fast. Fix (2) by running under
pytest-xdist (``-n auto`` in pyproject.toml).

Tests that *do* want Qdrant/Ollama should use the ``real_backends`` marker;
we skip the fast-path monkeypatches when a test opts in.
"""
from __future__ import annotations

import asyncio
import os
import secrets
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest

if TYPE_CHECKING:
    from ghost_daemon.config import Config
    from shadow_replica.config import ReplicaConfig


def pytest_configure(config: pytest.Config) -> None:
    """Register markers used by the suite."""
    config.addinivalue_line(
        "markers",
        "unit: fast pure-logic tests, no I/O (default, runs on `pytest tests/`)",
    )
    config.addinivalue_line(
        "markers",
        "integration: real components wired together, TestClient, in-memory DBs",
    )
    config.addinivalue_line(
        "markers",
        "e2e: full process + network, real daemons, real HTTP (slow)",
    )
    config.addinivalue_line(
        "markers",
        "contract: pins public HTTP/CLI surface",
    )
    config.addinivalue_line(
        "markers",
        "slow: integration tests that exercise real I/O or long waits — "
        "skipped by default, run with `pytest -m slow`.",
    )
    config.addinivalue_line(
        "markers",
        "real_backends: test wants real Qdrant/Ollama/remote endpoints. "
        "Skips the fast-path mocks.",
    )
    config.addinivalue_line(
        "markers",
        "llm_eval: test that calls a real LLM endpoint. Costs money per run. "
        "Skipped by default; opt in with `pytest -m llm_eval` AND set "
        "ANTHROPIC_API_KEY. Gate to main-branch CI only.",
    )

    # Disable the `anonymized_telemetry` opt-in that qdrant-client prints on
    # first use — pure noise in CI.
    os.environ.setdefault("QDRANT_CLIENT_FORCE_DISABLE_CHECK_VERSION", "1")
    os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip tests marked ``slow``/``e2e``/``llm_eval``/``real_backends`` unless explicitly selected."""
    markexpr = config.getoption("markexpr", default="") or ""

    # Default: skip slow, e2e, llm_eval, real_backends
    for marker_name, reason in [
        ("slow", "slow test — run with `pytest -m slow`"),
        ("e2e", "e2e test — run with `pytest -m e2e`"),
        ("llm_eval", "llm_eval — run with `pytest -m llm_eval` (costs $)"),
        ("real_backends", "real_backends — run with `pytest -m real_backends` (needs Qdrant/Ollama)"),
    ]:
        if marker_name not in markexpr:
            skip_marker = pytest.mark.skip(reason=reason)
            for item in items:
                if marker_name in item.keywords:
                    item.add_marker(skip_marker)


# ── Fast-path fixtures ────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _stub_qdrant_and_embedder(request: pytest.FixtureRequest, monkeypatch) -> None:
    """Short-circuit the backends whose probes dominate test time.

    Tests marked ``real_backends`` opt out and get the real client.
    """
    if request.node.get_closest_marker("real_backends") is not None:
        return

    # ── ghost-daemon QdrantStore ──────────────────────────────────────────
    try:
        from ghost_daemon.storage import qdrant_store as _ghost_q

        def _ghost_ensure_false(self) -> bool:
            self._client = None
            return False

        monkeypatch.setattr(_ghost_q.QdrantStore, "_ensure_client", _ghost_ensure_false)
    except ImportError:
        pass

    # ── shadow-replica ReceivedStore ──────────────────────────────────────
    try:
        from shadow_replica.storage import received_store as _rep_s

        def _rep_ensure_false(self) -> bool:
            self._client = None
            return False

        monkeypatch.setattr(_rep_s.ReceivedStore, "_ensure_client", _rep_ensure_false)
    except ImportError:
        pass

    # ── shadow-replica Embedder (Ollama/OpenAI probe) ─────────────────────
    try:
        from shadow_replica.models import embedder as _rep_emb

        _orig_init = _rep_emb.Embedder.__init__

        def _fast_init(self, *args, **kwargs):
            _orig_init(self, *args, **kwargs)
            self._available = False

        monkeypatch.setattr(_rep_emb.Embedder, "__init__", _fast_init)
    except ImportError:
        pass

    # ── ghost-daemon Embedder (Ollama/OpenAI probe) ───────────────────────
    try:
        from ghost_daemon.models import embedder as _ghost_emb

        _orig_init = _ghost_emb.Embedder.__init__

        def _fast_init(self, *args, **kwargs):
            _orig_init(self, *args, **kwargs)
            self._available = False

        monkeypatch.setattr(_ghost_emb.Embedder, "__init__", _fast_init)
    except ImportError:
        pass


# ── Config/State Isolation Fixtures ─────────────────────────────────────────


@pytest.fixture
def tmp_vantage_home(tmp_path: Path, monkeypatch) -> Path:
    """Isolated ghost-daemon home directory with VANTAGE_HOME set."""
    home = tmp_path / "vantage"
    home.mkdir(parents=True)
    monkeypatch.setenv("VANTAGE_HOME", str(home))
    return home


@pytest.fixture
def tmp_replica_home(tmp_path: Path, monkeypatch) -> Path:
    """Isolated shadow-replica home directory with VANTAGE_REPLICA_HOME set."""
    home = tmp_path / "vantage-replica"
    home.mkdir(parents=True)
    monkeypatch.setenv("VANTAGE_REPLICA_HOME", str(home))
    return home


@pytest.fixture
def isolated_homes(tmp_vantage_home: Path, tmp_replica_home: Path) -> tuple[Path, Path]:
    """Both homes isolated, returns (ghost_home, replica_home)."""
    return tmp_vantage_home, tmp_replica_home


# ── Factory Fixtures ────────────────────────────────────────────────────────


@pytest.fixture
def make_ghost_config(tmp_vantage_home: Path):
    """Factory for ghost-daemon Config objects."""

    def _make(
        *,
        developer_id: str = "test-dev",
        display_name: str = "Test Dev",
        session_dirs: list[str] | None = None,
        llm_provider: str = "mock",
        llm_model: str = "mock",
        embeddings_provider: str = "mock",
        qdrant_enabled: bool = False,
        **kwargs,
    ) -> "Config":
        from ghost_daemon.config import (
            Config,
            EmbeddingsConfig,
            LLMConfig,
            QdrantConfig,
            UIConfig,
        )

        sessions = tmp_vantage_home / "sessions"
        sessions.mkdir(exist_ok=True)

        cfg = Config(
            developer_id=developer_id,
            display_name=display_name,
            session_dirs=[str(sessions)] + (session_dirs or []),
            log_level="WARNING",
            sqlite_path=tmp_vantage_home / "vantage.db",
            state_dir=tmp_vantage_home / "state",
            log_dir=tmp_vantage_home / "logs",
            llm=LLMConfig(provider=llm_provider, model=llm_model, api_key_env=""),
            embeddings=EmbeddingsConfig(provider=embeddings_provider, model="mock", endpoint=""),
            ui=UIConfig(bind_address="127.0.0.1", port=7474),
            qdrant=QdrantConfig(enabled=qdrant_enabled, url="http://127.0.0.1:1"),
            **kwargs,
        )
        cfg.state_dir.mkdir(parents=True, exist_ok=True)
        cfg.log_dir.mkdir(parents=True, exist_ok=True)
        return cfg

    return _make


@pytest.fixture
def make_replica_config(tmp_replica_home: Path):
    """Factory for shadow-replica ReplicaConfig objects."""

    def _make(
        *,
        manager_token: str | None = None,
        trusted_devs: list | None = None,
        qdrant_enabled: bool = False,
        llm_provider: str = "",
        **kwargs,
    ) -> "ReplicaConfig":
        from shadow_replica.config import (
            EmbeddingsConfig,
            LLMConfig,
            QdrantConfig,
            ReplicaConfig,
            TrustedDev,
        )

        if manager_token is None:
            manager_token = "vsm_test_" + secrets.token_hex(8)

        cfg = ReplicaConfig(
            replica_id="test-replica",
            bind_host="127.0.0.1",
            bind_port=7475,
            manager_token=manager_token,
            trusted_devs=trusted_devs or [],
            qdrant=QdrantConfig(enabled=qdrant_enabled, url="http://127.0.0.1:1"),
            embeddings=EmbeddingsConfig(provider="mock", model="mock", endpoint=""),
            llm=LLMConfig(provider=llm_provider, model="mock", api_key_env=""),
            **kwargs,
        )
        return cfg

    return _make


@pytest.fixture
def make_trusted_dev():
    """Factory for TrustedDev objects."""

    def _make(
        *,
        developer_id: str = "test-dev",
        name: str = "Test Dev",
        token_value: str | None = None,
        subscriber_id: str | None = None,
        github_login: str = "",
    ):
        from shadow_replica.config import TrustedDev

        return TrustedDev(
            developer_id=developer_id,
            name=name,
            token_value=token_value or f"vsub_test_{secrets.token_hex(16)}",
            subscriber_id=subscriber_id or f"sub_test_{secrets.token_hex(8)}",
            github_login=github_login,
        )

    return _make


# ── Store Fixtures ──────────────────────────────────────────────────────────


@pytest.fixture
async def sqlite_store(tmp_vantage_home: Path):
    """Real SQLiteStore on temp DB."""
    from ghost_daemon.storage.sqlite_store import SQLiteStore

    db_path = tmp_vantage_home / "test.db"
    store = SQLiteStore(db_path)
    yield store
    # Cleanup handled by tmp_path


@pytest.fixture
async def received_store(tmp_replica_home: Path):
    """ReceivedStore with in-memory fallback (Qdrant stubbed)."""
    from shadow_replica.storage.received_store import ReceivedStore

    store = ReceivedStore(
        qdrant_url="http://127.0.0.1:1",
        embedder=None,
        enabled=False,
    )
    yield store


# ── LLM Provider Fixtures ───────────────────────────────────────────────────


@pytest.fixture
def mock_llm():
    """Mock LLM provider that returns canned responses."""
    from ghost_daemon.models.registry import LLMProvider
    from vantage.schemas import WeeklyDigest, CommitReport, Standup, PRDraft, QuickNote

    class MockProvider(LLMProvider):
        model_id = "mock"
        _responses: dict[type, object] = {}

        def set_response(self, response_type: type, response: object):
            self._responses[response_type] = response

        async def generate(self, prompt: str, response_model: type, **kwargs):
            if response_model in self._responses:
                return self._responses[response_model]
            # Return minimal valid instance
            if response_model == WeeklyDigest:
                return WeeklyDigest(highlights=[], focus_areas=[], blockers=[], next_week=[])
            if response_model == CommitReport:
                return CommitReport(commits=[], branch="main", repo="test")
            if response_model == Standup:
                return Standup(yesterday=[], today=[], blockers=[])
            if response_model == PRDraft:
                return PRDraft(title="Test PR", body="", files=[], base_branch="main", head_branch="test")
            if response_model == QuickNote:
                return QuickNote(message="test", context="")
            raise ValueError(f"No mock for {response_model}")

        async def embed(self, texts: list[str]) -> list[list[float]]:
            return [[0.0] * 768 for _ in texts]

    return MockProvider()


# ── TestClient Fixtures ─────────────────────────────────────────────────────


@pytest.fixture
def ghost_test_client(make_ghost_config):
    """FastAPI TestClient for ghost-daemon local UI."""
    from fastapi.testclient import TestClient
    from ghost_daemon.daemon import GhostDaemon

    cfg = make_ghost_config()
    daemon = GhostDaemon(cfg)
    app = daemon.get_app()
    with TestClient(app) as client:
        yield client


@pytest.fixture
def replica_test_client(make_replica_config):
    """FastAPI TestClient for shadow-replica."""
    from fastapi.testclient import TestClient
    from shadow_replica.app import build_app

    cfg = make_replica_config()
    app = build_app(cfg)
    with TestClient(app) as client:
        yield client


# ── Auth Helpers ────────────────────────────────────────────────────────────


@pytest.fixture
def dev_headers():
    """Factory for developer (subscriber) auth headers."""

    def _make(dev_token: str, body: bytes, timestamp: int | None = None) -> dict:
        import hashlib
        import hmac as _hmac
        import time as _time

        ts = timestamp or int(_time.time())
        sig = "sha256=" + _hmac.new(dev_token.encode(), body, hashlib.sha256).hexdigest()
        return {
            "Authorization": f"Bearer {dev_token}",
            "X-Vantage-Signature": sig,
            "X-Vantage-Timestamp": str(ts),
            "Content-Type": "application/json",
        }

    return _make


@pytest.fixture
def mgr_headers():
    """Factory for manager auth headers."""

    def _make(mgr_token: str) -> dict:
        return {"Authorization": f"Bearer {mgr_token}"}

    return _make


# ── Session/Artifact Factories ──────────────────────────────────────────────


@pytest.fixture
def make_session_turns():
    """Factory for session turn lists."""

    def _make(
        *,
        count: int = 2,
        include_secret: bool = False,
        secret: str = "AKIAEXAMPLEDEMO9999",
    ) -> list[dict]:
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        turns = []
        for i in range(count):
            role = "user" if i % 2 == 0 else "assistant"
            content = f"Turn {i+1} content"
            if include_secret and i == 0:
                content = f"Here is my key: {secret}"
            turns.append({"role": role, "content": content, "timestamp": now})
        return turns

    return _make


@pytest.fixture
def make_approved_payload():
    """Factory for ApprovedPayload objects."""

    def _make(
        *,
        approval_id: str | None = None,
        artifact_type: str = "weekly_digest",
        channel: str = "weekly_digest",
        developer_id: str = "test-dev",
        payload: dict | None = None,
    ):
        from vantage.schemas import ApprovedPayload

        return ApprovedPayload(
            approval_id=approval_id or f"appr_{secrets.token_hex(8)}",
            draft_id=f"draft_{secrets.token_hex(8)}",
            artifact_type=artifact_type,
            channel=channel,
            developer_id=developer_id,
            approved_at=datetime.now(timezone.utc).isoformat(),
            payload=payload or {"summary": "test"},
        )

    return _make


# ── Async Utilities ─────────────────────────────────────────────────────────


@pytest.fixture
def event_loop():
    """Create an event loop for each test session."""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


# ── Keyring Stub ────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _stub_keyring(monkeypatch):
    """Stub OS keychain to avoid prompting/hanging in tests."""
    storage: dict[str, str] = {}

    def _get(service: str, username: str) -> str | None:
        return storage.get(username)

    def _set(service: str, username: str, password: str) -> None:
        storage[username] = password

    def _delete(service: str, username: str) -> None:
        storage.pop(username, None)

    try:
        import keyring

        monkeypatch.setattr(keyring, "get_password", _get)
        monkeypatch.setattr(keyring, "set_password", _set)
        monkeypatch.setattr(keyring, "delete_password", _delete)
    except ImportError:
        pass