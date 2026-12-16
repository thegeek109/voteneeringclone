"""Coalition agents and the ward / LGA collation results they send.

Two agent types besides the polling-unit agent (``users.agent_type``):

- a **ward coalition agent** holds one ward for an election day and sends the
  ward collation sheet (Form EC8B) for each election of the day whose results
  path has a ward level (all of them);
- a **local government coalition agent** holds one LGA for an election day and
  sends the LGA collation sheet (Form EC8C) for each election of the day whose
  path has an LGA level (not State House of Assembly).

Only the totals are captured: the election's tracked parties, "All other
parties" and total valid votes. Every figure is agent-reported, never official.

These tables follow the polling-unit pattern (results / result_versions /
evidence_photos / extracted_results) but are kept apart from it, so no
polling-unit total, query or screen can ever count a collation figure, and the
code deployed before them keeps working beside them:

- ``coalition_assignments``  agent + ward or LGA + election day; ending sets
                             ended_at, rows are never deleted.
- ``collation_photos``       the sheet's photo (original bytes, never changed;
                             what it was registered with is fixed by a trigger).
- ``collation_readings``     what OCR read from it, kept apart from the agent's
                             figures. Append-only. There is no EC8B/EC8C OCR
                             layout yet, so every reading says "not read".
- ``collation_results``      one row per election and ward (or LGA), pointing
                             at its latest version.
- ``collation_result_versions``  the agent-confirmed figures; append-only (a
                             trigger refuses edits to what was sent, and
                             deletes); a correction adds a version.
"""

import uuid
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.auth import User
    from app.models.election import Election, ElectionDay
    from app.models.geography import LGA, Ward


class CollationLevel(str, Enum):
    WARD = "ward"  # EC8B, the ward (registration area) collation sheet
    LGA = "lga"  # EC8C, the local government collation sheet


# The form each level sends, as INEC names it.
FORM_OF = {CollationLevel.WARD.value: "EC8B", CollationLevel.LGA.value: "EC8C"}
LEVELS = tuple(level.value for level in CollationLevel)

_LEVEL_CHECK = "level IN ('ward', 'lga')"
# A ward row names its ward and that ward's LGA; an LGA row names only the LGA.
_AREA_CHECK = "(level = 'ward') = (ward_id IS NOT NULL)"


class CoalitionAssignment(Base):
    """A coalition agent's ward or LGA for one election day. One active agent
    per ward (or LGA) per day, one active area per agent per day; moving
    closes the row and opens a new one, so the history stays."""

    __tablename__ = "coalition_assignments"

    __table_args__ = (
        CheckConstraint(_LEVEL_CHECK, name="ck_coalition_assignments_level"),
        CheckConstraint(_AREA_CHECK, name="ck_coalition_assignments_area"),
        Index("uq_coalition_assignments_active_ward", "election_day_id", "ward_id", unique=True,
              postgresql_where=text("ended_at IS NULL AND level = 'ward'")),
        Index("uq_coalition_assignments_active_lga", "election_day_id", "lga_id", unique=True,
              postgresql_where=text("ended_at IS NULL AND level = 'lga'")),
        Index("uq_coalition_assignments_active_agent", "agent_id", "election_day_id", unique=True,
              postgresql_where=text("ended_at IS NULL")),
        Index("ix_coalition_assignments_lga", "lga_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    election_day_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("election_days.id", ondelete="RESTRICT"), nullable=False
    )
    level: Mapped[str] = mapped_column(String(10), nullable=False)
    ward_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("wards.id", ondelete="RESTRICT"), nullable=True)
    lga_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lgas.id", ondelete="RESTRICT"), nullable=False)
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    assigned_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )

    agent: Mapped["User"] = relationship(foreign_keys=[agent_id])
    election_day: Mapped["ElectionDay"] = relationship()
    ward: Mapped["Ward | None"] = relationship()
    lga: Mapped["LGA"] = relationship()


class CollationPhoto(Base):
    """The collation sheet's photo, as evidence_photos is for EC8A. The image
    lives in object storage and is never modified."""

    __tablename__ = "collation_photos"

    __table_args__ = (
        CheckConstraint(_LEVEL_CHECK, name="ck_collation_photos_level"),
        CheckConstraint(_AREA_CHECK, name="ck_collation_photos_area"),
        CheckConstraint("size_bytes > 0", name="ck_collation_photos_size_positive"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_collation_photos_sha256_hex"),
        CheckConstraint("(status = 'awaiting_upload') = (stored_at IS NULL)", name="ck_collation_photos_stored_at"),
        CheckConstraint(
            "status IN ('awaiting_upload', 'stored', 'hash_mismatch', 'not_jpeg', 'missing')",
            name="ck_collation_photos_status",
        ),
        CheckConstraint(
            "shrunk = (original_size_bytes IS NOT NULL) AND shrunk = (original_sha256 IS NOT NULL)",
            name="ck_collation_photos_shrunk_record",
        ),
        CheckConstraint(
            "original_sha256 IS NULL OR original_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_collation_photos_original_sha256_hex",
        ),
        Index("ix_collation_photos_area", "election_id", "level", "ward_id", "lga_id"),
        Index("ix_collation_photos_sha256", "sha256"),
        Index("ix_collation_photos_uploaded_by", "uploaded_by_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    # Made on the phone when the photo is taken; a repeat finds the same row.
    client_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, unique=True)
    election_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False)
    level: Mapped[str] = mapped_column(String(10), nullable=False)
    ward_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("wards.id", ondelete="RESTRICT"), nullable=True)
    lga_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lgas.id", ondelete="RESTRICT"), nullable=False)
    uploaded_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    # ec8b/{election}/{ward code}/{photo id}.jpg or ec8c/{election}/{lga code}/...
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    sha256_verified: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    content_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="awaiting_upload",
                                        server_default="awaiting_upload")
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    stored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    shrunk: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    original_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    original_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    gps_accuracy_m: Mapped[float | None] = mapped_column(Float, nullable=True)

    election: Mapped["Election"] = relationship()
    ward: Mapped["Ward | None"] = relationship()
    lga: Mapped["LGA"] = relationship()
    uploaded_by: Mapped["User"] = relationship()


