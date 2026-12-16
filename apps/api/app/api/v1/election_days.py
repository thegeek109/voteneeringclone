"""Admin > Elections: election days, their elections, areas, parties and
candidates (app/services/election_days.py).

Admins and super admins only, reading included: this is the room's set-up.
Coordinators and the legal team do not get it (403): coordinators work in
their LGA or ward and see the current election in the room's header and on
their screens; the legal team works from the INEC comparison and the legal
desk. Every change is audited.
"""

import uuid
from datetime import date as DateType, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import client_ip, get_db, require_admin, require_staff
from app.api.v1.schemas import Page
from app.models.auth import User
from app.models.election import (
    Election,
    ElectionCandidate,
    ElectionConstituency,
    ElectionDay,
    ElectionDayParty,
    ElectionParty,
    ElectionType,
)
from app.models.geography import State
from app.services import election_admin, election_areas, live_site
from app.services import election_days as service
from app.services.elections import ELECTION_TYPE_KEYS, election_type_key

router = APIRouter(tags=["Election days"])
TYPE_BY_KEY = {key: t for t, key in ELECTION_TYPE_KEYS.items()}


def _fail(exc: service.ElectionDayError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


# --- Shapes -----------------------------------------------------------------------------------


class PartyOut(BaseModel):
    code: str
    name: str
    ballot_order: int


class LevelOut(BaseModel):
    level: str  # nigeria, zone, state, senatorial_district, federal_constituency, state_constituency, lga, ward, polling_unit
    label: str


class ElectionSummaryOut(BaseModel):
    id: uuid.UUID
    name: str
    type: str  # presidential, senate, house_of_reps, governorship, state_assembly
    type_label: str  # the tab: "Senate"
    area_noun: str  # "senatorial district"
    area_noun_plural: str  # "senatorial districts"
    # INEC's seat count (None: national) and the tab's seat label:
    # "National", "109 seats", "1,019 seats · 1,010 set up".
    seats_official: int | None
    seat_label: str
    # Areas held for the election: set up (an election there), of which left
    # out; and areas with no election on this day (off-cycle, the FCT).
    areas: int
    areas_set_up: int
    areas_left_out: int
    areas_not_contested: int
    # The levels the results screens drill through, from the top.
    area_path: list[LevelOut]
    tracked: list[str]
    candidates: int
    is_current: bool
    archived: bool = False
    # A test election (its day is a test day): shown with a TEST label everywhere.
    is_test: bool = False
    # A test election limited to these states (names); empty: all its areas.
    limited_to_states: list[str] = []
    # The audited "Fetch from IReV for this test election" tick (test elections only).
    irev_test_allowed: bool = False
    # The public live site (spec 8.20): published since when (None: not), and in words.
    live_published_at: datetime | None = None
    live_status: str = ""
    live_link: str | None = None


class DayOut(BaseModel):
    id: uuid.UUID
    name: str
    # For the day dropdown: "Presidential & National Assembly · Sat 16 Jan 2027".
    label: str
    date: DateType
    starts_at: datetime
    late_at: datetime
    ends_at: datetime
    is_current: bool
    # A test day: set when created, never changed; never current.
    is_test: bool = False
    # Agents can check in and see today's forms now.
    is_open_now: bool
    parties: list[PartyOut]
    elections: list[ElectionSummaryOut]
    types_missing: list[str]


def _day_out(db: Session, day: ElectionDay) -> DayOut:
    now = datetime.now(timezone.utc)
    elections = service.ordered(day.elections)
    ids = [e.id for e in elections]
    areas = dict(db.execute(select(ElectionConstituency.election_id, func.count()).where(
        ElectionConstituency.election_id.in_(ids)).group_by(ElectionConstituency.election_id)).all()) if ids else {}
    left = dict(db.execute(select(ElectionConstituency.election_id, func.count()).where(
        ElectionConstituency.election_id.in_(ids), ElectionConstituency.left_out_at.is_not(None))
        .group_by(ElectionConstituency.election_id)).all()) if ids else {}
    no_election = dict(db.execute(select(ElectionConstituency.election_id, func.count()).where(
        ElectionConstituency.election_id.in_(ids), ElectionConstituency.not_contested_reason.is_not(None))
        .group_by(ElectionConstituency.election_id)).all()) if ids else {}
    cands = dict(db.execute(select(ElectionCandidate.election_id, func.count()).where(
        ElectionCandidate.election_id.in_(ids)).group_by(ElectionCandidate.election_id)).all()) if ids else {}
    limited: dict[uuid.UUID, list[str]] = {}
    test_ids = [e.id for e in elections if e.is_test and e.election_type == ElectionType.PRESIDENTIAL]
    if test_ids:
        for eid, name in db.execute(select(ElectionConstituency.election_id, ElectionConstituency.name).where(
                ElectionConstituency.election_id.in_(test_ids), ElectionConstituency.state_id.is_not(None))
                .order_by(ElectionConstituency.name)):
            limited.setdefault(eid, []).append(name)
    prepared = live_site.is_prepared(db, [e.id for e in elections if e.live_published_at is not None])
    out = []
    for e in elections:
        one, many = service.AREA_NOUN.get(e.election_type, ("area", "areas"))
        set_up = areas.get(e.id, 0) - no_election.get(e.id, 0)
        out.append(ElectionSummaryOut(
            id=e.id, name=e.name, type=election_type_key(e), type_label=service.TYPE_LABEL.get(e.election_type, e.name),
            area_noun=one, area_noun_plural=many, seats_official=e.seats_official,
            seat_label=service.seat_label(e, set_up), areas=areas.get(e.id, 0), areas_set_up=set_up,
            areas_left_out=left.get(e.id, 0), areas_not_contested=no_election.get(e.id, 0),
            area_path=[LevelOut(level=lv, label=service.LEVEL_LABEL[lv]) for lv in election_areas.path_of(e)],
            tracked=[ep.party.party_code for ep in sorted(e.election_parties, key=lambda p: p.ballot_order) if ep.is_tracked],
            candidates=cands.get(e.id, 0), is_current=e.is_current, archived=e.archived_at is not None,
            is_test=e.is_test, limited_to_states=limited.get(e.id, []),
            irev_test_allowed=e.irev_test_allowed_at is not None,
            live_published_at=e.live_published_at, live_status=live_site.live_status(e, e.id in prepared),
            live_link=live_site.election_slug(e) if e.live_published_at is not None else None,
        ))
    have = {e.election_type for e in elections}
    return DayOut(
        id=day.id, name=day.name, label=service.day_label(day), date=day.day_date, starts_at=day.starts_at,
        late_at=day.late_at, ends_at=day.ends_at,
        is_current=day.is_current, is_test=day.is_test, is_open_now=day.starts_at <= now < day.ends_at,
        parties=[PartyOut(code=p.party.party_code, name=p.party.party_name, ballot_order=p.ballot_order)
                 for p in day.parties],
        elections=out,
        types_missing=[ELECTION_TYPE_KEYS[t] for t in service.TYPE_LABEL if t not in have],
    )


def _day(db: Session, day_id: uuid.UUID) -> ElectionDay:
    day = db.scalar(select(ElectionDay).where(ElectionDay.id == day_id).options(
        selectinload(ElectionDay.parties).selectinload(ElectionDayParty.party),
        selectinload(ElectionDay.elections).selectinload(Election.election_parties).selectinload(ElectionParty.party)))
    if day is None:
        raise HTTPException(404, "Election day not found.")
    return day


def _election(db: Session, election_id: uuid.UUID) -> Election:
    e = db.scalar(select(Election).where(Election.id == election_id).options(
        selectinload(Election.election_parties).selectinload(ElectionParty.party)))
    if e is None or e.election_day_id is None:
        raise HTTPException(404, "Election not found on an election day.")
    return e


# --- Days ---------------------------------------------------------------------------------------


@router.get("/election-days", response_model=list[DayOut])
def list_days(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Every election day, soonest first, with its elections."""
    days = db.scalars(select(ElectionDay).order_by(ElectionDay.day_date, ElectionDay.name).options(
        selectinload(ElectionDay.parties).selectinload(ElectionDayParty.party),
        selectinload(ElectionDay.elections).selectinload(Election.election_parties).selectinload(ElectionParty.party)))
    return [_day_out(db, d) for d in days]


@router.get("/election-days/{day_id}", response_model=DayOut)
def get_day(day_id: uuid.UUID, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    return _day_out(db, _day(db, day_id))


class DayIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    date: DateType
    # Empty: check-in 07:00, late 09:00, results close next day 12:00 (Lagos).
    starts_at: AwareDatetime | None = None
    late_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    # A test day (synthetic data): set now, never changed. Its date and window
    # must not meet a real day's; it is never current; its name starts "TEST".
    is_test: bool = False
    # The party list to start from (another day); empty: the latest real day
    # that has one. Edited afterwards with PUT .../parties.
    parties_from_day_id: uuid.UUID | None = None
    # Made by the screen once per "Create" press: a repeat (double click, a
    # retry) returns the day already created (200), never a second one.
    request_id: uuid.UUID | None = None


@router.post("/election-days", response_model=DayOut, status_code=status.HTTP_201_CREATED)
def create_day(body: DayIn, request: Request, response: Response, user: User = Depends(require_admin),
               db: Session = Depends(get_db)):
    source = _day(db, body.parties_from_day_id) if body.parties_from_day_id else None
    try:
        day, created = election_admin.create_day(
            db, name=body.name, day_date=body.date, starts_at=body.starts_at, late_at=body.late_at,
            ends_at=body.ends_at, is_test=body.is_test, parties_from=source, request_id=body.request_id,
            actor_id=user.id, ip=client_ip(request))
    except service.ElectionDayError as exc:
        db.rollback()
        raise _fail(exc) from None
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return _day_out(db, _day(db, day.id))


class DayUpdateIn(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    date: DateType | None = None
    starts_at: AwareDatetime | None = None
    late_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None


@router.patch("/election-days/{day_id}", response_model=DayOut)
def update_day(day_id: uuid.UUID, body: DayUpdateIn, request: Request,
               user: User = Depends(require_admin), db: Session = Depends(get_db)):
    day = _day(db, day_id)
    try:
        service.update_day(db, day, name=body.name, day_date=body.date, starts_at=body.starts_at,
                           late_at=body.late_at, ends_at=body.ends_at, actor_id=user.id, ip=client_ip(request))
    except service.ElectionDayError as exc:
        db.rollback()
        raise _fail(exc) from None
    db.commit()
    return _day_out(db, _day(db, day_id))


@router.post("/election-days/{day_id}/current", response_model=DayOut)
def make_current(day_id: uuid.UUID, request: Request, user: User = Depends(require_admin),
                 db: Session = Depends(get_db)):
    """The current day: its first election becomes the room's current election."""
    day = _day(db, day_id)
    try:
        service.make_current(db, day, actor_id=user.id, ip=client_ip(request))
    except service.ElectionDayError as exc:
        db.rollback()
        raise _fail(exc) from None
    db.commit()
    return _day_out(db, _day(db, day_id))


class PartyIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=200)


class PartiesIn(BaseModel):
    # In ballot order (the order of the rows on Form EC8A).
    parties: list[PartyIn] = Field(min_length=2, max_length=100)


@router.put("/election-days/{day_id}/parties", response_model=DayOut)
def set_parties(day_id: uuid.UUID, body: PartiesIn, request: Request,
                user: User = Depends(require_admin), db: Session = Depends(get_db)):
    day = _day(db, day_id)
    try:
        election_admin.set_day_parties(db, day, [(p.code, p.name) for p in body.parties],
                                       actor_id=user.id, ip=client_ip(request))
    except service.ElectionDayError as exc:
        db.rollback()
        raise _fail(exc) from None
    except election_admin.AdminError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message) from None
    db.commit()
    return _day_out(db, _day(db, day_id))


