"""Incidents and danger alerts from agents (spec 7 and 8.3).

An incident is reported by a polling-unit, ward or local government agent
for their own area on their election day. A danger alert ("I am in danger")
is an incident of kind "danger", always Critical.

What the agent sent is fixed once stored: a database trigger refuses any
change to it, and refuses deletes. Only the handling columns (status, who is
handling it, when) change, and every change is also an append-only event in
incident_events. Photos are kept like EC8A photos: the original bytes in
object storage, the SHA-256 and what they were registered with fixed.
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Sequence,
    SmallInteger,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.auth import User
    from app.models.election import ElectionDay
    from app.models.geography import LGA, PollingUnit, Ward


KIND_REPORT = "report"
KIND_DANGER = "danger"
KINDS = (KIND_REPORT, KIND_DANGER)

# In the order the agent's form shows them.
CATEGORIES: dict[str, str] = {
    "violence": "Violence or threats",
    "vote_buying": "Vote buying",
    "ballot_snatching": "Ballot snatching",
    "materials_late": "Materials late",
    "bvas_not_working": "BVAS not working",
    "agents_blocked": "Agents blocked",
    "result_sheet_problem": "Result sheet problem",
    "other": "Other",
}
DANGER_LABEL = "Danger alert (button)"

SEVERITIES: dict[str, str] = {"low": "Low", "serious": "Serious", "critical": "Critical"}
SEVERITY_RANK = {"critical": 3, "serious": 2, "low": 1}

STATUS_OPEN = "open"  # nobody has taken it yet ("New")
STATUS_HANDLING = "handling"  # a named person is handling it
STATUS_RESOLVED = "resolved"
STATUSES: dict[str, str] = {STATUS_OPEN: "New", STATUS_HANDLING: "Being handled", STATUS_RESOLVED: "Resolved"}

LEVELS = ("polling_unit", "ward", "lga")
MAX_PHOTOS = 3
MAX_DESCRIPTION = 1000
MAX_NOTE = 1000

# Columns fixed once the incident is stored (the trigger's list).
INCIDENT_FIXED = (
    "id", "ref_number", "idempotency_key", "request_sha256", "election_day_id", "is_test", "kind", "category",
    "severity", "description", "level", "polling_unit_id", "ward_id", "lga_id", "reported_by_id",
    "assignment_id", "coalition_assignment_id", "on_ended_assignment", "clock_ahead", "client_at",
    "received_at", "latitude", "longitude", "gps_accuracy_m", "distance_m", "photos_expected",
)
# What an incident photo was registered with (the trigger's list).
PHOTO_FIXED = (
    "id", "client_id", "incident_id", "uploaded_by_id", "storage_key", "sha256", "size_bytes", "content_type",
    "captured_at", "registered_at", "shrunk", "original_size_bytes", "original_sha256", "latitude", "longitude",
    "gps_accuracy_m",
)

incident_ref_seq = Sequence("incident_ref_seq", metadata=Base.metadata)


class Incident(Base):
    __tablename__ = "incidents"

    __table_args__ = (
        CheckConstraint("kind IN ('report', 'danger')", name="ck_incidents_kind"),
        CheckConstraint("severity IN ('low', 'serious', 'critical')", name="ck_incidents_severity"),
        CheckConstraint("kind <> 'danger' OR severity = 'critical'", name="ck_incidents_danger_critical"),
        CheckConstraint("(kind = 'report') = (category IS NOT NULL)", name="ck_incidents_category"),
        CheckConstraint("status IN ('open', 'handling', 'resolved')", name="ck_incidents_status"),
        CheckConstraint("status = 'open' OR handled_by_id IS NOT NULL", name="ck_incidents_handler"),
        CheckConstraint("(status = 'resolved') = (resolved_at IS NOT NULL)", name="ck_incidents_resolved_at"),
        CheckConstraint("level IN ('polling_unit', 'ward', 'lga')", name="ck_incidents_level"),
        CheckConstraint("(level = 'polling_unit') = (polling_unit_id IS NOT NULL)", name="ck_incidents_pu"),
        CheckConstraint("level = 'lga' OR ward_id IS NOT NULL", name="ck_incidents_ward"),
        CheckConstraint("(level = 'polling_unit') = (assignment_id IS NOT NULL)", name="ck_incidents_assignment"),
        CheckConstraint("(level = 'polling_unit') <> (coalition_assignment_id IS NOT NULL)",
                        name="ck_incidents_coalition_assignment"),
        CheckConstraint("photos_expected BETWEEN 0 AND 3", name="ck_incidents_photos_expected"),
        CheckConstraint("(latitude IS NULL) = (longitude IS NULL)", name="ck_incidents_position_pair"),
        CheckConstraint("description IS NULL OR length(description) <= 1000", name="ck_incidents_description"),
        Index("ix_incidents_day", "election_day_id", "status", "received_at"),
        Index("ix_incidents_open_danger", "kind", "status"),
        Index("ix_incidents_pu", "polling_unit_id", "election_day_id"),
        Index("ix_incidents_lga", "lga_id", "ward_id"),
        Index("ix_incidents_reported_by", "reported_by_id"),
        Index("ix_incidents_handled_by", "handled_by_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    # INC-0001 onwards.
    ref_number: Mapped[int] = mapped_column(
        Integer, incident_ref_seq, nullable=False, unique=True, server_default=incident_ref_seq.next_value(),
    )
    # Made on the phone; the same for every retry.
    idempotency_key: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, unique=True)
    request_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    election_day_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("election_days.id", ondelete="RESTRICT"), nullable=False
    )
    # Copied from the day (a test day never becomes real): TEST incidents never mix.
    is_test: Mapped[bool] = mapped_column(Boolean, nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    category: Mapped[str | None] = mapped_column(String(30), nullable=True)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    level: Mapped[str] = mapped_column(String(15), nullable=False)
    polling_unit_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"), nullable=True
    )
    ward_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("wards.id", ondelete="RESTRICT"), nullable=True)
    lga_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lgas.id", ondelete="RESTRICT"), nullable=False)
    reported_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    # The assignment that let the agent report (no foreign key: deleting one
    # election of the day removes its assignments, never this history).
    assignment_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    coalition_assignment_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # Accepted only because the agent held the area when they pressed (audited).
    on_ended_assignment: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # The phone's clock was more than 2 minutes ahead: the server's time was used.
    clock_ahead: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    # Phone clock when Send (or the danger button) was pressed; kept as reported.
    client_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    gps_accuracy_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Metres from the polling unit (PostGIS), when both positions are known.
    distance_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    # How many photos the agent attached (they follow the report).
    photos_expected: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))

    # Handling: the only columns that change.
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default=STATUS_OPEN)
    handled_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    election_day: Mapped["ElectionDay"] = relationship()
    polling_unit: Mapped["PollingUnit | None"] = relationship()
    ward: Mapped["Ward | None"] = relationship()
    lga: Mapped["LGA"] = relationship()
    reported_by: Mapped["User"] = relationship(foreign_keys=[reported_by_id])
    handled_by: Mapped["User | None"] = relationship(foreign_keys=[handled_by_id])
    events: Mapped[list["IncidentEvent"]] = relationship(
        back_populates="incident", order_by="IncidentEvent.created_at"
    )
    photos: Mapped[list["IncidentPhoto"]] = relationship(
        back_populates="incident", order_by="IncidentPhoto.registered_at"
    )

    @property
    def ref(self) -> str:
        return f"INC-{self.ref_number:04d}"


class IncidentEvent(Base):
    """One step in an incident's history. Append-only."""

    __tablename__ = "incident_events"

    __table_args__ = (
        CheckConstraint(
            "kind IN ('reported', 'photo_received', 'taken', 'note', 'resolved', 'reopened', 'sent_to_legal')",
            name="ck_incident_events_kind",
        ),
        Index("ix_incident_events_incident", "incident_id", "created_at"),
        Index("ix_incident_events_actor", "actor_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.id", ondelete="RESTRICT"), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(10), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(10), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    # Sent to the legal desk: the case (no foreign key, so deleting an
    # election's escalations never touches this history).
    escalation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    escalation_ref: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    incident: Mapped["Incident"] = relationship(back_populates="events")
    actor: Mapped["User"] = relationship()


class IncidentPhoto(Base):
    """A photo with an incident report, kept like an EC8A photo: the image
    in object storage is never modified."""

    __tablename__ = "incident_photos"

    __table_args__ = (
        CheckConstraint("size_bytes > 0", name="ck_incident_photos_size_positive"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_incident_photos_sha256_hex"),
        CheckConstraint("(status = 'awaiting_upload') = (stored_at IS NULL)", name="ck_incident_photos_stored_at"),
        CheckConstraint(
            "status IN ('awaiting_upload', 'stored', 'hash_mismatch', 'not_jpeg', 'missing')",
            name="ck_incident_photos_status",
        ),
        CheckConstraint(
            "shrunk = (original_size_bytes IS NOT NULL) AND shrunk = (original_sha256 IS NOT NULL)",
            name="ck_incident_photos_shrunk_record",
        ),
        CheckConstraint(
            "original_sha256 IS NULL OR original_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_incident_photos_original_sha256_hex",
        ),
        Index("ix_incident_photos_incident", "incident_id"),
        Index("ix_incident_photos_uploaded_by", "uploaded_by_id"),
        Index("ix_incident_photos_sha256", "sha256"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    client_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, unique=True)
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.id", ondelete="RESTRICT"), nullable=False)
    uploaded_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    # incident/{day}/{incident ref}/{photo id}.jpg: one key per photo, never reused.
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

    incident: Mapped["Incident"] = relationship(back_populates="photos")
    uploaded_by: Mapped["User"] = relationship()
