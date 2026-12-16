"""background jobs, OCR readings, and the not_jpeg photo status

Revision ID: d4f6b8c0e2a3
Revises: c3e5a7b9d1f2
Create Date: 2026-11-14 10:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "d4f6b8c0e2a3"
down_revision: Union[str, Sequence[str], None] = "c3e5a7b9d1f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_PHOTO_STATUSES = ("awaiting_upload", "stored", "hash_mismatch")
NEW_PHOTO_STATUSES = (*OLD_PHOTO_STATUSES, "not_jpeg")


def _photo_status_check(values: tuple[str, ...]) -> None:
    op.drop_constraint("photo_status_enum", "evidence_photos", type_="check")
    quoted = ", ".join(f"'{v}'" for v in values)
    op.create_check_constraint("photo_status_enum", "evidence_photos", f"status IN ({quoted})")


def upgrade() -> None:
    # The column is VARCHAR(15) (the longest value, "awaiting_upload"), so the
    # new value fits; only the allowed list changes.
    _photo_status_check(NEW_PHOTO_STATUSES)

    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("kind", sa.String(50), nullable=False),
        sa.Column("dedupe_key", sa.String(200), nullable=False),
        sa.Column(
            "payload", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column(
            "status",
            sa.Enum(
                "queued", "running", "done", "failed",
                name="job_status_enum", native_enum=False, create_constraint=True,
            ),
            server_default="queued",
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("run_after", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("locked_by", sa.String(100), nullable=True),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("attempts >= 0", name="ck_jobs_attempts_not_negative"),
        sa.CheckConstraint("max_attempts >= 1", name="ck_jobs_max_attempts_positive"),
        sa.CheckConstraint(
            "(status = 'running') = (locked_by IS NOT NULL AND locked_until IS NOT NULL)",
            name="ck_jobs_running_is_locked",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedupe_key"),
    )
    op.create_index("ix_jobs_due", "jobs", ["status", "run_after"])

    op.create_table(
        "extracted_results",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("photo_id", sa.Uuid(), nullable=False),
        sa.Column("election_id", sa.Uuid(), nullable=False),
        sa.Column("polling_unit_id", sa.Uuid(), nullable=False),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("model_version", sa.String(100), nullable=False),
        sa.Column("raw", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("figures", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("table_total", sa.Integer(), nullable=True),
        sa.Column(
            "party_words", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("pu_code", sa.String(30), nullable=True),
        sa.Column("sn", sa.String(30), nullable=True),
        sa.Column("title", sa.String(200), nullable=True),
        sa.Column("unsure", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column(
            "alternatives", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column(
            "suggestions", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["photo_id"], ["evidence_photos.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["election_id"], ["elections.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["polling_unit_id"], ["polling_units.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("photo_id", "model", "model_version", name="uq_extracted_results_photo_model"),
    )
    op.create_index("ix_extracted_results_photo_id", "extracted_results", ["photo_id"])


def downgrade() -> None:
    op.drop_index("ix_extracted_results_photo_id", table_name="extracted_results")
    op.drop_table("extracted_results")
    op.drop_index("ix_jobs_due", table_name="jobs")
    op.drop_table("jobs")
    op.execute("UPDATE evidence_photos SET status = 'hash_mismatch' WHERE status = 'not_jpeg'")
    _photo_status_check(OLD_PHOTO_STATUSES)
