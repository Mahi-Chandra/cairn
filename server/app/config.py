"""Application configuration and startup validation."""

from functools import lru_cache
from typing import Literal, Self
from urllib.parse import urlparse

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

EXPECTED_EMBED_DIM = 768
PLACEHOLDER_SESSION_SECRET = "replace-with-a-random-secret-at-least-32-chars"


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables and .env files."""

    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    ENV: Literal["dev", "prod"] = "dev"
    BASE_URL: str = "http://localhost:8787"
    DATABASE_URL: str = "postgresql+psycopg://cairn:cairn@localhost:5432/cairn"
    SESSION_SECRET: str = Field(min_length=32)
    GOOGLE_CLIENT_ID: str | None = None
    GOOGLE_CLIENT_SECRET: str | None = None
    LLM_PROVIDER: Literal["ollama", "fake"] = "ollama"
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    LLM_TIMEOUT_SECONDS: float = Field(default=120.0, gt=0.0)
    EMBED_MODEL: str = "nomic-embed-text"
    EMBED_DIM: int = EXPECTED_EMBED_DIM
    EXTRACT_MODEL: str = "llama3.2"
    KEY_PREFIX: str = "ck"
    PRODUCT_NAME: str = "Cairn"
    S1_SIMILARITY_THRESHOLD: float = Field(default=0.80, ge=0.0, le=1.0)
    RAW_INPUT_RETENTION_DAYS: int = Field(default=30, ge=1)
    MCP_ALLOWED_HOSTS: list[str] = []
    MCP_ALLOWED_ORIGINS: list[str] = []
    MAX_REQUEST_BODY_BYTES: int = Field(default=256 * 1024, ge=1)
    RATE_LIMIT_REQUESTS_PER_MINUTE: int = Field(default=60, ge=0)
    MAX_QUARANTINED_PER_KEY: int = Field(default=100, ge=1)

    @model_validator(mode="after")
    def reject_placeholder_secret_in_prod(self) -> Self:
        """Reject the .env.example placeholder SESSION_SECRET when ENV is prod."""
        if self.ENV == "prod" and self.SESSION_SECRET == PLACEHOLDER_SESSION_SECRET:
            raise ValueError("SESSION_SECRET must not use the .env.example placeholder in prod.")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


def get_mcp_allowed_hosts_and_origins(settings: Settings) -> tuple[list[str], list[str]]:
    """Derive MCP allowed Host and Origin entries from BASE_URL plus any configured extras."""
    hosts: list[str] = []
    origins: list[str] = []
    parsed = urlparse(settings.BASE_URL.strip())
    if parsed.netloc:
        hosts.append(parsed.netloc)
        if parsed.port is None and parsed.hostname:
            hosts.append(f"{parsed.hostname}:*")
        if parsed.scheme:
            origin = f"{parsed.scheme}://{parsed.netloc}"
            origins.append(origin)
            if parsed.port is None and parsed.hostname:
                origins.append(f"{parsed.scheme}://{parsed.hostname}:*")

    for extra_host in settings.MCP_ALLOWED_HOSTS:
        if extra_host not in hosts:
            hosts.append(extra_host)
    for extra_origin in settings.MCP_ALLOWED_ORIGINS:
        if extra_origin not in origins:
            origins.append(extra_origin)
    return hosts, origins


def validate_startup_settings(settings: Settings) -> None:
    """Validate critical invariants that must hold at server startup."""
    if settings.EMBED_DIM != EXPECTED_EMBED_DIM:
        raise RuntimeError(
            f"EMBED_DIM must be {EXPECTED_EMBED_DIM} to match database vector(768) schema; "
            f"got {settings.EMBED_DIM}."
        )
