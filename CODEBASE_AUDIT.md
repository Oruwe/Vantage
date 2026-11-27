# Vantage — Complete Codebase Audit

*Generated: 2026-11-26 | 729 tests passing | Ruff clean*

---

## 1. Repository Structure

```
C:\oruwe\Ganni\Vantage\
├── packages/
│   ├── employer-voice/          # Team lead CLI (replica client)
│   ├── ghost-daemon/            # Local developer daemon
│   └── shadow-replica/          # Manager service (central dashboard)
├── src/vantage/                 # Shared schemas (Pydantic models)
├── tests/                       # 729 tests (unit + integration + evals)
└── docs/                        # Documentation
```

### Package Sizes (source lines)

| Package | Python Files | Total LOC | Largest Files |
|---------|--------------|-----------|---------------|
| **ghost-daemon** | 52 | ~200k | `__main__.py` (38k), `daemon.py` (17k), `subscribers/registry.py` (9k) |
| **shadow-replica** | 44 | ~200k | `manager_agent.py` (39k), `tools.py` (29k), `github_webhook.py` (28k) |
| **employer-voice** | 6 | ~26k | `cli.py` (9k), `replica_client.py` (9k) |
| **shared (vantage)** | 2 | ~21k | `schemas.py` (17k) |
| **tests** | 65 | ~350k | `test_employer_voice.py` (28k), `test_manager_agent_phase4.py` (20k) |

---

## 2. Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         DEVELOPER MACHINE (Ghost Daemon)                    │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐   │
│  │  Watchers    │  │   Agents     │  │  Approval    │  │   Storage    │   │
│  │ • git_hook   │  │ • commit     │  │  Gate        │  │ • SQLite     │   │
│  │ • session_tail│  │ • digest    │  │  (pending/   │  │ • Qdrant     │   │
│  │ • project_map│  │ • pr_agent   │  │   approved)  │  │ • Scrubber   │   │
│  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘   │
│         │                 │                 │                 │            │
│         └─────────────────┴─────────────────┴─────────────────┘            │
│                           │                                                │
│                    ┌──────▼──────┐                                        │
│                    │  Local UI   │  (FastAPI on 127.0.0.1:7474)          │
│                    │  /drafts    │  → approve/reject/edit/X-Ray          │
│                    │  /privacy   │  → scrubber stats, edit rates         │
│                    │  /flow      │  → flow-state heatmap                 │
│                    └──────┬──────┘                                        │
└──────────────────────────┼────────────────────────────────────────────────┘
                           │ HTTPS + HMAC + Timestamp (replay protection)
                           ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                         MANAGER SERVICE (Shadow Replica)                    │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐   │
