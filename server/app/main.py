"""FastAPI application entrypoint, health endpoint, and MCP Streamable HTTP mount."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from starlette.routing import Route

from app.config import get_settings, validate_startup_settings
from app.db import get_engine, verify_pgvector_version
from app.errors import register_exception_handlers
from app.mcp_server.auth import MCPBearerAuthMiddleware
from app.mcp_server.server import create_mcp_http_app, create_mcp_server
from app.providers.factory import close_cached_provider, get_cached_provider


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Validate startup settings, Postgres extensions, provider, and MCP session manager."""
    settings = get_settings()
    validate_startup_settings(settings)
    verify_pgvector_version(get_engine())
    get_cached_provider()
    mcp_server: MCPServer = application.state.mcp_server
    try:
        async with mcp_server.session_manager.run():
            yield
    finally:
        close_cached_provider()


def _mount_mcp(application: FastAPI) -> None:
    """Create a fresh MCPServer, wrap /mcp with Bearer auth, and attach it to the router."""
    mcp_server = create_mcp_server()
    mcp_starlette = create_mcp_http_app(mcp_server)
    if not mcp_starlette.routes:
        raise RuntimeError("MCP Starlette app exposed no routes.")
    mcp_route = mcp_starlette.routes[0]
    if not isinstance(mcp_route, Route) or mcp_route.path != "/mcp":
        raise RuntimeError("Unexpected MCP route configuration.")
    protected_endpoint = MCPBearerAuthMiddleware(mcp_route.app)
    application.router.routes.append(
        Route("/mcp", endpoint=protected_endpoint, methods=["GET", "POST", "DELETE"])
    )
    application.state.mcp_server = mcp_server


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()
    application = FastAPI(title=settings.PRODUCT_NAME, lifespan=lifespan)
    register_exception_handlers(application)
    _mount_mcp(application)

    @application.get("/healthz")
    def healthz() -> dict[str, str]:
        """Return server health status."""
        return {"status": "ok"}

    return application


app = create_app()
