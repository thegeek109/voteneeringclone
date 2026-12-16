"""The public live results site (spec 8.20).

elections.live_published_at / live_published_by_id
               set while an election is published on the live site (super
               admins, audited); NULL: not published. A TEST election can
               never be published (check constraint).
live_pages     the snapshot the public pages read: one row per page (an
               area, a ward or a polling unit of a published election, and
               the site's index), plain JSON bytes, rebuilt about every
               minute by the live.build job; only pages that changed are
               written. Removed with the election (ON DELETE CASCADE).
live_snapshots one row per published election: when its pages were last
               built, how long it took, how many units and pages.

Additive: the code deployed before this never reads these.

Revision ID: b9d1f3a5c7e0
Revises: 745107aeec38
Create Date: 2026-12-13 16:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b9d1f3a5c7e0"
down_revision: Union[str, Sequence[str], None] = "745107aeec38"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("elections", sa.Column("live_published_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("elections", sa.Column("live_published_by_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_elections_live_published_by_id_users", "elections", "users",
                          ["live_published_by_id"], ["id"], ondelete="RESTRICT")
    op.create_check_constraint("ck_elections_live_not_test", "elections",
                               "NOT (is_test AND live_published_at IS NOT NULL)")

    op.create_table(
        "live_pages",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("election_id", sa.Uuid(), nullable=True),
        sa.Column("body", sa.LargeBinary(), nullable=False),
        sa.Column("etag", sa.String(32), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["election_id"], ["elections.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_index("ix_live_pages_election", "live_pages", ["election_id"])

    op.create_table(
        "live_snapshots",
        sa.Column("election_id", sa.Uuid(), nullable=False),
        sa.Column("built_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("build_ms", sa.Integer(), nullable=False),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.Column("pages", sa.Integer(), nullable=False),
        sa.Column("pages_written", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["election_id"], ["elections.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("election_id"),
    )


def downgrade() -> None:
    op.drop_table("live_snapshots")
    op.drop_index("ix_live_pages_election", table_name="live_pages")
    op.drop_table("live_pages")
    op.drop_constraint("ck_elections_live_not_test", "elections", type_="check")
    op.drop_constraint("fk_elections_live_published_by_id_users", "elections", type_="foreignkey")
    op.drop_column("elections", "live_published_by_id")
    op.drop_column("elections", "live_published_at")
