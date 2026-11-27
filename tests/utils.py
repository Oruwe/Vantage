"""Shared test utilities, factories, and helpers.

Import as: `from tests.utils import make_config, make_draft, ...`
"""
from __future__ import annotations

import hashlib
import hmac as _hmac
import json
import secrets
import time as _time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ── Type Stubs (avoid circular imports at module load) ──────────────────────
if False:  # TYPE_CHECKING
    from ghost_daemon.config import Config
    from shadow_replica.config import ReplicaConfig, TrustedDev
    from vantage.schemas import (
        ApprovedPayload,
        CommitReport,
        DraftPayload,
        PRDraft,
        QuickNote,
        Standup,
        WeeklyDigest,
    )


# ── Config Factories ────────────────────────────────────────────────────────


def make_ghost_config(
    *,
    tmp_path: Path,
    developer_id: str = "test-dev",
    display_name: str = "Test Dev",
    session_dirs: list[str] | None = None,
    llm_provider: str = "mock",
    llm_model: str = "mock",
    embeddings_provider: str = "mock",
    qdrant_enabled: bool = False,
    **kwargs,
) -> "Config":
    """Create a ghost-daemon Config with isolated temp directories."""
    from ghost_daemon.config import Config, EmbeddingsConfig, LLMConfig, QdrantConfig, UIConfig

    sessions = tmp_path / "sessions"
    sessions.mkdir(exist_ok=True)
    state_dir = tmp_path / "state"
    state_dir.mkdir(exist_ok=True)
    log_dir = tmp_path / "logs"
    log_dir.mkdir(exist_ok=True)

    return Config(
        developer_id=developer_id,
        display_name=display_name,
        session_dirs=[str(sessions)] + (session_dirs or []),
        log_level="WARNING",
        sqlite_path=tmp_path / "vantage.db",
        state_dir=state_dir,
        log_dir=log_dir,
        llm=LLMConfig(provider=llm_provider, model=llm_model, api_key_env=""),
        embeddings=EmbeddingsConfig(provider=embeddings_provider, model="mock", endpoint=""),
        ui=UIConfig(bind_address="127.0.0.1", port=7474),
        qdrant=QdrantConfig(enabled=qdrant_enabled, url="http://127.0.0.1:1"),
        **kwargs,
    )


def make_replica_config(
    *,
    tmp_path: Path,
    manager_token: str | None = None,
    trusted_devs: list | None = None,
    qdrant_enabled: bool = False,
    llm_provider: str = "",
    **kwargs,
) -> "ReplicaConfig":
    """Create a shadow-replica ReplicaConfig with isolated temp directories."""
    from shadow_replica.config import (
        EmbeddingsConfig,
        LLMConfig,
        QdrantConfig,
        ReplicaConfig,
    )

    if manager_token is None:
        manager_token = "vsm_test_" + secrets.token_hex(8)

    return ReplicaConfig(
        replica_id="test-replica",
        bind_host="127.0.0.1",
        bind_port=7475,
        manager_token=manager_token,
        trusted_devs=trusted_devs or [],
        qdrant=QdrantConfig(enabled=qdrant_enabled, url="http://127.0.0.1:1"),
        embeddings=EmbeddingsConfig(provider="mock", model="mock", endpoint=""),
        llm=LLMConfig(provider=llm_provider, model="mock", api_key_env=""),
        config_dir=tmp_path,
        **kwargs,
    )


def make_trusted_dev(
    *,
    developer_id: str = "test-dev",
    name: str = "Test Dev",
    token_value: str | None = None,
    subscriber_id: str | None = None,
    github_login: str = "",
) -> "TrustedDev":
    """Create a TrustedDev object."""
    from shadow_replica.config import TrustedDev

    return TrustedDev(
        developer_id=developer_id,
        name=name,
        token_value=token_value or f"vsub_test_{secrets.token_hex(16)}",
        subscriber_id=subscriber_id or f"sub_test_{secrets.token_hex(8)}",
        github_login=github_login,
    )


# ── Payload/Artifact Factories ──────────────────────────────────────────────


