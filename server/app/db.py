"""Sync SQLAlchemy engine, session factory, declarative base, and request dependency."""

from collections.abc import Iterator
from functools import lru_cache

import psycopg
from pgvector.psycopg import register_vector
from psycopg.types import TypeInfo
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import ConnectionPoolEntry

from app.config import get_settings


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""


def _register_pgvector_on_connect(
    dbapi_conn: DBAPIConnection,
    _connection_record: ConnectionPoolEntry,
) -> None:
    """Register pgvector adapters on psycopg connections once the vector extension exists."""
    if (
        isinstance(dbapi_conn, psycopg.Connection)
        and TypeInfo.fetch(dbapi_conn, "vector") is not None
    ):
        register_vector(dbapi_conn)


def create_db_engine(database_url: str | None = None) -> Engine:
    """Create a sync SQLAlchemy Engine with pre-ping and safe pgvector registration."""
    url = database_url if database_url is not None else get_settings().DATABASE_URL
    engine = create_engine(url, pool_pre_ping=True, hide_parameters=True)
    event.listen(engine, "connect", _register_pgvector_on_connect)
    return engine


@lru_cache
def get_engine() -> Engine:
    """Return the cached application SQLAlchemy Engine."""
    return create_db_engine()


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    """Return the cached sync sessionmaker bound to the application Engine."""
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """Yield one sync SQLAlchemy session per request, rolling back on error."""
    db = get_session_factory()()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
