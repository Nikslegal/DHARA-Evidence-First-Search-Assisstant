"""Pydantic schemas for HTTP fetching, content extraction, and crawl checkpoints."""

from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, Field


class ExtractedHeading(BaseModel):
    """Structured HTML heading extracted from a page."""

    level: str
    text: str


class ExtractedPage(BaseModel):
    """Single page extracted from a PDF document with preserved 1-based page number."""

    page_number: int = Field(ge=1)
    text: str


class ExtractedContent(BaseModel):
    """Normalized extraction output for HTML, blog, or PDF documents."""

    source_url: str
    final_url: str
    canonical_url: str | None = None
    category: str
    content_type: str
    title: str | None = None
    headings: list[ExtractedHeading] = Field(default_factory=list)
    published_at: str | None = None
    extracted_text: str
    extractor_used: str
    word_count: int = Field(ge=0)
    page_count: int | None = None
    pages: list[ExtractedPage] = Field(default_factory=list)
    discovered_pdf_urls: list[str] = Field(default_factory=list)
    content_sha256: str
    fetched_at: datetime


class FetchResult(BaseModel):
    """Result of politely fetching a single URL with retry and access safeguards."""

    requested_url: str
    final_url: str
    outcome: str  # "fetched", "failed", "skipped"
    reason: str
    http_status: int | None = None
    content_type: str | None = None
    content_bytes: bytes = b""
    content_sha256: str | None = None
    etag: str | None = None
    last_modified_header: str | None = None
    retry_count: int = 0
    fetched_at: datetime


class CrawlRunSummary(BaseModel):
    """Summary of a smoke, full, or resume crawl execution."""

    run_id: str
    mode: str
    status: str
    db_path: str
    batches_completed: int
    processed_in_run: int
    success_in_run: int
    failed_in_run: int
    skipped_in_run: int
    total_db_urls: int
    db_success_total: int
    db_failed_total: int
    db_skipped_total: int
    db_pending_total: int
    discovered_pdfs_queued: int = 0
    discovered_pdfs_skipped: int = 0
    failure_reason_counts: dict[str, int] = Field(default_factory=dict)


class ChunkData(BaseModel):
    """Normalized chunk payload produced from a CrawledDocument before persistence."""

    document_id: int
    chunk_index: int = Field(ge=0)
    chunk_hash: str
    text: str
    token_count: int = Field(ge=0)
    char_count: int = Field(ge=0)
    source_url: str
    canonical_url: str | None = None
    title: str | None = None
    category: str
    section_heading: str | None = None
    page_number: int | None = Field(default=None, ge=1)
    content_sha256: str
    fetched_at: datetime


class IndexingSummary(BaseModel):
    """Summary of an idempotent document chunking/indexing run."""

    db_path: str
    documents_scanned: int
    documents_indexed: int
    documents_reindexed: int
    documents_skipped_unchanged: int
    documents_empty: int
    chunks_created: int
    chunks_deleted: int
    total_chunks_in_db: int
    documents_excluded: int = 0
