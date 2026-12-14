"""HTTP API response schemas composed from existing DHARA domain schemas."""

from typing import Any, Literal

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
