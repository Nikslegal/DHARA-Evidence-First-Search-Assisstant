"""SQLite-only persistence tests for admin refresh history."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace
import time

from fastapi.testclient import TestClient
from sqlalchemy import select
import pytest

from app.core.config import Settings
from app.database.session import create_session_factory, create_sqlite_engine
from app.main import create_app
from app.models.admin_refresh import AdminRefreshHistoryBase, AdminRefreshRecord
from app.services.admin_refresh import (
    AdminRefreshManager,
    RefreshHistoryPersistenceError,
)


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        crawler_sqlite_path=str(tmp_path / "crawl.sqlite3"),
        crawler_inventory_csv_path=str(tmp_path / "inventory.csv"),
        admin_bearer_token="fixture-admin-secret",
    )


def _stub_successful_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.services.admin_refresh.run_crawl_pipeline",
        lambda **_kwargs: SimpleNamespace(
            status="completed",
            processed_in_run=1,
            success_in_run=1,
            failed_in_run=0,
            skipped_in_run=0,
        ),
    )
    monkeypatch.setattr(
        "app.services.admin_refresh.run_indexing_pipeline",
        lambda **_kwargs: SimpleNamespace(
            documents_scanned=1,
            documents_indexed=1,
            documents_reindexed=0,
            documents_empty=0,
            total_chunks_in_db=1,
        ),
    )


def _wait_for_terminal(manager: AdminRefreshManager, job_id: str):
    for _ in range(150):
        job = manager.get_job(job_id)
        if job.status not in {"queued", "running"}:
            return job
        time.sleep(0.01)
    raise AssertionError("Refresh worker did not reach a terminal state.")


def _insert_job_record(
    db_path: Path,
    *,
    job_id: str,
    status: str,
    started_at: datetime,
    completed_at: datetime | None,
    stage_status: str,
) -> None:
    engine = create_sqlite_engine(db_path)
    AdminRefreshHistoryBase.metadata.create_all(bind=engine)
    factory = create_session_factory(engine)
    stage_time = started_at.isoformat().replace("+00:00", "Z")
    stages = [
        {
            "name": "crawl",
            "status": stage_status,
            "started_at": stage_time if stage_status == "running" else None,
            "completed_at": None,
            "counts": {},
            "failure_reason": None,
        }
    ]
    try:
        with factory.begin() as session:
            session.add(
                AdminRefreshRecord(
                    job_id=job_id,
                    status=status,
                    mode="resume",
                    publish_requested=False,
                    started_at=stage_time,
                    completed_at=(
                        completed_at.isoformat().replace("+00:00", "Z")
                        if completed_at
                        else None
                    ),
                    progress=5 if status == "running" else 0,
                    stages_json=json.dumps(stages),
                    failure_reason=None,
                )
            )
    finally:
        engine.dispose()


def test_refresh_history_persists_across_manager_reinitialization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_successful_pipeline(monkeypatch)
    settings = _settings(tmp_path)
    manager = AdminRefreshManager(settings, None)

    started = manager.start("smoke", publish=False)
    completed = _wait_for_terminal(manager, started.job_id)

    restored_manager = AdminRefreshManager(settings, None)
    restored_manager.initialize_history()
    restored = restored_manager.get_job(started.job_id)

    assert completed.status == "completed"
    assert restored.status == "completed"
    assert restored.job_id == started.job_id
    assert restored.mode == "smoke"
    assert restored.publish_requested is False
    assert restored.started_at == completed.started_at
    assert restored.completed_at == completed.completed_at
    assert restored.started_at.utcoffset() == timedelta(0)
    assert restored.completed_at is not None
    assert restored.completed_at.utcoffset() == timedelta(0)
    assert [stage.name for stage in restored.stages] == [
        "crawl",
        "index",
        "publish",
        "validate",
    ]


def test_interrupted_queued_and_running_jobs_are_failed_without_restart(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "crawl.sqlite3"
    started_at = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    _insert_job_record(
        db_path,
        job_id="queued-before-restart",
        status="queued",
        started_at=started_at,
        completed_at=None,
        stage_status="pending",
    )
    _insert_job_record(
        db_path,
        job_id="running-before-restart",
        status="running",
        started_at=started_at + timedelta(minutes=1),
        completed_at=None,
        stage_status="running",
    )
    manager = AdminRefreshManager(_settings(tmp_path), None)

    manager.initialize_history()

    queued = manager.get_job("queued-before-restart")
    running = manager.get_job("running-before-restart")
    assert queued.status == "failed"
    assert running.status == "failed"
    assert queued.completed_at is not None
    assert running.completed_at is not None
    assert queued.started_at == started_at
    assert running.started_at == started_at + timedelta(minutes=1)
    assert queued.failure_reason == "Backend restarted before the refresh completed."
    assert running.stages[0].status == "failed"
    assert manager.active() is None


def test_duplicate_job_id_never_overwrites_or_starts_a_worker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_successful_pipeline(monkeypatch)
    settings = _settings(tmp_path)
    original_manager = AdminRefreshManager(settings, None)
    original = original_manager.start("resume", publish=False)
    saved = _wait_for_terminal(original_manager, original.job_id)
    manager = AdminRefreshManager(settings, None)
    manager.initialize_history()

    class ThreadMustNotStart:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def start(self) -> None:
            pytest.fail("A duplicate job must not start a worker.")

    monkeypatch.setattr(
        "app.services.admin_refresh.uuid4",
        lambda: SimpleNamespace(hex=original.job_id),
    )
    monkeypatch.setattr("app.services.admin_refresh.Thread", ThreadMustNotStart)

    with pytest.raises(RefreshHistoryPersistenceError):
        manager.start("full", publish=False)

    unchanged = manager.get_job(original.job_id)
    assert unchanged.status == saved.status
    assert unchanged.started_at == saved.started_at
    assert unchanged.completed_at == saved.completed_at
    assert unchanged.mode == "resume"


def test_initial_persistence_failure_prevents_worker_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = AdminRefreshManager(_settings(tmp_path), None)
    worker_started = False

    class TrackingThread:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def start(self) -> None:
            nonlocal worker_started
            worker_started = True

    def fail_insert(record: dict, *, insert: bool = False) -> None:
        if insert:
            raise RefreshHistoryPersistenceError("safe persistence failure")

    monkeypatch.setattr(manager, "_persist_record", fail_insert)
    monkeypatch.setattr("app.services.admin_refresh.Thread", TrackingThread)

    with pytest.raises(RefreshHistoryPersistenceError):
        manager.start("smoke", publish=False)

    assert worker_started is False
    assert manager.active() is None


def test_queued_record_is_committed_before_worker_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = AdminRefreshManager(_settings(tmp_path), None)
    observed_statuses: list[str] = []

    class InspectingThread:
        def __init__(self, *, target, args, daemon) -> None:
            assert callable(target)
            assert daemon is True
            self.job_id = args[0]

        def start(self) -> None:
            engine = create_sqlite_engine(tmp_path / "crawl.sqlite3")
            factory = create_session_factory(engine)
            try:
                with factory() as session:
                    row = session.get(AdminRefreshRecord, self.job_id)
                    observed_statuses.append(row.status)
            finally:
                engine.dispose()

    monkeypatch.setattr("app.services.admin_refresh.Thread", InspectingThread)
    job = manager.start("smoke", publish=False)

    assert job.status == "queued"
    assert observed_statuses == ["queued"]


def test_failed_job_persists_only_sanitized_failure_reason(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sentinel = "authorization=fixture password=secret response=private"
    settings = _settings(tmp_path)
    manager = AdminRefreshManager(settings, None)

    def fail_crawl(**_kwargs):
        raise RuntimeError(sentinel)

    monkeypatch.setattr("app.services.admin_refresh.run_crawl_pipeline", fail_crawl)
    started = manager.start("resume", publish=False)
    failed = _wait_for_terminal(manager, started.job_id)

    restored = AdminRefreshManager(settings, None).get_job(started.job_id)
    assert failed.status == "failed"
    assert restored.status == "failed"
    assert restored.failure_reason == "Refresh stage failed."
    assert sentinel not in str(restored.model_dump())


def test_refresh_start_returns_safe_error_when_history_cannot_be_persisted(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)

    class FailingHistoryManager:
        def start(self, _mode: str, _publish: bool):
            raise RefreshHistoryPersistenceError("database path=/sensitive/private")

    with TestClient(create_app(settings=settings)) as client:
        client.app.state.admin_refresh = FailingHistoryManager()
        response = client.post(
            "/api/admin/refresh",
            headers={"Authorization": "Bearer fixture-admin-secret"},
            json={"mode": "resume", "publish": False},
        )

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Refresh history is unavailable; the job was not started."
    )
    assert "/sensitive/private" not in response.text


def test_refresh_history_api_keeps_refresh_job_list_shape(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_successful_pipeline(monkeypatch)
    settings = _settings(tmp_path)
    manager = AdminRefreshManager(settings, None)
    job = manager.start("resume", publish=False)
    _wait_for_terminal(manager, job.job_id)

    with TestClient(create_app(settings=settings)) as client:
        response = client.get(
            "/api/admin/refresh/history",
            headers={"Authorization": "Bearer fixture-admin-secret"},
        )

    assert response.status_code == 200
    history = response.json()
    assert isinstance(history, list)
    assert history[0]["job_id"] == job.job_id
    assert history[0]["status"] == "completed"
    assert isinstance(history[0]["started_at"], str)
    assert isinstance(history[0]["completed_at"], str)
    assert isinstance(history[0]["stages"], list)


def test_refresh_history_model_is_not_registered_with_shared_postgresql_metadata() -> None:
    from app.models.crawl import Base

    assert "admin_refresh_jobs" in AdminRefreshHistoryBase.metadata.tables
    assert "admin_refresh_jobs" not in Base.metadata.tables
