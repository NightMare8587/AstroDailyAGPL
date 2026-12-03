"""a switch for the extra messages (birthday, Moon days, week preview, evening and bedtime tips)

Revision ID: 0023
Revises: 0022
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: Union[str, Sequence[str], None] = "0022"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("notification_prefs", sa.Column("extras_enabled", sa.Boolean(), nullable=False,
                                                   server_default=sa.true()))


def downgrade() -> None:
    op.drop_column("notification_prefs", "extras_enabled")
