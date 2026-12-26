"""Add fasts preference column to notification_prefs.

Revision ID: 0030
Revises: 0029
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: Union[str, Sequence[str], None] = "0029"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("notification_prefs", sa.Column("fasts", sa.String(64), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("notification_prefs", "fasts")
