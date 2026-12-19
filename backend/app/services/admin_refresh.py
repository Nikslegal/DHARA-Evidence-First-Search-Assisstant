"""Safe local/demo refresh job coordination for the admin dashboard."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from threading import Lock, Thread
from uuid import uuid4

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.database.runtime import DatabaseRuntime
from app.database.session import create_sqlite_engine, create_session_factory, init_db
from app.ingestion.indexer import run_indexing_pipeline
from app.ingestion.pipeline import run_crawl_pipeline
from app.ingestion.postgresql_publisher import publish_sqlite_to_postgresql
from app.models.admin_refresh import AdminRefreshHistoryBase, AdminRefreshRecord
from app.models import CrawledDocument, DocumentChunk
from app.schemas.admin import RefreshJob


logger = logging.getLogger(__name__)


class PublishingDisabledError(RuntimeError):
    """Raised when publishing is requested while the server-side switch is off."""


class DuplicateRefreshJobError(RuntimeError):
    """Raised when another refresh is already active in this process."""


class RefreshHistoryPersistenceError(RuntimeError):
    """Raised when refresh history cannot be safely read or persisted."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _utc_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _utc_timestamp(value: datetime | None) -> str | None:
    normalized = _utc_datetime(value)
    return normalized.isoformat().replace("+00:00", "Z") if normalized else None


def _parse_utc_timestamp(value: str | None) -> datetime | None:
    if value is None:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return _utc_datetime(parsed)


