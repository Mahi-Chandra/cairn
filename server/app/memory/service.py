"""High-level memory business-logic service called by API routes, MCP tools, and console."""

import base64
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import cast

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.auth.keys import Principal
from app.errors import ForbiddenByTrustError, InvalidRequestError, NotFoundError
from app.memory.pipeline import ingest_memories
from app.memory.policy import KeyKind, MemoryStatus, SourceType, TrustLevel, can_key_forget
from app.memory.schemas import (
    CONTAINER_TAG_RE,
    DEFAULT_LIST_LIMIT,
    DEFAULT_SEARCH_LIMIT,
    MAX_LIST_LIMIT,
    PROFILE_DYNAMIC_DAYS,
    PROFILE_ITEM_LIMIT,
    AddMemoryResult,
    MemoryDetailResult,
    MemoryEventItem,
    MemoryListItem,
    MemoryListResult,
    ProfileMemoryItem,
    ProfileResult,
    SearchResult,
)
from app.memory.search import search_memories as _search_memories
from app.models import MEMORY_STATUSES, Memory, MemoryEvent
from app.providers.base import FactKind, LLMProvider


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


def search_memories(
    db: Session,
    *,
    principal: Principal,
    provider: LLMProvider,
    q: str,
    container_tag: str = "default",
    limit: int = DEFAULT_SEARCH_LIMIT,
    include_unverified: bool = False,
    now: datetime | None = None,
) -> SearchResult:
    """Run hybrid memory search scoped to the authenticated principal's user_id (Rule T11)."""
    effective_include_unverified = (
        False if principal.key_kind == "assistant" else include_unverified
    )
    return _search_memories(
        db,
        provider=provider,
        user_id=principal.user_id,
        q=q,
        container_tag=container_tag,
        limit=limit,
        include_unverified=effective_include_unverified,
        now=now,
    )


def _to_profile_item(row: Memory) -> ProfileMemoryItem:
    """Map an active Memory ORM row to a ProfileMemoryItem schema."""
    return ProfileMemoryItem(
        id=row.id,
        fact=row.fact,
        kind=cast(FactKind, row.kind),
        source=cast(SourceType, row.source),
        trust=cast(TrustLevel, row.effective_trust),
        status=cast(MemoryStatus, row.status),
        is_instruction=row.is_instruction,
        created_at=row.created_at,
    )


def get_profile(
    db: Session,
    *,
    user_id: uuid.UUID,
    container_tag: str = "default",
    now: datetime | None = None,
) -> ProfileResult:
    """Return user/container-scoped active stable and recent (30d) profile memories (T4, T11)."""
    if CONTAINER_TAG_RE.fullmatch(container_tag) is None:
        raise InvalidRequestError("Invalid container_tag.")

    if now is None:
        current_time = datetime.now(UTC)
    elif now.tzinfo is None:
        current_time = now.replace(tzinfo=UTC)
    else:
        current_time = now.astimezone(UTC)

    cutoff = current_time - timedelta(days=PROFILE_DYNAMIC_DAYS)
    base_filters = (
        Memory.user_id == user_id,
        Memory.container_tag == container_tag,
        Memory.status == "active",
    )
    static_stmt = (
        select(Memory)
        .where(*base_filters, Memory.kind == "stable")
        .order_by(Memory.created_at.desc(), Memory.id.desc())
        .limit(PROFILE_ITEM_LIMIT)
    )
    dynamic_stmt = (
        select(Memory)
        .where(*base_filters, Memory.kind == "recent", Memory.created_at >= cutoff)
        .order_by(Memory.created_at.desc(), Memory.id.desc())
        .limit(PROFILE_ITEM_LIMIT)
    )
    static_rows = db.execute(static_stmt).scalars().all()
    dynamic_rows = db.execute(dynamic_stmt).scalars().all()
    return ProfileResult(
        static=[_to_profile_item(row) for row in static_rows],
        dynamic=[_to_profile_item(row) for row in dynamic_rows],
    )


