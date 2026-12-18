from app.ai.providers.base import (
    ChatMessage,
    ChatResult,
    GenerationOptions,
    LLMError,
    LLMProvider,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
    ModelCapabilityError,
    ModelInfo,
    ModelNotAvailableError,
    ProviderHealth,
    StreamChunk,
    TokenUsage,
)
from app.core.config import Settings


def create_provider(settings: Settings) -> LLMProvider:
    """Build the configured provider. Add new providers here (AI_PROVIDER)."""
    if settings.ai_provider == "ollama":
        from app.ai.providers.ollama_provider import OllamaProvider

        return OllamaProvider(
            settings.ollama_base_url,
            timeout=settings.ollama_timeout,
            connect_timeout=settings.ollama_connect_timeout,
            max_retries=settings.ollama_max_retries,
            api_key=settings.ollama_api_key.get_secret_value() if settings.ollama_api_key else None,
        )
    raise ValueError(f"Unsupported AI_PROVIDER: {settings.ai_provider}")


__all__ = [
    "ChatMessage",
    "ChatResult",
    "GenerationOptions",
    "LLMError",
    "LLMProvider",
    "LLMResponseError",
    "LLMTimeoutError",
    "LLMUnavailableError",
    "ModelCapabilityError",
    "ModelInfo",
    "ModelNotAvailableError",
    "ProviderHealth",
    "StreamChunk",
    "TokenUsage",
    "create_provider",
]
