from __future__ import annotations

import asyncio
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

import typer

app = typer.Typer(name="vantage-ghost", help="Vantage — developer-first engineering journal.")

from ghost_daemon.cli.github import github_app
from ghost_daemon.cli.hooks import hook_app
from ghost_daemon.cli.pairing import pair_command
# Compatibility re-exports: these helpers used to live in this module and are
# imported from here by tests and by external tooling.
from ghost_daemon.cli.pairing import _build_pairing_code as _build_pairing_code
from ghost_daemon.cli.pairing import _infer_github_login as _infer_github_login
from ghost_daemon.cli.scrubber import scrubber_app
from ghost_daemon.cli.service import service_app
from ghost_daemon.cli.subscribers import policy_edit, share, subscribers_app

app.command("pair")(pair_command)
app.command("share")(share)
app.command("policy")(policy_edit)
app.add_typer(subscribers_app, name="subscribers")
app.add_typer(scrubber_app, name="scrubber")
app.add_typer(hook_app, name="hook")
app.add_typer(service_app, name="service")
app.add_typer(github_app, name="github")

# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────

def _load() -> "tuple[object, object]":
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.daemon import GhostDaemon
    cfg = _cfg_mod.load()
    daemon = GhostDaemon(cfg)
    return cfg, daemon


def _parse_since(since: str) -> datetime:
    since = since.strip().lower()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    mapping = {
        "today": now.replace(hour=0, minute=0, second=0, microsecond=0),
        "yesterday": (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0),
        "monday": now - timedelta(days=now.weekday()),
        "week": now - timedelta(weeks=1),
        "month": now - timedelta(days=30),
    }
    if since in mapping:
        return mapping[since]
    try:
        return datetime.fromisoformat(since)
    except ValueError:
        typer.echo(f"Cannot parse --since value: {since!r}. Try: today, monday, week, or an ISO date.", err=True)
        raise typer.Exit(1)


# ──────────────────────────────────────────────────────────────────────────────
# Commands
# ──────────────────────────────────────────────────────────────────────────────

@app.command("note")
def note(
    message: Annotated[str, typer.Argument(help="Short message to send to your subscribers right now")],
    context: Annotated[str, typer.Option("--context", "-c", help="Optional context (branch, repo, etc.)")] = "",
    no_push: Annotated[bool, typer.Option("--no-push", help="Submit to review queue instead of pushing immediately")] = False,
):
    """Send a quick note to your subscribers without LLM processing.

    Examples:
      vantage-ghost note "blocked on auth API, need access to staging"
      vantage-ghost note "shipped dark mode" --context "pr/42"
    """
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.daemon import GhostDaemon
    from ghost_daemon.transport.push import push_body
    from vantage.schemas import ApprovalSource, DraftPayload, QuickNote

    cfg = _cfg_mod.load()
    daemon = GhostDaemon(cfg)

    # Auto-detect context from git if not provided
    if not context:
        try:
            import subprocess, os
            result = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                capture_output=True, text=True, cwd=os.getcwd(), timeout=3,
            )
            if result.returncode == 0:
                branch = result.stdout.strip()
                if branch and branch != "HEAD":
                    context = f"branch:{branch}"
        except Exception:
            pass

    payload = QuickNote(message=message.strip(), context=context)
    draft = DraftPayload(
        artifact_type="quick_note",
        payload=payload,
        developer_id=cfg.developer_id,
    )
    draft_id = daemon.gate.submit(draft)

    if no_push:
        url = f"http://{cfg.ui.bind_address}:{cfg.ui.port}/draft/{draft_id}"
        typer.echo(f"Note submitted for review: {url}")
        return

    # Auto-approve and push immediately
    approved = daemon.gate.approve(draft_id, source=ApprovalSource.POLICY)
    registry = daemon.subscriber_registry
    targets = registry.subscribers_for_channel("quick_note")

    if not targets:
        typer.echo("Note approved but no subscribers are configured for the 'quick_note' channel.")
        typer.echo("Add --channels quick_note when running 'vantage-ghost subscribers add'.")
        return

    body = approved.model_dump_json().encode("utf-8")

    async def _do_push():
        sent = 0
        for row in targets:
            identity = registry.to_identity(row)
            ok = await push_body(body, identity, cfg.developer_id)
            if ok:
                typer.echo(f"  → {identity.name}: sent")
                sent += 1
            else:
                typer.echo(f"  → {identity.name}: failed (queued for retry)", err=True)
                daemon.outbox.enqueue(
                    approval_id=approved.approval_id,
                    subscriber_id=identity.subscriber_id,
                    body=body,
                    last_error="initial note push failed",
                )
        if sent:
            await daemon.index_approved(approved)

    asyncio.run(_do_push())


