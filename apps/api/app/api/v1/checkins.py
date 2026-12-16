"""Agent check-in on arrival and status taps; arrival counts and lists for
staff in scope (spec 8.1).

Times are UTC in the JSON; the ``*_text`` fields are Nigeria time for people.
"""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_db, require_pu_agent, require_staff
from app.api.v1.elections import NO_ELECTION, election_or_today
from app.api.v1.schemas import AgentRef, PollingUnitRef
from app.models.auth import User
from app.models.checkins import STATUS_KIND_LABELS, CheckIn, StatusKind, StatusUpdate
from app.services import checkins as service
from app.services.elections import agent_day_election, lagos_text, settings_of, todays_election

router = APIRouter(tags=["Check-in"])


NO_ELECTION_TODAY = (
    "There is no election today. Check-in opens on election day at your polling unit."
)
DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 500


def require_agent_day_election_for_check_in(db: Session, user: User):
    """For showing the agent's state: the election held now on the agent's
    day; before the day, the next day's, so its opening time can be shown."""
    election = agent_day_election(db, agent_id=user.id)
    if election is None:
        raise HTTPException(404, NO_ELECTION)
    return election


def require_todays_election(db: Session):
    """For pressing check-in or a status tap: only on an election date."""
    election = todays_election(db)
    if election is None:
        raise HTTPException(409, NO_ELECTION_TODAY)
    return election


NO_ELECTION_HERE = "Your polling unit has no election now. Call the situation room if you think it should."


def require_agent_election_now(db: Session, user: User):
    """For an agent's check-in or status tap: an election held now (within an
    election day's window, across midnight) that covers their polling unit;
    the current election if it is one of them."""
    from app.services.agents import agent_day
    from app.services.elections import agent_elections_now, current_election

    mine = agent_day(db, user.id)
    if mine.in_progress and mine.assignment is None:
        # An election is held now, but this agent is not on any of its lists.
        raise HTTPException(403, mine.message)
    assignment = mine.assignment if mine.in_progress else None
    elections = agent_elections_now(db, assignment.polling_unit_id if assignment else None, agent_id=user.id)
    if mine.in_progress and mine.day is not None:
        # Only the elections they cover (one check-in covers all of them).
        elections = [e for e in elections if e.id in mine.election_ids]
    if not elections:
        from app.api.v1.elections import ARCHIVED

        if agent_elections_now(db, assignment.polling_unit_id if assignment else None, archived=True,
                               agent_id=user.id):
            raise HTTPException(409, ARCHIVED)
        held = todays_election(db, agent_id=user.id)
        raise HTTPException(409, NO_ELECTION_HERE if held is not None else NO_ELECTION_TODAY)
    current = current_election(db)
    return next((e for e in elections if current is not None and e.id == current.id), elections[0])


