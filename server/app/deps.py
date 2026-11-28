"""FastAPI dependency providers for database sessions, auth principals, and LLM providers."""

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.auth.keys import Principal, authenticate_api_key
from app.db import get_db
from app.providers.base import LLMProvider
from app.providers.factory import get_cached_provider

__all__ = ["get_db", "get_llm_provider", "get_principal"]


def get_principal(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),  # noqa: B008
) -> Principal:
    """Authenticate the incoming Authorization bearer header and return the API key Principal."""
    return authenticate_api_key(db, authorization)


def get_llm_provider() -> LLMProvider:
    """Return the cached application LLMProvider instance."""
    return get_cached_provider()