@app.command("status")
def status():
    """Show daemon health: pending drafts, subscribers, session dirs, last activity."""
    import socket
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.storage.outbox import PushOutbox
    from ghost_daemon.storage.sqlite_store import SQLiteStore
    from ghost_daemon.subscribers.registry import SubscriberRegistry

    cfg = _cfg_mod.load()

    # ── Daemon status ──────────────────────────────────────────────────────────
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.3)
    running = sock.connect_ex((cfg.ui.bind_address, cfg.ui.port)) == 0
    sock.close()

    dev_label = cfg.display_name or cfg.developer_id
    typer.echo(f"Vantage - {dev_label}")
    typer.echo("-" * 50)
    typer.echo(f"{'Daemon':<16} {'running' if running else 'not running'}"
               + (f"  http://{cfg.ui.bind_address}:{cfg.ui.port}" if running else ""))
    typer.echo(f"{'Provider':<16} {cfg.llm.provider} / {cfg.llm.model}")
    typer.echo(f"{'GitHub':<16} {cfg.github.repo or '(not configured)'}")
    typer.echo()

    # ── Drafts ─────────────────────────────────────────────────────────────────
    store = SQLiteStore(cfg.sqlite_path)
    pending = store.list_pending()
    recent = store.list_recent(limit=50)
    approved = [r for r in recent if r.status == "approved"]
    rejected = [r for r in recent if r.status == "rejected"]

    typer.echo("Drafts")

    if pending:
        from collections import Counter
        counts = Counter(r.artifact_type for r in pending)
        detail = ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in counts.items())
        typer.echo(f"  {'pending':<14} {len(pending)}   ({detail})")
    else:
        typer.echo(f"  {'pending':<14} 0")

    if approved:
        last = approved[0]
        age = _age_label(last.reviewed_at)
        typer.echo(f"  {'approved':<14} {len(approved)}   (last: {last.artifact_type.replace('_', ' ')}, {age})")
    else:
        typer.echo(f"  {'approved':<14} 0")

    typer.echo(f"  {'rejected':<14} {len(rejected)}")
    typer.echo()

    # ── Outbox (failed pushes awaiting retry) ─────────────────────────────────
    outbox = PushOutbox(cfg.sqlite_path)
    queued = outbox.list_all()
    typer.echo("Outbox")
    if not queued:
        typer.echo(f"  {'queued':<14} 0")
    else:
        from collections import Counter
        by_sub = Counter(r.subscriber_id for r in queued)
        detail = ", ".join(f"{v} → {k}" for k, v in by_sub.items())
        typer.echo(f"  {'queued':<14} {len(queued)}   ({detail})")
    typer.echo()

    # ── Subscribers ────────────────────────────────────────────────────────────
    registry = SubscriberRegistry(cfg.sqlite_path)
    rows = registry.list_all()
    typer.echo("Subscribers")
    if not rows:
        typer.echo("  (none — use 'vantage-ghost subscribers add' to add one)")
    else:
        typer.echo(f"  {'NAME':<22} {'ID':<14} STATUS")
        for row in rows:
            st = "revoked" if row.revoked_at else "active"
            typer.echo(f"  {row.name:<22} {row.id:<14} {st}")
    typer.echo()

    # ── Sessions ───────────────────────────────────────────────────────────────
    typer.echo("Session directories")
    dirs = cfg.resolved_session_dirs
    if not dirs:
        typer.echo("  (none found — check session_dirs in config.toml)")
    else:
        for d in dirs:
            if d.exists():
                count = sum(1 for _ in d.rglob("*.jsonl"))
                typer.echo(f"  {d}  ({count} session files)")
            else:
                typer.echo(f"  {d}  (not found)")


@app.command("stats")
def stats_cmd(
    weeks: Annotated[int, typer.Option("--weeks", "-w", min=1, max=52,
                                        help="Rolling weeks to include (default 4)")] = 4,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON instead of markdown")] = False,
):
    """Show rolling weekly stats: drafts, approval/rejection, edit-rate, scrubber hits.

    Prints only counts and rates — never artifact content. All data is read
    from the local SQLite store.
    """
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.insights.stats import compute_report, render_markdown, render_json

    cfg = _cfg_mod.load()
    report = compute_report(sqlite_path=cfg.sqlite_path, weeks=weeks)
    typer.echo(render_json(report) if as_json else render_markdown(report))