def _fail(exc: service.CheckInError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


# --- Agent ------------------------------------------------------------------------


class ArrivalIn(BaseModel):
    idempotency_key: uuid.UUID = Field(description="Made on the phone; the same for every retry.")
    pu_code: str = Field(min_length=1, max_length=20)
    pressed_at: AwareDatetime = Field(description='Phone clock when "I have arrived" was pressed.')
    # All null when the phone refused or could not get a position.
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    gps_accuracy_m: float | None = Field(None, ge=0, le=100_000)


class StatusTapIn(BaseModel):
    idempotency_key: uuid.UUID
    pu_code: str = Field(min_length=1, max_length=20)
    kind: StatusKind
    pressed_at: AwareDatetime


class StatusUpdateOut(BaseModel):
    id: uuid.UUID
    kind: str
    label: str
    pressed_at: datetime  # phone clock
    received_at: datetime  # server clock
    text: str  # "Voting started at 08:35"

    @classmethod
    def of(cls, u: StatusUpdate) -> "StatusUpdateOut":
        label = STATUS_KIND_LABELS[u.kind]
        return cls(id=u.id, kind=u.kind.value, label=label, pressed_at=u.client_at,
                   received_at=u.received_at, text=f"{label} at {lagos_text(u.client_at)}")


class MyCheckInOut(BaseModel):
    id: uuid.UUID
    pu_code: str
    pressed_at: datetime
    received_at: datetime
    text: str  # "Arrived at 07:42"
    position_recorded: bool

    @classmethod
    def of(cls, c: CheckIn) -> "MyCheckInOut":
        return cls(id=c.id, pu_code=c.polling_unit.full_code, pressed_at=c.client_at,
                   received_at=c.received_at, text=f"Arrived at {lagos_text(c.client_at)}",
                   position_recorded=c.latitude is not None)


class MyStateOut(BaseModel):
    # not_assigned | not_arrived | arrived | accreditation_started | voting_started
    state: str
    message: str
    pu_code: str | None
    check_in_opens_at: datetime
    check_in_opens_text: str
    check_in_open: bool
    check_in: MyCheckInOut | None
    updates: list[StatusUpdateOut]


@router.post("/me/check-in", response_model=MyCheckInOut, status_code=status.HTTP_201_CREATED)
def arrive(
    body: ArrivalIn, request: Request, response: Response,
    user: User = Depends(require_pu_agent), db: Session = Depends(get_db),
):
    """"I have arrived". Once per polling unit per election date (one check-in
    covers every election held that day): pressing again returns the first
    check-in (200). A missing position is accepted. Only within an election
    day's window (or an older election's date, Lagos) and only for a polling
    unit that votes then; refused (409) otherwise."""
    election = require_agent_election_now(db, user)
    req = service.Arrival(
        idempotency_key=body.idempotency_key, pu_code=body.pu_code.strip(),
        client_at=body.pressed_at, latitude=body.latitude, longitude=body.longitude,
        gps_accuracy_m=body.gps_accuracy_m,
    )
    try:
        row, created = service.check_in(db, user, election, req, ip=client_ip(request))
    except service.CheckInError as exc:
        raise _fail(exc) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return MyCheckInOut.of(row)


@router.post("/me/status-updates", response_model=StatusUpdateOut,
             status_code=status.HTTP_201_CREATED)
def status_update(
    body: StatusTapIn, request: Request, response: Response,
    user: User = Depends(require_pu_agent), db: Session = Depends(get_db),
):
    """"Accreditation started" or "Voting started", once each, after check-in."""
    election = require_agent_election_now(db, user)
    req = service.StatusTap(idempotency_key=body.idempotency_key, pu_code=body.pu_code.strip(),
                            kind=body.kind, client_at=body.pressed_at)
    try:
        row, created = service.status_tap(db, user, election, req, ip=client_ip(request))
    except service.CheckInError as exc:
        raise _fail(exc) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return StatusUpdateOut.of(row)


@router.get("/me/check-in", response_model=MyStateOut)
def my_check_in(user: User = Depends(require_pu_agent), db: Session = Depends(get_db)):
    election = require_agent_day_election_for_check_in(db, user)
    s = service.agent_state(db, user, election)
    return MyStateOut(
        state=s.state, message=s.message, pu_code=s.pu_code,
        check_in_opens_at=s.opens_at,
        check_in_opens_text=lagos_text(s.opens_at, with_date=True),
        check_in_open=s.is_open,
        check_in=MyCheckInOut.of(s.check_in) if s.check_in else None,
        updates=[StatusUpdateOut.of(u) for u in s.check_in.updates] if s.check_in else [],
    )


# --- Staff ------------------------------------------------------------------------


class AreaCountOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    lga_code: str
    lga_name: str
    polling_units: int
    with_agent: int
    arrived: int
    not_arrived: int
    no_agent: int


class TotalsOut(BaseModel):
    polling_units: int
    with_agent: int
    arrived: int
    not_arrived: int
    no_agent: int


class SummaryOut(BaseModel):
    as_of: datetime
    check_in_opens_at: datetime
    late_at: datetime
    late_at_text: str
    # Each polling unit counts once: its current agent has checked in or not.
    totals: TotalsOut
    lgas: list[AreaCountOut]
    wards: list[AreaCountOut]


@router.get("/check-ins/summary", response_model=SummaryOut)
def check_in_summary(
    election_id: uuid.UUID | None = Query(None, alias="election"),
    areas: bool = Query(True, description="false: the totals only (no LGA or ward rows)."),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """Arrived / not arrived per LGA and ward, within the reader's scope, for
    the election's date (?election=<id>; today's election if left out, else
    the current one). Every election on one date shares the same check-ins."""
    election = election_or_today(db, election_id)
    lgas, wards = service.summary(db, user, election, areas=areas)
    late, _ = service.late_state(election)
    keys = ("polling_units", "with_agent", "arrived", "not_arrived", "no_agent")
    return SummaryOut(
        as_of=datetime.now(timezone.utc),
        check_in_opens_at=service.checkin_opens_at(election),
        late_at=late,
        late_at_text=lagos_text(late, with_date=True),
        totals=TotalsOut(**{k: sum(getattr(a, k) for a in lgas) for k in keys}),
        lgas=[AreaCountOut(**a.__dict__) for a in lgas] if areas else [],
        wards=[AreaCountOut(**w.__dict__) for w in wards],
    )


class NotArrivedAgentOut(BaseModel):
    agent: AgentRef  # phone for the call button
    polling_unit: PollingUnitRef
    assigned_at: datetime


class NotArrivedOut(BaseModel):
    late_at: datetime
    late_at_text: str
    # True once the late time has passed: these agents are overdue.
    past_late_time: bool
    message: str
    # Every agent not arrived in scope; ``agents`` is one page of them.
    count: int
    page: int
    page_size: int
    agents: list[NotArrivedAgentOut]


@router.get("/check-ins/not-arrived", response_model=NotArrivedOut)
def not_arrived(
    election_id: uuid.UUID | None = Query(None, alias="election"),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """Agents with a polling unit who have not checked in, within scope, for
    the election's date (?election=<id>; today's election if left out, else
    the current one), by LGA, ward and PU."""
    election = election_or_today(db, election_id)
    late, past = service.late_state(election)
    total, rows = service.not_arrived(db, user, election, page=page, page_size=page_size)
    when = lagos_text(late, with_date=True)
    message = (
        f"{total:,} agent(s) had not checked in by {when}. Call them."
        if past else
        f"{total:,} agent(s) have not checked in yet. Agents still missing at {when} "
        "will be overdue."
    )
    return NotArrivedOut(
        late_at=late, late_at_text=when, past_late_time=past, message=message, count=total,
        page=page, page_size=page_size,
        agents=[
            NotArrivedAgentOut(agent=AgentRef.of(a.agent), polling_unit=PollingUnitRef.of(a.polling_unit),
                               assigned_at=a.assigned_at)
            for a in rows
        ],
    )


class PositionNoteOut(BaseModel):
    # no_position | no_pu_location | near | far. Information only.
    code: str
    message: str


class CheckInOut(BaseModel):
    id: uuid.UUID
    agent: AgentRef
    polling_unit: PollingUnitRef
    pressed_at: datetime  # phone clock
    received_at: datetime  # server clock
    pressed_at_text: str
    received_at_text: str
    latitude: float | None
    longitude: float | None
    gps_accuracy_m: float | None
    distance_m: float | None
    position_note: PositionNoteOut
    on_ended_assignment: bool
    updates: list[StatusUpdateOut]

    @classmethod
    def of(cls, c: CheckIn, far_m: int) -> "CheckInOut":
        code, message = service.position_note(c, far_m)
        return cls(
            id=c.id, agent=AgentRef.of(c.agent), polling_unit=PollingUnitRef.of(c.polling_unit),
            pressed_at=c.client_at, received_at=c.received_at,
            pressed_at_text=lagos_text(c.client_at), received_at_text=lagos_text(c.received_at),
            latitude=c.latitude, longitude=c.longitude, gps_accuracy_m=c.gps_accuracy_m,
            distance_m=c.distance_m, position_note=PositionNoteOut(code=code, message=message),
            on_ended_assignment=c.on_ended_assignment,
            updates=[StatusUpdateOut.of(u) for u in c.updates],
        )


class CheckInPageOut(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[CheckInOut]


@router.get("/check-ins", response_model=CheckInPageOut)
def list_check_ins(
    election_id: uuid.UUID | None = Query(None, alias="election"),
    far_only: bool = Query(False, description="Only check-ins far from their polling unit."),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """Check-ins within scope for the election's date (?election=<id>; today's
    election if left out, else the current one), newest first, each with its
    position note."""
    election = election_or_today(db, election_id)
    far_m = settings_of(election).checkin_far_m
    total, rows = service.check_ins(db, user, election, far_only=far_only, page=page,
                                    page_size=page_size)
    return CheckInPageOut(total=total, page=page, page_size=page_size,
                          items=[CheckInOut.of(c, far_m) for c in rows])
