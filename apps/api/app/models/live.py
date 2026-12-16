"""The public live site's snapshot (spec 8.20, app.services.live_site).

The public pages read only these rows, never the results or IReV tables. The
``live.build`` job rewrites them about every minute for each published
election, writing only pages whose content changed.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, LargeBinary, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class LivePage(Base):
    """One public page's data as JSON bytes: an area, a ward, a polling unit
    of a published election (``election_id``), or the site's index (no
    election)."""

    __tablename__ = "live_pages"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    election_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("elections.id", ondelete="CASCADE"), nullable=True, index=False)
    body: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    etag: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class LiveSnapshot(Base):
    """When a published election's pages were last built."""

    __tablename__ = "live_snapshots"

    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="CASCADE"), primary_key=True)
    built_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    build_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    units: Mapped[int] = mapped_column(Integer, nullable=False)
    pages: Mapped[int] = mapped_column(Integer, nullable=False)
    pages_written: Mapped[int] = mapped_column(Integer, nullable=False)
