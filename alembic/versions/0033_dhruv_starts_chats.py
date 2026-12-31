"""Dhruv starts conversations: follow-ups, reply chips, what was seen and answered, and how often he may write.

Only adds: every new column is nullable or has a server default, so the code from before it keeps working.

Revision ID: 0033
Revises: 0032
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0033"
down_revision: Union[str, Sequence[str], None] = "0032"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "dhruv_followups",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("chat_conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("label", sa.String(60), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "kind", "event_date", name="uq_dhruv_followup_event"),
    )
    op.create_index("ix_dhruv_followups_conversation_id", "dhruv_followups", ["conversation_id"])
    op.add_column("users", sa.Column("dhruv_seen_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("notification_prefs", sa.Column("dhruv_frequency", sa.String(10), nullable=False,
                                                  server_default="daily"))
    op.add_column("chat_messages", sa.Column("chips", sa.JSON(), nullable=True))
    op.add_column("notification_log", sa.Column("template", sa.String(24), nullable=True))
    op.add_column("notification_log", sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("notification_log", sa.Column("replied_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("notification_log", sa.Column("free_reply_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("notification_log", sa.Column("chip_reply", sa.Boolean(), nullable=False,
                                                server_default=sa.false()))


def downgrade() -> None:
    for column in ("chip_reply", "free_reply_at", "replied_at", "seen_at", "template"):
        op.drop_column("notification_log", column)
    op.drop_column("chat_messages", "chips")
    op.drop_column("notification_prefs", "dhruv_frequency")
    op.drop_column("users", "dhruv_seen_at")
    op.drop_table("dhruv_followups")
