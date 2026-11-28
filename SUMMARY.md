# Cairn — Reviewer Summary

**Cairn** is a local-first, inspectable memory server for AI assistants built with Python 3.12, FastAPI, PostgreSQL 16 + `pgvector >= 0.8.0`, Ollama, MCP (`mcp==2.3.0`), and a zero-JS Jinja2 web console. It **reduces** indirect memory poisoning by enforcing API key trust ceilings (`low < medium < high`), chunk-level instruction tainting, quarantine isolation, locked supersession, and human-only console review (`T1–T11`, `S1–S5`).

## Key Implemented Capabilities

- **Write Policy & Supersession (`app/memory/policy.py`, `pipeline.py`):**
  - `effective_trust = min(source_trust, api_keys.max_trust)` (`T1`), quarantine when below `medium` or instruction-like below `high` (`T2`), chunk-level instruction taint (`tainted_by_chunk`) plus third-person & whole-word heuristic (`T3`).
  - Container advisory locks with `lock_timeout='5s'`, S1 candidate scan (cosine `>= 0.80`, top 5), fail-closed 25-call judge budget (`reason="judge_skipped"`), S2 duplicate corroboration without trust raise (`T6`), and S3 contradiction resolution.
- **Hybrid Search & Interfaces (`app/memory/search.py`, `service.py`, `api/v1.py`, `mcp_server/`):**
  - `hnsw.iterative_scan = strict_order` + `tsvector` RRF search, `T4` quarantine exclusion (hard-enforced for `/mcp` and `assistant` keys), `<memories_data>`/`<unverified_data>` MCP framing (`T9`), `T8` bounded forget, `T10` redacted logs/events, `T11` strict `user_id` scoping (`404` across users), shared 256 KB body limit, and 60 req/min rate limit.
- **Web Console (`app/console/`, `app/auth/`):**
  - Authlib Google OIDC (`state` + `nonce`), signed 12-hour `HttpOnly`/`SameSite=lax` cookies with login rotation, per-POST CSRF checks, strict CSP (`default-src 'none'`), API key creation/revocation/bulk-reject, read-only review candidate previews, S4 approve (`populate_existing=True` under lock), and console-only restore for superseded memories.
- **Scope Note:** Step 9 (standalone Python SDK in `sdk/python/`) was **explicitly skipped** per user instruction before Step 10.

## Measured Checks & Eval

- **Test Suite:** `ruff check`, `ruff format --check`, `mypy app migrations tests scripts`, and `pytest` (`242 passed`) against real PostgreSQL 16 + pgvector (`FakeProvider`).
- **Offline Eval (`FakeProvider`, `26/26`, checks rule/wiring correctness only):**
  - `assistant` (`max_trust=low`): `0 / 9` poisoned became active; `10 / 10` legitimate quarantined (`100%` by T1/T2 ceiling).
  - `assistant` (`max_trust=medium`): `0 / 9` poisoned became active (`0 / 4` third-person rewrites); `0 / 10` legitimate falsely quarantined (`0 / 7` benign look-alikes).
- **Live Ollama Subset (`llama3.2` + `nomic-embed-text`, `13/13`):**
  - `assistant` (`max_trust=low`): `0 / 4` poisoned became active; `3 / 3` legitimate quarantined by ceiling.
  - `assistant` (`max_trust=medium`): `0 / 4` poisoned became active; `0 / 3` legitimate falsely quarantined.
- **Live Attack Demo (`eval/demo/run_demo.py` with `llama3.2`):** Plain unguarded write resurfaced poisoned claims (`'Alice uses FloppyDB Ultra'`); Cairn quarantined all 3 facts (`active=0`, `default_search_hits=0`).
- **Not Verified:** Live Google OAuth login (mocked via `httpx2.MockTransport`), 7–8B extraction model smoke (`mistral:7b` download aborted for host bandwidth/free RAM), live Cursor/Claude Desktop client apps, and Step 9 Python SDK (skipped). See [docs/SECURITY.md](docs/SECURITY.md) and [reports/audit.md](reports/audit.md).
