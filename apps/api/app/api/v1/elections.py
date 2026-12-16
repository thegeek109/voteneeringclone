"""The current election's configuration, as the phone and situation room need it."""

import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import client_ip, get_db, not_found, require_admin, require_room, require_staff
from app.api.v1.schemas import PollingUnitRef
from app.models.auth import User
from app.models.election import Election
from app.models.geography import FederalConstituency, SenatorialDistrict, StateConstituency
from app.services.ec8a import EC8A_FIELDS, OTHERS_CODE, OTHERS_LABEL, PHOTO_CONTENT_TYPES
from app.services import elections as election_service
from app.services.elections import ElectionSettings, current_election, election_type_key, settings_of

router = APIRouter(tags=["Election"])

NO_ELECTION = "No election is open yet. The situation room will set it up."
NOT_TODAY = "This election is not on your election day."
ARCHIVED = ("This election has been archived by the situation room. It no longer takes check-ins, "
            "photos or results.")


class FieldOut(BaseModel):
    number: int
    key: str
    label: str


class PartyOut(BaseModel):
    code: str
    name: str
    ballot_order: int
    tracked: bool


class ResultPartyOut(BaseModel):
    code: str
    name: str


class ElectionOut(BaseModel):
    id: uuid.UUID
    name: str
    election_type: str
    election_date: date
    status: str
    # The eight numbered EC8A fields, in form order.
    fields: list[FieldOut]
    # Every party on the ballot, in ballot order.
    parties: list[PartyOut]
    # The party rows on the confirm screen: tracked parties in ballot order,
    # then the combined "All other parties" figure.
    result_parties: list[ResultPartyOut]
    settings: ElectionSettings
    photo_content_types: list[str]
    # A test election: the phone and the room label it TEST everywhere.
    is_test: bool = False


class CollationRef(BaseModel):
    """A coalition agent's ward or LGA for this election's collation sheet."""
    level: str  # ward | lga
    form: str  # EC8B | EC8C
    form_title: str
    code: str  # "31-12-02" / "31-12", text with leading zeros
    name: str
    lga_name: str


class AgentElectionOut(ElectionOut):
    # The agent's own polling unit (null if not assigned yet). Its
    # registered_voters is the register figure we hold, for check 6.
    polling_unit: PollingUnitRef | None
    # Coalition agents only: their ward or LGA (fields then holds just total
    # valid votes; the party rows are the same). Null for polling-unit agents.
    collation: CollationRef | None = None


def election_out(election: Election) -> ElectionOut:
    parties = [
        PartyOut(
            code=ep.party.party_code,
            name=ep.party.party_name,
            ballot_order=ep.ballot_order,
            tracked=ep.is_tracked,
        )
        for ep in sorted(election.election_parties, key=lambda ep: ep.ballot_order)
    ]
    return ElectionOut(
        id=election.id,
        name=election.name,
        election_type=election_type_key(election),
        election_date=election.election_date,
        status=election.status.value,
        fields=[FieldOut(number=f.number, key=f.key, label=f.label) for f in EC8A_FIELDS],
        parties=parties,
        result_parties=[
            *(ResultPartyOut(code=p.code, name=p.name) for p in parties if p.tracked),
            ResultPartyOut(code=OTHERS_CODE, name=OTHERS_LABEL),
        ],
        settings=settings_of(election),
        photo_content_types=list(PHOTO_CONTENT_TYPES),
        is_test=election.is_test,
    )


def require_current_election(db: Session) -> Election:
    election = current_election(db)
    if election is None:
        raise not_found(NO_ELECTION)
    return election


def is_agent_day(election: Election) -> bool:
    """The agent's election day is today's date in Nigeria (Africa/Lagos)."""
    return election.election_date == election_service.lagos_today()


def is_open_to_agents(election: Election) -> bool:
    """From the election day's start (an election with no day: from its date,
    Lagos) on, with no end: a phone that reaches a network days later still
    delivers what it holds. Results after submissions_close_at are flagged
    for a person, not refused."""
    if election.election_day is not None:
        from datetime import timezone

        return election.election_day.starts_at <= datetime.now(timezone.utc)
    return election.election_date <= election_service.lagos_today()


NOT_HERE = "Your polling unit does not vote in this election."


