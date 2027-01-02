"""The daily notification plan: what a phone can do, when the app was opened, the person's choice, and what was tapped.

Only adds things.

Revision ID: 0037
Revises: 0036
"""
import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    context = op.get_context()
    if not context.as_sql and context.dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column("device_tokens", sa.Column("plan", sa.SmallInteger(), nullable=False, server_default="0"))
    op.add_column("users", sa.Column("app_opened_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("app_opened_before", sa.DateTime(timezone=True), nullable=True))
    op.add_column("notification_prefs", sa.Column("push_level", sa.String(8), nullable=True))
    op.add_column("notification_log", sa.Column("tapped_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("notification_log", sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "feature_opens",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("feature", sa.String(16), primary_key=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("feature_opens")
    op.drop_column("notification_log", "opened_at")
    op.drop_column("notification_log", "tapped_at")
    op.drop_column("notification_prefs", "push_level")
    op.drop_column("users", "app_opened_before")
    op.drop_column("users", "app_opened_at")
    op.drop_column("device_tokens", "plan")