def _age_label(iso_ts: str | None) -> str:
    if not iso_ts:
        return "unknown"
    try:
        dt = datetime.fromisoformat(iso_ts)
        secs = int((datetime.now(timezone.utc).replace(tzinfo=None) - dt).total_seconds())
        if secs < 0:
            secs = 0
        if secs < 60:
            return f"{secs}s ago"
        if secs < 3600:
            return f"{secs // 60}m ago"
        if secs < 86400:
            return f"{secs // 3600}h ago"
        return f"{secs // 86400}d ago"
    except Exception:
        return iso_ts[:10]


@app.command()
def run():
    """Start the background daemon and local UI server."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.logging_setup import setup_logging
    from ghost_daemon.daemon import GhostDaemon

    cfg = _cfg_mod.load()
    setup_logging(cfg.log_dir, cfg.log_level, daemon_mode=False)
    daemon = GhostDaemon(cfg)

    typer.echo(f"Starting Vantage daemon  →  http://{cfg.ui.bind_address}:{cfg.ui.port}")
    asyncio.run(daemon.run_forever())


@app.command("demo")
def demo(
    home: Annotated[str, typer.Option("--home", help="Where to put demo state. Default: a fresh tempdir.")] = "",
    ghost_port: Annotated[int, typer.Option("--ghost-port")] = 7474,
    replica_port: Annotated[int, typer.Option("--replica-port")] = 7475,
    keep: Annotated[bool, typer.Option("--keep/--fresh", help="Reuse existing demo state instead of wiping it.")] = False,
):
    """Offline demo: seed configs + sessions, pair ghost <-> replica, run both.

    No internet, no Qdrant, no Ollama, no API keys. The seeded session
    contains a planted fake AWS key so the X-Ray view has something to show.
    """
    from ghost_daemon.demo_mode import run_demo
    run_demo(home=home, ghost_port=ghost_port, replica_port=replica_port, clean=not keep)


@app.command()
def digest(
    since: Annotated[str, typer.Option(help="Period start: today, monday, week, month, or ISO date")] = "monday",
    until: Annotated[str, typer.Option(help="Period end (default: now)")] = "now",
    repo: Annotated[str, typer.Option(help="Restrict to a specific repo path")] = "",
    open_ui: Annotated[bool, typer.Option("--open/--no-open", help="Open browser after generating")] = True,
):
    """Generate a weekly digest draft from your coding sessions."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.logging_setup import setup_logging
    from ghost_daemon.daemon import GhostDaemon
    from ghost_daemon.agents.digest_agent import DigestAgent

    cfg = _cfg_mod.load()
    setup_logging(cfg.log_dir, cfg.log_level)
    daemon = GhostDaemon(cfg)

    period_start = _parse_since(since)
    period_end = datetime.now(timezone.utc).replace(tzinfo=None) if until == "now" else datetime.fromisoformat(until)

    typer.echo(f"Generating digest for {period_start.date()} → {period_end.date()} …")

    agent = DigestAgent(cfg, daemon.llm, daemon.project_map, daemon.collect_recent_turns, qdrant=daemon.qdrant, edits=daemon.edits)

    async def _run():
        draft = await agent.run(period_start, period_end, repo_filter=repo or None)
        draft_id = daemon.gate.submit(draft)
        return draft_id

    draft_id = asyncio.run(_run())
    url = f"http://{cfg.ui.bind_address}:{cfg.ui.port}/draft/{draft_id}"
    typer.echo(f"Draft ready: {url}")

    if open_ui:
        _open_or_start_ui(url, cfg, daemon)


@app.command()
def review(
    open_ui: Annotated[bool, typer.Option("--open/--no-open")] = True,
):
    """Open the local review UI to approve or reject pending drafts."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.daemon import GhostDaemon

    cfg = _cfg_mod.load()
    url = f"http://{cfg.ui.bind_address}:{cfg.ui.port}/"
    typer.echo(f"Review UI: {url}")
    if open_ui:
        daemon = GhostDaemon(cfg)
        _open_or_start_ui(url, cfg, daemon)


@app.command()
def audit(
    days: Annotated[int, typer.Option(help="Number of days to show")] = 7,
):
    """Open the local audit dashboard to inspect what was redacted and sent."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.daemon import GhostDaemon

    cfg = _cfg_mod.load()
    url = f"http://{cfg.ui.bind_address}:{cfg.ui.port}/audit?days={days}"
    typer.echo(f"Audit dashboard: {url}")
    daemon = GhostDaemon(cfg)
    _open_or_start_ui(url, cfg, daemon)


