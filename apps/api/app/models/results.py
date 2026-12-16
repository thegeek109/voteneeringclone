"""Polling-unit results, as reported by our agents (never official figures).

``results`` has one row per polling unit per election and points at its
latest version. ``result_versions`` is append-only: a correction adds a
version; figures, photo and sender of a version are never changed (a
database trigger refuses it) and versions are never deleted. Only the
status and the check findings of a version can change (re-checks when OCR
arrives later; review actions in a later step), always with an audit entry.
"""

import uuid
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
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
from app.models.auth import _enum

if TYPE_CHECKING:
    from app.models.agents import AgentAssignment
    from app.models.auth import User
    from app.models.evidence import EvidencePhoto
    from app.models.geography import PollingUnit
    from app.models.ocr import ExtractedResult


# A version with at least one legal red flag (spec 4, items 9-11). The review
# queue filters with exactly this text so PostgreSQL uses the partial index.
RED_FLAG_PREDICATE = """findings @> '[{"kind": "red_flag"}]'::jsonb"""


class ResultStatus(str, Enum):
    # "Not reported" is a polling unit with no result row.
    AWAITING_CHECK = "awaiting_check"  # all checks pass; no reviewer has looked yet
    FLAGGED = "flagged"  # a check failed or something needs a human
    CHECKED = "checked"  # a coordinator/admin reviewed it against the photo
    REJECTED = "rejected"  # set aside with a reason; kept, excluded from totals


class VersionSource(str, Enum):
    AGENT = "agent"  # sent from the agent's phone
    ROOM_CORRECTION = "room_correction"  # saved by the situation room (review queue), with a reason


class Result(Base):
    __tablename__ = "results"

    __table_args__ = (
        UniqueConstraint("election_id", "polling_unit_id", name="uq_results_election_pu"),
        Index("ix_results_published", "election_id",
              postgresql_where=text("published_version_id IS NOT NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False
    )
    polling_unit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # The latest version (highest version_number). Set in the same
    # transaction that adds the version.
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("result_versions.id", ondelete="RESTRICT", use_alter=True,
                   name="fk_results_current_version"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # The approved version shown on the public live site (spec 8.21). The
    # result is published only while this is its current version and that
    # version is Checked; a new version unpublishes it by itself, reopen and
    # reject clear it. Audited (result.published / result.unpublished).
    published_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("result_versions.id", ondelete="SET NULL", use_alter=True,
                   name="fk_results_published_version"),
        nullable=True,
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_results_published_by"), nullable=True
    )

    polling_unit: Mapped["PollingUnit"] = relationship()
    current_version: Mapped["ResultVersion | None"] = relationship(
        foreign_keys=[current_version_id], post_update=True
    )
    published_version: Mapped["ResultVersion | None"] = relationship(
        foreign_keys=[published_version_id], post_update=True, viewonly=True
    )
    versions: Mapped[list["ResultVersion"]] = relationship(
        back_populates="result",
        foreign_keys="ResultVersion.result_id",
        order_by="ResultVersion.version_number",
    )


class ResultVersion(Base):
    __tablename__ = "result_versions"

    __table_args__ = (
        UniqueConstraint("result_id", "version_number", name="uq_result_versions_number"),
        CheckConstraint("version_number >= 1", name="ck_result_versions_number_positive"),
        CheckConstraint("source IN ('agent', 'room_correction')", name="ck_result_versions_source"),
        CheckConstraint(
            "(version_number = 1) = (change_reason IS NULL)",
            name="ck_result_versions_reason_on_corrections",
        ),
        Index("ix_result_versions_sn", "election_id", "sn_normalised"),
        Index("ix_result_versions_fingerprint", "election_id", "figures_fingerprint"),
        Index("ix_result_versions_photo", "photo_id"),
        # The review queue: one election's current versions by status, oldest first.
        Index("ix_result_versions_queue", "election_id", "status", "received_at"),
        # "Red flags only" in the review queue.
        Index(
            "ix_result_versions_red_flags", "election_id", "received_at",
            postgresql_where=text(RED_FLAG_PREDICATE),
        ),
        # "New findings since check" in the review queue.
        Index(
            "ix_result_versions_new_findings", "election_id",
            postgresql_where=text("new_findings_since_review <> '[]'::jsonb"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    result_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("results.id", ondelete="RESTRICT"), nullable=False
    )
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    # Made on the phone; the same for every retry of this submission.
    idempotency_key: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, unique=True)
    # SHA-256 of the request as sent, so a reused key with different content
    # is refused instead of silently returning the first version.
    request_sha256: Mapped[str] = mapped_column(String(64), nullable=False)

    submitted_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_assignments.id", ondelete="RESTRICT"), nullable=False
    )
    # Accepted only because the agent held the PU at capture time (audited).
    on_ended_assignment: Mapped[bool] = mapped_column(Boolean, nullable=False)

    # The agent-confirmed figures: {"fields": {key: n}, "parties": {code: n},
    # "party_order": [code, ...]} in screen order from the election setup.
    # Never OCR values (those stay in extracted_results).
    figures: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    sn: Mapped[str | None] = mapped_column(String(30), nullable=True)
    sn_normalised: Mapped[str | None] = mapped_column(String(30), nullable=True)
    figures_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)

    photo_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("evidence_photos.id", ondelete="RESTRICT"), nullable=True
    )
    # The capture time the assignment rule used: the photo's, or the phone's
    # time at submission when there is no photo. Phone clock, as reported.
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    client_submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    change_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Who made these figures: the agent's phone, or the situation room
    # (submitted_by is then the staff user and change_reason their reason).
    source: Mapped[str] = mapped_column(
        String(20), nullable=False, default=VersionSource.AGENT.value,
        server_default=text("'agent'"),
    )

    # Check results (list of Finding.as_dict()) and the OCR reading they used.
    findings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    extracted_result_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("extracted_results.id", ondelete="RESTRICT"), nullable=True
    )
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    status: Mapped[ResultStatus] = mapped_column(
        _enum(ResultStatus, "result_status_enum"), nullable=False
    )
    # Set by review actions (later step). While null, re-checks may move the
    # status between awaiting_check and flagged.
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Codes of findings a re-check added after the reviewer acted (OCR read
    # the photo later, a matching result arrived). The status stays as the
    # reviewer left it; the review queue lists these. Cleared by the next
    # review of the whole result, or one code at a time by a flag decision.
    new_findings_since_review: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )

    result: Mapped["Result"] = relationship(back_populates="versions", foreign_keys=[result_id])
    submitted_by: Mapped["User"] = relationship(foreign_keys=[submitted_by_id])
    assignment: Mapped["AgentAssignment"] = relationship()
    photo: Mapped["EvidencePhoto | None"] = relationship()
    extracted_result: Mapped["ExtractedResult | None"] = relationship()


