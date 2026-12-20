"""Cosine-similarity retrieval over the vectors stored on DocumentChunk rows."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.database.runtime import DatabaseRuntime, DatabaseUnavailableError
from app.database.session import create_session_factory, create_sqlite_engine, init_db
from app.models.chunks import DocumentChunk
from app.retrieval.database import resolve_database_path, resolve_repository_path
from app.retrieval.embeddings import (
    EXPECTED_DIMENSION,
    EmbeddingModelError,
    LocalMultilingualEmbedder,
    create_local_embedder,
)
from app.schemas.retrieval import VectorRetrievedChunk


_NORMALIZED_TOLERANCE = 1e-3


class QueryEmbedder(Protocol):
    """Small query-side interface shared with the local E5 embedder."""

    model_id: str
    dimension: int

    def embed_query(self, query: str) -> list[float] | None: ...


def _validated_unit_vector(value: object, dimension: int) -> list[float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != dimension:
        return None
    try:
        if any(
            isinstance(component, bool)
            or not isinstance(component, (int, float))
            for component in value
        ):
            return None
        vector = [float(component) for component in value]
        if not all(math.isfinite(component) for component in vector):
            return None
        norm = math.sqrt(math.fsum(component * component for component in vector))
    except (OverflowError, TypeError, ValueError):
        return None
    if not math.isfinite(norm) or norm == 0:
        return None
    if not math.isclose(
        norm,
        1.0,
        rel_tol=_NORMALIZED_TOLERANCE,
        abs_tol=_NORMALIZED_TOLERANCE,
    ):
        return None
    return vector


def _stored_vector(chunk: DocumentChunk, *, model_id: str, dimension: int) -> list[float] | None:
    if (
        chunk.embedding_model != model_id
        or chunk.embedding_dim != dimension
        or not chunk.embedding_json
    ):
        return None
    try:
        raw_vector = json.loads(chunk.embedding_json)
    except (json.JSONDecodeError, TypeError):
        return None
    return _validated_unit_vector(raw_vector, dimension)


def _default_embedder() -> LocalMultilingualEmbedder:
    settings = get_settings()
    return create_local_embedder(
        resolve_repository_path(settings.embedding_model_path),
        model_id=settings.planned_embedding_model,
        dimension=settings.planned_embedding_dim,
        backend=settings.embedding_backend,
        onnx_model_path=resolve_repository_path(settings.embedding_onnx_model_path),
        hf_api_token=settings.hf_api_token,
        hf_api_timeout_seconds=settings.hf_api_timeout_seconds,
    )


def _search_postgresql(
    query: str,
    *,
    top_k: int,
    database: DatabaseRuntime,
    embedder: QueryEmbedder,
    model_id: str,
    dimension: int,
) -> list[VectorRetrievedChunk]:
    """Retrieve PostgreSQL vectors with pgvector cosine distance."""
    if dimension != EXPECTED_DIMENSION:
        raise ValueError(
            f"PostgreSQL vector retrieval requires {EXPECTED_DIMENSION}-dimensional embeddings"
        )

    query_embedding = embedder.embed_query(query)
    if query_embedding is None:
        return []
    query_vector = _validated_unit_vector(query_embedding, EXPECTED_DIMENSION)
    if query_vector is None:
        raise EmbeddingModelError(
            "Query embedder returned an invalid, non-finite, unnormalized, "
            f"or non-{EXPECTED_DIMENSION}-dimensional vector"
        )

    cosine_distance = DocumentChunk.embedding_vector.cosine_distance(query_vector)
    statement = (
        select(DocumentChunk, cosine_distance.label("cosine_distance"))
        .where(
            DocumentChunk.embedding_vector.is_not(None),
            DocumentChunk.embedding_model == model_id,
            DocumentChunk.embedding_dim == dimension,
        )
        .order_by(
            cosine_distance.asc(),
            DocumentChunk.document_id.asc(),
            DocumentChunk.chunk_index.asc(),
            DocumentChunk.id.asc(),
        )
        .limit(top_k)
    )

    try:
        with database.session() as session:
            rows = session.execute(statement).all()
    except SQLAlchemyError:
        raise DatabaseUnavailableError(
            "PostgreSQL vector retrieval could not complete."
        ) from None

    return [
        VectorRetrievedChunk(
            chunk_id=chunk.id,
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
            similarity_score=1.0 - float(distance),
        )
        for chunk, distance in rows
    ]


def search_chunks_by_vector(
    query: str,
    *,
    top_k: int = 5,
    db_path: Path | str | None = None,
    embedder: QueryEmbedder | None = None,
    database: DatabaseRuntime | None = None,
) -> list[VectorRetrievedChunk]:
    """Return provenance-preserving chunks ranked by cosine similarity.

    Rows with missing, corrupt, unnormalized, wrong-dimension, or different-model
    embeddings are ignored. No vectors from different model IDs are compared.
    """
    if not isinstance(query, str):
        raise TypeError("query must be a string")
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
        raise ValueError("top_k must be a positive integer")
    if not query.strip():
        return []

    active_embedder = embedder if embedder is not None else _default_embedder()
    model_id = getattr(active_embedder, "model_id", None)
    dimension = getattr(active_embedder, "dimension", None)
    if not isinstance(model_id, str) or not model_id:
        raise ValueError("embedder must provide a non-empty model_id")
    if isinstance(dimension, bool) or not isinstance(dimension, int) or dimension < 1:
        raise ValueError("embedder must provide a positive integer dimension")

    if database is not None and database.dialect == "postgresql":
        return _search_postgresql(
            query,
            top_k=top_k,
            database=database,
            embedder=active_embedder,
            model_id=model_id,
            dimension=dimension,
        )
    if database is not None and database.dialect != "sqlite":
        raise ValueError("Python cosine retrieval requires an explicit SQLite database")
    owns_engine = database is None
    engine = (
        create_sqlite_engine(resolve_database_path(db_path))
        if owns_engine
        else database.engine
    )
    try:
        if owns_engine:
            init_db(engine)
            session_factory = create_session_factory(engine)
        else:
            session_factory = database.session_factory
        session_scope = database.session() if database is not None else session_factory()
        with session_scope as session:
            chunks = session.scalars(select(DocumentChunk)).all()
            candidates = [
                (chunk, vector)
                for chunk in chunks
                if (vector := _stored_vector(chunk, model_id=model_id, dimension=dimension))
                is not None
            ]
        if not candidates:
            return []

        query_embedding = active_embedder.embed_query(query)
        if query_embedding is None:
            return []
        query_vector = _validated_unit_vector(query_embedding, dimension)
        if query_vector is None:
            raise EmbeddingModelError(
                "Query embedder returned an invalid, non-finite, unnormalized, "
                f"or non-{dimension}-dimensional vector"
            )

        ranked: list[tuple[float, DocumentChunk]] = []
        for chunk, vector in candidates:
            similarity = math.fsum(
                query_value * chunk_value
                for query_value, chunk_value in zip(query_vector, vector)
            )
            # Normalized vectors can produce tiny floating-point overshoots.
            similarity = max(-1.0, min(1.0, similarity))
            ranked.append((similarity, chunk))

        ranked.sort(
            key=lambda item: (
                -item[0],
                item[1].document_id,
                item[1].chunk_index,
                item[1].id,
            )
        )
        return [
            VectorRetrievedChunk(
                chunk_id=chunk.id,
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
                similarity_score=similarity,
            )
            for similarity, chunk in ranked[:top_k]
        ]
    finally:
        if owns_engine:
            engine.dispose()