@app.command("key-check")
def key_check(
    env_var: Annotated[str, typer.Argument()] = "XAI_API_KEY",
):
    """Show where a key is being read from and its first 8 characters."""
    import os
    env_val = os.environ.get(env_var)
    if env_val:
        typer.echo(f"Source : environment variable")
        typer.echo(f"Prefix : {env_val[:8]}...")
        typer.echo(f"Length : {len(env_val)}")
        return
    try:
        import keyring
        kc_val = keyring.get_password("vantage", env_var)
    except Exception:
        kc_val = None
    if kc_val:
        typer.echo(f"Source : OS keychain")
        typer.echo(f"Prefix : {kc_val[:8]}...")
        typer.echo(f"Length : {len(kc_val)}")
    else:
        typer.echo(f"NOT FOUND — {env_var!r} is not set in env or keychain.", err=True)


@app.command("key")
def key_set(
    env_var: Annotated[str, typer.Argument(help="Env var name, e.g. XAI_API_KEY")] = "XAI_API_KEY",
    value: Annotated[str, typer.Option("--value", "-v", help="Key value (omit to be prompted)")] = "",
    delete: Annotated[bool, typer.Option("--delete", help="Remove the stored key")] = False,
):
    """Store (or remove) an API key in the OS keychain.

    Pass the key directly:   vantage-ghost key XAI_API_KEY --value xai-...
    Or be prompted for it:   vantage-ghost key XAI_API_KEY
    """
    from ghost_daemon.models.providers._keychain import store_api_key, delete_api_key

    if delete:
        delete_api_key(env_var)
        typer.echo(f"Removed {env_var!r} from keychain.")
        return

    if not value:
        value = typer.prompt(f"Enter value for {env_var}", hide_input=False)

    store_api_key(env_var, value.strip())
    typer.echo(f"Stored {env_var!r} in OS keychain (service='vantage').")
    typer.echo("You no longer need to set an environment variable.")


@app.command("check")
def check():
    """Verify the configured LLM provider responds correctly (quick API key test)."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.models.providers._keychain import resolve_api_key
    from ghost_daemon.models.registry import build_from_config

    cfg = _cfg_mod.load()
    typer.echo(f"Provider : {cfg.llm.provider}")
    typer.echo(f"Model    : {cfg.llm.model}")
    typer.echo(f"Key env  : {cfg.llm.api_key_env}")

    try:
        llm = build_from_config(cfg)
    except EnvironmentError as exc:
        typer.echo(f"\nKey not found:\n{exc}", err=True)
        raise typer.Exit(1)

    # For OpenAI-compat providers, list available models first
    if cfg.llm.provider in ("groq", "grok", "openrouter", "openai_compat"):
        from openai import AsyncOpenAI
        from ghost_daemon.models.providers._keychain import resolve_api_key
        from ghost_daemon.models.providers.openai_compat import _ENDPOINTS

        endpoint = cfg.llm.endpoint or _ENDPOINTS.get(cfg.llm.provider, ("", ""))[0]

        async def _list_models():
            api_key = resolve_api_key(cfg.llm.api_key_env)
            client = AsyncOpenAI(api_key=api_key, base_url=endpoint)
            models = await client.models.list()
            return sorted(m.id for m in models.data)

        try:
            model_ids = asyncio.run(_list_models())
            typer.echo(f"\nAvailable models ({len(model_ids)}):")
            for mid in model_ids:
                marker = " ◄ configured" if mid == cfg.llm.model else ""
                typer.echo(f"  {mid}{marker}")
            if cfg.llm.model not in model_ids:
                typer.echo(f"\n  ✗ '{cfg.llm.model}' not in list — update config.toml", err=True)
                raise typer.Exit(1)
        except typer.Exit:
            raise
        except Exception as exc:
            typer.echo(f"\nCould not list models: {exc}", err=True)

    async def _ping():
        return await llm.complete(
            messages=[{"role": "user", "content": "Reply with exactly: OK"}],
            max_tokens=10,
        )

    try:
        reply = asyncio.run(_ping())
        typer.echo(f"\nAPI response : {reply.strip()!r}")
        typer.echo("LLM connection OK.")
    except Exception as exc:
        typer.echo(f"\nLLM call failed: {exc}", err=True)
        raise typer.Exit(1)



@app.command("commit-report")
def commit_report(
    repo: Annotated[str, typer.Option("--repo", "-r", help="Path to the git repo (default: cwd)")] = "",
    sha: Annotated[str, typer.Option("--sha", help="Commit SHA (default: HEAD)")] = "",
    open_ui: Annotated[bool, typer.Option("--open/--no-open")] = False,
):
    """Generate a commit report draft from the latest (or specified) commit."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.logging_setup import setup_logging
    from ghost_daemon.daemon import GhostDaemon
    from ghost_daemon.agents.commit_agent import CommitAgent
    import os

    cfg = _cfg_mod.load()
    setup_logging(cfg.log_dir, cfg.log_level)
    daemon = GhostDaemon(cfg)

    repo_path = Path(repo).resolve() if repo else Path(os.getcwd())
    agent = CommitAgent(cfg, daemon.llm, daemon.collect_recent_turns, qdrant=daemon.qdrant, edits=daemon.edits)

    async def _run():
        draft = await agent.run(repo_path, commit_sha=sha or None)
        return daemon.gate.submit(draft)

    draft_id = asyncio.run(_run())
    url = f"http://{cfg.ui.bind_address}:{cfg.ui.port}/draft/{draft_id}"
    typer.echo(f"Commit report draft ready: {url}")

    if open_ui:
        _open_or_start_ui(url, cfg, daemon)


