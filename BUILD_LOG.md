# Build Log

Chronological record of build steps, verifications, and outcomes for Cairn.

## Step 0 — Scaffold
- **Date:** 2026-11-28
- **Branch:** `app-build`
- **Sub-agents:** 0A (Repo), 0B (Project), 0C (Rules)
- **Built:** Repo config (`.gitignore`, `.env.example`, `docker-compose.yml`, `BUILD_LOG.md`, `DECISIONS.md`), Python 3.12 `uv` project in `server/` with `Settings`, startup `EMBED_DIM == 768` check, and `GET /healthz`, plus `AGENTS.md` containing Parts 0, 5, 13, 15, and 16 verbatim.
- **Verified:** `pgvector/pgvector:pg16` Compose container healthy (`vector 0.8.7` available), `ruff check`, `ruff format --check`, `mypy app`, `EMBED_DIM != 768` startup failure, missing `SESSION_SECRET` rejection, and `/healthz` returning `200 {"status": "ok"}`.

## Step 1 — Database
- **Date:** 2026-11-28
- **Branch:** `app-build`
- **Sub-agents:** 1A (Models), 1B (Migration), 1C (Tests)
- **Built:** Pre-Step 1 fixes (`127.0.0.1:5432`, `name: cairn`, prod placeholder `SESSION_SECRET` check), sync SQLAlchemy engine/session/base (`app/db.py`), all five ORM models (`app/models.py`), Alembic configuration and hand-written `0001_initial_schema.py` migration (`pgvector` extension, generated `tsvector`, `Vector(768)`, `CHECK` constraints, HNSW and GIN indexes), and schema/migration tests (`tests/conftest.py`, `tests/test_schema.py`).
- **Verified:** `alembic upgrade head` -> `alembic downgrade base` -> `alembic upgrade head` on `cairn`, `cairn_test`, and `cairn_test_migration`; `ruff check`, `ruff format --check`, `mypy app migrations tests`, and `pytest -v` (`6 passed`).

## Step 2 — Providers
- **Date:** 2026-11-28
- **Branch:** `app-build`
- **Sub-agents:** 2A (Base and Fake), 2B (Ollama), 2C (Tests)
- **Built:** Pre-Step 2 fixes (`truncate_all_tables` DB-name guard, hard-coded `Vector(768)` in `0001_initial_schema.py`, removed `assert idx >= 0`), `LLMProvider` protocol, extraction/judge Pydantic schemas, `LLMUnavailableError`/`ExtractionFailedError`, deterministic `FakeProvider` (MD5 word hashing + Part 6.4 heuristic), `OllamaProvider` (sync `httpx`, `/api/embed` + `/api/chat` structured output with `options.temperature=0` and 1 retry), `get_provider` factory, and `respx`/unit tests.
- **Verified:** `ruff check`, `ruff format --check`, `mypy app migrations tests`, and `pytest -v` (`52 passed`, zero live Ollama network calls).

## Step 3 — Policy and Keys
- **Date:** 2026-11-28
- **Branch:** `app-build`
- **Sub-agents:** 3A (Policy), 3B (Keys and Errors), 3C (Tests)
- **Built:** Pre-Step 3 fixes (`from None` error sanitization, 404 pull hint, Unicode `FakeProvider` tokenizer, cached singleton provider closed at app shutdown, `scripts/ollama_smoke.py`), trust policy module (`app/memory/policy.py` with T1/T2/T3/T8 and NFKC/zero-width/bullet/quote normalization shared with `FakeProvider`), error envelope handlers (`app/errors.py`), API key generation/hashing/bearer auth (`app/auth/keys.py`), FastAPI dependencies (`app/deps.py`), and comprehensive policy/auth tests (`tests/test_policy.py`, `tests/test_keys.py`).
- **Verified:** `ruff check`, `ruff format --check`, `mypy app migrations tests scripts`, and `pytest -q` (`160 passed`).

## Step 4 — Write Path
- **Date:** 2026-11-28
- **Branch:** `app-build`
- **Sub-agents:** 4A (Schemas), 4B (Pipeline and Service), 4C (Tests)
- **Built:** Pre-Step 4 fixes (`hide_parameters=True` on all engines, catch-all 500 `internal_error` handler + `uvicorn.error` log filter, expanded `normalize_policy_text` for leading symbols/numbering and punctuation runs, `disable_existing_loggers=False` in Alembic `env.py`), write-path Pydantic schemas (`app/memory/schemas.py`), ingestion/chunking/advisory-lock/S1–S3 supersession pipeline (`app/memory/pipeline.py`), memory service (`app/memory/service.py`), and write-path/concurrency/trust tests (`tests/test_write_path.py`).
- **Verified:** `ruff check`, `ruff format --check`, `mypy app migrations tests scripts`, and `pytest -q` (`188 passed` against real Compose PostgreSQL + pgvector).