class AdminRefreshManager:
    """One-process job manager; not a substitute for a distributed queue."""

    def __init__(self, settings: Settings, database: DatabaseRuntime | None) -> None:
        self.settings = settings
        self.database = database
        self._lock = Lock()
        self._history_lock = Lock()
        self._jobs: dict[str, dict] = {}
        self._active_job_id: str | None = None
        self._history_loaded = False
        self._history_store_ready = False

    def start(self, mode: str, publish: bool) -> RefreshJob:
        self._ensure_history_loaded(create_if_missing=True)
        with self._lock:
            if mode not in {"smoke", "full", "resume"}:
                raise ValueError("Unsupported refresh mode.")
            if not isinstance(publish, bool):
                raise ValueError("Publish must be a boolean.")
            if self._active_job_id is not None:
                raise DuplicateRefreshJobError("A refresh job is already running.")
            if publish and not self.settings.refresh_publish_enabled:
                raise PublishingDisabledError("PostgreSQL publishing is disabled.")

            now = _utcnow()
            job_id = uuid4().hex
            stages = [
                {"name": "crawl", "status": "pending", "started_at": None, "completed_at": None, "counts": {}, "failure_reason": None},
                {"name": "index", "status": "pending", "started_at": None, "completed_at": None, "counts": {}, "failure_reason": None},
                {"name": "publish", "status": "skipped" if not publish else "pending", "started_at": None, "completed_at": None, "counts": {}, "failure_reason": None},
                {"name": "validate", "status": "pending", "started_at": None, "completed_at": None, "counts": {}, "failure_reason": None},
            ]
            record = {
                "job_id": job_id,
                "status": "queued",
                "mode": mode,
                "publish_requested": publish,
                "started_at": now,
                "completed_at": None,
                "progress": 0,
                "stages": stages,
                "failure_reason": None,
            }
            if job_id in self._jobs:
                raise RefreshHistoryPersistenceError(
                    "Refresh history already contains this job ID."
                )
            self._persist_record(record, insert=True)
            self._jobs[job_id] = record
            self._active_job_id = job_id

        try:
            thread = Thread(target=self._run, args=(job_id, mode, publish), daemon=True)
            thread.start()
        except Exception as exc:
            self._mark_failed(job_id, "Refresh worker could not start.")
            logger.error(
                "Could not start an admin refresh worker (exception_type=%s)",
                type(exc).__name__,
            )
            raise RuntimeError("The refresh worker could not be started.") from None
        return self.get_job(job_id)

    def initialize_history(self) -> None:
        """Restore persisted history without creating a missing crawl database."""
        self._ensure_history_loaded(create_if_missing=False)

    def get_job(self, job_id: str) -> RefreshJob:
        self._ensure_history_loaded(create_if_missing=False)
        with self._lock:
            record = deepcopy(self._jobs.get(job_id))
        if record is None:
            raise KeyError(job_id)
        return RefreshJob.model_validate(record)

    def history(self) -> tuple[RefreshJob, ...]:
        self._ensure_history_loaded(create_if_missing=False)
        with self._lock:
            records = [deepcopy(record) for record in self._jobs.values()]
        records.sort(key=lambda item: item["started_at"], reverse=True)
        return tuple(RefreshJob.model_validate(record) for record in records)

    def active(self) -> RefreshJob | None:
        self._ensure_history_loaded(create_if_missing=False)
        with self._lock:
            job_id = self._active_job_id
            record = deepcopy(self._jobs.get(job_id)) if job_id else None
        return RefreshJob.model_validate(record) if record else None

    def _ensure_history_loaded(self, *, create_if_missing: bool) -> None:
        with self._history_lock:
            db_path = Path(self.settings.crawler_sqlite_path)
            if str(db_path) == ":memory:" and create_if_missing:
                raise RefreshHistoryPersistenceError(
                    "Refresh history requires a file-backed SQLite database."
                )
            if self._history_store_ready:
                if not db_path.is_file():
                    raise RefreshHistoryPersistenceError(
                        "The configured refresh history database is unavailable."
                    )
                return
            if self._history_loaded and not create_if_missing and not db_path.is_file():
                return
            if not db_path.is_file() and not create_if_missing:
                self._history_loaded = True
                return

            engine = None
            try:
                engine = create_sqlite_engine(db_path)
                AdminRefreshHistoryBase.metadata.create_all(bind=engine)
                factory = create_session_factory(engine)
                restored: dict[str, dict] = {}
                with factory.begin() as session:
                    rows = session.scalars(
                        select(AdminRefreshRecord).order_by(AdminRefreshRecord.started_at)
                    ).all()
                    for row in rows:
                        record = self._record_from_row(row)
                        if record["status"] in {"queued", "running"}:
                            self._mark_record_interrupted(record)
                            self._write_record_to_row(row, record)
                        restored[record["job_id"]] = record
                with self._lock:
                    self._jobs = restored
                    self._active_job_id = None
                self._history_loaded = True
                self._history_store_ready = True
            except RefreshHistoryPersistenceError:
                raise
            except Exception as exc:
                logger.error(
                    "Could not restore admin refresh history (exception_type=%s)",
                    type(exc).__name__,
                )
                raise RefreshHistoryPersistenceError(
                    "Refresh history is temporarily unavailable."
                ) from None
            finally:
                if engine is not None:
                    engine.dispose()

    @staticmethod
    def _record_from_row(row: AdminRefreshRecord) -> dict:
        stages = json.loads(row.stages_json)
        job = RefreshJob(
            job_id=row.job_id,
            status=row.status,
            mode=row.mode,
            publish_requested=row.publish_requested,
            started_at=_parse_utc_timestamp(row.started_at),
            completed_at=_parse_utc_timestamp(row.completed_at),
            progress=row.progress,
            stages=stages,
            failure_reason=row.failure_reason,
        )
        return job.model_dump(mode="python")

    @staticmethod
    def _record_values(record: dict) -> dict:
        job = RefreshJob.model_validate(record)
        json_record = job.model_dump(mode="json")
        return {
            "job_id": job.job_id,
            "status": job.status,
            "mode": job.mode,
            "publish_requested": job.publish_requested,
            "started_at": _utc_timestamp(job.started_at),
            "completed_at": _utc_timestamp(job.completed_at),
            "progress": job.progress,
            "stages_json": json.dumps(json_record["stages"], separators=(",", ":")),
            "failure_reason": job.failure_reason,
        }

    @staticmethod
    def _write_record_to_row(row: AdminRefreshRecord, record: dict) -> None:
        values = AdminRefreshManager._record_values(record)
        for name, value in values.items():
            if name != "job_id":
                setattr(row, name, value)

    def _persist_record(self, record: dict, *, insert: bool = False) -> None:
        db_path = Path(self.settings.crawler_sqlite_path)
        if not self._history_store_ready or not db_path.is_file():
            raise RefreshHistoryPersistenceError(
                "The configured refresh history database is unavailable."
            )
        engine = None
        try:
            engine = create_sqlite_engine(db_path)
            factory = create_session_factory(engine)
            values = self._record_values(record)
            with factory.begin() as session:
                if insert:
                    session.add(AdminRefreshRecord(**values))
                    session.flush()
                else:
                    row = session.get(AdminRefreshRecord, record["job_id"])
                    if row is None:
                        raise RefreshHistoryPersistenceError(
                            "The refresh history record could not be found."
                        )
                    self._write_record_to_row(row, record)
        except IntegrityError:
            raise RefreshHistoryPersistenceError(
                "Refresh history already contains this job ID."
            ) from None
        except RefreshHistoryPersistenceError:
            raise
        except Exception as exc:
            logger.error(
                "Could not persist admin refresh history (exception_type=%s)",
                type(exc).__name__,
            )
            raise RefreshHistoryPersistenceError(
                "Refresh history could not be saved."
            ) from None
        finally:
            if engine is not None:
                engine.dispose()

    def _update_stage(self, job_id: str, name: str, **changes: object) -> None:
        with self._lock:
            current = self._jobs.get(job_id)
            if current is None:
                raise KeyError(job_id)
            record = deepcopy(current)
            stage = next(stage for stage in record["stages"] if stage["name"] == name)
            stage.update(changes)
            self._persist_record(record)
            self._jobs[job_id] = record

    def _update_job(self, job_id: str, **changes: object) -> None:
        with self._lock:
            current = self._jobs.get(job_id)
            if current is None:
                raise KeyError(job_id)
            record = deepcopy(current)
            record.update(changes)
            self._persist_record(record)
            self._jobs[job_id] = record

    def _mark_record_interrupted(self, record: dict) -> None:
        now = _utcnow()
        safe_reason = "Backend restarted before the refresh completed."
        for stage in record["stages"]:
            if stage["status"] == "running":
                stage["status"] = "failed"
                stage["completed_at"] = _utc_timestamp(now)
                stage["failure_reason"] = safe_reason
        record.update(
            status="failed",
            completed_at=now,
            progress=100,
            failure_reason=safe_reason,
        )

    def _mark_failed(self, job_id: str, safe_reason: str) -> None:
        with self._lock:
            current = self._jobs.get(job_id)
            if current is None:
                return
            record = deepcopy(current)
            now = _utcnow()
            for stage in record["stages"]:
                if stage["status"] == "running":
                    stage["status"] = "failed"
                    stage["completed_at"] = now
                    stage["failure_reason"] = safe_reason
            record.update(
                status="failed",
                progress=100,
                completed_at=now,
                failure_reason=safe_reason,
            )
            try:
                self._persist_record(record)
            except RefreshHistoryPersistenceError as exc:
                logger.error(
                    "Could not persist failed admin refresh state "
                    "(exception_type=%s)",
                    type(exc).__name__,
                )
            self._jobs[job_id] = record

    def _run(self, job_id: str, mode: str, publish: bool) -> None:
        db_path = Path(self.settings.crawler_sqlite_path)
        inventory = Path(self.settings.crawler_inventory_csv_path)
        advisory_connection = None
        try:
            if (
                self.database is not None
                and self.database.dialect == "postgresql"
                and getattr(self.database, "engine", None) is not None
            ):
                advisory_connection = self.database.engine.connect()
                acquired = advisory_connection.execute(
                    text("SELECT pg_try_advisory_lock(hashtext(:key))"),
                    {"key": "dhara-admin-refresh"},
                ).scalar()
                if acquired is not True:
                    raise DuplicateRefreshJobError(
                        "Another backend process holds the refresh lock."
                    )
            self._update_job(job_id, status="running", progress=5)
            self._update_stage(job_id, "crawl", status="running", started_at=_utcnow())

            crawl_summary = run_crawl_pipeline(
                mode=mode,
                db_path=db_path,
                inventory_csv_path=inventory,
                base_url=self.settings.crawler_base_url,
                user_agent=self.settings.crawler_user_agent,
                allowed_hosts=set(self.settings.crawler_allowed_hosts),
                batch_size=self.settings.crawler_batch_size,
                timeout_seconds=self.settings.crawler_timeout_seconds,
                request_delay_seconds=self.settings.crawler_request_delay_seconds,
                max_retries=self.settings.crawler_max_retries,
                backoff_base_seconds=self.settings.crawler_backoff_base_seconds,
                max_retry_after_seconds=self.settings.crawler_max_retry_after_seconds,
                fetch_robots=True,
            )
            crawl_failed = crawl_summary.status not in {"completed", "completed_with_warnings", "no_pending_urls"}
            if crawl_failed:
                raise RuntimeError("Crawl stage did not complete successfully.")
            self._update_stage(
                job_id,
                "crawl",
                status="completed",
                completed_at=_utcnow(),
                counts={
                    "processed": crawl_summary.processed_in_run,
                    "success": crawl_summary.success_in_run,
                    "failed": crawl_summary.failed_in_run,
                    "skipped": crawl_summary.skipped_in_run,
                },
            )
            self._update_job(job_id, progress=35)

            self._update_stage(job_id, "index", status="running", started_at=_utcnow())
            index_summary = run_indexing_pipeline(db_path=db_path)
            self._update_stage(
                job_id,
                "index",
                status="completed",
                completed_at=_utcnow(),
                counts={
                    "scanned": index_summary.documents_scanned,
                    "indexed": index_summary.documents_indexed,
                    "reindexed": index_summary.documents_reindexed,
                    "empty": index_summary.documents_empty,
                    "chunks": index_summary.total_chunks_in_db,
                },
            )
            self._update_job(job_id, progress=70)

            if publish:
                self._update_stage(job_id, "publish", status="running", started_at=_utcnow())
                if self.database is None or self.database.dialect != "postgresql":
                    raise RuntimeError("PostgreSQL publishing is not configured.")
                publish_summary = publish_sqlite_to_postgresql(db_path, self.database)
                self._update_stage(
                    job_id,
                    "publish",
                    status="completed",
                    completed_at=_utcnow(),
                    counts={
                        "documents": publish_summary.documents_inserted,
                        "chunks": publish_summary.chunks_inserted,
                        "pages": publish_summary.pages_inserted,
                    },
                )
            self._update_job(job_id, progress=90)

            self._update_stage(job_id, "validate", status="running", started_at=_utcnow())
            validate = self._validate_source(db_path)
            if validate["empty_documents"] > 0:
                validate_status = "completed_with_warnings"
            else:
                validate_status = "completed"
            self._update_stage(
                job_id,
                "validate",
                status=validate_status,
                completed_at=_utcnow(),
                counts=validate,
            )
            final_status = "completed_with_warnings" if crawl_summary.status == "completed_with_warnings" or validate_status == "completed_with_warnings" else "completed"
            self._update_job(job_id, status=final_status, progress=100, completed_at=_utcnow())
        except Exception as exc:
            safe_reason = "Refresh stage failed."
            with self._lock:
                active_stage_name = next(
                    (
                        stage["name"]
                        for stage in reversed(self._jobs[job_id]["stages"])
                        if stage["status"] == "running"
                    ),
                    None,
                )
            logger.error(
                "Admin refresh job %s failed during stage %s "
                "(exception_type=%s)",
                job_id,
                active_stage_name or "unknown",
                type(exc).__name__,
            )
            self._mark_failed(job_id, safe_reason)
        finally:
            if advisory_connection is not None:
                try:
                    advisory_connection.execute(
                        text("SELECT pg_advisory_unlock(hashtext(:key))"),
                        {"key": "dhara-admin-refresh"},
                    )
                finally:
                    advisory_connection.close()
            with self._lock:
                self._active_job_id = None

    def _validate_source(self, db_path: Path) -> dict[str, int]:
        engine = create_sqlite_engine(db_path)
        init_db(engine)
        factory = create_session_factory(engine)
        try:
            with factory() as session:
                documents = session.scalar(select(func.count()).select_from(CrawledDocument)) or 0
                chunks = session.scalar(select(func.count()).select_from(DocumentChunk)) or 0
                empty_documents = session.scalar(
                    select(func.count())
                    .select_from(CrawledDocument)
                    .where(CrawledDocument.extracted_text == "")
                ) or 0
                return {"documents": documents, "chunks": chunks, "empty_documents": empty_documents}
        finally:
            engine.dispose()
