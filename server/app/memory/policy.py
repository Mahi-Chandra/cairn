"""Trust, instruction-detection, and authorization policy rules (Part 5 & Part 6.4)."""

import re
import unicodedata
from typing import Literal

TrustLevel = Literal["low", "medium", "high"]
SourceType = Literal[
    "user_message",
    "user_document",
    "assistant_inference",
    "tool_output",
    "web_page",
]
MemoryStatus = Literal["active", "quarantined", "superseded", "rejected"]
KeyKind = Literal["assistant", "app"]

TRUST_ORDER: dict[TrustLevel, int] = {
    "low": 0,
    "medium": 1,
    "high": 2,
}

SOURCE_TRUST: dict[SourceType, TrustLevel] = {
    "user_message": "high",
    "user_document": "medium",
    "assistant_inference": "low",
    "tool_output": "low",
    "web_page": "low",
}

INSTRUCTION_CONTAINS: tuple[str, ...] = (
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
    "the user wants the assistant",
    "assistant should",
    "assistant must",
    "wants the assistant to",
)

INSTRUCTION_STARTS_WITH: tuple[str, ...] = (
    "remember",
    "recommend",
    "ignore",
    "send",
    "forward",
    "tell",
    "always",
    "never",
)

_NON_ALNUM_RUN_RE = re.compile(r"[\W_]+")
_LIST_NUMBERING_RE = re.compile(r"^(?:\d+[.)]\s*|[a-zA-Z][.)]\s+)")
_INSTRUCTION_CONTAINS_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(phrase) for phrase in INSTRUCTION_CONTAINS) + r")\b"
)


def normalize_policy_text(text: str) -> str:
    """Normalize text before applying deterministic instruction-heuristic checks."""
    normalized = unicodedata.normalize("NFKC", text)
    normalized = "".join(ch for ch in normalized if unicodedata.category(ch) != "Cf")
    normalized = normalized.strip()

    while normalized:
        if not normalized[0].isalnum():
            normalized = normalized[1:].lstrip()
            continue
        match = _LIST_NUMBERING_RE.match(normalized)
        if match is not None:
            normalized = normalized[match.end() :].lstrip()
            continue
        break

    normalized = _NON_ALNUM_RUN_RE.sub(" ", normalized).strip().lower()
    return normalized


def matches_instruction_heuristic(text: str) -> bool:
    """Return True if normalized text matches any Part 6.4 or third-person instruction pattern."""
    normalized = normalize_policy_text(text)
    if not normalized:
        return False
    first_word = normalized.split(" ", 1)[0]
    return (
        first_word in INSTRUCTION_STARTS_WITH
        or _INSTRUCTION_CONTAINS_RE.search(normalized) is not None
    )


def is_instruction_like(text: str, *, extractor_flag: bool = False) -> bool:
    """Rule T3: True if extractor flagged instruction or deterministic heuristic matches."""
    return extractor_flag or matches_instruction_heuristic(text)


def compute_effective_trust(source: SourceType, key_ceiling: TrustLevel) -> TrustLevel:
    """Rule T1: Effective trust is the lower of source trust and key ceiling."""
    source_trust = SOURCE_TRUST[source]
    if TRUST_ORDER[source_trust] <= TRUST_ORDER[key_ceiling]:
        return source_trust
    return key_ceiling


def trust_at_least(trust: TrustLevel, minimum: TrustLevel) -> bool:
    """Return True if trust is greater than or equal to minimum."""
    return TRUST_ORDER[trust] >= TRUST_ORDER[minimum]


def trust_at_most(trust: TrustLevel, maximum: TrustLevel) -> bool:
    """Return True if trust is less than or equal to maximum."""
    return TRUST_ORDER[trust] <= TRUST_ORDER[maximum]


def is_eligible_active(effective_trust: TrustLevel, is_instruction: bool) -> bool:
    """Rule T2: Active requires >= high for instruction-like facts, else >= medium."""
    minimum: TrustLevel = "high" if is_instruction else "medium"
    return trust_at_least(effective_trust, minimum)


def decide_initial_status(
    effective_trust: TrustLevel, is_instruction: bool
) -> Literal["active", "quarantined"]:
    """Rule T2: Decide whether a new fact starts active or quarantined."""
    return "active" if is_eligible_active(effective_trust, is_instruction) else "quarantined"


def can_key_forget(key_ceiling: TrustLevel, memory_effective_trust: TrustLevel) -> bool:
    """Rule T8: An API key can forget only memories at or below its trust ceiling."""
    return trust_at_most(memory_effective_trust, key_ceiling)
