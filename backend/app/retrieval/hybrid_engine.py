"""Hybrid retrieval that fuses independent BM25 and E5 vector rankings."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Callable

from app.core.config import get_settings
from app.database.runtime import DatabaseRuntime
from app.retrieval.database import resolve_database_path
from app.retrieval.engine import (
    search_chunks_postgresql_with_scores,
    search_chunks_with_scores,
)
from app.retrieval.vector_engine import QueryEmbedder, search_chunks_by_vector
from app.schemas.retrieval import (
    BM25RetrievedChunk,
    HybridRetrievedChunk,
    PostgreSQLLexicalRetrievedChunk,
    RetrievedChunk,
    VectorRetrievedChunk,
)


LexicalRetrievedChunk = BM25RetrievedChunk | PostgreSQLLexicalRetrievedChunk
LexicalRetriever = Callable[..., list[LexicalRetrievedChunk]]
VectorRetriever = Callable[..., list[VectorRetrievedChunk]]
logger = logging.getLogger(__name__)


@dataclass
class _FusionEntry:
    chunk: RetrievedChunk
    bm25_rank: int | None = None
    vector_rank: int | None = None
    bm25_score: float | None = None
    vector_score: float | None = None


class HybridRetrievalError(RuntimeError):
    """Raised when a required hybrid retriever fails."""

    def __init__(self, retriever: str) -> None:
        self.retriever = retriever
        super().__init__(f"{retriever} retrieval failed")


def _validate_embedder_configuration(embedder: QueryEmbedder | None) -> None:
    if embedder is None:
        return
    settings = get_settings()
    if getattr(embedder, "model_id", None) != settings.planned_embedding_model:
        raise ValueError("embedder model_id does not match the configured embedding model")
    dimension = getattr(embedder, "dimension", None)
    if (
        isinstance(dimension, bool)
        or not isinstance(dimension, int)
        or dimension != settings.planned_embedding_dim
    ):
        raise ValueError("embedder dimension does not match the configured embedding dimension")


def search_chunks_hybrid(
    query: str,
    *,
    top_k: int = 5,
    rrf_k: int = 60,
    max_chunks_per_document: int = 2,
    candidate_pool_multiplier: int = 4,
    db_path: Path | str | None = None,
    database: DatabaseRuntime | None = None,
    bm25_retriever: LexicalRetriever | None = None,
    vector_retriever: VectorRetriever | None = None,
    embedder: QueryEmbedder | None = None,
) -> list[HybridRetrievedChunk]:
    """Fuse BM25 and vector ranks with equal-weight Reciprocal Rank Fusion.

    Each retriever contributes ``1 / (rrf_k + one_based_rank)``. Retrieval is
    all-or-nothing: a failure from either method raises ``HybridRetrievalError``.
    """
    if not isinstance(query, str):
        raise TypeError("query must be a string")
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
        raise ValueError("top_k must be a positive integer")
    if isinstance(rrf_k, bool) or not isinstance(rrf_k, int) or rrf_k < 1:
        raise ValueError("rrf_k must be a positive integer")
    if isinstance(max_chunks_per_document, bool) or not isinstance(max_chunks_per_document, int) or max_chunks_per_document < 1:
        raise ValueError("max_chunks_per_document must be a positive integer")
    if isinstance(candidate_pool_multiplier, bool) or not isinstance(candidate_pool_multiplier, int) or candidate_pool_multiplier < 1:
        raise ValueError("candidate_pool_multiplier must be a positive integer")
    _validate_embedder_configuration(embedder)
    if not query.strip():
        return []

    if database is None:
        resolved_db_path = resolve_database_path(db_path)
        lexical_search = bm25_retriever or search_chunks_with_scores
        lexical_error_name = "BM25"
    elif database.dialect == "sqlite":
        resolved_db_path = database.sqlite_path
        lexical_search = bm25_retriever or search_chunks_with_scores
        lexical_error_name = "BM25"
    elif database.dialect == "postgresql":
        # Keep the scored PostgreSQL type so lexical rank/provenance are retained.
        # ts_rank_cd is deliberately not copied into the public bm25_score field.
        resolved_db_path = None
        lexical_search = bm25_retriever or search_chunks_postgresql_with_scores
        lexical_error_name = "Lexical"
    else:
        raise HybridRetrievalError("Database backend is unsupported")
    vector_search = (
        vector_retriever if vector_retriever is not None else search_chunks_by_vector
    )

    try:
        # A bounded over-fetch gives document diversification room to fill top_k.
        candidate_top_k = min(top_k * candidate_pool_multiplier, 1000)
        lexical_kwargs = {"top_k": candidate_top_k}
        if resolved_db_path is not None:
            lexical_kwargs["db_path"] = resolved_db_path
        if database is not None:
            lexical_kwargs["database"] = database
        lexical_results = lexical_search(query, **lexical_kwargs)
    except Exception as exc:
        raise HybridRetrievalError(lexical_error_name) from exc

    try:
        vector_kwargs = {
            "top_k": candidate_top_k,
            "embedder": embedder,
        }
        if resolved_db_path is not None:
            vector_kwargs["db_path"] = resolved_db_path
        if database is not None:
            vector_kwargs["database"] = database
        vector_results = vector_search(query, **vector_kwargs)
    except Exception as exc:
        logger.exception("Hybrid vector retrieval failed; retriever=Vector")
        raise HybridRetrievalError("Vector") from exc

    combined: dict[int, _FusionEntry] = {}
    seen_lexical: set[int] = set()
    for rank, result in enumerate(lexical_results, start=1):
        if result.chunk_id in seen_lexical:
            continue
        seen_lexical.add(result.chunk_id)
        lexical_score = (
            result.bm25_score
            if isinstance(result, BM25RetrievedChunk)
            else None
        )
        combined[result.chunk_id] = _FusionEntry(
            chunk=result,
            bm25_rank=rank,
            bm25_score=lexical_score,
        )

    seen_vector: set[int] = set()
    for rank, result in enumerate(vector_results, start=1):
        if result.chunk_id in seen_vector:
            continue
        seen_vector.add(result.chunk_id)
        entry = combined.setdefault(result.chunk_id, _FusionEntry(chunk=result))
        entry.vector_rank = rank
        entry.vector_score = result.similarity_score

    ranked: list[HybridRetrievedChunk] = []
    for chunk_id, entry in combined.items():
        rrf_score = 0.0
        if entry.bm25_rank is not None:
            rrf_score += 1.0 / (rrf_k + entry.bm25_rank)
        if entry.vector_rank is not None:
            rrf_score += 1.0 / (rrf_k + entry.vector_rank)
        chunk = entry.chunk
        ranked.append(
            HybridRetrievedChunk(
                chunk_id=chunk.chunk_id,
                document_id=chunk.document_id,
                chunk_index=chunk.chunk_index,
                text=chunk.text,
                source_url=chunk.source_url,
                canonical_url=chunk.canonical_url,
                title=chunk.title,
                category=chunk.category,
                section_heading=chunk.section_heading,
                page_number=chunk.page_number,
                content_sha256=chunk.content_sha256,
                fetched_at=chunk.fetched_at,
                bm25_rank=entry.bm25_rank,
                vector_rank=entry.vector_rank,
                bm25_score=entry.bm25_score,
                vector_score=entry.vector_score,
                rrf_score=rrf_score,
            )
        )

    ranked.sort(
        key=lambda result: (
            -result.rrf_score,
            min(
                rank
                for rank in (result.bm25_rank, result.vector_rank)
                if rank is not None
            ),
            result.chunk_id,
        )
    )
    selected: list[HybridRetrievedChunk] = []
    document_counts: dict[tuple[str, object], int] = {}
    canonical_counts: dict[str, int] = {}
    for result in ranked:
        canonical = result.canonical_url.strip() if result.canonical_url else ""
        key = ("canonical", canonical) if canonical else ("document", result.document_id)
        count = document_counts.get(key, 0)
        if count >= max_chunks_per_document:
            continue
        # Canonical URL joins duplicate source records; document ID remains primary
        # for records without a canonical URL.
        document_counts[key] = count + 1
        selected.append(result)
        if len(selected) == top_k:
            break
    return selected
