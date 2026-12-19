"""Protected aggregate-only administration endpoints."""

from __future__ import annotations

import logging
import re
from pathlib import Path as FilePath

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from sqlalchemy import func, inspect, select, text

from app.api.dependencies import require_admin
from app.database.session import create_sqlite_engine, create_session_factory
from app.models import (
    CrawlRunCheckpoint,
    CrawlUrlState,
    CrawledDocument,
    DocumentChunk,
)
from app.schemas.admin import (
    AdminHealth,
    AdminOverview,
    CrawlStats,
    FailureSummary,
    IndexStats,
    PostgreSQLMonitoringStats,
    RefreshJob,
    RefreshRequest,
)
from app.services.admin_refresh import (
    DuplicateRefreshJobError,
    PublishingDisabledError,
    RefreshHistoryPersistenceError,
)
from app.retrieval.vector_backfill import _validate_embedding_json
from app.services.admin_postgresql_monitoring import monitor_postgresql


router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])
logger = logging.getLogger(__name__)

_SQLITE_REQUIRED_COLUMNS = {
    "crawl_urls": {"normalized_url", "status", "status_reason"},
    "crawled_documents": {
        "id",
        "normalized_url",
        "content_sha256",
        "extracted_text",
    },
    "document_chunks": {
        "id",
        "document_id",
        "content_sha256",
        "embedding_model",
        "embedding_dim",
        "embedding_json",
    },
    "crawl_checkpoints": {"status", "updated_at"},
}

_SAFE_CRAWL_FAILURE_REASONS = {
    "timeout",
    "connection_failed",
    "invalid_response",
    "invalid_redirect_url",
    "response_too_large",
    "transport_error",
    "extraction_failed",
    "too_many_redirects",
    "out_of_scope_domain",
    "out_of_scope_sitemap_domain",
    "authenticated_or_private_scope",
    "non_document_asset",
    "non_public_host",
    "non_public_ip_address",
    "invalid_scheme",
    "robots_disallowed",
    "http_403_cf_mitigated_challenge",
}


def _safe_crawl_failure_reason(reason: str | None) -> str:
    """Keep admin summaries to known categories, including for legacy crawl rows."""
    if not reason:
        return "unknown"
    if reason in _SAFE_CRAWL_FAILURE_REASONS:
        return reason
    if re.fullmatch(r"http_[1-5][0-9]{2}(?:_retries_exhausted)?", reason):
        return reason
    if reason.startswith("redirect_blocked:"):
        detail = reason.partition(":")[2]
        if detail in {
            "invalid_redirect_url",
            "invalid_scheme",
            "non_public_host",
            "non_public_ip_address",
        }:
            return reason
        return "redirect_blocked"
    return "other_failure"


def _sqlite_resource(request: Request):
    configured_path = request.app.state.admin_settings.crawler_sqlite_path.strip()
    if not configured_path:
        return "not_configured", None

    db_path = FilePath(configured_path)
    if not db_path.is_file():
        return "unavailable", None

    engine = None
    try:
        engine = create_sqlite_engine(db_path)
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        if engine is not None:
            engine.dispose()
        logger.error(
            "Admin SQLite connection probe failed (exception_type=%s)",
            type(exc).__name__,
        )
        return "not_connected", None

    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        missing_tables = set(_SQLITE_REQUIRED_COLUMNS) - tables
        missing_columns = {
            table: columns - {column["name"] for column in inspector.get_columns(table)}
            for table, columns in _SQLITE_REQUIRED_COLUMNS.items()
            if table in tables
        }
        missing_columns = {
            table: columns for table, columns in missing_columns.items() if columns
        }
        if missing_tables or missing_columns:
            logger.warning(
                "Admin SQLite schema is unavailable (missing_tables=%s, missing_columns=%s)",
                sorted(missing_tables),
                {table: sorted(columns) for table, columns in missing_columns.items()},
            )
            engine.dispose()
            return "unavailable", None
    except Exception as exc:
        engine.dispose()
        logger.error(
            "Admin SQLite schema inspection failed (exception_type=%s)",
            type(exc).__name__,
        )
        return "unavailable", None

    return "connected", (engine, create_session_factory(engine))


