"""sound_tracks: the Sounds library, with the licence and credit of every recording

Revision ID: 0021
Revises: 0020
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: Union[str, Sequence[str], None] = "0020"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "sound_tracks",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("slug", sa.String(64), nullable=False, unique=True),
        sa.Column("scene", sa.String(8), nullable=False),
        sa.Column("title_en", sa.String(80), nullable=False),
        sa.Column("title_hi", sa.String(80), nullable=False),
        sa.Column("url", sa.String(512), nullable=False),
        sa.Column("premium", sa.Boolean(), nullable=False),
        sa.Column("licence", sa.String(32), nullable=False),
        sa.Column("source_url", sa.String(512), nullable=False),
        sa.Column("credit", sa.String(255), nullable=True),
        sa.Column("sort", sa.SmallInteger(), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("sound_tracks")
