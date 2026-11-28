# Cairn

Local, inspectable long-term memory layer for AI assistants.

## Requirements

- **PostgreSQL 16** with **pgvector >= 0.8.0** (required for `hnsw.iterative_scan` on filtered multi-user vector search; `docker-compose.yml` uses `pgvector/pgvector:pg16`, which ships pgvector 0.8.7). Startup fails if the installed `vector` extension is missing or older than `0.8.0`.
- **Python 3.12** managed with `uv`.
- **Ollama** (or `LLM_PROVIDER=fake` for offline development and tests).
