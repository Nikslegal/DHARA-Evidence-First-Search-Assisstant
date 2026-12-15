"""Focused SQLite compatibility and offline migration tests for pgvector schema."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
from pathlib import Path
import sys

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
from sqlalchemy import inspect, select
from pgvector.sqlalchemy import Vector

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database.session import create_session_factory, create_sqlite_engine, init_db  # noqa: E402
from app.models.chunks import DocumentChunk  # noqa: E402
from app.models.crawl import CrawlUrlState, CrawledDocument  # noqa: E402


_MIGRATION_PATH = (
    BACKEND_DIR
    / "alembic"
    / "versions"
    / "0003_pgvector_embedding_vector.py"
)


def _load_migration():
    spec = spec_from_file_location("pgvector_embedding_vector_migration", _MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _render_operation(operation) -> str:
    output = StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": output},
    )
    with Operations.context(context):
        operation()
    return output.getvalue()


def test_sqlite_metadata_and_document_chunk_remain_usable(tmp_path: Path) -> None:
    engine = create_sqlite_engine(tmp_path / "pgvector-model.sqlite3")
    try:
        init_db(engine)
        columns = {
            column["name"]: column
            for column in inspect(engine).get_columns("document_chunks")
        }
        assert columns["embedding_vector"]["nullable"] is True
        assert "TEXT" in str(columns["embedding_vector"]["type"]).upper()

        source_url = "https://fixture.invalid/pgvector-schema"
        content_hash = sha256(b"synthetic schema fixture").hexdigest()
        embedding_json = "[1.0,0.0,0.0]"
        fetched_at = datetime(2026, 1, 2, tzinfo=timezone.utc)
        session_factory = create_session_factory(engine)
        with session_factory.begin() as session:
            session.add(
                CrawlUrlState(
                    normalized_url=source_url,
                    original_url=source_url,
                    category="fixture",
                    sitemap_source="synthetic-test-fixture",
                    status="success",
                )
            )
            document = CrawledDocument(
                normalized_url=source_url,
                source_url=source_url,
                final_url=source_url,
                category="fixture",
                content_type="text/plain",
                headings_json="[]",
                extracted_text="Synthetic schema fixture; not bank content.",
                extractor_used="test-fixture",
                word_count=5,
                content_sha256=content_hash,
                fetched_at=fetched_at,
            )
            session.add(document)
            session.flush()
            chunk = DocumentChunk(
                document_id=document.id,
                chunk_index=0,
                chunk_hash=content_hash,
                text="Synthetic schema fixture.",
                token_count=3,
                char_count=26,
                source_url=source_url,
                category="fixture",
                content_sha256=content_hash,
                fetched_at=fetched_at,
                embedding_model="fixture/model",
                embedding_dim=3,
                embedding_json=embedding_json,
            )
            session.add(chunk)
            session.flush()
            chunk_id = chunk.id

        with session_factory() as session:
            stored = session.scalar(
                select(DocumentChunk).where(DocumentChunk.id == chunk_id)
            )
            assert stored is not None
            assert stored.embedding_vector is None
            assert stored.embedding_model == "fixture/model"
            assert stored.embedding_dim == 3
            assert stored.embedding_json == embedding_json
    finally:
        engine.dispose()


def test_pgvector_migration_is_only_nullable_vector_column_add_and_drop() -> None:
    migration = _load_migration()

    assert migration.revision == "0003_pgvector_embedding_vector"
    assert migration.down_revision == "0002_postgresql_lexical_search"
    upgrade_sql = _render_operation(migration.upgrade)
    downgrade_sql = _render_operation(migration.downgrade)

    assert "ADD COLUMN embedding_vector VECTOR(384)" in upgrade_sql
    assert "embedding_vector VECTOR(384) NOT NULL" not in upgrade_sql
    assert upgrade_sql.count("ALTER TABLE") == 1
    assert "embedding_model" not in upgrade_sql
    assert "embedding_dim" not in upgrade_sql
    assert "embedding_json" not in upgrade_sql
    assert "DROP COLUMN embedding_vector" in downgrade_sql
    assert downgrade_sql.count("ALTER TABLE") == 1
    assert "embedding_model" not in downgrade_sql
    assert "embedding_dim" not in downgrade_sql
    assert "embedding_json" not in downgrade_sql

    vector_column = DocumentChunk.__table__.c.embedding_vector
    assert isinstance(vector_column.type, Vector)
    assert vector_column.type.dim == 384
    assert vector_column.nullable is True
