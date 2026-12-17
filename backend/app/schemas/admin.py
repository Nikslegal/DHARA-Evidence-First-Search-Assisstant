"""Typed, aggregate-only admin dashboard schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AdminHealth(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    api: Literal["connected", "unavailable"]
    sqlite_crawl_store: Literal["connected", "not_connected", "not_configured"]
    postgresql: Literal["connected", "not_connected", "not_configured"]


class FailureSummary(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    reason: str
    count: int = Field(ge=0)


class CrawlStats(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    total_discovered_urls: int = Field(ge=0)
    successful_urls: int = Field(ge=0)
    failed_urls: int = Field(ge=0)
    skipped_urls: int = Field(ge=0)
    pending_urls: int = Field(ge=0)
    http_failure_summaries: tuple[FailureSummary, ...]
    last_crawl_timestamp: datetime | None


class IndexStats(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    documents_scanned: int = Field(ge=0)
    documents_indexed: int = Field(ge=0)
    documents_reindexed: int = Field(ge=0)
    empty_documents: int = Field(ge=0)
    total_chunks: int = Field(ge=0)
    embedding_status: Literal["connected", "not_connected", "unavailable", "not_configured"]
    indexing_timestamp: datetime | None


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
    total_documents: int = Field(ge=0)
    total_chunks: int = Field(ge=0)
    current_refresh_job: RefreshJob | None = None
    last_successful_crawl: datetime | None = None
    last_successful_indexing: datetime | None = None
    last_successful_publishing: datetime | None = None
    recent_failures: tuple[FailureSummary, ...]
