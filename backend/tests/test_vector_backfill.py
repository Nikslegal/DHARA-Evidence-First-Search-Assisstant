"""Offline unit tests for the PostgreSQL embedding vector backfill utility."""

from __future__ import annotations

from contextlib import contextmanager
import json
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.dml import Update
from sqlalchemy.sql.selectable import Select

from app.retrieval.embeddings import EXPECTED_DIMENSION, MODEL_ID
from app.retrieval.vector_backfill import (
    BACKFILL_DATABASE_URL_ENV,
    backfill_embedding_vectors,
    main,
    _validate_embedding_json,
)


def _unit_vector(first: float = 1.0) -> list[float]:
    return [first, *([0.0] * (EXPECTED_DIMENSION - 1))]


def _row(
    chunk_id: int,
    *,
    raw: str | None = None,
    model: str | None = MODEL_ID,
    dimension: int | None = EXPECTED_DIMENSION,
) -> dict[str, Any]:
    return {
        "id": chunk_id,
        "embedding_model": model,
        "embedding_dim": dimension,
        "embedding_json": raw if raw is not None else json.dumps(_unit_vector()),
    }


@pytest.mark.parametrize(
    ("raw", "model", "dimension", "expected_reason"),
    [
        ("not-json", MODEL_ID, EXPECTED_DIMENSION, "malformed_json"),
        (json.dumps({"vector": []}), MODEL_ID, EXPECTED_DIMENSION, "not_a_list"),
        (json.dumps([1.0] * (EXPECTED_DIMENSION - 1)), MODEL_ID, EXPECTED_DIMENSION, "wrong_dimension"),
        (json.dumps(["1.0", *([0.0] * (EXPECTED_DIMENSION - 1))]), MODEL_ID, EXPECTED_DIMENSION, "non_numeric_value"),
        (json.dumps([True, *([0.0] * (EXPECTED_DIMENSION - 1))]), MODEL_ID, EXPECTED_DIMENSION, "non_numeric_value"),
        (json.dumps([float("nan"), *([0.0] * (EXPECTED_DIMENSION - 1))]), MODEL_ID, EXPECTED_DIMENSION, "non_finite_value"),
        (json.dumps([float("inf"), *([0.0] * (EXPECTED_DIMENSION - 1))]), MODEL_ID, EXPECTED_DIMENSION, "non_finite_value"),
        (json.dumps([0.0] * EXPECTED_DIMENSION), MODEL_ID, EXPECTED_DIMENSION, "zero_norm"),
        (json.dumps(_unit_vector(2.0)), MODEL_ID, EXPECTED_DIMENSION, "not_normalized"),
        (json.dumps(_unit_vector()), "fixture/other-model", EXPECTED_DIMENSION, "wrong_model"),
        (json.dumps(_unit_vector()), MODEL_ID, 3, "wrong_metadata_dimension"),
    ],
)
def test_embedding_validation_reports_invalid_candidates(
    raw: str,
    model: str | None,
    dimension: int | None,
    expected_reason: str,
) -> None:
    vector, reason = _validate_embedding_json(
        raw,
        embedding_model=model,
        embedding_dim=dimension,
    )
    assert vector is None
    assert reason == expected_reason


def test_embedding_validation_accepts_normalized_384_dimensional_vector() -> None:
    raw = json.dumps(_unit_vector())
    vector, reason = _validate_embedding_json(
        raw,
        embedding_model=MODEL_ID,
        embedding_dim=EXPECTED_DIMENSION,
    )
    assert reason is None
    assert vector == _unit_vector()


def test_embedding_validation_uses_existing_normalization_tolerance() -> None:
    raw = json.dumps(_unit_vector(1.0005))
    vector, reason = _validate_embedding_json(
        raw,
        embedding_model=MODEL_ID,
        embedding_dim=EXPECTED_DIMENSION,
    )
    assert reason is None
    assert vector is not None


def test_embedding_validation_reports_missing_json() -> None:
    vector, reason = _validate_embedding_json(
        None,
        embedding_model=MODEL_ID,
        embedding_dim=EXPECTED_DIMENSION,
    )
    assert vector is None
    assert reason == "missing_json"


class _FakeResult:
    def __init__(self, rows: list[dict[str, Any]] | None = None, rowcount: int = 0) -> None:
        self._rows = rows or []
        self.rowcount = rowcount

    def mappings(self) -> _FakeResult:
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows

    def one_or_none(self) -> Any | None:
        return SimpleNamespace(**self._rows[0]) if self._rows else None


