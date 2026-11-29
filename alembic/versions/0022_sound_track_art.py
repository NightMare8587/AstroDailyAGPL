"""sound_tracks.art: which picture the app draws for a track (rain, ocean, forest, fire, nature)

Revision ID: 0022
Revises: 0021
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: Union[str, Sequence[str], None] = "0021"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sound_tracks", sa.Column("art", sa.String(8), nullable=False, server_default="nature"))
    # The first track loaded (before this column existed) is rain.
    op.execute("UPDATE sound_tracks SET art = 'rain' WHERE slug = 'rain-bangkok'")


def downgrade() -> None:
    op.drop_column("sound_tracks", "art")
