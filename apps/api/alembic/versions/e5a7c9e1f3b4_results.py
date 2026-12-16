"""results and append-only result versions

Revision ID: e5a7c9e1f3b4
Revises: d4f6b8c0e2a3
Create Date: 2026-11-14 14:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "e5a7c9e1f3b4"
down_revision: Union[str, Sequence[str], None] = "d4f6b8c0e2a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# What a version records about the submission itself. Never changed.
FROZEN_COLUMNS = (
    "result_id", "election_id", "version_number", "idempotency_key", "request_sha256",
    "submitted_by_id", "assignment_id", "on_ended_assignment", "figures", "sn",
    "sn_normalised", "figures_fingerprint", "photo_id", "captured_at",
    "client_submitted_at", "received_at", "change_reason",
)

GUARD = f"""
CREATE OR REPLACE FUNCTION result_versions_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'result versions are never deleted';
    END IF;
    IF {" OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in FROZEN_COLUMNS)} THEN
        RAISE EXCEPTION 'a result version is never edited; send a correction (a new version)';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.create_table(
        "results",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("election_id", sa.Uuid(), nullable=False),
        sa.Column("polling_unit_id", sa.Uuid(), nullable=False),
        sa.Column("current_version_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["election_id"], ["elections.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["polling_unit_id"], ["polling_units.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("election_id", "polling_unit_id", name="uq_results_election_pu"),
    )
    op.create_index("ix_results_polling_unit_id", "results", ["polling_unit_id"])

    op.create_table(
        "result_versions",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("result_id", sa.Uuid(), nullable=False),
        sa.Column("election_id", sa.Uuid(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column("request_sha256", sa.String(64), nullable=False),
        sa.Column("submitted_by_id", sa.Uuid(), nullable=False),
        sa.Column("assignment_id", sa.Uuid(), nullable=False),
        sa.Column("on_ended_assignment", sa.Boolean(), nullable=False),
        sa.Column("figures", postgresql.JSONB(), nullable=False),
        sa.Column("sn", sa.String(30), nullable=True),
        sa.Column("sn_normalised", sa.String(30), nullable=True),
        sa.Column("figures_fingerprint", sa.String(64), nullable=True),
        sa.Column("photo_id", sa.Uuid(), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("client_submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("change_reason", sa.Text(), nullable=True),
        sa.Column("findings", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("extracted_result_id", sa.Uuid(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "awaiting_check", "flagged", "checked", "rejected",
                name="result_status_enum", native_enum=False, create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("reviewed_by_id", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("version_number >= 1", name="ck_result_versions_number_positive"),
        sa.CheckConstraint(
            "(version_number = 1) = (change_reason IS NULL)",
            name="ck_result_versions_reason_on_corrections",
        ),
        sa.ForeignKeyConstraint(["result_id"], ["results.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["election_id"], ["elections.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["submitted_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["assignment_id"], ["agent_assignments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["photo_id"], ["evidence_photos.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["extracted_result_id"], ["extracted_results.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reviewed_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
        sa.UniqueConstraint("result_id", "version_number", name="uq_result_versions_number"),
    )
    op.create_index("ix_result_versions_sn", "result_versions", ["election_id", "sn_normalised"])
    op.create_index(
        "ix_result_versions_fingerprint", "result_versions", ["election_id", "figures_fingerprint"]
    )
    op.create_index("ix_result_versions_photo", "result_versions", ["photo_id"])
    op.create_index("ix_result_versions_submitted_by_id", "result_versions", ["submitted_by_id"])
    op.create_foreign_key(
        "fk_results_current_version", "results", "result_versions",
        ["current_version_id"], ["id"], ondelete="RESTRICT",
    )

    op.execute(GUARD)
    op.execute(
        "CREATE TRIGGER result_versions_append_only BEFORE UPDATE OR DELETE ON result_versions "
        "FOR EACH ROW EXECUTE FUNCTION result_versions_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS result_versions_append_only ON result_versions")
    op.execute("DROP FUNCTION IF EXISTS result_versions_guard()")
    op.drop_constraint("fk_results_current_version", "results", type_="foreignkey")
    op.drop_index("ix_result_versions_submitted_by_id", table_name="result_versions")
    op.drop_index("ix_result_versions_photo", table_name="result_versions")
    op.drop_index("ix_result_versions_fingerprint", table_name="result_versions")
    op.drop_index("ix_result_versions_sn", table_name="result_versions")
    op.drop_table("result_versions")
    op.drop_index("ix_results_polling_unit_id", table_name="results")
    op.drop_table("results")
