"""Staff endpoint for current-election result summaries."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_staff
from app.api.v1.elections import require_current_election
from app.models.auth import User
from app.models.election import Election
from app.services import results_summary as service

router = APIRouter(tags=["Results"])


@router.get("/results/summary")
def results_summary(
    lga: uuid.UUID | None = Query(None), ward: uuid.UUID | None = Query(None),
    election_id: uuid.UUID | None = Query(None, alias="election"),
    senatorial_district: uuid.UUID | None = Query(None),
    federal_constituency: uuid.UUID | None = Query(None),
    state: uuid.UUID | None = Query(None),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    election = db.get(Election, election_id) if election_id else require_current_election(db)
    if election is None:
        raise HTTPException(404, "Election not found")
    try:
        return service.summary(db, user, election, lga_id=lga, ward_id=ward,
                               senatorial_district_id=senatorial_district,
                               federal_constituency_id=federal_constituency, state_id=state)
    except service.SummaryError as exc:
        raise HTTPException(exc.status_code, exc.message) from None
