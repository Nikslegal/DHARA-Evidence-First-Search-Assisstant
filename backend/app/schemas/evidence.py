"""Schemas for deterministic evidence preparation and citation traceability."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


PreparationStatus = Literal["prepared", "no_retrieval_results", "no_citable_evidence"]
AbstentionReason = Literal["no_evidence", "invalid_provenance"] | None
AssessmentState = Literal["not_assessed", "undated"]


class SourceMetadata(BaseModel):
    """Raw document and crawl-state metadata, keeping date fields distinct."""

    model_config = ConfigDict(frozen=True)

    document_id: int
    title: str | None = None
    source_url: str | None = None
    final_url: str | None = None
    canonical_url: str | None = None
    url_state_final_url: str | None = None
    url_state_canonical_url: str | None = None
    published_at: str | None = None
    lastmod: str | None = None
    last_modified_header: str | None = None
    etag: str | None = None
    fetched_at: datetime | None = None
    content_sha256: str | None = None


class Citation(BaseModel):
    """A stable reference to a validated source version."""

    model_config = ConfigDict(frozen=True)

    citation_id: str
    document_id: int
    title: str | None = None
    url: str
    content_sha256: str


class EvidenceItem(BaseModel):
    """A retrieved, citable chunk linked to its original document and rank data."""

    model_config = ConfigDict(frozen=True)

    evidence_id: str
    citation: Citation
    document_id: int
    chunk_id: int
    chunk_index: int
    text: str
    source_url: str
    final_url: str | None = None
    canonical_url: str | None = None
    title: str | None = None
    category: str
    section_heading: str | None = None
    page_number: int | None = None
    content_sha256: str
    fetched_at: datetime
    published_at: str | None = None
    lastmod: str | None = None
    last_modified_header: str | None = None
    etag: str | None = None
    bm25_rank: int | None = None
    vector_rank: int | None = None
    bm25_score: float | None = None
    vector_score: float | None = None
    rrf_score: float
    claim_support: AssessmentState = "not_assessed"
    conflict_assessment: AssessmentState = "not_assessed"
    freshness: AssessmentState = "undated"


class EvidenceBundle(BaseModel):
    """Prepared evidence context; prepared does not mean sufficient or verified."""

    model_config = ConfigDict(frozen=True)

    status: PreparationStatus
    abstention_reason: AbstentionReason = None
    evidence: tuple[EvidenceItem, ...] = ()
    citations: tuple[Citation, ...] = ()
    exclusions: dict[str, int] = Field(default_factory=dict)
    claim_support: AssessmentState = "not_assessed"
    conflict_assessment: AssessmentState = "not_assessed"
    freshness: AssessmentState = "not_assessed"
