"""Typed claim-level evidence verification results."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator

from app.schemas.answer import AnswerClaim, ResolvedLanguage
from app.schemas.evidence import Citation


ClaimVerificationStatus = Literal["supported", "contradicted", "insufficient", "not_assessed"]
VerificationStatus = Literal["verified", "partial", "abstained", "verification_failed"]
VerifiedAnswerStatus = Literal["answered", "abstained"]
VerificationAbstentionReason = Literal["no_supported_claims", "verification_unavailable"]


class ClaimVerification(BaseModel):
    """One claim's model assessment, constrained to the supplied evidence."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    claim_id: StrictStr
    cited_evidence_ids: tuple[StrictStr, ...]
    status: ClaimVerificationStatus
    explanation: StrictStr
    supporting_evidence_ids: tuple[StrictStr, ...] = ()
    contradicting_evidence_ids: tuple[StrictStr, ...] = ()
    conflict_detected: bool = False


class VerifiedAnswerClaim(BaseModel):
    """Answer claim accepted by the verifier and traceable to its sources."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    claim_id: StrictStr
    text: StrictStr
    evidence_ids: tuple[StrictStr, ...]
    citation_ids: tuple[StrictStr, ...]
    support_status: Literal["supported"] = "supported"


class VerifiedAnswer(BaseModel):
    """Safe user-facing answer containing supported claims only, or abstention."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    query: StrictStr
    response_language: ResolvedLanguage
    status: VerifiedAnswerStatus
    answer: StrictStr
    claims: tuple[VerifiedAnswerClaim, ...] = ()
    citations: tuple[Citation, ...] = ()
    abstention_reason: VerificationAbstentionReason | None = None


class VerificationResult(BaseModel):
    """Auditable outcomes, including claims removed from the final answer."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: VerificationStatus
    answer: VerifiedAnswer
    claim_results: tuple[ClaimVerification, ...] = ()
    accepted_claims: tuple[VerifiedAnswerClaim, ...] = ()
    rejected_claims: tuple[AnswerClaim, ...] = ()
    unresolved_claims: tuple[AnswerClaim, ...] = ()
    conflicting_claims: tuple[AnswerClaim, ...] = ()
    failure_reason: str | None = Field(default=None, max_length=300)


class EvidenceQuote(BaseModel):
    """Optional verifier quote, checked verbatim against its source excerpt."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    evidence_id: StrictStr
    quote: StrictStr = Field(min_length=1, max_length=1000)

    @field_validator("quote")
    @classmethod
    def quote_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("quote must contain non-whitespace text")
        return value
