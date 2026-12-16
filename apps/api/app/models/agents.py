import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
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
    from app.models.geography import PollingUnit


class AgentAssignment(Base):
    """An agent's polling unit for one election. Reassigning closes the row
    (ended_at) and opens a new one, so the history stays.

    Agent lists belong to each election (``election_id``; ``election_day_id``
    is the election's day, kept here so the database can hold the day rule):
    on 16 Jan a polling unit can have a Presidential, a Senate and a House of
    Representatives agent, different people or the same one. One active agent
    per polling unit per election; an agent holds one polling unit per day
    (any number of that day's elections there, never two polling units).

    Older rows, kept as they are:
    - ``election_id`` and ``election_day_id`` NULL: from before election days,
      used by the elections that belong to no day (the earlier rehearsals);
    - ``election_id`` NULL, ``election_day_id`` set: the per-day lists
      (migration 5b8d0f2a4c6e), replaced by the per-election lists (migration
      7c4e9a1d3b5f) and kept only as history; nothing reads them.
    """

    __tablename__ = "agent_assignments"

    __table_args__ = (
        CheckConstraint("election_id IS NULL OR election_day_id IS NOT NULL",
                        name="ck_agent_assignments_election_has_day"),
        # Per election: one active agent per polling unit.
        Index(
            "uq_agent_assignments_active_pu_election",
            "polling_unit_id", "election_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL AND election_id IS NOT NULL"),
        ),
        # Per election: one polling unit per agent per day is held by the
        # trigger agent_assignments_one_pu_a_day (migration 7c4e9a1d3b5f).
        Index("ix_agent_assignments_copied_from", "copied_from_id",
              postgresql_where=text("copied_from_id IS NOT NULL")),
        Index("ix_agent_assignments_agent_day_active", "agent_id", "election_day_id",
              postgresql_where=text("ended_at IS NULL AND election_id IS NOT NULL")),
        # The older rows (no election): one agent per PU and one PU per agent
        # per day (the day-less rows count as one more "day").
        Index(
            "uq_agent_assignments_active_pu_day",
            "polling_unit_id", "election_day_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("ended_at IS NULL AND election_id IS NULL"),
        ),
        Index(
            "uq_agent_assignments_active_agent_day",
            "agent_id", "election_day_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("ended_at IS NULL AND election_id IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    polling_unit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"), nullable=False
    )
    election_day_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("election_days.id", ondelete="RESTRICT"), nullable=True
    )
    # The election this agent covers at the polling unit (None: an older row).
    election_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), nullable=True
    )
    # The row this one was copied from: a day-less one (migration
    # 5b8d0f2a4c6e) or a per-day one (migration 7c4e9a1d3b5f).
    copied_from_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_assignments.id", ondelete="RESTRICT"), nullable=True
    )
    # From the agent list's optional notes column.
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    assigned_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ended_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )

    agent: Mapped["User"] = relationship(foreign_keys=[agent_id])
    polling_unit: Mapped["PollingUnit"] = relationship()
    election_day: Mapped["ElectionDay | None"] = relationship()
    election: Mapped["Election | None"] = relationship()


class AuditLog(Base):
    """Append-only record of who did what. Never updated or deleted."""

    __tablename__ = "audit_log"

    __table_args__ = (
        Index("ix_audit_log_entity", "entity_type", "entity_id"),
        Index("ix_audit_log_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    entity_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb"), nullable=False
    )
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AgentListUpload(Base):
    """An agent list uploaded for one or more elections of a day and one area.

    The area is a state, or for a single election its own kind of area: a
    senatorial district (Senate), a federal constituency (House of
    Representatives) or a state constituency (State House of Assembly).
    ``state_id`` is the area's state. Uploads from before lists by election
    have no ``election_ids`` (they covered every election of the day).

    The file is read in a background job (13,000+ rows): the review (counts,
    conflicts, problems) is worked out there and kept here until an admin
    confirms it or abandons it, or it expires (24 hours). Nothing touches
    assignments until Confirm, which also runs as a job.
    """

    __tablename__ = "agent_list_uploads"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'reading', 'ready', 'confirming', 'confirmed', 'failed', 'abandoned')",
            name="ck_agent_list_uploads_status",
        ),
        Index("ix_agent_list_uploads_day_state", "election_day_id", "state_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    election_day_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("election_days.id", ondelete="RESTRICT"), nullable=False
    )
    state_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("states.id", ondelete="RESTRICT"), nullable=False
    )
    # The elections ticked (ids as text, in the day's order) and the area.
    election_ids: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    area_level: Mapped[str | None] = mapped_column(String(32), nullable=True)
    area_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    uploaded_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued",
                                        server_default="queued")
    # What the job is doing ("Reading the file", "Checking polling units", ...)
    # and how far it is.
    phase: Mapped[str | None] = mapped_column(String(80), nullable=True)
    progress_done: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    progress_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Counts and every row's plan, worked out by the job (see agent_lists.py).
    review: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # Conflict id -> "replace" | "cancel" (also "keep_name" for a name conflict).
    decisions: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb"), nullable=False
    )
    # What Confirm did (counts), once done.
    outcome: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