│  │  Receive     │  │   Dashboard  │  │   Manager    │  │   Wiretap    │   │
│  │  /v1/receive │  │  /ui/api/*   │  │  Agent       │  │  (event bus) │   │
│  │  /v1/timeline│  │  /static/*   │  │  (tools +    │  │              │   │
│  │  /v1/probe   │  │              │  │   SSE chat)  │  │              │   │
│  └──────────────┘  └──────────────┘  └──────────────┘  └──────────────┘   │
│         │                 │                 │                 │            │
│         └─────────────────┴─────────────────┴─────────────────┘            │
│                           │                                                │
│                    ┌──────▼──────┐                                        │
│                    │   Qdrant    │  (vector store for search/history)    │
│                    └─────────────┘                                        │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Data Flow Pipelines

### 3.1 Developer → Local Draft (Ghost Daemon)

```
Git commit / Claude session / Terminal activity
        │
        ▼
┌───────────────────┐
│   Watchers        │  (git_hook, session_tail, project_map)
│   • on_commit     │
│   • on_session    │
└───────┬───────────┘
        │ raw text + context
        ▼
┌───────────────────┐
│   Agents          │  (commit_agent, digest_agent, pr_agent, etc.)
│   • LLM analysis  │
│   • structure JSON│
└───────┬───────────┘
        │ DraftPayload
        ▼
┌───────────────────┐
│   Scrubber        │  (redaction/scrubber.py - 15+ secret types)
│   • detect        │
│   • redact        │
│   • log hits      │
└───────┬───────────┘
        │ RedactedDraft
        ▼
┌───────────────────┐
│   Approval Gate   │  (approval/gate.py)
│   • persist draft │
│   • queue pending │
└───────┬───────────┘
        ▼
┌───────────────────┐
│   Local UI        │  (ui/routes/drafts.py → /draft/{id})
│   • human review  │
│   • keyboard nav  │  (j/k, a/r/e/x, g d/g a)
└───────────────────┘
```

### 3.2 Approve → Push → Replica (Cross-Machine)

```
Local UI: POST /draft/{id}/approve
        │
        ▼
┌───────────────────┐
│   Approve         │  (gate.approve → ApprovedPayload)
│   • sign + stamp  │
└───────┬───────────┘
        │
        ▼ (fire-and-forget, tracked in app.state._background_tasks)
┌───────────────────┐
│   Push to Subs    │  (transport/push.py)
│   • HMAC sign     │
│   • X-Vantage-Timestamp (replay window ±300s)
│   • POST /v1/receive
└───────┬───────────┘
        │ HTTPS
        ▼
┌───────────────────┐
│   Replica Receive │  (api/receive.py)
│   • verify sig    │
│   • check timestamp│
│   • dedupe by approval_id
│   • store in Qdrant
│   • fire notifications
└───────┬───────────┘
        ▼
┌───────────────────┐
│   Dashboard       │  (static/index.html + app.js)
│   • Overview      │
│   • Insights      │
│   • Activity      │
│   • Performance   │
└───────────────────┘
```

### 3.3 Manager Agent Chat (SSE Streaming)

```
Browser → POST /ui/api/chat/stream (SSE)
        │
        ▼
┌───────────────────┐
│   Manager Agent   │  (agent/manager_agent.py)
│   • tool calling  │
│   • requires_confirmation for dangerous tools
│   • pauses on probe_live / ask_dev
└───────┬───────────┘
        │ SSE chunks: started → tool_call → tool_result → message_delta → done
        ▼
┌───────────────────┐
│   Pending Approval│  (in-memory, keyed by manager_token_hash)
│   • GET /ui/api/chat/pending/{id}
│   • POST /ui/api/chat/approve {approved: bool}
└───────┬───────────┘
        │ resume_after_approval → continues agent loop
        ▼
┌───────────────────┐
│   Conversation    │  (agent/chat_memory.py - SQLite)
│   • per-manager isolation (hash of vsm_ token)
│   • 50 turns / 10 convos cap
└───────────────────┘
```

---

## 4. Security Model

| Layer | Mechanism | Purpose |
|-------|-----------|---------|
| **Transport** | HTTPS only (dev can opt-in to HTTP with `--allow-insecure-http`) | Encrypt tokens + artifacts in transit |
| **Auth (Dev→Replica)** | Bearer `vsub_` + HMAC-SHA256(body, token) + `X-Vantage-Timestamp` (±5 min) | Replay protection + integrity |
| **Auth (Manager→Replica)** | Bearer `vsm_` (manager token) | Admin routes only |
| **Auth (Local UI)** | Host header guard + Origin check (CSRF) + localhost bind | DNS rebinding / CSRF protection |
| **Secrets** | Scrubber redacts 15+ types before any artifact leaves machine | Zero-trust local-first |
| **Tokens** | `vsub_` (subscriber) vs `vsm_` (manager) — never interchangeable | Token separation |
| **Rate Limits** | slowapi: 200/min + 20/sec (replica), 100/min + 10/sec (local) | DoS protection |

---

## 5. Key Components Deep Dive

### 5.1 Ghost Daemon (`packages/ghost-daemon`)

| Module | Responsibility | Key Classes/Functions |
|--------|----------------|----------------------|
| `__main__.py` | CLI entry (Typer) | 19 commands + 5 sub-groups |
| `daemon.py` | Orchestrates all agents/watchers | `GhostDaemon.run()` |
| `agents/*.py` | 7 specialized agents | `*Agent.generate()` → `DraftPayload` |
| `approval/gate.py` | Draft lifecycle | `submit/approve/reject/list_pending` |
| `approval/policy.py` | Per-subscriber sharing rules | `load_policy/save_policy` |
| `storage/sqlite_store.py` | Drafts + few-shot edits | `DigestDraftRow` (SQLModel) |
| `storage/qdrant_store.py` | Vector embeddings | `QdrantStore.upsert/search` |
| `storage/outbox.py` | Retry queue for failed pushes | `enqueue/flush` |
| `insights/scrubber_hits.py` | Dev-facing scrubber stats | `record_context/record_override` |
| `insights/edit_store.py` | Edit rate tracking | `edits_by_type_in_window` |
| `insights/flow_state.py` | Flow-state heatmap | `FlowAnalyzer.snapshot()` |
| `insights/collision_poller.py` | Cross-manager collision radar | Polls `/v1/collisions/for-me` |
| `transport/push.py` | Signed artifact delivery | `push_body()` with HMAC + timestamp |
| `transport/ws_client.py` | Live probe WebSocket | `ProbeClient` + reconnection |
| `ui/local_app.py` | Local approval UI (FastAPI) | `build_app()` — 6 route modules |
| `ui/local_guard.py` | Host/Origin validation | `install_local_guard()` |
| `watchers/git_hook.py` | Post-commit hook | `install()` → `.git/hooks/post-commit` |
| `watchers/session_tail.py` | Tails Claude/Codex JSONL | Real-time session ingestion |
| `crypto.py` | Field encryption (age/NACL) | `encrypt_field/decrypt_field` |

### 5.2 Shadow Replica (`packages/shadow-replica`)

| Module | Responsibility | Key Classes/Functions |
|--------|----------------|----------------------|
| `app.py` | FastAPI factory | `build_app(cfg)` — 8 routers + middleware |
| `agent/manager_agent.py` | Tool-calling LLM agent | `ManagerAgent.run_turn/run_turn_stream` |
| `agent/tools.py` | 12 tools (search, probe, github, etc.) | `@tool` decorated functions |
| `agent/chat_memory.py` | Per-manager conversation DB | `ChatMemory` (SQLite + migrations) |
| `agent/subscriber_agent.py` | Dev-facing query agent | `SubscriberAgent.run_async` |
| `api/receive.py` | `POST /v1/receive` | `verify_request` + dedupe + store |
| `api/timeline.py` | `GET /v1/timeline/{dev}` | Dev's artifact history |
| `api/probe.py` | `POST /v1/probe` | Live probe handshake |
| `api/dashboard.py` | `GET /v1/dashboard` | Aggregated team view |
| `api/ui_api.py` | `GET /ui/api/*` (manager dashboard) | Thin aggregator → 7 sub-routers |
| `api/github_webhook.py` | `POST /v1/github/webhook` | PR/review/push ingestion |
| `api/wiretap.py` | `GET /ui/api/wiretap/*` | SSE event stream |
| `collision/semantic.py` | Semantic collision detection | `SemanticCollisionDetector` |
| `collision/detector.py` | File-path collision detection | `CollisionDetector` |
| `initiatives/clusterer.py` | Initiative clustering | `cluster_recent()` (HDBSCAN-like) |
| `storage/received_store.py` | Qdrant-backed artifact store | `ReceivedStore` (save/search/list) |
| `auth/token_verify.py` | HMAC + timestamp verification | `verify_request()` |
| `connections/ws_hub.py` | WebSocket hub | `WSHub.probe/converse/broadcast` |
| `observability/http_metrics.py` | Prometheus middleware | `MetricsMiddleware` |
| `resilience/fallback.py` | Offline fallback generation | `generate_fallback()` |
| `notify/notifier.py` | Slack/email notifications | `dispatch_all()` |

### 5.3 Employer Voice (`packages/employer-voice`)

| Module | Responsibility |
|--------|----------------|
| `cli.py` | Manager CLI (`ev digest`, `ev ask`, `ev brief`) |
| `replica_client.py` | HTTP client for replica APIs |
| `session.py` | Local conversation persistence |

### 5.4 Shared Schemas (`src/vantage/schemas.py`)

**17k lines** — All Pydantic models for wire compatibility:

| Category | Models |
|----------|--------|
| **Artifacts** | `WeeklyDigest`, `CommitReport`, `Standup`, `PRDraft`, `QuickNote`, `BugResolution`, `GitHubEvent`, `LiveProbe` |
| **Envelopes** | `DraftPayload`, `ApprovedPayload`, `SubscriberIdentity` |
| **Agent** | `ChatConversation`, `ChatTurn`, `ToolUse`, `ToolResult` |
| **Auth** | `Channel` enum, `ApprovalSource`, `ProbeRequest` |
| **Collisions** | `CollisionItem`, `CollisionBundle` |
| **Initiatives** | `Initiative`, `InitiativeCluster` |
| **Config** | `ReplicaConfig`, `Config`, `TrustedDev`, `WatchedRepo` |

---

## 6. Test Coverage

| Test File | Focus | Tests |
|-----------|-------|-------|
| `test_api_contract.py` | Route table pinning (replica + ghost) | 43 |
| `test_manager_agent*.py` | Agent tools, SSE, approval flow | ~120 |
| `test_ghost_local_guard.py` | Host/Origin/CSRF | 12 |
| `test_receive_hardening.py` | HMAC, timestamp, dedupe | 8 |
| `test_push_outbox_integration.py` | Retry + dedupe e2e | 12 |
| `test_semantic_collisions.py` | Collision detection | 15 |
| `test_initiative_clusterer.py` | Clustering logic | 10 |
| `test_edit_rate_trend.py` | Privacy metrics | 12 |
| `test_privacy_overrides.py` | Scrubber false-positives | 8 |
| `test_integration_shadow_replica.py` | Full pipeline e2e | 18 |
| `test_demo_mode.py` | Demo scenario | 6 |
| `test_*_agent.py` | Individual agent logic | ~40 |

**Total: 729 tests, 4 skipped** — All pass in serial (`-n 0`), flaky in parallel on Windows due to SQLite file locking (known, not production-relevant).

---

## 7. Configuration

### Ghost Daemon (`~/.vantage/config.toml`)
```toml
developer_id = "uuid"
display_name = ""
session_dirs = ["~/.claude/projects", "~/.codex/sessions"]
log_level = "INFO"
[llm] provider = "groq", model = "openai/gpt-oss-120b", api_key_env = "GROQ_API_KEY"
[embeddings] provider = "ollama", model = "nomic-embed-text", endpoint = "http://localhost:11434"
[ui] bind_address = "127.0.0.1", port = 7474
[audit] enabled = true, retention_days = 30
[qdrant] url = "http://localhost:6333", enabled = true
[github] token_env = "GITHUB_TOKEN", repo = ""
[schedule] standup = "", digest = ""
```

### Replica (`~/.vantage-replica/replica.toml`)
```toml
replica_id = "uuid"
bind_host = "0.0.0.0"
bind_port = 7475
manager_token = "vsm_..."  # generated on first run
[[trusted_devs]]
developer_id = "alice"
name = "Alice"
token_value = "vsub_..."
subscriber_id = "sub_..."
github_login = "alicegh"
[[watched_repos]]
slug = "owner/repo"
secret = "whsec_..."
```

---

## 8. Known Issues / Technical Debt

| Issue | Severity | Location |
|-------|----------|----------|
| Windows parallel test flakiness (SQLite lock) | Low | `tests/test_manager_agent_phase4.py` |
| No SSL cert generation for replica | Medium | `shadow-replica` — `--ssl-keyfile` not implemented |
| Migrations framework exists but no v2+ migrations written | Low | `storage/migrations.py` in both packages |
| No database backup/restore CLI | Low | — |
| `manager_agent.py` is 39k lines (could split tools) | Medium | `packages/shadow-replica/src/shadow_replica/agent/` |
| Dashboard JS is 147k lines (single file) | Medium | `packages/shadow-replica/src/shadow_replica/static/app.js` |
| No OpenAPI spec generation for external consumers | Low | — |
| Some agents lack retry/backoff on LLM failures | Low | `agents/*.py` |

---

## 9. Deployment Checklist

- [ ] Qdrant running (`docker run -p 6333:6333 qdrant/qdrant`)
- [ ] Ollama running with `nomic-embed-text` (`ollama pull nomic-embed-text`)
- [ ] Ghost: `GROQ_API_KEY` set for agents
- [ ] Replica: `ANTHROPIC_API_KEY` set for manager agent
- [ ] Replica: `manager_token` generated (auto on first run)
- [ ] Ghost: `vantage-ghost pair https://replica:7475` → paste code in dashboard
- [ ] Ghost: `vantage-ghost hook install` in each git repo
- [ ] Ghost: `vantage-ghost run` (daemon + local UI)
- [ ] Replica: `shadow-replica` (dashboard on :7475)

---

## 10. File Index (Quick Reference)

### Ghost Daemon Entry Points
- `packages/ghost-daemon/src/ghost_daemon/__main__.py` — CLI (Typer)
- `packages/ghost-daemon/src/ghost_daemon/daemon.py` — `GhostDaemon` orchestrator
- `packages/ghost-daemon/src/ghost_daemon/ui/local_app.py` — Local UI factory

### Replica Entry Points
- `packages/shadow-replica/src/shadow_replica/app.py` — `build_app(cfg)` FastAPI factory
- `packages/shadow-replica/src/shadow_replica/__main__.py` — `shadow-replica` CLI

### Shared Schemas
- `src/vantage/schemas.py` — All Pydantic models (single source of truth)

### Config
- `packages/ghost-daemon/src/ghost_daemon/config.py` — `Config` + `load()`
- `packages/shadow-replica/src/shadow_replica/config.py` — `ReplicaConfig` + `load()`

### Storage
- `packages/ghost-daemon/src/ghost_daemon/storage/sqlite_store.py` — Drafts + edits
- `packages/ghost-daemon/src/ghost_daemon/storage/qdrant_store.py` — Vectors
- `packages/shadow-replica/src/shadow_replica/storage/received_store.py` — Received artifacts

### Agents
- `packages/ghost-daemon/src/ghost_daemon/agents/*.py` — 7 local agents
- `packages/shadow-replica/src/shadow_replica/agent/manager_agent.py` — Manager agent
- `packages/shadow-replica/src/shadow_replica/agent/tools.py` — 12 tools

### UI
- `packages/ghost-daemon/src/ghost_daemon/ui/templates/*.html` — Local UI (Jinja2)
- `packages/shadow-replica/src/shadow_replica/static/index.html` — Dashboard shell
- `packages/shadow-replica/src/shadow_replica/static/app.js` — Dashboard SPA (147k)
- `packages/shadow-replica/src/shadow_replica/static/app.css` — Dashboard styles (77k)

---

*End of Audit*