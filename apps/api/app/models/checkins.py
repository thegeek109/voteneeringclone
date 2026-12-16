"""Agent check-in on arrival and the optional status taps after it (spec 8.1).

One check-in per assignment per election (assignments carry over between
elections). Both tables are append-only: a database trigger refuses edits
and deletes, so what the phone sent and when the server got it stay as
recorded.
"""

import uuid
from datetime import datetime
from datetime import date
from enum import Enum
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.auth import _enum

if TYPE_CHECKING:
    from app.models.agents import AgentAssignment
    from app.models.auth import User
    from app.models.geography import PollingUnit


class CheckIn(Base):
    __tablename__ = "agent_check_ins"

    __table_args__ = (
        UniqueConstraint("election_date", "assignment_id", name="uq_agent_check_ins_assignment_date"),
        # One check-in per agent per date: it covers every election they hold
        # that day (migration 7c4e9a1d3b5f).
        UniqueConstraint("election_date", "agent_id", name="uq_agent_check_ins_agent_date"),
        CheckConstraint(
            "(latitude IS NULL) = (longitude IS NULL)", name="ck_agent_check_ins_position_pair"
        ),
        CheckConstraint(
            "latitude IS NOT NULL OR (gps_accuracy_m IS NULL AND distance_m IS NULL)",
            name="ck_agent_check_ins_no_position",
        ),
        Index("ix_agent_check_ins_pu", "election_date", "polling_unit_id"),
        Index("ix_agent_check_ins_agent", "agent_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False
    )
    election_date: Mapped[date] = mapped_column(nullable=False)
    agent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_assignments.id", ondelete="RESTRICT"), nullable=False
    )
    polling_unit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"), nullable=False
    )
    # Accepted only because the agent held the PU when they pressed (audited).
    on_ended_assignment: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # Made on the phone; the same for every retry of this check-in.
    idempotency_key: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, unique=True)
    request_sha256: Mapped[str] = mapped_column(String(64), nullable=False)

    # Phone clock when "I have arrived" was pressed (kept as reported).
    client_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Null when the phone gave no position (permission refused, no fix).
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    gps_accuracy_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Metres from the PU location we held at check-in (PostGIS); null when
    # there was no position or we held no location for the PU.
    distance_m: Mapped[float | None] = mapped_column(Float, nullable=True)

    agent: Mapped["User"] = relationship()
    assignment: Mapped["AgentAssignment"] = relationship()
    polling_unit: Mapped["PollingUnit"] = relationship()
    updates: Mapped[list["StatusUpdate"]] = relationship(
        back_populates="check_in", order_by="StatusUpdate.received_at"
    )


class StatusKind(str, Enum):
    ACCREDITATION_STARTED = "accreditation_started"
    VOTING_STARTED = "voting_started"


STATUS_KIND_LABELS = {
    StatusKind.ACCREDITATION_STARTED: "Accreditation started",
    StatusKind.VOTING_STARTED: "Voting started",
}


class StatusUpdate(Base):
    __tablename__ = "agent_status_updates"

    __table_args__ = (
        UniqueConstraint("check_in_id", "kind", name="uq_agent_status_updates_kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    check_in_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_check_ins.id", ondelete="RESTRICT"), nullable=False
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    kind: Mapped[StatusKind] = mapped_column(
        _enum(StatusKind, "agent_status_kind_enum"), nullable=False
    )
    on_ended_assignment: Mapped[bool] = mapped_column(Boolean, nullable=False)
    idempotency_key: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, unique=True)
    request_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    client_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    check_in: Mapped["CheckIn"] = relationship(back_populates="updates")
