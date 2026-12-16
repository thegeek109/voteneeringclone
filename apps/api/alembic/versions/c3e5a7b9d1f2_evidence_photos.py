"""evidence photos (metadata only; files live in object storage)

Revision ID: c3e5a7b9d1f2
Revises: b2d4f6a8c0e1
Create Date: 2026-11-12 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c3e5a7b9d1f2"
down_revision: Union[str, Sequence[str], None] = "b2d4f6a8c0e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "evidence_photos",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("election_id", sa.Uuid(), nullable=False),
        sa.Column("polling_unit_id", sa.Uuid(), nullable=False),
        sa.Column("uploaded_by_id", sa.Uuid(), nullable=False),
        sa.Column("storage_key", sa.String(255), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("sha256_verified", sa.Boolean(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("content_type", sa.String(50), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "awaiting_upload",
                "stored",
                "hash_mismatch",
                name="photo_status_enum",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="awaiting_upload",
            nullable=False,
        ),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "registered_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("stored_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("gps_accuracy_m", sa.Float(), nullable=True),
        sa.CheckConstraint("size_bytes > 0", name="ck_evidence_photos_size_positive"),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_evidence_photos_sha256_hex"),
        sa.CheckConstraint(
            "(status = 'awaiting_upload') = (stored_at IS NULL)",
            name="ck_evidence_photos_stored_at",
        ),
        sa.ForeignKeyConstraint(["election_id"], ["elections.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["polling_unit_id"], ["polling_units.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["uploaded_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client_id"),
        sa.UniqueConstraint("storage_key"),
    )
    op.create_index(
        "ix_evidence_photos_polling_unit", "evidence_photos", ["election_id", "polling_unit_id"]
    )
    op.create_index("ix_evidence_photos_sha256", "evidence_photos", ["sha256"])
    op.create_index("ix_evidence_photos_uploaded_by", "evidence_photos", ["uploaded_by_id"])


def downgrade() -> None:
    op.drop_index("ix_evidence_photos_uploaded_by", table_name="evidence_photos")
    op.drop_index("ix_evidence_photos_sha256", table_name="evidence_photos")
    op.drop_index("ix_evidence_photos_polling_unit", table_name="evidence_photos")
    op.drop_table("evidence_photos")
