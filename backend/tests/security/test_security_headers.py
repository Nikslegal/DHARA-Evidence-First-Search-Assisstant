"""Offline tests for browser security headers and existing CORS policy."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
from typing import Any

import httpx
from fastapi import Request

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import Settings
from app.main import create_app
from app.security.headers import SECURITY_HEADERS


def _request(
    app: Any,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    json: dict[str, Any] | None = None,
) -> httpx.Response:
    async def send_request() -> httpx.Response:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.request(method, path, headers=headers, json=json)

    return asyncio.run(send_request())


def _assert_security_headers(response: httpx.Response) -> None:
    for name, expected in SECURITY_HEADERS.items():
        assert response.headers[name] == expected
    csp = response.headers["content-security-policy"]
    assert "*" not in csp
    assert "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp


def test_security_headers_are_set_on_success_and_error_responses() -> None:
    app = create_app(settings=Settings(_env_file=None))
    successful = _request(app, "GET", "/health")
    missing_route = _request(app, "GET", "/not-a-route")
    validation_error = _request(app, "POST", "/api/v1/chat", json={})

    assert successful.status_code == 200
    assert missing_route.status_code == 404
    assert validation_error.status_code == 422
    for response in (successful, missing_route, validation_error):
        _assert_security_headers(response)


def test_security_headers_are_set_on_admin_responses_without_database_access(
    tmp_path: Path,
) -> None:
    token = "fixture-admin-token"
    app = create_app(
        settings=Settings(
            _env_file=None,
            admin_bearer_token=token,
            crawler_sqlite_path=str(tmp_path / "does-not-exist.sqlite3"),
        )
    )
    unauthorized = _request(app, "GET", "/api/admin/health")
    successful = _request(
        app,
        "GET",
        "/api/admin/health",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert unauthorized.status_code == 401
    assert successful.status_code == 200
    _assert_security_headers(unauthorized)
    _assert_security_headers(successful)


def test_unhandled_server_error_response_includes_security_headers() -> None:
    app = create_app(settings=Settings(_env_file=None))

    async def fail(_request: Request):
        raise RuntimeError("fixture-only failure detail")

    app.add_api_route("/test-unhandled-error", fail, methods=["GET"])
    response = _request(app, "GET", "/test-unhandled-error")

    assert response.status_code == 500
    assert "fixture-only failure detail" not in response.text
    _assert_security_headers(response)


def test_existing_cors_allowlist_and_methods_remain_unchanged() -> None:
    app = create_app(
        settings=Settings(
            _env_file=None,
            api_cors_origins=("https://frontend.fixture.invalid",),
        )
    )
    allowed = _request(
        app,
        "OPTIONS",
        "/api/v1/chat",
        headers={
            "Origin": "https://frontend.fixture.invalid",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    denied = _request(
        app,
        "OPTIONS",
        "/api/v1/chat",
        headers={
            "Origin": "https://unexpected.fixture.invalid",
            "Access-Control-Request-Method": "POST",
        },
    )

    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "https://frontend.fixture.invalid"
    assert allowed.headers["access-control-allow-methods"] == "GET, POST"
    assert "access-control-allow-origin" not in denied.headers
    _assert_security_headers(allowed)
    _assert_security_headers(denied)
