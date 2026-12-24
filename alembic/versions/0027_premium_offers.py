"""Premium offer preferences and paywall activity.

Revision ID: 0027
Revises: 0026
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: Union[str, Sequence[str], None] = "0026"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("notification_prefs", sa.Column("offers_enabled", sa.Boolean(), nullable=False,
                                                  server_default=sa.true()))
    op.add_column("users", sa.Column("paywall_seen_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("offers_paused_until", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "offers_paused_until")
    op.drop_column("users", "paywall_seen_at")
    op.drop_column("notification_prefs", "offers_enabled")