@app.command("pr-draft")
def pr_draft(
    repo: Annotated[str, typer.Option("--repo", "-r", help="Path to the git repo (default: cwd)")] = "",
    base: Annotated[str, typer.Option("--base", "-b", help="Base branch to diff against")] = "main",
    open_ui: Annotated[bool, typer.Option("--open/--no-open")] = True,
):
    """Generate a PR description draft from the current branch's history."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.logging_setup import setup_logging
    from ghost_daemon.daemon import GhostDaemon
    from ghost_daemon.agents.pr_agent import PRAgent
    import os

    cfg = _cfg_mod.load()
    setup_logging(cfg.log_dir, cfg.log_level)
    daemon = GhostDaemon(cfg)

    repo_path = Path(repo).resolve() if repo else Path(os.getcwd())
    agent = PRAgent(cfg, daemon.llm, daemon.collect_recent_turns)

    async def _run():
        draft = await agent.run(repo_path, base_branch=base)
        return daemon.gate.submit(draft)

    typer.echo(f"Generating PR draft for current branch → {base} …")
    draft_id = asyncio.run(_run())
    url = f"http://{cfg.ui.bind_address}:{cfg.ui.port}/draft/{draft_id}"
    typer.echo(f"Draft ready: {url}")

    if open_ui:
        _open_or_start_ui(url, cfg, daemon)


@app.command("standup")
def standup(
    since: Annotated[str, typer.Option(help="Period start (default: yesterday)")] = "yesterday",
    open_ui: Annotated[bool, typer.Option("--open/--no-open")] = True,
):
    """Generate standup bullet points from yesterday's session activity."""
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.logging_setup import setup_logging
    from ghost_daemon.daemon import GhostDaemon
    from ghost_daemon.agents.standup_agent import StandupAgent

    cfg = _cfg_mod.load()
    setup_logging(cfg.log_dir, cfg.log_level)
    daemon = GhostDaemon(cfg)

    since_dt = _parse_since(since)
    agent = StandupAgent(cfg, daemon.llm, daemon.project_map, daemon.collect_recent_turns, edits=daemon.edits)

    async def _run():
        draft = await agent.run(since=since_dt)
        return daemon.gate.submit(draft)

    typer.echo("Generating standup bullets …")
    draft_id = asyncio.run(_run())
    url = f"http://{cfg.ui.bind_address}:{cfg.ui.port}/draft/{draft_id}"
    typer.echo(f"Draft ready: {url}")

    if open_ui:
        _open_or_start_ui(url, cfg, daemon)


@app.command("update-check")
def update_check():
    """Check PyPI for a newer version of vantage-ghost."""
    from importlib.metadata import version as _pkg_version, PackageNotFoundError

    try:
        current = _pkg_version("ghost-daemon")
    except PackageNotFoundError:
        current = None

    try:
        import httpx
        resp = httpx.get("https://pypi.org/pypi/ghost-daemon/json", timeout=5.0)
        resp.raise_for_status()
        latest = resp.json()["info"]["version"]
    except Exception as exc:
        typer.echo(f"Could not reach PyPI: {exc}", err=True)
        return

    if current is None:
        typer.echo(f"Latest release: v{latest}")
        typer.echo("(Running from source — installed version unknown)")
        return

    def _ver(v: str) -> tuple:
        try:
            return tuple(int(x) for x in v.split("."))
        except ValueError:
            return (0,)

    if _ver(latest) > _ver(current):
        typer.echo(f"Update available: v{current} → v{latest}")
        typer.echo("Run: pip install --upgrade ghost-daemon")
    else:
        typer.echo(f"vantage-ghost is up to date (v{current})")


