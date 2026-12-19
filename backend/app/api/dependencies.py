"""FastAPI dependencies for application-scoped orchestration services."""

import hmac
import time

from fastapi import Header, HTTPException, Request, status

from app.services.chat import ChatService


_failed_attempts: dict[str, list[float]] = {}
_chat_attempts: dict[str, list[float]] = {}


def limit_chat_requests(request: Request) -> None:
    """Apply a process-local chat request limit until a shared gateway is available."""
    client_ip = request.client.host if request.client else "unknown"
    limit = getattr(request.app.state.admin_settings, "chat_rate_limit_per_minute", 30)
    now = time.monotonic()
    recent = [attempt for attempt in _chat_attempts.get(client_ip, []) if now - attempt < 60]
    if len(recent) >= limit:
        _chat_attempts[client_ip] = recent
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many chat requests.",
        )
    recent.append(now)
    _chat_attempts[client_ip] = recent


def require_admin(
    request: Request,
    authorization: str | None = Header(default=None),
) -> None:
    """Require a configured server-side bearer token for all admin operations."""
    token = getattr(request.app.state, "admin_bearer_token", None)
    if not isinstance(token, str) or not token.strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin authentication is not configured.",
        )

    client_ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    recent = [attempt for attempt in _failed_attempts.get(client_ip, []) if now - attempt < 60]
    if len(recent) >= 10:
        _failed_attempts[client_ip] = recent
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many authentication failures.",
        )

    scheme, _, supplied = (authorization or "").partition(" ")
    authorized = (
        scheme.lower() == "bearer"
        and bool(supplied)
        and hmac.compare_digest(supplied.strip(), token)
    )
    if not authorized:
        recent.append(now)
        _failed_attempts[client_ip] = recent
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    _failed_attempts.pop(client_ip, None)


def get_chat_service(request: Request) -> ChatService:
    """Return the service owned by this application instance.

    Tests and integrations can replace this dependency through FastAPI's
    ``app.dependency_overrides`` mapping. The service itself holds no
    request-specific state; provider clients are created and closed per call.
    """
    return request.app.state.chat_service


__all__ = ["get_chat_service"]
