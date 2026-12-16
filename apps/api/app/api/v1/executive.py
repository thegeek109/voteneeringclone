"""The executive pages (spec 8.24). Executives only; read-only.

No agent names, phone numbers or PINs, and nobody in the room by name, in
anything returned here. Scope is checked on every request
(app/services/executive.py): anything outside it is 403.
"""

import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_db, require_executive
from app.api.v1.incidents import NOTICE as INCIDENT_NOTICE
from app.models.auth import User
from app.models.incidents import SEVERITIES, Incident
from app.services import executive as service
from app.services.election_days import short_label
from app.services.lead import STANDING_LABELS, standing
from app.services.storage import StorageAdapter, StorageError, get_storage

router = APIRouter(prefix="/exec", tags=["Executive pages"])

PHOTO_NOTICE = ("Photo links close after 5 minutes and every view is recorded. "
                "The reporting agent's name and phone are not shown.")


def storage() -> StorageAdapter:
    return get_storage()


def _fail(exc: service.ExecutiveError):
    raise HTTPException(exc.status_code, exc.message) from None


class RaceOut(BaseModel):
    election_id: uuid.UUID
    area_id: uuid.UUID
    # "Plateau North", "Plateau State"
    area_name: str
    # "Senate", "Presidential"
    type_label: str
    date: date
    is_test: bool


class PartyOut(BaseModel):
    code: str
    party_name: str
    votes: int


class LeadOut(BaseModel):
    own: str
    own_votes: int
    # The strongest other party (never "All other parties"); null: none.
    rival: str | None
    rival_votes: int
    # own - rival: "Behind by N" when negative.
    margin: int
    # ahead | close | behind | none
    standing: str
    standing_label: str


class TrendPointOut(BaseModel):
    at: datetime
    margin: int
    rival: str | None
    our_votes: int
    rival_votes: int
    approved_units: int


class ChildOut(BaseModel):
    id: uuid.UUID
    area_name: str
    our_votes: int
    rival_votes: int
    margin: int
    approved: int
    units: int
    differs: int


class ViewOut(BaseModel):
    race: RaceOut
    # The race, or the executive's smaller area within it.
    view_name: str
    whole_race: bool
    our_party: str | None
    parties: list[PartyOut]
    lead: LeadOut | None
    others: int
    units: int
    approved: int
    waiting: int
    # "covering N of M units"
    covering: str
    # False: no unit compared with INEC yet ("INEC check not running yet").
    inec_running: bool
    differs: int
    change: int | None
    change_since: datetime | None
    trend: list[TrendPointOut]
    # False: no trend kept for this race.
    trend_available: bool
    # "lga" | "ward" | "polling_unit", and its heading ("Local governments").
    child_level: str
    child_title: str
    children: list[ChildOut]


class DashboardOut(BaseModel):
    scope: str
    note: str
    # Executives with no scope ("everything") also see party leadership.
    leadership: bool
    updated_at: datetime
    races: list[RaceOut]
    # The race shown (null: nothing in scope today).
    view: ViewOut | None


class FeedItemOut(BaseModel):
    id: uuid.UUID
    ref: str
    # From a TEST day (rehearsal): labelled TEST on the page.
    is_test: bool
    # The category, e.g. "Ballot snatching": the incident's title.
    title: str
    danger: bool
    # critical | serious | low, and its label.
    severity: str
    severity_label: str
    # open | handling | resolved
    status: str
    received_at: datetime
    lga: str
    ward: str | None
    pu_code: str | None
    # "Jos North · Naraguta A · PU 31-13-05-014"
    place: str
    # Whether it has a photo. The list never asks for a photo link (opened on
    # the incident's page), so it never writes an audit row by itself.
    has_photo: bool


class FeedOut(BaseModel):
    note: str
    total: int
    counts: dict[str, int]
    items: list[FeedItemOut]


class StepOut(BaseModel):
    text: str
    at: datetime


class IncidentOut(FeedItemOut):
    description: str | None
    photo_ids: list[uuid.UUID]
    steps: list[StepOut]
    photo_notice: str


