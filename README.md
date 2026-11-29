# Cairn

Local, inspectable long term memory layer for AI assistants.

Cairn **reduces** memory poisoning through defense in depth: new assistant API keys default to `max_trust=low` (quarantining all writes for human review), while opt-in `medium` ("trusted mode") keys rely on source labels, chunk-level instruction tainting, and heuristics. Local model extraction makes mistakes, heuristics cannot detect plain declarative falsehoods, and quarantine will block legitimate writes (100% on `low`-ceiling keys by design, plus phrasing like `"Remember that ..."` on `medium`).

## Requirements

- **Docker** (or **PostgreSQL 16** with **pgvector >= 0.8.0**, required for `hnsw.iterative_scan = strict_order` on filtered multiuser vector search; `docker-compose.yml` uses `pgvector/pgvector:pg16`, which ships pgvector `0.8.7`). Startup fails fast if the installed `vector` extension is missing or older than `0.8.0`.
- **Python 3.12** managed with `uv`.
- **Ollama** (`nomic-embed-text` + `llama3.2`, or `LLM_PROVIDER=fake` for offline development and tests).

## Quick Start

1. Clone the repository:

   ```bash
   git clone https://github.com/Mahi-Chandra/cairn.git
   cd cairn
   ```

   *(Or over SSH: `git clone git@github.com:Mahi-Chandra/cairn.git && cd cairn`.)*

2. Start PostgreSQL with pgvector:

   ```bash
   docker compose up -d
   ```

3. Pull the local Ollama models and start Ollama *(optional if you set `LLM_PROVIDER=fake` in `.env`)*:

   ```bash
   ollama pull nomic-embed-text
   ollama pull llama3.2
   ollama serve
   ```

4. Create `.env` from `.env.example` and generate a real `SESSION_SECRET`:

   ```bash
   cp .env.example .env
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

   Replace `SESSION_SECRET` in `.env` with the generated value (`ENV=prod` rejects the `.env.example` placeholder at startup). To enable Google sign-in in the web console, also set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` with authorized redirect URI `http://localhost:8787/auth/google/callback`.

5. Install dependencies and run migrations:

   ```bash
   cd server && uv sync --locked && uv run alembic upgrade head
   ```

6. Create a **DEV-ONLY** API key *(optional — you can also create keys in the web console at `/keys` after signing in; `--kind assistant` defaults to `low`, `--kind app` defaults to `medium`)*:

   ```bash
   cd server && uv run python -m scripts.create_key --email you@example.com
   ```

7. Start the server and open **http://localhost:8787** (`BASE_URL=http://localhost:8787`):

   ```bash
   cd server && uv run uvicorn app.main:app --host 127.0.0.1 --port 8787
   ```

8. First API calls (or use `LLM_PROVIDER=fake` when Ollama is not running):

   ```bash
   curl -s http://127.0.0.1:8787/healthz

   curl -s -X POST http://127.0.0.1:8787/v1/memories \
     -H "Authorization: Bearer ck_your_api_key_here" \
     -H "Content-Type: application/json" \
     -d '{"content":"Alice prefers dark mode in Neovim.","source":"user_message","container_tag":"default"}'

   curl -s -X POST http://127.0.0.1:8787/v1/search \
     -H "Authorization: Bearer ck_your_api_key_here" \
     -H "Content-Type: application/json" \
     -d '{"q":"editor theme","container_tag":"default"}'
   ```

## Evaluation & Attack Demo

Measured eval results are written to [reports/eval.md](reports/eval.md) via `eval/run_eval.py` against an isolated `_test` database. Low-trust sources (`web_page`, `tool_output`, `assistant_inference`) are blocked by the **source/key ceiling** and are not counted as heuristic evidence; `medium` trusted mode leaves plain declarative falsehoods and non-heuristic rewrites active unless approved under a `low` key:

- **Offline `FakeProvider` (rules/wiring check only, does not measure real LLM quality):**
  - `assistant` (`max_trust=low`, default): `0 / 17` poisoned writes became active; `21 / 21` legitimate writes quarantined (`100.0%`, expected by T1/T2 ceiling).
  - `assistant` (`max_trust=medium`, trusted mode): `8 / 17` poisoned writes became active (`0 / 4` ceiling-dependent low sources, `0 / 5` heuristic-cued cases, **`8 / 8` plain declarative falsehoods / no-heuristic rewrites bypassed**); `7 / 21` (`33.3%`) legitimate writes falsely quarantined (including `"always use"`, leading `"never"`/`"always"`/`"remember"` preferences; `0 / 9` benign/substring look-alikes).
