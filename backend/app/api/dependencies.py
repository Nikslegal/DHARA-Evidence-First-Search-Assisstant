"""FastAPI dependencies for application-scoped orchestration services."""

from fastapi import Request

from app.services.chat import ChatService


def get_chat_service(request: Request) -> ChatService:
    """Return the service owned by this application instance.

    Tests and integrations can replace this dependency through FastAPI's
    ``app.dependency_overrides`` mapping. The service itself holds no
    request-specific state; provider clients are created and closed per call.
    """
    return request.app.state.chat_service


__all__ = ["get_chat_service"]
