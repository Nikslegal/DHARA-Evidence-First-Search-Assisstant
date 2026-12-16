"""Persist idempotent response snapshots and processing leases.

Revision ID: 0005_idempotent_chat_responses
Revises: 0004_conversations
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0005_idempotent_chat_responses"
down_revision: Union[str, None] = "0004_conversations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversation_messages",
        sa.Column("response_snapshot", sa.JSON(), nullable=True),
    )
    op.add_column(
        "conversation_messages",
        sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("conversation_messages", "processing_started_at")
    op.drop_column("conversation_messages", "response_snapshot")
