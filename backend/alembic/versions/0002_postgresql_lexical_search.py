"""Add PostgreSQL full-text search for document chunks.

Revision ID: 0002_postgresql_lexical_search
Revises: 0001_initial_pg
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0002_postgresql_lexical_search"
down_revision: Union[str, None] = "0001_initial_pg"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add and backfill a simple-config tsvector without changing chunk data."""
    op.add_column(
        "document_chunks",
        sa.Column("search_vector", postgresql.TSVECTOR(), nullable=True),
    )
    op.execute(
        """
        CREATE FUNCTION dhara_document_chunks_search_vector_sync()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            NEW.search_vector := to_tsvector('simple', coalesce(NEW.text, ''));
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_document_chunks_search_vector_sync
        BEFORE INSERT OR UPDATE OF text ON document_chunks
        FOR EACH ROW
        EXECUTE FUNCTION dhara_document_chunks_search_vector_sync()
        """
    )
    # Existing rows receive a vector before the column becomes mandatory.
    op.execute(
        """
        UPDATE document_chunks
        SET search_vector = to_tsvector('simple', coalesce(text, ''))
        WHERE search_vector IS NULL
        """
    )
    op.alter_column("document_chunks", "search_vector", nullable=False)
    op.create_index(
        "ix_document_chunks_search_vector",
        "document_chunks",
        ["search_vector"],
        postgresql_using="gin",
    )


def downgrade() -> None:
    """Remove only the lexical search objects introduced by this revision."""
    op.drop_index("ix_document_chunks_search_vector", table_name="document_chunks")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_document_chunks_search_vector_sync "
        "ON document_chunks"
    )
    op.execute("DROP FUNCTION IF EXISTS dhara_document_chunks_search_vector_sync()")
    op.drop_column("document_chunks", "search_vector")
