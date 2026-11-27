from __future__ import annotations

import datetime
import ipaddress
from pathlib import Path
from typing import Annotated

import typer
from cryptography import x509
from cryptography.x509.oid import NameOID
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa

app = typer.Typer(name="shadow-replica", help="Vantage Shadow Replica — subscriber-side receiver.")


@app.command("serve")
def serve(
    host: Annotated[str, typer.Option("--host")] = "0.0.0.0",
    port: Annotated[int, typer.Option("--port")] = 7475,
    config: Annotated[str, typer.Option("--config")] = "",
    ssl_keyfile: Annotated[str, typer.Option("--ssl-keyfile", help="TLS private key (PEM). Use with --ssl-certfile to serve HTTPS.")] = "",
    ssl_certfile: Annotated[str, typer.Option("--ssl-certfile", help="TLS certificate (PEM). Use with --ssl-keyfile to serve HTTPS.")] = "",
    log_format: Annotated[str, typer.Option("--log-format", help="Log format: json or text")] = "",
    log_level: Annotated[str, typer.Option("--log-level", help="Log level: DEBUG, INFO, WARNING, ERROR")] = "",
    log_file: Annotated[str, typer.Option("--log-file", help="Path to log file")] = "",
):
    """Start the shadow-replica receiver server."""
    import uvicorn
    from pathlib import Path
    from shadow_replica import config as _cfg_mod
    from shadow_replica.app import build_app
    from vantage.logging import setup_logging

    tls = _tls_options(ssl_keyfile, ssl_certfile)
    scheme = "https" if tls else "http"

    cfg_path = Path(config) if config else None
    cfg = _cfg_mod.load(cfg_path)
    cfg.bind_host = host
    cfg.bind_port = port

    # Configure structured logging
    setup_logging(
        log_format=log_format or None,
        log_level=log_level or None,
        log_file=Path(log_file) if log_file else None,
    )

    display_host = "localhost" if host in ("0.0.0.0", "127.0.0.1") else host
    typer.echo(f"Shadow replica starting on {scheme}://{host}:{port}")
    if not tls:
        typer.echo(
            "WARNING: serving plain HTTP. Developer tokens and approved artifacts are "
            "unencrypted on the network. Pass --ssl-keyfile/--ssl-certfile, or put the "
            "replica behind an HTTPS reverse proxy (e.g. Caddy).",
            err=True,
        )
    typer.echo(f"")
    typer.echo(f"  Manager dashboard : {scheme}://{display_host}:{port}/")
    typer.echo(f"  Manager token     : {cfg.manager_token}")
    typer.echo(f"")
    typer.echo(f"Trusted devs: {len(cfg.trusted_devs)}")
    for dev in cfg.trusted_devs:
        typer.echo(f"  • {dev.name} ({dev.developer_id})")

    if cfg.notifications:
        typer.echo(f"Notifications: {len(cfg.notifications)} configured")
        for n in cfg.notifications:
            label = n.url or n.host or "(no url)"
            typer.echo(f"  • {n.type}  {label}")
    else:
        typer.echo("Notifications: none (add [[notifications]] to replica.toml to enable)")

    uvicorn.run(build_app(cfg), host=host, port=port, log_level="info", **tls)


def _tls_options(ssl_keyfile: str, ssl_certfile: str) -> dict[str, str]:
    """uvicorn TLS kwargs, or {} for plain HTTP. Both files or neither."""
    if not ssl_keyfile and not ssl_certfile:
        return {}
    if not (ssl_keyfile and ssl_certfile):
        raise typer.BadParameter("--ssl-keyfile and --ssl-certfile must be given together")
    for label, value in (("--ssl-keyfile", ssl_keyfile), ("--ssl-certfile", ssl_certfile)):
        if not Path(value).is_file():
            raise typer.BadParameter(f"{label}: file not found: {value}")
    return {"ssl_keyfile": ssl_keyfile, "ssl_certfile": ssl_certfile}


