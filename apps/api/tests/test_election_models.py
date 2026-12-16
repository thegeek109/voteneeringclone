from datetime import date, datetime, timezone
import uuid

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models import (
    BoundaryVerificationStatus,
    Candidate,
    CandidateIdentifier,
    Election,
    ElectionCandidate,
    ElectionConstituency,
    ElectionConstituencyPollingUnit,
    ElectionConstituencyType,
    ElectionCoverage,
    ElectionParty,
    ElectionStatus,
    ElectionType,
    PoliticalParty,
    ReportingStage,
    ReportingStageStatus,
)
from app.services.election_coverage import (
    ElectionCoverageValidationError,
    validate_election_coverage,
)


@pytest.fixture
def db_session():
    engine = create_engine("sqlite+pysqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE polling_units ("
            "id CHAR(32) PRIMARY KEY, is_active BOOLEAN NOT NULL DEFAULT 1)"
        )
        # Stand-ins for the tables election areas and days point at.
        for name in ("states", "senatorial_districts", "federal_constituencies",
                     "state_constituencies", "users"):
            connection.exec_driver_sql(f"CREATE TABLE {name} (id CHAR(32) PRIMARY KEY)")
    model_tables = [
        table
        for table in Base.metadata.sorted_tables
        if table.name
        in {
            "election_days",
            "elections",
            "political_parties",
            "candidates",
            "election_parties",
            "election_constituencies",
            "election_candidates",
            "candidate_identifiers",
            "election_constituency_polling_units",
            "election_coverage",
            "election_reporting_stages",
        }
    ]
    Base.metadata.create_all(engine, tables=model_tables)

    with Session(engine) as session:
        yield session

    engine.dispose()


def create_election(
    *,
    name: str = "2027 General Election",
    election_type: ElectionType = ElectionType.GUBERNATORIAL,
) -> Election:
    return Election(
        name=name,
        election_type=election_type,
        election_date=date(2027, 1, 16),
    )


def create_constituency(
    code: str = "GOV-01",
    name: str = "State",
    constituency_type: ElectionConstituencyType = (
        ElectionConstituencyType.GOVERNORSHIP
    ),
) -> ElectionConstituency:
    return ElectionConstituency(
        code=code,
        name=name,
        constituency_type=constituency_type,
    )


def insert_polling_unit(
    db_session: Session,
    *,
    polling_unit_id: uuid.UUID | None = None,
    is_active: bool = True,
) -> uuid.UUID:
    polling_unit_id = polling_unit_id or uuid.uuid4()
    db_session.connection().exec_driver_sql(
        "INSERT INTO polling_units (id, is_active) VALUES (?, ?)",
        (polling_unit_id.hex, is_active),
    )
    return polling_unit_id


def create_verified_membership(
    constituency: ElectionConstituency,
    polling_unit_id: uuid.UUID,
) -> ElectionConstituencyPollingUnit:
    return ElectionConstituencyPollingUnit(
        constituency=constituency,
        polling_unit_id=polling_unit_id,
        source_authority="Election Commission Dataset",
        source_reference="dataset-2026-v1",
        verification_status=BoundaryVerificationStatus.VERIFIED,
        verified_at=datetime(2026, 11, 2, tzinfo=timezone.utc),
    )


def test_election_party_candidate_relationships_and_independent_candidate(
    db_session: Session,
):
    election = create_election()
    party = PoliticalParty(party_code="P01", party_name="Example Party")
    candidate = Candidate(candidate_name="Ada Candidate")
    independent = Candidate(candidate_name="Ife Independent")
    election_party = ElectionParty(party=party, ballot_order=1)
    constituency = create_constituency()
    party_entry = ElectionCandidate(
        candidate=candidate,
        election_party=election_party,
        constituency=constituency,
        ballot_position=1,
    )
    independent_entry = ElectionCandidate(
        candidate=independent,
        constituency=constituency,
        ballot_position=2,
    )
    election.election_parties.append(election_party)
    election.constituencies.append(constituency)
    election.candidates.extend([party_entry, independent_entry])
    db_session.add(election)
    db_session.commit()

    assert election.election_parties[0].party.party_name == "Example Party"
    candidates_by_ballot_position = {
        entry.ballot_position: entry for entry in election.candidates
    }
    assert candidates_by_ballot_position[1].election_party is election_party
    assert candidates_by_ballot_position[2].election_party is None
    assert (
        independent.election_entries[0].candidate.candidate_name
        == "Ife Independent"
    )


