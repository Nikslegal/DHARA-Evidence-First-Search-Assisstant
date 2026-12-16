"""Offline tests for the FastAPI application and routes."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

from app.api.dependencies import get_chat_service
from app.core.config import Settings
from app.database.runtime import DatabaseRuntime
from app.database.session import create_db_engine, create_session_factory
from app.database.session import create_sqlite_engine, init_db
from app.generation import AnswerProviderError
from app.llm import GenerationRequest, GenerationResult
from app.main import create_app
from app.retrieval.hybrid_engine import HybridRetrievalError
from app.schemas.answer import AnswerRequest
from app.schemas.retrieval import HybridRetrievedChunk
from app.services.chat import ChatOrchestrationError, ChatService
from app.services.conversation import ConversationService
from app.verification import VerificationError
from app.schemas.evidence import EvidenceBundle
from app.schemas.verification import (
    VerificationResult,
    VerifiedAnswer,
    VerifiedAnswerClaim,
)
from app.schemas.api import ChatResponse
from app.evidence.engine import build_evidence_bundle


def _chat_response(*, verification_status: str = "verified") -> ChatResponse:
    chunk = HybridRetrievedChunk(
        chunk_id=2,
        document_id=3,
        chunk_index=0,
        text="Synthetic fixture statement.",
        source_url="https://au.bank.in/fixture",
        canonical_url="https://au.bank.in/fixture",
        title="Synthetic fixture",
        category="fixture",
        section_heading=None,
        page_number=None,
        content_sha256="b" * 64,
        fetched_at=datetime(2025, 1, 1, tzinfo=UTC),
        bm25_rank=1,
        vector_rank=1,
        bm25_score=-0.4,
        vector_score=0.8,
        rrf_score=0.03,
    )
    evidence: EvidenceBundle = build_evidence_bundle([chunk])
    item = evidence.evidence[0]
    if verification_status in {"abstained", "verification_failed"}:
        answer = VerifiedAnswer(
            query="What does the fixture state?",
            response_language="english",
            status="abstained",
            answer="I could not verify an answer from the supplied evidence.",
            abstention_reason="verification_unavailable"
            if verification_status == "verification_failed"
            else "no_supported_claims",
        )
        verification = VerificationResult(
            status=verification_status,
            answer=answer,
        )
    else:
        claim = VerifiedAnswerClaim(
            claim_id="c1",
            text="The fixture contains a synthetic statement.",
            evidence_ids=(item.evidence_id,),
            citation_ids=(item.citation.citation_id,),
        )
        answer = VerifiedAnswer(
            query="What does the fixture state?",
            response_language="english",
            status="answered",
            answer=claim.text,
            claims=(claim,),
            citations=(item.citation,),
        )
        verification = VerificationResult(
            status=verification_status,
            answer=answer,
            accepted_claims=(claim,),
        )
    return ChatResponse(
        verification=verification, evidence=evidence, conversation_id=uuid4()
    )


class FakeChatService:
    def __init__(self, response: ChatResponse | None = None, error: Exception | None = None):
        self.response = response or _chat_response()
        self.error = error
        self.requests: list[AnswerRequest] = []
        self.closed = False

    async def handle_chat(self, request: AnswerRequest) -> ChatResponse:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return self.response

    async def aclose(self) -> None:
        self.closed = True


def test_application_startup_and_shutdown_close_app_owned_service() -> None:
    service = FakeChatService()
    app = create_app(
        settings=Settings(_env_file=None, database_url=None),
        chat_service=service,
    )  # type: ignore[arg-type]
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert service.closed is False
    assert service.closed is True


def test_get_health_returns_liveness_schema() -> None:
    with TestClient(
        create_app(settings=Settings(_env_file=None, database_url=None))
    ) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_post_chat_returns_existing_verified_response_shape() -> None:
    service = FakeChatService()
    app = create_app(
        settings=Settings(_env_file=None, database_url=None),
        chat_service=service,
    )  # type: ignore[arg-type]
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/chat",
            json={"query": "What does the fixture state?", "requested_language": "english"},
        )
    assert response.status_code == 200
    body = response.json()
    assert UUID(body["conversation_id"])
    assert body["verification"]["answer"]["status"] == "answered"
    assert body["verification"]["answer"]["claims"][0]["support_status"] == "supported"
    assert body["evidence"]["evidence"][0]["chunk_id"] == 2
    assert "answer" not in body
    assert service.requests == [
        AnswerRequest(query="What does the fixture state?", requested_language="english")
    ]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"query": "   "},
        {"query": "x" * 4001},
        {"query": "valid", "unexpected": "forbidden"},
        {"query": "valid", "requested_language": "French"},
    ],
)
def test_chat_request_validation_uses_fastapi_422(payload: dict[str, object]) -> None:
    with TestClient(
        create_app(settings=Settings(_env_file=None, database_url=None))
    ) as client:
        response = client.post("/api/v1/chat", json=payload)
    assert response.status_code == 422


def test_empty_evidence_and_abstention_are_preserved() -> None:
    abstention = _chat_response(verification_status="abstained")
    app = create_app(
        settings=Settings(_env_file=None, database_url=None),
        chat_service=FakeChatService(abstention),  # type: ignore[arg-type]
    )
    with TestClient(app) as client:
        response = client.post("/api/v1/chat", json={"query": "No evidence?"})
    assert response.status_code == 200
    assert response.json()["verification"]["answer"]["status"] == "abstained"
    assert response.json()["verification"]["answer"]["claims"] == []


def test_verification_failure_is_returned_as_fail_closed_abstention() -> None:
    failed = _chat_response(verification_status="verification_failed")
    app = create_app(
        settings=Settings(_env_file=None, database_url=None),
        chat_service=FakeChatService(failed),  # type: ignore[arg-type]
    )
    with TestClient(app) as client:
        response = client.post("/api/v1/chat", json={"query": "Synthetic query"})
    assert response.status_code == 200
    assert response.json()["verification"]["status"] == "verification_failed"
    assert response.json()["verification"]["answer"]["status"] == "abstained"


@pytest.mark.parametrize(
    ("error", "expected_status", "expected_detail"),
    [
        (
            HybridRetrievalError("BM25"),
            503,
            "Evidence retrieval is temporarily unavailable.",
        ),
        (
            AnswerProviderError("private query and prompt data"),
            503,
            "Evidence-based answer generation is temporarily unavailable.",
        ),
        (
            VerificationError("private verifier response"),
            503,
            "Claim verification is temporarily unavailable.",
        ),
        (
            ChatOrchestrationError("private orchestration detail"),
            502,
            "The answer could not be verified safely.",
        ),
        (
            RuntimeError("private database path and query data"),
            500,
            "The chat request could not be completed.",
        ),
    ],
)
def test_service_failures_map_to_safe_http_errors(
    error: Exception, expected_status: int, expected_detail: str
) -> None:
    service = FakeChatService(error=error)
    app = create_app(
        settings=Settings(_env_file=None, database_url=None),
        chat_service=service,
    )  # type: ignore[arg-type]
    with TestClient(app) as client:
        response = client.post("/api/v1/chat", json={"query": "Do not echo me"})
    assert response.status_code == expected_status
    assert response.json() == {"detail": expected_detail}
    assert "private" not in response.text
    assert "Do not echo me" not in response.text


def test_dependency_override_injects_fake_chat_service() -> None:
    service = FakeChatService()
    app = create_app(settings=Settings(_env_file=None, database_url=None))
    app.dependency_overrides[get_chat_service] = lambda: service  # type: ignore[assignment]
    with TestClient(app) as client:
        response = client.post("/api/v1/chat", json={"query": "Override works"})
    assert response.status_code == 200
    assert service.requests[0].query == "Override works"


def test_cors_allows_only_configured_origin() -> None:
    settings = Settings(
        _env_file=None,
        database_url=None,
        api_cors_origins=("http://localhost:5173",),
    )
    with TestClient(create_app(settings=settings)) as client:
        allowed = client.options(
            "/api/v1/chat",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
            },
        )
        denied = client.get("/health", headers={"Origin": "http://evil.invalid"})
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-credentials" not in allowed.headers
    assert "access-control-allow-origin" not in denied.headers


def test_cors_with_no_configured_origins_does_not_reflect_origin() -> None:
    with TestClient(
        create_app(settings=Settings(_env_file=None, database_url=None))
    ) as client:
        response = client.get("/health", headers={"Origin": "http://localhost:5173"})
    assert "access-control-allow-origin" not in response.headers


def test_openapi_documents_chat_success_and_safe_error_responses() -> None:
    schema = create_app(
        settings=Settings(_env_file=None, database_url=None)
    ).openapi()
    operation = schema["paths"]["/api/v1/chat"]["post"]
    assert operation["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/AnswerRequest"
    }

    responses = operation["responses"]
    assert set(("200", "404", "409", "422", "502", "503", "500")).issubset(responses)
    assert responses["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ChatResponse"
    }
    assert responses["422"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/RequestValidationErrorResponse"
    }
    assert responses["404"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/APIErrorResponse"
    }
    assert responses["409"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/APIErrorResponse"
    }
    for code in ("500", "502", "503"):
        response = responses[code]
        assert response["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/APIErrorResponse"
        }
        example = response["content"]["application/json"]["example"]
        assert set(example) == {"detail"}
        assert not any(
            secret in repr(example).lower()
            for secret in ("traceback", "prompt", "database path", "evidence text")
        )

    components = schema["components"]["schemas"]
    assert "AnswerResponse" not in components
    assert components["ChatResponse"]["properties"]["verification"]["$ref"] == (
        "#/components/schemas/VerificationResult"
    )
    assert components["VerificationResult"]["properties"]["answer"]["$ref"] == (
        "#/components/schemas/VerifiedAnswer"
    )


def test_health_does_not_access_sqlite_or_construct_ollama(monkeypatch) -> None:
    import sqlite3

    from app.llm.ollama import OllamaChatProvider

    def unexpected(*_args, **_kwargs):
        raise AssertionError("health must not access storage or Ollama")

    monkeypatch.setattr(sqlite3, "connect", unexpected)
    monkeypatch.setattr(OllamaChatProvider, "from_settings", unexpected)
    with TestClient(
        create_app(settings=Settings(_env_file=None, database_url=None))
    ) as client:
        response = client.get("/health")
    assert response.status_code == 200


def test_unexpected_error_does_not_return_traceback_or_exception_detail() -> None:
    app = create_app(
        settings=Settings(_env_file=None, database_url=None),
        chat_service=FakeChatService(error=RuntimeError("secret traceback detail")),  # type: ignore[arg-type]
    )
    with TestClient(app) as client:
        response = client.post("/api/v1/chat", json={"query": "Synthetic query"})
    assert response.status_code == 500
    assert "secret traceback detail" not in response.text


def test_chat_without_database_returns_clear_unavailable_response() -> None:
    with TestClient(
        create_app(settings=Settings(_env_file=None, database_url=None))
    ) as client:
        response = client.post(
            "/api/v1/chat",
            json={"query": "Do not synthesize an answer without a database"},
        )

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Chat requests require an explicitly configured database."
    }


def test_postgresql_chat_uses_injected_pipeline_without_sqlite_fallback(
    tmp_path: Path,
) -> None:
    engine = create_db_engine(
        "postgresql+psycopg://dhara:unused@example.invalid:5432/dhara"
    )
    database = DatabaseRuntime(engine, create_session_factory(engine))
    calls: list[tuple[str, DatabaseRuntime]] = []

    class FakeProvider:
        def __init__(self) -> None:
            self.calls = 0
            self.closed = False

        async def generate(self, request: GenerationRequest) -> GenerationResult:
            self.calls += 1
            payload = json.loads(request.messages[-1].content.split("\n", 1)[1])
            if self.calls == 1:
                evidence_id = payload["evidence"][0]["evidence_id"]
                result = {
                    "status": "answered",
                    "language": "english",
                    "abstention_reason": None,
                    "claims": [{
                        "claim_id": "c1",
                        "text": "The fixture contains a synthetic statement.",
                        "evidence_ids": [evidence_id],
                    }],
                }
            else:
                evidence_id = next(
                    item["evidence_id"]
                    for item in payload["evidence"]
                    if item["cited_for_claim"]
                )
                result = {
                    "status": "supported",
                    "explanation": "Synthetic assessment.",
                    "supporting_evidence_ids": [evidence_id],
                    "contradicting_evidence_ids": [],
                    "supporting_quotes": [],
                }
            return GenerationResult(text=json.dumps(result), model="fake")

        async def aclose(self) -> None:
            self.closed = True

    provider = FakeProvider()

    def retrieve(_query: str, *, top_k: int, database: DatabaseRuntime):
        calls.append(("retrieve", database))
        assert top_k == 5
        return [
            HybridRetrievedChunk(
                chunk_id=2,
                document_id=3,
                chunk_index=0,
                text="Synthetic fixture statement.",
                source_url="https://au.bank.in/fixture",
                canonical_url="https://au.bank.in/fixture",
                title="Synthetic fixture",
                category="fixture",
                section_heading=None,
                page_number=None,
                content_sha256="b" * 64,
                fetched_at=datetime(2025, 1, 1, tzinfo=UTC),
                bm25_rank=1,
                vector_rank=1,
                bm25_score=-0.4,
                vector_score=0.8,
                rrf_score=0.03,
            )
        ]

    def load_metadata(document_ids, *, database: DatabaseRuntime):
        calls.append(("metadata", database))
        assert document_ids == (3,)
        return {}

    try:
        conversation_engine = create_sqlite_engine(
            tmp_path / "postgres-chat-conversations.sqlite3"
        )
        init_db(conversation_engine)
        conversation_database = DatabaseRuntime(
            conversation_engine, create_session_factory(conversation_engine)
        )
        service = ChatService(
            database=database,
            provider_factory=lambda: provider,
            retriever=retrieve,
            metadata_loader=load_metadata,
            conversation_service=ConversationService(conversation_database),
        )
        with TestClient(
            create_app(
                settings=Settings(_env_file=None, database_url=None),
                chat_service=service,
            )
        ) as client:
            response = client.post(
                "/api/v1/chat",
                json={"query": "What does the fixture state?"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["verification"]["status"] == "verified"
        assert body["verification"]["answer"]["status"] == "answered"
        assert (
            body["verification"]["answer"]["claims"][0]["support_status"]
            == "supported"
        )
        assert body["evidence"]["status"] == "prepared"
        assert body["evidence"]["evidence"][0]["chunk_id"] == 2
        assert (
            body["evidence"]["evidence"][0]["source_url"]
            == "https://au.bank.in/fixture"
        )
        assert len(body["evidence"]["citations"]) == 1
        assert "answer" not in body
        assert provider.calls == 2
        assert provider.closed
        assert [name for name, _ in calls] == ["retrieve", "metadata"]
        assert calls[0][1] is database
        assert calls[1][1] is database
    finally:
        engine.dispose()
        if "conversation_engine" in locals():
            conversation_engine.dispose()
