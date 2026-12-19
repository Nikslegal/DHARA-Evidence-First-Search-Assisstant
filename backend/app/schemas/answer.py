"""Request and response schemas for evidence-grounded answer generation."""

from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictStr,
    field_validator,
    model_validator,
)

from app.schemas.evidence import Citation


AnswerLanguage = Literal["auto", "english", "hindi", "hinglish"]
ConversationRole = Literal["user", "assistant"]
ResolvedLanguage = Literal["english", "hindi", "hinglish"]
AnswerStatus = Literal["answered", "abstained"]
AnswerAbstentionReason = Literal[
    "no_evidence",
    "invalid_provenance",
    "invalid_evidence_bundle",
    "insufficient_evidence",
]
ClaimSupportStatus = Literal["not_assessed"]


class ConversationMessage(BaseModel):
    """One bounded conversational turn supplied only as context."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role: ConversationRole
    content: StrictStr = Field(min_length=1, max_length=2000)

    @field_validator("content")
    @classmethod
    def content_must_contain_non_whitespace(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("history content must contain non-whitespace text")
        return value


class AnswerRequest(BaseModel):
    """User question and language preference supplied to the generation engine."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    query: StrictStr = Field(min_length=1, max_length=4000)
    requested_language: AnswerLanguage = "auto"
    max_output_tokens: int = Field(default=2048, ge=1, le=2048)
    history: tuple[ConversationMessage, ...] = Field(default=(), max_length=6)

    @field_validator("query")
    @classmethod
    def query_must_contain_non_whitespace(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("query must contain non-whitespace text")
        return value


class AnswerClaim(BaseModel):
    """One generated factual statement and its backend-resolved references."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    claim_id: StrictStr = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    text: StrictStr = Field(min_length=1, max_length=4000)
    evidence_ids: tuple[StrictStr, ...] = Field(min_length=1)
    citation_ids: tuple[StrictStr, ...] = Field(min_length=1)
    support_status: ClaimSupportStatus = "not_assessed"

    @field_validator("text")
    @classmethod
    def text_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("claim text must contain non-whitespace text")
        return value

    @model_validator(mode="after")
    def reference_lists_must_be_unique(self) -> "AnswerClaim":
        if len(self.evidence_ids) != len(set(self.evidence_ids)):
            raise ValueError("evidence_ids must be unique")
        if len(self.citation_ids) != len(set(self.citation_ids)):
            raise ValueError("citation_ids must be unique")
        return self


class AnswerResponse(BaseModel):
    """Grounded answer or deterministic abstention with resolved citations."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    query: str
    requested_language: AnswerLanguage
    response_language: ResolvedLanguage
    status: AnswerStatus
    answer: str
    claims: tuple[AnswerClaim, ...] = ()
    citations: tuple[Citation, ...] = ()
    abstention_reason: AnswerAbstentionReason | None = None
    support_status: ClaimSupportStatus = "not_assessed"

    @field_validator("query", "answer")
    @classmethod
    def required_text_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text must contain non-whitespace characters")
        return value

    @model_validator(mode="after")
    def response_references_must_be_consistent(self) -> "AnswerResponse":
        citation_ids = [citation.citation_id for citation in self.citations]
        if len(citation_ids) != len(set(citation_ids)):
            raise ValueError("response citations must have unique IDs")
        known_citations = set(citation_ids)
        referenced_citations = {
            citation_id for claim in self.claims for citation_id in claim.citation_ids
        }
        if self.status == "answered":
            if not self.claims or not self.citations or self.abstention_reason is not None:
                raise ValueError("answered responses require claims and citations")
            if self.answer != "\n".join(claim.text for claim in self.claims):
                raise ValueError("answer text must be rendered from its atomic claims")
            if referenced_citations != known_citations or not referenced_citations:
                raise ValueError("response citations must resolve exactly from its claims")
        elif self.claims or self.citations or self.abstention_reason is None:
            raise ValueError("abstained responses cannot contain claims or citations")
        return self