class AddElectionIn(BaseModel):
    type: str = Field(description="presidential, senate, house_of_reps, governorship or state_assembly")
    name: str | None = Field(None, max_length=200)
    # Limit the election to these states (codes like "31" or names like
    # "Plateau"). A test election: any type (only its areas there). A real
    # Governorship or State House of Assembly election: every other state's
    # areas are left out, with the reason. Empty: every area of the type.
    states: list[str] = Field(default_factory=list, max_length=37)
    # The day's date (optional): an election is held on its day's date.
    date: DateType | None = None
    # Made by the screen once per "Add" press: a repeat returns the first (200).
    request_id: uuid.UUID | None = None


def _states(db: Session, raw: list[str]) -> list[State]:
    try:
        return election_admin.resolve_states(db, raw)
    except election_admin.AdminError as exc:
        raise HTTPException(exc.status_code, exc.message) from None


@router.post("/election-days/{day_id}/elections", response_model=DayOut, status_code=status.HTTP_201_CREATED)
def add_election(day_id: uuid.UUID, body: AddElectionIn, request: Request, response: Response,
                 user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Add an election by type; its areas come from the type's path, from the
    national areas held (as seed-2027 makes them)."""
    day = _day(db, day_id)
    election_type = TYPE_BY_KEY.get(body.type)
    if election_type not in service.TYPE_LABEL:
        raise HTTPException(422, "Choose presidential, senate, house_of_reps, governorship or state_assembly.")
    try:
        _, created = election_admin.add_election(
            db, day, election_type, name=body.name, election_date=body.date, states=_states(db, body.states),
            request_id=body.request_id, actor_id=user.id, ip=client_ip(request))
    except election_admin.AdminError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message) from None
    except service.ElectionDayError as exc:
        db.rollback()
        raise _fail(exc) from None
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return _day_out(db, _day(db, day_id))


class PreviewOut(BaseModel):
    name: str
    areas: int
    left_out: int
    not_contested: int
    polling_units: int


@router.get("/election-days/{day_id}/elections/preview", response_model=PreviewOut)
def preview_election(day_id: uuid.UUID, type: str = Query(...), name: str | None = Query(None, max_length=200),
                     states: str = Query("", max_length=800),
                     user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """What adding the election would cover (areas, polling units), worked out
    by the same services and rolled back: nothing is saved."""
    day = _day(db, day_id)
    election_type = TYPE_BY_KEY.get(type)
    if election_type not in service.TYPE_LABEL:
        raise HTTPException(422, "Choose presidential, senate, house_of_reps, governorship or state_assembly.")
    try:
        c = election_admin.preview(db, day, election_type, name, _states(db, [s for s in states.split(",") if s]))
    except election_admin.AdminError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message) from None
    db.rollback()
    return PreviewOut(name=c.name, areas=c.areas, left_out=c.left_out, not_contested=c.not_contested,
                      polling_units=c.polling_units)


# --- An election's areas, tracked parties and candidates ------------------------------------------


class CandidateOut(BaseModel):
    id: uuid.UUID
    name: str
    party: str | None


class AreaOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    # "No election on this day" and why (off-cycle state, the FCT).
    no_election: bool = False
    no_election_reason: str | None = None
    candidate_count: int | None = None
    left_out: bool
    left_out_reason: str | None
    left_out_at: datetime | None
    left_out_by: str | None
    candidates: list[CandidateOut]


class AreasOut(Page[AreaOut]):
    election_id: uuid.UUID
    election_name: str
    area_noun: str
    area_noun_plural: str
    left_out_total: int


@router.get("/elections/{election_id}/areas", response_model=AreasOut)
def list_areas(
    election_id: uuid.UUID,
    q: str | None = Query(None, max_length=100),
    show: str = Query("all", pattern="^(all|in|left_out)$"),
    limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
    _: User = Depends(require_admin), db: Session = Depends(get_db),
):
    """The election's areas (search by name), with any left out and why."""
    e = _election(db, election_id)
    stmt = select(ElectionConstituency).where(ElectionConstituency.election_id == e.id)
    if show != "all":
        stmt = stmt.where(ElectionConstituency.not_contested_reason.is_(None))
    if q:
        stmt = stmt.where(or_(ElectionConstituency.name.ilike(f"%{q.strip()}%"),
                              ElectionConstituency.code.ilike(f"%{q.strip()}%")))
    if show == "in":
        stmt = stmt.where(ElectionConstituency.left_out_at.is_(None))
    elif show == "left_out":
        stmt = stmt.where(ElectionConstituency.left_out_at.is_not(None))
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = list(db.scalars(stmt.order_by(ElectionConstituency.left_out_at.is_(None),
                                         ElectionConstituency.not_contested_reason.is_(None), ElectionConstituency.name)
                           .limit(limit).offset(offset)))
    by_area: dict[uuid.UUID, list[CandidateOut]] = {}
    if rows:
        for c in db.scalars(select(ElectionCandidate).where(
                ElectionCandidate.election_constituency_id.in_([r.id for r in rows])).options(
                selectinload(ElectionCandidate.candidate),
                selectinload(ElectionCandidate.election_party).selectinload(ElectionParty.party))):
            by_area.setdefault(c.election_constituency_id, []).append(CandidateOut(
                id=c.id, name=c.candidate.candidate_name,
                party=c.election_party.party.party_code if c.election_party else None))
    users = {}
    for r in rows:
        if r.left_out_by_id and r.left_out_by_id not in users:
            u = db.get(User, r.left_out_by_id)
            users[r.left_out_by_id] = u.full_name if u else None
    one, many = service.AREA_NOUN.get(e.election_type, ("area", "areas"))
    return AreasOut(
        total=total, election_id=e.id, election_name=e.name, area_noun=one, area_noun_plural=many,
        left_out_total=db.scalar(select(func.count()).select_from(ElectionConstituency).where(
            ElectionConstituency.election_id == e.id, ElectionConstituency.left_out_at.is_not(None))) or 0,
        items=[AreaOut(id=r.id, code=r.code, name=r.name, no_election=r.not_contested_reason is not None,
                       no_election_reason=r.not_contested_reason, candidate_count=r.candidate_count,
                       left_out=r.left_out_at is not None,
                       left_out_reason=r.left_out_reason, left_out_at=r.left_out_at,
                       left_out_by=users.get(r.left_out_by_id), candidates=by_area.get(r.id, []))
               for r in rows],
    )


class ReasonIn(BaseModel):
    reason: str = Field(min_length=1, max_length=service.REASON_MAX)


@router.post("/elections/{election_id}/areas/{area_id}/leave-out", response_model=AreaOut)
def leave_out(election_id: uuid.UUID, area_id: uuid.UUID, body: ReasonIn, request: Request,
              user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Leave an area out (e.g. INEC postponed it): its polling units do not get the form."""
    e = _election(db, election_id)
    try:
        a = service.leave_out(db, e, area_id, body.reason, actor_id=user.id, ip=client_ip(request))
    except service.ElectionDayError as exc:
        db.rollback()
        raise _fail(exc) from None
    db.commit()
    return AreaOut(id=a.id, code=a.code, name=a.name, left_out=True, left_out_reason=a.left_out_reason,
                   left_out_at=a.left_out_at, left_out_by=user.full_name, candidates=[])


@router.post("/elections/{election_id}/areas/{area_id}/restore", response_model=AreaOut)
def restore(election_id: uuid.UUID, area_id: uuid.UUID, request: Request,
            user: User = Depends(require_admin), db: Session = Depends(get_db)):
    e = _election(db, election_id)
    try:
        a = service.restore(db, e, area_id, actor_id=user.id, ip=client_ip(request))
    except service.ElectionDayError as exc:
        db.rollback()
        raise _fail(exc) from None
    db.commit()
    return AreaOut(id=a.id, code=a.code, name=a.name, left_out=False, left_out_reason=None, left_out_at=None,
                   left_out_by=None, candidates=[])


class CandidateCountIn(BaseModel):
    candidate_count: int | None = Field(None, ge=0, le=200)


@router.put("/elections/{election_id}/areas/{area_id}/candidate-count", response_model=AreaOut)
def set_candidate_count(election_id: uuid.UUID, area_id: uuid.UUID, body: CandidateCountIn, request: Request,
                        user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """How many candidates stand in the area (for the results cards)."""
    e = _election(db, election_id)
    try:
        a = service.set_candidate_count(db, e, area_id, body.candidate_count, actor_id=user.id, ip=client_ip(request))
    except service.ElectionDayError as exc:
        db.rollback()
        raise _fail(exc) from None
    db.commit()
    return AreaOut(id=a.id, code=a.code, name=a.name, no_election=a.not_contested_reason is not None,
                   no_election_reason=a.not_contested_reason, candidate_count=a.candidate_count,
                   left_out=a.left_out_at is not None, left_out_reason=a.left_out_reason, left_out_at=a.left_out_at,
                   left_out_by=None, candidates=[])


class SeatsIn(BaseModel):
    seats_official: int | None = Field(None, ge=1, le=5000)


@router.put("/elections/{election_id}/seats", response_model=DayOut)
def set_seats(election_id: uuid.UUID, body: SeatsIn, request: Request,
              user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """INEC's seat count for the election (None: national)."""
    e = _election(db, election_id)
    try:
        service.set_seats(db, e, body.seats_official, actor_id=user.id, ip=client_ip(request))
    except service.ElectionDayError as exc:
        db.rollback()
        raise _fail(exc) from None
    db.commit()
    return _day_out(db, _day(db, e.election_day_id))


class LevelAreaOut(BaseModel):
    id: uuid.UUID | None
    code: str
    name: str
    polling_units: int


class LevelAreasOut(BaseModel):
    election_id: uuid.UUID
    level: str
    label: str
    path: list[LevelOut]
    parents: dict[str, uuid.UUID]
    # Polling units under the parents that vote in this election, each once.
    polling_units: int
    areas: list[LevelAreaOut]


@router.get("/elections/{election_id}/levels/{level}", response_model=LevelAreasOut)
def areas_at_level(
    election_id: uuid.UUID, level: str,
    within: list[str] = Query(default_factory=list, description="Parents as level:id, e.g. zone:<id>&within=state:<id>"),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """For the results screens: an election's areas at one level of its path
    (Presidential: nigeria > zone > state > lga > ward > polling_unit, ...),
    under the given parents, with polling-unit counts (each counted once).
    Staff, within their scope."""
    e = db.get(Election, election_id)
    if e is None:
        raise HTTPException(404, "Election not found.")
    parents: dict[str, uuid.UUID] = {}
    for item in within:
        name, _, value = item.partition(":")
        try:
            parents[name] = uuid.UUID(value)
        except ValueError:
            raise HTTPException(422, f"within={item!r}: give level:id.") from None
    try:
        got = election_areas.areas_at(db, e, user, level, parents)
    except election_areas.AreaLevelError as exc:
        raise HTTPException(422, str(exc)) from None
    return LevelAreasOut(
        election_id=e.id, level=got.level, label=got.label,
        path=[LevelOut(level=lv, label=service.LEVEL_LABEL[lv]) for lv in got.path],
        parents=got.parents, polling_units=got.polling_units,
        areas=[LevelAreaOut(id=a.id, code=a.code, name=a.name, polling_units=a.polling_units) for a in got.areas],
    )


class TrackedIn(BaseModel):
    codes: list[str] = Field(min_length=1, max_length=50)


@router.put("/elections/{election_id}/tracked", response_model=DayOut)
def set_tracked(election_id: uuid.UUID, body: TrackedIn, request: Request,
                user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """The parties captured one by one; the rest are 'All other parties'."""
    e = _election(db, election_id)
    try:
        election_admin.set_tracked(db, e, body.codes, actor_id=user.id, ip=client_ip(request))
    except service.ElectionDayError as exc:
        db.rollback()
        raise _fail(exc) from None
    except election_admin.AdminError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message) from None
    db.commit()
    return _day_out(db, _day(db, e.election_day_id))


class CandidateIn(BaseModel):
    area_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    party: str = Field(min_length=1, max_length=20)


@router.post("/elections/{election_id}/candidates", response_model=CandidateOut, status_code=status.HTTP_201_CREATED)
def add_candidate(election_id: uuid.UUID, body: CandidateIn, request: Request,
                  user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Optional: a candidate for one area (name and party)."""
    e = _election(db, election_id)
    try:
        c = service.add_candidate(db, e, body.area_id, body.name, body.party, actor_id=user.id, ip=client_ip(request))
    except service.ElectionDayError as exc:
        db.rollback()
        raise _fail(exc) from None
    db.commit()
    return CandidateOut(id=c.id, name=body.name.strip(), party=body.party.strip().upper())


@router.delete("/elections/{election_id}/candidates/{candidate_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_candidate(election_id: uuid.UUID, candidate_id: uuid.UUID, request: Request,
                     user: User = Depends(require_admin), db: Session = Depends(get_db)):
    e = _election(db, election_id)
    try:
        service.remove_candidate(db, e, candidate_id, actor_id=user.id, ip=client_ip(request))
    except service.ElectionDayError as exc:
        db.rollback()
        raise _fail(exc) from None
    db.commit()
