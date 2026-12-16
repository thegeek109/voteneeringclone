"""Archived elections.

elections.archived_at       when an admin archived the election (None: in use)
elections.archived_by_id    who did

An archived election is hidden from the room's election pickers and gives
agents no forms; its results, photos, versions and audit stay as they are.

Revision ID: 4a7c9e1b3d5f
Revises: 3e5a7c9b1d2f
Create Date: 2026-11-27 09:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "4a7c9e1b3d5f"
down_revision: Union[str, Sequence[str], None] = "3e5a7c9b1d2f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("elections", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("elections", sa.Column("archived_by_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_elections_archived_by_id_users", "elections", "users", ["archived_by_id"], ["id"],
                          ondelete="RESTRICT")
    # The current election is the room's default: it cannot be archived.
    op.create_check_constraint("ck_elections_current_not_archived", "elections",
                               "NOT (is_current AND archived_at IS NOT NULL)")


def downgrade() -> None:
    op.drop_constraint("ck_elections_current_not_archived", "elections", type_="check")
    op.drop_constraint("fk_elections_archived_by_id_users", "elections", type_="foreignkey")
    op.drop_column("elections", "archived_by_id")
    op.drop_column("elections", "archived_at")
