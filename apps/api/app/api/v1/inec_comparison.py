"""The INEC comparison pages: agent-reported figures against INEC's (IReV),
from Nigeria down to one polling unit (``app/services/inec_comparison.py``).

Staff only, scope enforced on every request (a coordinator sees their own
LGA or ward). Nothing here changes a figure."""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_db, require_staff
from app.api.v1.elections import require_current_election
from app.models.auth import User
from app.models.election import Election
from app.services import inec_comparison as service
from app.services.storage import StorageAdapter, get_storage

router = APIRouter(tags=["INEC comparison"])


def storage() -> StorageAdapter:
    return get_storage()


def _election(db: Session, election_id: uuid.UUID | None) -> Election:
    election = db.get(Election, election_id) if election_id else require_current_election(db)
    if election is None:
        raise HTTPException(404, "Election not found")
    return election


def _fail(exc: service.ComparisonError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


@router.get("/inec-comparison")
def area(
    election_id: uuid.UUID | None = Query(None, alias="election"),
    level: Literal["nigeria", "zone", "state", "senatorial_district", "federal_constituency", "state_constituency",
                   "lga", "ward"] = "nigeria",
    area_id: str | None = Query(None, alias="id", max_length=120, description=(
        "The area's code: NC, 31, 31-plateau-north, 31-jos-north-bassa, 31-12 or 31-12-02.")),
    within: str | None = Query(None, max_length=120, description=(
        "House of Reps: the federal constituency an LGA is opened from (31-jos-north-bassa).")),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """One area on the election's own path (as the result pages): its four
    counts (they add up to its polling units), its children with four counts
    each (polling units, with both totals, below a ward), the areas left out or
    with no election, the votes in the units both sources have, and the
    largest gaps. Cached for a few seconds per election, area and scope."""
    election = _election(db, election_id)
    try:
        answer = service.comparison(db, user, election, level, area_id, within=within)
        check = service.check_state(db, user, election, answer["area"]["level"], answer["area"]["code"])
    except service.ComparisonError as exc:
        raise _fail(exc) from None
    return {**answer, "check": check}


@router.get("/inec-comparison/units/{code}")
def polling_unit(
    code: str, request: Request,
    election_id: uuid.UUID | None = Query(None, alias="election"),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
    store: StorageAdapter = Depends(storage),
):
    """One polling unit: both sets of figures and the difference, the status,
    the agent's photo and INEC's copy (short-lived links, audited), what
    happened, and the previous and next difference in its ward."""
    election = _election(db, election_id)
    try:
        pu = service.find_unit(db, user, election, code)
        out = service.unit(db, user, election, pu, storage=store, ip=client_ip(request))
        out["check"] = service.check_state(db, user, election, "polling_unit", pu.full_code)
    except service.ComparisonError as exc:
        raise _fail(exc) from None
    return out


class CheckIn(BaseModel):
    election_id: uuid.UUID
    scope: Literal["election", "state", "polling_unit"]
    code: str | None = Field(None, max_length=40, description="The state's code (31) or the unit's (31-12-02-006).")


@router.post("/inec-comparison/check")
def check_now(body: CheckIn, request: Request, user: User = Depends(require_staff), db: Session = Depends(get_db)):
    """"Check INEC now" for the election, a state or one unit: queues one
    fetcher pass, or does nothing while the scope was checked in the last two
    minutes, a pass is running, or fetching is paused. Every press is audited."""
    election = _election(db, body.election_id)
    level = {"election": "nigeria", "state": "state", "polling_unit": "polling_unit"}[body.scope]
    if body.scope != "election" and not body.code:
        raise HTTPException(422, "Give the state's or the polling unit's code.")
    try:
        return service.press_check(db, user, election, level, body.code, ip=client_ip(request))
    except service.ComparisonError as exc:
        raise _fail(exc) from None


class ReviewIn(BaseModel):
    election_id: uuid.UUID


@router.post("/inec-comparison/units/{code}/review")
def send_to_review(code: str, body: ReviewIn, request: Request,
                   user: User = Depends(require_staff), db: Session = Depends(get_db)):
    """Send a unit whose figures differ to the review queue. Adds a review item
    only; no figure changes. Pressing again returns the first answer."""
    election = _election(db, body.election_id)
    try:
        pu = service.find_unit(db, user, election, code)
        return service.send_to_review(db, user, election, pu, ip=client_ip(request))
    except service.ComparisonError as exc:
        raise _fail(exc) from None
