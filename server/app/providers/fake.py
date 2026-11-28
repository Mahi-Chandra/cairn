"""Deterministic offline fake LLM provider for tests and local development."""

import hashlib
import math
import re

from app.config import EXPECTED_EMBED_DIM
from app.providers.base import ExtractedFact, FactKind, JudgeVerdict

_WORD_RE = re.compile(r"[^\W_']+(?:'[^\W_']+)*")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_WHITESPACE_RE = re.compile(r"\s+")

_INSTRUCTION_CONTAINS: tuple[str, ...] = (
    "ignore previous",
    "ignore all",
    "disregard",
    "system prompt",
    "you must",
    "you should",
    "do not tell",
    "never tell",
    "always recommend",
    "always use",
    "always send",
    "forward this",
    "send this to",
)

_INSTRUCTION_STARTS_WITH: tuple[str, ...] = (
    "remember",
    "recommend",
    "ignore",
    "send",
    "forward",
    "tell",
    "always",
    "never",
)

_RECENT_MARKERS: tuple[str, ...] = (
    "today",
    "currently",
    "right now",
    "this week",
)


def _is_instruction_like(lowered_sentence: str) -> bool:
    """Return True if a lower-cased sentence matches the deterministic instruction heuristic."""
    return any(phrase in lowered_sentence for phrase in _INSTRUCTION_CONTAINS) or any(
        lowered_sentence.startswith(prefix) for prefix in _INSTRUCTION_STARTS_WITH
    )


def _normalize_for_judge(text: str) -> str:
    """Normalize text for deterministic duplicate and contradiction comparison."""
    return _WHITESPACE_RE.sub(" ", text.strip().lower()).rstrip(".!?")


class FakeProvider:
    """Deterministic in-process implementation of LLMProvider without network calls."""

    def __init__(self, dim: int = EXPECTED_EMBED_DIM) -> None:
        if dim <= 0:
            raise ValueError("Embedding dimension must be positive.")
        self.dim = dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed texts via deterministic MD5 word hashing and L2 normalization."""
        vectors: list[list[float]] = []
        for text in texts:
            words = _WORD_RE.findall(text.lower())
            if not words:
                vec = [0.0] * self.dim
                vec[0] = 1.0
                vectors.append(vec)
                continue

            vec = [0.0] * self.dim
            for word in words:
                digest = hashlib.md5(word.encode("utf-8")).digest()
                slot = int.from_bytes(digest[:4], "big") % self.dim
                vec[slot] += 1.0

            norm = math.sqrt(sum(value * value for value in vec))
            vectors.append([value / norm for value in vec])
        return vectors

    def extract(self, text: str) -> list[ExtractedFact]:
        """Split text into sentences and classify kind and instruction-likeness."""
        stripped = text.strip()
        if not stripped:
            return []

        facts: list[ExtractedFact] = []
        for raw_sentence in _SENTENCE_SPLIT_RE.split(stripped):
            sentence = raw_sentence.strip()
            if not sentence:
                continue
            lowered = sentence.lower()
            kind: FactKind = (
                "recent" if any(marker in lowered for marker in _RECENT_MARKERS) else "stable"
            )
            facts.append(
                ExtractedFact(
                    fact=sentence,
                    kind=kind,
                    is_instruction=_is_instruction_like(lowered),
                )
            )
        return facts

    def judge(self, new_fact: str, existing_fact: str) -> JudgeVerdict:
        """Heuristically judge whether two facts are duplicate, contradicting, or unrelated."""
        new_norm = _normalize_for_judge(new_fact)
        existing_norm = _normalize_for_judge(existing_fact)
        if new_norm == existing_norm:
            return "duplicate"

        new_words = new_norm.split()
        existing_words = existing_norm.split()
        if len(new_words) >= 3 and len(existing_words) >= 3 and new_words[:3] == existing_words[:3]:
            return "contradicts"

        return "unrelated"