class _FakeDatabase:
    dialect = "postgresql"

    def __init__(
        self,
        batches: list[list[dict[str, Any]]],
        update_rowcounts: list[int],
    ) -> None:
        self.batches = list(batches)
        self.update_rowcounts = list(update_rowcounts)
        self.transaction_count = 0
        self.select_statements: list[Select[Any]] = []
        self.update_statements: list[Update] = []
        self.current_rows: list[dict[str, Any]] = []
        self.did_zero_update = False

    @contextmanager
    def transaction(self):
        self.transaction_count += 1
        yield _FakeSession(self)


class _FakeSession:
    def __init__(self, database: _FakeDatabase) -> None:
        self.database = database

    def execute(self, statement):
        if isinstance(statement, Select):
            if self.database.did_zero_update:
                self.database.did_zero_update = False
                return _FakeResult(rows=self.database.current_rows)
            self.database.select_statements.append(statement)
            rows = self.database.batches.pop(0)
            return _FakeResult(rows=rows)
        if isinstance(statement, Update):
            self.database.update_statements.append(statement)
            rowcount = self.database.update_rowcounts.pop(0)
            self.database.did_zero_update = rowcount == 0
            return _FakeResult(rowcount=rowcount)
        raise AssertionError(f"Unexpected statement type: {type(statement).__name__}")


def test_backfill_uses_bounded_transactions_and_reports_aggregate_skip_reasons() -> None:
    database = _FakeDatabase(
        batches=[
            [
                _row(1),
                _row(2, model="fixture/other-model"),
            ],
            [_row(3, raw="broken-json")],
            [],
        ],
        update_rowcounts=[1],
    )

    summary = backfill_embedding_vectors(database, batch_size=2)  # type: ignore[arg-type]

    assert summary.scanned == 3
    assert summary.updated == 1
    assert summary.skipped == 2
    assert summary.skip_reasons == {"malformed_json": 1, "wrong_model": 1}
    assert database.transaction_count == 3
    assert all(statement._limit_clause.value == 2 for statement in database.select_statements)

    update = database.update_statements[0]
    compiled_update = str(update.compile(dialect=postgresql.dialect()))
    assert "embedding_vector IS NULL" in compiled_update
    assert {key.name for key in update._values} == {"embedding_vector"}
    assert "SET embedding_vector" in compiled_update
    assert "embedding_json IS NOT DISTINCT FROM" in compiled_update


def test_backfill_does_not_overwrite_vector_populated_by_a_concurrent_writer() -> None:
    database = _FakeDatabase(batches=[[_row(9)], []], update_rowcounts=[0])
    database.current_rows = [{"embedding_vector": [1.0], "embedding_json": "unchanged"}]

    summary = backfill_embedding_vectors(database, batch_size=1)  # type: ignore[arg-type]

    assert summary.scanned == 1
    assert summary.updated == 0
    assert summary.skipped == 1
    assert summary.skip_reasons == {"already_populated": 1}
    compiled_select = str(
        database.select_statements[0].compile(dialect=postgresql.dialect())
    )
    assert "embedding_vector IS NULL" in compiled_select


def test_expected_model_and_dimension_are_explicit_and_checked() -> None:
    vector, reason = _validate_embedding_json(
        json.dumps(_unit_vector()),
        embedding_model="fixture/model-v2",
        embedding_dim=EXPECTED_DIMENSION,
        expected_model="fixture/model-v2",
    )
    assert vector == _unit_vector()
    assert reason is None

    database = _FakeDatabase(batches=[], update_rowcounts=[])
    with pytest.raises(ValueError, match="requires 384 dimensions"):
        backfill_embedding_vectors(database, expected_dimension=3)  # type: ignore[arg-type]


def test_backfill_rejects_sqlite_runtime_before_opening_a_transaction() -> None:
    database = SimpleNamespace(dialect="sqlite", transaction=lambda: pytest.fail("opened transaction"))
    with pytest.raises(ValueError, match="requires PostgreSQL"):
        backfill_embedding_vectors(database)  # type: ignore[arg-type]


def test_cli_requires_an_explicit_backfill_database_url(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv(BACKFILL_DATABASE_URL_ENV, raising=False)
    assert main([]) == 2
    assert BACKFILL_DATABASE_URL_ENV in capsys.readouterr().err


@pytest.mark.parametrize("batch_size", [0, -1, True, 1.5])
def test_backfill_rejects_invalid_batch_size(batch_size: int) -> None:
    database = _FakeDatabase(batches=[], update_rowcounts=[])
    with pytest.raises(ValueError, match="batch_size must be a positive integer"):
        backfill_embedding_vectors(database, batch_size=batch_size)  # type: ignore[arg-type]
