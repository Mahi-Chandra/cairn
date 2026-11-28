"""Application configuration and startup validation."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

EXPECTED_EMBED_DIM = 768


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
    EMBED_MODEL: str = "nomic-embed-text"
    EMBED_DIM: int = EXPECTED_EMBED_DIM
    EXTRACT_MODEL: str = "llama3.2"
    KEY_PREFIX: str = "ck"
    PRODUCT_NAME: str = "Cairn"


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


def validate_startup_settings(settings: Settings) -> None:
    """Validate critical invariants that must hold at server startup."""
    if settings.EMBED_DIM != EXPECTED_EMBED_DIM:
        raise RuntimeError(
            f"EMBED_DIM must be {EXPECTED_EMBED_DIM} to match database vector(768) schema; "
            f"got {settings.EMBED_DIM}."
        )
