"""Three agent types: ward and local government coalition agents and their
collation results (EC8B / EC8C totals).

Additive only, so the code deployed before it keeps working if this runs
first (a failed start of the new code leaves the old code on a database it
can use):

users.agent_type          polling_unit (default, every existing row), ward or
                          lga; server default, so inserts that never name it
                          (the older code) get polling_unit
coalition_assignments     a coalition agent's ward or LGA for an election day
collation_photos          the collation sheet's photo (fixed columns guarded)
collation_readings        OCR readings of it (append-only)
collation_results         one per election and ward / LGA
collation_result_versions the agent-confirmed totals (append-only except
                          status, findings, reading_id, checked_at)

No existing table or column is changed, renamed or dropped; no data is
changed except the new column's default.

Revision ID: d7f9b1c3e5a7
Revises: c6e8a0b2d4f6
Create Date: 2026-12-05 22:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d7f9b1c3e5a7"
down_revision: Union[str, Sequence[str], None] = "c6e8a0b2d4f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LEVEL_CHECK = "level IN ('ward', 'lga')"
AREA_CHECK = "(level = 'ward') = (ward_id IS NOT NULL)"

# What a collation photo was registered with. Status, verification and the
# stored time still change as the upload and checks finish.
PHOTO_FIXED = (
    "client_id", "election_id", "level", "ward_id", "lga_id", "uploaded_by_id", "storage_key", "sha256",
    "size_bytes", "content_type", "captured_at", "registered_at", "shrunk", "original_size_bytes",
    "original_sha256", "latitude", "longitude", "gps_accuracy_m",
)
# What an agent sent. Only status, findings, reading_id and checked_at change
# (re-checks when the photo is verified or read).
VERSION_FROZEN = (
    "id", "result_id", "election_id", "version_number", "idempotency_key", "request_sha256",
    "submitted_by_id", "assignment_id", "on_ended_assignment", "figures", "sn", "photo_id", "captured_at",
    "client_submitted_at", "received_at", "change_reason",
)

GUARDS = f"""
CREATE OR REPLACE FUNCTION collation_photos_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'collation photos are never deleted';
    END IF;
    IF {" OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in PHOTO_FIXED)} THEN
        RAISE EXCEPTION 'what a collation photo was registered with is never changed';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION collation_readings_guard() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'collation OCR readings are never edited or deleted';
END
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION collation_result_versions_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'collation result versions are never deleted';
    END IF;
    IF {" OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in VERSION_FROZEN)} THEN
        RAISE EXCEPTION 'a collation result version is never edited; send a correction (a new version)';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;
"""


def _uuid(name: str, *, nullable: bool = False, fk: str | None = None) -> sa.Column:
    args = [sa.ForeignKey(fk, ondelete="RESTRICT")] if fk else []
    return sa.Column(name, sa.Uuid(), *args, nullable=nullable)


def _id() -> sa.Column:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _ts(name: str, *, nullable: bool = False, now: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable,
                     server_default=sa.text("now()") if now else None)


def upgrade() -> None:
    # Every existing agent (and staff row) is a polling-unit agent.
    op.add_column("users", sa.Column("agent_type", sa.String(length=20), nullable=False,
                                     server_default="polling_unit"))
    op.create_check_constraint("ck_users_agent_type", "users", "agent_type IN ('polling_unit', 'ward', 'lga')")
    op.create_check_constraint("ck_users_agent_type_role", "users", "role = 'agent' OR agent_type = 'polling_unit'")

    op.create_table(
        "coalition_assignments",
        _id(),
        _uuid("agent_id", fk="users.id"),
        _uuid("election_day_id", fk="election_days.id"),
        sa.Column("level", sa.String(length=10), nullable=False),
        _uuid("ward_id", nullable=True, fk="wards.id"),
        _uuid("lga_id", fk="lgas.id"),
        sa.Column("notes", sa.String(length=500), nullable=True),
        _uuid("assigned_by_id", nullable=True, fk="users.id"),
        _ts("assigned_at", now=True),
        _ts("ended_at", nullable=True),
        _uuid("ended_by_id", nullable=True, fk="users.id"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(LEVEL_CHECK, name="ck_coalition_assignments_level"),
        sa.CheckConstraint(AREA_CHECK, name="ck_coalition_assignments_area"),
    )
    op.create_index("uq_coalition_assignments_active_ward", "coalition_assignments", ["election_day_id", "ward_id"],
                    unique=True, postgresql_where=sa.text("ended_at IS NULL AND level = 'ward'"))
    op.create_index("uq_coalition_assignments_active_lga", "coalition_assignments", ["election_day_id", "lga_id"],
                    unique=True, postgresql_where=sa.text("ended_at IS NULL AND level = 'lga'"))
    op.create_index("uq_coalition_assignments_active_agent", "coalition_assignments",
                    ["agent_id", "election_day_id"], unique=True, postgresql_where=sa.text("ended_at IS NULL"))
    op.create_index("ix_coalition_assignments_lga", "coalition_assignments", ["lga_id"])

    op.create_table(
        "collation_photos",
        _id(),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        _uuid("election_id", fk="elections.id"),
        sa.Column("level", sa.String(length=10), nullable=False),
        _uuid("ward_id", nullable=True, fk="wards.id"),
        _uuid("lga_id", fk="lgas.id"),
        _uuid("uploaded_by_id", fk="users.id"),
        sa.Column("storage_key", sa.String(length=255), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("sha256_verified", sa.Boolean(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("content_type", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="awaiting_upload", nullable=False),
        _ts("captured_at"),
        _ts("registered_at", now=True),
        _ts("stored_at", nullable=True),
        sa.Column("shrunk", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("original_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("original_sha256", sa.String(length=64), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("gps_accuracy_m", sa.Float(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client_id", name="uq_collation_photos_client_id"),
        sa.UniqueConstraint("storage_key", name="uq_collation_photos_storage_key"),
        sa.CheckConstraint(LEVEL_CHECK, name="ck_collation_photos_level"),
        sa.CheckConstraint(AREA_CHECK, name="ck_collation_photos_area"),
        sa.CheckConstraint("size_bytes > 0", name="ck_collation_photos_size_positive"),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_collation_photos_sha256_hex"),
        sa.CheckConstraint("(status = 'awaiting_upload') = (stored_at IS NULL)", name="ck_collation_photos_stored_at"),
        sa.CheckConstraint("status IN ('awaiting_upload', 'stored', 'hash_mismatch', 'not_jpeg', 'missing')",
                           name="ck_collation_photos_status"),
        sa.CheckConstraint("shrunk = (original_size_bytes IS NOT NULL) AND shrunk = (original_sha256 IS NOT NULL)",
                           name="ck_collation_photos_shrunk_record"),
        sa.CheckConstraint("original_sha256 IS NULL OR original_sha256 ~ '^[0-9a-f]{64}$'",
                           name="ck_collation_photos_original_sha256_hex"),
    )
    op.create_index("ix_collation_photos_area", "collation_photos", ["election_id", "level", "ward_id", "lga_id"])
    op.create_index("ix_collation_photos_sha256", "collation_photos", ["sha256"])
    op.create_index("ix_collation_photos_uploaded_by", "collation_photos", ["uploaded_by_id"])

    op.create_table(
        "collation_readings",
        _id(),
        _uuid("photo_id", fk="collation_photos.id"),
        _uuid("election_id", fk="elections.id"),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column("model_version", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("figures", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"),
                  nullable=False),
        sa.Column("raw", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"),
                  nullable=False),
        sa.Column("duration_ms", sa.Integer(), server_default=sa.text("0"), nullable=False),
        _ts("created_at", now=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("photo_id", "model", "model_version", name="uq_collation_readings_photo_model"),
        sa.CheckConstraint("status IN ('read', 'not_read')", name="ck_collation_readings_status"),
    )
    op.create_index("ix_collation_readings_photo_id", "collation_readings", ["photo_id"])

    op.create_table(
        "collation_results",
        _id(),
        _uuid("election_id", fk="elections.id"),
        sa.Column("level", sa.String(length=10), nullable=False),
        _uuid("ward_id", nullable=True, fk="wards.id"),
        _uuid("lga_id", fk="lgas.id"),
        sa.Column("current_version_id", sa.Uuid(), nullable=True),
        _ts("created_at", now=True),
        _ts("updated_at", now=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(LEVEL_CHECK, name="ck_collation_results_level"),
        sa.CheckConstraint(AREA_CHECK, name="ck_collation_results_area"),
    )
    op.create_index("uq_collation_results_ward", "collation_results", ["election_id", "ward_id"], unique=True,
                    postgresql_where=sa.text("level = 'ward'"))
    op.create_index("uq_collation_results_lga", "collation_results", ["election_id", "lga_id"], unique=True,
                    postgresql_where=sa.text("level = 'lga'"))

    op.create_table(
        "collation_result_versions",
        _id(),
        _uuid("result_id", fk="collation_results.id"),
        _uuid("election_id", fk="elections.id"),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column("request_sha256", sa.String(length=64), nullable=False),
        _uuid("submitted_by_id", fk="users.id"),
        _uuid("assignment_id", fk="coalition_assignments.id"),
        sa.Column("on_ended_assignment", sa.Boolean(), nullable=False),
        sa.Column("figures", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("sn", sa.String(length=30), nullable=True),
        _uuid("photo_id", nullable=True, fk="collation_photos.id"),
        _ts("captured_at"),
        _ts("client_submitted_at"),
        _ts("received_at", now=True),
        sa.Column("change_reason", sa.Text(), nullable=True),
        sa.Column("findings", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"),
                  nullable=False),
        _uuid("reading_id", nullable=True, fk="collation_readings.id"),
        _ts("checked_at", now=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_collation_result_versions_idempotency_key"),
        sa.UniqueConstraint("result_id", "version_number", name="uq_collation_result_versions_number"),
        sa.CheckConstraint("version_number >= 1", name="ck_collation_result_versions_number_positive"),
        sa.CheckConstraint("(version_number = 1) = (change_reason IS NULL)",
                           name="ck_collation_result_versions_reason_on_corrections"),
        sa.CheckConstraint("status IN ('awaiting_check', 'flagged', 'checked', 'rejected')",
                           name="ck_collation_result_versions_status"),
    )
    op.create_index("ix_collation_result_versions_photo", "collation_result_versions", ["photo_id"])
    op.create_index("ix_collation_result_versions_election", "collation_result_versions",
                    ["election_id", "status", "received_at"])
    op.create_index("ix_collation_result_versions_submitted_by_id", "collation_result_versions",
                    ["submitted_by_id"])
    op.create_foreign_key("fk_collation_results_current_version", "collation_results", "collation_result_versions",
                          ["current_version_id"], ["id"], ondelete="RESTRICT")

    op.execute(GUARDS)
    op.execute("CREATE TRIGGER collation_photos_fixed BEFORE UPDATE OR DELETE ON collation_photos "
               "FOR EACH ROW EXECUTE FUNCTION collation_photos_guard()")
    op.execute("CREATE TRIGGER collation_readings_append_only BEFORE UPDATE OR DELETE ON collation_readings "
               "FOR EACH ROW EXECUTE FUNCTION collation_readings_guard()")
    op.execute("CREATE TRIGGER collation_result_versions_append_only BEFORE UPDATE OR DELETE "
               "ON collation_result_versions FOR EACH ROW EXECUTE FUNCTION collation_result_versions_guard()")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS collation_result_versions_append_only ON collation_result_versions")
    op.execute("DROP TRIGGER IF EXISTS collation_readings_append_only ON collation_readings")
    op.execute("DROP TRIGGER IF EXISTS collation_photos_fixed ON collation_photos")
    op.execute("DROP FUNCTION IF EXISTS collation_result_versions_guard()")
    op.execute("DROP FUNCTION IF EXISTS collation_readings_guard()")
    op.execute("DROP FUNCTION IF EXISTS collation_photos_guard()")
    op.drop_constraint("fk_collation_results_current_version", "collation_results", type_="foreignkey")
    op.drop_table("collation_result_versions")
    op.drop_table("collation_results")
    op.drop_table("collation_readings")
    op.drop_table("collation_photos")
    op.drop_table("coalition_assignments")
    op.drop_constraint("ck_users_agent_type_role", "users", type_="check")
    op.drop_constraint("ck_users_agent_type", "users", type_="check")
    op.drop_column("users", "agent_type")
