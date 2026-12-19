"""Tests for Stage 1 API schemas and explicit CORS origin settings."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.schemas.api import ChatResponse, HealthResponse
from app.schemas.evidence import EvidenceBundle
from app.schemas.answer import AnswerRequest
from app.schemas.verification import VerificationResult, VerifiedAnswer


def _abstention_result() -> VerificationResult:
    return VerificationResult(
        status="abstained",
        answer=VerifiedAnswer(
            query="Synthetic question",
            response_language="english",
            status="abstained",
            answer="No supported synthetic answer.",
            abstention_reason="no_supported_claims",
        ),
    )


def test_health_response_defaults_to_liveness_status() -> None:
    assert HealthResponse().model_dump() == {"status": "ok"}


def test_answer_request_accepts_legacy_shape_and_bounded_strict_history() -> None:
    assert AnswerRequest(query="Question").history == ()
    request = AnswerRequest(query="What about that?", history=[
        {"role": "user", "content": "Tell me about savings accounts."},
        {"role": "assistant", "content": "Context only."},
    ])
    assert len(request.history) == 2
    for history in (
        [{"role": "system", "content": "bad"}],
        [{"role": "user", "content": " "}],
        [{"role": "user", "content": "x" * 2001}],
        [{"role": "user", "content": "x"}] * 7,
        [{"role": "user", "content": "x", "extra": True}],
    ):
        with pytest.raises(ValidationError):
            AnswerRequest(query="Question", history=history)


def test_chat_response_composes_existing_verification_and_evidence_schemas() -> None:
    response = ChatResponse(
        verification=_abstention_result(),
        evidence=EvidenceBundle(
            status="no_retrieval_results", abstention_reason="no_evidence"
        ),
    )

    assert response.verification.status == "abstained"
    assert response.verification.answer.status == "abstained"
    assert response.evidence.status == "no_retrieval_results"
    assert response.model_config["extra"] == "forbid"


def test_chat_response_does_not_accept_raw_answer_response_as_verification() -> None:
    with pytest.raises(ValidationError):
        ChatResponse.model_validate(
            {
                "verification": {
                    "query": "Synthetic question",
                    "status": "answered",
                    "answer": "Unverified text",
                },
                "evidence": {
                    "status": "no_retrieval_results",
                    "abstention_reason": "no_evidence",
                },
            }
        )


def test_cors_origins_default_to_no_cross_origin_allowlist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A machine-level environment override is explicit configuration, not the
    # Settings default this test is intended to verify.
    monkeypatch.delenv("API_CORS_ORIGINS", raising=False)
    assert Settings(_env_file=None).api_cors_origins == ()


def test_cors_origins_are_explicit_normalized_and_deduplicated() -> None:
    settings = Settings(
        _env_file=None,
        api_cors_origins=(
            "http://localhost:5173/",
            "https://EXAMPLE.invalid:443",
            "http://localhost:5173",
        ),
    )

    assert settings.api_cors_origins == (
        "http://localhost:5173",
        "https://example.invalid",
    )


@pytest.mark.parametrize(
    "origin",
    [
        "*",
        "https://*.example.invalid",
        "https://example.invalid/path",
        "https://user@example.invalid",
        "ftp://example.invalid",
        "https://example.invalid:bad",
    ],
)
def test_invalid_or_wildcard_cors_origins_are_rejected(origin: str) -> None:
    with pytest.raises(ValidationError, match="api_cors_origins"):
        Settings(_env_file=None, api_cors_origins=(origin,))


def test_production_rejects_http_cors_origin() -> None:
    with pytest.raises(ValidationError, match="HTTPS"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url="postgresql+psycopg://fixture.invalid/dhara",
            api_cors_origins=("http://localhost:5173",),
        )
