from __future__ import annotations

import logging
import tomllib
from pathlib import Path

from vantage.schemas import Channel, RedactionLevel, SharingPolicy, parse_channel

logger = logging.getLogger(__name__)


def _policies_dir(vantage_dir: Path) -> Path:
    return vantage_dir / "policies"


def load_policy(subscriber_id: str, vantage_dir: Path) -> SharingPolicy:
    """Load subscriber policy from TOML. Returns a permissive default if no file exists."""
    policy_path = _policies_dir(vantage_dir) / f"{subscriber_id}.toml"
    if not policy_path.exists():
        return SharingPolicy(
            subscriber_id=subscriber_id,
            channels=[Channel.WEEKLY_DIGEST],
            redaction_level=RedactionLevel.STANDARD,
            auto_approve=False,
        )
    with open(policy_path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]  # strip UTF-8 BOM written by PowerShell Out-File
    data = tomllib.loads(raw.decode("utf-8"))
    channels: list[Channel] = []
    for value in data.get("channels", ["weekly_digest"]):
        parsed = parse_channel(value)
        if parsed is None:
            logger.warning(
                "Policy %s has unknown channel %r — ignoring it",
                subscriber_id,
                value,
            )
            continue
        channels.append(parsed)
    return SharingPolicy(
        subscriber_id=subscriber_id,
        channels=channels,
        redaction_level=RedactionLevel(data.get("redaction_level", "standard")),
        auto_approve=data.get("auto_approve", False),
        probe_hours_start=data.get("probe_hours_start"),
        probe_hours_end=data.get("probe_hours_end"),
        probe_repos_allow=data.get("probe_repos_allow", []),
        probe_repos_deny=data.get("probe_repos_deny", []),
    )


def save_policy(policy: SharingPolicy, vantage_dir: Path) -> Path:
    """Save subscriber policy to TOML."""
    policies_dir = _policies_dir(vantage_dir)
    policies_dir.mkdir(parents=True, exist_ok=True)
    policy_path = policies_dir / f"{policy.subscriber_id}.toml"
    channels_toml = "[" + ", ".join(f'"{c.value}"' for c in policy.channels) + "]"
    lines = [
        f'subscriber_id = "{policy.subscriber_id}"\n',
        f"channels = {channels_toml}\n",
        f'redaction_level = "{policy.redaction_level.value}"\n',
        f"auto_approve = {str(policy.auto_approve).lower()}\n",
    ]
    if policy.probe_hours_start is not None:
        lines.append(f"probe_hours_start = {policy.probe_hours_start}\n")
    if policy.probe_hours_end is not None:
        lines.append(f"probe_hours_end = {policy.probe_hours_end}\n")
    if policy.probe_repos_allow:
        repos_allow = "[" + ", ".join(f'"{r}"' for r in policy.probe_repos_allow) + "]"
        lines.append(f"probe_repos_allow = {repos_allow}\n")
    if policy.probe_repos_deny:
        repos_deny = "[" + ", ".join(f'"{r}"' for r in policy.probe_repos_deny) + "]"
        lines.append(f"probe_repos_deny = {repos_deny}\n")
    policy_path.write_text("".join(lines), encoding="utf-8")
    return policy_path
