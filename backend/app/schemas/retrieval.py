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


class VectorRetrievedChunk(RetrievedChunk):
    """A stored evidence chunk ranked by cosine similarity to a query embedding."""

    similarity_score: float


class BM25RetrievedChunk(RetrievedChunk):
    """A lexical retrieval result with its original SQLite BM25 score."""

    bm25_score: float


class PostgreSQLLexicalRetrievedChunk(RetrievedChunk):
    """A PostgreSQL lexical result scored with ts_rank_cd, not BM25."""

    ts_rank_cd_score: float


class HybridRetrievedChunk(RetrievedChunk):
    """A chunk ranked by Reciprocal Rank Fusion of BM25 and vector results."""

    bm25_rank: int | None
    vector_rank: int | None
    bm25_score: float | None
    vector_score: float | None
    rrf_score: float
