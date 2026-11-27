"""Scrubber insights commands."""
from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

scrubber_app = typer.Typer(help="Inspect and export scrubber insights (local only).")


@scrubber_app.command("export-overrides")
def scrubber_export_overrides(
    out: Annotated[str, typer.Option("--out", "-o", help="Write JSONL to this path (default: stdout)")] = "",
) -> None:
    """Emit recorded false-positive overrides as JSONL precision fixtures.

    Each line is a precision case the scrubber eval can run against:
      {"id": "override-<n>", "input": "<pattern>", "expected_kinds": [], ...}

    No network, no telemetry — reads from your local vantage.db.
    """
    import json as _json
    from ghost_daemon import config as _cfg_mod
    from ghost_daemon.insights.scrubber_hits import ScrubberHitStore

    cfg = _cfg_mod.load()
    hits = ScrubberHitStore(cfg.sqlite_path)
    overrides = hits.recent_overrides(limit=10000)

    lines: list[str] = []
    for i, (pattern, kind, _at) in enumerate(overrides):
        fixture = {
            "id": f"override-{i}",
            "input": pattern,
            "expected_kinds": [],
            "require_substrings": [pattern[:60]],
            "note": f"reported as false-positive for kind={kind}",
        }
        lines.append(_json.dumps(fixture, separators=(",", ":"), sort_keys=True))

    body = "\n".join(lines) + ("\n" if lines else "")
    if out:
        Path(out).write_text(body, encoding="utf-8")
        typer.echo(f"Wrote {len(lines)} override fixture(s) to {out}")
    else:
        typer.echo(body if lines else "(no overrides recorded yet)")
