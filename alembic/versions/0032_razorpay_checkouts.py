"""Razorpay checkouts that were opened and not yet known to be paid, so a second tap on buy cannot make a second mandate.

Revision ID: 0032
Revises: 0031
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0032"
down_revision: Union[str, Sequence[str], None] = "0031"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "razorpay_checkouts",
        sa.Column("subscription_id", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("test", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_razorpay_checkouts_user_id", "razorpay_checkouts", ["user_id"])


def downgrade() -> None:
    op.drop_table("razorpay_checkouts")
