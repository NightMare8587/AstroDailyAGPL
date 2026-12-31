"""My Family: how a saved person is related to the user.

Only adds one nullable column, so the code from before it keeps working.

Revision ID: 0035
Revises: 0034
"""
import time
from collections.abc import Callable
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.exc import OperationalError

revision: str = "0035"
down_revision: Union[str, Sequence[str], None] = "0034"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


LOCK_TIMEOUT, TRIES = "2s", 15
LOCK_NOT_AVAILABLE = "55P03"  # Postgres' error code


def _without_blocking(change: Callable[[], None]) -> None:
    """Adding a column takes a moment, but it first waits for whoever is using the table, and everybody else then waits
    behind it. So it gives up after 2 seconds, lets the others through, and tries again. If it never gets a turn it fails
    and nothing has changed; running it again is safe."""
    if op.get_context().as_sql or op.get_bind().dialect.name != "postgresql":
        change()
        return
    for left in reversed(range(TRIES)):
        try:
            with op.get_bind().begin_nested():
                op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
                change()
            return
        except OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) != LOCK_NOT_AVAILABLE or not left:
                raise
            time.sleep(1)


def upgrade() -> None:
    _without_blocking(_add)


def downgrade() -> None:
    _without_blocking(_drop)


def _add() -> None:
    op.add_column("birth_profiles", sa.Column("relation", sa.String(16), nullable=True))


def _drop() -> None:
    op.drop_column("birth_profiles", "relation")