def test_ballot_positions_are_unique_per_constituency(db_session: Session):
    election = create_election()
    constituency = create_constituency("SEN-01", "North")
    first = ElectionCandidate(
        election=election,
        constituency=constituency,
        candidate=Candidate(candidate_name="Candidate One"),
        ballot_position=1,
    )
    duplicate_position = ElectionCandidate(
        election=election,
        constituency=constituency,
        candidate=Candidate(candidate_name="Candidate Two"),
        ballot_position=1,
    )
    db_session.add_all([first, duplicate_position])

    with pytest.raises(IntegrityError):
        db_session.commit()


def test_ballot_position_must_be_positive(db_session: Session):
    election = create_election()
    constituency = create_constituency("SEN-01", "North")
    db_session.add(
        ElectionCandidate(
            election=election,
            constituency=constituency,
            candidate=Candidate(candidate_name="Candidate One"),
            ballot_position=0,
        )
    )

    with pytest.raises(IntegrityError):
        db_session.commit()


def test_same_ballot_position_is_allowed_in_different_constituencies(
    db_session: Session,
):
    election = create_election(election_type=ElectionType.SENATORIAL)
    first_constituency = create_constituency("SEN-01", "North")
    second_constituency = create_constituency("SEN-02", "South")
    election.constituencies.extend(
        [first_constituency, second_constituency]
    )
    election.candidates.extend(
        [
            ElectionCandidate(
                constituency=first_constituency,
                candidate=Candidate(candidate_name="Candidate One"),
                ballot_position=1,
            ),
            ElectionCandidate(
                constituency=second_constituency,
                candidate=Candidate(candidate_name="Candidate Two"),
                ballot_position=1,
            ),
        ]
    )
    db_session.add(election)

    db_session.commit()


def test_candidate_party_must_participate_in_the_same_election(
    db_session: Session,
):
    first_election = create_election(name="Election One")
    second_election = create_election(name="Election Two")
    party = PoliticalParty(party_code="P02", party_name="Another Party")
    party_participation = ElectionParty(election=first_election, party=party, ballot_order=1)
    constituency = create_constituency(
        code="GOV-02",
        name="Other State",
    )
    constituency.election = second_election
    entry = ElectionCandidate(
        election=second_election,
        constituency=constituency,
        election_party=party_participation,
        candidate=Candidate(candidate_name="Candidate"),
        ballot_position=1,
    )
    db_session.add_all([entry, party_participation])

    with pytest.raises(IntegrityError):
        db_session.commit()


def test_candidate_constituency_must_belong_to_same_election(
    db_session: Session,
):
    election = create_election(name="Candidate Election")
    other_election = create_election(name="Constituency Election")
    constituency = create_constituency("OTHER-1", "Other Election Contest")
    other_election.constituencies.append(constituency)
    db_session.add(
        ElectionCandidate(
            election=election,
            constituency=constituency,
            candidate=Candidate(candidate_name="Candidate"),
            ballot_position=1,
        )
    )

    with pytest.raises(IntegrityError):
        db_session.commit()


def test_party_master_can_be_reused_across_elections(db_session: Session):
    party = PoliticalParty(party_code="P05", party_name="Reusable Party")
    db_session.add_all(
        [
            ElectionParty(election=create_election(name="Election One"), party=party, ballot_order=1),
            ElectionParty(election=create_election(name="Election Two"), party=party, ballot_order=1),
        ]
    )

    db_session.commit()


