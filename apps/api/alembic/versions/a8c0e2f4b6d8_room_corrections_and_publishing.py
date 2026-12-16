"""Room corrections and per-result publishing (spec 8.21, decided 14 Dec 2026).

result_versions.source
    "agent" (sent from the phone) or "room_correction" (figures saved by
    the situation room in the review queue: a new version by the staff user,
    with a reason). Frozen like the other columns that record a submission:
    the guard below adds it to the frozen list (the guard only gets
    stricter; nothing that was frozen becomes editable).
results.published_version_id / published_at / published_by_id
    The approved version shown on the public live site. A result is
    published only while this names its current version and that version
    is Checked: a new version (an edit or an agent's correction) leaves it
    pointing at the old one, so the result is unpublished at once. Reopen
    and reject clear it. Existing Checked results start unpublished. The
    version link is ON DELETE SET NULL so the election purge function
    (which deletes versions) works unchanged; published_at and published_by_id
    describe the last publish and mean nothing while the link is empty.

Revision ID: a8c0e2f4b6d8
Revises: b9d1f3a5c7e0
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a8c0e2f4b6d8"
down_revision: Union[str, Sequence[str], None] = "b9d1f3a5c7e0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# As in e5a7c9e1f3b4 (results), plus "source" in the new version.
OLD_FROZEN = (
    "result_id", "election_id", "version_number", "idempotency_key", "request_sha256",
    "submitted_by_id", "assignment_id", "on_ended_assignment", "figures", "sn",
    "sn_normalised", "figures_fingerprint", "photo_id", "captured_at",
    "client_submitted_at", "received_at", "change_reason",
)
NEW_FROZEN = OLD_FROZEN + ("source",)


def guard(columns) -> str:
    return f"""
CREATE OR REPLACE FUNCTION result_versions_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'result versions are never deleted';
    END IF;
    IF {" OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in columns)} THEN
        RAISE EXCEPTION 'a result version is never edited; send a correction (a new version)';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.add_column("result_versions", sa.Column(
        "source", sa.String(20), nullable=False, server_default=sa.text("'agent'")))
    op.create_check_constraint(
        "ck_result_versions_source", "result_versions", "source IN ('agent', 'room_correction')")
    op.execute(guard(NEW_FROZEN))

    op.add_column("results", sa.Column("published_version_id", sa.Uuid(), nullable=True))
    op.add_column("results", sa.Column("published_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("results", sa.Column("published_by_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_results_published_version", "results", "result_versions",
                          ["published_version_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_results_published_by", "results", "users",
                          ["published_by_id"], ["id"], ondelete="RESTRICT")
    # The live build and the Results screen read published units per election.
    op.create_index("ix_results_published", "results", ["election_id"],
                    postgresql_where=sa.text("published_version_id IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("ix_results_published", table_name="results")
    op.drop_constraint("fk_results_published_by", "results", type_="foreignkey")
    op.drop_constraint("fk_results_published_version", "results", type_="foreignkey")
    op.drop_column("results", "published_by_id")
    op.drop_column("results", "published_at")
    op.drop_column("results", "published_version_id")
    op.execute(guard(OLD_FROZEN))
    op.drop_constraint("ck_result_versions_source", "result_versions", type_="check")
    op.drop_column("result_versions", "source")
