"""Pre-election hardening: lockouts for unknown devices, "new findings since
check", and append-only guards on the audit log, OCR readings and the fixed
columns of evidence photos.

Revision ID: 6b8c2d0e4f5a
Revises: 5a7b1c9d3e4f
Create Date: 2026-11-17 10:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "6b8c2d0e4f5a"
down_revision: Union[str, Sequence[str], None] = "5a7b1c9d3e4f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# What a photo's registration recorded. Status, verification and the
# stored time still change as the upload and checks finish.
PHOTO_FIXED_COLUMNS = (
    "client_id", "election_id", "polling_unit_id", "uploaded_by_id", "storage_key", "sha256",
    "size_bytes", "content_type", "captured_at", "registered_at", "shrunk",
    "original_size_bytes", "original_sha256",
)

GUARDS = f"""
CREATE OR REPLACE FUNCTION audit_log_guard() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'the audit log is never edited or deleted';
END
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION extracted_results_guard() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'OCR readings are never edited or deleted';
END
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION evidence_photos_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'evidence photos are never deleted';
    END IF;
    IF {" OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in PHOTO_FIXED_COLUMNS)} THEN
        RAISE EXCEPTION 'what a photo was registered with is never changed';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    # Wrong sign-in attempts from devices that never signed in to the
    # account. Counted apart from the owner's device, so a stranger cannot
    # lock the owner out; each lock lasts longer (15 min, 1 h, 24 h).
    op.add_column("users", sa.Column("stranger_failed_attempts", sa.Integer(),
                                     server_default=sa.text("0"), nullable=False))
    op.add_column("users", sa.Column("stranger_locked_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("stranger_lock_level", sa.Integer(),
                                     server_default=sa.text("0"), nullable=False))
    # Findings a re-check added after a reviewer acted (codes).
    op.add_column("result_versions", sa.Column(
        "new_findings_since_review", postgresql.JSONB(astext_type=sa.Text()),
        server_default=sa.text("'[]'::jsonb"), nullable=False))
    op.create_index(
        "ix_result_versions_new_findings", "result_versions", ["election_id"],
        postgresql_where=sa.text("new_findings_since_review <> '[]'::jsonb"),
    )

    op.execute(GUARDS)
    op.execute("CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE ON audit_log "
               "FOR EACH ROW EXECUTE FUNCTION audit_log_guard()")
    op.execute("CREATE TRIGGER extracted_results_append_only BEFORE UPDATE OR DELETE ON extracted_results "
               "FOR EACH ROW EXECUTE FUNCTION extracted_results_guard()")
    op.execute("CREATE TRIGGER evidence_photos_fixed BEFORE UPDATE OR DELETE ON evidence_photos "
               "FOR EACH ROW EXECUTE FUNCTION evidence_photos_guard()")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS evidence_photos_fixed ON evidence_photos")
    op.execute("DROP TRIGGER IF EXISTS extracted_results_append_only ON extracted_results")
    op.execute("DROP TRIGGER IF EXISTS audit_log_append_only ON audit_log")
    op.execute("DROP FUNCTION IF EXISTS evidence_photos_guard()")
    op.execute("DROP FUNCTION IF EXISTS extracted_results_guard()")
    op.execute("DROP FUNCTION IF EXISTS audit_log_guard()")
    op.drop_index("ix_result_versions_new_findings", table_name="result_versions")
    op.drop_column("result_versions", "new_findings_since_review")
    op.drop_column("users", "stranger_lock_level")
    op.drop_column("users", "stranger_locked_until")
    op.drop_column("users", "stranger_failed_attempts")
