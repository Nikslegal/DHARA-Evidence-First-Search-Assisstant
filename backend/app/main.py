"""FastAPI application factory for DHARA."""

from __future__ import annotations

from contextlib import asynccontextmanager
import inspect
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.core.config import Settings, get_settings
from app.services.chat import ChatService


async def _close_service(service: object) -> None:
    """Close an application-owned service when it provides a close hook."""
    close = getattr(service, "aclose", None)
    if not callable(close):
        close = getattr(service, "close", None)
    if callable(close):
        result = close()
        if inspect.isawaitable(result):
            await result


def create_app(
    *,
    settings: Settings | None = None,
    chat_service: ChatService | None = None,
) -> FastAPI:
    """Create a configured application with one app-scoped ChatService.

    ChatService creates and closes an Ollama provider for each request, so app
    startup does not initialize a model, database connection, or HTTP client.
    The lifespan closes the service itself if a future implementation owns
    long-lived resources.
    """
    configured = settings or get_settings()
    service = chat_service if chat_service is not None else ChatService()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await _close_service(service)

    application = FastAPI(
        title="DHARA Evidence-First Search API",
        version="1.0.0",
        lifespan=lifespan,
    )
    application.state.chat_service = service
    application.include_router(router)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(configured.api_cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )
    return application


app = create_app()

__all__ = ["app", "create_app"]
