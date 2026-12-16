import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ExecTrendPoint(Base):
    """One point of a race's "Lead over the evening" (spec 8.24).

    Written by the ``exec.trend`` job about every 5 minutes while the
    election's day is in progress, one row per race and only when its
    approved figures changed since that race's last row. Approved results
    only, each polling unit once. Append-only (trigger); a TEST election's
    rows go with it when it is deleted (the purge).

    ``election_constituency_id`` is the race's area; None for the
    presidential race (the deployment's state, STATE_CODE).
    """

    __tablename__ = "exec_trend_points"

    __table_args__ = (
        Index("ix_exec_trend_points_race", "election_id", "election_constituency_id", "taken_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    election_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False)
    election_constituency_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("election_constituencies.id", ondelete="RESTRICT"), nullable=True)
    taken_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    # Whose lead this is (the election's "our party" when the point was taken).
    our_party_code: Mapped[str] = mapped_column(String(20), nullable=False)
    our_votes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # The strongest other party then (None: no other tracked party).
    rival_party_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    rival_votes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    approved_units: Mapped[int] = mapped_column(Integer, nullable=False)
    total_units: Mapped[int] = mapped_column(Integer, nullable=False)
