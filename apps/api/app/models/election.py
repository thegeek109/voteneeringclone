import uuid
from datetime import date, datetime
from enum import Enum
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    ForeignKeyConstraint,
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
from sqlalchemy.orm import Mapped, foreign, mapped_column, relationship, validates

from app.db.base import Base
from app.models.geography import TimestampMixin

if TYPE_CHECKING:
    from app.models.geography import PollingUnit


class ElectionType(str, Enum):
    PRESIDENTIAL = "PRESIDENTIAL"
    GUBERNATORIAL = "GUBERNATORIAL"
    SENATORIAL = "SENATORIAL"
    HOUSE_OF_REPRESENTATIVES = "HOUSE_OF_REPRESENTATIVES"
    STATE_ASSEMBLY = "STATE_ASSEMBLY"
    LOCAL_GOVERNMENT = "LOCAL_GOVERNMENT"
    OTHER = "OTHER"


class ElectionStatus(str, Enum):
    DRAFT = "DRAFT"
    SCHEDULED = "SCHEDULED"
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class ElectionPartyStatus(str, Enum):
    ACTIVE = "ACTIVE"
    WITHDRAWN = "WITHDRAWN"


class ElectionCandidateStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    WITHDRAWN = "WITHDRAWN"


class ElectionConstituencyType(str, Enum):
    PRESIDENTIAL = "PRESIDENTIAL"
    GOVERNORSHIP = "GOVERNORSHIP"
    SENATORIAL = "SENATORIAL"
    FEDERAL_CONSTITUENCY = "FEDERAL_CONSTITUENCY"
    STATE_CONSTITUENCY = "STATE_CONSTITUENCY"
    LOCAL_GOVERNMENT = "LOCAL_GOVERNMENT"
    OTHER = "OTHER"


class BoundaryVerificationStatus(str, Enum):
    UNVERIFIED = "UNVERIFIED"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"


