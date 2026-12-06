"""chats opened from a screen ("Ask about this"): topic fields and a separate daily allowance

Revision ID: 0026
Revises: 0025
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0026"
down_revision: Union[str, Sequence[str], None] = "0025"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("chat_conversations", sa.Column("topic", sa.String(24), nullable=True))
    op.add_column("chat_conversations", sa.Column("topic_label", sa.String(80), nullable=True))
    op.add_column("chat_conversations", sa.Column("topic_note", sa.String(600), nullable=True))
    op.add_column("chat_usage", sa.Column("topic", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("chat_usage", "topic")
    op.drop_column("chat_conversations", "topic_note")
    op.drop_column("chat_conversations", "topic_label")
    op.drop_column("chat_conversations", "topic")
