"""Template rendering and the read-only insight computations behind the UI.

These helpers were previously defined at module scope in ``local_app.py``.
They are re-exported from there for backwards compatibility (tests import
``_edit_rate_trend`` and ``_sparkline_svg`` from ``ghost_daemon.ui.local_app``).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import jinja2

# Per-kind preview shapes for the Raw X-Ray pane. Each entry is a
# fixed-length visual that mimics the look of the original secret so a human
# can tell at a glance "that was an AWS key" vs "that was a JWT". The actual
# secret value is never persisted — only this stylized placeholder is shown.
_RAW_KIND_SHAPES: dict[str, str] = {
    "aws_access_key":  "AKIA" + "▪" * 16,
    "aws_secret_key":  "▪" * 40,
    "github_token":    "ghp_" + "▪" * 36,
    "gitlab_token":    "glpat-" + "▪" * 20,
    "slack_token":     "xoxb-" + "▪" * 24,
    "anthropic_key":   "sk-ant-" + "▪" * 24,
    "openai_key":      "sk-" + "▪" * 32,
    "stripe_live":     "sk_live_" + "▪" * 24,
    "gcp_api_key":     "AIza" + "▪" * 35,
    "azure_acct_key":  "AccountKey=" + "▪" * 44,
    "jwt":             "eyJ▪▪▪.eyJ▪▪▪▪▪▪▪▪.▪▪▪▪▪▪▪▪",
    "basic_auth_url":  "https://▪▪▪▪:▪▪▪▪@host.example",
    "bearer_token":    "Bearer " + "▪" * 32,
    "dotenv_secret":   "VAR=" + "▪" * 20,
    "private_key":     "-----BEGIN PRIVATE KEY-----\n" + "▪" * 48 + "\n-----END PRIVATE KEY-----",
    "high_entropy":    "▪" * 24,
}


def _raw_shape_for(kind: str) -> str:
    """Return a visual placeholder for the Raw pane in the X-Ray view."""
    return _RAW_KIND_SHAPES.get(kind, "▪" * 16)


_TEMPLATES_DIR = Path(__file__).parent / "templates"

# Use Jinja2 directly (cache_size=0) to avoid Starlette/Jinja2 version
# incompatibility where env globals (dicts) end up in the LRU cache key tuple.
_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(_TEMPLATES_DIR)),
    autoescape=jinja2.select_autoescape(["html"]),
    cache_size=0,
)


def _render(name: str, **ctx) -> str:
    return _env.get_template(name).render(**ctx)


def _empty_totals():
    """Placeholder HitTotals for when the privacy surface is called without a
    scrubber-hit store wired up (e.g. in tests or minimal daemon setups)."""
    from ghost_daemon.insights.scrubber_hits import HitTotals

    now = datetime.now(timezone.utc).isoformat()
    return HitTotals(by_kind={}, total=0, window_start=now, window_end=now)


def _flow_snapshot(cfg, *, days: int):
    """Compute a FlowSnapshot from the dev's local sources.

    Lives in a helper so both the HTML route and the JSON endpoint can share
    it. Takes a conservative default-days clamp so an out-of-range query
    parameter can't make the scan huge.
    """
    from ghost_daemon.insights import FlowAnalyzer
    days = max(1, min(int(days), 30))
    analyzer = FlowAnalyzer(
        session_dirs=list(cfg.resolved_session_dirs),
        sqlite_path=cfg.sqlite_path,
    )
    return analyzer.snapshot(days=days)


def _edit_rate_trend(store, edits, *, weeks: int) -> dict:
    """Per-artifact-type rolling weekly edit rates for the last ``weeks`` weeks.

    Returns::

        {
          "standup": {
            "points": [{"week_start": "...", "rate": 0.42, "approvals": 7, "edits": 3}, ...],
            "latest": 0.42,
            "previous": 0.55,
            "delta_pct_points": -13.0,
            "direction": "down" | "up" | "flat" | "unknown"
          },
          ...
        }

    ``rate`` is None when there were no approvals in that week (so the chart
    can leave a gap rather than drawing zero). ``direction`` interprets WoW:
    down = edit rate dropped (agent matching voice better),
    up   = edit rate rose (agent got worse — or voice drifted).
    """
    if store is None or edits is None:
        return {}

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    # Week buckets: oldest first, each 7 days wide, ending at `now`.
    buckets: list[tuple[datetime, datetime]] = []
    for i in range(weeks, 0, -1):
        end = now - timedelta(days=(i - 1) * 7)
        start = end - timedelta(days=7)
        buckets.append((start, end))

    # Collect every artifact_type we've seen in any bucket so the output is
    # stable even when a type has zero weeks of activity.
    seen_types: set[str] = set()
    per_week_approvals: list[dict[str, int]] = []
    per_week_edits: list[dict[str, int]] = []
    for start, end in buckets:
        a = store.count_approved_by_type_in_window(start, end)
        e = edits.edits_by_type_in_window(start, end)
        per_week_approvals.append(a)
        per_week_edits.append(e)
        seen_types.update(a)
        seen_types.update(e)

    trend: dict[str, dict] = {}
    for artifact_type in sorted(seen_types):
        points: list[dict] = []
        for (start, end), a_map, e_map in zip(buckets, per_week_approvals, per_week_edits):
            a = a_map.get(artifact_type, 0)
            e = e_map.get(artifact_type, 0)
            rate = (e / a) if a else None
            points.append({
                "week_start": start.date().isoformat(),
                "approvals": a,
                "edits": e,
                "rate": rate,
            })

        rates = [p["rate"] for p in points if p["rate"] is not None]
        latest = points[-1]["rate"]
        previous = points[-2]["rate"] if len(points) >= 2 else None
        direction = "unknown"
        delta_pp: float | None = None
        if latest is not None and previous is not None:
            delta = (latest - previous) * 100.0  # in percentage points
            delta_pp = round(delta, 1)
            if abs(delta) < 3.0:
                direction = "flat"
            elif delta < 0:
                direction = "down"   # edit rate dropped — agent improving
            else:
                direction = "up"     # edit rate rose — agent regressing

        trend[artifact_type] = {
            "points": points,
            "latest": latest,
            "previous": previous,
            "delta_pct_points": delta_pp,
            "direction": direction,
            "sparkline_svg": _sparkline_svg(rates),
        }
    return trend


def _sparkline_svg(rates: list[float], *, width: int = 80, height: int = 22) -> str:
    """Render a tiny inline SVG sparkline for a sequence of rates (0.0–1.0).

    Returns an empty string if there aren't enough points to draw a line.
    """
    if len(rates) < 2:
        return ""
    # Map rate in [0,1] to y in [height-2, 2] (invert so higher = worse = top).
    n = len(rates)
    step = width / (n - 1)
    pts: list[str] = []
    for i, r in enumerate(rates):
        x = i * step
        # Lower rate = better = should visually look LOWER on the chart.
        y = (height - 2) - (height - 4) * r
        pts.append(f"{x:.1f},{y:.1f}")
    polyline = " ".join(pts)
    stroke = "currentColor"
    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
        f'<polyline fill="none" stroke="{stroke}" stroke-width="1.5" '
        f'stroke-linecap="round" stroke-linejoin="round" points="{polyline}"/>'
        f'</svg>'
    )


def _edit_rate_rows(store, edits, *, days: int) -> list[dict]:
    """Build rolling edit-rate rows for the /privacy page.

    rate = edits / approvals, per artifact_type, in the last ``days`` days.
    When few-shot is working, this number should trend downward.
    Returns an empty list if either store is missing (keeps the template simple).
    """
    if store is None or edits is None:
        return []
    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
    approvals = store.count_approved_by_type_since(since)
    edit_counts = edits.edits_by_type_since(since)
    rows: list[dict] = []
    for artifact_type in sorted(set(approvals) | set(edit_counts)):
        a = approvals.get(artifact_type, 0)
        e = edit_counts.get(artifact_type, 0)
        rate = (e / a) if a else None
        rows.append({
            "artifact_type": artifact_type,
            "approvals": a,
            "edits": e,
            "rate": rate,
        })
    return rows
