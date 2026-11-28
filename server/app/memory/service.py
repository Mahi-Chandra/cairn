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


def forget_memory(
    db: Session,
    *,
    user_id: uuid.UUID,
    memory_id: uuid.UUID,
    actor: str,
    key_ceiling: TrustLevel | None = None,
) -> None:
    """Hard-delete a user-owned memory after enforcing T8/T11/S5 and recording an audit event."""
    memory = db.execute(
        select(Memory).where(Memory.id == memory_id, Memory.user_id == user_id)
    ).scalar_one_or_none()
    if memory is None:
        raise NotFoundError("Memory not found.")

    if key_ceiling is not None and not can_key_forget(
        key_ceiling, cast(TrustLevel, memory.effective_trust)
    ):
        raise ForbiddenByTrustError("API key trust ceiling cannot forget this memory.")

    db.add(
        MemoryEvent(
            user_id=user_id,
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
