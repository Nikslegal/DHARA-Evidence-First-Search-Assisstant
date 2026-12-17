"""Offline tests for protected aggregate admin operations."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
import time

from fastapi.testclient import TestClient
import pytest

from app.core.config import Settings
from app.main import create_app
from app.schemas.admin import RefreshJob
from app.services.admin_refresh import AdminRefreshManager


def test_admin_routes_reject_missing_credentials() -> None:
    settings = Settings(_env_file=None, admin_bearer_token="fixture-admin-secret")
    with TestClient(create_app(settings=settings)) as client:
        assert client.get("/api/admin/overview").status_code == 401


def test_admin_routes_reject_invalid_credentials() -> None:
    settings = Settings(_env_file=None, admin_bearer_token="fixture-admin-secret")
    with TestClient(create_app(settings=settings)) as client:
        response = client.get(
            "/api/admin/overview",
            headers={"Authorization": "Bearer wrong-secret"},
        )
    assert response.status_code == 401
    assert "invalid" not in response.text.lower()


def test_admin_overview_requires_configured_server_secret() -> None:
    settings = Settings(_env_file=None, admin_bearer_token=None)
    with TestClient(create_app(settings=settings)) as client:
        response = client.get(
            "/api/admin/overview",
            headers={"Authorization": "Bearer any-secret"},
        )
    assert response.status_code == 503
    assert "database" not in response.text.lower()


def test_valid_admin_token_can_read_aggregate_overview() -> None:
    settings = Settings(_env_file=None, admin_bearer_token="fixture-admin-secret")
    with TestClient(create_app(settings=settings)) as client:
        response = client.get(
            "/api/admin/overview",
            headers={"Authorization": "Bearer fixture-admin-secret"},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["health"]["api"] == "connected"
    assert body["total_documents"] == 0
    assert body["total_chunks"] == 0
    assert "extracted_text" not in str(body)


def test_admin_refresh_rejects_missing_credentials() -> None:
    settings = Settings(_env_file=None, admin_bearer_token="fixture-admin-secret")
    with TestClient(create_app(settings=settings)) as client:
        response = client.post(
            "/api/admin/refresh",
            json={"mode": "resume", "publish": False},
        )
    assert response.status_code == 401


def test_cors_preflight_allows_authorization_for_explicit_origin() -> None:
    settings = Settings(
        _env_file=None,
        api_cors_origins=("http://127.0.0.1:5173",),
        admin_bearer_token="fixture-admin-secret",
    )
    with TestClient(create_app(settings=settings)) as client:
        response = client.options(
            "/api/admin/overview",
            headers={
                "Origin": "http://127.0.0.1:5173",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"
    assert "authorization" in response.headers["access-control-allow-headers"].lower()


def test_cors_preflight_rejects_disallowed_origin() -> None:
    settings = Settings(
        _env_file=None,
        api_cors_origins=("http://127.0.0.1:5173",),
        admin_bearer_token="fixture-admin-secret",
    )
    with TestClient(create_app(settings=settings)) as client:
        response = client.options(
            "/api/admin/overview",
            headers={
                "Origin": "https://untrusted.example",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
    assert "access-control-allow-origin" not in response.headers


def test_refresh_publish_is_rejected_when_disabled() -> None:
    settings = Settings(
        _env_file=None,
        admin_bearer_token="fixture-admin-secret",
        refresh_publish_enabled=False,
    )
    with TestClient(create_app(settings=settings)) as client:
        response = client.post(
            "/api/admin/refresh",
            headers={"Authorization": "Bearer fixture-admin-secret"},
            json={"mode": "resume", "publish": True},
        )
    assert response.status_code == 403
    assert "disabled" in response.json()["detail"].lower()
    assert "database" not in response.text.lower()


def test_refresh_publish_request_is_accepted_when_enabled() -> None:
    settings = Settings(
        _env_file=None,
        admin_bearer_token="fixture-admin-secret",
        refresh_publish_enabled=True,
    )

    class StubRefreshManager:
        def start(self, mode: str, publish: bool) -> RefreshJob:
            assert mode == "resume"
            assert publish is True
            now = datetime.now(UTC)
            return RefreshJob(
                job_id="fixture-job",
                status="queued",
                mode="resume",
                publish_requested=True,
                started_at=now,
                completed_at=None,
                progress=0,
                stages=(),
            )

    with TestClient(create_app(settings=settings)) as client:
        client.app.state.admin_refresh = StubRefreshManager()
        response = client.post(
            "/api/admin/refresh",
            headers={"Authorization": "Bearer fixture-admin-secret"},
            json={"mode": "resume", "publish": True},
        )
    assert response.status_code == 202
    assert response.json()["job_id"] == "fixture-job"


def test_refresh_manager_releases_lock_and_sanitizes_failure(
    tmp_path,
    monkeypatch,
) -> None:
    settings = Settings(
        _env_file=None,
        crawler_sqlite_path=str(tmp_path / "crawl.sqlite3"),
        crawler_inventory_csv_path=str(tmp_path / "inventory.csv"),
    )
    manager = AdminRefreshManager(settings, None)

    def fail_crawl(**_kwargs):
        raise RuntimeError("secret=/tmp/private.sqlite3 password=fixture")

    monkeypatch.setattr("app.services.admin_refresh.run_crawl_pipeline", fail_crawl)
    job = manager.start("resume", publish=False)

    for _ in range(100):
        if manager.active() is None:
            break
        time.sleep(0.02)

    completed = manager.get_job(job.job_id)
    assert manager.active() is None
    assert completed.status == "failed"
    assert completed.failure_reason == "Refresh stage failed."
    assert "fixture" not in str(completed.model_dump())
    assert "/tmp/" not in str(completed.model_dump())


def test_refresh_job_publish_enabled_runs_publish_stage(
    tmp_path,
    monkeypatch,
) -> None:
    db_path = tmp_path / "crawl.sqlite3"
    settings = Settings(
        _env_file=None,
        crawler_sqlite_path=str(db_path),
        crawler_inventory_csv_path=str(tmp_path / "inventory.csv"),
        refresh_publish_enabled=True,
    )
    database = SimpleNamespace(dialect="postgresql")
    manager = AdminRefreshManager(settings, database)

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
    monkeypatch.setattr(
        "app.services.admin_refresh.publish_sqlite_to_postgresql",
        lambda *_args: SimpleNamespace(
            documents_inserted=1,
            chunks_inserted=1,
            pages_inserted=1,
        ),
    )

    job = manager.start("resume", publish=True)
    for _ in range(100):
        if manager.active() is None:
            break
        time.sleep(0.02)

    completed = manager.get_job(job.job_id)
    publish_stage = next(stage for stage in completed.stages if stage.name == "publish")
    assert manager.active() is None
    assert completed.status == "completed"
    assert publish_stage.status == "completed"


def test_refresh_start_unexpected_error_is_sanitized() -> None:
    settings = Settings(
        _env_file=None,
        admin_bearer_token="fixture-admin-secret",
        refresh_publish_enabled=False,
    )

    class FailingRefreshManager:
        def start(self, mode: str, publish: bool):
            raise RuntimeError("postgresql://user:secret@private-host/db")

    with TestClient(create_app(settings=settings)) as client:
        client.app.state.admin_refresh = FailingRefreshManager()
        response = client.post(
            "/api/admin/refresh",
            headers={"Authorization": "Bearer fixture-admin-secret"},
            json={"mode": "resume", "publish": False},
        )
    assert response.status_code == 500
    assert "secret" not in response.text
    assert "private-host" not in response.text
    assert response.json()["detail"] == "The refresh job could not be started."


@pytest.mark.parametrize(
    "payload",
    [
        {"mode": "invalid", "publish": False},
        {"mode": "resume", "publish": "true"},
        {"mode": "resume", "publish": False, "unexpected": "value"},
    ],
)
def test_refresh_request_validation_rejects_invalid_input(payload: dict) -> None:
    settings = Settings(
        _env_file=None,
        admin_bearer_token="fixture-admin-secret",
        refresh_publish_enabled=False,
    )
    with TestClient(create_app(settings=settings)) as client:
        response = client.post(
            "/api/admin/refresh",
            headers={"Authorization": "Bearer fixture-admin-secret"},
            json=payload,
        )
    assert response.status_code == 422


@pytest.mark.parametrize("job_id", ["bad id", "x" * 129])
def test_refresh_status_rejects_malformed_job_id(job_id: str) -> None:
    settings = Settings(
        _env_file=None,
        admin_bearer_token="fixture-admin-secret",
    )
    with TestClient(create_app(settings=settings)) as client:
        response = client.get(
            f"/api/admin/refresh/{job_id}",
            headers={"Authorization": "Bearer fixture-admin-secret"},
        )
    assert response.status_code == 422