class ReviewAction(str, Enum):
    CHECKED = "checked"  # compared with the photo; shown as "Confirmed" on dashboards
    REJECTED = "rejected"  # set aside with a reason; left out of totals
    REOPEN = "reopen"  # undo Checked or Rejected; the status follows the checks again
    FINDING_FINE = "finding_fine"  # one flag looked at: fine
    FINDING_ESCALATE = "finding_escalate"  # one flag looked at: needs escalation


FINDING_ACTIONS = (ReviewAction.FINDING_FINE, ReviewAction.FINDING_ESCALATE)


class ResultReview(Base):
    """One reviewer action on one result version. Append-only (a database
    trigger refuses edits and deletes). Reviewers never change figures."""

    __tablename__ = "result_reviews"

    __table_args__ = (
        Index("ix_result_reviews_result", "result_id", "created_at"),
        Index("ix_result_reviews_version", "version_id"),
        CheckConstraint(
            "(action IN ('finding_fine', 'finding_escalate')) = (finding_code IS NOT NULL)",
            name="ck_result_reviews_finding_code",
        ),
        CheckConstraint(
            "action NOT IN ('rejected', 'reopen', 'finding_escalate') OR note IS NOT NULL",
            name="ck_result_reviews_reason",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    result_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("results.id", ondelete="RESTRICT"), nullable=False
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("result_versions.id", ondelete="RESTRICT"), nullable=False
    )
    action: Mapped[ReviewAction] = mapped_column(
        _enum(ReviewAction, "result_review_action_enum"), nullable=False
    )
    finding_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # The reason (reject, reopen) or the reviewer's note.
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    status_before: Mapped[str] = mapped_column(String(20), nullable=False)
    status_after: Mapped[str] = mapped_column(String(20), nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    actor: Mapped["User"] = relationship()
