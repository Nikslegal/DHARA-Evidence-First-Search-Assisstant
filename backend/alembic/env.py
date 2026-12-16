"""Alembic environment configured from DHARA settings."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import get_settings
import app.models.chunks  # noqa: F401 - register all ORM tables
import app.models.conversations  # noqa: F401 - register conversation tables
from app.models.crawl import Base
from app.database.session import normalize_database_url


config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_url() -> str:
    configured_url = get_settings().database_url
    if not configured_url:
        raise RuntimeError("DATABASE_URL must be set to run PostgreSQL migrations")
    normalized = normalize_database_url(configured_url)
    if normalized.get_backend_name() != "postgresql":
        raise RuntimeError("Alembic migrations require a PostgreSQL DATABASE_URL")
    return normalized.render_as_string(hide_password=False)


def run_migrations_offline() -> None:
    """Run migration SQL generation without opening a database connection."""
    url = _database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations using a short-lived, pre-ping SQLAlchemy engine."""
    url = _database_url().replace("%", "%%")
    config.set_main_option("sqlalchemy.url", url)
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        pool_pre_ping=True,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
