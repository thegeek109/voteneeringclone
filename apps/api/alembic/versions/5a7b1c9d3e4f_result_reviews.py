"""Review actions on results (append-only) and the review-queue indexes.

Revision ID: 5a7b1c9d3e4f
Revises: 49f6a0c3d8b2
Create Date: 2026-11-16 10:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "5a7b1c9d3e4f"
down_revision: Union[str, Sequence[str], None] = "49f6a0c3d8b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

RED_FLAG_PREDICATE = """findings @> '[{"kind": "red_flag"}]'::jsonb"""

GUARD = """
CREATE OR REPLACE FUNCTION result_reviews_guard() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'review actions are never edited or deleted';
END
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.create_table(
        "result_reviews",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("result_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column(
            "action",
            sa.Enum(
                "checked", "rejected", "reopen", "finding_fine", "finding_escalate",
                name="result_review_action_enum", native_enum=False, create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("finding_code", sa.String(64), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("status_before", sa.String(20), nullable=False),
        sa.Column("status_after", sa.String(20), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "(action IN ('finding_fine', 'finding_escalate')) = (finding_code IS NOT NULL)",
            name="ck_result_reviews_finding_code",
        ),
        sa.CheckConstraint(
            "action NOT IN ('rejected', 'reopen', 'finding_escalate') OR note IS NOT NULL",
            name="ck_result_reviews_reason",
        ),
        sa.ForeignKeyConstraint(["result_id"], ["results.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["version_id"], ["result_versions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_result_reviews_result", "result_reviews", ["result_id", "created_at"])
    op.create_index("ix_result_reviews_version", "result_reviews", ["version_id"])
    op.execute(GUARD)
    op.execute(
        "CREATE TRIGGER result_reviews_append_only BEFORE UPDATE OR DELETE ON result_reviews "
        "FOR EACH ROW EXECUTE FUNCTION result_reviews_guard()"
    )
    op.create_index(
        "ix_result_versions_queue", "result_versions", ["election_id", "status", "received_at"]
    )
    op.create_index(
        "ix_result_versions_red_flags", "result_versions", ["election_id", "received_at"],
        postgresql_where=sa.text(RED_FLAG_PREDICATE),
    )


def downgrade() -> None:
    op.drop_index("ix_result_versions_red_flags", table_name="result_versions")
    op.drop_index("ix_result_versions_queue", table_name="result_versions")
    op.execute("DROP TRIGGER IF EXISTS result_reviews_append_only ON result_reviews")
    op.execute("DROP FUNCTION IF EXISTS result_reviews_guard()")
    op.drop_index("ix_result_reviews_version", table_name="result_reviews")
    op.drop_index("ix_result_reviews_result", table_name="result_reviews")
    op.drop_table("result_reviews")
