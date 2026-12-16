"""Wrong sheet at upload (spec 8.23): the phone records the warnings it showed;
the room lists them on "Wrong uploads"."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_db, require_pu_agent, require_staff
from app.api.v1.elections import election_or_today
from app.api.v1.schemas import AgentRef, PollingUnitRef
from app.models.auth import User
from app.models.sheet_warnings import SHEET_WARNING_OUTCOMES, SheetWarning
from app.services import sheet_warnings as service
from app.services.elections import lagos_text
from app.services.sheet_header import TYPE_LABELS

router = APIRouter(tags=["sheet warnings"])

MAX_PAGE_SIZE = 200


def _fail(exc: service.SheetWarningError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


class SheetWarningIn(BaseModel):
    id: uuid.UUID = Field(description="Made on the phone when the warning was shown; the same on every retry.")
    photo_id: uuid.UUID
    election_id: uuid.UUID
    shown_at: AwareDatetime = Field(description="Phone clock when the warning appeared.")
    message: str = Field(min_length=1, max_length=4000, description="The words the agent saw.")
    outcome: str | None = Field(None, description="retook | sent_anyway | left; none while it is on screen.")
    outcome_at: AwareDatetime | None = Field(None, description="Phone clock of the choice.")


class SheetWarningRecordedOut(BaseModel):
    id: uuid.UUID
    outcome: str | None


@router.post("/me/sheet-warnings", response_model=SheetWarningRecordedOut, status_code=status.HTTP_201_CREATED)
def record_sheet_warning(
    body: SheetWarningIn, request: Request, response: Response,
    user: User = Depends(require_pu_agent), db: Session = Depends(get_db),
):
    """A "wrong sheet?" warning the phone showed before Send, and what the agent
    did. Repeats return the same warning (200); the first outcome stays."""
    if body.outcome is not None and body.outcome not in SHEET_WARNING_OUTCOMES:
        raise HTTPException(422, "Unknown outcome.")
    try:
        got = service.record(
            db, user, warning_id=body.id, photo_id=body.photo_id, election_id=body.election_id,
            shown_at=body.shown_at, message=body.message, outcome=body.outcome, outcome_at=body.outcome_at,
            ip=client_ip(request),
        )
    except service.SheetWarningError as exc:
        raise _fail(exc) from None
    if not got.created:
        response.status_code = status.HTTP_200_OK
    return SheetWarningRecordedOut(id=got.warning.id, outcome=got.warning.outcome)


class WrongUploadOut(BaseModel):
    id: uuid.UUID
    shown_at: datetime  # phone clock
    received_at: datetime
    received_at_text: str
    agent: AgentRef  # phone for the call button; the screen shows the last 4 digits
    polling_unit: PollingUnitRef
    # The election it was being sent as, and what the sheet looked like.
    sent_as: str | None
    looked_like: str
    looks_like: list[str]
    sheet_pu_code: str | None
    message: str
    outcome: str | None
    outcome_label: str
    outcome_at: datetime | None

    @classmethod
    def of(cls, w: SheetWarning) -> "WrongUploadOut":
        sheet = w.sheet or {}
        return cls(
            id=w.id, shown_at=w.shown_at, received_at=w.received_at,
            received_at_text=lagos_text(w.received_at, with_date=True),
            agent=AgentRef.of(w.agent), polling_unit=PollingUnitRef.of(w.polling_unit),
            sent_as=TYPE_LABELS.get(w.sent_as or ""), looked_like=service.summary_of(sheet),
            looks_like=list(sheet.get("looks_like") or []), sheet_pu_code=sheet.get("sheet_pu_code"),
            message=w.message, outcome=w.outcome, outcome_label=service.OUTCOME_LABELS[w.outcome],
            outcome_at=w.outcome_at,
        )


class LgaOptionOut(BaseModel):
    id: uuid.UUID
    name: str


class WrongUploadsOut(BaseModel):
    election_id: uuid.UUID
    # In scope, for the election and the LGA filter (not the outcome filter):
    # total, retook, sent_anyway, left, none.
    counts: dict[str, int]
    # After every filter; ``items`` is one page of them.
    count: int
    page: int
    page_size: int
    lgas: list[LgaOptionOut]
    items: list[WrongUploadOut]


@router.get("/sheet-warnings", response_model=WrongUploadsOut)
def wrong_uploads(
    election_id: uuid.UUID | None = Query(None, alias="election"),
    lga_id: uuid.UUID | None = Query(None, alias="lga"),
    outcome: str | None = Query(None, description="retook | sent_anyway | left | none"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=MAX_PAGE_SIZE),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """Every "wrong sheet?" warning shown to agents for the election
    (?election=<id>; today's election if left out, else the current one),
    within the reader's scope, newest first."""
    if outcome is not None and outcome not in (*SHEET_WARNING_OUTCOMES, "none"):
        raise HTTPException(422, "Unknown outcome.")
    election = election_or_today(db, election_id)
    got = service.listing(db, user, election, lga_id=lga_id, outcome=outcome, page=page, page_size=page_size)
    count = got.counts.get(outcome, 0) if outcome else got.total
    return WrongUploadsOut(
        election_id=election.id, counts={"total": got.total, **got.counts}, count=count, page=page,
        page_size=page_size,
        lgas=[LgaOptionOut(id=lga.id, name=lga.name) for lga in service.lgas_in_scope(db, user, election)],
        items=[WrongUploadOut.of(w) for w in got.rows],
    )