def make_weekly_digest(
    *,
    highlights: list[str] | None = None,
    focus_areas: list[str] | None = None,
    blockers: list[str] | None = None,
    next_week: list[str] | None = None,
) -> "WeeklyDigest":
    from vantage.schemas import WeeklyDigest

    return WeeklyDigest(
        highlights=highlights or [],
        focus_areas=focus_areas or [],
        blockers=blockers or [],
        next_week=next_week or [],
    )


def make_commit_report(
    *,
    commits: list[dict] | None = None,
    branch: str = "main",
    repo: str = "test/repo",
) -> "CommitReport":
    from vantage.schemas import CommitReport

    return CommitReport(commits=commits or [], branch=branch, repo=repo)


def make_standup(
    *,
    yesterday: list[str] | None = None,
    today: list[str] | None = None,
    blockers: list[str] | None = None,
) -> "Standup":
    from vantage.schemas import Standup

    return Standup(yesterday=yesterday or [], today=today or [], blockers=blockers or [])


def make_pr_draft(
    *,
    title: str = "Test PR",
    body: str = "",
    files: list[str] | None = None,
    base_branch: str = "main",
    head_branch: str = "feature/test",
) -> "PRDraft":
    from vantage.schemas import PRDraft

    return PRDraft(
        title=title,
        body=body,
        files=files or [],
        base_branch=base_branch,
        head_branch=head_branch,
    )


def make_quick_note(
    *,
    message: str = "Test note",
    context: str = "branch:main",
) -> "QuickNote":
    from vantage.schemas import QuickNote

    return QuickNote(message=message, context=context)


def make_approved_payload(
    *,
    approval_id: str | None = None,
    artifact_type: str = "weekly_digest",
    channel: str = "weekly_digest",
    developer_id: str = "test-dev",
    payload: dict | None = None,
    draft_id: str | None = None,
) -> "ApprovedPayload":
    from vantage.schemas import ApprovedPayload

    return ApprovedPayload(
        approval_id=approval_id or f"appr_{secrets.token_hex(8)}",
        draft_id=draft_id or f"draft_{secrets.token_hex(8)}",
        artifact_type=artifact_type,
        channel=channel,
        developer_id=developer_id,
        approved_at=datetime.now(timezone.utc).isoformat(),
        payload=payload or {"summary": "test"},
    )


def make_draft_payload(
    *,
    artifact_type: str = "weekly_digest",
    payload: dict | None = None,
    channel: str | None = None,
) -> "DraftPayload":
    from vantage.schemas import Channel, DraftPayload

    return DraftPayload(
        artifact_type=artifact_type,
        channel=channel or artifact_type,
        payload=payload or {"summary": "test"},
    )


# ── Session/Input Factories ─────────────────────────────────────────────────


def make_session_turns(
    *,
    count: int = 2,
    include_secret: bool = False,
    secret: str = "AKIAEXAMPLEDEMO9999",
) -> list[dict]:
    """Create a list of session turns (JSONL format)."""
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    turns = []
    for i in range(count):
        role = "user" if i % 2 == 0 else "assistant"
        content = f"Turn {i+1} content"
        if include_secret and i == 0:
            content = f"Here is my key: {secret}"
        turns.append({"role": role, "content": content, "timestamp": now})
    return turns


