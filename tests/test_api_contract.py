"""Contract tests: lock the public surface before refactors.

These tests exist so that splitting the giant modules (`ui_api.py`,
`__main__.py`, `local_app.py`) is provably behaviour-preserving. If a route
disappears, changes method, or a CLI command stops being registered, the
suite fails here with a readable diff instead of failing mysteriously three
modules away.

Two contracts are pinned:

1. **HTTP/WS route tables** for the shadow-replica and ghost-daemon apps.
2. **CLI command registry** for `vantage-ghost` (top-level + sub-typers),
   plus a smoke check that every command's `--help` exits 0.

When a route or command is added/removed *intentionally*, update the
corresponding frozenset below. That edit is the review checkpoint.
"""
from __future__ import annotations

from pathlib import Path

import pytest

# ── Route-table helpers ──────────────────────────────────────────────────────


def _walk_routes(container, prefix=""):
    """Yield ``(route, effective_path)`` at any depth.

    Newer FastAPI wraps ``include_router(...)`` entries in ``_IncludedRouter``
    objects. The include prefix lives on ``include_context.prefix``; the
    routes live under ``include_context.included_router``.
    """
    for route in getattr(container, "routes", []):
        if hasattr(route, "endpoint") and hasattr(route, "path"):
            yield route, prefix + route.path
        else:
            ctx = getattr(route, "include_context", None)
            if ctx is not None:
                yield from _walk_routes(
                    ctx.included_router, prefix + (ctx.prefix or "")
                )
            else:
                inner = getattr(route, "original_router", None)
                yield from _walk_routes(inner if inner is not None else route, prefix)


def _route_table(app) -> set[str]:
    """Return ``{"METHOD /path", ...}`` with HEAD/OPTIONS removed."""
    table: set[str] = set()
    for route, path in _walk_routes(app):
        methods = getattr(route, "methods", None)
        if methods:
            for method in methods:
                if method in ("HEAD", "OPTIONS"):
                    continue
                table.add(f"{method} {path}")
        else:
            table.add(f"WS {path}")
    return table


def _assert_same_surface(expected: set[str], actual: set[str]) -> None:
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    assert not missing and not extra, (
        "Public surface changed.\n"
        f"  Missing (was there, now gone): {missing}\n"
        f"  Extra   (new, not in contract): {extra}\n"
        "If this change is intentional, update the frozenset in "
        "tests/test_api_contract.py."
    )


# ── Expected surfaces ────────────────────────────────────────────────────────

REPLICA_ROUTES: frozenset[str] = frozenset({
    # Framework defaults
    "GET /openapi.json",
    "GET /docs",
    "GET /docs/oauth2-redirect",
    # Root / ops
    "GET /",
    "GET /health",
    "GET /metrics",
    # Receive + dashboard + timeline + probe (subscriber-authed)
    "POST /v1/receive",
    "GET /v1/dashboard",
    "GET /v1/devs",
    "GET /v1/timeline/{developer_id}",
    "POST /v1/probe/{developer_id}",
    "POST /v1/github/webhook",
    # Dev-facing helpers
    "GET /v1/collisions/for-me",
    "POST /v1/agent/query",
    "WS /v1/ws/{developer_id}",
    # Manager UI API (31 routes)
    "GET /ui/api/perf",
    "GET /ui/api/status",
    "GET /ui/api/developers",
    "GET /ui/api/activity",
    "GET /ui/api/timeline/{developer_id}",
    "POST /ui/api/probe/{developer_id}",
    "GET /ui/api/sparklines",
    "POST /ui/api/query",
    "GET /ui/api/search",
    "GET /ui/api/stats",
    "POST /ui/api/converse",
    "GET /ui/api/friction",
    "GET /ui/api/resolutions",
    "GET /ui/api/initiatives",
    "GET /ui/api/initiatives/{initiative_id}",
    "GET /ui/api/brief",
    "GET /ui/api/collisions",
    "POST /ui/api/chat",
    "POST /ui/api/chat/stream",
    "POST /ui/api/chat/approve",
    "GET /ui/api/chat/pending/{tool_use_id}",
    "GET /ui/api/chat/conversations",
    "GET /ui/api/chat/conversations/{conversation_id}",
    "DELETE /ui/api/chat/conversations/{conversation_id}",
    "POST /ui/api/pair/decode",
    "POST /ui/api/developers/add",
    "DELETE /ui/api/developers/{developer_id}",
    "GET /ui/api/repos",
    "POST /ui/api/repos/add",
    "GET /ui/api/threads",
    "DELETE /ui/api/repos/{owner}/{name}",
    # Wiretap
    "GET /ui/api/wiretap/recent",
    "GET /ui/api/wiretap/stream",
})