class LeadershipRowOut(BaseModel):
    race: RaceOut
    standing: str
    standing_label: str
    our_votes: int
    rival: str | None
    rival_votes: int
    margin: int | None
    approved: int
    units: int


class LeadershipGroupOut(BaseModel):
    election_id: uuid.UUID
    election_name: str
    type_label: str
    is_test: bool
    rows: list[LeadershipRowOut]


class LeadershipOut(BaseModel):
    note: str
    updated_at: datetime
    # "Ahead in 9 of 12 races" ("TEST · " first when a TEST day is counted).
    headline: str
    includes_test: bool
    ahead: int
    close: int
    behind: int
    races: int
    critical_open: int
    groups: list[LeadershipGroupOut]
    incidents: FeedOut


class PhotoLinkOut(BaseModel):
    url: str
    expires_at: datetime


def _race(r) -> RaceOut:
    return RaceOut(election_id=r.election.id, area_id=r.area_id, area_name=r.name, type_label=short_label(r.election),
                   date=r.election.election_date, is_test=r.election.is_test)


def _covering(approved: int, units: int) -> str:
    return f"covering {approved:,} of {units:,} {'unit' if units == 1 else 'units'}"


def _view(v: service.RaceView) -> ViewOut:
    lead = None
    if v.lead is not None:
        s = standing(v.lead, v.approved)
        lead = LeadOut(own=v.lead.own, own_votes=v.lead.own_votes, rival=v.lead.rival,
                       rival_votes=v.lead.rival_votes, margin=v.lead.margin, standing=s,
                       standing_label=STANDING_LABELS[s])
    return ViewOut(
        race=_race(v.race), view_name=v.view_name, whole_race=v.whole_race, our_party=v.our_party,
        parties=[PartyOut(code=c, party_name=n, votes=x) for c, n, x in v.parties], lead=lead, others=v.others,
        units=v.units, approved=v.approved, waiting=v.waiting, covering=_covering(v.approved, v.units),
        inec_running=v.inec_running, differs=v.differs, change=v.change, change_since=v.change_since,
        trend=[TrendPointOut(**p.__dict__) for p in v.trend], trend_available=v.trend_available,
        child_level=v.child_level, child_title=v.child_title,
        children=[ChildOut(id=c.id, area_name=c.name, our_votes=c.our_votes, rival_votes=c.rival_votes,
                           margin=c.margin, approved=c.approved, units=c.units, differs=c.differs)
                  for c in v.children],
    )


def _place(i: Incident) -> str:
    parts = [i.lga.name]
    if i.ward is not None:
        parts.append(i.ward.name)
    if i.polling_unit is not None:
        parts.append(f"PU {i.polling_unit.full_code}")
    return " · ".join(parts)


def _item(i: Incident, category: str, has_photo: bool) -> dict:
    return dict(
        id=i.id, ref=i.ref, is_test=i.is_test, title=category, danger=i.kind == "danger",
        severity=i.severity, severity_label=SEVERITIES.get(i.severity, i.severity), status=i.status,
        received_at=i.received_at, lga=i.lga.name, ward=i.ward.name if i.ward else None,
        pu_code=i.polling_unit.full_code if i.polling_unit else None, place=_place(i), has_photo=has_photo,
    )


def _feed(f: service.Feed) -> FeedOut:
    return FeedOut(note=INCIDENT_NOTICE, total=f.total, counts=f.counts,
                   items=[FeedItemOut(**_item(x.incident, x.category, x.has_photo)) for x in f.items])


@router.get("/dashboard", response_model=DashboardOut)
def dashboard(election: uuid.UUID | None = Query(None), area: uuid.UUID | None = Query(None),
              user: User = Depends(require_executive), db: Session = Depends(get_db)):
    """The candidate view of one race (the first in scope when none is named).
    403 for a race outside the executive's scope."""
    try:
        race, races = service.find_race(db, user, election, area)
        view = service.race_view(db, user, race) if race is not None else None
    except service.ExecutiveError as exc:
        _fail(exc)
    return DashboardOut(scope=service.scope_label(db, user), note=service.FIGURES_NOTE,
                        leadership=service.is_everything(user), updated_at=datetime.now(timezone.utc),
                        races=[_race(r) for r in races], view=_view(view) if view else None)