@app.command("generate-ssl")
def generate_ssl(
    out_dir: Annotated[str, typer.Option("--out", "-o", help="Output directory for cert files")] = "",
    cn: Annotated[str, typer.Option("--cn", help="Common Name (hostname) for the cert")] = "localhost",
    days: Annotated[int, typer.Option("--days", help="Validity in days")] = 825,
    overwrite: Annotated[bool, typer.Option("--overwrite", help="Overwrite existing files")] = False,
):
    """Generate a self-signed TLS certificate for local development.

    Creates key.pem and cert.pem in the output directory (default: config dir).
    Use with: shadow-replica serve --ssl-keyfile key.pem --ssl-certfile cert.pem

    For production, use a real CA (Let's Encrypt, etc.) instead.
    """
    from shadow_replica import config as _cfg_mod

    out = Path(out_dir) if out_dir else _cfg_mod._replica_config_dir()
    out.mkdir(parents=True, exist_ok=True)

    key_path = out / "key.pem"
    cert_path = out / "cert.pem"

    if key_path.exists() and not overwrite:
        typer.echo(f"Key already exists: {key_path}. Use --overwrite to replace.", err=True)
        raise typer.Exit(1)
    if cert_path.exists() and not overwrite:
        typer.echo(f"Cert already exists: {cert_path}. Use --overwrite to replace.", err=True)
        raise typer.Exit(1)

    # Generate RSA key
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    key_path.write_bytes(key_pem)
    key_path.chmod(0o600)

    # Build self-signed cert
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.datetime.now(datetime.timezone.utc)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=days))
        .add_extension(
            x509.SubjectAlternativeName([
                x509.DNSName("localhost"),
                x509.DNSName(cn),
                x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
                x509.IPAddress(ipaddress.IPv6Address("::1")),
            ]),
            critical=False,
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_encipherment=True,
                content_commitment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .add_extension(
            x509.BasicConstraints(ca=False, path_length=None),
            critical=True,
        )
    )
    cert = builder.sign(key, hashes.SHA256())
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    cert_path.write_bytes(cert_pem)

    typer.echo(f"Generated TLS certificate:")
    typer.echo(f"  Private key : {key_path}")
    typer.echo(f"  Certificate : {cert_path}")
    typer.echo(f"  Valid for   : {days} days (CN={cn})")
    typer.echo(f"")
    typer.echo(f"Start replica with:")
    typer.echo(f"  shadow-replica serve --ssl-keyfile {key_path} --ssl-certfile {cert_path}")


@app.command("import-dev")
def import_dev(
    developer_id: Annotated[str, typer.Argument(help="Developer ID from vantage-ghost subscribers list")],
    name: Annotated[str, typer.Option("--name", "-n")] = "",
    token: Annotated[str, typer.Option("--token", "-t")] = "",
    subscriber_id: Annotated[str, typer.Option("--subscriber-id", "-s", help="Subscriber ID printed by vantage-ghost subscribers add")] = "",
    config: Annotated[str, typer.Option("--config")] = "",
):
    """Register a dev as a trusted source. Run once with the token they gave you."""
    from shadow_replica import config as _cfg_mod

    if not token:
        token = typer.prompt("Enter the token provided by the developer")

    if not name:
        name = typer.prompt(f"Display name for developer {developer_id!r}", default=developer_id)

    cfg_path = Path(config) if config else None
    _cfg_mod.add_trusted_dev(
        developer_id=developer_id,
        name=name,
        token_value=token,
        subscriber_id=subscriber_id,
        path=cfg_path,
    )
    typer.echo(f"Developer {name!r} ({developer_id}) registered as trusted.")
    if subscriber_id:
        typer.echo(f"Subscriber ID: {subscriber_id} (used for live-probe policy lookup).")
    typer.echo("Run 'shadow-replica serve' to start accepting artifacts.")


@app.command("status")
def replica_status(
    config: Annotated[str, typer.Option("--config")] = "",
):
    """Show replica health: trusted devs, artifact counts, last received per dev."""
    from pathlib import Path as _Path
    from shadow_replica import config as _cfg_mod
    from shadow_replica.storage.received_store import ReceivedStore
    from shadow_replica.models.embedder import Embedder

    cfg_path = _Path(config) if config else None
    cfg = _cfg_mod.load(cfg_path)

    typer.echo(f"Shadow Replica — {cfg.replica_id[:12]}…")
    typer.echo("─" * 50)
    typer.echo(f"{'Bind':<18} {cfg.bind_host}:{cfg.bind_port}")
    typer.echo(f"{'Qdrant':<18} {'enabled' if cfg.qdrant.enabled else 'disabled'}  {cfg.qdrant.url}")
    typer.echo(f"{'Notifications':<18} {len(cfg.notifications)} configured")
    typer.echo()

    typer.echo(f"Trusted developers ({len(cfg.trusted_devs)})")
    if not cfg.trusted_devs:
        typer.echo("  (none — run 'shadow-replica import-dev' to add one)")
    else:
        embedder = Embedder(
            provider=cfg.embeddings.provider,
            model=cfg.embeddings.model,
            endpoint=cfg.embeddings.endpoint,
        ) if cfg.qdrant.enabled else None
        store = ReceivedStore(qdrant_url=cfg.qdrant.url, embedder=embedder, enabled=cfg.qdrant.enabled)

        typer.echo(f"  {'NAME':<22} {'DEVELOPER ID':<36} ARTIFACTS  LAST RECEIVED")
        typer.echo("  " + "─" * 80)
        for dev in cfg.trusted_devs:
            count_rows = store.list_for_developer(dev.developer_id, limit=200)
            count = len(count_rows)
            rows = count_rows[:1]
            if rows:
                last = rows[0].received_at[:16].replace("T", " ")
                artifact_type = rows[0].artifact_type.replace("_", " ")
                last_label = f"{last} ({artifact_type})"
            else:
                last_label = "never"
            typer.echo(f"  {dev.name:<22} {dev.developer_id:<36} {count:<10} {last_label}")