class ReportingStageStatus(str, Enum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    SKIPPED = "SKIPPED"
    CLOSED = "CLOSED"


def _require_aware_datetime(
    value: datetime | None,
    field_name: str,
) -> datetime | None:
    if value is not None and (
        value.tzinfo is None or value.utcoffset() is None
    ):
        raise ValueError(f"{field_name} must be timezone-aware.")
    return value


class ElectionDay(TimestampMixin, Base):
    """A day on which several elections are held (e.g. Presidential, Senate and
    House of Representatives on Sat 16 Jan 2027).

    The agent's day runs from ``starts_at`` (check-in opens) to ``ends_at``
    (results close, e.g. next day 12:00 Lagos), not by calendar date: check-in,
    status taps and the list of today's forms work across midnight. The day
    holds the party list (ballot order); each election keeps its tracked
    parties. Elections with no day (older rehearsals) keep the date rules.
    """

    __tablename__ = "election_days"
    __table_args__ = (
        CheckConstraint("length(trim(name)) > 0", name="ck_election_days_name_not_empty"),
        CheckConstraint("starts_at < ends_at", name="ck_election_days_window"),
        CheckConstraint("late_at >= starts_at AND late_at <= ends_at", name="ck_election_days_late_in_window"),
        UniqueConstraint("name", "day_date", name="uq_election_days_name_date"),
        Index("uq_election_days_one_current", "is_current", unique=True, postgresql_where=text("is_current")),
        # A test day is never the room's default (migration d1f3a5c7e9b2).
        CheckConstraint("NOT (is_test AND is_current)", name="ck_election_days_test_not_current"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid())
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    day_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    late_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    # A test day (rehearsal with synthetic data): set when created, never
    # changed (database trigger). Its date and window never meet a real day's,
    # it is never current, and its elections are never counted with real ones.
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)

    elections: Mapped[list["Election"]] = relationship(back_populates="election_day")
    parties: Mapped[list["ElectionDayParty"]] = relationship(
        back_populates="election_day", cascade="all, delete-orphan", passive_deletes=True,
        order_by="ElectionDayParty.ballot_order",
    )


class ElectionDayParty(TimestampMixin, Base):
    """A registered party on the day's ballots, in ballot order."""

    __tablename__ = "election_day_parties"
    __table_args__ = (
        UniqueConstraint("election_day_id", "party_id", name="uq_election_day_parties_day_party"),
        UniqueConstraint("election_day_id", "ballot_order", name="uq_election_day_parties_day_order"),
        CheckConstraint("ballot_order >= 1", name="ck_election_day_parties_order_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid())
    election_day_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("election_days.id", ondelete="CASCADE"), nullable=False)
    party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("political_parties.id", ondelete="RESTRICT"), nullable=False, index=True)
    ballot_order: Mapped[int] = mapped_column(Integer, nullable=False)

    election_day: Mapped["ElectionDay"] = relationship(back_populates="parties")
    party: Mapped["PoliticalParty"] = relationship()


class Election(TimestampMixin, Base):
    __tablename__ = "elections"

    __table_args__ = (
        CheckConstraint(
            "NOT (is_current AND archived_at IS NOT NULL)",
            name="ck_elections_current_not_archived",
        ),
        CheckConstraint(
            "length(trim(name)) > 0",
            name="ck_elections_name_not_empty",
        ),
        # Test elections are never the room's default (migration d1f3a5c7e9b2).
        CheckConstraint("NOT (is_test AND is_current)", name="ck_elections_test_not_current"),
        # The audited "Fetch from IReV for this test election" tick: test elections only.
        CheckConstraint("irev_test_allowed_at IS NULL OR is_test", name="ck_elections_irev_test_only_test"),
        # A test election is never on the public live site (migration b9d1f3a5c7e0).
        CheckConstraint("NOT (is_test AND live_published_at IS NOT NULL)", name="ck_elections_live_not_test"),
        Index(
            "ix_elections_status_election_date",
            "status",
            "election_date",
        ),
        # At most one election is "current": the one agents submit results to.
        Index(
            "uq_elections_one_current",
            "is_current",
            unique=True,
            postgresql_where=text("is_current"),
            sqlite_where=text("is_current"),
        ),
        # One election of each type on a day.
        Index(
            "uq_elections_day_type",
            "election_day_id",
            "election_type",
            unique=True,
            postgresql_where=text("election_day_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # The day it is held on (None: an older election that follows its date).
    election_day_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("election_days.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    # INEC's number of seats (e.g. 109 senators, 1,019 assembly seats); shown
    # beside the areas actually set up when they differ. None: national.
    seats_official: Mapped[int | None] = mapped_column(Integer, nullable=True)
    election_type: Mapped[ElectionType] = mapped_column(
        SAEnum(
            ElectionType,
            name="election_type_enum",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
            values_callable=lambda enum_type: [
                member.value for member in enum_type
            ],
        ),
        nullable=False,
    )
    election_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[ElectionStatus] = mapped_column(
        SAEnum(
            ElectionStatus,
            name="election_status_enum",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
            values_callable=lambda enum_type: [
                member.value for member in enum_type
            ],
        ),
        default=ElectionStatus.DRAFT,
        server_default=text("'DRAFT'"),
        nullable=False,
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_current: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    # A test election: same as its day's flag, set when created and never
    # changed (database trigger). Never counted with real elections, never
    # current, offered only to the agents on its own list.
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    # A test election is never fetched from INEC's IReV unless an admin ticks
    # "Fetch from IReV for this test election" (audited); None: not ticked.
    irev_test_allowed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    irev_test_allowed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_elections_irev_test_allowed_by_id_users"), nullable=True)
    # Archived by an admin: hidden from the room's pickers, no forms for
    # agents; everything sent for it stays (app.services.elections.archive_election).
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_elections_archived_by_id_users"), nullable=True)
    # Published on the public live site by a super admin (spec 8.20,
    # app.services.live_site); None: not published. Never for a TEST
    # election (ck_elections_live_not_test, migration b9d1f3a5c7e0).
    live_published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    live_published_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_elections_live_published_by_id_users"), nullable=True)
    # Thresholds and options, validated by app.services.elections.ElectionSettings.
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB().with_variant(JSON(), "sqlite"),
        default=dict,
        server_default=text("'{}'"),
        nullable=False,
    )

    election_day: Mapped["ElectionDay | None"] = relationship(back_populates="elections")
    election_parties: Mapped[list["ElectionParty"]] = relationship(
        back_populates="election",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ElectionParty.ballot_order",
    )
    constituencies: Mapped[list["ElectionConstituency"]] = relationship(
        back_populates="election",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    candidates: Mapped[list["ElectionCandidate"]] = relationship(
        back_populates="election",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    coverage: Mapped[list["ElectionCoverage"]] = relationship(
        back_populates="election",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    reporting_stages: Mapped[list["ReportingStage"]] = relationship(
        back_populates="election",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ReportingStage.sequence_number",
    )


class PoliticalParty(TimestampMixin, Base):
    __tablename__ = "political_parties"

    __table_args__ = (
        CheckConstraint(
            "length(trim(party_code)) > 0",
            name="ck_political_parties_code_not_empty",
        ),
        CheckConstraint(
            "length(trim(party_name)) > 0",
            name="ck_political_parties_name_not_empty",
        ),
        # "OTHERS" is the combined "All other parties" figure on a result.
        CheckConstraint(
            "upper(party_code) <> 'OTHERS'",
            name="ck_political_parties_code_not_others",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    party_code: Mapped[str] = mapped_column(
        String(20),
        unique=True,
        nullable=False,
    )
    party_name: Mapped[str] = mapped_column(String(200), nullable=False)
    abbreviation: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )
    logo_reference: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )

    election_participations: Mapped[list["ElectionParty"]] = relationship(
        back_populates="party",
        passive_deletes=True,
    )


class Candidate(TimestampMixin, Base):
    __tablename__ = "candidates"

    __table_args__ = (
        CheckConstraint(
            "length(trim(candidate_name)) > 0",
            name="ck_candidates_name_not_empty",
        ),
        Index("ix_candidates_candidate_name", "candidate_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    candidate_name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )

    election_entries: Mapped[list["ElectionCandidate"]] = relationship(
        back_populates="candidate",
        passive_deletes=True,
    )
    external_identifiers: Mapped[list["CandidateIdentifier"]] = relationship(
        back_populates="candidate",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class CandidateIdentifier(TimestampMixin, Base):
    __tablename__ = "candidate_identifiers"

    __table_args__ = (
        UniqueConstraint(
            "source",
            "external_id",
            name="uq_candidate_identifiers_source_external_id",
        ),
        CheckConstraint(
            "length(trim(source)) > 0",
            name="ck_candidate_identifiers_source_not_empty",
        ),
        CheckConstraint(
            "length(trim(external_id)) > 0",
            name="ck_candidate_identifiers_external_id_not_empty",
        ),
        Index("ix_candidate_identifiers_candidate_id", "candidate_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"),
        nullable=False,
    )
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    external_id: Mapped[str] = mapped_column(String(200), nullable=False)

    candidate: Mapped["Candidate"] = relationship(
        back_populates="external_identifiers",
    )


class ElectionParty(TimestampMixin, Base):
    __tablename__ = "election_parties"

    __table_args__ = (
        UniqueConstraint(
            "election_id",
            "party_id",
            name="uq_election_parties_election_party",
        ),
        UniqueConstraint(
            "election_id",
            "id",
            name="uq_election_parties_election_id_id",
        ),
        UniqueConstraint(
            "election_id",
            "ballot_order",
            name="uq_election_parties_election_ballot_order",
        ),
        CheckConstraint(
            "ballot_order >= 1",
            name="ck_election_parties_ballot_order_positive",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="CASCADE"),
        nullable=False,
    )
    party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("political_parties.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status: Mapped[ElectionPartyStatus] = mapped_column(
        SAEnum(
            ElectionPartyStatus,
            name="election_party_status_enum",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
            values_callable=lambda enum_type: [
                member.value for member in enum_type
            ],
        ),
        default=ElectionPartyStatus.ACTIVE,
        server_default=text("'ACTIVE'"),
        nullable=False,
    )
    # Position on the ballot paper and Form EC8A (1 = first row).
    ballot_order: Mapped[int] = mapped_column(Integer, nullable=False)
    # Captured and shown on its own; all other parties are one combined figure.
    is_tracked: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )

    election: Mapped["Election"] = relationship(
        back_populates="election_parties",
    )
    party: Mapped["PoliticalParty"] = relationship(
        back_populates="election_participations",
    )
    candidates: Mapped[list["ElectionCandidate"]] = relationship(
        back_populates="election_party",
        primaryjoin=lambda: (
            ElectionParty.id == foreign(ElectionCandidate.election_party_id)
        ),
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ElectionConstituency(TimestampMixin, Base):
    __tablename__ = "election_constituencies"

    __table_args__ = (
        UniqueConstraint(
            "election_id",
            "code",
            name="uq_election_constituencies_election_code",
        ),
        UniqueConstraint(
            "election_id",
            "id",
            name="uq_election_constituencies_election_id_id",
        ),
        CheckConstraint(
            "length(trim(code)) > 0",
            name="ck_election_constituencies_code_not_empty",
        ),
        CheckConstraint(
            "length(trim(name)) > 0",
            name="ck_election_constituencies_name_not_empty",
        ),
        CheckConstraint(
            "(left_out_at IS NULL) = (left_out_reason IS NULL)",
            name="ck_election_constituencies_left_out_reason",
        ),
        CheckConstraint(
            "candidate_count IS NULL OR candidate_count >= 0",
            name="ck_election_constituencies_candidate_count",
        ),
        Index("ix_election_constituencies_state", "election_id", "state_id"),
        Index("ix_election_constituencies_district", "election_id", "senatorial_district_id"),
        Index("ix_election_constituencies_federal", "election_id", "federal_constituency_id"),
        Index("ix_election_constituencies_assembly", "election_id", "state_constituency_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="CASCADE"),
        nullable=False,
    )
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    constituency_type: Mapped[ElectionConstituencyType] = mapped_column(
        SAEnum(
            ElectionConstituencyType,
            name="election_constituency_type_enum",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
            values_callable=lambda enum_type: [
                member.value for member in enum_type
            ],
        ),
        nullable=False,
    )
    # The national area this contest is for (none for the presidential
    # election: the whole country). One of these, by constituency_type.
    state_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("states.id", ondelete="RESTRICT"), nullable=True)
    senatorial_district_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("senatorial_districts.id", ondelete="RESTRICT"), nullable=True)
    federal_constituency_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("federal_constituencies.id", ondelete="RESTRICT"), nullable=True)
    state_constituency_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("state_constituencies.id", ondelete="RESTRICT"), nullable=True)
    # Left out of this election (e.g. INEC postponed it): its polling units
    # do not get the form. Audited, with the reason.
    left_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    left_out_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    left_out_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    # No election here on this day at all (e.g. an off-cycle governorship
    # state, or the FCT): listed so it is not silently missing; never a seat.
    not_contested_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # How many candidates stand here (for the results cards: "15 candidates").
    candidate_count: Mapped[int | None] = mapped_column(Integer, nullable=True)

    election: Mapped["Election"] = relationship(
        back_populates="constituencies",
    )
    candidates: Mapped[list["ElectionCandidate"]] = relationship(
        back_populates="constituency",
        primaryjoin=lambda: (
            ElectionConstituency.id
            == foreign(ElectionCandidate.election_constituency_id)
        ),
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    polling_unit_memberships: Mapped[
        list["ElectionConstituencyPollingUnit"]
    ] = relationship(
        back_populates="constituency",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ElectionCandidate(TimestampMixin, Base):
    __tablename__ = "election_candidates"

    __table_args__ = (
        ForeignKeyConstraint(
            ["election_id", "election_constituency_id"],
            [
                "election_constituencies.election_id",
                "election_constituencies.id",
            ],
            ondelete="CASCADE",
            name="fk_election_candidates_election_constituency",
        ),
        ForeignKeyConstraint(
            ["election_id", "election_party_id"],
            ["election_parties.election_id", "election_parties.id"],
            ondelete="CASCADE",
            name="fk_election_candidates_election_party",
        ),
        UniqueConstraint(
            "election_id",
            "candidate_id",
            name="uq_election_candidates_election_candidate",
        ),
        UniqueConstraint(
            "election_constituency_id",
            "ballot_position",
            name="uq_election_candidates_constituency_position",
        ),
        CheckConstraint(
            "ballot_position > 0",
            name="ck_election_candidates_position_positive",
        ),
        Index(
            "uq_election_candidates_party_per_constituency",
            "election_constituency_id",
            "election_party_id",
            unique=True,
            postgresql_where=text("election_party_id IS NOT NULL"),
            sqlite_where=text("election_party_id IS NOT NULL"),
        ),
        Index("ix_election_candidates_candidate_id", "candidate_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="CASCADE"),
        nullable=False,
    )
    election_constituency_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        nullable=False,
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidates.id", ondelete="RESTRICT"),
        nullable=False,
    )
    election_party_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        nullable=True,
    )
    ballot_position: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[ElectionCandidateStatus] = mapped_column(
        SAEnum(
            ElectionCandidateStatus,
            name="election_candidate_status_enum",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
            values_callable=lambda enum_type: [
                member.value for member in enum_type
            ],
        ),
        default=ElectionCandidateStatus.PENDING,
        server_default=text("'PENDING'"),
        nullable=False,
    )

    election: Mapped["Election"] = relationship(
        back_populates="candidates",
    )
    constituency: Mapped["ElectionConstituency"] = relationship(
        back_populates="candidates",
        primaryjoin=lambda: (
            ElectionConstituency.id
            == foreign(ElectionCandidate.election_constituency_id)
        ),
    )
    candidate: Mapped["Candidate"] = relationship(
        back_populates="election_entries",
    )
    election_party: Mapped["ElectionParty | None"] = relationship(
        back_populates="candidates",
        primaryjoin=lambda: (
            ElectionParty.id == foreign(ElectionCandidate.election_party_id)
        ),
    )


class ElectionConstituencyPollingUnit(TimestampMixin, Base):
    __tablename__ = "election_constituency_polling_units"

    __table_args__ = (
        UniqueConstraint(
            "constituency_id",
            "polling_unit_id",
            name="uq_constituency_polling_units_constituency_polling_unit",
        ),
        CheckConstraint(
            "source_authority IS NULL OR length(trim(source_authority)) > 0",
            name="ck_constituency_polling_units_authority_not_empty",
        ),
        CheckConstraint(
            "source_reference IS NULL OR length(trim(source_reference)) > 0",
            name="ck_constituency_polling_units_reference_not_empty",
        ),
        CheckConstraint(
            "(verification_status = 'VERIFIED' "
            "AND verified_at IS NOT NULL "
            "AND source_authority IS NOT NULL "
            "AND length(trim(source_authority)) > 0) "
            "OR (verification_status <> 'VERIFIED' AND verified_at IS NULL)",
            name="ck_constituency_polling_units_verification_provenance",
        ),
        Index(
            "ix_constituency_polling_units_polling_unit",
            "polling_unit_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    constituency_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("election_constituencies.id", ondelete="CASCADE"),
        nullable=False,
    )
    polling_unit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_authority: Mapped[str | None] = mapped_column(
        String(200),
        nullable=True,
    )
    source_reference: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    verification_status: Mapped[BoundaryVerificationStatus] = mapped_column(
        SAEnum(
            BoundaryVerificationStatus,
            name="boundary_verification_status_enum",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
            values_callable=lambda enum_type: [
                member.value for member in enum_type
            ],
        ),
        default=BoundaryVerificationStatus.UNVERIFIED,
        server_default=text("'UNVERIFIED'"),
        nullable=False,
    )
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    constituency: Mapped["ElectionConstituency"] = relationship(
        back_populates="polling_unit_memberships",
    )
    polling_unit: Mapped["PollingUnit"] = relationship(
        back_populates="constituency_memberships",
    )


class ElectionCoverage(TimestampMixin, Base):
    __tablename__ = "election_coverage"

    __table_args__ = (
        UniqueConstraint(
            "election_id",
            "polling_unit_id",
            name="uq_election_coverage_election_polling_unit",
        ),
        Index("ix_election_coverage_polling_unit_id", "polling_unit_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="CASCADE"),
        nullable=False,
    )
    polling_unit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("polling_units.id", ondelete="RESTRICT"),
        nullable=False,
    )
    reporting_deadline: Mapped[datetime | None] = mapped_column(
        # PostgreSQL stores timezone-aware values normalized to UTC.
        DateTime(timezone=True),
        nullable=True,
    )
    is_expected: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )

    election: Mapped["Election"] = relationship(back_populates="coverage")
    polling_unit: Mapped["PollingUnit"] = relationship(
        back_populates="election_coverages",
    )

    @validates("reporting_deadline")
    def validate_reporting_deadline(
        self,
        _key: str,
        value: datetime | None,
    ) -> datetime | None:
        return _require_aware_datetime(value, "reporting_deadline")


class ReportingStage(TimestampMixin, Base):
    __tablename__ = "election_reporting_stages"

    __table_args__ = (
        UniqueConstraint(
            "election_id",
            "sequence_number",
            name="uq_reporting_stages_election_sequence",
        ),
        UniqueConstraint(
            "election_id",
            "name",
            name="uq_reporting_stages_election_name",
        ),
        CheckConstraint(
            "length(trim(name)) > 0",
            name="ck_reporting_stages_name_not_empty",
        ),
        CheckConstraint(
            "sequence_number > 0",
            name="ck_reporting_stages_sequence_positive",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("elections.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    deadline: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    status: Mapped[ReportingStageStatus] = mapped_column(
        SAEnum(
            ReportingStageStatus,
            name="reporting_stage_status_enum",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
            values_callable=lambda enum_type: [
                member.value for member in enum_type
            ],
        ),
        default=ReportingStageStatus.ACTIVE,
        server_default=text("'ACTIVE'"),
        nullable=False,
    )
    is_mandatory: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )

    election: Mapped["Election"] = relationship(
        back_populates="reporting_stages",
    )

    @validates("deadline")
    def validate_deadline(
        self,
        _key: str,
        value: datetime | None,
    ) -> datetime | None:
        return _require_aware_datetime(value, "deadline")


class ElectionTombstone(Base):
    """A permanent record of a deleted election or election day (migration
    f3b5d7e9a1c4). Written only by the database's purge functions; never
    deleted; only the file-removal columns change (database trigger)."""

    __tablename__ = "election_tombstones"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4,
                                          server_default=func.gen_random_uuid())
    kind: Mapped[str] = mapped_column(String(10), nullable=False)  # election | day
    election_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    election_day_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    election_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    election_date: Mapped[date] = mapped_column(Date, nullable=False)
    is_test: Mapped[bool] = mapped_column(Boolean, nullable=False)
    elections: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    deleted_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    storage_keys: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    files_removed: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    files_failed: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    files_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
