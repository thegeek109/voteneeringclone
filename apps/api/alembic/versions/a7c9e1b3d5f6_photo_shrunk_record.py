"""record when the phone shrank an over-limit photo

Revision ID: a7c9e1b3d5f6
Revises: f6b8d0a2c4e5
Create Date: 2026-11-14 20:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a7c9e1b3d5f6"
down_revision: Union[str, Sequence[str], None] = "f6b8d0a2c4e5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "evidence_photos",
        sa.Column("shrunk", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("evidence_photos", sa.Column("original_size_bytes", sa.BigInteger(), nullable=True))
    op.add_column("evidence_photos", sa.Column("original_sha256", sa.String(64), nullable=True))
    op.create_check_constraint(
        "ck_evidence_photos_shrunk_record", "evidence_photos",
        "shrunk = (original_size_bytes IS NOT NULL) AND shrunk = (original_sha256 IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_evidence_photos_original_sha256_hex", "evidence_photos",
        "original_sha256 IS NULL OR original_sha256 ~ '^[0-9a-f]{64}$'",
    )


def downgrade() -> None:
    op.drop_constraint("ck_evidence_photos_original_sha256_hex", "evidence_photos", type_="check")
    op.drop_constraint("ck_evidence_photos_shrunk_record", "evidence_photos", type_="check")
    op.drop_column("evidence_photos", "original_sha256")
    op.drop_column("evidence_photos", "original_size_bytes")
    op.drop_column("evidence_photos", "shrunk")
