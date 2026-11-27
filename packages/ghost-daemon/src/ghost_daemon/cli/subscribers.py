"""Subscriber management commands and subscriber-facing top-level commands."""
from __future__ import annotations

import asyncio
import sys
from typing import Annotated

import typer

from ghost_daemon.cli.pairing import _build_pairing_code

subscribers_app = typer.Typer(help="Manage subscribers — who receives your approved artifacts.")


@subscribers_app.command("pair")
def subscribers_pair(
    subscriber: Annotated[str, typer.Argument(help="Existing subscriber ID or name")],
):
    """Print a one-string pairing code for an existing subscriber (no new token issued)."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.subscribers.registry import SubscriberRegistry

    cfg = _cfg_mod.load()
    registry = SubscriberRegistry(cfg.sqlite_path)
    row = registry.get(subscriber) or registry.get_by_name(subscriber)
    if not row:
        typer.echo(f"Subscriber {subscriber!r} not found.", err=True)
        raise typer.Exit(1)
    identity = registry.to_identity(row)
    code = _build_pairing_code(cfg, identity)
    typer.echo(code)


@subscribers_app.command("add")
def subscribers_add(
    name: Annotated[str, typer.Argument(help="Display name for this subscriber, e.g. 'alice'")],
    receive_url: Annotated[str, typer.Option("--receive-url", "-u", help="Base URL of their shadow-replica")] = "",
    channels: Annotated[list[str], typer.Option("--channels", "-c", help="Channels to enable (default: weekly_digest)")] = ["weekly_digest"],
    allow_insecure_http: Annotated[bool, typer.Option("--allow-insecure-http", help="Allow a plain http:// URL to another machine (token and artifacts travel unencrypted)")] = False,
):
    """Add a subscriber. Prints the token they need to configure their shadow-replica."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.subscribers.registry import SubscriberRegistry, validate_receive_url
    from vantage.schemas import Channel

    if not receive_url:
        receive_url = typer.prompt("Subscriber's shadow-replica URL (e.g. https://server:7475)")
    try:
        validate_receive_url(receive_url, allow_insecure_http=allow_insecure_http)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1)

    cfg = _cfg_mod.load()
    registry = SubscriberRegistry(cfg.sqlite_path)

    parsed_channels = []
    for ch in channels:
        try:
            parsed_channels.append(Channel(ch))
        except ValueError:
            typer.echo(f"Unknown channel {ch!r}. Valid: weekly_digest, commit_report, standup, pr_draft", err=True)
            raise typer.Exit(1)

    identity = registry.add(name, receive_url, parsed_channels, allow_insecure_http=allow_insecure_http)

    typer.echo(f"\nSubscriber '{identity.name}' added.")
    typer.echo(f"  ID         : {identity.subscriber_id}")
    typer.echo(f"  Channels   : {', '.join(c.value for c in identity.channels)}")
    typer.echo(f"  Receive URL: {identity.receive_url}")

    code = _build_pairing_code(cfg, identity)
    typer.echo(f"\n── One-click pairing code ─────────────────────────────────────")
    typer.echo(f"Give {name} this single string. They paste it into their dashboard")
    typer.echo(f"under 'Add Developer':")
    typer.echo(f"")
    typer.echo(f"  {code}")
    typer.echo(f"")
    typer.echo(f"(Advanced: or run `shadow-replica import-dev {cfg.developer_id} --name \"{cfg.display_name or cfg.developer_id}\" --token {identity.token_value}`)")


@subscribers_app.command("list")
def subscribers_list():
    """List all subscribers."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.subscribers.registry import SubscriberRegistry
    import json

    cfg = _cfg_mod.load()
    registry = SubscriberRegistry(cfg.sqlite_path)
    rows = registry.list_all()

    if not rows:
        typer.echo("No subscribers configured. Use 'vantage-ghost subscribers add' to add one.")
        return

    typer.echo(f"{'NAME':<20} {'ID':<18} {'STATUS':<10} {'CHANNELS'}")
    typer.echo("-" * 70)
    for row in rows:
        channels = ", ".join(json.loads(row.channels_json))
        status = "revoked" if row.revoked_at else "active"
        typer.echo(f"{row.name:<20} {row.id:<18} {status:<10} {channels}")


@subscribers_app.command("show-token")
def subscribers_show_token(
    subscriber: Annotated[str, typer.Argument(help="Subscriber ID or name")],
):
    """Print the bearer token for a subscriber (needed for shadow-replica import-dev)."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.subscribers.registry import SubscriberRegistry

    cfg = _cfg_mod.load()
    registry = SubscriberRegistry(cfg.sqlite_path)
    row = registry.get(subscriber) or registry.get_by_name(subscriber)
    if not row:
        typer.echo(f"Subscriber {subscriber!r} not found.", err=True)
        raise typer.Exit(1)
    typer.echo(registry.to_identity(row).token_value)