def write_session_jsonl(path: Path, turns: list[dict]) -> Path:
    """Write session turns to a JSONL file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for t in turns:
            f.write(json.dumps(t) + "\n")
    return path


# ── Auth Helpers ────────────────────────────────────────────────────────────


def make_dev_headers(dev_token: str, body: bytes, timestamp: int | None = None) -> dict[str, str]:
    """Create developer (subscriber) auth headers with HMAC signature."""
    ts = timestamp or int(_time.time())
    sig = "sha256=" + _hmac.new(dev_token.encode(), body, hashlib.sha256).hexdigest()
    return {
        "Authorization": f"Bearer {dev_token}",
        "X-Vantage-Signature": sig,
        "X-Vantage-Timestamp": str(ts),
        "Content-Type": "application/json",
    }


def make_mgr_headers(mgr_token: str) -> dict[str, str]:
    """Create manager auth headers."""
    return {"Authorization": f"Bearer {mgr_token}"}


def make_pairing_code(developer_id: str, subscriber_token: str, replica_url: str) -> str:
    """Generate a pairing code (same logic as CLI)."""
    import base64

    payload = f"{developer_id}|{subscriber_token}|{replica_url}"
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


# ── Assertion Helpers ───────────────────────────────────────────────────────


def assert_redacted(text: str, *secrets: str) -> None:
    """Assert that none of the given secrets appear in text."""
    for secret in secrets:
        assert secret not in text, f"Secret {secret[:8]}... leaked in: {text[:100]}"


def assert_valid_approval_id(approval_id: str) -> None:
    """Assert approval_id has expected format."""
    assert approval_id.startswith("appr_"), f"Invalid approval_id format: {approval_id}"
    assert len(approval_id) >= 13, f"Approval ID too short: {approval_id}"


def assert_valid_draft_id(draft_id: str) -> None:
    """Assert draft_id has expected format."""
    assert draft_id.startswith("draft_"), f"Invalid draft_id format: {draft_id}"
    assert len(draft_id) >= 13, f"Draft ID too short: {draft_id}"


def assert_valid_dev_token(token: str) -> None:
    """Assert developer token has expected format."""
    assert token.startswith("vsub_"), f"Invalid dev token format: {token}"


def assert_valid_mgr_token(token: str) -> None:
    """Assert manager token has expected format."""
    assert token.startswith("vsm_"), f"Invalid mgr token format: {token}"


# ── Async Test Helpers ──────────────────────────────────────────────────────


async def wait_for_condition(
    condition: callable,
    timeout: float = 5.0,
    interval: float = 0.05,
) -> Any:
    """Wait for an async condition to become true."""
    import asyncio

    start = _time.monotonic()
    while _time.monotonic() - start < timeout:
        result = await condition() if asyncio.iscoroutinefunction(condition) else condition()
        if result:
            return result
        await asyncio.sleep(interval)
    raise TimeoutError(f"Condition not met within {timeout}s")


async def drain_async_gen(gen) -> list:
    """Collect all items from an async generator."""
    items = []
    async for item in gen:
        items.append(item)
    return items


# ── Mock LLM Provider ───────────────────────────────────────────────────────


class MockLLMProvider:
    """Mock LLM provider for testing."""

    model_id = "mock"

    def __init__(self):
        self._responses: dict[type, Any] = {}
        self._call_log: list[dict] = []

    def set_response(self, response_type: type, response: Any) -> None:
        self._responses[response_type] = response

    async def generate(self, prompt: str, response_model: type, **kwargs) -> Any:
        self._call_log.append({"prompt": prompt, "response_model": response_model, "kwargs": kwargs})
        if response_model in self._responses:
            return self._responses[response_model]

        # Return minimal valid instances for common types
        if response_model.__name__ == "WeeklyDigest":
            return make_weekly_digest()
        if response_model.__name__ == "CommitReport":
            return make_commit_report()
        if response_model.__name__ == "Standup":
            return make_standup()
        if response_model.__name__ == "PRDraft":
            return make_pr_draft()
        if response_model.__name__ == "QuickNote":
            return make_quick_note()
        raise ValueError(f"No mock response for {response_model}")

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [[0.0] * 768 for _ in texts]

    @property
    def call_log(self) -> list[dict]:
        return self._call_log


# ── TestClient Builders ─────────────────────────────────────────────────────


def build_ghost_test_client(cfg: "Config"):
    """Build a TestClient for ghost-daemon local UI."""
    from fastapi.testclient import TestClient
    from ghost_daemon.daemon import GhostDaemon

    daemon = GhostDaemon(cfg)
    app = daemon.get_app()
    return TestClient(app)


def build_replica_test_client(cfg: "ReplicaConfig"):
    """Build a TestClient for shadow-replica."""
    from fastapi.testclient import TestClient
    from shadow_replica.app import build_app

    app = build_app(cfg)
    return TestClient(app)