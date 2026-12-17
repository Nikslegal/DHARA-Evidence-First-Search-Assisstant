"""Protected aggregate-only administration endpoints."""

from __future__ import annotations

import logging
from pathlib import Path as FilePath

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from sqlalchemy import func, select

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
    RefreshJob,
    RefreshRequest,
)
from app.services.admin_refresh import (
    DuplicateRefreshJobError,
    PublishingDisabledError,
)


router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])
logger = logging.getLogger(__name__)


def _sqlite_session(request: Request):
    db_path = FilePath(request.app.state.admin_settings.crawler_sqlite_path)
    if not db_path.exists():
        return None
    engine = create_sqlite_engine(db_path)
    return engine, create_session_factory(engine)


@router.get("/health", response_model=AdminHealth)
async def admin_health(request: Request) -> AdminHealth:
    sqlite_status = "not_configured"
    sqlite_resource = _sqlite_session(request)
    if sqlite_resource is not None:
        engine, factory = sqlite_resource
        try:
            with factory() as session:
                session.execute(select(func.count()).select_from(CrawlUrlState))
            sqlite_status = "connected"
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
    resource = _sqlite_session(request)
    if resource is None:
        return CrawlStats(
            total_discovered_urls=0,
            successful_urls=0,
            failed_urls=0,
            skipped_urls=0,
            pending_urls=0,
            http_failure_summaries=(),
            last_crawl_timestamp=None,
        )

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
        summaries = tuple(
            FailureSummary(reason=reason or "unknown", count=count)
            for reason, count in failures
        )
        return CrawlStats(
            total_discovered_urls=total,
            successful_urls=success,
            failed_urls=failed,
            skipped_urls=skipped,
            pending_urls=pending,
            http_failure_summaries=summaries,
            last_crawl_timestamp=checkpoint.updated_at if checkpoint else None,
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
    resource = _sqlite_session(request)
    if resource is None:
        return IndexStats(
            documents_scanned=0,
            documents_indexed=0,
            documents_reindexed=0,
            empty_documents=0,
            total_chunks=0,
            embedding_status="not_configured",
            indexing_timestamp=None,
        )

    engine, factory = resource
    try:
        with factory() as session:
            documents = session.scalar(select(func.count()).select_from(CrawledDocument)) or 0
            chunks = session.scalar(select(func.count()).select_from(DocumentChunk)) or 0
            empty_documents = session.scalar(
                select(func.count())
                .select_from(CrawledDocument)
                .where(CrawledDocument.extracted_text == "")
            ) or 0
            embedded_chunks = session.scalar(
                select(func.count())
                .select_from(DocumentChunk)
                .where(DocumentChunk.embedding_json.is_not(None))
            ) or 0
            latest_checkpoint = session.scalar(
                select(CrawlRunCheckpoint)
                .order_by(CrawlRunCheckpoint.updated_at.desc())
                .limit(1)
            )
        embedding_status = (
            "connected" if embedded_chunks > 0 and embedded_chunks == chunks
            else "unavailable" if chunks == 0
            else "not_connected"
        )
        return IndexStats(
            documents_scanned=documents,
            documents_indexed=documents,
            documents_reindexed=0,
            empty_documents=empty_documents,
            total_chunks=chunks,
            embedding_status=embedding_status,
            indexing_timestamp=latest_checkpoint.updated_at if latest_checkpoint else None,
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
    return request.app.state.admin_refresh.history()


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
    health = await admin_health(request)
    crawl = await crawl_stats(request)
    index = await index_stats(request)
    manager = request.app.state.admin_refresh
    return AdminOverview(
        health=health,
        crawl=crawl,
        index=index,
        total_documents=index.documents_scanned,
        total_chunks=index.total_chunks,
        current_refresh_job=manager.active(),
        last_successful_crawl=crawl.last_crawl_timestamp,
        last_successful_indexing=index.indexing_timestamp,
        last_successful_publishing=None,
        recent_failures=crawl.http_failure_summaries,
    )