_PROVIDERS: list[tuple[str, str, str, str, str]] = [
    # (key, label, default_model, default_api_key_env, signup_url)
    ("anthropic",  "Anthropic (Claude)",                "claude-haiku-4-5-20251001", "ANTHROPIC_API_KEY",   "https://console.anthropic.com/settings/keys"),
    ("groq",       "Groq (fast, free tier)",            "openai/gpt-oss-120b",       "GROQ_API_KEY",        "https://console.groq.com/keys"),
    ("grok",       "Grok (xAI)",                        "grok-2-latest",             "XAI_API_KEY",         "https://console.x.ai"),
    ("openrouter", "OpenRouter (any model, aggregator)","anthropic/claude-3.5-haiku","OPENROUTER_API_KEY",  "https://openrouter.ai/keys"),
    ("ollama",     "Ollama (local, no API key)",        "llama3.1:8b",               "",                    "https://ollama.com/download"),
]


@app.command("init")
def init_config(
    non_interactive: Annotated[bool, typer.Option("--non-interactive", "-y", help="Skip prompts; write defaults only")] = False,
    force: Annotated[bool, typer.Option("--force", "-f", help="Overwrite existing config without asking")] = False,
    skip_demo: Annotated[bool, typer.Option("--skip-demo", help="Skip the 'generate your first digest' step")] = False,
):
    """Interactive setup wizard - guided ramp from install to first draft.

    Walks through: display name, BYOM provider, API key (stored in OS keychain),
    live connection test, session-directory confirmation, optional first digest.
    """
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.models.providers._keychain import store_api_key, resolve_api_key

    cfg_path = _cfg_mod._vantage_dir() / "config.toml"

    # ── Idempotency guard ────────────────────────────────────────────────────
    if cfg_path.exists() and not force:
        if non_interactive:
            typer.echo(f"Config already exists at {cfg_path}. Use --force to overwrite.", err=True)
            raise typer.Exit(1)
        overwrite = typer.confirm(f"Config already exists at {cfg_path}. Overwrite?", default=False)
        if not overwrite:
            typer.echo("Aborted. Existing config left untouched.")
            raise typer.Exit(0)

    # ── Non-interactive fast path ────────────────────────────────────────────
    if non_interactive:
        path = _cfg_mod.write_default()
        typer.echo(f"Config written to {path} (defaults).")
        typer.echo("Edit it to set your developer_id, display_name, and LLM provider.")
        return

    # ── Welcome banner ───────────────────────────────────────────────────────
    typer.echo()
    typer.echo("Vantage — setup wizard")
    typer.echo("─" * 50)
    typer.echo("Three quick questions and you'll have your first draft")
    typer.echo("sitting in a local review queue — nothing leaves this")
    typer.echo("machine until you approve it.")
    typer.echo()

    # ── Step 1: display name ─────────────────────────────────────────────────
    import os
    default_name = os.environ.get("USER") or os.environ.get("USERNAME") or ""
    display_name = typer.prompt(
        "Your display name (shown to subscribers)",
        default=default_name,
    ).strip()

    # ── Step 2: provider selection ───────────────────────────────────────────
    typer.echo()
    typer.echo("Pick a model provider (bring your own key):")
    for i, (_, label, model, _, _) in enumerate(_PROVIDERS, 1):
        marker = "  ← recommended" if i == 1 else ""
        typer.echo(f"  {i}. {label}{marker}")
        typer.echo(f"     default model: {model}")
    typer.echo()

    while True:
        choice = typer.prompt("Choice", default="1").strip()
        try:
            idx = int(choice) - 1
            if 0 <= idx < len(_PROVIDERS):
                break
        except ValueError:
            pass
        typer.echo(f"  Enter 1–{len(_PROVIDERS)}.")

    provider_key, provider_label, default_model, default_env, signup_url = _PROVIDERS[idx]

    # ── Step 3: model (allow override) ───────────────────────────────────────
    typer.echo()
    model = typer.prompt(f"Model for {provider_label}", default=default_model).strip()

    # ── Step 4: API key (if needed) ──────────────────────────────────────────
    api_key_env = default_env
    endpoint = ""

    if provider_key == "ollama":
        typer.echo()
        endpoint = typer.prompt("Ollama endpoint", default="http://localhost:11434").strip()
        api_key_env = ""
    else:
        typer.echo()
        typer.echo(f"We'll store your {provider_label} key in the OS keychain —")
        typer.echo(f"not written to any config file. Get a key: {signup_url}")

        # Check if a key already exists so we can offer to reuse it.
        existing = ""
        try:
            existing = resolve_api_key(api_key_env)
        except EnvironmentError:
            existing = ""

        if existing:
            typer.echo(f"  Found an existing {api_key_env} ({existing[:8]}…). Reusing it.")
        else:
            key_value = typer.prompt(f"Paste your {api_key_env}", hide_input=True).strip()
            if not key_value:
                typer.echo("Empty key — aborting.", err=True)
                raise typer.Exit(1)
            try:
                store_api_key(api_key_env, key_value)
                typer.echo(f"  Stored in OS keychain (service='vantage', username='{api_key_env}').")
            except Exception as exc:
                typer.echo(f"  Keychain write failed: {exc}", err=True)
                typer.echo(
                    f"  You can set the env var instead:\n"
                    f"    PowerShell:  [System.Environment]::SetEnvironmentVariable('{api_key_env}', '…', 'User')",
                    err=True,
                )
                raise typer.Exit(1)

    # ── Step 5: write config ─────────────────────────────────────────────────
    import uuid

    developer_id = str(uuid.uuid4())
    cfg_path.parent.mkdir(parents=True, exist_ok=True)

    cfg_path.write_text(
        f"""developer_id = "{developer_id}"
display_name = "{display_name}"
session_dirs = []
project_roots = []
log_level = "INFO"

[llm]
provider = "{provider_key}"
model = "{model}"
api_key_env = "{api_key_env}"
endpoint = "{endpoint}"

[embeddings]
provider = "ollama"
model = "nomic-embed-text"
endpoint = "http://localhost:11434"

[ui]
bind_address = "127.0.0.1"
port = 7474

[audit]
enabled = true
retention_days = 30

[qdrant]
url = "http://localhost:6333"
enabled = true

[github]
token_env = "GITHUB_TOKEN"
repo = ""

[schedule]
# Uncomment and set times (UTC) to enable automatic generation.
# standup = "weekday 09:00"
# digest = "friday 17:00"
""",
        encoding="utf-8",
    )
    typer.echo()
    typer.echo(f"✓ Config written: {cfg_path}")

    # ── Step 6: live connection test ─────────────────────────────────────────
    typer.echo()
    typer.echo(f"Testing {provider_label} connection …")
    cfg = _cfg_mod.load()

    try:
        from ghost_daemon.models.registry import build_from_config
        llm = build_from_config(cfg)

        async def _ping():
            return await llm.complete(
                messages=[{"role": "user", "content": "Reply with exactly: OK"}],
                max_tokens=10,
            )

        reply = asyncio.run(_ping())
        typer.echo(f"  ✓ Response: {reply.strip()!r}")
    except EnvironmentError as exc:
        typer.echo(f"  ✗ Key resolution failed: {exc}", err=True)
        raise typer.Exit(1)
    except Exception as exc:
        typer.echo(f"  ✗ Connection failed: {exc}", err=True)
        typer.echo("  Config saved, but the provider is not reachable. Fix the key or model and run:")
        typer.echo("    vantage-ghost check")
        raise typer.Exit(1)

    # ── Step 7: session directory detection ──────────────────────────────────
    typer.echo()
    typer.echo("Session directories:")
    dirs = cfg.resolved_session_dirs
    if not dirs:
        typer.echo("  (none found — Claude Code / Codex sessions will be picked up when they appear)")
    else:
        for d in dirs:
            if d.exists():
                count = sum(1 for _ in d.rglob("*.jsonl"))
                typer.echo(f"  ✓ {d}  ({count} session files)")
            else:
                typer.echo(f"  ✗ {d}  (not found)")

    # ── Step 8: offer first-draft demo ───────────────────────────────────────
    typer.echo()
    typer.echo("─" * 50)
    typer.echo("Setup complete.")
    typer.echo()
    typer.echo("Next steps:")
    typer.echo("  vantage-ghost digest --since monday    # generate a weekly digest")
    typer.echo("  vantage-ghost standup                   # yesterday's standup bullets")
    typer.echo("  vantage-ghost run                       # start the live daemon + UI")
    typer.echo()

    if skip_demo:
        return

    run_now = typer.confirm("Generate your first digest right now?", default=True)
    if not run_now:
        return

    typer.echo()
    typer.echo("Launching digest …")
    typer.echo()
    try:
        from ghost_daemon.daemon import GhostDaemon
        from ghost_daemon.agents.digest_agent import DigestAgent

        daemon = GhostDaemon(cfg)
        period_start = _parse_since("monday")
        period_end = datetime.now(timezone.utc).replace(tzinfo=None)
        agent = DigestAgent(cfg, daemon.llm, daemon.project_map, daemon.collect_recent_turns, qdrant=daemon.qdrant, edits=daemon.edits)

        async def _run():
            draft = await agent.run(period_start, period_end)
            return daemon.gate.submit(draft)

        draft_id = asyncio.run(_run())
        url = f"http://{cfg.ui.bind_address}:{cfg.ui.port}/draft/{draft_id}"
        typer.echo(f"✓ Draft ready: {url}")
        _open_or_start_ui(url, cfg, daemon)
    except Exception as exc:
        typer.echo(f"Could not generate digest: {exc}", err=True)
        typer.echo("Try again with: vantage-ghost digest --since monday")


