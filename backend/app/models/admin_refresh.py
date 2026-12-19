"""SQLite-only persistence model for admin refresh history."""

from __future__ import annotations

from sqlalchemy import Boolean, Index, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class AdminRefreshHistoryBase(DeclarativeBase):
    """Metadata isolated from the shared PostgreSQL schema."""


class AdminRefreshRecord(AdminRefreshHistoryBase):
    """Persisted refresh-job state stored alongside the local crawl database."""

    __tablename__ = "admin_refresh_jobs"
    __table_args__ = (
        Index("ix_admin_refresh_jobs_started_at", "started_at"),
        Index("ix_admin_refresh_jobs_status", "status"),
    )

    job_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    publish_requested: Mapped[bool] = mapped_column(Boolean, nullable=False)
    started_at: Mapped[str] = mapped_column(String(40), nullable=False)
    completed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    progress: Mapped[int] = mapped_column(Integer, nullable=False)
    stages_json: Mapped[str] = mapped_column(Text, nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
