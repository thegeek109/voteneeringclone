"""INEC IReV comparison: INEC's published EC8A images, what was read from
them, the system's comparison with our agents' results, and escalations to
the legal team.

Nothing here ever changes an agent's figures. IReV readings are kept apart
from agent figures and from the OCR of agent photos, exactly as OCR is.
Documents (what we stored), readings, explanations and escalation history
are append-only; a database trigger refuses edits and deletes.
"""

import uuid
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Sequence,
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
    from app.models.auth import User
    from app.models.geography import PollingUnit


class IrevDocumentStatus(str, Enum):
    STORED = "stored"  # our copy is stored; this is the document the comparison uses
    SUPERSEDED = "superseded"  # INEC published a different image later; we kept this one too


class IrevDocument(Base):
    """One EC8A image INEC published on IReV for a polling unit, with our own
    stored copy (INEC may replace theirs). Never deleted; only ``status``
    changes, when a newer image for the same unit is found."""

    __tablename__ = "irev_documents"

    __table_args__ = (
        # The same image found twice is one document.
        UniqueConstraint("election_id", "polling_unit_id", "sha256", name="uq_irev_documents_image"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_irev_documents_sha256_hex"),
        CheckConstraint("size_bytes > 0", name="ck_irev_documents_size_positive"),
        Index("ix_irev_documents_pu", "election_id", "polling_unit_id", "found_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False
    )
    polling_unit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"), nullable=False
    )
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    # When INEC says it uploaded the image, if IReV shows it.
    inec_uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # When we found it.
    found_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Our copy: irev/{election}/{pu_code}/{document_id}.{ext}, never overwritten.
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    content_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[IrevDocumentStatus] = mapped_column(
        _enum(IrevDocumentStatus, "irev_document_status_enum"), nullable=False,
        default=IrevDocumentStatus.STORED, server_default=IrevDocumentStatus.STORED.value,
    )
    # Loaded from a file for testing (load-irev), not fetched from IReV.
    is_test_data: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    polling_unit: Mapped["PollingUnit"] = relationship()


class IrevReadingSource(str, Enum):
    OCR = "ocr"  # read by the OCR model
    TYPED = "typed"  # typed by a member of staff from the image


class IrevReading(Base):
    """The figures read from one IReV image, in the same shape as agent
    figures: {"fields": {key: n}, "parties": {code: n}, "party_order": [...]}.
    A value that could not be read is null. ``unsure`` lists keys the reader
    was not sure of (field keys, ``party:<CODE>``, ``table_total``, ``sn``).
    Many per document; the latest (highest reading_number) counts."""

    __tablename__ = "irev_readings"

    __table_args__ = (
        UniqueConstraint("document_id", "reading_number", name="uq_irev_readings_number"),
        CheckConstraint("reading_number >= 1", name="ck_irev_readings_number_positive"),
        CheckConstraint(
            "(source = 'ocr') = (model IS NOT NULL) AND (source = 'typed') = (typed_by_id IS NOT NULL)",
            name="ck_irev_readings_source",
        ),
        Index("ix_irev_readings_pu", "election_id", "polling_unit_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("irev_documents.id", ondelete="RESTRICT"), nullable=False
    )
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False
    )
    polling_unit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"), nullable=False
    )
    reading_number: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[IrevReadingSource] = mapped_column(
        _enum(IrevReadingSource, "irev_reading_source_enum"), nullable=False
    )
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    typed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    figures: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    table_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sn: Mapped[str | None] = mapped_column(String(30), nullable=True)
    unsure: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    # What the provider returned (OCR), kept for the evidence pack.
    raw: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_test_data: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    typed_by: Mapped["User | None"] = relationship()


class ComparisonStatus(str, Enum):
    NOT_ON_IREV = "not_on_irev"  # our agent sent; INEC has not published this unit
    NO_AGENT_RESULT = "no_agent_result"  # on IReV; no current agent result
    READING_IREV = "reading_irev"  # INEC's image is stored; its first reading has not arrived
    IREV_UNCLEAR = "irev_unclear"  # a compared value is missing or unsure in the reading
    LEADER_CHANGES = "leader_changes"  # the party in front differs
    DIFFERS = "differs"  # any line or the S/N differs
    MATCH = "match"


