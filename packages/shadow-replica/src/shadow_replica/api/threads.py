"""Engineering-thread grouping.

Shared by the ``/ui/api/threads`` route and the manager agent's tools, so it
lives outside the router module to avoid an import cycle.
"""
from __future__ import annotations

import json as _json
from datetime import datetime, timezone


def build_threads(rows, dev_name_map: dict, period_start, limit: int) -> list[dict]:
    """Group artifacts by (branch, commit_sha). An artifact is included if it
    has one or both; those with neither are skipped. Threading rule:
        - commit_sha prefix (first 10 chars) OR branch is the join key
        - artifacts with only a branch join the thread that already has that branch
        - the thread's primary label is the latest github_event's title or the
          latest commit_report's message or the branch itself
    """

    def _ts(row) -> datetime | None:
        s = getattr(row, "received_at", "") or ""
        if not s:
            return None
        try:
            s2 = s.replace("Z", "+00:00") if s.endswith("Z") else s
            dt = datetime.fromisoformat(s2)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            return None

    # (sha_key, branch) → list of items. We'll later merge on branch.
    threads: dict[str, dict] = {}
    sha_to_key: dict[str, str] = {}
    branch_to_key: dict[str, str] = {}

    def _thread_key(sha: str, branch: str) -> str:
        if sha:
            sha_short = sha[:10]
            if sha_short in sha_to_key:
                return sha_to_key[sha_short]
            if branch and branch in branch_to_key:
                sha_to_key[sha_short] = branch_to_key[branch]
                return branch_to_key[branch]
            key = f"sha:{sha_short}"
            sha_to_key[sha_short] = key
            if branch:
                branch_to_key[branch] = key
            return key
        if branch:
            if branch in branch_to_key:
                return branch_to_key[branch]
            key = f"br:{branch}"
            branch_to_key[branch] = key
            return key
        return ""

    for row in rows:
        ts = _ts(row)
        if ts is None or ts < period_start:
            continue
        atype = getattr(row, "artifact_type", "")
        if atype not in ("github_event", "commit_report", "pr_draft"):
            continue
        try:
            payload = _json.loads(getattr(row, "payload_json", "") or "{}")
        except Exception:
            continue

        branch = (payload.get("branch") or "").strip()
        sha = (payload.get("commit_sha") or payload.get("head_sha") or "").strip()
        key = _thread_key(sha, branch)
        if not key:
            continue

        t = threads.setdefault(key, {
            "thread_key": key,
            "branch": branch,
            "commit_sha": sha,
            "repos": set(),
            "contributors": set(),
            "artifact_types": set(),
            "items": [],
            "latest_at": None,
        })
        # Preserve the first non-empty values; let later entries fill blanks.
        if branch and not t["branch"]:
            t["branch"] = branch
        if sha and not t["commit_sha"]:
            t["commit_sha"] = sha
        repo = payload.get("repo") or ""
        if repo:
            t["repos"].add(repo)
        t["contributors"].add(getattr(row, "developer_id", ""))
        t["artifact_types"].add(atype)
        t["items"].append({
            "approval_id": getattr(row, "approval_id", ""),
            "developer_id": getattr(row, "developer_id", ""),
            "developer_name": dev_name_map.get(getattr(row, "developer_id", ""), getattr(row, "developer_id", "")),
            "artifact_type": atype,
            "channel": getattr(row, "channel", atype),
            "received_at": getattr(row, "received_at", ""),
            "summary": payload.get("summary") or payload.get("title") or payload.get("author_msg") or "",
            "url": payload.get("url", ""),
            "pr_number": payload.get("pr_number"),
            "followup_summary": payload.get("followup_summary", ""),
            "followup_status": payload.get("followup_status", ""),
        })
        if t["latest_at"] is None or ts > t["latest_at"]:
            t["latest_at"] = ts

    out = []
    for t in threads.values():
        if not t["items"]:
            continue
        t["items"].sort(key=lambda it: it["received_at"], reverse=True)
        label = thread_label(t)
        out.append({
            "thread_key": t["thread_key"],
            "label": label,
            "branch": t["branch"],
            "commit_sha": t["commit_sha"],
            "repos": sorted(t["repos"]),
            "contributors": sorted(t["contributors"]),
            "artifact_types": sorted(t["artifact_types"]),
            "latest_at": t["latest_at"].isoformat() if t["latest_at"] else "",
            "items": t["items"],
        })
    out.sort(key=lambda th: th["latest_at"], reverse=True)
    return out[:limit]


def thread_label(t: dict) -> str:
    # Prefer the newest github_event or commit_report summary; fall back to branch.
    best_github = ""
    best_commit = ""
    for it in sorted(t["items"], key=lambda i: i["received_at"], reverse=True):
        if it["artifact_type"] == "github_event" and it["summary"] and not best_github:
            best_github = it["summary"]
        elif it["artifact_type"] == "commit_report" and it["summary"] and not best_commit:
            best_commit = it["summary"]
    if best_github:
        return best_github[:140]
    if best_commit:
        return best_commit[:140]
    if t["branch"]:
        return f"branch · {t['branch']}"
    return t["thread_key"]