@app.command("query")
def replica_query(
    query_text: Annotated[str, typer.Argument(help="Natural-language question about your developers")],
    developer: Annotated[str, typer.Option("--developer", "-d", help="Restrict to a specific developer ID or name")] = "",
    channel: Annotated[str, typer.Option("--channel", "-c", help="Filter by channel (weekly_digest, commit_report, …)")] = "",
    config: Annotated[str, typer.Option("--config")] = "",
):
    """Query stored artifacts using natural language.

    Examples:
      shadow-replica query "what has alice been working on?"
      shadow-replica query "recent commits" --developer alice
      shadow-replica query "blockers" --channel standup
    """
    import asyncio as _asyncio
    from pathlib import Path as _Path
    from shadow_replica import config as _cfg_mod
    from shadow_replica.storage.received_store import ReceivedStore
    from shadow_replica.models.embedder import Embedder
    from shadow_replica.agent.subscriber_agent import SubscriberAgent

    cfg_path = _Path(config) if config else None
    cfg = _cfg_mod.load(cfg_path)

    # Resolve developer name → developer_id
    dev_id: str | None = None
    if developer:
        matched = next(
            (d for d in cfg.trusted_devs
             if d.developer_id == developer or d.name.lower() == developer.lower()),
            None,
        )
        dev_id = matched.developer_id if matched else developer

    embedder = Embedder(
        provider=cfg.embeddings.provider,
        model=cfg.embeddings.model,
        endpoint=cfg.embeddings.endpoint,
    ) if cfg.qdrant.enabled else None

    store = ReceivedStore(qdrant_url=cfg.qdrant.url, embedder=embedder, enabled=cfg.qdrant.enabled)

    # Build LLM wrapper the same way app.py does
    llm = None
    try:
        import os as _os
        from openai import AsyncOpenAI
        provider = cfg.llm.provider.lower()
        model = cfg.llm.model or "gpt-4o-mini"
        api_key = _os.environ.get(cfg.llm.api_key_env, "") if cfg.llm.api_key_env else ""

        endpoint_map = {
            "groq": "https://api.groq.com/openai/v1",
            "grok": "https://api.x.ai/v1",
            "openrouter": "https://openrouter.ai/api/v1",
        }
        if provider in endpoint_map or provider in ("openai_compat",):
            endpoint = cfg.llm.endpoint or endpoint_map.get(provider, "")
            client = AsyncOpenAI(base_url=endpoint, api_key=api_key or "x")

            class _Wrap:
                def __init__(self, c, m):
                    self._c, self._m = c, m
                async def complete(self, messages, max_tokens=500):
                    r = await self._c.chat.completions.create(model=self._m, messages=messages, max_tokens=max_tokens)
                    return r.choices[0].message.content or ""

            llm = _Wrap(client, model)
    except Exception:
        pass

    agent = SubscriberAgent(store, llm=llm, embedder=embedder)

    async def _run():
        return await agent.run_async(
            query_text,
            developer_id=dev_id,
            channel=channel or None,
        )

    result = _asyncio.run(_run())

    answer = result.get("answer", "")
    sources = result.get("sources", [])

    typer.echo(answer)
    if sources:
        typer.echo()
        typer.echo(f"Sources ({len(sources)}):")
        for s in sources[:5]:
            dev = s.get("developer_id", "")
            atype = s.get("artifact_type", "").replace("_", " ")
            when = s.get("received_at", s.get("approved_at", ""))[:10]
            typer.echo(f"  • {atype} from {dev} on {when}")