@router.get("/incidents", response_model=FeedOut)
def incidents(election: uuid.UUID | None = Query(None), area: uuid.UUID | None = Query(None),
              user: User = Depends(require_executive), db: Session = Depends(get_db)):
    """The race's incidents, newest first (the first race in scope when none
    is named). 403 for a race outside the scope."""
    try:
        race, _ = service.find_race(db, user, election, area)
    except service.ExecutiveError as exc:
        _fail(exc)
    if race is None:
        return FeedOut(note=INCIDENT_NOTICE, total=0, counts={k: 0 for k in service.COUNT_KEYS}, items=[])
    return _feed(service.race_feed(db, user, race))


@router.get("/incidents/{incident_id}", response_model=IncidentOut)
def incident(incident_id: uuid.UUID, user: User = Depends(require_executive), db: Session = Depends(get_db)):
    """One incident: what was reported and what the room has done, with
    times; never who. 403 outside the scope."""
    try:
        d = service.incident_detail(db, user, incident_id)
    except service.ExecutiveError as exc:
        _fail(exc)
    i = d.incident
    return IncidentOut(**_item(i, d.category, bool(d.photo_ids)), description=i.description,
                       photo_ids=d.photo_ids, steps=[StepOut(text=t, at=a) for t, a in d.steps],
                       photo_notice=PHOTO_NOTICE)


@router.get("/leadership", response_model=LeadershipOut)
def leadership(user: User = Depends(require_executive), db: Session = Depends(get_db)):
    """Every race of the day in progress (executives who follow everything;
    403 for one limited to a race)."""
    try:
        groups = service.leadership(db, user)
        feed = service.leadership_feed(db, user)
    except service.ExecutiveError as exc:
        _fail(exc)
    rows = [r for g in groups for r in g.rows]
    tally = {s: sum(1 for r in rows if r.standing == s) for s in ("ahead", "close", "behind")}
    includes_test = any(g.election.is_test for g in groups)
    headline = f"Ahead in {tally['ahead']} of {len(rows)} {'race' if len(rows) == 1 else 'races'}"
    if includes_test:
        headline = f"TEST · {headline}"
    return LeadershipOut(
        note=service.FIGURES_NOTE, updated_at=datetime.now(timezone.utc), headline=headline,
        includes_test=includes_test, ahead=tally["ahead"], close=tally["close"], behind=tally["behind"],
        races=len(rows), critical_open=feed.counts["critical_open"],
        groups=[LeadershipGroupOut(
            election_id=g.election.id, election_name=g.election.name, type_label=g.type_label, is_test=g.election.is_test,
            rows=[LeadershipRowOut(race=_race(r.race), standing=r.standing,
                                   standing_label=STANDING_LABELS[r.standing], our_votes=r.our_votes,
                                   rival=r.rival, rival_votes=r.rival_votes, margin=r.margin,
                                   approved=r.approved, units=r.units) for r in g.rows])
            for g in groups],
        incidents=_feed(feed),
    )


@router.get("/incident-photos/{photo_id}/view", response_model=PhotoLinkOut)
def view_photo(photo_id: uuid.UUID, request: Request, user: User = Depends(require_executive),
               db: Session = Depends(get_db), store: StorageAdapter = Depends(storage)):
    """A short-lived link to the original photo. Audited (incident_photo.viewed)."""
    try:
        link = service.view_photo(db, user, photo_id, store, ip=client_ip(request))
    except service.ExecutiveError as exc:
        _fail(exc)
    except StorageError as exc:
        raise HTTPException(502, str(exc)) from None
    return PhotoLinkOut(url=link.url, expires_at=link.expires_at)