# ──────────────────────────────────────────────────────────────────────────────
# Internal helpers
# ──────────────────────────────────────────────────────────────────────────────

def _open_or_start_ui(url: str, cfg, daemon) -> None:
    """Open the browser; start the UI server only if it isn't already listening."""
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.3)
    already_running = sock.connect_ex((cfg.ui.bind_address, cfg.ui.port)) == 0
    sock.close()

    webbrowser.open(url)

    if not already_running:
        import uvicorn as _uvicorn
        uv_cfg = _uvicorn.Config(
            app=daemon.get_app(),
            host=cfg.ui.bind_address,
            port=cfg.ui.port,
            log_level="warning",
        )
        server = _uvicorn.Server(uv_cfg)
        typer.echo("Review UI running — press Ctrl+C to stop.")
        asyncio.run(server.serve())


def _ensure_ui_running(cfg) -> None:
    """Start the UI server in the background if it isn't responding already."""
    import socket
    import threading

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.3)
    alive = sock.connect_ex((cfg.ui.bind_address, cfg.ui.port)) == 0
    sock.close()

    if alive:
        return

    from ghost_daemon.daemon import GhostDaemon
    import uvicorn

    daemon = GhostDaemon(cfg)
    uv_cfg = uvicorn.Config(
        app=daemon.get_app(),
        host=cfg.ui.bind_address,
        port=cfg.ui.port,
        log_level="warning",
    )
    server = uvicorn.Server(uv_cfg)

    def _run():
        asyncio.run(server.serve())

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    # Brief wait so the server is ready before the browser opens
    import time
    time.sleep(0.8)


