"""Typed, aggregate-only admin dashboard schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AdminHealth(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    api: Literal["connected", "unavailable"]
    sqlite_crawl_store: Literal[
        "connected", "not_connected", "not_configured", "unavailable"
    ]
    postgresql: Literal["connected", "not_connected", "not_configured"]


class FailureSummary(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    reason: str
    count: int = Field(ge=0)


class CrawlStats(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    total_discovered_urls: int | None = Field(default=None, ge=0)
    successful_urls: int | None = Field(default=None, ge=0)
    failed_urls: int | None = Field(default=None, ge=0)
    skipped_urls: int | None = Field(default=None, ge=0)
    pending_urls: int | None = Field(default=None, ge=0)
    http_failure_summaries: tuple[FailureSummary, ...]
    last_crawl_timestamp: datetime | None
    last_successful_crawl_timestamp: datetime | None = None


class IndexStats(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    documents_scanned: int | None = Field(default=None, ge=0)
    documents_indexed: int | None = Field(
        default=None,
        ge=0,
        description="Currently successful documents represented by current chunks.",
    )
    documents_reindexed: int | None = Field(
        default=None,
        ge=0,
        description="Reindexed-document count from a durable indexing run, when recorded.",
    )
    empty_documents: int | None = Field(default=None, ge=0)
    total_chunks: int | None = Field(default=None, ge=0)
    embedding_status: Literal["connected", "not_connected", "unavailable", "not_configured"]
    embedding_metrics_status: Literal[
        "available", "not_connected", "unavailable", "not_configured"
    ]
    configured_embedding_model: str
    configured_embedding_dimension: int = Field(gt=0)
    embedding_model_version: str | None = None
    eligible_chunks: int | None = Field(default=None, ge=0)
    valid_embedded_chunks: int | None = Field(default=None, ge=0)
    missing_or_invalid_embeddings: int | None = Field(default=None, ge=0)
    embedding_coverage_percent: float | None = Field(default=None, ge=0, le=100)
    observed_embedding_model_ids: tuple[str, ...] | None = None
    observed_embedding_dimensions: tuple[int, ...] | None = None
    indexing_timestamp: datetime | None


class PostgreSQLMonitoringStats(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    connection_status: Literal["connected", "disconnected", "not_configured"]
    metrics_status: Literal["available", "unavailable", "schema_error", "query_error"]
    published_documents: int | None = Field(default=None, ge=0)
    published_chunks: int | None = Field(default=None, ge=0)
    valid_embeddings: int | None = Field(default=None, ge=0)
    missing_or_incompatible_embeddings: int | None = Field(default=None, ge=0)
    embedding_coverage_percent: float | None = Field(default=None, ge=0, le=100)
    configured_embedding_model_id: str
    configured_embedding_dimension: int = Field(gt=0)
    observed_embedding_model_ids: tuple[str, ...] | None = None
    observed_embedding_dimensions: tuple[int, ...] | None = None


class RefreshStage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: Literal["crawl", "index", "publish", "validate"]
    status: Literal["pending", "running", "completed", "completed_with_warnings", "failed", "skipped"]
    started_at: datetime | None = None
    completed_at: datetime | None = None
    counts: dict[str, int] = Field(default_factory=dict)
    failure_reason: str | None = None


class RefreshJob(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: str
    status: Literal["queued", "running", "completed", "completed_with_warnings", "failed"]
    mode: Literal["smoke", "full", "resume"]
    publish_requested: bool
    started_at: datetime
    completed_at: datetime | None = None
    progress: int = Field(ge=0, le=100)
    stages: tuple[RefreshStage, ...]
    failure_reason: str | None = None


class RefreshRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: Literal["smoke", "full", "resume"] = "resume"
    publish: bool = Field(default=False, strict=True)


class AdminOverview(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    health: AdminHealth
    crawl: CrawlStats
    index: IndexStats
    postgresql_publishing: PostgreSQLMonitoringStats
    total_documents: int | None = Field(default=None, ge=0)
    total_chunks: int | None = Field(default=None, ge=0)
    current_refresh_job: RefreshJob | None = None
    last_successful_crawl: datetime | None = None
    last_successful_indexing: datetime | None = None
    last_successful_refresh_indexing: datetime | None = None
    last_successful_publishing: datetime | None = None
    recent_failures: tuple[FailureSummary, ...]