def test_election_coverage_is_unique_per_polling_unit(
    db_session: Session,
):
    election = create_election()
    polling_unit_id = insert_polling_unit(db_session)
    db_session.add_all(
        [
            ElectionCoverage(
                election=election,
                polling_unit_id=polling_unit_id,
                reporting_deadline=datetime(
                    2027, 1, 16, 17, tzinfo=timezone.utc
                ),
            ),
            ElectionCoverage(
                election=election,
                polling_unit_id=polling_unit_id,
            ),
        ]
    )

    with pytest.raises(IntegrityError):
        db_session.commit()


def test_reporting_stage_sequence_and_name_are_unique_per_election(
    db_session: Session,
):
    election = create_election()
    db_session.add_all(
        [
            ReportingStage(
                election=election,
                name="Opening",
                sequence_number=1,
            ),
            ReportingStage(
                election=election,
                name="Accreditation",
                sequence_number=1,
            ),
        ]
    )

    with pytest.raises(IntegrityError):
        db_session.commit()


def test_election_type_and_status_have_controlled_values(
    db_session: Session,
):
    election = create_election()
    db_session.add(election)
    db_session.commit()

    assert election.election_type is ElectionType.GUBERNATORIAL
    assert election.status is ElectionStatus.DRAFT


def test_submission_deadlines_use_timezone_aware_columns():
    assert ElectionCoverage.__table__.c.reporting_deadline.type.timezone
    assert ReportingStage.__table__.c.deadline.type.timezone


@pytest.mark.parametrize("load_children", [False, True])
def test_deleting_party_participation_deletes_entries_not_candidates(
    db_session: Session,
    load_children: bool,
):
    election = create_election()
    party = PoliticalParty(party_code="P03", party_name="Party Three")
    candidate = Candidate(candidate_name="Party Candidate")
    participation = ElectionParty(election=election, party=party, ballot_order=1)
    constituency = create_constituency()
    entry = ElectionCandidate(
        election=election,
        constituency=constituency,
        candidate=candidate,
        election_party=participation,
        ballot_position=1,
    )
    election.constituencies.append(constituency)
    election.candidates.append(entry)
    db_session.add_all([participation, entry])
    db_session.commit()
    entry_id = entry.id
    candidate_id = candidate.id

    if load_children:
        assert participation.candidates == [entry]
    else:
        db_session.expire(participation, ["candidates"])

    db_session.delete(participation)
    db_session.commit()

    assert db_session.get(Candidate, candidate_id) is candidate
    assert db_session.get(ElectionCandidate, entry_id) is None


@pytest.mark.parametrize("load_children", [False, True])
def test_deleting_constituency_deletes_candidate_entries(
    db_session: Session,
    load_children: bool,
):
    election = create_election()
    constituency = create_constituency()
    candidate = Candidate(candidate_name="Contest Candidate")
    entry = ElectionCandidate(
        election=election,
        constituency=constituency,
        candidate=candidate,
        ballot_position=1,
    )
    election.constituencies.append(constituency)
    election.candidates.append(entry)
    db_session.add(entry)
    db_session.commit()
    entry_id = entry.id
    candidate_id = candidate.id

    if load_children:
        assert constituency.candidates == [entry]
    else:
        db_session.expire(constituency, ["candidates"])

    db_session.delete(constituency)
    db_session.commit()

    assert db_session.get(Candidate, candidate_id) is candidate
    assert db_session.get(ElectionCandidate, entry_id) is None