## Step 5 — Read Path
- **Date:** 2026-11-28
- **Branch:** `app-build`
- **Sub-agents:** 5A (Search), 5B (Profile), 5C (Tests)
- **Built:** Pre-Step 5 fixes (`forget_as_key`/`forget_as_console`, `AddMemoryResult.truncated`, short-circuit first duplicate in `resolve_and_store_active_fact`, `low_effective_trust` reason precedence, mid-batch `judge` rollback & `0.80`/`0.79` boundary tests), hybrid pgvector + tsvector RRF search (`app/memory/search.py`) with `SET LOCAL hnsw.iterative_scan = strict_order` and `nomic-embed-text` task prefixes (`prepare_embed_texts`), search/profile schemas (`app/memory/schemas.py`), `search_memories`/`get_profile` service functions (`app/memory/service.py`), and search/profile/scoping/HNSW tests (`tests/test_search.py`).
- **Verified:** `EXPLAIN` multi-user HNSW test (`0` rows without `iterative_scan` vs `50` rows with `strict_order`), `ruff check`, `ruff format --check`, `mypy app migrations tests scripts`, and `pytest -q` (`198 passed`).

## Step 6 — MCP Server
- **Date:** 2026-11-28
- **Branch:** `app-build`
- **Sub-agents:** 6A (Server), 6B (Tests)
- **Built:** Pre-Step 6 fixes (single-column HNSW ordering for planner compliance + `EXPLAIN` proof, `MAX_QUERY_CHARS=2000` 413 check, startup `pgvector >= 0.8.0` check + `README.md`, `LLMProvider.embed(..., task=...)` encapsulation without `startswith` skip, `ProfileMemoryItem.is_instruction`, synthetic cosine pairs in `scripts/ollama_smoke.py`), Streamable HTTP JSON MCP server using `mcp==2.3.0` `MCPServer` mounted at `/mcp` (`app/mcp_server/server.py`, `app/mcp_server/auth.py`, `app/main.py`) with `MCPBearerAuthMiddleware` (401 before tool dispatch), four tools (`add_memory`, `search_memories` without `include_unverified`, `get_profile`, `forget_memory`), `<memories_data>` / separate `<unverified_data>` (count-only for instruction-like quarantined facts), fixed `ToolError` strings, dev-only `scripts/create_key.py`, and MCP HTTP/security tests (`tests/test_mcp.py`).
- **Verified:** `ruff check`, `ruff format --check`, `mypy app migrations tests scripts`, `pytest -q` (`210 passed`), and live `scripts/ollama_smoke.py` against local `ollama` (`nomic-embed-text` + `llama3.2`).

## Step 7 — REST API
- **Date:** 2026-11-28
- **Branch:** `app-build`
- **Sub-agents:** Pre-Step 7 Fixes (`1910f94`), 7A (`28decf1`, `1fbb0ab`), 7B (`0d5c2ab`)
- **Built:** Pre-Step 7 MCP hardening (`source` tool description, `--max-trust medium` default, single-line/`Cf` escaping, auth tx release, sanitized ValidationError in `CairnMCPServer`, `ENV`-gated DNS rebinding protection, `README.md`/`step-6.md` `ck_` + port `8787` snippet fixes, `S1_SIMILARITY_THRESHOLD` config, live `uvicorn` + official `mcp` SDK client test, extended 8-pair judge + injected extract smoke check, `mcp` PyPI maintainers in `DECISIONS.md`), REST `/v1/*` routes (`app/api/v1.py`) on shared `memory.service`, 256 KB ASGI body limit (`RequestBodyLimitMiddleware`) covering REST + `/mcp`, `WWW-Authenticate: Bearer` on all 401s, per-key sliding-window rate limiter (`app/auth/rate_limit.py`), per-key quarantined-fact quota (`MAX_QUARANTINED_PER_KEY`), REST auth tx release (`app/deps.py`), cursor-paginated `list_memories` & `get_memory_detail`, redacted structured `app.request` logging (`app/main.py`), and REST API test suite (`tests/test_api.py`).
- **Verified:** `ruff check`, `ruff format --check`, `mypy app migrations tests scripts`, `pytest -q` (`223 passed`), and live `scripts/ollama_smoke.py` (8 judge pairs + injected extract) against `nomic-embed-text` + `llama3.2`.
