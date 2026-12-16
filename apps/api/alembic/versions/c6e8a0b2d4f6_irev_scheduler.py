"""IReV fetching independent of agents: the admin's pause switch, and what INEC
has posted for each unit.

irev_sources gains the admin's pause (separate from IReV's own block-pause):
  paused_by_admin, admin_paused_at, admin_paused_by_id, admin_pause_note
irev_postings   one row per election and polling unit INEC has posted a form
                for, whether or not we fetched its image (only watch states and
                units with an agent result are fetched): its address, INEC's
                upload time, the address whose image we hold, when we first
                and last saw it

No data is changed.

Revision ID: c6e8a0b2d4f6
Revises: b4d6f8a0c2e4
Create Date: 2026-12-02 10:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c6e8a0b2d4f6"
down_revision: Union[str, Sequence[str], None] = "b4d6f8a0c2e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("irev_sources", sa.Column("paused_by_admin", sa.Boolean(), server_default=sa.text("false"),
                                            nullable=False))
    op.add_column("irev_sources", sa.Column("admin_paused_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("irev_sources", sa.Column("admin_paused_by_id", sa.Uuid(), nullable=True))
    op.add_column("irev_sources", sa.Column("admin_pause_note", sa.Text(), nullable=True))
    op.create_foreign_key("fk_irev_sources_admin_paused_by", "irev_sources", "users", ["admin_paused_by_id"], ["id"],
                          ondelete="RESTRICT")
    op.create_table(
        "irev_postings",
        sa.Column("election_id", sa.Uuid(), sa.ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("polling_unit_id", sa.Uuid(), sa.ForeignKey("polling_units.id", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("inec_uploaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fetched_url", sa.Text(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("election_id", "polling_unit_id"),
    )


def downgrade() -> None:
    op.drop_table("irev_postings")
    op.drop_constraint("fk_irev_sources_admin_paused_by", "irev_sources", type_="foreignkey")
    op.drop_column("irev_sources", "admin_pause_note")
    op.drop_column("irev_sources", "admin_paused_by_id")
    op.drop_column("irev_sources", "admin_paused_at")
    op.drop_column("irev_sources", "paused_by_admin")