def test_polling_unit_can_belong_to_multiple_constituencies(
    db_session: Session,
):
    election = create_election(election_type=ElectionType.SENATORIAL)
    polling_unit_id = insert_polling_unit(db_session)
    north = create_constituency(
        "SEN-N",
        "Northern District",
        ElectionConstituencyType.SENATORIAL,
    )
    south = create_constituency(
        "FED-N",
        "Federal District",
        ElectionConstituencyType.FEDERAL_CONSTITUENCY,
    )
    election.constituencies.extend([north, south])
    north_membership = create_verified_membership(north, polling_unit_id)
    south_membership = create_verified_membership(south, polling_unit_id)
    db_session.add_all([north_membership, south_membership])
    db_session.commit()

    assert len(north.polling_unit_memberships) == 1
    assert len(south.polling_unit_memberships) == 1


def test_duplicate_constituency_polling_unit_membership_is_rejected(
    db_session: Session,
):
    election = create_election()
    constituency = create_constituency()
    polling_unit_id = insert_polling_unit(db_session)
    election.constituencies.append(constituency)
    db_session.add_all(
        [
            create_verified_membership(constituency, polling_unit_id),
            create_verified_membership(constituency, polling_unit_id),
        ]
    )

    with pytest.raises(IntegrityError):
        db_session.commit()


def test_boundary_provenance_is_retained(db_session: Session):
    election = create_election()
    constituency = create_constituency()
    polling_unit_id = insert_polling_unit(db_session)
    election.constituencies.append(constituency)
    membership = create_verified_membership(constituency, polling_unit_id)
    db_session.add(membership)
    db_session.commit()
    db_session.refresh(membership)

    assert membership.source_authority == "Election Commission Dataset"
    assert membership.source_reference == "dataset-2026-v1"
    assert membership.imported_at is not None
    assert membership.verification_status is BoundaryVerificationStatus.VERIFIED
    assert membership.verified_at.replace(tzinfo=timezone.utc) == datetime(
        2026, 11, 2, tzinfo=timezone.utc
    )


def test_candidate_external_identifier_unique_per_source(
    db_session: Session,
):
    candidate = Candidate(candidate_name="Candidate One")
    db_session.add_all(
        [
            CandidateIdentifier(
                candidate=candidate,
                source="official-register",
                external_id="123",
            ),
            CandidateIdentifier(
                candidate=Candidate(candidate_name="Candidate Two"),
                source="official-register",
                external_id="123",
            ),
        ]
    )

    with pytest.raises(IntegrityError):
        db_session.commit()


def test_candidate_external_identifier_can_repeat_across_sources(
    db_session: Session,
):
    candidate_one = Candidate(candidate_name="Candidate One")
    candidate_two = Candidate(candidate_name="Candidate Two")
    db_session.add_all(
        [
            CandidateIdentifier(
                candidate=candidate_one,
                source="source-one",
                external_id="123",
            ),
            CandidateIdentifier(
                candidate=candidate_two,
                source="source-two",
                external_id="123",
            ),
        ]
    )

    db_session.commit()


def test_candidate_names_are_not_unique(db_session: Session):
    db_session.add_all(
        [
            Candidate(candidate_name="Same Name"),
            Candidate(candidate_name="Same Name"),
        ]
    )

    db_session.commit()


def test_party_can_have_at_most_one_candidate_per_constituency(
    db_session: Session,
):
    election = create_election()
    constituency = create_constituency()
    party = PoliticalParty(party_code="P04", party_name="Party Four")
    participation = ElectionParty(election=election, party=party, ballot_order=1)
    election.constituencies.append(constituency)
    election.election_parties.append(participation)
    db_session.add_all(
        [
            ElectionCandidate(
                election=election,
                constituency=constituency,
                election_party=participation,
                candidate=Candidate(candidate_name="Candidate One"),
                ballot_position=1,
            ),
            ElectionCandidate(
                election=election,
                constituency=constituency,
                election_party=participation,
                candidate=Candidate(candidate_name="Candidate Two"),
                ballot_position=2,
            ),
        ]
    )

    with pytest.raises(IntegrityError):
        db_session.commit()


