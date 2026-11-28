"""Memory ingestion, chunking, advisory locking, and S1-S3 supersession pipeline."""

import hashlib
import re
import uuid
from datetime import UTC, datetime
from typing import Literal, cast

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.auth.keys import Principal
from app.config import get_settings
from app.errors import InvalidRequestError, TooLargeError
from app.memory.policy import (
    SOURCE_TRUST,
    TRUST_ORDER,
    SourceType,
    TrustLevel,
    compute_effective_trust,
    decide_initial_status,
    is_instruction_like,
    matches_instruction_heuristic,
)
from app.memory.schemas import (
    CONTAINER_TAG_RE,
    MAX_CHUNK_CHARS,
    MAX_CONTENT_CHARS,
    MAX_FACT_CHARS,
    MAX_FACTS_PER_ADD,
    MAX_JUDGE_CALLS_PER_ADD,
    AddCounts,
    AddMemoryResult,
    CreatedMemoryItem,
)
from app.models import Memory, MemoryEvent, RawInput
from app.providers.base import ExtractedFact, ExtractionFailedError, FactKind, LLMProvider

SUPERSESSION_DISTANCE_TOLERANCE = 1e-6
SUPERSESSION_CANDIDATE_LIMIT = 5
_BLANK_LINE_SPLIT_RE = re.compile(r"\r?\n\s*\r?\n")


def _pack_units(units: list[str], separator: str, max_chunk_chars: int) -> list[str]:
    """Greedily join non-empty units with separator without exceeding max_chunk_chars."""
    packed: list[str] = []
    current = ""
    for unit in units:
        if not unit:
            continue
        if not current:
            current = unit
            continue
        candidate_len = len(current) + len(separator) + len(unit)
        if candidate_len <= max_chunk_chars:
            current = f"{current}{separator}{unit}"
        else:
            packed.append(current)
            current = unit
    if current:
        packed.append(current)
    return packed


def _split_long_line(line: str, max_chunk_chars: int) -> list[str]:
    """Split a single oversized line on whitespace and, if needed, hard character slices."""
    words = line.split()
    pieces: list[str] = []
    for word in words:
        if len(word) <= max_chunk_chars:
            pieces.append(word)
        else:
            for start in range(0, len(word), max_chunk_chars):
                pieces.append(word[start : start + max_chunk_chars])
    return _pack_units(pieces, " ", max_chunk_chars)


def _split_oversized_paragraph(paragraph: str, max_chunk_chars: int) -> list[str]:
    """Split a paragraph exceeding max_chunk_chars on newlines, whitespace, and char slices."""
    line_units: list[str] = []
    for raw_line in paragraph.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if len(line) <= max_chunk_chars:
            line_units.append(line)
        else:
            line_units.extend(_split_long_line(line, max_chunk_chars))
    return _pack_units(line_units, "\n", max_chunk_chars)


def chunk_content(content: str, max_chunk_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """Split content on blank lines and pack into 1..max_chunk_chars character chunks."""
    if max_chunk_chars <= 0:
        raise ValueError("max_chunk_chars must be positive.")

    stripped = content.strip()
    if not stripped:
        return []

    units: list[str] = []
    for raw_paragraph in _BLANK_LINE_SPLIT_RE.split(stripped):
        paragraph = raw_paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) <= max_chunk_chars:
            units.append(paragraph)
        else:
            units.extend(_split_oversized_paragraph(paragraph, max_chunk_chars))

    return _pack_units(units, "\n\n", max_chunk_chars)