def _unavailable_crawl_stats() -> CrawlStats:
    return CrawlStats(
        total_discovered_urls=None,
        successful_urls=None,
        failed_urls=None,
        skipped_urls=None,
        pending_urls=None,
        http_failure_summaries=(),
        last_crawl_timestamp=None,
        last_successful_crawl_timestamp=None,
    )


def _unavailable_index_stats(request: Request, availability: str) -> IndexStats:
    settings = request.app.state.admin_settings
    legacy_status = {
        "not_configured": "not_configured",
        "not_connected": "not_connected",
        "unavailable": "unavailable",
    }.get(availability, "unavailable")
    return IndexStats(
        documents_scanned=None,
        documents_indexed=None,
        documents_reindexed=None,
        empty_documents=None,
        total_chunks=None,
        embedding_status=legacy_status,
        embedding_metrics_status=availability,
        configured_embedding_model=settings.planned_embedding_model,
        configured_embedding_dimension=settings.planned_embedding_dim,
        embedding_model_version=None,
        eligible_chunks=None,
        valid_embedded_chunks=None,
        missing_or_invalid_embeddings=None,
        embedding_coverage_percent=None,
        observed_embedding_model_ids=None,
        observed_embedding_dimensions=None,
        indexing_timestamp=None,
    )


@router.get("/health", response_model=AdminHealth)
async def admin_health(request: Request) -> AdminHealth:
    sqlite_status, sqlite_resource = _sqlite_resource(request)
    if sqlite_resource is not None:
        engine, factory = sqlite_resource
        try:
            with factory() as session:
                session.execute(select(func.count()).select_from(CrawlUrlState))
        except Exception:
            logger.exception("Admin SQLite health check failed")
            sqlite_status = "not_connected"
        finally:
            engine.dispose()

    runtime = request.app.state.database_runtime
    if runtime is None:
        postgres_status = "not_configured"
    elif runtime.dialect != "postgresql":
        postgres_status = "not_connected"
    else:
        try:
            with runtime.session() as session:
                session.execute(select(func.count()).select_from(DocumentChunk))
            postgres_status = "connected"
        except Exception:
            logger.exception("Admin PostgreSQL health check failed")
            postgres_status = "not_connected"

    return AdminHealth(
        api="connected",
        sqlite_crawl_store=sqlite_status,
        postgresql=postgres_status,
    )


@router.get("/crawl/stats", response_model=CrawlStats)
async def crawl_stats(request: Request) -> CrawlStats:
    availability, resource = _sqlite_resource(request)
    if resource is None:
        return _unavailable_crawl_stats()

    engine, factory = resource
    try:
        with factory() as session:
            total = session.scalar(select(func.count()).select_from(CrawlUrlState)) or 0
            success = session.scalar(
                select(func.count()).select_from(CrawlUrlState).where(CrawlUrlState.status == "success")
            ) or 0
            failed = session.scalar(
                select(func.count()).select_from(CrawlUrlState).where(CrawlUrlState.status == "failed")
            ) or 0
            skipped = session.scalar(
                select(func.count()).select_from(CrawlUrlState).where(CrawlUrlState.status == "skipped")
            ) or 0
            pending = session.scalar(
                select(func.count()).select_from(CrawlUrlState).where(CrawlUrlState.status == "pending")
            ) or 0
            failures = session.execute(
                select(CrawlUrlState.status_reason, func.count())
                .where(CrawlUrlState.status == "failed")
                .group_by(CrawlUrlState.status_reason)
                .order_by(func.count().desc())
            ).all()
            checkpoint = session.scalar(
                select(CrawlRunCheckpoint)
                .order_by(CrawlRunCheckpoint.updated_at.desc())
                .limit(1)
            )
            successful_checkpoint_time = session.scalar(
                select(CrawlRunCheckpoint.updated_at)
                .where(CrawlRunCheckpoint.status == "completed_successfully")
                .order_by(CrawlRunCheckpoint.updated_at.desc())
                .limit(1)
            )
        safe_failures: dict[str, int] = {}
        for reason, count in failures:
            safe_reason = _safe_crawl_failure_reason(reason)
            safe_failures[safe_reason] = safe_failures.get(safe_reason, 0) + count
        summaries = tuple(
            FailureSummary(reason=reason, count=count)
            for reason, count in safe_failures.items()
        )
        return CrawlStats(
            total_discovered_urls=total,
            successful_urls=success,
            failed_urls=failed,
            skipped_urls=skipped,
            pending_urls=pending,
            http_failure_summaries=summaries,
            last_crawl_timestamp=checkpoint.updated_at if checkpoint else None,
            last_successful_crawl_timestamp=successful_checkpoint_time,
        )
    except Exception:
        logger.exception("Admin crawl monitoring failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Crawl monitoring is temporarily unavailable.",
        ) from None
    finally:
        engine.dispose()


