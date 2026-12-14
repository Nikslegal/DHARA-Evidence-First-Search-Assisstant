"""Language-model provider interfaces and local adapters."""

from app.llm.ollama import OllamaChatProvider
from app.llm.provider import (
    GenerationRequest,
    GenerationResult,
    LLMMessage,
    LLMProvider,
    LLMProviderError,
    LocalEndpointConfigurationError,
    LocalLLMConnectionError,
    LocalLLMRequestError,
    LocalLLMResponseError,
    LocalLLMTimeoutError,
    LocalModelUnavailableError,
)

__all__ = [
    "GenerationRequest",
    "GenerationResult",
    "LLMMessage",
    "LLMProvider",
    "LLMProviderError",
    "LocalEndpointConfigurationError",
    "LocalLLMConnectionError",
    "LocalLLMRequestError",
    "LocalLLMResponseError",
    "LocalLLMTimeoutError",
    "LocalModelUnavailableError",
    "OllamaChatProvider",
]
