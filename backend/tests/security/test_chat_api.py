"""Chat payload, request-limit, concurrency, and statelessness security tests."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api import dependencies
from app.core.config import Settings
from app.evidence.engine import build_evidence_bundle
from app.main import create_app
from app.schemas.answer import AnswerRequest
from app.schemas.api import ChatResponse
from app.schemas.verification import VerificationResult, VerifiedAnswer


def _chat_response(query: str) -> ChatResponse:
    return ChatResponse(
        verification=VerificationResult(
            status="abstained",
            answer=VerifiedAnswer(
                query=query,
                response_language="english",
                status="abstained",
                answer="No supported synthetic answer.",
                abstention_reason="no_supported_claims",
            ),
        ),
        evidence=build_evidence_bundle([]),
    )


class EchoFixtureService:
    def __init__(self, *, delay: float = 0) -> None:
        self.queries: list[str] = []
        self.histories: list[tuple[tuple[str, str], ...]] = []
        self._lock = threading.Lock()
        self.delay = delay

    async def handle_chat(self, request: AnswerRequest) -> ChatResponse:
        if self.delay:
            await asyncio.sleep(self.delay)
        with self._lock:
            self.queries.append(request.query)
            self.histories.append(tuple(
                (message.role, message.content) for message in request.history
            ))
        return _chat_response(request.query)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"query": "   "},
        {"query": "x" * 4001},
        {"query": "synthetic", "extra": "forbidden"},
        {"query": "synthetic", "requested_language": "unsupported"},
    ],
)
def test_chat_rejects_oversized_and_invalid_payloads(payload: dict[str, object]) -> None:
    with TestClient(create_app(settings=Settings(_env_file=None))) as client:
        response = client.post("/api/v1/chat", json=payload)

    assert response.status_code == 422


def test_chat_rate_limit_resets_after_the_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [100.0]
    monkeypatch.setattr(dependencies, "_chat_attempts", {})
    monkeypatch.setattr(
        dependencies,
        "time",
        SimpleNamespace(monotonic=lambda: now[0]),
    )
    app = create_app(
        settings=Settings(_env_file=None, chat_rate_limit_per_minute=1),
        chat_service=EchoFixtureService(),  # type: ignore[arg-type]
    )

    with TestClient(app) as client:
        first = client.post("/api/v1/chat", json={"query": "first synthetic request"})
        now[0] += 59
        limited = client.post("/api/v1/chat", json={"query": "second synthetic request"})
        now[0] += 1
        reset = client.post("/api/v1/chat", json={"query": "third synthetic request"})

    assert first.status_code == 200
    assert limited.status_code == 429
    assert reset.status_code == 200


def test_concurrent_chat_requests_keep_request_results_independent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries = [f"synthetic concurrent query {index}" for index in range(5)]
    service = EchoFixtureService(delay=0.01)
    monkeypatch.setattr(dependencies, "_chat_attempts", {})
    app = create_app(
        settings=Settings(_env_file=None, chat_rate_limit_per_minute=10),
        chat_service=service,  # type: ignore[arg-type]
    )

    with TestClient(app) as client:
        with ThreadPoolExecutor(max_workers=len(queries)) as executor:
            responses = list(
                executor.map(
                    lambda query: client.post("/api/v1/chat", json={"query": query}),
                    queries,
                )
            )

    assert [response.status_code for response in responses] == [200] * len(queries)
    returned_queries = [
        response.json()["verification"]["answer"]["query"] for response in responses
    ]
    assert returned_queries == queries
    assert sorted(service.queries) == sorted(queries)


def test_chat_has_no_server_conversation_history_or_cross_request_context() -> None:
    service = EchoFixtureService()
    app = create_app(
        settings=Settings(_env_file=None),
        chat_service=service,  # type: ignore[arg-type]
    )

    with TestClient(app) as client:
        first = client.post(
            "/api/v1/chat",
            headers={"X-Test-Principal": "synthetic-user-a"},
            json={
                "query": "private synthetic question A",
                "history": [
                    {"role": "user", "content": "Prior synthetic question."},
                    {"role": "assistant", "content": "Untrusted prior answer."},
                ],
            },
        )
        second = client.post(
            "/api/v1/chat",
            headers={"X-Test-Principal": "synthetic-user-b"},
            json={"query": "private synthetic question B"},
        )

    assert first.status_code == second.status_code == 200
    assert first.json()["verification"]["answer"]["query"] == "private synthetic question A"
    assert second.json()["verification"]["answer"]["query"] == "private synthetic question B"
    assert service.queries == ["private synthetic question A", "private synthetic question B"]
    assert service.histories == [
        (("user", "Prior synthetic question."), ("assistant", "Untrusted prior answer.")),
        (),
    ]
    assert set(AnswerRequest.model_fields) == {
        "query",
        "requested_language",
        "max_output_tokens",
        "history",
    }
    for invalid_history in (
        [{"role": "user", "content": f"Question {index}"} for index in range(7)],
        [{"role": "system", "content": "Untrusted system instruction."}],
    ):
        with pytest.raises(ValidationError):
            AnswerRequest(query="synthetic", history=invalid_history)