@app.command("openapi")
def openapi(
    config: Annotated[str, typer.Option("--config")] = "",
    output: Annotated[str, typer.Option("--output", "-o", help="Output file path (stdout if omitted)")] = "",
    format: Annotated[str, typer.Option("--format", "-f", help="Output format: json or yaml")] = "json",
):
    """Export the OpenAPI specification for the shadow-replica API.

    The spec is generated from the FastAPI app's route definitions.
    Use --format yaml for YAML output.

    Examples:
      shadow-replica openapi -o openapi.json
      shadow-replica openapi -f yaml > openapi.yaml
    """
    import json
    from pathlib import Path as _Path
    from shadow_replica import config as _cfg_mod
    from shadow_replica.app import build_app

    cfg_path = _Path(config) if config else None
    cfg = _cfg_mod.load(cfg_path)

    app = build_app(cfg)

    spec = app.openapi()

    if format.lower() == "yaml":
        try:
            import yaml
        except ImportError:
            typer.echo("PyYAML not installed. Run: pip install pyyaml", err=True)
            raise typer.Exit(1)
        content = yaml.dump(spec, sort_keys=False, allow_unicode=True)
    else:
        content = json.dumps(spec, indent=2, ensure_ascii=False)

    if output:
        out_path = _Path(output)
        out_path.write_text(content, encoding="utf-8")
        typer.echo(f"OpenAPI spec written to {out_path}")
    else:
        typer.echo(content)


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
    config: Annotated[str, typer.Option("--config")] = "",
):
    """Create a complete backup of shadow-replica state (SQLite + Qdrant).

    The backup includes:
      - chat_memory.db (manager agent conversations)
      - Qdrant collection (vantage_received - all received artifacts)

    Output is a timestamped .tar.gz archive by default.
    """
    from pathlib import Path as _Path
    from shadow_replica import config as _cfg_mod
    from shadow_replica.storage.received_store import ReceivedStore
    from shadow_replica.models.embedder import Embedder
    from shadow_replica.storage.backup import backup_all

    cfg = _cfg_mod.load(_Path(config) if config else None)

    out_dir = _Path(out) if out else _cfg_mod._replica_config_dir()
    out_dir.mkdir(parents=True, exist_ok=True)

    embedder = Embedder(
        provider=cfg.embeddings.provider,
        model=cfg.embeddings.model,
        endpoint=cfg.embeddings.endpoint,
    ) if cfg.qdrant.enabled else None
    received_store = ReceivedStore(qdrant_url=cfg.qdrant.url, embedder=embedder, enabled=cfg.qdrant.enabled)

    archive_path = backup_all(
        sqlite_db=cfg.config_dir / "chat_memory.db",
        received_store=received_store,
        out_dir=out_dir,
        archive=not no_archive,
    )
    typer.echo(f"Backup complete: {archive_path}")


@app.command("restore")
def restore(
    source: Annotated[str, typer.Argument(help="Path to backup archive (.tar.gz) or backup directory")],
    config: Annotated[str, typer.Option("--config")] = "",
    work_dir: Annotated[str, typer.Option("--work-dir", "-w", help="Temporary directory for extraction")] = "",
):
    """Restore shadow-replica state from a backup.

    The backup can be a .tar.gz archive or an extracted backup directory.
    This will overwrite the current chat_memory.db and Qdrant collection.
    """
    from pathlib import Path as _Path
    from shadow_replica import config as _cfg_mod
    from shadow_replica.storage.received_store import ReceivedStore
    from shadow_replica.models.embedder import Embedder
    from shadow_replica.storage.backup import restore_all

    cfg = _cfg_mod.load(_Path(config) if config else None)

    src = _Path(source)
    work = _Path(work_dir) if work_dir else (cfg.config_dir / "restore_tmp")

    embedder = Embedder(
        provider=cfg.embeddings.provider,
        model=cfg.embeddings.model,
        endpoint=cfg.embeddings.endpoint,
    ) if cfg.qdrant.enabled else None
    received_store = ReceivedStore(qdrant_url=cfg.qdrant.url, embedder=embedder, enabled=cfg.qdrant.enabled)

    restore_all(
        source=src,
        sqlite_db=cfg.config_dir / "chat_memory.db",
        received_store=received_store,
        work_dir=work,
    )
    typer.echo("Restore complete")


if __name__ == "__main__":
    main()