@subscribers_app.command("revoke")
def subscribers_revoke(
    subscriber: Annotated[str, typer.Argument(help="Subscriber ID or name")],
):
    """Revoke a subscriber. Future pushes to them will be skipped immediately."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.subscribers.registry import SubscriberRegistry

    cfg = _cfg_mod.load()
    registry = SubscriberRegistry(cfg.sqlite_path)

    row = registry.get(subscriber) or registry.get_by_name(subscriber)
    if not row:
        typer.echo(f"Subscriber {subscriber!r} not found.", err=True)
        raise typer.Exit(1)

    registry.revoke(row.id)
    typer.echo(f"Subscriber '{row.name}' ({row.id}) revoked. Future pushes will be skipped.")


@subscribers_app.command("rotate")
def subscribers_rotate(
    subscriber: Annotated[str, typer.Argument(help="Subscriber ID or name")],
):
    """Rotate the bearer token for a subscriber. Old token is immediately invalidated."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.subscribers.registry import SubscriberRegistry

    cfg = _cfg_mod.load()
    registry = SubscriberRegistry(cfg.sqlite_path)

    row = registry.get(subscriber) or registry.get_by_name(subscriber)
    if not row:
        typer.echo(f"Subscriber {subscriber!r} not found.", err=True)
        raise typer.Exit(1)
    if row.revoked_at:
        typer.echo(f"Subscriber '{row.name}' is already revoked.", err=True)
        raise typer.Exit(1)

    new_token = registry.rotate(row.id)
    typer.echo(f"Token rotated for '{row.name}' ({row.id}).")
    typer.echo(f"\nNew token (give this to {row.name} — old token is now invalid):")
    typer.echo(f"  {new_token}")
    typer.echo(f"\nThey should update their shadow-replica with:")
    typer.echo(f"  shadow-replica import-dev {cfg.developer_id} --name \"{row.name}\" --token {new_token}")


@subscribers_app.command("token-history")
def subscribers_token_history(
    subscriber: Annotated[str, typer.Argument(help="Subscriber ID or name")],
):
    """Show the full token issuance and revocation history for a subscriber."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.subscribers.registry import SubscriberRegistry

    cfg = _cfg_mod.load()
    registry = SubscriberRegistry(cfg.sqlite_path)

    row = registry.get(subscriber) or registry.get_by_name(subscriber)
    if not row:
        typer.echo(f"Subscriber {subscriber!r} not found.", err=True)
        raise typer.Exit(1)

    history = registry.token_history(row.id)
    if not history:
        typer.echo(f"No token history for '{row.name}'.")
        return

    typer.echo(f"Token history for '{row.name}' ({row.id}) — {len(history)} entr{'y' if len(history)==1 else 'ies'}:")
    typer.echo(f"{'#':<4} {'ISSUED':<26} {'REVOKED':<26} {'REASON'}")
    typer.echo("-" * 80)
    for i, h in enumerate(history, 1):
        revoked = h.revoked_at or "—"
        typer.echo(f"{i:<4} {h.issued_at:<26} {revoked:<26} {h.revocation_reason}")


def share(
    draft_id: Annotated[str, typer.Argument(help="Draft ID to approve and share")],
    to: Annotated[str, typer.Option("--to", help="Subscriber ID or name")] = "",
):
    """Approve a draft and push it to a specific subscriber (or all active subscribers)."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.daemon import GhostDaemon
    from ghost_daemon.subscribers.registry import SubscriberRegistry
    from ghost_daemon.transport.push import push_body
    from vantage.schemas import ApprovalSource

    cfg = _cfg_mod.load()
    daemon = GhostDaemon(cfg)
    registry = SubscriberRegistry(cfg.sqlite_path)

    row = daemon.store.get_draft(draft_id)
    if not row:
        typer.echo(f"Draft {draft_id!r} not found.", err=True)
        raise typer.Exit(1)

    if row.status == "rejected":
        typer.echo(f"Draft {draft_id!r} was rejected — cannot share.", err=True)
        raise typer.Exit(1)

    if row.status == "approved":
        approved = daemon.gate.get_approved(draft_id)
    else:
        approved = daemon.gate.approve(draft_id, source=ApprovalSource.MANUAL)

    targets = []
    if to:
        sub_row = registry.get(to) or registry.get_by_name(to)
        if not sub_row:
            typer.echo(f"Subscriber {to!r} not found.", err=True)
            raise typer.Exit(1)
        if sub_row.revoked_at:
            typer.echo(f"Subscriber {to!r} is revoked.", err=True)
            raise typer.Exit(1)
        targets = [sub_row]
    else:
        targets = registry.subscribers_for_channel(approved.artifact_type)
        if not targets:
            typer.echo("No active subscribers for this artifact type. Approve saved locally.")
            return

    body = approved.model_dump_json().encode("utf-8")

    async def _do_push():
        results = []
        any_ok = False
        for sub_row in targets:
            identity = registry.to_identity(sub_row)
            ok = await push_body(body, identity, cfg.developer_id)
            results.append((identity.name, ok))
            if ok:
                any_ok = True
            else:
                daemon.outbox.enqueue(
                    approval_id=approved.approval_id,
                    subscriber_id=identity.subscriber_id,
                    body=body,
                    last_error="initial share push failed",
                )
        if any_ok:
            await daemon.index_approved(approved)
        return results

    results = asyncio.run(_do_push())
    for name, ok in results:
        status = "OK" if ok else "FAILED (queued for retry)"
        typer.echo(f"  → {name}: {status}")


def policy_edit(
    subscriber: Annotated[str, typer.Argument(help="Subscriber ID or name")],
):
    """Open the sharing policy for a subscriber in your default editor."""
    import os
    import subprocess
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.subscribers.registry import SubscriberRegistry
    from ghost_daemon.approval.policy import load_policy, save_policy

    cfg = _cfg_mod.load()
    registry = SubscriberRegistry(cfg.sqlite_path)

    row = registry.get(subscriber) or registry.get_by_name(subscriber)
    if not row:
        typer.echo(f"Subscriber {subscriber!r} not found.", err=True)
        raise typer.Exit(1)

    policy = load_policy(row.id, cfg.vantage_dir)
    policy_path = save_policy(policy, cfg.vantage_dir)

    editor = os.environ.get("EDITOR", "notepad" if sys.platform == "win32" else "nano")
    typer.echo(f"Opening policy for '{row.name}' in {editor}...")
    subprocess.call([editor, str(policy_path)])
