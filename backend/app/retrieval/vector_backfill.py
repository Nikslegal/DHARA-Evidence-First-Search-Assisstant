"""Resumable utility to copy valid legacy JSON embeddings into PostgreSQL pgvector.

This utility is never run during application startup. From the backend directory,
set ``DHARA_BACKFILL_DATABASE_URL`` explicitly and run
``python -m app.retrieval.vector_backfill --batch-size 100``.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, dataclass
import json
import math
import os
import sys
from typing import Any

from sqlalchemy import and_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.sql.elements import ColumnElement

from app.database.runtime import DatabaseRuntime, DatabaseUnavailableError
from app.database.session import create_db_engine, create_session_factory
from app.models.chunks import DocumentChunk
from app.retrieval.embeddings import EXPECTED_DIMENSION, MODEL_ID
from app.retrieval.vector_engine import (
    _NORMALIZED_TOLERANCE,
    _validated_unit_vector,
)


BACKFILL_DATABASE_URL_ENV = "DHARA_BACKFILL_DATABASE_URL"
DEFAULT_BATCH_SIZE = 100


@dataclass(frozen=True, slots=True)
class BackfillSummary:
    """Aggregate outcome counts; never includes document or vector contents."""

    scanned: int
    updated: int
    skipped: int
    skip_reasons: dict[str, int]


def _validate_embedding_json(
    embedding_json: str | None,
    *,
    embedding_model: str | None,
    embedding_dim: int | None,
    expected_model: str = MODEL_ID,
    expected_dimension: int = EXPECTED_DIMENSION,
) -> tuple[list[float] | None, str | None]:
    """Return a validated normalized vector or a stable aggregate skip reason."""
    if embedding_model != expected_model:
        return None, "wrong_model"
    if embedding_dim != expected_dimension:
        return None, "wrong_metadata_dimension"
    if embedding_json is None:
        return None, "missing_json"
    if not isinstance(embedding_json, str):
        return None, "invalid_json_type"
    try:
        parsed: Any = json.loads(embedding_json)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None, "malformed_json"
    if not isinstance(parsed, list):
        return None, "not_a_list"
    if len(parsed) != expected_dimension:
        return None, "wrong_dimension"
    if any(
        isinstance(value, bool) or not isinstance(value, (int, float))
        for value in parsed
    ):
        return None, "non_numeric_value"

    try:
        vector = [float(value) for value in parsed]
    except (OverflowError, TypeError, ValueError):
        return None, "non_finite_value"
    if not all(math.isfinite(value) for value in vector):
        return None, "non_finite_value"

    try:
        norm = math.sqrt(math.fsum(value * value for value in vector))
    except (OverflowError, ValueError):
        return None, "non_finite_norm"
    if not math.isfinite(norm):
        return None, "non_finite_norm"
    if norm == 0:
        return None, "zero_norm"
    if not math.isclose(
        norm,
        1.0,
        rel_tol=_NORMALIZED_TOLERANCE,
        abs_tol=_NORMALIZED_TOLERANCE,
    ):
        return None, "not_normalized"

    # Keep acceptance exactly aligned with vector retrieval's stored-vector check.
    validated = _validated_unit_vector(vector, expected_dimension)
    if validated is None:
        return None, "invalid_vector"
    return validated, None


def _validate_batch_size(batch_size: int) -> None:
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError("batch_size must be a positive integer")


def _source_matches(
    embedding_json: str | None, model: str | None, dimension: int | None
) -> ColumnElement[bool]:
    """Build a NULL-safe optimistic concurrency predicate for the source fields."""
    return and_(
        DocumentChunk.embedding_json.is_not_distinct_from(embedding_json),
        DocumentChunk.embedding_model.is_not_distinct_from(model),
        DocumentChunk.embedding_dim.is_not_distinct_from(dimension),
    )


def backfill_embedding_vectors(
    database: DatabaseRuntime,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    expected_model: str = MODEL_ID,
    expected_dimension: int = EXPECTED_DIMENSION,
) -> BackfillSummary:
    """Populate only NULL PostgreSQL vector columns from validated JSON batches.

    Each bounded batch has its own transaction. A repeated run resumes naturally:
    successfully updated rows no longer satisfy ``embedding_vector IS NULL``.
    Concurrent writers are protected by the same NULL predicate on each UPDATE.
    """
    _validate_batch_size(batch_size)
    if not expected_model.strip():
        raise ValueError("expected_model must not be empty")
    if expected_dimension != EXPECTED_DIMENSION:
        raise ValueError(
            f"PostgreSQL embedding_vector requires {EXPECTED_DIMENSION} dimensions"
        )
    if database.dialect != "postgresql":
        raise ValueError("Embedding vector backfill requires PostgreSQL")

    scanned = 0
    updated = 0
    skip_reasons: Counter[str] = Counter()
    last_id = 0

    try:
        while True:
            with database.transaction() as session:
                rows = session.execute(
                    select(
                        DocumentChunk.id,
                        DocumentChunk.embedding_model,
                        DocumentChunk.embedding_dim,
                        DocumentChunk.embedding_json,
                    )
                    .where(
                        DocumentChunk.id > last_id,
                        DocumentChunk.embedding_vector.is_(None),
                    )
                    .order_by(DocumentChunk.id.asc())
                    .limit(batch_size)
                ).mappings().all()

                if not rows:
                    break

                scanned += len(rows)
                for row in rows:
                    chunk_id = row["id"]
                    last_id = chunk_id
                    vector, reason = _validate_embedding_json(
                        row["embedding_json"],
                        embedding_model=row["embedding_model"],
                        embedding_dim=row["embedding_dim"],
                        expected_model=expected_model,
                        expected_dimension=expected_dimension,
                    )
                    if reason is not None:
                        skip_reasons[reason] += 1
                        continue
                    assert vector is not None

                    source_matches = _source_matches(
                        row["embedding_json"],
                        row["embedding_model"],
                        row["embedding_dim"],
                    )
                    result = session.execute(
                        update(DocumentChunk)
                        .where(
                            DocumentChunk.id == chunk_id,
                            DocumentChunk.embedding_vector.is_(None),
                            source_matches,
                        )
                        .values(embedding_vector=vector)
                    )
                    if result.rowcount == 1:
                        updated += 1
                    elif result.rowcount == 0:
                        current = session.execute(
                            select(
                                DocumentChunk.embedding_vector,
                                DocumentChunk.embedding_json,
                                DocumentChunk.embedding_model,
                                DocumentChunk.embedding_dim,
                            ).where(DocumentChunk.id == chunk_id)
                        ).one_or_none()
                        if current is None:
                            skip_reasons["row_missing"] += 1
                        elif current.embedding_vector is not None:
                            skip_reasons["already_populated"] += 1
                        else:
                            skip_reasons["source_changed"] += 1
                    else:
                        raise RuntimeError(
                            "Unexpected row count while updating an embedding vector"
                        )
    except SQLAlchemyError:
        raise DatabaseUnavailableError(
            "PostgreSQL embedding vector backfill could not complete."
        ) from None

    reasons = dict(sorted(skip_reasons.items()))
    return BackfillSummary(
        scanned=scanned,
        updated=updated,
        skipped=sum(reasons.values()),
        skip_reasons=reasons,
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Copy validated multilingual E5 JSON embeddings into the PostgreSQL "
            "embedding_vector column."
        )
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help=f"rows per transaction (default: {DEFAULT_BATCH_SIZE})",
    )
    parser.add_argument("--expected-model", default=MODEL_ID)
    parser.add_argument("--expected-dimension", type=int, default=EXPECTED_DIMENSION)
    args = parser.parse_args(argv)
    try:
        _validate_batch_size(args.batch_size)
    except ValueError as exc:
        parser.error(str(exc))
    return args


def main(argv: list[str] | None = None) -> int:
    """Run only when explicitly invoked with a process-environment DB URL."""
    args = _parse_args(argv)
    database_url = os.environ.get(BACKFILL_DATABASE_URL_ENV)
    if not database_url:
        print(
            f"Set {BACKFILL_DATABASE_URL_ENV} to an explicit PostgreSQL URL.",
            file=sys.stderr,
        )
        return 2

    try:
        engine = create_db_engine(database_url)
    except Exception:
        print("Could not initialize the configured PostgreSQL connection.", file=sys.stderr)
        return 2
    if engine.dialect.name != "postgresql":
        engine.dispose()
        print("Embedding vector backfill requires PostgreSQL.", file=sys.stderr)
        return 2

    database = DatabaseRuntime(engine, create_session_factory(engine))
    try:
        summary = backfill_embedding_vectors(
            database,
            batch_size=args.batch_size,
            expected_model=args.expected_model,
            expected_dimension=args.expected_dimension,
        )
    except DatabaseUnavailableError as exc:
        print(exc.public_detail, file=sys.stderr)
        return 1
    except Exception:
        # Never include exception text that could contain bound embedding values.
        print("PostgreSQL embedding vector backfill failed.", file=sys.stderr)
        return 1
    finally:
        engine.dispose()

    print(json.dumps(asdict(summary), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
