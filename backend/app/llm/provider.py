"""Typed provider interface shared by local and fake language-model backends."""

from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


MessageRole = Literal["system", "user", "assistant"]


class LLMMessage(BaseModel):
    """One role-tagged message supplied to a chat-completion provider."""

    model_config = ConfigDict(frozen=True)

    role: MessageRole
    content: str


class GenerationRequest(BaseModel):
    """Explicit generation input accepted by provider implementations."""

    model_config = ConfigDict(frozen=True)

    messages: tuple[LLMMessage, ...] = Field(min_length=1)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    top_p: float = Field(default=0.9, gt=0.0, le=1.0)
    max_tokens: int = Field(default=512, ge=1, le=8192)
    format: Literal["json"] | dict[str, Any] = "json"


class GenerationResult(BaseModel):
    """Typed provider output; it makes no claim about factual support."""

    model_config = ConfigDict(frozen=True)

    text: str
    model: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    done: bool = True
    done_reason: str | None = None


class LLMProvider(Protocol):
    """Async generation interface that can be implemented by real or fake providers."""

    async def generate(self, request: GenerationRequest) -> GenerationResult: ...


class LLMProviderError(RuntimeError):
    """Base class for safe, provider-level generation errors."""


class LocalEndpointConfigurationError(LLMProviderError, ValueError):
    """Raised when the configured local provider endpoint is unsafe or invalid."""


class LocalLLMConnectionError(LLMProviderError):
    """Raised when the local inference service cannot be reached."""


class LocalLLMTimeoutError(LLMProviderError):
    """Raised when local inference exceeds its configured timeout."""


class LocalModelUnavailableError(LLMProviderError):
    """Raised when Ollama reports that the configured model is not installed."""


class LocalLLMResponseError(LLMProviderError):
    """Raised when Ollama returns malformed or incomplete generation data."""


class LocalLLMRequestError(LLMProviderError):
    """Raised when Ollama rejects a request for a reason other than missing model."""