def main():
    import sys
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    app()


@app.command("backup")
def backup(
    out: Annotated[str, typer.Option("--out", "-o", help="Output directory for backup archive")] = "",
    no_archive: Annotated[bool, typer.Option("--no-archive", help="Keep backup as directory instead of .tar.gz")] = False,
):
    """Create a complete backup of ghost-daemon state (SQLite + Qdrant).

    The backup includes:
      - vantage.db (drafts, subscribers, token history, scrubber data)
      - Qdrant collections (vantage_summaries, vantage_approved)

    Output is a timestamped .tar.gz archive by default.
    """
    from pathlib import Path
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.storage.qdrant_store import QdrantStore
    from ghost_daemon.storage.backup import backup_all

    cfg = _cfg_mod.load()

    out_dir = Path(out) if out else _cfg_mod._vantage_dir()
    out_dir.mkdir(parents=True, exist_ok=True)

    qdrant = QdrantStore(cfg.qdrant.url) if cfg.qdrant.enabled else None

    archive_path = backup_all(
        sqlite_db=_cfg_mod._vantage_dir() / "vantage.db",
        qdrant_store=qdrant,
        out_dir=out_dir,
        archive=not no_archive,
    )
    typer.echo(f"Backup complete: {archive_path}")


@app.command("restore")
def restore(
    source: Annotated[str, typer.Argument(help="Path to backup archive (.tar.gz) or backup directory")],
    work_dir: Annotated[str, typer.Option("--work-dir", "-w", help="Temporary directory for extraction")] = "",
):
    """Restore ghost-daemon state from a backup.

    The backup can be a .tar.gz archive or an extracted backup directory.
    This will overwrite the current vantage.db and Qdrant collections.
    """
    from pathlib import Path
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.storage.qdrant_store import QdrantStore
    from ghost_daemon.storage.backup import restore_all

    cfg = _cfg_mod.load()

    src = Path(source)
    work = Path(work_dir) if work_dir else (cfg.config_dir / "restore_tmp")

    qdrant = QdrantStore(cfg.qdrant.url) if cfg.qdrant.enabled else None

    restore_all(
        source=src,
        sqlite_db=_cfg_mod._vantage_dir() / "vantage.db",
        qdrant_store=qdrant,
        work_dir=work,
    )
    typer.echo("Restore complete")


if __name__ == "__main__":
    main()
