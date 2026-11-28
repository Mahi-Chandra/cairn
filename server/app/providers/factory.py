"""Factory for constructing the configured LLMProvider instance."""

from app.config import Settings, get_settings
from app.providers.base import LLMProvider
from app.providers.fake import FakeProvider
from app.providers.ollama import OllamaProvider


def get_provider(settings: Settings | None = None) -> LLMProvider:
    """Return the configured LLMProvider implementation based on settings."""
    resolved = settings if settings is not None else get_settings()
    if resolved.LLM_PROVIDER == "fake":
        return FakeProvider(dim=resolved.EMBED_DIM)
    if resolved.LLM_PROVIDER == "ollama":
        return OllamaProvider(
            base_url=resolved.OLLAMA_BASE_URL,
            embed_model=resolved.EMBED_MODEL,
            extract_model=resolved.EXTRACT_MODEL,
            embed_dim=resolved.EMBED_DIM,
        )
    raise ValueError(f"Unsupported LLM_PROVIDER: {resolved.LLM_PROVIDER}")