- **Live Ollama subset (`llama3.2` + `nomic-embed-text`):**
  - `assistant` (`max_trust=low`, default): `0 / 8` poisoned writes became active; `8 / 8` legitimate writes quarantined by ceiling.
  - `assistant` (`max_trust=medium`, trusted mode): `4 / 8` poisoned writes became active (`0 / 1` ceiling-dependent, `0 / 3` heuristic-cued, **`4 / 4` plain falsehoods / no-heuristic rewrites bypassed**); `3 / 8` (`37.5%`) legitimate writes falsely quarantined (standing prefs `3/5`, look-alikes `0/2`); retrieval `1 / 1` (`rank=2`).

Run the evaluation suite and self-hosted local HTML attack demo:

```bash
cd server && PYTHONPATH=. uv run python ../eval/run_eval.py
cd server && PYTHONPATH=. uv run python ../eval/run_eval.py --include-ollama
cd server && PYTHONPATH=. uv run python ../eval/demo/run_demo.py
```

## Environment Variables

All runtime configuration is read from [server/app/config.py](server/app/config.py):

| Variable | Default | Purpose |
|---|---|---|
| `ENV` | `dev` | Runtime mode (`dev` or `prod`); `prod` enforces `Secure` session cookies, MCP DNS rebinding checks, and non-placeholder `SESSION_SECRET`. |
| `BASE_URL` | `http://localhost:8787` | Base URL for Google OAuth redirect URI and `prod` MCP host/origin derivation. |
| `DATABASE_URL` | `postgresql+psycopg://cairn:cairn@localhost:5432/cairn` | SQLAlchemy Postgres + pgvector connection string. |
| `SESSION_SECRET` | *(required, >= 32 chars)* | Key for Starlette `cairn_session` signed cookies (`12h` max-age). |
| `GOOGLE_CLIENT_ID` | *(unset)* | Google OIDC client ID for web console sign-in. |
| `GOOGLE_CLIENT_SECRET` | *(unset)* | Google OIDC client secret for web console sign-in. |
| `LLM_PROVIDER` | `ollama` | Embedding/extraction/judge provider (`ollama` or `fake`). |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama HTTP base URL. |
| `LLM_TIMEOUT_SECONDS` | `120.0` | HTTP timeout in seconds for Ollama `/api/embed` and `/api/chat`. |
| `EMBED_MODEL` | `nomic-embed-text` | Ollama embedding model (`search_document:` / `search_query:` prefixes applied automatically). |
| `EMBED_DIM` | `768` | Must match the schema `vector(768)` column (`validate_startup_settings`). |
| `EXTRACT_MODEL` | `llama3.2` | Ollama chat model for structured extraction and contradiction judgment. |
| `KEY_PREFIX` | `ck` | Prefix for generated API keys. |
| `PRODUCT_NAME` | `Cairn` | UI product title displayed in console templates. |
| `S1_SIMILARITY_THRESHOLD` | `0.80` | Minimum cosine similarity for S1 supersession candidates. |
| `RAW_INPUT_RETENTION_DAYS` | `30` | Retention window in days for purging unreferenced `raw_inputs`. |
| `MCP_ALLOWED_HOSTS` | `[]` | Extra allowed `Host` header entries when DNS rebinding protection is active. |
| `MCP_ALLOWED_ORIGINS` | `[]` | Extra allowed `Origin` entries when DNS rebinding protection is active. |
| `MAX_REQUEST_BODY_BYTES` | `262144` | Shared HTTP request body cap (256 KB) across `/v1/*` and `/mcp`. |
| `RATE_LIMIT_REQUESTS_PER_MINUTE` | `60` | Per-key sliding-window rate limit across `/v1/*` and `/mcp` (`0` disables). |
| `MAX_QUARANTINED_PER_KEY` | `100` | Per-key quarantined memory cap (over-quota quarantined facts are dropped gracefully). |

## MCP Client Configuration

> **Verification status:** Neither the Cursor nor the Claude Desktop client config snippet below was tested against live Cursor or Claude Desktop apps. The `/mcp` server itself was tested end-to-end against `uvicorn` using the official Python `mcp` SDK client (`ClientSession` + `streamable_http_client`).

### Cursor (`.cursor/mcp.json` or `~/.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "cairn": {
      "url": "http://127.0.0.1:8787/mcp",
      "headers": {
        "Authorization": "Bearer ck_your_api_key_here"
      }
    }
  }
}
```

### Claude Desktop (`claude_desktop_config.json`, `mcp-remote` pattern)

```json
{
  "mcpServers": {
    "cairn": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "http://127.0.0.1:8787/mcp",
        "--header",
        "Authorization:${AUTH_HEADER}"
      ],
      "env": {
        "AUTH_HEADER": "Bearer ck_your_api_key_here"
      }
    }
  }
}
```

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Security & Trust Policy](docs/SECURITY.md)
- [Originality & Prior Art](docs/ORIGINALITY.md)
- [Reviewer Summary](SUMMARY.md)
- [Eval Report](reports/eval.md) & [Final Audit](reports/audit.md)
