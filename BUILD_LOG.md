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
