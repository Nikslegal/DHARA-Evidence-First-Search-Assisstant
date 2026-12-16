"""SQLAlchemy engine and session management for local SQLite and PostgreSQL persistence."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session, sessionmaker

import app.models.chunks  # noqa: F401 - register DocumentChunk with Base.metadata
import app.models.conversations  # noqa: F401 - register conversation tables
from app.models.crawl import Base
from app.database.runtime import DatabaseUnavailableError


def create_sqlite_engine(db_path: Path | str) -> Engine:
    """Create a SQLAlchemy SQLite engine with safe concurrency and FK settings."""
    if str(db_path) == ":memory:":
        url = "sqlite+pysqlite:///:memory:"
    else:
        resolved = Path(db_path)
        resolved.parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite+pysqlite:///{resolved.as_posix()}"

    engine = create_engine(
        url,
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_conn: Any, _connection_record: Any) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        if str(db_path) != ":memory:":
            cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    return engine


def normalize_database_url(database_url: str) -> URL:
    """Parse a configured URL and select the installed PostgreSQL driver."""
    if not isinstance(database_url, str) or not database_url.strip():
        raise ValueError("DATABASE_URL must be explicitly configured")
    try:
        url = make_url(database_url)
    except Exception as exc:
        raise ValueError("DATABASE_URL is malformed") from exc
    if url.drivername == "postgresql":
        return url.set(drivername="postgresql+psycopg")
    if url.drivername in {"postgresql+psycopg", "sqlite", "sqlite+pysqlite"}:
        if url.drivername == "sqlite":
            return url.set(drivername="sqlite+pysqlite")
        return url
    raise ValueError(
        "DATABASE_URL must use PostgreSQL with psycopg or explicit SQLite"
    )


def create_db_engine(database_url: str) -> Engine:
    """Create an engine for an explicit PostgreSQL or SQLite URL.

    An omitted URL is an error: callers must opt into a database rather than
    silently falling back to the local crawl database.
    """
    url = normalize_database_url(database_url)
    if url.get_backend_name() == "sqlite":
        engine = create_engine(
            url,
            connect_args={"check_same_thread": False},
            future=True,
        )

        @event.listens_for(engine, "connect")
        def _set_sqlite_fk(dbapi_conn: Any, _connection_record: Any) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return engine

    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        pool_timeout=30,
        pool_recycle=1800,
        future=True,
    )


def init_db(engine: Engine) -> None:
    """Create tables for SQLite tests only; production schemas use Alembic."""
    if engine.dialect.name != "sqlite":
        raise RuntimeError("init_db is SQLite-test-only; use Alembic for PostgreSQL")
    Base.metadata.create_all(bind=engine)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a configured SQLAlchemy sessionmaker bound to engine."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def verify_database_connection(engine: Engine) -> None:
    """Check the configured database without exposing driver or URL details."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        raise DatabaseUnavailableError(
            "The configured database could not be reached."
        ) from None