def _advisory_lock_key(user_id: uuid.UUID, container_tag: str) -> int:
    """Compute a deterministic signed 64-bit integer advisory lock key for (user, container)."""
    digest = hashlib.sha256(f"{user_id}:{container_tag}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def acquire_container_lock(db: Session, user_id: uuid.UUID, container_tag: str) -> None:
    """Acquire a PostgreSQL transaction-scoped advisory lock for (user_id, container_tag)."""
    lock_key = _advisory_lock_key(user_id, container_tag)
    db.execute(text("SELECT pg_advisory_xact_lock(:lock_key)"), {"lock_key": lock_key})


def _has_quarantine_quota(
    db: Session,
    *,
    user_id: uuid.UUID,
    created_by_key_id: uuid.UUID | None,
) -> bool:
    """Return True if created_by_key_id is below MAX_QUARANTINED_PER_KEY, False when full."""
    if created_by_key_id is None:
        return True
    max_quarantined = get_settings().MAX_QUARANTINED_PER_KEY
    current_count = db.execute(
        select(func.count(Memory.id)).where(
            Memory.user_id == user_id,
            Memory.created_by_key_id == created_by_key_id,
            Memory.status == "quarantined",
        )
    ).scalar_one()
    return int(current_count) < max_quarantined


def find_supersession_candidates(
    db: Session,
    user_id: uuid.UUID,
    container_tag: str,
    embedding: list[float],
    *,
    exclude_memory_id: uuid.UUID | None = None,
    similarity_threshold: float | None = None,
) -> list[Memory]:
    """Rule S1 & T11: Return up to 5 active same-user/container memories meeting S1 threshold."""
    threshold = (
        similarity_threshold
        if similarity_threshold is not None
        else get_settings().S1_SIMILARITY_THRESHOLD
    )
    max_cosine_distance = max(0.0, (1.0 - threshold) + SUPERSESSION_DISTANCE_TOLERANCE)
    distance = Memory.embedding.cosine_distance(embedding)
    stmt = (
        select(Memory)
        .where(
            Memory.user_id == user_id,
            Memory.container_tag == container_tag,
            Memory.status == "active",
            distance <= max_cosine_distance,
        )
        .order_by(distance.asc())
        .limit(SUPERSESSION_CANDIDATE_LIMIT)
    )
    if exclude_memory_id is not None:
        stmt = stmt.where(Memory.id != exclude_memory_id)
    return list(db.execute(stmt).scalars().all())


def resolve_and_store_active_fact(
    db: Session,
    *,
    provider: LLMProvider,
    user_id: uuid.UUID,
    container_tag: str,
    fact: str,
    kind: FactKind,
    embedding: list[float],
    source: SourceType,
    declared_trust: TrustLevel,
    effective_trust: TrustLevel,
    is_instruction: bool,
    actor: str,
    raw_input_id: uuid.UUID | None = None,
    created_by_key_id: uuid.UUID | None = None,
    respect_trust_comparison: bool = True,
    exclude_memory_id: uuid.UUID | None = None,
    existing_memory: Memory | None = None,
    tainted_by_chunk: bool = False,
    judge_budget: list[int] | None = None,
    stats: dict[str, int] | None = None,
) -> tuple[Memory | None, Literal["active", "quarantined", "duplicate", "quarantine_dropped"]]:
    """Run S1-S3 supersession/dedup for an eligible-active fact and persist rows/events."""
    candidates = find_supersession_candidates(
        db,
        user_id=user_id,
        container_tag=container_tag,
        embedding=embedding,
        exclude_memory_id=exclude_memory_id,
    )

    duplicate_candidate: Memory | None = None
    contradicting_candidates: list[Memory] = []
    skipped_judging = False
    for candidate in candidates:
        if judge_budget is not None and judge_budget[0] <= 0:
            skipped_judging = True
            break
        if judge_budget is not None:
            judge_budget[0] -= 1
        verdict = provider.judge(fact, candidate.fact)
        if verdict == "duplicate":
            duplicate_candidate = candidate
            break
        if verdict == "contradicts":
            contradicting_candidates.append(candidate)

    now = datetime.now(UTC)

    # S2 & T6: Duplicate takes precedence; corroborate closest active match without raising trust.
    if duplicate_candidate is not None:
        duplicate_candidate.corroboration_count += 1
        duplicate_candidate.updated_at = now
        corrob_detail: dict[str, object] = {
            "source": source,
            "effective_trust": effective_trust,
        }
        if tainted_by_chunk:
            corrob_detail["tainted_by_chunk"] = True
        db.add(
            MemoryEvent(
                user_id=user_id,
                memory_id=duplicate_candidate.id,
                event="corroborated",
                actor=actor,
                detail=corrob_detail,
            )
        )
        if existing_memory is not None:
            existing_memory.status = "superseded"
            existing_memory.superseded_by = duplicate_candidate.id
            existing_memory.approved_at = now
            existing_memory.approved_by_user = True
            existing_memory.updated_at = now
            db.add(
                MemoryEvent(
                    user_id=user_id,
                    memory_id=existing_memory.id,
                    event="approved",
                    actor=actor,
                    detail={
                        "outcome": "duplicate",
                        "superseded_by": str(duplicate_candidate.id),
                    },
                )
            )
        db.flush()
        return None, "duplicate"

    # Fail closed if S1 candidates existed but judge budget ran out before full judgement.
    if skipped_judging:
        if stats is not None:
            stats["judge_skipped"] = stats.get("judge_skipped", 0) + 1
        if existing_memory is not None:
            return existing_memory, "quarantined"
        if not _has_quarantine_quota(
            db,
            user_id=user_id,
            created_by_key_id=created_by_key_id,
        ):
            return None, "quarantine_dropped"
        skipped_mem = Memory(
            user_id=user_id,
            container_tag=container_tag,
            fact=fact,
            kind=kind,
            embedding=embedding,
            source=source,
            declared_trust=declared_trust,
            effective_trust=effective_trust,
            is_instruction=is_instruction,
            status="quarantined",
            raw_input_id=raw_input_id,
            created_by_key_id=created_by_key_id,
        )
        db.add(skipped_mem)
        db.flush()
        skipped_detail: dict[str, object] = {
            "reason": "judge_skipped",
            "source": source,
            "declared_trust": declared_trust,
            "effective_trust": effective_trust,
            "is_instruction": is_instruction,
        }
        if tainted_by_chunk:
            skipped_detail["tainted_by_chunk"] = True
        db.add(
            MemoryEvent(
                user_id=user_id,
                memory_id=skipped_mem.id,
                event="quarantined",
                actor=actor,
                detail=skipped_detail,
            )
        )
        db.flush()
        return skipped_mem, "quarantined"

    # S3: Contradictions either quarantine lower-trust new fact or supersede all contradictions.
    if contradicting_candidates:
        has_higher_trust_existing = any(
            TRUST_ORDER[cast(TrustLevel, cand.effective_trust)] > TRUST_ORDER[effective_trust]
            for cand in contradicting_candidates
        )
        conflict_detail: dict[str, object] = {
            "reason": "lower_trust_contradiction",
            "source": source,
            "declared_trust": declared_trust,
            "effective_trust": effective_trust,
            "is_instruction": is_instruction,
            "conflicting_memory_ids": [str(cand.id) for cand in contradicting_candidates],
        }
        if tainted_by_chunk:
            conflict_detail["tainted_by_chunk"] = True
        if respect_trust_comparison and has_higher_trust_existing:
            if not _has_quarantine_quota(
                db,
                user_id=user_id,
                created_by_key_id=created_by_key_id,
            ):
                return None, "quarantine_dropped"
            quarantined_mem = Memory(
                user_id=user_id,
                container_tag=container_tag,
                fact=fact,
                kind=kind,
                embedding=embedding,
                source=source,
                declared_trust=declared_trust,
                effective_trust=effective_trust,
                is_instruction=is_instruction,
                status="quarantined",
                raw_input_id=raw_input_id,
                created_by_key_id=created_by_key_id,
            )
            db.add(quarantined_mem)
            db.flush()
            db.add(
                MemoryEvent(
                    user_id=user_id,
                    memory_id=quarantined_mem.id,
                    event="quarantined",
                    actor=actor,
                    detail=conflict_detail,
                )
            )
            db.flush()
            return quarantined_mem, "quarantined"

        if existing_memory is not None:
            active_mem = existing_memory
            active_mem.status = "active"
            active_mem.approved_at = now
            active_mem.approved_by_user = True
            active_mem.updated_at = now
        else:
            active_mem = Memory(
                user_id=user_id,
                container_tag=container_tag,
                fact=fact,
                kind=kind,
                embedding=embedding,
                source=source,
                declared_trust=declared_trust,
                effective_trust=effective_trust,
                is_instruction=is_instruction,
                status="active",
                raw_input_id=raw_input_id,
                created_by_key_id=created_by_key_id,
            )
            db.add(active_mem)
            db.flush()

        for cand in contradicting_candidates:
            cand.status = "superseded"
            cand.superseded_by = active_mem.id
            cand.updated_at = now
            db.add(
                MemoryEvent(
                    user_id=user_id,
                    memory_id=cand.id,
                    event="superseded",
                    actor=actor,
                    detail={"superseded_by": str(active_mem.id)},
                )
            )

        created_conflict_detail: dict[str, object] = {
            "source": source,
            "declared_trust": declared_trust,
            "effective_trust": effective_trust,
            "is_instruction": is_instruction,
            "superseded_count": len(contradicting_candidates),
        }
        if tainted_by_chunk:
            created_conflict_detail["tainted_by_chunk"] = True
        db.add(
            MemoryEvent(
                user_id=user_id,
                memory_id=active_mem.id,
                event="approved" if existing_memory is not None else "created",
                actor=actor,
                detail=created_conflict_detail,
            )
        )
        db.flush()
        return active_mem, "active"

    # Unrelated or no candidates: promote existing approved memory or insert active memory.
    if existing_memory is not None:
        new_mem = existing_memory
        new_mem.status = "active"
        new_mem.approved_at = now
        new_mem.approved_by_user = True
        new_mem.updated_at = now
    else:
        new_mem = Memory(
            user_id=user_id,
            container_tag=container_tag,
            fact=fact,
            kind=kind,
            embedding=embedding,
            source=source,
            declared_trust=declared_trust,
            effective_trust=effective_trust,
            is_instruction=is_instruction,
            status="active",
            raw_input_id=raw_input_id,
            created_by_key_id=created_by_key_id,
        )
        db.add(new_mem)
        db.flush()
    created_detail: dict[str, object] = {
        "source": source,
        "declared_trust": declared_trust,
        "effective_trust": effective_trust,
        "is_instruction": is_instruction,
        "superseded_count": 0,
    }
    if tainted_by_chunk:
        created_detail["tainted_by_chunk"] = True
    db.add(
        MemoryEvent(
            user_id=user_id,
            memory_id=new_mem.id,
            event="approved" if existing_memory is not None else "created",
            actor=actor,
            detail=created_detail,
        )
    )
    db.flush()
    return new_mem, "active"


def _validate_ingest_inputs(content: str, container_tag: str, source: str) -> None:
    """Validate content, container_tag, and source before persisting raw_inputs."""
    if not content or not content.strip():
        raise InvalidRequestError("content must not be empty or whitespace only.")
    if len(content) > MAX_CONTENT_CHARS:
        raise TooLargeError(f"content exceeds maximum length of {MAX_CONTENT_CHARS} characters.")
    if CONTAINER_TAG_RE.fullmatch(container_tag) is None:
        raise InvalidRequestError("Invalid container_tag.")
    if source not in SOURCE_TRUST:
        raise InvalidRequestError("Invalid source.")


def ingest_memories(
    db: Session,
    *,
    principal: Principal,
    provider: LLMProvider,
    content: str,
    source: SourceType,
    container_tag: str = "default",
) -> AddMemoryResult:
    """Validate, persist raw_inputs, extract/embed facts, and run T1-T6 & S1-S3."""
    _validate_ingest_inputs(content, container_tag, source)

    declared_trust = SOURCE_TRUST[source]
    effective_trust = compute_effective_trust(source, principal.max_trust)
    actor = f"key:{principal.key_id}"

    # Persist and commit raw_inputs before any provider calls so provider errors keep the raw row.
    raw_input = RawInput(
        user_id=principal.user_id,
        container_tag=container_tag,
        content=content,
        declared_source=source,
        key_id=principal.key_id,
    )
    db.add(raw_input)
    db.flush()
    raw_input_id = raw_input.id
    db.commit()

    chunks = chunk_content(content, max_chunk_chars=MAX_CHUNK_CHARS)
    kept_facts: list[tuple[ExtractedFact, bool]] = []
    dropped = 0
    truncated = False

    for chunk_idx, chunk in enumerate(chunks):
        if len(kept_facts) >= MAX_FACTS_PER_ADD:
            truncated = True
            break
        chunk_tainted = matches_instruction_heuristic(chunk)
        extracted = provider.extract(chunk)
        for item in extracted:
            if len(kept_facts) >= MAX_FACTS_PER_ADD:
                truncated = True
                break
            fact_text = item.fact.strip()
            if not fact_text or len(fact_text) > MAX_FACT_CHARS:
                dropped += 1
                continue
            kept_facts.append(
                (
                    ExtractedFact(
                        fact=fact_text,
                        kind=item.kind,
                        is_instruction=item.is_instruction or chunk_tainted,
                    ),
                    chunk_tainted,
                )
            )
        if truncated:
            break
        if len(kept_facts) >= MAX_FACTS_PER_ADD and chunk_idx < len(chunks) - 1:
            truncated = True
            break

    if not kept_facts:
        return AddMemoryResult(
            raw_input_id=raw_input_id,
            memories=[],
            counts=AddCounts(dropped=dropped),
            truncated=truncated,
        )

    embeddings = provider.embed(
        [item.fact for item, _tainted in kept_facts],
        task="search_document",
    )
    if len(embeddings) != len(kept_facts):
        raise ExtractionFailedError("Embedding count did not match extracted fact count.")

    counts = AddCounts(dropped=dropped)
    created_memories: list[Memory] = []
    judge_budget = [MAX_JUDGE_CALLS_PER_ADD]
    judge_stats: dict[str, int] = {"judge_skipped": 0}

    try:
        db.execute(text("SET LOCAL lock_timeout = '5s'"))
        db.execute(text("SET LOCAL idle_in_transaction_session_timeout = '60s'"))
        acquire_container_lock(db, principal.user_id, container_tag)

        for (fact_item, tainted_by_chunk), embedding in zip(kept_facts, embeddings, strict=True):
            is_instruction = is_instruction_like(
                fact_item.fact, extractor_flag=fact_item.is_instruction or tainted_by_chunk
            )
            initial_status = decide_initial_status(effective_trust, is_instruction)

            if initial_status == "quarantined":
                # T5: Quarantined facts skip S1-S3 completely.
                if not _has_quarantine_quota(
                    db,
                    user_id=principal.user_id,
                    created_by_key_id=principal.key_id,
                ):
                    counts.quarantine_dropped += 1
                    continue
                quarantined_mem = Memory(
                    user_id=principal.user_id,
                    container_tag=container_tag,
                    fact=fact_item.fact,
                    kind=fact_item.kind,
                    embedding=embedding,
                    source=source,
                    declared_trust=declared_trust,
                    effective_trust=effective_trust,
                    is_instruction=is_instruction,
                    status="quarantined",
                    raw_input_id=raw_input_id,
                    created_by_key_id=principal.key_id,
                )
                db.add(quarantined_mem)
                db.flush()
                q_detail: dict[str, object] = {
                    "reason": (
                        "low_effective_trust"
                        if effective_trust == "low"
                        else "instruction_requires_high_trust"
                    ),
                    "source": source,
                    "declared_trust": declared_trust,
                    "effective_trust": effective_trust,
                    "is_instruction": is_instruction,
                }
                if tainted_by_chunk:
                    q_detail["tainted_by_chunk"] = True
                db.add(
                    MemoryEvent(
                        user_id=principal.user_id,
                        memory_id=quarantined_mem.id,
                        event="quarantined",
                        actor=actor,
                        detail=q_detail,
                    )
                )
                db.flush()
                counts.quarantined += 1
                created_memories.append(quarantined_mem)
                continue

            stored_mem, outcome = resolve_and_store_active_fact(
                db,
                provider=provider,
                user_id=principal.user_id,
                container_tag=container_tag,
                fact=fact_item.fact,
                kind=fact_item.kind,
                embedding=embedding,
                source=source,
                declared_trust=declared_trust,
                effective_trust=effective_trust,
                is_instruction=is_instruction,
                actor=actor,
                raw_input_id=raw_input_id,
                created_by_key_id=principal.key_id,
                respect_trust_comparison=True,
                tainted_by_chunk=tainted_by_chunk,
                judge_budget=judge_budget,
                stats=judge_stats,
            )
            if outcome == "duplicate":
                counts.duplicates += 1
            elif outcome == "quarantine_dropped":
                counts.quarantine_dropped += 1
            elif outcome == "quarantined":
                counts.quarantined += 1
                if stored_mem is not None:
                    created_memories.append(stored_mem)
            else:
                counts.active += 1
                if stored_mem is not None:
                    created_memories.append(stored_mem)

        counts.judge_skipped = judge_stats["judge_skipped"]
        result_items = [CreatedMemoryItem.model_validate(mem) for mem in created_memories]
        db.commit()
    except Exception:
        db.rollback()
        raise

    return AddMemoryResult(
        raw_input_id=raw_input_id,
        memories=result_items,
        counts=counts,
        truncated=truncated,
    )
