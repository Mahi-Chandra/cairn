# Cairn

Local, inspectable long-term memory layer for AI assistants.

## Requirements

- **PostgreSQL 16** with **pgvector >= 0.8.0** (required for `hnsw.iterative_scan` on filtered multi-user vector search; `docker-compose.yml` uses `pgvector/pgvector:pg16`, which ships pgvector 0.8.7). Startup fails if the installed `vector` extension is missing or older than `0.8.0`.
- **Python 3.12** managed with `uv`.
- **Ollama** (or `LLM_PROVIDER=fake` for offline development and tests).

## MCP Client Configuration

Start Cairn on the default port (`8787`, matching `BASE_URL=http://localhost:8787` in `.env.example`):

```bash
cd server && uv run uvicorn app.main:app --host 127.0.0.1 --port 8787
```

Create a dev API key (defaults to `--max-trust medium`; keys use the `ck_` prefix):

```bash
cd server && uv run python -m scripts.create_key --email you@example.com
```

> **Verification status:** Neither the Cursor nor the Claude Desktop client config snippet below was tested against live Cursor or Claude Desktop apps. The `/mcp` server itself was tested end-to-end against `uvicorn` using the official Python `mcp` SDK client (`ClientSession` + `streamable_http_client`).

### Cursor (`.cursor/mcp.json` or `~/.cursor/mcp.json`, not tested in live Cursor)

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

### Claude Desktop (`claude_desktop_config.json`, `mcp-remote` pattern, not tested in live Claude Desktop)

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
