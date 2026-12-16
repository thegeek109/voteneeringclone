"""What OCR read from an EC8A photo.

Kept apart from anything the agent enters: OCR never overwrites agent
figures, never approves and never publishes. Rows are never updated.
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.evidence import EvidencePhoto


def _json(default: str = "'{}'::jsonb"):
    return mapped_column(JSONB, server_default=text(default), nullable=False)


class ExtractedResult(Base):
    __tablename__ = "extracted_results"

    __table_args__ = (
        # One reading per photo per model: a repeated job cannot add a second.
        UniqueConstraint("photo_id", "model", "model_version", name="uq_extracted_results_photo_model"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    photo_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_photos.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False
    )
    polling_unit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"), nullable=False
    )
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    model_version: Mapped[str] = mapped_column(String(100), nullable=False)
    # Exactly what the provider returned, kept for the evidence pack.
    raw: Mapped[dict[str, Any]] = _json()
    # {"fields": {key: n}, "parties": {code: n}, "party_order": [code, ...]}.
    # party_order is the screen order (tracked parties in ballot order, then
    # OTHERS = the other rows added up); JSONB itself does not keep key order.
    # A value OCR could not read is null.
    figures: Mapped[dict[str, Any]] = _json()
    table_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    party_words: Mapped[dict[str, Any]] = _json()
    # Header as printed on the sheet.
    pu_code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    sn: Mapped[str | None] = mapped_column(String(30), nullable=True)
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Keys OCR was unsure of, and the other readings it considered.
    unsure: Mapped[list[str]] = _json("'[]'::jsonb")
    alternatives: Mapped[dict[str, Any]] = _json()
    # "187 or 181? With 187 the totals add up." Shown to the agent only.
    suggestions: Mapped[list[dict[str, Any]]] = _json("'[]'::jsonb")
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    photo: Mapped["EvidencePhoto"] = relationship()
