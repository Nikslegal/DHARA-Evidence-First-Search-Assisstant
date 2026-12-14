"""Shared path resolution for retrieval over the configured SQLite database."""

from __future__ import annotations

from pathlib import Path

from app.core.config import get_settings


BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent


def resolve_database_path(db_path: Path | str | None = None) -> Path:
    """Resolve an explicit path or the configured crawler SQLite path."""
    configured_path = get_settings().crawler_sqlite_path if db_path is None else db_path
    return resolve_repository_path(configured_path)


def resolve_repository_path(path_value: Path | str) -> Path:
    """Resolve a repository-relative local path without changing absolute paths."""
    path = Path(path_value)
    return path if path.is_absolute() else REPO_ROOT / path
