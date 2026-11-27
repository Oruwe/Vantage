"""Developer roster: list, activity, timeline, pairing, add/remove."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from shadow_replica.api.deps import UIState, _extract_summary, _require_manager


def _decode_pairing_code(code: str) -> dict | None:
    """Decode a base64url(json) pairing blob produced by `vantage-ghost pair`."""
    import base64
    import json as _json

    s = code.strip().replace("\n", "").replace(" ", "")
    # Accept both plain base64 and base64url, with or without padding.
    s = s.replace("-", "+").replace("_", "/")
    pad = (-len(s)) % 4
    if pad:
        s += "=" * pad
    try:
        raw = base64.b64decode(s, validate=False)
        obj = _json.loads(raw.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    required = ("developer_id", "token")
    if not all(k in obj for k in required):
        return None
    return {
        "developer_id": str(obj.get("developer_id", "")),
        "name": str(obj.get("name", "")),
        "token": str(obj.get("token", "")),
        "subscriber_id": str(obj.get("subscriber_id", "")),
        "receive_url": str(obj.get("receive_url", "")),
        "github_login": str(obj.get("github_login", "")),
    }


def make_router(state: UIState) -> APIRouter:
    r = APIRouter(tags=["developers"])
    store, hub, cfg = state.store, state.hub, state.cfg

    @r.get("/developers")
    async def get_developers(request: Request):
        _require_manager(request, cfg.manager_token)
        dev_ids = store.list_developers()
        online = set(hub.online_developer_ids())
        dev_name_map = {d.developer_id: d.name for d in cfg.trusted_devs}
        result = []
        seen = set()
        for dev_id in dev_ids:
            seen.add(dev_id)
            rows = store.list_for_developer(dev_id, limit=1000)
            channel_counts: dict[str, int] = {}
            for row in rows:
                channel_counts[row.channel] = channel_counts.get(row.channel, 0) + 1
            result.append({
                "developer_id": dev_id,
                "name": dev_name_map.get(dev_id, dev_id),
                "is_online": dev_id in online,
                "last_received_at": rows[0].received_at if rows else None,
                "artifact_count": len(rows),
                "recent_channels": list(dict.fromkeys(row.channel for row in rows[:20]))[:5],
                "channel_counts": channel_counts,
            })
        for dev in cfg.trusted_devs:
            if dev.developer_id not in seen:
                result.append({
                    "developer_id": dev.developer_id,
                    "name": dev.name,
                    "is_online": dev.developer_id in online,
                    "last_received_at": None,
                    "artifact_count": 0,
                    "recent_channels": [],
                    "channel_counts": {},
                })
        return JSONResponse(result)

    @r.get("/activity")
    async def get_activity(request: Request, limit: int = 30):
        _require_manager(request, cfg.manager_token)
        dev_name_map = {d.developer_id: d.name for d in cfg.trusted_devs}
        rows = store.list_all(limit=limit)
        items = []
        for row in rows:
            try:
                payload = json.loads(row.payload_json)
            except Exception:
                payload = {}
            items.append({
                "developer_id": row.developer_id,
                "developer_name": dev_name_map.get(row.developer_id, row.developer_id),
                "approval_id": row.approval_id,
                "artifact_type": row.artifact_type,
                "channel": row.channel,
                "received_at": row.received_at,
                "summary": _extract_summary(row.channel, payload),
            })
        return JSONResponse(items)

    @r.get("/timeline/{developer_id}")
    async def get_timeline(
        request: Request,
        developer_id: str,
        channel: str | None = None,
        limit: int = 50,
    ):
        _require_manager(request, cfg.manager_token)
        dev_name_map = {d.developer_id: d.name for d in cfg.trusted_devs}
        online = set(hub.online_developer_ids())
        rows = store.list_for_developer(developer_id, channel=channel, limit=limit)
        items = []
        for row in rows:
            try:
                payload = json.loads(row.payload_json)
            except Exception:
                payload = {}
            items.append({
                "approval_id": row.approval_id,
                "artifact_type": row.artifact_type,
                "channel": row.channel,
                "received_at": row.received_at,
                "approved_at": row.approved_at,
                "summary": _extract_summary(row.channel, payload),
                "payload": payload,
            })
        return JSONResponse({
            "developer_id": developer_id,
            "developer_name": dev_name_map.get(developer_id, developer_id),
            "is_online": developer_id in online,
            "items": items,
        })

    @r.post("/pair/decode")
    async def decode_pairing(request: Request):
        """Preview what a pairing code contains before confirming add."""
        _require_manager(request, cfg.manager_token)
        try:
            data = await request.json()
        except Exception:
            raise HTTPException(400, "Invalid JSON")
        code = (data.get("pairing_code") or "").strip()
        if not code:
            raise HTTPException(400, "pairing_code required")
        parsed = _decode_pairing_code(code)
        if parsed is None:
            raise HTTPException(400, "Could not decode pairing code")
        return JSONResponse(parsed)

    @r.post("/developers/add")
    async def add_developer(request: Request):
        """Add or update a trusted developer. Accepts a pairing code OR raw fields.

        Both the receive router and the WebSocket endpoint read `cfg.trusted_devs`
        by reference, so appending here takes effect immediately — no restart.
        """
        _require_manager(request, cfg.manager_token)
        try:
            data = await request.json()
        except Exception:
            raise HTTPException(400, "Invalid JSON")

        pairing_code = (data.get("pairing_code") or "").strip()
        if pairing_code:
            parsed = _decode_pairing_code(pairing_code)
            if parsed is None:
                raise HTTPException(400, "Could not decode pairing code")
            developer_id = parsed.get("developer_id", "")
            name = (data.get("name") or parsed.get("name") or "").strip()
            token = parsed.get("token", "")
            subscriber_id = parsed.get("subscriber_id", "")
            github_login = (data.get("github_login") or parsed.get("github_login") or "").strip()
        else:
            developer_id = (data.get("developer_id") or "").strip()
            name = (data.get("name") or developer_id).strip()
            token = (data.get("token") or "").strip()
            subscriber_id = (data.get("subscriber_id") or "").strip()
            github_login = (data.get("github_login") or "").strip()

        if not developer_id:
            raise HTTPException(400, "developer_id is required")
        if not token or not token.startswith("vsub_"):
            raise HTTPException(400, "A valid vsub_… token is required")
        if not name:
            name = developer_id

        from shadow_replica.config import TrustedDev, add_trusted_dev

        add_trusted_dev(
            developer_id=developer_id,
            name=name,
            token_value=token,
            subscriber_id=subscriber_id,
            github_login=github_login,
        )

        # Mutate the live list so running routers accept this dev immediately.
        existing = next((d for d in cfg.trusted_devs if d.developer_id == developer_id), None)
        if existing is not None:
            existing.name = name
            existing.token_value = token
            if subscriber_id:
                existing.subscriber_id = subscriber_id
            if github_login:
                existing.github_login = github_login
        else:
            cfg.trusted_devs.append(TrustedDev(
                developer_id=developer_id,
                name=name,
                token_value=token,
                subscriber_id=subscriber_id,
                github_login=github_login,
            ))

        # Retroactively claim any GitHub events that arrived before this dev was paired.
        reassigned = 0
        if github_login:
            reassigned = store.reassign_developer_id(f"unmapped:{github_login}", developer_id)

        return JSONResponse({
            "ok": True,
            "developer_id": developer_id,
            "name": name,
            "subscriber_id": subscriber_id,
            "github_login": github_login,
            "reassigned_artifacts": reassigned,
        })

    @r.delete("/developers/{developer_id}")
    async def remove_developer(request: Request, developer_id: str):
        """Remove a trusted developer. Their stored artifacts are kept."""
        _require_manager(request, cfg.manager_token)
        before = len(cfg.trusted_devs)
        cfg.trusted_devs[:] = [d for d in cfg.trusted_devs if d.developer_id != developer_id]
        if len(cfg.trusted_devs) == before:
            raise HTTPException(404, "Developer not found")

        # Persist by rewriting the TOML (reuse the shared writer).
        from shadow_replica.config import _write, _replica_config_dir
        _write(cfg, Path(_replica_config_dir()) / "replica.toml")

        return JSONResponse({"ok": True, "developer_id": developer_id})

    return r
