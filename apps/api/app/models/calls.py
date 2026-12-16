import uuid
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.auth import User
    from app.models.geography import PollingUnit


class CallOutcome(str, Enum):
    REACHED = "reached"
    NO_ANSWER = "no_answer"
    SWITCHED_OFF = "switched_off"
    BUSY = "busy"
    WRONG_NUMBER = "wrong_number"


class CallChannel(str, Enum):
    # The room opened the phone's dialler (tel: link); the caller says how it went.
    PHONE_LINK = "phone_link"
    # Later: a calling provider (e.g. Africa's Talking) places the call and
    # fills in provider_ref, duration and the outcome.
    PROVIDER = "provider"


class AgentCall(Base):
    """A call from the situation room to an agent.

    Started when the caller presses Call; the outcome (one of CallOutcome, or
    none: "No outcome recorded") is set once and never changed. Nothing from
    the agent's phone is stored, and never a PIN. The database refuses deletes
    and edits to what the call was started with (trigger).
    """

    __tablename__ = "agent_calls"

    __table_args__ = (
        CheckConstraint(
            "outcome IS NULL OR outcome IN "
            "('reached', 'no_answer', 'switched_off', 'busy', 'wrong_number')",
            name="ck_agent_calls_outcome",
        ),
        CheckConstraint("(outcome IS NULL) = (outcome_at IS NULL)", name="ck_agent_calls_outcome_at"),
        CheckConstraint("note IS NULL OR outcome IS NOT NULL", name="ck_agent_calls_note_with_outcome"),
        CheckConstraint("channel IN ('phone_link', 'provider')", name="ck_agent_calls_channel"),
        Index("ix_agent_calls_agent_started", "agent_id", text("started_at DESC")),
        Index("ix_agent_calls_pu_started", "polling_unit_id", text("started_at DESC")),
        Index("ix_agent_calls_reached", "agent_id", "started_at",
              postgresql_where=text("outcome = 'reached'")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    caller_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # The agent's polling unit when the call started (null if unassigned).
    polling_unit_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"), nullable=True
    )
    # The current election when the call started (null if none).
    election_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), nullable=True
    )
    # The number dialled, so a later change of number does not rewrite history.
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    channel: Mapped[str] = mapped_column(
        String(20), nullable=False, default=CallChannel.PHONE_LINK.value,
        server_default=CallChannel.PHONE_LINK.value,
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    outcome: Mapped[str | None] = mapped_column(String(20), nullable=True)
    note: Mapped[str | None] = mapped_column(String(280), nullable=True)
    outcome_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # For a calling provider later; empty for phone-link calls.
    provider_ref: Mapped[str | None] = mapped_column(String(100), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)

    agent: Mapped["User"] = relationship(foreign_keys=[agent_id])
    caller: Mapped["User"] = relationship(foreign_keys=[caller_id])
    polling_unit: Mapped["PollingUnit | None"] = relationship()
