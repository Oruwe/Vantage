"""Channel <-> artifact-type vocabulary contract.

The `Channel` enum doubles as the artifact-type vocabulary (push routing selects
subscribers by `approved.artifact_type`). It was missing `bug_resolution` and
`github_event`, so any subscriber/policy that used them crashed on the
`Channel(value)` conversion. These tests pin the full vocabulary and the
tolerant-parse behaviour.
"""
from __future__ import annotations

import json
from pathlib import Path

from sqlmodel import Session

from vantage.schemas import Channel, parse_channel

# Every artifact type emitted anywhere in the codebase.
ARTIFACT_TYPES = [
    "weekly_digest",
    "commit_report",
    "standup",
    "pr_draft",
    "quick_note",
    "bug_resolution",
    "github_event",
]


def test_every_artifact_type_is_a_channel():
    for value in ARTIFACT_TYPES:
        assert Channel(value).value == value


def test_parse_channel_known():
    assert parse_channel("bug_resolution") == Channel.BUG_RESOLUTION
    assert parse_channel("github_event") == Channel.GITHUB_EVENT
    assert parse_channel("weekly_digest") == Channel.WEEKLY_DIGEST


def test_parse_channel_unknown_returns_none():
    assert parse_channel("mystery_channel") is None
    assert parse_channel("") is None


def test_policy_skips_unknown_channel(tmp_path: Path):
    from ghost_daemon.approval.policy import load_policy

    policies = tmp_path / "policies"
    policies.mkdir()
    (policies / "sub_x.toml").write_text(
        'channels = ["bug_resolution", "mystery_channel", "weekly_digest"]\n',
        encoding="utf-8",
    )

    policy = load_policy("sub_x", tmp_path)

    assert Channel.BUG_RESOLUTION in policy.channels
    assert Channel.WEEKLY_DIGEST in policy.channels
    assert all(c.value != "mystery_channel" for c in policy.channels)


def test_registry_to_identity_skips_unknown_channel(tmp_path: Path):
    from ghost_daemon.subscribers.registry import SubscriberRegistry, SubscriberRow

    registry = SubscriberRegistry(tmp_path / "vantage.db")
    identity = registry.add(
        name="alice",
        receive_url="https://replica.example/v1/receive",
        channels=[Channel.WEEKLY_DIGEST],
    )

    # Simulate a legacy row carrying a channel this version doesn't know.
    with Session(registry._engine) as session:
        row = session.get(SubscriberRow, identity.subscriber_id)
        assert row is not None
        row.channels_json = json.dumps(
            ["weekly_digest", "mystery_channel", "bug_resolution"]
        )
        session.add(row)
        session.commit()

    rows = registry.list_active()
    row = next(r for r in rows if r.id == identity.subscriber_id)
    converted = registry.to_identity(row)

    assert Channel.WEEKLY_DIGEST in converted.channels
    assert Channel.BUG_RESOLUTION in converted.channels
    assert len(converted.channels) == 2
