"""The situation picture for the Overview, State pages and the Wall screen:
one cached answer per election, area and scope (``app/services/situation.py``)."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_staff
from app.api.v1.elections import require_current_election
from app.models.auth import User
from app.models.election import Election
from app.models.geography import State
from app.services import situation as service

router = APIRouter(tags=["Situation"])


@router.get("/situation")
def situation(
    election_id: uuid.UUID | None = Query(None, alias="election"),
    state: str | None = Query(None, description="A state's code (\"31\") for its State page; none: Nigeria."),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """Everything the Overview (or a State page, or the Wall screen) shows, in
    one answer, cached for a few seconds. Agent-reported figures only; scope
    is enforced (a coordinator sees their own area)."""
    election = db.get(Election, election_id) if election_id else require_current_election(db)
    if election is None:
        raise HTTPException(404, "Election not found")
    state_id = None
    if state:
        state_id = db.scalar(select(State.id).where(State.code == state.strip().zfill(2)))
        if state_id is None:
            raise HTTPException(404, "State not found.")
    try:
        return service.situation(db, user, election, state_id=state_id)
    except service.SituationError as exc:
        raise HTTPException(exc.status_code, exc.message) from None