def _to_memory_list_item(row: Memory) -> MemoryListItem:
    """Map a Memory ORM row to MemoryListItem with T9 trust/source/status/unverified fields."""
    return MemoryListItem(
        id=row.id,
        fact=row.fact,
        kind=cast(FactKind, row.kind),
        source=cast(SourceType, row.source),
        trust=cast(TrustLevel, row.effective_trust),
        status=cast(MemoryStatus, row.status),
        unverified=(row.status == "quarantined"),
        is_instruction=row.is_instruction,
        corroboration_count=row.corroboration_count,
        superseded_by=row.superseded_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def encode_memory_cursor(created_at: datetime, memory_id: uuid.UUID) -> str:
    """Encode a keyset (created_at, id) pagination cursor as opaque URL-safe base64."""
    utc_dt = (
        created_at.replace(tzinfo=UTC) if created_at.tzinfo is None else created_at.astimezone(UTC)
    )
    payload = json.dumps(
        {"ts": utc_dt.isoformat(), "id": str(memory_id)},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_memory_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    """Decode and validate an opaque keyset pagination cursor."""
    if not cursor or len(cursor) > 512:
        raise InvalidRequestError("Invalid pagination cursor.")
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise InvalidRequestError("Invalid pagination cursor.")
        raw_ts = parsed.get("ts")
        raw_id = parsed.get("id")
        if not isinstance(raw_ts, str) or not isinstance(raw_id, str):
            raise InvalidRequestError("Invalid pagination cursor.")
        ts = datetime.fromisoformat(raw_ts)
        utc_ts = ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts.astimezone(UTC)
        mem_id = uuid.UUID(raw_id)
    except InvalidRequestError:
        raise
    except (ValueError, UnicodeDecodeError):
        raise InvalidRequestError("Invalid pagination cursor.") from None
    return utc_ts, mem_id


def list_memories(
    db: Session,
    *,
    user_id: uuid.UUID,
    container_tag: str = "default",
    status: str = "active",
    limit: int = DEFAULT_LIST_LIMIT,
    cursor: str | None = None,
    key_kind: KeyKind | None = None,
) -> MemoryListResult:
    """Return user/container/status-scoped memories ordered newest-first with keyset cursor."""
    if CONTAINER_TAG_RE.fullmatch(container_tag) is None:
        raise InvalidRequestError("Invalid container_tag.")
    if status not in MEMORY_STATUSES:
        raise InvalidRequestError("Invalid memory status filter.")
    if key_kind == "assistant" and status in ("quarantined", "rejected"):
        raise ForbiddenByTrustError("Assistant keys cannot list quarantined or rejected memories.")
    if isinstance(limit, bool) or limit < 1 or limit > MAX_LIST_LIMIT:
        raise InvalidRequestError(f"limit must be between 1 and {MAX_LIST_LIMIT}.")

    stmt = select(Memory).where(
        Memory.user_id == user_id,
        Memory.container_tag == container_tag,
        Memory.status == status,
    )
    if cursor is not None:
        cursor_ts, cursor_id = decode_memory_cursor(cursor)
        stmt = stmt.where(
            or_(
                Memory.created_at < cursor_ts,
                (Memory.created_at == cursor_ts) & (Memory.id < cursor_id),
            )
        )

    rows = list(
        db.execute(stmt.order_by(Memory.created_at.desc(), Memory.id.desc()).limit(limit + 1))
        .scalars()
        .all()
    )
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    next_cursor = (
        encode_memory_cursor(page_rows[-1].created_at, page_rows[-1].id)
        if has_more and page_rows
        else None
    )
    return MemoryListResult(
        memories=[_to_memory_list_item(row) for row in page_rows],
        next_cursor=next_cursor,
    )


def get_memory_detail(
    db: Session,
    *,
    user_id: uuid.UUID,
    memory_id: uuid.UUID,
    key_kind: KeyKind | None = None,
) -> MemoryDetailResult:
    """Return one user-owned memory and its chronological audit events (T10, T11)."""
    memory = _load_user_memory(db, user_id=user_id, memory_id=memory_id)
    if key_kind == "assistant" and memory.status != "active":
        raise ForbiddenByTrustError("Assistant keys can only access active memory details.")
    event_rows = list(
        db.execute(
            select(MemoryEvent)
            .where(MemoryEvent.user_id == user_id, MemoryEvent.memory_id == memory.id)
            .order_by(MemoryEvent.created_at.asc(), MemoryEvent.id.asc())
        )
        .scalars()
        .all()
    )
    return MemoryDetailResult(
        memory=_to_memory_list_item(memory),
        events=[MemoryEventItem.model_validate(evt) for evt in event_rows],
    )
