"""Application-owned database resources passed to request-level services."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from collections.abc import Iterator

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker


class DatabaseUnavailableError(RuntimeError):
    """Database failure with a safe, deliberately non-sensitive public detail."""

    def __init__(self, public_detail: str) -> None:
        self.public_detail = public_detail
        super().__init__(public_detail)


@dataclass(frozen=True, slots=True)
class DatabaseRuntime:
    """Shared engine/session factory; callers create a new session per operation."""

    engine: Engine
    session_factory: sessionmaker[Session]

    @property
    def dialect(self) -> str:
        return self.engine.dialect.name

    @property
    def sqlite_path(self) -> str:
        """Return the configured SQLite path for the legacy SQLite adapters."""
        if self.dialect != "sqlite":
            raise DatabaseUnavailableError(
                "The configured database backend is not supported by SQLite retrieval."
            )
        database = self.engine.url.database
        if not database:
            raise DatabaseUnavailableError(
                "The configured SQLite database has no database path."
            )
        return database

    @contextmanager
    def session(self) -> Iterator[Session]:
        """Yield an operation-scoped session and always close it afterward."""
        with self.session_factory() as session:
            yield session

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        """Commit a successful unit of work or roll it back on any exception."""
        with self.session_factory.begin() as session:
            yield session


__all__ = ["DatabaseRuntime", "DatabaseUnavailableError"]
