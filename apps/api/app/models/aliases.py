import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

ALIAS_MAX = 80


class AgentAlias(Base):
    """Another name an agent is known by ("Mama Ngozi"), for voice and typed
    calling (spec 8.22). Added and removed by admins, super admins and
    coordinators within their area (audited agent.alias_added /
    agent.alias_removed). Never shown on the live site or to executives.

    The alias is stored trimmed, 1-80 characters; one agent never has the
    same alias twice, whatever the letter case (unique index on lower()).
    """

    __tablename__ = "agent_aliases"

    __table_args__ = (
        CheckConstraint("char_length(alias) BETWEEN 1 AND 80 AND alias = btrim(alias)", name="ck_agent_aliases_alias"),
        Index("uq_agent_aliases_agent_alias", "agent_id", text("lower(alias)"), unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    alias: Mapped[str] = mapped_column(String(ALIAS_MAX), nullable=False)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