# Statuses a person should look at (unless explained).
ATTENTION_STATUSES = (
    ComparisonStatus.LEADER_CHANGES, ComparisonStatus.DIFFERS, ComparisonStatus.IREV_UNCLEAR,
)


class InecComparison(Base):
    """The system's comparison for one polling unit in one election, kept up
    to date whenever either side changes. Never set by hand: the only person
    input is an explanation (inec_explanations), which counts only while both
    sides are what was explained."""

    __tablename__ = "inec_comparisons"

    __table_args__ = (
        UniqueConstraint("election_id", "polling_unit_id", name="uq_inec_comparisons_pu"),
        Index("ix_inec_comparisons_list", "election_id", "status", "max_difference"),
        Index("ix_inec_comparisons_figures", "election_id", "figures_status", "figures_gap"),
        CheckConstraint("figures_status IN ('match', 'differs', 'waiting', 'no_agent')",
                        name="ck_inec_comparisons_figures_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False
    )
    polling_unit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[ComparisonStatus] = mapped_column(
        _enum(ComparisonStatus, "inec_comparison_status_enum"), nullable=False
    )
    # What was compared: the agent's current version (not a rejected one)
    # and the latest reading of the latest IReV document.
    result_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("result_versions.id", ondelete="RESTRICT"), nullable=True
    )
    irev_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("irev_documents.id", ondelete="RESTRICT"), nullable=True
    )
    irev_reading_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("irev_readings.id", ondelete="RESTRICT"), nullable=True
    )
    # Every compared line: [{key, label, agent, irev, differs, unsure}].
    lines: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    # Number of lines that differ, and the largest difference (for sorting).
    differing_lines: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    max_difference: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    leader_agent: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    leader_irev: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    # The INEC comparison pages' status, on the party figures and the total
    # valid votes only (inec.figures_status): match, differs, waiting (agent
    # result, INEC's figures not posted or not read in full) or no_agent.
    figures_status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="no_agent")
    # The largest difference on those lines (0 unless they differ).
    figures_gap: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # The explanation that still applies (same version and reading), if any.
    explanation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("inec_explanations.id", ondelete="RESTRICT", use_alter=True,
                   name="fk_inec_comparisons_explanation"),
        nullable=True,
    )
    is_test_data: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    polling_unit: Mapped["PollingUnit"] = relationship()
    explanation: Mapped["InecExplanation | None"] = relationship(foreign_keys=[explanation_id])


class InecExplanation(Base):
    """A reviewer's explanation of a difference ("agent misread LP"). Applies
    only to the exact pair it was given for: if the agent sends a correction
    or IReV is read again, it no longer counts. Append-only."""

    __tablename__ = "inec_explanations"

    __table_args__ = (
        CheckConstraint("length(trim(reason)) > 0", name="ck_inec_explanations_reason"),
        Index("ix_inec_explanations_pu", "election_id", "polling_unit_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False
    )
    polling_unit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"), nullable=False
    )
    result_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("result_versions.id", ondelete="RESTRICT"), nullable=True
    )
    irev_reading_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("irev_readings.id", ondelete="RESTRICT"), nullable=True
    )
    irev_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("irev_documents.id", ondelete="RESTRICT"), nullable=True
    )
    status_at_time: Mapped[str] = mapped_column(String(30), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    actor: Mapped["User"] = relationship()


class EscalationUrgency(str, Enum):
    ACT_NOW = "act_now"  # before collation; top of the legal desk
    FOR_RECORD = "for_record"  # keep for review or a petition


class EscalationStatus(str, Enum):
    NEW = "new"
    SEEN = "seen"
    HANDLING = "handling"
    CLOSED = "closed"


escalation_case_seq = Sequence("escalation_case_seq", metadata=Base.metadata)


class Escalation(Base):
    """A polling unit sent to the legal team. Case number ESC-0001 onwards.
    Never deleted; every status change is kept in escalation_events."""

    __tablename__ = "escalations"

    __table_args__ = (
        CheckConstraint("length(trim(reason)) > 0", name="ck_escalations_reason"),
        CheckConstraint(
            "status <> 'closed' OR (closing_note IS NOT NULL AND length(trim(closing_note)) > 0)",
            name="ck_escalations_closing_note",
        ),
        CheckConstraint(
            "status <> 'handling' OR handled_by_id IS NOT NULL", name="ck_escalations_handler"
        ),
        Index("ix_escalations_list", "election_id", "status", "urgency"),
        Index("ix_escalations_pu", "election_id", "polling_unit_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    case_number: Mapped[int] = mapped_column(
        Integer, escalation_case_seq, nullable=False, unique=True,
        server_default=escalation_case_seq.next_value(),
    )
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), nullable=False
    )
    polling_unit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"), nullable=False
    )
    urgency: Mapped[EscalationUrgency] = mapped_column(
        _enum(EscalationUrgency, "escalation_urgency_enum"), nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    # The comparison as it stood when escalated (status and summary).
    comparison_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    comparison_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    status: Mapped[EscalationStatus] = mapped_column(
        _enum(EscalationStatus, "escalation_status_enum"), nullable=False,
        default=EscalationStatus.NEW, server_default=EscalationStatus.NEW.value,
    )
    handled_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    closing_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Sent from an incident ("Send to legal desk"), else None.
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("incidents.id", ondelete="RESTRICT"), nullable=True, index=True
    )

    polling_unit: Mapped["PollingUnit"] = relationship()
    created_by: Mapped["User"] = relationship(foreign_keys=[created_by_id])
    handled_by: Mapped["User | None"] = relationship(foreign_keys=[handled_by_id])
    events: Mapped[list["EscalationEvent"]] = relationship(
        back_populates="escalation", order_by="EscalationEvent.created_at"
    )

    @property
    def case_ref(self) -> str:
        return f"ESC-{self.case_number:04d}"


