import uuid
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.auth import User
    from app.models.election import Election
    from app.models.geography import PollingUnit


class SheetWarningOutcome(str, Enum):
    # The agent pressed "Retake photo".
    RETOOK = "retook"
    # "This is the right sheet, send it": the result arrives Flagged.
    SENT_ANYWAY = "sent_anyway"
    # The agent left the screen without choosing.
    LEFT = "left"


SHEET_WARNING_OUTCOMES = tuple(o.value for o in SheetWarningOutcome)


class SheetWarning(Base):
    """A "wrong sheet?" warning shown on an agent's phone before Send (spec 8.23).

    The phone makes the id when it shows the warning and sends it through its
    outbox, so a retry never makes a second row. What the sheet looked like is
    worked out on the server from the photo's reading; the message is the one
    the phone showed. The outcome is set once. The database refuses deletes
    (outside the election purge) and changes to anything but a first outcome
    (trigger).
    """

    __tablename__ = "sheet_warnings"

    __table_args__ = (
        CheckConstraint(
            "outcome IS NULL OR outcome IN ('retook', 'sent_anyway', 'left')",
            name="ck_sheet_warnings_outcome",
        ),
        CheckConstraint("(outcome IS NULL) = (outcome_at IS NULL)", name="ck_sheet_warnings_outcome_at"),
        Index("ix_sheet_warnings_election_shown", "election_id", text("received_at DESC")),
        Index("ix_sheet_warnings_pu", "polling_unit_id"),
        Index("ix_sheet_warnings_agent", "agent_id"),
    )

    # Made on the phone when the warning is shown.
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    election_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False)
    polling_unit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"), nullable=False
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    photo_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_photos.id", ondelete="RESTRICT"), nullable=False
    )
    # Phone clock when the warning appeared (kept as reported) and server time it arrived.
    shown_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    # The election type it was sent as, and what the server's reading of the
    # sheet's header says: {"types": [...], "pu_code": "...", "codes": [...], ...}.
    sent_as: Mapped[str | None] = mapped_column(String(30), nullable=True)
    sheet: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    # The words the agent saw.
    message: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str | None] = mapped_column(String(20), nullable=True)
    outcome_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    agent: Mapped["User"] = relationship(foreign_keys=[agent_id])
    election: Mapped["Election"] = relationship()
    polling_unit: Mapped["PollingUnit"] = relationship()
