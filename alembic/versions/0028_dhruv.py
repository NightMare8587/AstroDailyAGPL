"""Dhruv device capability, the per-user conversation, and reminder deduplication.

Revision ID: 0028
Revises: 0027
"""
import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"


def upgrade() -> None:
    op.add_column("device_tokens", sa.Column("dhruv", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("chat_conversations", sa.Column("kind", sa.String(12), nullable=False, server_default="guide"))
    dhruv = sa.text("kind = 'dhruv'")
    op.create_index("uq_chat_dhruv_user", "chat_conversations", ["user_id"], unique=True,
                    sqlite_where=dhruv, postgresql_where=dhruv)
    with op.batch_alter_table("chat_messages") as batch:
        batch.add_column(sa.Column("notification_log_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_chat_message_notification_log", "notification_log",
                                 ["notification_log_id"], ["id"], ondelete="SET NULL")
        batch.create_index("uq_chat_message_notification_log", ["notification_log_id"], unique=True)


def downgrade() -> None:
    with op.batch_alter_table("chat_messages") as batch:
        batch.drop_index("uq_chat_message_notification_log")
        batch.drop_constraint("fk_chat_message_notification_log", type_="foreignkey")
        batch.drop_column("notification_log_id")
    op.drop_index("uq_chat_dhruv_user", table_name="chat_conversations")
    op.drop_column("chat_conversations", "kind")
    op.drop_column("device_tokens", "dhruv")
