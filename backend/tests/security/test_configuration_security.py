"""Production configuration and secret-response regression tests."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest
from pydantic import ValidationError
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import Settings
from app.main import create_app


def test_production_requires_https_cors_origins() -> None:
    with pytest.raises(ValidationError, match="HTTPS"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url="postgresql+psycopg://fixture.invalid/dhara",
            api_cors_origins=("http://frontend.fixture.invalid",),
        )


@pytest.mark.parametrize(
    "origin",
    ["*", "https://*.fixture.invalid", "ftp://fixture.invalid"],
)
def test_unsafe_cors_origins_are_rejected(origin: str) -> None:
    with pytest.raises(ValidationError, match="api_cors_origins"):
        Settings(_env_file=None, api_cors_origins=(origin,))


def test_missing_admin_token_is_not_returned_in_api_response() -> None:
    supplied = "fixture-only-supplied-token"
    with TestClient(create_app(settings=Settings(_env_file=None))) as client:
        response = client.get(
            "/api/admin/overview",
            headers={"Authorization": f"Bearer {supplied}"},
        )

    assert response.status_code == 503
    assert supplied not in response.text
