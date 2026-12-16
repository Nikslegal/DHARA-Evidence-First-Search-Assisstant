"""Explicit SQLite-to-PostgreSQL publishing for crawled evidence."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys

from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.script.revision import RevisionError
from alembic.util.exc import CommandError
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import URL
from sqlalchemy.orm import selectinload

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.database.runtime import DatabaseRuntime, DatabaseUnavailableError  # noqa: E402
from app.database.session import (  # noqa: E402
    create_db_engine,
    create_session_factory,
)
from app.models.chunks import DocumentChunk  # noqa: E402
from app.models.crawl import (  # noqa: E402
    CrawlUrlState,
    CrawledDocument,
    DocumentPage,
)
from app.retrieval.embeddings import EXPECTED_DIMENSION  # noqa: E402
from app.retrieval.vector_backfill import _validate_embedding_json  # noqa: E402


PUBLISH_DATABASE_URL_ENV = "DHARA_PUBLISH_DATABASE_URL"
PUBLISH_EXPECTED_DATABASE_ENV = "DHARA_PUBLISH_EXPECTED_DATABASE"
EXPECTED_ALEMBIC_REVISION = "0003_pgvector_embedding_vector"
_PUBLISH_ADVISORY_LOCK_KEY = 0x4448415241505542  # "DHARAPUB"
_REQUIRED_SOURCE_TABLES = frozenset({
    "crawl_urls",
    "crawled_documents",
    "document_pages",
    "document_chunks",
})
_REQUIRED_POSTGRES_TABLES = frozenset({
    "crawl_urls",
    "crawled_documents",
    "document_pages",
    "document_chunks",
})


@dataclass(slots=True)
class PublishSummary:
    """Aggregate publishing results; never includes source text or connection data."""

    url_states_scanned: int = 0
    url_states_inserted: int = 0
    url_states_updated: int = 0
    documents_scanned: int = 0
    documents_inserted: int = 0
    documents_updated: int = 0
    documents_unchanged: int = 0
    pages_inserted: int = 0
    pages_deleted: int = 0
    chunks_inserted: int = 0
    chunks_updated: int = 0
    chunks_unchanged: int = 0
    chunks_deleted: int = 0
    embeddings_skipped: int = 0
    embedding_skip_reasons: dict[str, int] = field(default_factory=dict)


def _resolve_source_path(path_value: str | Path) -> Path:
    path = Path(path_value)
    return path if path.is_absolute() else REPO_ROOT / path


def _utc_datetime(value: object) -> object:
    if not isinstance(value, datetime):
        return value
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _column_values(
    entity: CrawlUrlState | CrawledDocument | DocumentPage | DocumentChunk,
    *,
    excluded: set[str] | None = None,
) -> dict[str, object]:
    excluded_names = excluded or set()
    if isinstance(entity, DocumentChunk):
        excluded_names = set(excluded_names) | {"search_vector", "embedding_vector"}
    return {
        column.key: _utc_datetime(getattr(entity, column.key))
        for column in type(entity).__table__.columns
        if column.key not in excluded_names
    }


def _update_changed_fields(entity: object, values: dict[str, object]) -> bool:
    changed = False
    for name, value in values.items():
        if _utc_datetime(getattr(entity, name)) != value:
            setattr(entity, name, value)
            changed = True
    return changed


def _revision_has_required_ancestor(revision: str) -> bool:
    """Return whether a known migration descends from the publisher base schema."""
    try:
        script_directory = ScriptDirectory.from_config(
            Config(str(BACKEND_DIR / "alembic.ini"))
        )
        pending = [script_directory.get_revision(revision)]
    except (CommandError, RevisionError):
        return False

    visited: set[str] = set()
    while pending:
        script = pending.pop()
        if script.revision in visited:
            continue
        visited.add(script.revision)
        if script.revision == EXPECTED_ALEMBIC_REVISION:
            return True

        down_revisions = script.down_revision
        if down_revisions is None:
            continue
        if isinstance(down_revisions, str):
            down_revisions = (down_revisions,)
        for down_revision in down_revisions:
            try:
                pending.append(script_directory.get_revision(down_revision))
            except (CommandError, RevisionError):
                return False
    return False


def _read_embedding(
    chunk: DocumentChunk,
    *,
    expected_model: str,
    expected_dimension: int,
) -> tuple[list[float] | None, str | None]:
    if (
        chunk.embedding_model is None
        and chunk.embedding_dim is None
        and chunk.embedding_json is None
    ):
        return None, "missing_embedding"
    return _validate_embedding_json(
        chunk.embedding_json,
        embedding_model=chunk.embedding_model,
        embedding_dim=chunk.embedding_dim,
        expected_model=expected_model,
        expected_dimension=expected_dimension,
    )


def _sync_url_states(source_session, target_session, summary: PublishSummary) -> None:
    states = source_session.scalars(
        select(CrawlUrlState).order_by(CrawlUrlState.normalized_url)
    ).yield_per(500)
    for source_state in states:
        summary.url_states_scanned += 1
        values = _column_values(source_state)
        target_state = target_session.get(CrawlUrlState, source_state.normalized_url)
        if target_state is None:
            target_session.add(CrawlUrlState(**values))
            summary.url_states_inserted += 1
        elif _update_changed_fields(target_state, values):
            summary.url_states_updated += 1


def _validate_postgresql_target(connection, *, expected_database_name: str) -> None:
    """Fail closed unless this named database has the publisher base schema."""
    actual_database = connection.execute(text("SELECT current_database()")).scalar_one()
    if actual_database != expected_database_name:
        raise ValueError("PostgreSQL publishing target database identity mismatch.")
    inspector = inspect(connection)
    if not inspector.has_table("alembic_version"):
        raise ValueError("PostgreSQL publishing target has no Alembic revision table.")
    if any(not inspector.has_table(table) for table in _REQUIRED_POSTGRES_TABLES):
        raise ValueError("PostgreSQL publishing target is missing required base schema tables.")
    revisions = connection.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    if len(revisions) != 1 or not _revision_has_required_ancestor(revisions[0]):
        raise ValueError("PostgreSQL publishing target is not at a supported Alembic revision.")


def _sync_pages(
    source_document: CrawledDocument,
    target_document: CrawledDocument,
    summary: PublishSummary,
) -> None:
    source_pages = [
        (page.page_number, page.text)
        for page in sorted(source_document.pages, key=lambda item: item.page_number)
    ]
    target_pages = [
        (page.page_number, page.text)
        for page in sorted(target_document.pages, key=lambda item: item.page_number)
    ]
    if source_pages == target_pages:
        return

    summary.pages_deleted += len(target_document.pages)
    target_document.pages.clear()
    target_document.pages.extend(
        DocumentPage(page_number=page_number, text=text)
        for page_number, text in source_pages
    )
    summary.pages_inserted += len(source_pages)


def _sync_chunks(
    source_document: CrawledDocument,
    target_document: CrawledDocument,
    target_session,
    summary: PublishSummary,
    *,
    expected_model: str,
    expected_dimension: int,
) -> None:
    source_chunks = sorted(source_document.chunks, key=lambda item: item.chunk_index)
    if any(
        chunk.content_sha256 != source_document.content_sha256
        for chunk in source_chunks
    ):
        raise ValueError(
            "SQLite source contains stale chunks; run the indexer before publishing."
        )

    target_chunks = {
        chunk.chunk_index: chunk
        for chunk in target_session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == target_document.id)
            .order_by(DocumentChunk.chunk_index)
        )
    }
    source_indexes: set[int] = set()

    for source_chunk in source_chunks:
        source_indexes.add(source_chunk.chunk_index)
        embedding_vector, skip_reason = _read_embedding(
            source_chunk,
            expected_model=expected_model,
            expected_dimension=expected_dimension,
        )
        if skip_reason is not None:
            summary.embeddings_skipped += 1
            summary.embedding_skip_reasons[skip_reason] = (
                summary.embedding_skip_reasons.get(skip_reason, 0) + 1
            )

        values = _column_values(source_chunk, excluded={"id"})
        values["document_id"] = target_document.id
        values["embedding_vector"] = (
            embedding_vector if target_session.bind.dialect.name == "postgresql" else None
        )
        target_chunk = target_chunks.get(source_chunk.chunk_index)
        if target_chunk is None:
            target_session.add(DocumentChunk(**values))
            summary.chunks_inserted += 1
        elif _update_changed_fields(target_chunk, values):
            summary.chunks_updated += 1
        else:
            summary.chunks_unchanged += 1

    for chunk_index, target_chunk in target_chunks.items():
        if chunk_index not in source_indexes:
            target_session.delete(target_chunk)
            summary.chunks_deleted += 1


def _sync_documents(
    source_session,
    target_session,
    summary: PublishSummary,
    *,
    expected_model: str,
    expected_dimension: int,
) -> None:
    documents = source_session.scalars(
        select(CrawledDocument)
        .options(
            selectinload(CrawledDocument.pages),
            selectinload(CrawledDocument.chunks),
        )
        .order_by(CrawledDocument.normalized_url)
    ).yield_per(100)

    for source_document in documents:
        summary.documents_scanned += 1
        values = _column_values(source_document, excluded={"id"})
        target_document = target_session.scalar(
            select(CrawledDocument)
            .options(selectinload(CrawledDocument.pages))
            .where(CrawledDocument.normalized_url == source_document.normalized_url)
        )
        if target_document is None:
            target_document = CrawledDocument(**values)
            target_session.add(target_document)
            target_session.flush()
            summary.documents_inserted += 1
        elif _update_changed_fields(target_document, values):
            summary.documents_updated += 1
        else:
            summary.documents_unchanged += 1

        _sync_pages(source_document, target_document, summary)
        _sync_chunks(
            source_document,
            target_document,
            target_session,
            summary,
            expected_model=expected_model,
            expected_dimension=expected_dimension,
        )


def _publish_sqlite_to_database(
    source_db_path: Path | str,
    database: DatabaseRuntime,
    *,
    expected_model: str,
    expected_dimension: int,
    expected_database_name: str | None = None,
) -> PublishSummary:
    if not expected_model.strip():
        raise ValueError("The configured embedding model ID must not be empty.")
    if expected_dimension != EXPECTED_DIMENSION:
        raise ValueError(
            f"PostgreSQL publishing requires {EXPECTED_DIMENSION}-dimensional embeddings."
        )

    resolved_source = Path(source_db_path)
    if not resolved_source.is_file():
        raise ValueError("The SQLite source database file does not exist.")

    source_url = URL.create(
        "sqlite+pysqlite",
        database=f"file:{resolved_source.as_posix()}",
        query={"mode": "ro", "uri": "true"},
    )
    source_engine = create_engine(
        source_url,
        connect_args={"check_same_thread": False},
        future=True,
    )
    try:
        missing_tables = _REQUIRED_SOURCE_TABLES - set(inspect(source_engine).get_table_names())
        if missing_tables:
            raise ValueError("The SQLite source database is missing required DHARA tables.")

        summary = PublishSummary()
        source_factory = create_session_factory(source_engine)
        try:
            with source_factory() as source_session:
                with source_session.begin():
                    with database.transaction() as target_session:
                        if database.dialect == "postgresql":
                            if not expected_database_name:
                                raise ValueError(
                                    "An explicit expected PostgreSQL database name is required."
                                )
                            connection = target_session.connection()
                            connection.execute(
                                text("SELECT pg_advisory_xact_lock(:lock_key)"),
                                {"lock_key": _PUBLISH_ADVISORY_LOCK_KEY},
                            )
                            _validate_postgresql_target(
                                connection, expected_database_name=expected_database_name
                            )
                        _sync_url_states(source_session, target_session, summary)
                        _sync_documents(
                            source_session,
                            target_session,
                            summary,
                            expected_model=expected_model,
                            expected_dimension=expected_dimension,
                        )
        except SQLAlchemyError:
            raise DatabaseUnavailableError(
                "SQLite-to-PostgreSQL publishing could not complete."
            ) from None
        return summary
    finally:
        source_engine.dispose()


def publish_sqlite_to_postgresql(
    source_db_path: Path | str,
    database: DatabaseRuntime,
    *,
    expected_database_name: str | None = None,
) -> PublishSummary:
    """Publish a SQLite corpus into an explicitly configured PostgreSQL runtime."""
    if database.dialect != "postgresql":
        raise ValueError("SQLite-to-PostgreSQL publishing requires PostgreSQL.")
    if not expected_database_name:
        raise ValueError("An explicit expected PostgreSQL database name is required.")

    settings = get_settings()
    return _publish_sqlite_to_database(
        source_db_path,
        database,
        expected_model=settings.planned_embedding_model,
        expected_dimension=settings.planned_embedding_dim,
        expected_database_name=expected_database_name,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        description="Publish SQLite crawl and index data into PostgreSQL."
    )
    parser.add_argument(
        "--sqlite-db-path",
        type=Path,
        default=_resolve_source_path(settings.crawler_sqlite_path),
        help="SQLite crawl/index database to publish.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    database_url = os.environ.get(PUBLISH_DATABASE_URL_ENV)
    if not database_url:
        print(
            f"Set {PUBLISH_DATABASE_URL_ENV} to an explicit PostgreSQL URL.",
            file=sys.stderr,
        )
        return 2
    expected_database_name = os.environ.get(PUBLISH_EXPECTED_DATABASE_ENV)
    if not expected_database_name:
        print(
            f"Set {PUBLISH_EXPECTED_DATABASE_ENV} to the exact intended database name.",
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
        print("SQLite-to-PostgreSQL publishing requires PostgreSQL.", file=sys.stderr)
        return 2

    database = DatabaseRuntime(engine, create_session_factory(engine))
    try:
        summary = publish_sqlite_to_postgresql(
            args.sqlite_db_path,
            database,
            expected_database_name=expected_database_name,
        )
    except DatabaseUnavailableError as exc:
        print(exc.public_detail, file=sys.stderr)
        return 1
    except Exception:
        print("SQLite-to-PostgreSQL publishing failed.", file=sys.stderr)
        return 1
    finally:
        engine.dispose()

    print(json.dumps(asdict(summary), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
