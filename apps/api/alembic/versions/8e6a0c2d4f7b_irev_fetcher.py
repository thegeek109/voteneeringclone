"""IReV fetcher: which IReV election each of our elections is, the fetcher's
health, and our wards matched to IReV's.

irev_sources  one per election: IReV's election id (set by an admin, never
              guessed), IReV's own name for it, and the last cycle's health
              (reachable, last success, wards checked, polling units
              published out of those with an agent result, last error, pause)
irev_wards    our ward -> IReV's LGA and ward ids, for one election

No data is changed.

Revision ID: 8e6a0c2d4f7b
Revises: 7c4e9a1d3b5f
Create Date: 2026-11-30 12:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "8e6a0c2d4f7b"
down_revision: Union[str, Sequence[str], None] = "7c4e9a1d3b5f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "irev_sources",
        sa.Column("election_id", sa.Uuid(), nullable=False),
        sa.Column("irev_election_id", sa.String(24), nullable=False),
        sa.Column("irev_election_name", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("set_by_id", sa.Uuid(), nullable=True),
        sa.Column("set_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_cycle_ms", sa.Integer(), nullable=True),
        sa.Column("reachable", sa.Boolean(), nullable=True),
        sa.Column("wards_checked", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("pus_with_result", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("pus_published", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("documents_fetched", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("requests_made", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paused_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pause_reason", sa.Text(), nullable=True),
        sa.CheckConstraint("irev_election_id ~ '^[0-9a-f]{24}$'", name="ck_irev_sources_election_id"),
        sa.ForeignKeyConstraint(["election_id"], ["elections.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["set_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("election_id"),
    )
    op.create_table(
        "irev_wards",
        sa.Column("election_id", sa.Uuid(), nullable=False),
        sa.Column("ward_id", sa.Uuid(), nullable=False),
        sa.Column("irev_lga_id", sa.String(24), nullable=True),
        sa.Column("irev_ward_id", sa.String(24), nullable=True),
        sa.Column("matched_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["election_id"], ["elections.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["ward_id"], ["wards.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("election_id", "ward_id"),
    )


def downgrade() -> None:
    op.drop_table("irev_wards")
    op.drop_table("irev_sources")
