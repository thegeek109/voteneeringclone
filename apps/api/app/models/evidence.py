"""Evidence photos: metadata about each EC8A photo. The image itself lives in
object storage (R2; a local folder in development) and is never modified."""

import uuid
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.auth import _enum

if TYPE_CHECKING:
    from app.models.auth import User
    from app.models.election import Election
    from app.models.geography import PollingUnit


class PhotoStatus(str, Enum):
    AWAITING_UPLOAD = "awaiting_upload"  # registered; the phone has not uploaded yet
    STORED = "stored"  # the file is in storage with the registered size
    HASH_MISMATCH = "hash_mismatch"  # the stored bytes do not match the SHA-256 (worker)
    NOT_JPEG = "not_jpeg"  # the bytes match the SHA-256 but are not a readable JPEG (worker)
    MISSING = "missing"  # was stored, but the file is no longer in storage (red flag)


class EvidencePhoto(Base):
    __tablename__ = "evidence_photos"

    __table_args__ = (
        CheckConstraint("size_bytes > 0", name="ck_evidence_photos_size_positive"),
        CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'", name="ck_evidence_photos_sha256_hex"
        ),
        CheckConstraint(
            "(status = 'awaiting_upload') = (stored_at IS NULL)",
            name="ck_evidence_photos_stored_at",
        ),
        CheckConstraint(
            "shrunk = (original_size_bytes IS NOT NULL) "
            "AND shrunk = (original_sha256 IS NOT NULL)",
            name="ck_evidence_photos_shrunk_record",
        ),
        CheckConstraint(
            "original_sha256 IS NULL OR original_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_evidence_photos_original_sha256_hex",
        ),
        Index("ix_evidence_photos_polling_unit", "election_id", "polling_unit_id"),
        Index("ix_evidence_photos_sha256", "sha256"),
        Index("ix_evidence_photos_uploaded_by", "uploaded_by_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    # Made on the phone when the photo is taken; repeats of the same
    # registration (bad network) find the same row.
    client_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, unique=True)
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False
    )
    polling_unit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"), nullable=False
    )
    uploaded_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    # ec8a/{election}/{pu_code}/{photo_id}.jpg: one key per photo, never reused.
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    # Lower-case hex, computed on the phone from the original bytes.
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # Null until the worker reads the stored file and hashes it again; then
    # True (it matches) or False (status hash_mismatch).
    sha256_verified: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    content_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[PhotoStatus] = mapped_column(
        _enum(PhotoStatus, "photo_status_enum"),
        nullable=False,
        default=PhotoStatus.AWAITING_UPLOAD,
        server_default=PhotoStatus.AWAITING_UPLOAD.value,
    )
    # Phone clock when the photo was taken (may be wrong; kept as reported).
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    registered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # Server time when the upload was confirmed: the receipt time.
    stored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The camera's original was over the election's photo_max_bytes, so the
    # phone shrank it (the only time a photo is not the original bytes). The
    # original's size and SHA-256 are kept as a record; its bytes are not.
    shrunk: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    original_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    original_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    gps_accuracy_m: Mapped[float | None] = mapped_column(Float, nullable=True)

    election: Mapped["Election"] = relationship()
    polling_unit: Mapped["PollingUnit"] = relationship()
    uploaded_by: Mapped["User"] = relationship()