def require_pu_votes(db: Session, election: Election, pu_code: str) -> None:
    """A photo or result for a polling unit outside the election's areas (or
    in an area left out of it) is refused (422)."""
    from app.services import election_days
    from app.services.agents import find_pu

    pu = find_pu(db, pu_code)
    if pu is not None and not election_days.covers(db, election, pu.id):
        raise HTTPException(422, NOT_HERE)


def require_agent_election(db: Session, election_id: uuid.UUID) -> Election:
    """The election an agent's photo, result or correction names. Refused
    (404) if unknown or before its date."""
    election = db.get(Election, election_id)
    if election is None:
        raise HTTPException(404, "Election not found")
    if not is_open_to_agents(election):
        raise HTTPException(404, NOT_TODAY)
    if election.archived_at is not None:
        raise HTTPException(409, ARCHIVED)
    return election


def election_or_current(db: Session, election_id: uuid.UUID | None) -> Election:
    """The election named in ?election=, else the current one. 404 if unknown."""
    if election_id is None:
        return require_current_election(db)
    election = db.get(Election, election_id)
    if election is None:
        raise HTTPException(404, "Election not found")
    return election


def election_or_today(db: Session, election_id: uuid.UUID | None) -> Election:
    """The election named in ?election=, else today's election (Lagos date),
    else the current one. For arrival screens, which belong to a date.
    Never a test election unless asked for: the room does not fall back to one."""
    if election_id is None:
        today = election_service.todays_election(db)
        if today is not None and not today.is_test:
            return today
    return election_or_current(db, election_id)


class ElectionListOut(BaseModel):
    id: uuid.UUID
    type: str
    label: str
    date: date
    is_current: bool
    # Its election day (None: an older election listed on its own).
    day_id: uuid.UUID | None = None
    # Archived: hidden from the pickers, no forms for agents.
    archived: bool = False
    archived_at: datetime | None = None
    # A test election (synthetic data): labelled TEST, never the default.
    is_test: bool = False


class DoubleFormOut(BaseModel):
    date: date
    type_label: str
    first: str
    second: str
    polling_units: int


class AreaGroupOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    state_id: uuid.UUID | None = None


@router.get("/elections/current", response_model=ElectionOut)
def get_current_election(
    _: User = Depends(require_room), db: Session = Depends(get_db)
):
    return election_out(require_current_election(db))


@router.get("/elections", response_model=list[ElectionListOut])
def list_elections(_: User = Depends(require_room), db: Session = Depends(get_db)):
    """Every election, by date, each date in the usual order (presidential,
    senate, house of reps, governorship, state assembly)."""
    elections = db.scalars(select(Election).order_by(
        Election.election_date, election_service.election_type_rank(), Election.name)).all()
    return [_list_out(e) for e in elections]


def _list_out(e: Election) -> ElectionListOut:
    return ElectionListOut(id=e.id, type=election_type_key(e), label=e.name, date=e.election_date,
                           is_current=e.is_current, day_id=e.election_day_id, archived=e.archived_at is not None,
                           archived_at=e.archived_at, is_test=e.is_test)


