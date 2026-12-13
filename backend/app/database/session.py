"""SQLAlchemy engine and session management for local crawl persistence."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.models.crawl import Base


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


def init_db(engine: Engine) -> None:
    """Create all database tables if they do not exist."""
    Base.metadata.create_all(bind=engine)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a configured SQLAlchemy sessionmaker bound to engine."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
