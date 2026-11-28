"""FastAPI application entrypoint and health endpoint."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import get_settings, validate_startup_settings


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Validate startup configuration on application boot."""
    settings = get_settings()
    validate_startup_settings(settings)
    yield


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()
    application = FastAPI(title=settings.PRODUCT_NAME, lifespan=lifespan)

    @application.get("/healthz")
    def healthz() -> dict[str, str]:
        """Return server health status."""
        return {"status": "ok"}

    return application


app = create_app()
