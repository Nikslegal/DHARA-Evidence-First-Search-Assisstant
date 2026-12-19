"""Offline tests for PostgreSQL admin monitoring status and aggregates."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

from app.core.config import Settings
from app.services import admin_postgresql_monitoring as monitoring


def _settings() -> Settings:
    return Settings(_env_file=None, planned_embedding_model="fixture/model", planned_embedding_dim=3)


class _Runtime:
    dialect = "postgresql"

    def __init__(self, *, fail_probe: bool = False, fail_query: bool = False):
        self.engine = self
        self.fail_probe = fail_probe
        self.fail_query = fail_query

    @contextmanager
    def connect(self):
        if self.fail_probe:
            raise monitoring.SQLAlchemyError("secret connection detail")
        yield SimpleNamespace(execute=lambda _statement: None)

    @contextmanager
    def session(self):
        if self.fail_query:
            raise monitoring.SQLAlchemyError("secret SQL detail")
        yield _Session()


class _Session:
    def __init__(self):
        self.scalar_calls = 0
        self.scalars_calls = 0

    def scalar(self, _statement):
        self.scalar_calls += 1
        return (7, 5, 2)[self.scalar_calls - 1]

    def execute(self, _statement):
        return SimpleNamespace(all=lambda: [("fixture/model", 3), ("fixture/other", 4)])

    def scalars(self, _statement):
        self.scalars_calls += 1
        values = (("fixture/model", "fixture/other"), (3, 4))[self.scalars_calls - 1]
        return SimpleNamespace(all=lambda: values)


def test_unconfigured_database_returns_null_metrics() -> None:
    result = monitoring.monitor_postgresql(None, _settings())
    assert result.connection_status == "not_configured"
    assert result.metrics_status == "unavailable"
    assert result.published_documents is None
    assert result.published_chunks is None


def test_non_postgresql_runtime_is_not_queried() -> None:
    runtime = SimpleNamespace(dialect="sqlite")
    result = monitoring.monitor_postgresql(runtime, _settings())
    assert result.connection_status == "disconnected"
    assert result.published_chunks is None


def test_probe_failure_returns_disconnected_without_database_details(caplog) -> None:
    result = monitoring.monitor_postgresql(_Runtime(fail_probe=True), _settings())
    assert result.connection_status == "disconnected"
    assert result.published_chunks is None
    assert "secret connection detail" not in caplog.text


def test_schema_failure_returns_null_metrics(monkeypatch) -> None:
    class Inspector:
        def get_table_names(self):
            return ["crawled_documents"]

    monkeypatch.setattr(monitoring, "inspect", lambda _engine: Inspector())
    result = monitoring.monitor_postgresql(_Runtime(), _settings())
    assert result.connection_status == "connected"
    assert result.metrics_status == "schema_error"
    assert result.published_documents is None


def test_query_failure_returns_null_metrics_and_sanitized_log(monkeypatch, caplog) -> None:
    class Inspector:
        def get_table_names(self):
            return ["crawled_documents", "document_chunks"]

        def get_columns(self, _table):
            return [{"name": name} for name in {
                "id", "document_id", "embedding_model", "embedding_dim", "embedding_vector",
            }]

    monkeypatch.setattr(monitoring, "inspect", lambda _engine: Inspector())
    result = monitoring.monitor_postgresql(_Runtime(fail_query=True), _settings())
    assert result.metrics_status == "query_error"
    assert result.published_chunks is None
    assert "secret SQL detail" not in caplog.text


def test_healthy_metrics_count_only_vectors_matching_config(monkeypatch) -> None:
    class Inspector:
        def get_table_names(self):
            return ["crawled_documents", "document_chunks"]

        def get_columns(self, _table):
            return [{"name": name} for name in {
                "id", "document_id", "embedding_model", "embedding_dim", "embedding_vector",
            }]

    monkeypatch.setattr(monitoring, "inspect", lambda _engine: Inspector())
    result = monitoring.monitor_postgresql(_Runtime(), _settings())
    assert result.metrics_status == "available"
    assert result.published_documents == 7
    assert result.published_chunks == 5
    assert result.valid_embeddings == 2
    assert result.missing_or_incompatible_embeddings == 3
    assert result.embedding_coverage_percent == 40
    assert result.observed_embedding_model_ids == ("fixture/model", "fixture/other")
    assert result.observed_embedding_dimensions == (3, 4)