@router.get("/index/stats", response_model=IndexStats)
async def index_stats(request: Request) -> IndexStats:
    availability, resource = _sqlite_resource(request)
    if resource is None:
        return _unavailable_index_stats(request, availability)

    engine, factory = resource
    try:
        settings = request.app.state.admin_settings
        with factory() as session:
            documents = session.scalar(select(func.count()).select_from(CrawledDocument)) or 0
            indexed_documents = session.scalar(
                select(func.count(func.distinct(CrawledDocument.id)))
                .select_from(CrawledDocument)
                .join(
                    CrawlUrlState,
                    CrawlUrlState.normalized_url == CrawledDocument.normalized_url,
                )
                .join(
                    DocumentChunk,
                    DocumentChunk.document_id == CrawledDocument.id,
                )
                .where(
                    CrawlUrlState.status == "success",
                    DocumentChunk.content_sha256 == CrawledDocument.content_sha256,
                )
            ) or 0
            chunks = session.scalar(select(func.count()).select_from(DocumentChunk)) or 0
            empty_documents = session.scalar(
                select(func.count())
                .select_from(CrawledDocument)
                .where(CrawledDocument.extracted_text == "")
            ) or 0
            eligible_embedding_rows = session.execute(
                select(
                    DocumentChunk.embedding_model,
                    DocumentChunk.embedding_dim,
                    DocumentChunk.embedding_json,
                )
                .join(
                    CrawledDocument,
                    DocumentChunk.document_id == CrawledDocument.id,
                )
                .join(
                    CrawlUrlState,
                    CrawlUrlState.normalized_url == CrawledDocument.normalized_url,
                )
                .where(
                    CrawlUrlState.status == "success",
                    DocumentChunk.content_sha256 == CrawledDocument.content_sha256,
                )
            ).all()

        valid_embedded_chunks = 0
        observed_models: set[str] = set()
        observed_dimensions: set[int] = set()
        for model_id, dimension, embedding_json in eligible_embedding_rows:
            if model_id is not None:
                observed_models.add(model_id)
            if dimension is not None:
                observed_dimensions.add(dimension)
            vector, _reason = _validate_embedding_json(
                embedding_json,
                embedding_model=model_id,
                embedding_dim=dimension,
                expected_model=settings.planned_embedding_model,
                expected_dimension=settings.planned_embedding_dim,
            )
            if vector is not None:
                valid_embedded_chunks += 1

        eligible_chunks = len(eligible_embedding_rows)
        missing_or_invalid_embeddings = eligible_chunks - valid_embedded_chunks
        coverage = (
            valid_embedded_chunks / eligible_chunks * 100
            if eligible_chunks
            else None
        )
        return IndexStats(
            documents_scanned=documents,
            documents_indexed=indexed_documents,
            documents_reindexed=None,
            empty_documents=empty_documents,
            total_chunks=chunks,
            embedding_status="connected",
            embedding_metrics_status="available",
            configured_embedding_model=settings.planned_embedding_model,
            configured_embedding_dimension=settings.planned_embedding_dim,
            embedding_model_version=None,
            eligible_chunks=eligible_chunks,
            valid_embedded_chunks=valid_embedded_chunks,
            missing_or_invalid_embeddings=missing_or_invalid_embeddings,
            embedding_coverage_percent=coverage,
            observed_embedding_model_ids=tuple(sorted(observed_models)),
            observed_embedding_dimensions=tuple(sorted(observed_dimensions)),
            indexing_timestamp=None,
        )
    except Exception:
        logger.exception("Admin index monitoring failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Index monitoring is temporarily unavailable.",
        ) from None
    finally:
        engine.dispose()


