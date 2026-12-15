"""Add nullable pgvector storage for 384-dimensional embeddings.

Revision ID: 0003_pgvector_embedding_vector
Revises: 0002_postgresql_lexical_search
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector


revision: str = "0003_pgvector_embedding_vector"
down_revision: Union[str, None] = "0002_postgresql_lexical_search"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add an empty nullable vector column; preserve existing embedding data."""
    op.add_column(
        "document_chunks",
        sa.Column("embedding_vector", Vector(384), nullable=True),
    )


def downgrade() -> None:
    """Remove only the vector column introduced by this revision."""
    op.drop_column("document_chunks", "embedding_vector")
