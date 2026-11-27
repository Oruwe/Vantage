"""Tests for WSClient beacon consent logic."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from ghost_daemon.transport.ws_client import WSClient, apply_beacon_policy
from ghost_daemon.config import Config
from ghost_daemon.approval.policy import save_policy
from vantage.schemas import SubscriberIdentity, Channel, SharingPolicy, IntentBeacon


class _StubWS:
    """Fake websocket that captures sent messages."""
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, data: str) -> None:
        self.sent.append(json.loads(data))


# ── Unit test for apply_beacon_policy ────────────────────────────────────────

def test_apply_beacon_policy_strips_without_live_probe():
    """apply_beacon_policy clears activity fields when LIVE_PROBE not granted."""
    beacon = IntentBeacon(
        developer_id="dev1",
        repo="myrepo",
        branch="feature/x",
        files_touched=["a.py", "b.py"],
        intent_hint="doing work",
        turn_count=5,
    )
    policy = SharingPolicy(
        subscriber_id="sub_1",
        channels=[Channel.WEEKLY_DIGEST],
        redaction_level="standard",
    )

    result = apply_beacon_policy(beacon, policy)

    assert result.files_touched == []
    assert result.repo == ""
    assert result.branch == ""
    assert result.intent_hint == ""
    # Heartbeat fields preserved
    assert result.developer_id == "dev1"
    assert result.turn_count == 5
    assert result.beacon_id != ""


def test_apply_beacon_policy_preserves_with_live_probe():
    """apply_beacon_policy keeps all fields when LIVE_PROBE granted."""
    beacon = IntentBeacon(
        developer_id="dev1",
        repo="myrepo",
        branch="feature/x",
        files_touched=["a.py", "b.py"],
        intent_hint="doing work",
        turn_count=5,
    )
    policy = SharingPolicy(
        subscriber_id="sub_1",
        channels=[Channel.WEEKLY_DIGEST, Channel.LIVE_PROBE],
        redaction_level="standard",
    )

    result = apply_beacon_policy(beacon, policy)

    assert result.files_touched == ["a.py", "b.py"]
    assert result.repo == "myrepo"
    assert result.branch == "feature/x"
    assert result.intent_hint == "doing work"
    assert result.developer_id == "dev1"
    assert result.turn_count == 5


# ── Integration tests: real _beacon_loop with fake WebSocket ────────────────

def _make_client(subscriber_id: str, channels: list[Channel], vantage_dir: Path) -> WSClient:
    """Create a minimal WSClient instance for testing."""
    client = WSClient.__new__(WSClient)
    client._subscriber = SubscriberIdentity(
        subscriber_id=subscriber_id,
        name="test",
        receive_url="http://127.0.0.1:1",
        channels=channels,
        token_value="vsub_test",
    )
    client._developer_id = "dev1"
    client._machine_id = "m1"
    client._probe_agent = MagicMock()
    client._discovery_agent = None
    client._turn_collector = None
    client._cfg = MagicMock(spec=Config)
    client._cfg.vantage_dir = vantage_dir
    client._running = True
    client._on_connect = None
    client._on_disconnect = None
    client._tailer = MagicMock()
    return client


def _mock_turns() -> list:
    """Return mock turns that produce activity signals."""
    return [
        type("Turn", (), {
            "role": "user",
            "content_excerpt": "refactor the auth module",
            "tool_name": None,
            "timestamp": None,
        })(),
        type("Turn", (), {
            "role": "tool",
            "content_excerpt": '"file_path": "/repo/src/auth.py"',
            "tool_name": "Edit",
            "timestamp": None,
        })(),
    ]


async def _run_beacon_loop_once(client: WSClient) -> list[dict]:
    """Run one iteration of _beacon_loop and return captured messages."""
    turns = _mock_turns()
    async def _mock_quick_tail(limit=10):
        return turns
    client._quick_tail = _mock_quick_tail

    ws = _StubWS()
    sleep_count = 0
    original_sleep = asyncio.sleep

    async def mock_sleep(delay):
        nonlocal sleep_count
        sleep_count += 1
        if sleep_count == 1:
            return await original_sleep(0)
        raise KeyboardInterrupt

    with patch("asyncio.sleep", side_effect=mock_sleep):
        try:
            await client._beacon_loop(ws)
        except KeyboardInterrupt:
            pass
    return ws.sent


def test_wsclient_beacon_strips_activity_without_live_probe(tmp_path):
    """WSClient._beacon_loop sends content-free beacon when policy lacks LIVE_PROBE."""
    # Create a temp policy file WITHOUT LIVE_PROBE
    policies_dir = tmp_path / "policies"
    policies_dir.mkdir()
    no_probe_policy = SharingPolicy(
        subscriber_id="sub_no_probe",
        channels=[Channel.WEEKLY_DIGEST],
        redaction_level="standard",
    )
    save_policy(no_probe_policy, tmp_path)

    client = _make_client("sub_no_probe", [Channel.WEEKLY_DIGEST], tmp_path)
    sent = asyncio.run(_run_beacon_loop_once(client))

    assert len(sent) == 1, f"Expected 1 beacon, got {len(sent)}"
    beacon_data = sent[0]["data"]

    # Verify the beacon is content-free
    assert beacon_data["files_touched"] == [], "files_touched should be empty without LIVE_PROBE"
    assert beacon_data["repo"] == "", "repo should be empty without LIVE_PROBE"
    assert beacon_data["branch"] == "", "branch should be empty without LIVE_PROBE"
    assert beacon_data["intent_hint"] == "", "intent_hint should be empty without LIVE_PROBE"
    # Heartbeat fields preserved
    assert beacon_data["developer_id"] == "dev1"
    assert beacon_data["turn_count"] == 2


def test_wsclient_beacon_includes_activity_with_live_probe(tmp_path):
    """WSClient._beacon_loop sends full beacon when policy has LIVE_PROBE."""
    # Create a temp policy file WITH LIVE_PROBE
    policies_dir = tmp_path / "policies"
    policies_dir.mkdir()
    probe_policy = SharingPolicy(
        subscriber_id="sub_with_probe",
        channels=[Channel.WEEKLY_DIGEST, Channel.LIVE_PROBE],
        redaction_level="standard",
    )
    save_policy(probe_policy, tmp_path)

    client = _make_client("sub_with_probe", [Channel.WEEKLY_DIGEST, Channel.LIVE_PROBE], tmp_path)
    sent = asyncio.run(_run_beacon_loop_once(client))

    assert len(sent) == 1, f"Expected 1 beacon, got {len(sent)}"
    beacon_data = sent[0]["data"]

    # Verify the beacon has full activity data
    assert beacon_data["files_touched"] == ["auth.py"], "files_touched should have file"
    assert beacon_data["repo"] in ("src", "repo"), "repo should be inferred"
    assert beacon_data["developer_id"] == "dev1"
    assert beacon_data["turn_count"] == 2