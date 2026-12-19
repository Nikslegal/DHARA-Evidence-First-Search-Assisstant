"""HTTPX adapter for local Ollama on the host or in a Docker Desktop container."""

from __future__ import annotations

import math
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictStr, ValidationError

from app.core.config import Settings, get_settings
from app.llm.provider import (
    GenerationRequest,
    GenerationResult,
    LocalEndpointConfigurationError,
    LocalLLMConnectionError,
    LocalLLMRequestError,
    LocalLLMResponseError,
    LocalLLMTimeoutError,
    LocalModelUnavailableError,
)


_ALLOWED_HOSTS = {"localhost", "127.0.0.1", "host.docker.internal"}


class _OllamaMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: StrictStr
    content: StrictStr


class _OllamaResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    model: StrictStr
    message: _OllamaMessage
    done: StrictBool
    done_reason: StrictStr | None = None
    prompt_eval_count: StrictInt | None = None
    eval_count: StrictInt | None = None


def _validate_base_url(base_url: str) -> str:
    """Validate endpoint authority and constrain the adapter to local HTTP only."""
    if not isinstance(base_url, str) or not base_url:
        raise LocalEndpointConfigurationError("Ollama base URL must be a non-empty URL")
    try:
        parts = urlsplit(base_url)
        hostname = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise LocalEndpointConfigurationError("Ollama base URL is malformed") from exc

    if (
        parts.scheme.lower() != "http"
        or hostname not in _ALLOWED_HOSTS
        or parts.username is not None
        or parts.password is not None
        or not parts.netloc
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or (":" in parts.netloc and not parts.netloc.rsplit(":", 1)[1])
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise LocalEndpointConfigurationError(
            "Ollama endpoint must be plain HTTP on localhost, 127.0.0.1, "
            "or host.docker.internal"
        )
    return f"http://{hostname}" + (f":{port}" if port is not None else "")


class OllamaChatProvider:
    """Call Ollama's non-streaming chat endpoint on the local machine only."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        settings = get_settings()
        self.base_url = _validate_base_url(
            settings.llm_ollama_base_url if base_url is None else base_url
        )
        self.model = settings.llm_ollama_model if model is None else model
        self.timeout = (
            settings.llm_ollama_timeout_seconds if timeout is None else timeout
        )
        if not isinstance(self.model, str) or not self.model.strip():
            raise ValueError("Ollama model name must be a non-empty string")
        if (
            isinstance(self.timeout, bool)
            or not isinstance(self.timeout, (int, float))
            or not math.isfinite(self.timeout)
            or self.timeout <= 0
        ):
            raise ValueError("Ollama timeout must be a finite positive number")
        self.timeout = float(self.timeout)
        # Injected clients are caller-owned and trusted; the adapter does not
        # alter their transport/proxy configuration or close them.
        self._client = client
        self._owns_client = client is None

    async def aclose(self) -> None:
        """Close the internally managed HTTPX client, if one has been created."""
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> "OllamaChatProvider":
        return self

    async def __aexit__(self, *_exc_info: object) -> None:
        await self.aclose()

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.timeout, trust_env=False)
        return self._client

    @classmethod
    def from_settings(
        cls, settings: Settings | None = None, *, client: httpx.AsyncClient | None = None
    ) -> "OllamaChatProvider":
        """Construct the adapter from an explicit settings object or app settings."""
        configured = settings or get_settings()
        return cls(
            base_url=configured.llm_ollama_base_url,
            model=configured.llm_ollama_model,
            timeout=configured.llm_ollama_timeout_seconds,
            client=client,
        )

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        """Generate one response; redirects are disabled to prevent host escape."""
        if not isinstance(request, GenerationRequest):
            raise TypeError("request must be a GenerationRequest")
        payload = {
            "model": self.model,
            "messages": [message.model_dump() for message in request.messages],
            "stream": False,
            "format": request.format,
            # Qwen3.5 can otherwise return its reasoning channel with an empty
            # message.content, which the strict answer parser correctly rejects.
            "think": False,
            "options": {
                "temperature": request.temperature,
                "top_p": request.top_p,
                "num_predict": request.max_tokens,
            },
        }

        try:
            response = await self._get_client().post(
                f"{self.base_url}/api/chat",
                json=payload,
                timeout=self.timeout,
                follow_redirects=False,
            )
        except httpx.TimeoutException as exc:
            raise LocalLLMTimeoutError("Local Ollama inference timed out") from exc
        except httpx.ConnectError as exc:
            raise LocalLLMConnectionError("Could not connect to local Ollama") from exc
        except httpx.RequestError as exc:
            raise LocalLLMConnectionError("Local Ollama request failed") from exc

        if response.status_code == 404:
            raise LocalModelUnavailableError(
                f"Configured Ollama model is unavailable: {self.model}"
            )
        if not response.is_success:
            response_body = " ".join(response.text.split())[:500]
            raise LocalLLMRequestError(
                f"Local Ollama returned HTTP status {response.status_code}: {response_body}"
            )
        try:
            body: Any = response.json()
            parsed = _OllamaResponse.model_validate(body)
        except (ValueError, ValidationError) as exc:
            raise LocalLLMResponseError("Local Ollama returned malformed JSON or fields") from exc

        if (
            parsed.message.role != "assistant"
            or not parsed.message.content.strip()
            or not parsed.model.strip()
            or parsed.done is not True
            or (parsed.prompt_eval_count is not None and parsed.prompt_eval_count < 0)
            or (parsed.eval_count is not None and parsed.eval_count < 0)
        ):
            raise LocalLLMResponseError("Local Ollama returned an incomplete chat response")
        return GenerationResult(
            text=parsed.message.content,
            model=parsed.model,
            prompt_tokens=parsed.prompt_eval_count,
            completion_tokens=parsed.eval_count,
            done=parsed.done,
            done_reason=parsed.done_reason,
        )