class CollationReading(Base):
    """What OCR made of a collation photo. Kept apart from the agent's
    figures; never edited or deleted (trigger). ``status`` is "read" or
    "not_read" (with the reason): there is no EC8B/EC8C layout yet, so the
    provider records "not read" and the agent types the figures."""

    __tablename__ = "collation_readings"

    __table_args__ = (
        UniqueConstraint("photo_id", "model", "model_version", name="uq_collation_readings_photo_model"),
        CheckConstraint("status IN ('read', 'not_read')", name="ck_collation_readings_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    photo_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("collation_photos.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    election_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    model_version: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # {"fields": {"valid": n}, "parties": {code: n}, "party_order": [...]}; empty when not read.
    figures: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    raw: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class CollationResult(Base):
    """One per election and ward (or LGA): its latest version."""

    __tablename__ = "collation_results"

    __table_args__ = (
        CheckConstraint(_LEVEL_CHECK, name="ck_collation_results_level"),
        CheckConstraint(_AREA_CHECK, name="ck_collation_results_area"),
        Index("uq_collation_results_ward", "election_id", "ward_id", unique=True,
              postgresql_where=text("level = 'ward'")),
        Index("uq_collation_results_lga", "election_id", "lga_id", unique=True,
              postgresql_where=text("level = 'lga'")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    election_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False)
    level: Mapped[str] = mapped_column(String(10), nullable=False)
    ward_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("wards.id", ondelete="RESTRICT"), nullable=True)
    lga_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lgas.id", ondelete="RESTRICT"), nullable=False)
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("collation_result_versions.id", ondelete="RESTRICT", use_alter=True,
                   name="fk_collation_results_current_version"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    ward: Mapped["Ward | None"] = relationship()
    lga: Mapped["LGA"] = relationship()
    current_version: Mapped["CollationResultVersion | None"] = relationship(
        foreign_keys=[current_version_id], post_update=True
    )
    versions: Mapped[list["CollationResultVersion"]] = relationship(
        back_populates="result", foreign_keys="CollationResultVersion.result_id",
        order_by="CollationResultVersion.version_number",
    )


class CollationResultVersion(Base):
    """What a coalition agent confirmed. Append-only: only the status, the
    findings, the reading used and when they were checked may change."""

    __tablename__ = "collation_result_versions"

    __table_args__ = (
        UniqueConstraint("result_id", "version_number", name="uq_collation_result_versions_number"),
        CheckConstraint("version_number >= 1", name="ck_collation_result_versions_number_positive"),
        CheckConstraint("(version_number = 1) = (change_reason IS NULL)",
                        name="ck_collation_result_versions_reason_on_corrections"),
        CheckConstraint("status IN ('awaiting_check', 'flagged', 'checked', 'rejected')",
                        name="ck_collation_result_versions_status"),
        Index("ix_collation_result_versions_photo", "photo_id"),
        Index("ix_collation_result_versions_election", "election_id", "status", "received_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    result_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("collation_results.id", ondelete="RESTRICT"), nullable=False
    )
    election_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    idempotency_key: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, unique=True)
    request_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    submitted_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("coalition_assignments.id", ondelete="RESTRICT"), nullable=False
    )
    on_ended_assignment: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # {"fields": {"valid": n}, "parties": {code: n}, "party_order": [...]}: the
    # agent-confirmed totals, in screen order. Never OCR values.
    figures: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    sn: Mapped[str | None] = mapped_column(String(30), nullable=True)
    photo_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("collation_photos.id", ondelete="RESTRICT"), nullable=True
    )
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    client_submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    change_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    findings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    reading_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("collation_readings.id", ondelete="RESTRICT"), nullable=True
    )
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    status: Mapped[str] = mapped_column(String(20), nullable=False)

    result: Mapped["CollationResult"] = relationship(back_populates="versions", foreign_keys=[result_id])
    submitted_by: Mapped["User"] = relationship(foreign_keys=[submitted_by_id])
    assignment: Mapped["CoalitionAssignment"] = relationship()
    photo: Mapped["CollationPhoto | None"] = relationship()
    reading: Mapped["CollationReading | None"] = relationship()
