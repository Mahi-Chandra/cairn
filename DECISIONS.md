# Decisions

Architectural and tooling decisions made during the Cairn build.

## Step 0 — Initial Locked Decisions
- **Database & Vector Store**: PostgreSQL 16 with `pgvector` (`0.8.7` extension available) via Docker Compose service `db` (`pgvector/pgvector:pg16`) exposed on port `5432`, using database/user/password `cairn` and named volume `pgdata`.
- **Database Driver & URL**: `postgresql+psycopg://cairn:cairn@localhost:5432/cairn`.
- **Default LLM / Embedding Configuration**: Local Ollama provider (`http://localhost:11434`) with `nomic-embed-text` (`EMBED_DIM=768`) for embeddings and `llama3.2` for extraction.
- **Product & API Key Defaults**: `PRODUCT_NAME=Cairn`, `KEY_PREFIX=ck`, local dev server base URL `http://localhost:8787`.
- **Server Project & Lockfile Location**: Python 3.12 (`server/.python-version`), `server/pyproject.toml`, and `server/uv.lock` live under `server/` using PEP 735 `[dependency-groups]` (`dev`) for `pytest`, `respx`, `ruff`, and `mypy`.
- **`pydantic-settings` Dependency**: Added `pydantic-settings` (`2.16.3`) alongside `pydantic>=2` as required by Part 3 for `BaseSettings` / `SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")`. Calling `get_settings()` inside `create_app()` enforces `SESSION_SECRET` (min 32 chars) at import/boot, and `lifespan` validates `EMBED_DIM == 768`.
- **ASGI Server (`uvicorn[standard]`)**: Selected `uvicorn[standard]` (`0.55.0`) rather than bare `uvicorn` for `uvloop`/`httptools` support in development and production.
- **Sync SQLAlchemy (`2.1.9`)**: Installed `sqlalchemy>=2.0` (`2.1.9`) without `[asyncio]` (`greenlet` is not installed). This matches Part 15's sync route handlers and sync SQLAlchemy sessions requirement.
- **Empty Optional Google OAuth Vars**: `.env.example` leaves `GOOGLE_CLIENT_ID=` and `GOOGLE_CLIENT_SECRET=` blank, which `pydantic-settings` parses as `""` unless ignored; OAuth readiness checks in Step 8 should treat empty strings as unconfigured (`bool(id and secret)`).

## Pre-Step 1 Fixes
- **Localhost Postgres Binding**: Bound the Compose `db` port to `127.0.0.1:5432:5432` in `docker-compose.yml` so PostgreSQL is not exposed on external network interfaces.
- **Compose Project Name**: Set `name: cairn` in `docker-compose.yml` so the Compose network, volume, and container names are stable and independent of the parent workspace directory name.
- **Prod Placeholder Secret Rejection**: Added a `@model_validator(mode="after")` on `Settings` in `server/app/config.py` that rejects the `.env.example` placeholder `SESSION_SECRET` when `ENV=prod`, and added a one-line `secrets.token_urlsafe(32)` generator command in `.env.example`.
