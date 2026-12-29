"""Hard paywall for new accounts: when the account entered it, and its one free decision answer.

Revision ID: 0031
Revises: 0030
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: Union[str, Sequence[str], None] = "0030"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("paywall_gated_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "decision_answers",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("choice", sa.String(12), nullable=False),
        sa.Column("task", sa.String(16), nullable=True),
        sa.Column("event_date", sa.Date(), nullable=True),
        sa.Column("texts", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", name="uq_decision_answer_user"),
    )


def downgrade() -> None:
    op.drop_table("decision_answers")
    op.drop_column("users", "paywall_gated_at")
