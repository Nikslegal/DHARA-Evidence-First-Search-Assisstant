"""Read-only PostgreSQL aggregate monitoring for the Admin dashboard."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Literal

from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.database.runtime import DatabaseRuntime
from app.models.chunks import DocumentChunk
from app.models.crawl import CrawledDocument


logger = logging.getLogger(__name__)

ConnectionStatus = Literal["connected", "disconnected", "not_configured"]
MetricsStatus = Literal["available", "unavailable", "schema_error", "query_error"]

_REQUIRED_COLUMNS = {
    "crawled_documents": {"id"},
    "document_chunks": {
        "id", "document_id", "embedding_model", "embedding_dim", "embedding_vector",
    },
}


@dataclass(frozen=True, slots=True)
class PostgreSQLMonitoring:
    """Database monitoring values; unavailable aggregates are always null."""

    connection_status: ConnectionStatus
    metrics_status: MetricsStatus
    published_documents: int | None
    published_chunks: int | None
    valid_embeddings: int | None
    missing_or_incompatible_embeddings: int | None
    embedding_coverage_percent: float | None
    configured_embedding_model_id: str
    configured_embedding_dimension: int
    observed_embedding_model_ids: tuple[str, ...] | None
    observed_embedding_dimensions: tuple[int, ...] | None


def _unavailable(
    connection_status: ConnectionStatus,
    metrics_status: MetricsStatus,
    settings: Settings,
) -> PostgreSQLMonitoring:
    return PostgreSQLMonitoring(
        connection_status=connection_status,
        metrics_status=metrics_status,
        published_documents=None,
        published_chunks=None,
        valid_embeddings=None,
        missing_or_incompatible_embeddings=None,
        embedding_coverage_percent=None,
        configured_embedding_model_id=settings.planned_embedding_model,
        configured_embedding_dimension=settings.planned_embedding_dim,
        observed_embedding_model_ids=None,
        observed_embedding_dimensions=None,
    )


def monitor_postgresql(
    database: DatabaseRuntime | None,
    settings: Settings,
) -> PostgreSQLMonitoring:
    """Inspect PostgreSQL and read aggregate metrics without changing data."""
    if database is None:
        return _unavailable("not_configured", "unavailable", settings)
    if database.dialect != "postgresql":
        return _unavailable("disconnected", "unavailable", settings)

    try:
        with database.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("Admin PostgreSQL probe failed (exception_type=%s)", type(exc).__name__)
        return _unavailable("disconnected", "unavailable", settings)

    try:
        inspector = inspect(database.engine)
        tables = set(inspector.get_table_names())
        if not set(_REQUIRED_COLUMNS).issubset(tables):
            return _unavailable("connected", "schema_error", settings)
        for table, required in _REQUIRED_COLUMNS.items():
            columns = {column["name"] for column in inspector.get_columns(table)}
            if not required.issubset(columns):
                return _unavailable("connected", "schema_error", settings)
    except Exception as exc:
        logger.warning("Admin PostgreSQL schema check failed (exception_type=%s)", type(exc).__name__)
        return _unavailable("connected", "schema_error", settings)

    try:
        with database.session() as session:
            documents = session.scalar(select(func.count()).select_from(CrawledDocument))
            chunks = session.scalar(select(func.count()).select_from(DocumentChunk))
            valid = session.scalar(
                select(func.count())
                .select_from(DocumentChunk)
                .where(
                    DocumentChunk.embedding_vector.is_not(None),
                    DocumentChunk.embedding_model == settings.planned_embedding_model,
                    DocumentChunk.embedding_dim == settings.planned_embedding_dim,
                )
            )
            models = session.scalars(
                select(DocumentChunk.embedding_model)
                .where(DocumentChunk.embedding_model.is_not(None))
                .distinct()
            ).all()
            dimensions = session.scalars(
                select(DocumentChunk.embedding_dim)
                .where(DocumentChunk.embedding_dim.is_not(None))
                .distinct()
            ).all()
        document_count = int(documents or 0)
        chunk_count = int(chunks or 0)
        valid_count = int(valid or 0)
        unavailable_count = chunk_count - valid_count
        coverage = valid_count / chunk_count * 100 if chunk_count else None
        observed_models = tuple(sorted(set(models)))
        observed_dimensions = tuple(sorted(set(dimensions)))
        return PostgreSQLMonitoring(
            connection_status="connected",
            metrics_status="available",
            published_documents=document_count,
            published_chunks=chunk_count,
            valid_embeddings=valid_count,
            missing_or_incompatible_embeddings=unavailable_count,
            embedding_coverage_percent=coverage,
            configured_embedding_model_id=settings.planned_embedding_model,
            configured_embedding_dimension=settings.planned_embedding_dim,
            observed_embedding_model_ids=observed_models,
            observed_embedding_dimensions=observed_dimensions,
        )
    except Exception as exc:
        logger.warning("Admin PostgreSQL aggregate query failed (exception_type=%s)", type(exc).__name__)
        return _unavailable("connected", "query_error", settings)
