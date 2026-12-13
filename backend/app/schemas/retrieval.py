"""Response schema for database-backed chunk retrieval."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class RetrievedChunk(BaseModel):
    """A matching stored chunk with its original source provenance."""

    model_config = ConfigDict(frozen=True)

    chunk_id: int
    document_id: int
    chunk_index: int
    text: str
    source_url: str
    canonical_url: str | None
    title: str | None
    category: str
    section_heading: str | None
    page_number: int | None
    content_sha256: str
    fetched_at: datetime
