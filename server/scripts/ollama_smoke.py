"""Manual smoke script against a live Ollama instance.

Run from ``server/``:
    uv run python scripts/ollama_smoke.py

Prints only counts and verdicts, never input or extracted fact text (T10).
"""

import sys

from app.config import get_settings
from app.providers.base import ProviderError
from app.providers.ollama import OllamaProvider


def main() -> int:
    """Run one real embed, extract, and judge call against Ollama."""
    settings = get_settings()
    provider = OllamaProvider(
        base_url=settings.OLLAMA_BASE_URL,
        embed_model=settings.EMBED_MODEL,
        extract_model=settings.EXTRACT_MODEL,
        embed_dim=settings.EMBED_DIM,
    )
    try:
        embeddings = provider.embed(["User prefers dark mode in text editors."])
        facts = provider.extract("Alice lives in Berlin and uses Python 3.12.")
        verdict = provider.judge("User uses light mode.", "User uses dark mode.")
    except ProviderError as exc:
        print(f"error code={exc.code}")
        return 1
    finally:
        provider.close()

    dim = len(embeddings[0]) if embeddings else 0
    print(f"embed_count={len(embeddings)} dim={dim}")
    print(f"extract_count={len(facts)}")
    print(f"judge_verdict={verdict}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
