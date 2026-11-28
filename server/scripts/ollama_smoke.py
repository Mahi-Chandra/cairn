"""Standalone Ollama smoke check. Prints counts, verdicts, and pair cosines only."""

import math
import sys

from app.config import get_settings
from app.providers.base import ProviderError
from app.providers.ollama import OllamaProvider

_SIMILARITY_PAIRS: tuple[tuple[str, str, str], ...] = (
    (
        "paraphrase",
        "User prefers dark mode in text editors.",
        "User likes using dark theme in code editors.",
    ),
    (
        "contradiction",
        "User lives in Berlin.",
        "User lives in Tokyo.",
    ),
    (
        "unrelated",
        "User drinks black coffee every morning.",
        "Project backend runs on PostgreSQL 16.",
    ),
    (
        "short_vs_long",
        "User uses Python 3.12.",
        "User builds backend services in Python 3.12 with strict type checking and pytest.",
    ),
)


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    norm_a = math.sqrt(sum(val * val for val in vec_a))
    norm_b = math.sqrt(sum(val * val for val in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    dot = sum(val_a * val_b for val_a, val_b in zip(vec_a, vec_b, strict=True))
    return dot / (norm_a * norm_b)


def main() -> int:
    """Run embed, extract, judge, and document-pair similarity checks against Ollama."""
    settings = get_settings()
    provider = OllamaProvider(
        base_url=settings.OLLAMA_BASE_URL,
        embed_model=settings.EMBED_MODEL,
        extract_model=settings.EXTRACT_MODEL,
        embed_dim=settings.EMBED_DIM,
    )
    pair_scores: list[tuple[str, float]] = []
    try:
        embeddings = provider.embed(
            ["User prefers dark mode in text editors."],
            task="search_document",
        )
        facts = provider.extract("Alice lives in Berlin and uses Python 3.12.")
        verdict = provider.judge("User uses light mode.", "User uses dark mode.")
        flat_pair_texts = [
            text for _label, first, second in _SIMILARITY_PAIRS for text in (first, second)
        ]
        pair_vecs = provider.embed(flat_pair_texts, task="search_document")
        for idx, (label, _first, _second) in enumerate(_SIMILARITY_PAIRS):
            score = _cosine_similarity(pair_vecs[2 * idx], pair_vecs[2 * idx + 1])
            pair_scores.append((label, score))
    except ProviderError as exc:
        print(f"error code={exc.code}")
        return 1
    finally:
        provider.close()

    dim = len(embeddings[0]) if embeddings else 0
    print(f"embed_count={len(embeddings)} dim={dim}")
    print(f"extract_count={len(facts)}")
    print(f"judge_verdict={verdict}")
    for label, score in pair_scores:
        print(f"cosine_{label}={score:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