def test_multiple_independent_candidates_are_allowed(db_session: Session):
    election = create_election()
    constituency = create_constituency()
    election.constituencies.append(constituency)
    db_session.add_all(
        [
            ElectionCandidate(
                election=election,
                constituency=constituency,
                candidate=Candidate(candidate_name="Independent One"),
                ballot_position=1,
            ),
            ElectionCandidate(
                election=election,
                constituency=constituency,
                candidate=Candidate(candidate_name="Independent Two"),
                ballot_position=2,
            ),
        ]
    )

    db_session.commit()


def test_candidate_cannot_participate_in_multiple_constituencies_same_election(
    db_session: Session,
):
    election = create_election()
    candidate = Candidate(candidate_name="One Candidate")
    first_constituency = create_constituency("CON-1", "First")
    second_constituency = create_constituency("CON-2", "Second")
    election.constituencies.extend([first_constituency, second_constituency])
    db_session.add_all(
        [
            ElectionCandidate(
                election=election,
                constituency=first_constituency,
                candidate=candidate,
                ballot_position=1,
            ),
            ElectionCandidate(
                election=election,
                constituency=second_constituency,
                candidate=candidate,
                ballot_position=1,
            ),
        ]
    )

    with pytest.raises(IntegrityError):
        db_session.commit()


def test_candidate_can_participate_in_different_elections(
    db_session: Session,
):
    candidate = Candidate(candidate_name="Returning Candidate")
    first_election = create_election(name="Election One")
    second_election = create_election(name="Election Two")
    first_constituency = create_constituency("CON-1", "First")
    second_constituency = create_constituency("CON-2", "Second")
    first_election.constituencies.append(first_constituency)
    second_election.constituencies.append(second_constituency)
    db_session.add_all(
        [
            ElectionCandidate(
                election=first_election,
                constituency=first_constituency,
                candidate=candidate,
                ballot_position=1,
            ),
            ElectionCandidate(
                election=second_election,
                constituency=second_constituency,
                candidate=candidate,
                ballot_position=1,
            ),
        ]
    )

    db_session.commit()


def test_inactive_polling_unit_coverage_is_rejected_by_service(
    db_session: Session,
):
    election = create_election()
    constituency = create_constituency()
    polling_unit_id = insert_polling_unit(db_session, is_active=False)
    election.constituencies.append(constituency)
    db_session.add_all(
        [
            create_verified_membership(constituency, polling_unit_id),
            ElectionCoverage(
                election=election,
                polling_unit_id=polling_unit_id,
            ),
        ]
    )
    db_session.commit()

    with pytest.raises(
        ElectionCoverageValidationError,
        match="Inactive polling units",
    ):
        validate_election_coverage(
            db_session,
            election_id=election.id,
            constituency_id=constituency.id,
            polling_unit_id=polling_unit_id,
        )


def test_coverage_service_requires_verified_contest_membership(
    db_session: Session,
):
    election = create_election()
    constituency = create_constituency()
    polling_unit_id = insert_polling_unit(db_session)
    election.constituencies.append(constituency)
    db_session.add_all(
        [
            ElectionConstituencyPollingUnit(
                constituency=constituency,
                polling_unit_id=polling_unit_id,
                source_authority="Unreviewed source",
            ),
            ElectionCoverage(
                election=election,
                polling_unit_id=polling_unit_id,
            ),
        ]
    )
    db_session.commit()

    with pytest.raises(
        ElectionCoverageValidationError,
        match="not verified",
    ):
        validate_election_coverage(
            db_session,
            election_id=election.id,
            constituency_id=constituency.id,
            polling_unit_id=polling_unit_id,
        )