GHOST_ROUTES: frozenset[str] = frozenset({
    # Framework
    "GET /openapi.json",
    # Local approval UI pages
    "GET /",
    "GET /draft/{draft_id}",
    "GET /draft/{draft_id}/xray",
    "POST /draft/{draft_id}/approve",
    "POST /draft/{draft_id}/reject",
    "GET /audit",
    "GET /privacy",
    "GET /flow",
    "GET /subscribers",
    # JSON API used by the local UI
    "GET /api/pending-drafts",
    "GET /api/subscribers",
    "GET /api/history",
    "GET /api/flow",
    "GET /api/collisions",
    "GET /api/pairing-status",
    "GET /api/search",
    "GET /api/privacy/totals",
    "GET /api/privacy/edit-rate",
    "GET /api/privacy/edit-rate-trend",
    "GET /api/privacy/overrides",
    "POST /api/privacy/override",
    "POST /subscribers/{subscriber_id}/revoke",
    # Ops
    "GET /metrics",
})


# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def replica_app():
    from shadow_replica.app import build_app
    from shadow_replica.config import (
        EmbeddingsConfig,
        LLMConfig,
        QdrantConfig,
        ReplicaConfig,
        TrustedDev,
    )

    cfg = ReplicaConfig(
        replica_id="contract-test",
        manager_token="vsm_contract",
        trusted_devs=[
            TrustedDev(
                developer_id="alice",
                name="Alice",
                token_value="vsub_contract",
                subscriber_id="sub_alice",
            )
        ],
        notifications=[],
        qdrant=QdrantConfig(enabled=False, url="http://127.0.0.1:1"),
        embeddings=EmbeddingsConfig(
            provider="ollama", model="nomic", endpoint="http://127.0.0.1:1"
        ),
        llm=LLMConfig(provider=""),
    )
    return build_app(cfg)


@pytest.fixture(scope="module")
def ghost_app(tmp_path_factory):
    from ghost_daemon.approval.gate import ApprovalGate
    from ghost_daemon.audit.log import AuditLog
    from ghost_daemon.config import Config, LLMConfig
    from ghost_daemon.insights.edit_store import EditDiffStore
    from ghost_daemon.insights.scrubber_hits import ScrubberHitStore
    from ghost_daemon.storage.sqlite_store import SQLiteStore
    from ghost_daemon.subscribers.registry import SubscriberRegistry
    from ghost_daemon.ui.local_app import build_app

    root: Path = tmp_path_factory.mktemp("ghost-contract")
    cfg = Config(developer_id="alice", llm=LLMConfig(provider="groq"))
    store = SQLiteStore(root / "vantage.db")
    audit = AuditLog(root / "audit", retention_days=7)
    subs = SubscriberRegistry(root / "vantage.db")
    edits = EditDiffStore(root / "edits")
    hits = ScrubberHitStore(root / "vantage.db")
    gate = ApprovalGate(store, "alice", edits=edits)
    return build_app(store, gate, audit, subs, cfg, scrubber_hits=hits, edits=edits)


# ── Route-table contracts ────────────────────────────────────────────────────


def test_replica_route_table_is_stable(replica_app):
    _assert_same_surface(set(REPLICA_ROUTES), _route_table(replica_app))


def test_ghost_route_table_is_stable(ghost_app):
    _assert_same_surface(set(GHOST_ROUTES), _route_table(ghost_app))


def test_replica_has_no_duplicate_routes(replica_app):
    seen: set[tuple[str, str]] = set()
    for route, path in _walk_routes(replica_app):
        methods = getattr(route, "methods", None) or {"WS"}
        for method in methods:
            if method in ("HEAD", "OPTIONS"):
                continue
            key = (method, path)
            assert key not in seen, f"Duplicate route registration: {method} {path}"
            seen.add(key)


