"""a switch for the weekday worship reminder (off by default)

Revision ID: 0025
Revises: 0024
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: Union[str, Sequence[str], None] = "0024"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("notification_prefs", sa.Column("worship_enabled", sa.Boolean(), nullable=False,
                                                   server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("notification_prefs", "worship_enabled")
