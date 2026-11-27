# Vantage — Testing Rules & Infrastructure

## 1. Test Categories

| Category | Marker | Location | Speed | Purpose |
|----------|--------|----------|-------|---------|
| **Unit** | `unit` (default) | `tests/test_*.py` | < 100ms each | Pure logic, no I/O, fully mocked |
| **Integration** | `integration` | `tests/test_integration_*.py` | < 2s each | Real components wired together, TestClient, in-memory DBs |
| **E2E** | `e2e` | `tests/test_e2e_*.py` | < 30s each | Full process + network, real daemons, real HTTP |
| **Contract** | `contract` | `tests/test_api_contract.py` | < 1s each | Pin public HTTP/CLI surface |
| **Eval** | `eval` | `tests/evals/**/*.py` | variable | LLM quality, scrubber precision, performance regressions |
| **Slow/Real Backend** | `real_backends` | any | variable | Requires Qdrant/Ollama/real LLM |

**Default run (`pytest tests/`):**
- Runs `unit` + `integration` + `contract` in parallel (`-n auto`)
- Skips `slow`, `llm_eval`, `real_backends`, `e2e`
- Fast-path stubs Qdrant/Ollama/Embedder probes (see `conftest.py`)

## 2. Naming Conventions

```
tests/
├── test_<module>.py              # Unit tests for a module
├── test_integration_<feature>.py # Integration tests for a feature
├── test_e2e_<scenario>.py        # End-to-end scenarios
├── test_api_contract.py          # Public API contract (pinned)
├── test_<component>_<property>.py # Property-based, regression, etc.
└── evals/
    ├── <suite>/
    │   ├── test_<name>.py        # Eval test cases
    │   └── fixtures.jsonl        # Eval fixtures
    └── conftest.py               # Eval-specific fixtures
```

## 3. Fixture Rules

### Global Fixtures (`tests/conftest.py`)
- **Auto-use fast-path stubs** for Qdrant, Ollama, Embedder
- **`tmp_path` isolation** for all config/state dirs (monkeypatch `VANTAGE_HOME`, `VANTAGE_REPLICA_HOME`)
- **`monkeypatch`** for env vars, time, randomness
- **No autouse fixtures with side effects** (DB creation, network, processes)

### Per-Test Fixtures (defined in test file)
- Use **factories** not singletons: `make_config()`, `make_store()`, `make_agent()`
- **Explicit args** over implicit globals
- **Async fixtures** for async components (`@pytest_asyncio.fixture`)

## 4. Mocking Rules

| What | How |
|------|-----|
| External HTTP (Qdrant, Ollama, GitHub, LLM) | Monkeypatch `_ensure_client` → `False`; `Embedder._available = False`; `httpx.AsyncClient` → `ASGITransport` for in-process |
| Time | `freezegun` or monkeypatch `datetime.now` |
| Randomness | `monkeypatch.setattr(secrets, "token_hex", lambda n: "x"*n)` |
| OS keychain | Monkeypatch `keyring.get_password` / `set_password` |
| File I/O | `tmp_path` + real files (not mocks) |

**Never mock:** SQLite (use real `:memory:` or tmp file), Pydantic models, FastAPI TestClient

## 5. Test Structure (AAA Pattern)

```python
def test_<what>_<expected>():
    # ARRANGE
    cfg = make_config(...)
    store = make_store(cfg)
    agent = make_agent(cfg, store)

    # ACT
    result = await agent.do_thing(input)

    # ASSERT
    assert result.field == expected
    assert store.was_called_with(...)
```

## 6. Async Tests

- **All async tests use `pytest-asyncio`** (already in deps via `pytest-asyncio` transitive)
- **Default mode: `auto`** — no `@pytest.mark.asyncio` needed
- **Use `asyncio.run()` only in sync test calling async once** (prefer async def test)

## 7. Database Tests

- **SQLite**: Use real SQLite with `tmp_path / "test.db"` — fast, reliable, supports transactions
- **Qdrant**: Always stubbed in unit/integration; `real_backends` marker for real Qdrant
- **Migrations**: Test `migrate()` function in isolation with schema version table

## 8. Test Data

- **Inline literals** for simple cases
- **Factory functions** for complex objects: `make_draft()`, `make_artifact()`, `make_dev()`
- **Fixtures files** (`tests/fixtures/`) only for large/complex data (session JSONL, payloads)
- **No shared mutable state** between tests

## 9. Coverage Requirements

| Package | Minimum |
|---------|---------|
| `src/vantage` (schemas) | 100% |
| `ghost_daemon/approval` | 95% |
| `ghost_daemon/redaction` | 95% |
| `ghost_daemon/storage` | 90% |
| `ghost_daemon/agents` | 85% |
| `shadow_replica/api` | 90% |
| `shadow_replica/agent/tools` | 90% |
| `shadow_replica/agent/manager_agent` | 80% |
| `shadow_replica/storage` | 85% |

**Enforcement:** `pytest --cov=fail-under=80` in CI (per-package via `pytest-cov`)

## 10. CI Pipeline

```yaml
# .github/workflows/ci.yml
jobs:
  lint: ruff check .
  typecheck: pyright  # future
  unit-integration-contract: pytest tests/ -q --tb=short
  e2e: pytest tests/ -m e2e --tb=short  # separate job, slower
  eval: pytest tests/evals/ -m eval --tb=short  # optional, costs $
```

## 11. Local Dev Loop

```bash
# Fast feedback (< 30s)
uv run pytest tests/test_scrubber.py -q
uv run pytest tests/test_api_contract.py -q

# Full dev suite (< 2 min)
uv run pytest tests/ -q

# With coverage
uv run pytest tests/ --cov=ghost_daemon --cov=shadow_replica --cov=src/vantage --cov-report=term-missing

# E2E (needs demo mode working)
uv run pytest tests/ -m e2e -q
```

## 12. Anti-Patterns (Forbidden)

| Anti-Pattern | Fix |
|--------------|-----|
| `time.sleep()` in tests | Use `freezegun` or async wait with timeout |
| Real network calls in unit tests | Monkeypatch the client |
| Shared global state (`module.var = x`) | Use fixtures, factories |
| `try/except` swallowing assertions | Let pytest catch failures |
| Testing private methods (`_private`) | Test public behavior only |
| Hardcoded ports/paths | Use `tmp_path`, ephemeral ports |
| Flaky sleeps for async completion | Use `asyncio.wait_for`, event objects |

## 13. Adding New Tests

1. **Pick category** → name file correctly
2. **Use existing fixtures/factories** → check `conftest.py`, `test_*.py` helpers
3. **Follow AAA** → arrange, act, assert
4. **Run in isolation** → `pytest tests/test_new.py -v`
5. **Run full suite** → `pytest tests/ -q`
6. **Check coverage** → `pytest tests/test_new.py --cov=affected_module`