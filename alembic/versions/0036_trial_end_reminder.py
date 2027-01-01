"""Claim one end-of-trial reminder per purchase and store its displayed price.

Revision ID: 0036
Revises: 0035
"""
import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    context = op.get_context()
    if not context.as_sql and context.dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column("subscriptions", sa.Column("trial_end_reminder_claimed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("subscriptions", sa.Column("renewal_price", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("subscriptions", "renewal_price")
    op.drop_column("subscriptions", "trial_end_reminder_claimed_at")
