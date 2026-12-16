"""HTTP API response schemas composed from existing DHARA domain schemas."""

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.schemas.evidence import EvidenceBundle
from app.schemas.verification import VerificationResult


class HealthResponse(BaseModel):
    """Process liveness response; it does not imply model or database readiness."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["ok"] = "ok"


class ChatResponse(BaseModel):
    """Verified answer outcome and its prepared, provenance-bearing evidence."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    verification: VerificationResult
    evidence: EvidenceBundle
    conversation_id: UUID


def to_public_chat_response(response: ChatResponse) -> ChatResponse:
    """Keep the response schema while omitting internal verifier diagnostics."""
    return ChatResponse(
        verification=VerificationResult(
            status=response.verification.status,
            answer=response.verification.answer,
            accepted_claims=response.verification.accepted_claims,
        ),
        evidence=response.evidence,
        conversation_id=response.conversation_id,
    )


def serialize_public_chat_snapshot(response: ChatResponse) -> dict[str, Any]:
    """Serialize only public response fields needed to replay a chat turn."""
    public_response = to_public_chat_response(response)
    return {
        "verification": {
            "status": public_response.verification.status,
            "answer": public_response.verification.answer.model_dump(mode="json"),
            "accepted_claims": [
                claim.model_dump(mode="json")
                for claim in public_response.verification.accepted_claims
            ],
        },
        "evidence": public_response.evidence.model_dump(mode="json"),
        "conversation_id": str(public_response.conversation_id),
    }


class APIErrorResponse(BaseModel):
    """Sanitized HTTP error body; internal exception details are never included."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    detail: str


class RequestValidationIssue(BaseModel):
    """One FastAPI/Pydantic request validation issue."""

    model_config = ConfigDict(frozen=True, extra="allow")

    loc: tuple[str | int, ...]
    msg: str
    type: str
    input: Any | None = None
    ctx: dict[str, Any] | None = None


class RequestValidationErrorResponse(BaseModel):
    """FastAPI's standard request validation response structure."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    detail: tuple[RequestValidationIssue, ...]
