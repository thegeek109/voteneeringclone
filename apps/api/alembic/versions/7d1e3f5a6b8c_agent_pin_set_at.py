"""Agent PINs are issued by admins: record when the current PIN was issued.

The one_time_codes table (SMS codes for agents, no longer used) is left in
place: nothing is dropped.

Revision ID: 7d1e3f5a6b8c
Revises: 6b8c2d0e4f5a
Create Date: 2026-11-18 21:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "7d1e3f5a6b8c"
down_revision: Union[str, Sequence[str], None] = "6b8c2d0e4f5a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("pin_set_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "pin_set_at")
