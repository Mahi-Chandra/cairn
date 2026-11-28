"""High-level memory business-logic service called by API routes, MCP tools, and console."""

import uuid
from typing import cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.keys import Principal
from app.errors import ForbiddenByTrustError, NotFoundError
from app.memory.pipeline import ingest_memories
from app.memory.policy import SourceType, TrustLevel, can_key_forget
from app.memory.schemas import AddMemoryResult
from app.models import Memory, MemoryEvent
from app.providers.base import LLMProvider


def add_memories(
    db: Session,
    *,
    principal: Principal,
    provider: LLMProvider,
    content: str,
    source: SourceType,
    container_tag: str = "default",
) -> AddMemoryResult:
    """Ingest raw text for the authenticated principal and return created/quarantined items."""
    return ingest_memories(
        db,
        principal=principal,
        provider=provider,
        content=content,
        source=source,
        container_tag=container_tag,
    )


def _load_user_memory(
    db: Session,
    *,
    user_id: uuid.UUID,
    memory_id: uuid.UUID,
) -> Memory:
    """Load a memory scoped by user_id (Rule T11), raising 404 NotFoundError if absent."""
    memory = db.execute(
        select(Memory).where(Memory.id == memory_id, Memory.user_id == user_id)
    ).scalar_one_or_none()
    if memory is None:
        raise NotFoundError("Memory not found.")
    return memory


def _delete_memory_with_event(
    db: Session,
    memory: Memory,
    *,
    actor: str,
) -> None:
    """Record a content-free forgotten event, hard-delete the memory row (S5), and commit."""
    db.add(
        MemoryEvent(
            user_id=memory.user_id,
            memory_id=memory.id,
            event="forgotten",
            actor=actor,
            detail={
                "previous_status": memory.status,
                "effective_trust": memory.effective_trust,
            },
        )
    )
    db.flush()
    db.delete(memory)
    db.commit()


def forget_as_key(
    db: Session,
    *,
    principal: Principal,
    memory_id: uuid.UUID,
) -> None:
    """Hard-delete a user-owned memory for an API key, always enforcing T8 and T11."""
    memory = _load_user_memory(db, user_id=principal.user_id, memory_id=memory_id)
    if not can_key_forget(principal.max_trust, cast(TrustLevel, memory.effective_trust)):
        raise ForbiddenByTrustError("API key trust ceiling cannot forget this memory.")
    _delete_memory_with_event(db, memory, actor=f"key:{principal.key_id}")


def forget_as_console(
    db: Session,
    *,
    user_id: uuid.UUID,
    memory_id: uuid.UUID,
) -> None:
    """Hard-delete any memory owned by the signed-in console user (T8, T11, S5)."""
    memory = _load_user_memory(db, user_id=user_id, memory_id=memory_id)
    _delete_memory_with_event(db, memory, actor=f"user:{user_id}")
