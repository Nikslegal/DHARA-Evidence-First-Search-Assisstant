"""Mock-only tests for the provider protocol and local Ollama adapter."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import json

import httpx
import pytest

from app.core.config import Settings
from app.llm import (
    GenerationRequest,
    GenerationResult,
    LLMMessage,
    LLMProvider,
    LocalEndpointConfigurationError,
    LocalLLMConnectionError,
    LocalLLMRequestError,
    LocalLLMResponseError,
    LocalLLMTimeoutError,
    LocalModelUnavailableError,
    OllamaChatProvider,
)
from app.verification.engine import _assessment_output_schema


def _request() -> GenerationRequest:
    return GenerationRequest(
        messages=(
            LLMMessage(role="system", content="Use only the supplied evidence."),
            LLMMessage(role="user", content="Synthetic question"),
        ),
        temperature=0.1,
        top_p=0.85,
        max_tokens=128,
    )


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_successful_mocked_ollama_response_and_request_shape() -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "message": {"role": "assistant", "content": "Synthetic answer."},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 21,
                "eval_count": 4,
            },
        )

    async def run() -> GenerationResult:
        async with _client(respond) as client:
            provider = OllamaChatProvider(
                base_url="http://localhost:11434/",
                model="test-model",
                timeout=3.5,
                client=client,
            )
            return await provider.generate(_request())

    result = asyncio.run(run())
    assert result == GenerationResult(
        text="Synthetic answer.",
        model="test-model",
        prompt_tokens=21,
        completion_tokens=4,
        done=True,
        done_reason="stop",
    )
    assert seen[0].method == "POST"
    assert str(seen[0].url) == "http://localhost:11434/api/chat"
    assert seen[0].extensions["timeout"]["read"] == 3.5
    assert seen[0].headers["content-type"] == "application/json"
    payload = json.loads(seen[0].content)
    assert payload["model"] == "test-model"
    assert payload["stream"] is False
    assert payload["think"] is False
    assert payload["format"] == "json"
    assert payload["messages"][-1] == {"role": "user", "content": "Synthetic question"}
    assert payload["options"] == {
        "temperature": 0.1,
        "top_p": 0.85,
        "num_predict": 128,
    }


def test_ollama_passes_json_schema_object_unchanged_in_format() -> None:
    seen: list[httpx.Request] = []
    schema = _assessment_output_schema()
    assessment_schema = schema["properties"]["a"]["items"]
    quote_schema = assessment_schema["properties"]["q"]["items"]
    assert "$defs" not in schema
    assert quote_schema["type"] == "object"
    assert quote_schema["properties"]["e"]["type"] == "string"
    assert quote_schema["properties"]["n"]["type"] == "integer"
    assert quote_schema["required"] == ["e", "n"]
    assert quote_schema["additionalProperties"] is False

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={
            "model": "test-model",
            "message": {"role": "assistant", "content": "{}"},
            "done": True,
        })

    async def run() -> None:
        async with _client(respond) as client:
            provider = OllamaChatProvider(
                base_url="http://localhost:11434",
                model="test-model",
                client=client,
            )
            await provider.generate(_request().model_copy(update={"format": schema}))

    asyncio.run(run())
    sent_format = json.loads(seen[0].content)["format"]
    assert isinstance(sent_format, dict)
    assert sent_format == schema


def test_connection_failure_maps_to_typed_error() -> None:
    def fail(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("synthetic connection failure")

    async def run() -> None:
        async with _client(fail) as client:
            provider = OllamaChatProvider(client=client)
            await provider.generate(_request())

    with pytest.raises(LocalLLMConnectionError, match="Could not connect"):
        asyncio.run(run())


def test_timeout_maps_to_typed_error() -> None:
    def timeout(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("synthetic timeout")

    async def run() -> None:
        async with _client(timeout) as client:
            provider = OllamaChatProvider(client=client, timeout=0.01)
            await provider.generate(_request())

    with pytest.raises(LocalLLMTimeoutError, match="timed out"):
        asyncio.run(run())


def test_missing_model_maps_to_typed_error_without_exposing_response_body() -> None:
    def missing(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="private synthetic server detail")

    async def run() -> None:
        async with _client(missing) as client:
            provider = OllamaChatProvider(model="missing-model", client=client)
            await provider.generate(_request())

    with pytest.raises(LocalModelUnavailableError, match="missing-model") as error:
        asyncio.run(run())
    assert "private synthetic server detail" not in str(error.value)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json={"model": "test-model", "message": {}, "done": True}),
        httpx.Response(
            200,
            json={
                "model": "test-model",
                "message": {"role": "user", "content": "wrong role"},
                "done": True,
            },
        ),
        httpx.Response(
            200,
            json={
                "model": "test-model",
                "message": {"role": "assistant", "content": ""},
                "done": False,
            },
        ),
    ],
)
def test_malformed_or_incomplete_response_maps_to_typed_error(
    response: httpx.Response,
) -> None:
    def respond(_request: httpx.Request) -> httpx.Response:
        return response

    async def run() -> None:
        async with _client(respond) as client:
            provider = OllamaChatProvider(client=client)
            await provider.generate(_request())

    with pytest.raises(LocalLLMResponseError):
        asyncio.run(run())


@pytest.mark.parametrize(
    "base_url",
    [
        "http://example.com:11434",
        "http://localhost.evil.invalid:11434",
        "http://127.0.0.1.evil.invalid:11434",
        "https://localhost:11434",
        "http://user:secret@localhost:11434",
        "http://localhost:bad",
        "http://localhost:/",
        "http://localhost:0",
        "http://localhost:11434/api",
        "http://localhost:11434/?redirect=https://evil.invalid",
    ],
)
def test_nonlocal_or_malformed_endpoint_is_rejected(base_url: str) -> None:
    with pytest.raises(LocalEndpointConfigurationError):
        OllamaChatProvider(base_url=base_url)


def test_other_non_success_status_includes_normalized_response_body() -> None:
    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="  Ollama   runner\nfailed  ")

    async def run() -> None:
        async with _client(respond) as client:
            provider = OllamaChatProvider(client=client)
            await provider.generate(_request())

    with pytest.raises(LocalLLMRequestError, match="503") as error:
        asyncio.run(run())
    assert str(error.value) == "Local Ollama returned HTTP status 503: Ollama runner failed"


def test_non_success_response_body_is_truncated_to_500_characters() -> None:
    response_body = f"runner-error:{'x' * 600}"

    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text=response_body)

    async def run() -> None:
        async with _client(respond) as client:
            provider = OllamaChatProvider(client=client)
            await provider.generate(_request())

    with pytest.raises(LocalLLMRequestError, match="502") as error:
        asyncio.run(run())

    message_body = str(error.value).split(": ", maxsplit=1)[1]
    assert message_body == response_body[:500]
    assert len(message_body) == 500


def test_redirect_is_not_followed_to_an_external_host() -> None:
    requests: list[httpx.Request] = []

    def redirect(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(302, headers={"Location": "https://external.invalid/"})

    async def run() -> None:
        async with _client(redirect) as client:
            provider = OllamaChatProvider(client=client)
            await provider.generate(_request())

    with pytest.raises(LocalLLMRequestError, match="302"):
        asyncio.run(run())
    assert len(requests) == 1
    assert requests[0].url.host == "127.0.0.1"


def test_internal_client_ignores_environment_proxy_configuration(monkeypatch) -> None:
    for name in (
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy",
        "all_proxy",
    ):
        monkeypatch.setenv(name, "http://proxy.invalid:3128")
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setenv("no_proxy", "")

    provider = OllamaChatProvider()
    client = provider._get_client()
    try:
        assert client._trust_env is False
    finally:
        asyncio.run(provider.aclose())


def test_fake_provider_can_be_injected_through_protocol() -> None:
    class FakeProvider:
        async def generate(self, request: GenerationRequest) -> GenerationResult:
            assert request == _request()
            return GenerationResult(text="Fake response", model="fake")

    async def consume(provider: LLMProvider) -> GenerationResult:
        return await provider.generate(_request())

    result = asyncio.run(consume(FakeProvider()))
    assert result.text == "Fake response"
    assert result.model == "fake"


def test_existing_settings_defaults_remain_and_ollama_settings_are_configurable() -> None:
    defaults = Settings(_env_file=None)
    assert defaults.crawler_sqlite_path == "data/crawl/dhara_crawl.db"
    assert defaults.planned_embedding_model == "intfloat/multilingual-e5-small"
    assert defaults.llm_ollama_base_url == "http://127.0.0.1:11434"
    assert defaults.llm_ollama_model == "qwen3.5:4b-q4_K_M"
    assert defaults.llm_ollama_timeout_seconds == 120.0
    assert defaults.llm_answer_temperature == 0.1
    assert defaults.llm_answer_top_p == 0.9

    configured = Settings(
        _env_file=None,
        llm_ollama_base_url="http://localhost:11435",
        llm_ollama_model="local-test-model",
        llm_ollama_timeout_seconds=17.0,
        llm_answer_temperature=0.25,
        llm_answer_top_p=0.8,
    )
    provider = OllamaChatProvider.from_settings(configured)
    assert provider.base_url == "http://localhost:11435"
    assert provider.model == "local-test-model"
    assert provider.timeout == 17.0
    assert configured.llm_answer_temperature == 0.25
    assert configured.llm_answer_top_p == 0.8