class EscalationEvent(Base):
    """One step in an escalation's history: created, or a status change.
    Append-only."""

    __tablename__ = "escalation_events"

    __table_args__ = (Index("ix_escalation_events_case", "escalation_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    escalation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("escalations.id", ondelete="RESTRICT"), nullable=False
    )
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)  # None: created
    to_status: Mapped[str] = mapped_column(String(20), nullable=False)
    handled_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    escalation: Mapped["Escalation"] = relationship(back_populates="events")
    actor: Mapped["User"] = relationship(foreign_keys=[actor_id])
    handled_by: Mapped["User | None"] = relationship(foreign_keys=[handled_by_id])


class IrevSource(Base):
    """Which IReV election one of our elections is, set by an admin (never
    guessed), and how the fetcher is doing with it: the health panel reads
    this row. One per election."""

    __tablename__ = "irev_sources"

    __table_args__ = (
        CheckConstraint("irev_election_id ~ '^[0-9a-f]{24}$'", name="ck_irev_sources_election_id"),
    )

    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), primary_key=True
    )
    # IReV's id for the election (24 hex characters, from its address).
    irev_election_id: Mapped[str] = mapped_column(String(24), nullable=False)
    # IReV's own name for it, recorded on first contact, for the admin to check.
    irev_election_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    set_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    set_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # The last cycle.
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_cycle_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reachable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    wards_checked: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # Polling units with an agent result in those wards, and how many of them
    # INEC has published a form for.
    pus_with_result: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    pus_published: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    documents_fetched: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    requests_made: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # The admin's pause switch, separate from IReV's own block-pause above.
    paused_by_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    admin_paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    admin_paused_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_irev_sources_admin_paused_by"), nullable=True
    )
    admin_pause_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # "Check INEC now": {scope key: when a press was last accepted}, for the cooldown.
    manual_checks: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # After a 429, a 403 or a challenge page: no request until then, and why.
    paused_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pause_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class IrevWard(Base):
    """Which IReV ward one of our wards is, for one election (matched once by
    state, LGA and ward code, then kept). ``irev_ward_id`` None: IReV does
    not list it."""

    __tablename__ = "irev_wards"

    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), primary_key=True
    )
    ward_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("wards.id", ondelete="RESTRICT"), primary_key=True)
    irev_lga_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    irev_ward_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    matched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # When the fetcher last read this ward's list (oldest first each cycle).
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IrevPosting(Base):
    """A form INEC has posted on IReV for one polling unit, seen while reading
    its ward's list, whether or not we fetched the image (images are fetched
    only for watch states and units with an agent result). The latest address
    and upload time win."""

    __tablename__ = "irev_postings"

    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="RESTRICT"), primary_key=True
    )
    polling_unit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"), primary_key=True
    )
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    inec_uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The address whose image we hold (fetched, or the same bytes as one we hold).
    fetched_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
