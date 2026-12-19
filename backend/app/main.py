"""FastAPI application factory for DHARA."""

from __future__ import annotations

from contextlib import asynccontextmanager
import inspect
import logging
from typing import AsyncIterator

logging.basicConfig(level=logging.INFO)

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import Engine

from app.api.routes import router
from app.api.admin_routes import router as admin_router
from app.core.config import Settings, get_settings
from app.database.runtime import DatabaseRuntime
from app.database.session import (
    create_db_engine,
    create_session_factory,
    verify_database_connection,
)
from app.services.chat import ChatService
from app.services.admin_refresh import (
    AdminRefreshManager,
    RefreshHistoryPersistenceError,
)
from app.security.headers import SecurityHeadersMiddleware, unhandled_error_response


logger = logging.getLogger(__name__)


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

    The lifespan creates an app-scoped engine/session factory when a database
    URL is configured, checks database connectivity, and builds the session
    factory. It disposes the engine and closes the service at shutdown.
    """
    configured = settings or get_settings()
    if (
        configured.app_env.strip().lower() in {"prod", "production"}
        and not configured.database_url
    ):
        raise ValueError("DATABASE_URL is required to start DHARA in production")
    service = chat_service

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        database_engine: Engine | None = None
        try:
            database_runtime: DatabaseRuntime | None = None
            if configured.database_url:
                database_engine = create_db_engine(configured.database_url)
                verify_database_connection(database_engine)
                database_runtime = DatabaseRuntime(
                    engine=database_engine,
                    session_factory=create_session_factory(database_engine),
                )
                _app.state.database_engine = database_engine
                _app.state.session_factory = database_runtime.session_factory
            _app.state.database_runtime = database_runtime
            _app.state.admin_settings = configured
            _app.state.admin_bearer_token = configured.admin_bearer_token
            admin_refresh = AdminRefreshManager(configured, database_runtime)
            try:
                admin_refresh.initialize_history()
            except RefreshHistoryPersistenceError as exc:
                logger.error(
                    "Admin refresh history could not be initialized "
                    "(exception_type=%s)",
                    type(exc).__name__,
                )
            _app.state.admin_refresh = admin_refresh
            active_service = (
                service if service is not None else ChatService(database=database_runtime)
            )
            if database_runtime is not None and isinstance(active_service, ChatService):
                if active_service.database is None:
                    active_service.bind_database(database_runtime)
            _app.state.chat_service = active_service
            yield
        finally:
            try:
                if service is not None:
                    await _close_service(service)
                elif "active_service" in locals():
                    await _close_service(active_service)
            finally:
                if database_engine is not None:
                    database_engine.dispose()
                _app.state.database_engine = None
                _app.state.session_factory = None
                _app.state.database_runtime = None
                _app.state.chat_service = service

    application = FastAPI(
        title="DHARA Evidence-First Search API",
        version="1.0.0",
        lifespan=lifespan,
    )
    application.state.chat_service = service
    application.state.database_engine = None
    application.state.session_factory = None
    application.state.database_runtime = None
    application.state.admin_settings = configured
    application.state.admin_bearer_token = configured.admin_bearer_token
    application.state.admin_refresh = AdminRefreshManager(configured, None)
    application.include_router(router)
    application.include_router(admin_router)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(configured.api_cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Accept", "Authorization", "Content-Type"],
    )
    application.add_middleware(SecurityHeadersMiddleware)
    application.add_exception_handler(Exception, unhandled_error_response)
    return application


app = create_app()

__all__ = ["app", "create_app"]
