"""FastAPI application entrypoint and health endpoint."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import get_settings, validate_startup_settings
from app.db import get_engine, verify_pgvector_version
from app.errors import register_exception_handlers
from app.providers.factory import close_cached_provider, get_cached_provider


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Validate startup configuration, Postgres extensions, and provider lifecycle."""
    settings = get_settings()
    validate_startup_settings(settings)
    verify_pgvector_version(get_engine())
    get_cached_provider()
    try:
        yield
    finally:
        close_cached_provider()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()
    application = FastAPI(title=settings.PRODUCT_NAME, lifespan=lifespan)
    register_exception_handlers(application)

    @application.get("/healthz")
    def healthz() -> dict[str, str]:
        """Return server health status."""
        return {"status": "ok"}

    return application


app = create_app()