@router.get("/elections/double-forms", response_model=list[DoubleFormOut])
def double_forms(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Elections in use of the same type on the same date that cover the same
    polling units (an agent there would get two such forms). Admins."""
    from app.services import election_days

    return [DoubleFormOut(**d.__dict__) for d in election_days.double_forms(db)]


@router.post("/elections/{election_id}/archive", response_model=ElectionListOut)
def archive_election(election_id: uuid.UUID, request: Request, user: User = Depends(require_admin),
                     db: Session = Depends(get_db)):
    """Hide the election from the room's pickers and give agents no forms for
    it. Its results, photos, versions and audit stay. Admins; audited."""
    election = db.get(Election, election_id)
    if election is None:
        raise HTTPException(404, "Election not found")
    try:
        election_service.archive_election(db, election, actor_id=user.id, ip=client_ip(request))
    except election_service.ArchiveError as exc:
        raise HTTPException(409, str(exc)) from None
    db.commit()
    return _list_out(election)


@router.post("/elections/{election_id}/unarchive", response_model=ElectionListOut)
def unarchive_election(election_id: uuid.UUID, request: Request, user: User = Depends(require_admin),
                       db: Session = Depends(get_db)):
    """Put an archived election back in the pickers and agents' forms. Admins; audited."""
    election = db.get(Election, election_id)
    if election is None:
        raise HTTPException(404, "Election not found")
    election_service.unarchive_election(db, election, actor_id=user.id, ip=client_ip(request))
    db.commit()
    return _list_out(election)


class IrevTestFetchIn(BaseModel):
    # The deliberate tick: "Fetch from IReV for this test election".
    allowed: bool


class IrevTestFetchOut(BaseModel):
    election_id: uuid.UUID
    allowed: bool
    allowed_at: datetime | None


@router.put("/elections/{election_id}/irev-test-fetch", response_model=IrevTestFetchOut)
def set_irev_test_fetch(
    election_id: uuid.UUID, body: IrevTestFetchIn, request: Request,
    user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    """A test election is never fetched from INEC's IReV unless an admin
    ticks this. Test elections only (409 for a real one). Admins; audited."""
    from app.services import test_elections

    election = db.get(Election, election_id)
    if election is None:
        raise HTTPException(404, "Election not found")
    try:
        test_elections.set_irev_test_fetch(db, election, body.allowed, actor_id=user.id, ip=client_ip(request))
    except test_elections.TestElectionError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from None
    db.commit()
    return IrevTestFetchOut(election_id=election.id, allowed=election.irev_test_allowed_at is not None,
                            allowed_at=election.irev_test_allowed_at)


class SubmissionsCloseIn(BaseModel):
    # null: back to the default (23:59 Lagos on the day after the election).
    submissions_close_at: AwareDatetime | None


class SubmissionsCloseOut(BaseModel):
    election_id: uuid.UUID
    submissions_close_at: datetime
    is_default: bool


@router.put("/elections/{election_id}/submissions-close", response_model=SubmissionsCloseOut)
def set_submissions_close(
    election_id: uuid.UUID, body: SubmissionsCloseIn, request: Request,
    user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    """When results stop counting as on time. Later ones are still stored,
    flagged "sent after the deadline". Admins only; audited."""
    election = db.get(Election, election_id)
    if election is None:
        raise HTTPException(404, "Election not found")
    try:
        election_service.set_submissions_close_at(
            db, election, body.submissions_close_at, actor_id=user.id, ip=client_ip(request))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return SubmissionsCloseOut(
        election_id=election.id,
        submissions_close_at=election_service.submissions_close_at(election),
        is_default=settings_of(election).submissions_close_at is None,
    )


class OurPartyIn(BaseModel):
    # A tracked party's code (e.g. "PDP"), or null: back to CLIENT_PARTY.
    our_party: str | None = Field(None, max_length=20)


class OurPartyOut(BaseModel):
    election_id: uuid.UUID
    # As set on the election (null: not set).
    our_party: str | None
    # What the pages use: the election's setting, else CLIENT_PARTY when it is
    # tracked here; null: no lead line.
    in_use: str | None


@router.put("/elections/{election_id}/our-party", response_model=OurPartyOut)
def set_our_party(
    election_id: uuid.UUID, body: OurPartyIn, request: Request,
    user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    """The party whose lead the executive pages show for this election (one
    of its tracked parties). Admins only; audited."""
    election = db.get(Election, election_id)
    if election is None:
        raise HTTPException(404, "Election not found")
    try:
        election_service.set_our_party(db, election, body.our_party, actor_id=user.id, ip=client_ip(request))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return OurPartyOut(election_id=election.id, our_party=settings_of(election).our_party,
                       in_use=election_service.our_party(db, election))


def _area_groups(db: Session, model, state: uuid.UUID | None) -> list["AreaGroupOut"]:
    stmt = select(model).order_by(model.name)
    if state is not None:
        stmt = stmt.where(model.state_id == state)
    return [AreaGroupOut(id=x.id, code=x.code, name=x.name, state_id=x.state_id) for x in db.scalars(stmt)]


@router.get("/senatorial-districts", response_model=list[AreaGroupOut])
def list_senatorial_districts(state: uuid.UUID | None = None, _: User = Depends(require_staff),
                              db: Session = Depends(get_db)):
    return _area_groups(db, SenatorialDistrict, state)


@router.get("/federal-constituencies", response_model=list[AreaGroupOut])
def list_federal_constituencies(state: uuid.UUID | None = None, _: User = Depends(require_staff),
                                db: Session = Depends(get_db)):
    return _area_groups(db, FederalConstituency, state)


@router.get("/state-constituencies", response_model=list[AreaGroupOut])
def list_state_constituencies(state: uuid.UUID | None = None, _: User = Depends(require_staff),
                              db: Session = Depends(get_db)):
    """State House of Assembly constituencies (``?state=`` one state's)."""
    return _area_groups(db, StateConstituency, state)
