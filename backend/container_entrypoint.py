"""Adapt the host PostgreSQL URL to the Compose network without logging it."""

from __future__ import annotations

import os
import sys
from urllib.parse import urlsplit, urlunsplit


def _container_database_url(database_url: str) -> str:
    """Change only the host authority, preserving escaped credentials and options."""
    try:
        parts = urlsplit(database_url)
        hostname = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise RuntimeError("DATABASE_URL is malformed for the backend container") from exc

    if (
        parts.scheme not in {"postgresql", "postgresql+psycopg"}
        or hostname not in {"localhost", "127.0.0.1"}
        or port != 5433
        or "@" not in parts.netloc
        or not parts.path.strip("/")
    ):
        raise RuntimeError(
            "The container requires the configured host PostgreSQL URL on port 5433"
        )

    user_info = parts.netloc.rsplit("@", 1)[0]
    authority = f"{user_info}@postgres:5432"
    return urlunsplit((parts.scheme, authority, parts.path, parts.query, parts.fragment))


def main() -> None:
    """Rewrite the connection host in memory and exec the requested process."""
    if len(sys.argv) < 2:
        raise SystemExit("container entrypoint requires a command")
    configured_url = os.environ.get("DATABASE_URL", "")
    if not configured_url:
        raise SystemExit("DATABASE_URL is required by the backend container")
    os.environ["DATABASE_URL"] = _container_database_url(configured_url)
    os.execvp(sys.argv[1], sys.argv[1:])


if __name__ == "__main__":
    main()
