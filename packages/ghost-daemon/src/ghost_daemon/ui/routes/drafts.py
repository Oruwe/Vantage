"""Draft review pages: queue, detail, X-Ray, approve/reject, audit log."""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from ghost_daemon.ui.push import index_in_qdrant, push_to_subscribers
from ghost_daemon.ui.state import LocalState
from ghost_daemon.ui.views import _raw_shape_for, _render
from vantage.schemas import ApprovalSource

logger = logging.getLogger(__name__)


def make_router(state: LocalState) -> APIRouter:
    r = APIRouter()
    store, gate, audit_log = state.store, state.gate, state.audit_log
    cfg, qdrant, llm, outbox = state.cfg, state.qdrant, state.llm, state.outbox
    subscriber_registry = state.subscriber_registry

    @r.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        pending = gate.list_pending()
        recent = gate.list_recent(limit=10)
        return HTMLResponse(_render("index.html", request=request, drafts=pending, recent=recent))

    @r.get("/draft/{draft_id}", response_class=HTMLResponse)
    async def view_draft(request: Request, draft_id: str):
        row = store.get_draft(draft_id)
        if not row:
            return HTMLResponse("<p>Draft not found.</p>", status_code=404)
        payload = json.loads(row.edited_payload_json or row.payload_json)
        return HTMLResponse(_render(
            "draft.html",
            request=request,
            draft_id=draft_id,
            artifact_type=row.artifact_type,
            period_start=row.period_start,
            period_end=row.period_end,
            payload=payload,
            payload_json=json.dumps(payload, indent=2),
            status=row.status,
        ))

    @r.get("/draft/{draft_id}/xray", response_class=HTMLResponse)
    async def view_draft_xray(request: Request, draft_id: str):
        row = store.get_draft(draft_id)
        if not row:
            return HTMLResponse("<p>Draft not found.</p>", status_code=404)
        import html as _html
        import re
        payload = json.loads(row.edited_payload_json or row.payload_json)
        payload_json = json.dumps(payload, indent=2)
        token_re = re.compile(r"\[REDACTED:([a-zA-Z0-9_\-]+):([a-zA-Z0-9]+)\]")
        tokens = token_re.findall(payload_json)
        kind_counts: dict[str, int] = {}
        for kind, _fp in tokens:
            kind_counts[kind] = kind_counts.get(kind, 0) + 1

        escaped = _html.escape(payload_json)

        def _hl_scrubbed(match):
            kind = match.group(1)
            fp = match.group(2)
            # Wrap the token in a styled chip with the pulsing lock badge.
            return (
                f'<span class="xr-tok" data-kind="{kind}" '
                f'title="{kind} · fingerprint {fp}">'
                f'<svg class="xr-lock" viewBox="0 0 24 24" width="11" height="11" aria-hidden="true">'
                f'<path d="M6 10V7a6 6 0 0 1 12 0v3" fill="none" stroke="currentColor" stroke-width="2"/>'
                f'<rect x="4" y="10" width="16" height="11" rx="2" fill="currentColor" opacity=".18"/>'
                f'<rect x="4" y="10" width="16" height="11" rx="2" fill="none" stroke="currentColor" stroke-width="2"/>'
                f'<circle cx="12" cy="15.5" r="1.6" fill="currentColor"/>'
                f'</svg>'
                f'<span class="xr-tok-kind">{kind}</span>'
                f'<span class="xr-tok-fp">{fp}</span>'
                f'</span>'
            )

        def _hl_raw(match):
            kind = match.group(1)
            shape = _html.escape(_raw_shape_for(kind))
            return (
                f'<span class="xr-raw" data-kind="{kind}" '
                f'title="This is where the original secret lived — never persisted">'
                f'{shape}</span>'
            )

        # Escape JSON once, then substitute the (now-escaped) token pattern.
        escaped_token_re = re.compile(r"\[REDACTED:([a-zA-Z0-9_\-]+):([a-zA-Z0-9]+)\]")
        scrubbed_html = escaped_token_re.sub(_hl_scrubbed, escaped)
        raw_html = escaped_token_re.sub(_hl_raw, escaped)

        turn_count = 0
        if isinstance(payload, dict):
            for key in ("highlights", "today", "yesterday", "blockers", "files_touched"):
                v = payload.get(key)
                if isinstance(v, list):
                    turn_count += len(v)
        return HTMLResponse(_render(
            "xray.html",
            request=request,
            draft_id=draft_id,
            artifact_type=row.artifact_type,
            status=row.status,
            payload_json=payload_json,
            scrubbed_html=scrubbed_html,
            raw_html=raw_html,
            tokens=len(tokens),
            kind_counts=sorted(kind_counts.items(), key=lambda x: -x[1]),
            payload_bytes=len(payload_json),
            turn_count=turn_count,
        ))

    @r.post("/draft/{draft_id}/approve")
    async def approve_draft(draft_id: str, edited_json: str = Form(default="")):
        # Parse and approve in one guarded block: a malformed edited_json used
        # to escape the handler as an unhandled 500. Bad input now redirects
        # back to the queue with an error marker instead.
        try:
            edited = json.loads(edited_json) if edited_json.strip() else None
            approved = gate.approve(draft_id, edited_payload=edited, source=ApprovalSource.MANUAL)
        except json.JSONDecodeError as exc:
            logger.warning("Invalid edited_json for draft %s: %s", draft_id, exc)
            return RedirectResponse("/?error=invalid_json", status_code=303)
        except Exception as exc:
            logger.exception("Approve failed for draft %s: %s", draft_id, exc)
            return RedirectResponse("/?error=approve_failed", status_code=303)

        # Only schedule the follow-up work once the approval actually landed.
        state.spawn(
            push_to_subscribers(
                approved,
                approved.artifact_type,
                subscriber_registry=subscriber_registry,
                cfg=cfg,
                outbox=outbox,
            ),
            name=f"push_subscribers:{approved.approval_id}",
        )
        if qdrant is not None and llm is not None:
            state.spawn(
                index_in_qdrant(approved, llm=llm, qdrant=qdrant),
                name=f"index_qdrant:{approved.approval_id}",
            )
        return RedirectResponse("/", status_code=303)

    @r.post("/draft/{draft_id}/reject")
    async def reject_draft(draft_id: str):
        try:
            gate.reject(draft_id)
        except Exception as exc:
            logger.error("Reject failed: %s", exc)
        return RedirectResponse("/", status_code=303)

    @r.get("/audit", response_class=HTMLResponse)
    async def audit(request: Request, days: int = 7):
        entries = audit_log.read_recent(days=days)
        return HTMLResponse(_render("audit.html", request=request, entries=entries, days=days))

    return r