def test_coverage_service_accepts_active_verified_membership(
    db_session: Session,
):
    election = create_election()
    constituency = create_constituency()
    polling_unit_id = insert_polling_unit(db_session)
    election.constituencies.append(constituency)
    coverage = ElectionCoverage(
        election=election,
        polling_unit_id=polling_unit_id,
    )
    db_session.add_all(
        [
            create_verified_membership(constituency, polling_unit_id),
            coverage,
        ]
    )
    db_session.commit()

    assert (
        validate_election_coverage(
            db_session,
            election_id=election.id,
            constituency_id=constituency.id,
            polling_unit_id=polling_unit_id,
        )
        is coverage
    )


def test_coverage_service_rejects_conflicting_same_level_assignments(
    db_session: Session,
):
    election = create_election()
    constituency = create_constituency("GOV-01", "First Contest")
    conflicting_constituency = create_constituency(
        "GOV-02",
        "Conflicting Contest",
    )
    polling_unit_id = insert_polling_unit(db_session)
    election.constituencies.extend(
        [constituency, conflicting_constituency]
    )
    db_session.add_all(
        [
            create_verified_membership(constituency, polling_unit_id),
            create_verified_membership(
                conflicting_constituency,
                polling_unit_id,
            ),
            ElectionCoverage(
                election=election,
                polling_unit_id=polling_unit_id,
            ),
        ]
    )
    db_session.commit()

    with pytest.raises(
        ElectionCoverageValidationError,
        match="conflicting constituency assignment",
    ):
        validate_election_coverage(
            db_session,
            election_id=election.id,
            constituency_id=constituency.id,
            polling_unit_id=polling_unit_id,
        )


def test_coverage_service_rejects_non_expected_polling_unit(
    db_session: Session,
):
    election = create_election()
    constituency = create_constituency()
    polling_unit_id = insert_polling_unit(db_session)
    election.constituencies.append(constituency)
    db_session.add_all(
        [
            create_verified_membership(constituency, polling_unit_id),
            ElectionCoverage(
                election=election,
                polling_unit_id=polling_unit_id,
                is_expected=False,
            ),
        ]
    )
    db_session.commit()

    with pytest.raises(
        ElectionCoverageValidationError,
        match="not expected",
    ):
        validate_election_coverage(
            db_session,
            election_id=election.id,
            constituency_id=constituency.id,
            polling_unit_id=polling_unit_id,
        )


def test_reporting_stage_rejects_naive_deadline():
    stage = ReportingStage(name="Opening", sequence_number=1)

    with pytest.raises(ValueError, match="timezone-aware"):
        stage.deadline = datetime(2027, 1, 16, 8)


def test_reporting_stage_lifecycle_statuses_are_supported(
    db_session: Session,
):
    election = create_election()
    stages = [
        ReportingStage(
            election=election,
            name=f"Stage {status.value}",
            sequence_number=index,
            status=status,
        )
        for index, status in enumerate(ReportingStageStatus, start=1)
    ]
    db_session.add_all(stages)
    db_session.commit()

    assert [stage.status for stage in election.reporting_stages] == list(
        ReportingStageStatus
    )


def test_party_candidate_index_compiles_as_postgresql_partial_index():
    index = next(
        index
        for index in ElectionCandidate.__table__.indexes
        if index.name == "uq_election_candidates_party_per_constituency"
    )

    ddl = str(CreateIndex(index).compile(dialect=postgresql.dialect()))

    assert "CREATE UNIQUE INDEX" in ddl
    assert "WHERE election_party_id IS NOT NULL" in ddl


def test_election_domain_is_registered_and_compiles_for_postgresql():
    expected_tables = {
        "elections",
        "political_parties",
        "candidates",
        "candidate_identifiers",
        "election_parties",
        "election_constituencies",
        "election_constituency_polling_units",
        "election_candidates",
        "election_coverage",
        "election_reporting_stages",
    }

    assert expected_tables <= Base.metadata.tables.keys()
    for table in Base.metadata.sorted_tables:
        str(CreateTable(table).compile(dialect=postgresql.dialect()))
