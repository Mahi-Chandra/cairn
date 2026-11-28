"""Pydantic v2 request, response, and service schemas for memory write operations."""

import re
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.memory.policy import MemoryStatus, SourceType, TrustLevel
from app.models import CONTAINER_TAG_PATTERN
from app.providers.base import FactKind

CONTAINER_TAG_RE = re.compile(CONTAINER_TAG_PATTERN)
MAX_CONTENT_CHARS = 20_000
MAX_FACT_CHARS = 300
MAX_FACTS_PER_ADD = 20
MAX_CHUNK_CHARS = 4_000


class AddMemoryRequest(BaseModel):
    """Caller payload for adding raw text into a user's memory container."""

    # Do not set max_length here so > MAX_CONTENT_CHARS payloads reach the service for HTTP 413.
    content: str = Field(min_length=1)
    source: SourceType
    container_tag: str = Field(default="default")

    @field_validator("content")
    @classmethod
    def validate_content_not_blank(cls, value: str) -> str:
        """Reject whitespace-only content without echoing caller text."""
        if not value.strip():
            raise ValueError("content must not be empty or whitespace only.")
        return value

    @field_validator("container_tag")
    @classmethod
    def validate_container_tag(cls, value: str) -> str:
        """Validate container_tag against the 1..64 allowed character pattern."""
        if CONTAINER_TAG_RE.fullmatch(value) is None:
            raise ValueError(f"container_tag must match {CONTAINER_TAG_PATTERN}")
        return value


class CreatedMemoryItem(BaseModel):
    """Summary of a newly created or quarantined memory fact returned by add_memory."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    fact: str
    kind: FactKind
    status: MemoryStatus
    effective_trust: TrustLevel
    source: SourceType
    is_instruction: bool = False


class AddCounts(BaseModel):
    """Outcome counters for facts processed during a single add_memory call."""

    active: int = 0
    quarantined: int = 0
    duplicates: int = 0
    dropped: int = 0


class AddMemoryResult(BaseModel):
    """Result payload returned after ingesting raw input and persisting extracted facts."""

    raw_input_id: uuid.UUID
    memories: list[CreatedMemoryItem]
    counts: AddCounts
    truncated: bool = False


class MemoryEventItem(BaseModel):
    """Serialized memory lifecycle audit event without fact content."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    memory_id: uuid.UUID | None
    event: str
    actor: str
    detail: dict[str, Any]
    created_at: datetime
