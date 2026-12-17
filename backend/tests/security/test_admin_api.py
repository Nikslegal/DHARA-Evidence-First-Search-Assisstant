"""Admin authentication, refresh validation, and response secrecy tests."""

from __future__ import annotations

from pathlib import Path
import sys
import time

from fastapi.testclient import TestClient
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api import dependencies
from app.core.config import Settings
from app.main import create_app
from app.services.admin_refresh import AdminRefreshManager


_TOKEN = "fixture-only-admin-token"


@pytest.mark.parametrize(
    "authorization",
    [None, "Bearer", "Basic fixture", "Bearer wrong-token", "bearer wrong-token"],
)
def test_admin_rejects_missing_or_invalid_bearer_tokens(
    authorization: str | None,
) -> None:
    settings = Settings(_env_file=None, admin_bearer_token=_TOKEN)
    headers = {"Authorization": authorization} if authorization is not None else {}

    with TestClient(create_app(settings=settings)) as client:
        response = client.get("/api/admin/overview", headers=headers)

    assert response.status_code == 401
    assert _TOKEN not in response.text


def test_admin_authentication_failures_are_throttled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dependencies, "_failed_attempts", {})
    settings = Settings(_env_file=None, admin_bearer_token=_TOKEN)

    with TestClient(create_app(settings=settings)) as client:
        responses = [
            client.get(
                "/api/admin/overview",
                headers={"Authorization": "Bearer invalid-fixture-token"},
            )
            for _ in range(11)
        ]

    assert [response.status_code for response in responses[:10]] == [401] * 10
    assert responses[10].status_code == 429
    assert all(_TOKEN not in response.text for response in responses)


def test_refresh_requires_authentication_and_rejects_invalid_parameters() -> None:
    settings = Settings(_env_file=None, admin_bearer_token=_TOKEN)

    with TestClient(create_app(settings=settings)) as client:
        unauthorized = client.post(
            "/api/admin/refresh",
            json={"mode": "resume", "publish": False},
        )
        invalid = client.post(
            "/api/admin/refresh",
            headers={"Authorization": f"Bearer {_TOKEN}"},
            json={"mode": "invalid", "publish": "true"},
        )

    assert unauthorized.status_code == 401
    assert invalid.status_code == 422
    assert _TOKEN not in unauthorized.text + invalid.text


def test_unconfigured_admin_token_fails_closed_without_echoing_credentials() -> None:
    with TestClient(create_app(settings=Settings(_env_file=None))) as client:
        response = client.get(
            "/api/admin/overview",
            headers={"Authorization": "Bearer fixture-supplied-token"},
        )

    assert response.status_code == 503
    assert "fixture-supplied-token" not in response.text
    assert "database" not in response.text.lower()


def test_admin_refresh_exception_does_not_log_secret_values(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sentinel = (
        "fixture-private-response-body Authorization: Bearer fixture-token "
        "password=fixture-password"
    )
    settings = Settings(_env_file=None, admin_bearer_token=_TOKEN)

    class FailingRefreshManager:
        def start(self, _mode: str, _publish: bool):
            raise RuntimeError(sentinel)

    with TestClient(create_app(settings=settings)) as client:
        client.app.state.admin_refresh = FailingRefreshManager()
        response = client.post(
            "/api/admin/refresh",
            headers={"Authorization": f"Bearer {_TOKEN}"},
            json={"mode": "resume", "publish": False},
        )

    assert response.status_code == 500
    assert sentinel not in response.text
    assert sentinel not in caplog.text
    assert "RuntimeError" in caplog.text


def test_refresh_worker_logs_only_exception_type_and_safe_stage_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sentinel = (
        "fixture-private-response-body Authorization: Bearer fixture-token "
        "password=fixture-password"
    )
    settings = Settings(
        _env_file=None,
        crawler_sqlite_path=str(tmp_path / "crawl.sqlite3"),
        crawler_inventory_csv_path=str(tmp_path / "inventory.csv"),
    )
    manager = AdminRefreshManager(settings, None)

    def fail_crawl(**_kwargs):
        raise RuntimeError(sentinel)

    monkeypatch.setattr("app.services.admin_refresh.run_crawl_pipeline", fail_crawl)
    job = manager.start("resume", publish=False)
    for _ in range(100):
        if manager.active() is None:
            break
        time.sleep(0.02)

    assert manager.get_job(job.job_id).status == "failed"
    assert "RuntimeError" in caplog.text
    assert "stage crawl" in caplog.text
    assert sentinel not in caplog.text
    assert "fixture-token" not in caplog.text
    assert "fixture-password" not in caplog.text