@router.get("/refresh/history", response_model=tuple[RefreshJob, ...])
async def refresh_history(request: Request) -> tuple[RefreshJob, ...]:
    try:
        return request.app.state.admin_refresh.history()
    except RefreshHistoryPersistenceError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Refresh history is temporarily unavailable.",
        ) from None


@router.get("/refresh/{job_id}", response_model=RefreshJob)
async def refresh_status(
    request: Request,
    job_id: str = Path(..., min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$"),
) -> RefreshJob:
    try:
        return request.app.state.admin_refresh.get_job(job_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Refresh job was not found.",
        ) from None
    except RefreshHistoryPersistenceError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Refresh history is temporarily unavailable.",
        ) from None


@router.post("/refresh", response_model=RefreshJob, status_code=status.HTTP_202_ACCEPTED)
async def start_refresh(payload: RefreshRequest, request: Request) -> RefreshJob:
    settings = request.app.state.admin_settings
    if payload.publish and not settings.refresh_publish_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="PostgreSQL publishing is disabled.",
        )
    try:
        return request.app.state.admin_refresh.start(payload.mode, payload.publish)
    except PublishingDisabledError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="PostgreSQL publishing is disabled.",
        ) from None
    except DuplicateRefreshJobError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A refresh job is already running.",
        ) from None
    except RefreshHistoryPersistenceError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Refresh history is unavailable; the job was not started.",
        ) from None
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The refresh request was invalid.",
        ) from None
    except Exception as exc:
        logger.error(
            "Could not start an admin refresh job (exception_type=%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The refresh job could not be started.",
        ) from None


@router.get("/overview", response_model=AdminOverview)
async def admin_overview(request: Request) -> AdminOverview:
    sqlite_status, sqlite_resource = _sqlite_resource(request)
    if sqlite_resource is not None:
        engine, factory = sqlite_resource
        try:
            with factory() as session:
                session.execute(select(func.count()).select_from(CrawlUrlState))
        except Exception as exc:
            logger.error(
                "Admin SQLite health check failed (exception_type=%s)", type(exc).__name__
            )
            sqlite_status = "not_connected"
        finally:
            engine.dispose()
    postgres_monitoring = monitor_postgresql(
        request.app.state.database_runtime,
        request.app.state.admin_settings,
    )
    health = AdminHealth(
        api="connected",
        sqlite_crawl_store=sqlite_status,
        postgresql=postgres_monitoring.connection_status,
    )
    crawl = await crawl_stats(request)
    index = await index_stats(request)
    manager = request.app.state.admin_refresh
    try:
        current_job = manager.active()
        refresh_history = manager.history()
    except RefreshHistoryPersistenceError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Refresh history is temporarily unavailable.",
        ) from None
    return AdminOverview(
        health=health,
        crawl=crawl,
        index=index,
        postgresql_publishing=PostgreSQLMonitoringStats(
            connection_status=postgres_monitoring.connection_status,
            metrics_status=postgres_monitoring.metrics_status,
            published_documents=postgres_monitoring.published_documents,
            published_chunks=postgres_monitoring.published_chunks,
            valid_embeddings=postgres_monitoring.valid_embeddings,
            missing_or_incompatible_embeddings=(
                postgres_monitoring.missing_or_incompatible_embeddings
            ),
            embedding_coverage_percent=postgres_monitoring.embedding_coverage_percent,
            configured_embedding_model_id=(
                postgres_monitoring.configured_embedding_model_id
            ),
            configured_embedding_dimension=(
                postgres_monitoring.configured_embedding_dimension
            ),
            observed_embedding_model_ids=postgres_monitoring.observed_embedding_model_ids,
            observed_embedding_dimensions=postgres_monitoring.observed_embedding_dimensions,
        ),
        total_documents=index.documents_scanned,
        total_chunks=index.total_chunks,
        current_refresh_job=current_job,
        last_successful_crawl=crawl.last_successful_crawl_timestamp,
        last_successful_indexing=index.indexing_timestamp,
        last_successful_refresh_indexing=max(
            (
                stage.completed_at
                for job in refresh_history
                for stage in job.stages
                if stage.name == "index"
                and stage.status in {"completed", "completed_with_warnings"}
                and stage.completed_at is not None
            ),
            default=None,
        ),
        last_successful_publishing=None,
        recent_failures=crawl.http_failure_summaries,
    )
