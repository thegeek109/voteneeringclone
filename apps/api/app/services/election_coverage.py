import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.election import (
    BoundaryVerificationStatus,
    ElectionConstituency,
    ElectionConstituencyType,
    ElectionConstituencyPollingUnit,
    ElectionCoverage,
)
from app.models.geography import PollingUnit


class ElectionCoverageValidationError(ValueError):
    """Raised when a polling unit is not eligible for an election contest."""


def validate_election_coverage(
    session: Session,
    *,
    election_id: uuid.UUID,
    constituency_id: uuid.UUID,
    polling_unit_id: uuid.UUID,
) -> ElectionCoverage:
    """Validate a covered polling unit against an election contest boundary.

    Only active polling units with an election coverage record and a verified
    constituency membership are eligible. Conflicting or unresolved boundary
    source records must be corrected or verified before this service succeeds.
    """
    polling_unit = session.execute(
        select(PollingUnit.id, PollingUnit.is_active).where(
            PollingUnit.id == polling_unit_id
        )
    ).one_or_none()
    if polling_unit is None:
        raise ElectionCoverageValidationError("Polling unit does not exist.")
    if not polling_unit.is_active:
        raise ElectionCoverageValidationError(
            "Inactive polling units cannot be covered."
        )

    constituency_type = session.scalar(
        select(ElectionConstituency.constituency_type).where(
            ElectionConstituency.id == constituency_id,
            ElectionConstituency.election_id == election_id,
        )
    )
    if constituency_type is None:
        raise ElectionCoverageValidationError(
            "Constituency is not configured for this election."
        )

    membership_status = session.scalar(
        select(ElectionConstituencyPollingUnit.verification_status).where(
            ElectionConstituencyPollingUnit.constituency_id == constituency_id,
            ElectionConstituencyPollingUnit.polling_unit_id == polling_unit_id,
        )
    )
    if membership_status is None:
        raise ElectionCoverageValidationError(
            "Polling unit is not assigned to this election constituency."
        )
    if membership_status is not BoundaryVerificationStatus.VERIFIED:
        raise ElectionCoverageValidationError(
            "Constituency boundary membership is not verified."
        )

    conflicting_constituency = session.scalar(
        select(ElectionConstituency.id)
        .join(
            ElectionConstituencyPollingUnit,
            ElectionConstituencyPollingUnit.constituency_id
            == ElectionConstituency.id,
        )
        .where(
            ElectionConstituency.election_id == election_id,
            ElectionConstituency.constituency_type == constituency_type,
            ElectionConstituencyPollingUnit.polling_unit_id == polling_unit_id,
            ElectionConstituency.id != constituency_id,
        )
        .limit(1)
    )
    if conflicting_constituency is not None:
        raise ElectionCoverageValidationError(
            "Polling unit has a conflicting constituency assignment "
            "at the same contest level."
        )

    coverage = session.scalar(
        select(ElectionCoverage).where(
            ElectionCoverage.election_id == election_id,
            ElectionCoverage.polling_unit_id == polling_unit_id,
        )
    )
    if coverage is None:
        raise ElectionCoverageValidationError(
            "Polling unit is not included in this election's coverage."
        )
    if not coverage.is_expected:
        raise ElectionCoverageValidationError(
            "Polling unit is not expected in this election's coverage."
        )

    return coverage
