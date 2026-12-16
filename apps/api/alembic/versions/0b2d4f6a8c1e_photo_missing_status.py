"""photo status "missing": a stored photo whose file is no longer in storage

Revision ID: 0b2d4f6a8c1e
Revises: 8e2f4a6c0b1d
Create Date: 2026-11-21 12:00:00

"""
from typing import Sequence, Union

from alembic import op


revision: str = "0b2d4f6a8c1e"
down_revision: Union[str, Sequence[str], None] = "8e2f4a6c0b1d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_PHOTO_STATUSES = ("awaiting_upload", "stored", "hash_mismatch", "not_jpeg")
NEW_PHOTO_STATUSES = (*OLD_PHOTO_STATUSES, "missing")


def _photo_status_check(values: tuple[str, ...]) -> None:
    op.drop_constraint("photo_status_enum", "evidence_photos", type_="check")
    quoted = ", ".join(f"'{v}'" for v in values)
    op.create_check_constraint("photo_status_enum", "evidence_photos", f"status IN ({quoted})")


def upgrade() -> None:
    # VARCHAR(15) already fits "missing"; only the allowed list changes.
    _photo_status_check(NEW_PHOTO_STATUSES)


def downgrade() -> None:
    # A missing photo goes back to "stored": its file is still gone, but the
    # old schema has no word for that.
    op.execute("UPDATE evidence_photos SET status = 'stored' WHERE status = 'missing'")
    _photo_status_check(OLD_PHOTO_STATUSES)
