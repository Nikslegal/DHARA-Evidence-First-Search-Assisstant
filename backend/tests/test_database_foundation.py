"""Offline tests for database selection and application resource lifecycle."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text
from sqlalchemy.engine import URL

from app.core.config import Settings
from app.database.runtime import DatabaseUnavailableError
from app.database.session import (
    create_db_engine,
    create_session_factory,
    create_sqlite_engine,
    init_db,
    verify_database_connection,
)
import app.main as main_module
from app.main import create_app


def test_database_url_is_optional_outside_production() -> None:
    assert Settings(_env_file=None, database_url=None).database_url is None


def test_production_requires_a_non_sqlite_database_url() -> None:
    with pytest.raises(ValueError, match="DATABASE_URL is required"):
        Settings(_env_file=None, app_env="production", database_url=None)
    with pytest.raises(ValueError, match="SQLite DATABASE_URL"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url="sqlite+pysqlite:///:memory:",
        )


def test_explicit_postgresql_url_selects_psycopg_without_connecting() -> None:
    engine = create_db_engine(
        "postgresql://dhara:unused@example.invalid:5432/dhara"
    )
    try:
        assert engine.dialect.name == "postgresql"
        assert engine.dialect.driver == "psycopg"
        assert engine.pool._pre_ping is True
        assert engine.pool.size() == 5
    finally:
        engine.dispose()


def test_missing_or_unsupported_database_url_never_falls_back() -> None:
    with pytest.raises(TypeError):
        create_db_engine()  # type: ignore[call-arg]
    with pytest.raises(ValueError, match="explicitly configured"):
        create_db_engine("")
    with pytest.raises(ValueError, match="PostgreSQL with psycopg or explicit SQLite"):
        create_db_engine("mysql+pymysql://user:pass@example.invalid/db")


def test_explicit_sqlite_url_keeps_sqlite_pragmas_and_test_schema_support(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "explicit-test.sqlite3"
    url = URL.create("sqlite+pysqlite", database=str(db_path))
    engine = create_db_engine(url.render_as_string(hide_password=False))
    try:
        assert engine.dialect.name == "sqlite"
        with engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            assert connection.execute(text("SELECT 1")).scalar_one() == 1
        init_db(engine)
    finally:
        engine.dispose()


def test_init_db_rejects_postgresql_as_a_migration_mechanism() -> None:
    engine = create_db_engine(
        "postgresql+psycopg://dhara:unused@example.invalid:5432/dhara"
    )
    try:
        with pytest.raises(RuntimeError, match="use Alembic"):
            init_db(engine)
    finally:
        engine.dispose()


def test_configured_engine_and_session_factory_are_app_scoped_and_disposed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "app-lifecycle.sqlite3"
    url = URL.create("sqlite+pysqlite", database=str(db_path)).render_as_string(
        hide_password=False
    )
    real_factory = create_db_engine
    created = []
    disposed = []

    def create_and_track(database_url: str):
        engine = real_factory(database_url)
        original_dispose = engine.dispose

        def dispose(*args, **kwargs):
            disposed.append(engine)
            return original_dispose(*args, **kwargs)

        engine.dispose = dispose
        created.append(engine)
        return engine

    monkeypatch.setattr(main_module, "create_db_engine", create_and_track)
    app = create_app(
        settings=Settings(_env_file=None, database_url=url),
    )

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        engine = app.state.database_engine
        assert engine is created[0]
        assert app.state.session_factory.kw["bind"] is engine
        assert app.state.database_runtime.engine is engine
        assert app.state.chat_service.database is app.state.database_runtime
        with app.state.session_factory() as session:
            assert session.execute(text("SELECT 1")).scalar_one() == 1

    assert disposed == created
    assert app.state.database_engine is None
    assert app.state.session_factory is None


def test_app_refuses_production_configuration_without_database() -> None:
    # Settings validation rejects this before the application can silently choose SQLite.
    with pytest.raises(ValueError, match="DATABASE_URL is required"):
        Settings(_env_file=None, app_env="production", database_url=None)


def test_create_sqlite_engine_remains_available_to_existing_offline_tests(
    tmp_path: Path,
) -> None:
    engine = create_sqlite_engine(tmp_path / "legacy-offline-test.sqlite3")
    try:
        with engine.connect() as connection:
            assert connection.execute(text("SELECT 1")).scalar_one() == 1
    finally:
        engine.dispose()


def test_database_connection_error_is_sanitized() -> None:
    from sqlalchemy.exc import OperationalError

    engine = SimpleNamespace(
        connect=lambda: (_ for _ in ()).throw(
            OperationalError("connect", {}, Exception("secret-password"))
        )
    )
    with pytest.raises(DatabaseUnavailableError) as error:
        verify_database_connection(engine)
    assert error.value.public_detail == "The configured database could not be reached."
    assert "secret-password" not in str(error.value)


def test_database_transaction_commits_or_rolls_back_and_closes_sessions(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "transaction-lifecycle.sqlite3"
    engine = create_sqlite_engine(db_path)
    from app.database.runtime import DatabaseRuntime

    database = DatabaseRuntime(engine, create_session_factory(engine))
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE lifecycle_probe (value INTEGER)"))

        with database.transaction() as session:
            session.execute(text("INSERT INTO lifecycle_probe VALUES (1)"))

        with pytest.raises(RuntimeError, match="force rollback"):
            with database.transaction() as session:
                session.execute(text("INSERT INTO lifecycle_probe VALUES (2)"))
                raise RuntimeError("force rollback")

        with database.session() as session:
            values = session.execute(
                text("SELECT value FROM lifecycle_probe ORDER BY value")
            ).scalars().all()
        assert values == [1]
    finally:
        engine.dispose()
