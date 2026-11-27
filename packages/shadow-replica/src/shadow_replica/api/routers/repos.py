"""Watched GitHub repos and engineering threads."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from shadow_replica.api.deps import UIState, _require_manager
from shadow_replica.api.threads import build_threads


def make_router(state: UIState) -> APIRouter:
    r = APIRouter(tags=["repos"])
    store, hub, cfg = state.store, state.hub, state.cfg

    @r.get("/repos")
    async def list_repos(request: Request):
        """List watched GitHub repos with heartbeat + counters."""
        _require_manager(request, cfg.manager_token)
        return JSONResponse([
            {
                "slug": r_.slug,
                "created_at": r_.created_at,
                "last_event_at": r_.last_event_at,
                "event_count": r_.event_count,
            }
            for r_ in cfg.watched_repos
        ])

    @r.post("/repos/add")
    async def add_repo(request: Request):
        """Register a GitHub repo for webhook ingestion.

        Returns the webhook URL + generated secret the manager pastes into
        GitHub Settings → Webhooks. Secret is NOT retrievable later; the manager
        either saves it in GitHub immediately or removes-and-readds the repo.
        """
        import secrets as _secrets
        _require_manager(request, cfg.manager_token)
        try:
            data = await request.json()
        except Exception:
            raise HTTPException(400, "Invalid JSON")

        slug = (data.get("slug") or "").strip()
        if not slug or "/" not in slug:
            raise HTTPException(400, "slug must be 'owner/repo'")
        # Reject obvious URL pastes by stripping github.com prefix if present.
        for prefix in ("https://github.com/", "http://github.com/", "github.com/"):
            if slug.startswith(prefix):
                slug = slug.removeprefix(prefix).rstrip("/")
                break

        secret = (data.get("secret") or "").strip() or ("whsec_" + _secrets.token_urlsafe(24))

        from shadow_replica.config import WatchedRepo, add_watched_repo
        add_watched_repo(slug, secret)

        # Mutate live cfg so the webhook router accepts deliveries immediately.
        existing = next((r_ for r_ in cfg.watched_repos if r_.slug == slug), None)
        if existing is not None:
            existing.secret = secret
        else:
            from datetime import datetime, timezone
            cfg.watched_repos.append(WatchedRepo(
                slug=slug,
                secret=secret,
                created_at=datetime.now(timezone.utc).isoformat(),
            ))

        # Compose the webhook URL the manager will paste into GitHub.
        base = f"{request.url.scheme}://{request.url.netloc}".rstrip("/")
        webhook_url = f"{base}/v1/github/webhook"
        settings_url = f"https://github.com/{slug}/settings/hooks/new"

        return JSONResponse({
            "ok": True,
            "slug": slug,
            "webhook_url": webhook_url,
            "secret": secret,
            "settings_url": settings_url,
            "content_type": "application/json",
            "recommended_events": [
                "pull_request", "pull_request_review", "pull_request_review_comment",
                "push", "check_run", "check_suite", "issues",
            ],
        })

    @r.get("/threads")
    async def engineering_threads(request: Request, hours: int = 72, limit: int = 20):
        """Group recent artifacts by shared commit_sha / branch into Engineering Threads.

        Each thread bundles github_events, commit_reports, and pr_drafts that
        touch the same work so the manager sees one story per branch — "the PR,
        the AI reasoning behind it, and the CI result" as one unified card.
        """
        from datetime import datetime, timedelta, timezone
        _require_manager(request, cfg.manager_token)
        period_end = datetime.now(timezone.utc)
        period_start = period_end - timedelta(hours=max(1, min(hours, 24 * 30)))
        rows = store.list_all(limit=5000)
        dev_name_map = {d.developer_id: d.name for d in cfg.trusted_devs}
        threads = build_threads(rows, dev_name_map, period_start, max(1, min(limit, 100)))
        return JSONResponse({
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "threads": threads,
        })

    @r.delete("/repos/{owner}/{name}")
    async def remove_repo(request: Request, owner: str, name: str):
        """Stop accepting webhooks from this repo. GitHub-side webhook must be deleted separately."""
        _require_manager(request, cfg.manager_token)
        slug = f"{owner}/{name}"
        from shadow_replica.config import remove_watched_repo
        before = len(cfg.watched_repos)
        cfg.watched_repos[:] = [r_ for r_ in cfg.watched_repos if r_.slug != slug]
        if len(cfg.watched_repos) == before:
            raise HTTPException(404, "Repo not watched")
        remove_watched_repo(slug)
        return JSONResponse({"ok": True, "slug": slug})

    return r
