"""Factory and lifecycle cache for constructing the configured LLMProvider instance."""

from functools import lru_cache

from app.config import Settings, get_settings
from app.providers.base import LLMProvider
from app.providers.fake import FakeProvider
from app.providers.ollama import OllamaProvider


def get_provider(settings: Settings | None = None) -> LLMProvider:
    """Return a newly constructed LLMProvider implementation based on settings."""
    resolved = settings if settings is not None else get_settings()
    if resolved.LLM_PROVIDER == "fake":
        return FakeProvider(dim=resolved.EMBED_DIM)
    if resolved.LLM_PROVIDER == "ollama":
        return OllamaProvider(
            base_url=resolved.OLLAMA_BASE_URL,
            embed_model=resolved.EMBED_MODEL,
            extract_model=resolved.EXTRACT_MODEL,
            embed_dim=resolved.EMBED_DIM,
            timeout=resolved.LLM_TIMEOUT_SECONDS,
        )
    raise ValueError(f"Unsupported LLM_PROVIDER: {resolved.LLM_PROVIDER}")


@lru_cache(maxsize=1)
def get_cached_provider() -> LLMProvider:
    """Return the singleton cached LLMProvider instance for the application."""
    return get_provider()


def close_cached_provider() -> None:
    """Close and clear the cached LLMProvider instance if one was created."""
    if get_cached_provider.cache_info().currsize > 0:
        provider = get_cached_provider()
        if isinstance(provider, OllamaProvider):
            provider.close()
        get_cached_provider.cache_clear()