def test_ghost_has_no_duplicate_routes(ghost_app):
    seen: set[tuple[str, str]] = set()
    for route, path in _walk_routes(ghost_app):
        methods = getattr(route, "methods", None) or {"WS"}
        for method in methods:
            if method in ("HEAD", "OPTIONS"):
                continue
            key = (method, path)
            assert key not in seen, f"Duplicate route registration: {method} {path}"
            seen.add(key)


def test_replica_openapi_generates(replica_app):
    """OpenAPI must generate without error and cover the critical namespaces.

    Not every route appears in the schema (``/`` is ``include_in_schema=False``),
    so this pins the namespaces that matter for the manager/dev APIs rather than
    asserting route-by-route equality with the table test above.
    """
    schema = replica_app.openapi()
    assert "paths" in schema
    schema_paths = set(schema["paths"])
    for path in (
        "/health",
        "/metrics",
        "/v1/receive",
        "/v1/dashboard",
        "/v1/timeline/{developer_id}",
        "/v1/github/webhook",
        "/ui/api/status",
        "/ui/api/chat",
        "/ui/api/chat/stream",
        "/ui/api/developers",
        "/ui/api/repos",
    ):
        assert path in schema_paths, f"{path} missing from OpenAPI schema"


# ── CLI contract ─────────────────────────────────────────────────────────────

CLI_ROOT_COMMANDS: frozenset[str] = frozenset({
    "audit",
    "backup",
    "check",
    "commit-report",
    "demo",
    "digest",
    "init",
    "key",
    "key-check",
    "note",
    "pair",
    "policy",
    "pr-draft",
    "restore",
    "review",
    "run",
    "share",
    "standup",
    "stats",
    "status",
    "update-check",
})

CLI_GROUPS: dict[str, frozenset[str]] = {
    "subscribers": frozenset({
        "add", "list", "pair", "revoke", "rotate", "show-token", "token-history",
    }),
    "scrubber": frozenset({"export-overrides"}),
    "hook": frozenset({"install", "status", "uninstall"}),
    "service": frozenset({"install", "status", "uninstall"}),
    "github": frozenset({"ingest-reviews", "list-prs", "post-pr"}),
}


def _cli_command_names(typer_app) -> set[str]:
    names: set[str] = set()
    for cmd in typer_app.registered_commands:
        if cmd.name:
            names.add(cmd.name)
        elif cmd.callback is not None:
            names.add(cmd.callback.__name__.replace("_", "-"))
    return names


def _cli_group_map(typer_app) -> dict[str, set[str]]:
    groups: dict[str, set[str]] = {}
    for info in typer_app.registered_groups:
        if info.typer_instance is None:
            continue
        groups[info.name] = _cli_command_names(info.typer_instance)
    return groups


@pytest.fixture(scope="module")
def cli_app():
    from ghost_daemon.__main__ import app

    return app


def test_cli_root_commands_are_stable(cli_app):
    _assert_same_surface(set(CLI_ROOT_COMMANDS), _cli_command_names(cli_app))


def test_cli_groups_are_stable(cli_app):
    actual = _cli_group_map(cli_app)
    assert set(actual) == set(CLI_GROUPS), (
        f"CLI group set changed. expected={sorted(CLI_GROUPS)} actual={sorted(actual)}"
    )
    for name, expected in CLI_GROUPS.items():
        _assert_same_surface(set(expected), actual[name])


@pytest.mark.parametrize("command", sorted(CLI_ROOT_COMMANDS))
def test_cli_command_help_exits_zero(cli_app, command):
    from typer.testing import CliRunner

    result = CliRunner().invoke(cli_app, [command, "--help"])
    assert result.exit_code == 0, (
        f"`vantage-ghost {command} --help` exited {result.exit_code}\n"
        f"{result.output}"
    )


@pytest.mark.parametrize(
    ("group", "command"),
    sorted(
        (group, command)
        for group, commands in CLI_GROUPS.items()
        for command in commands
    ),
)
def test_cli_group_help_exits_zero(cli_app, group, command):
    from typer.testing import CliRunner

    result = CliRunner().invoke(cli_app, [group, command, "--help"])
    assert result.exit_code == 0, (
        f"`vantage-ghost {group} {command} --help` exited {result.exit_code}\n"
        f"{result.output}"
    )
