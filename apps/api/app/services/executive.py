"""The executive pages (spec 8.24): read-only, phone first, for candidates and
party leaders.

Scope (on the user row, checked here on every request):
- none set ("everything"): every race of each election day in progress, by
  the live site's rule (``live_site.day_in_progress``: the current day, a day
  dated today in Lagos, or a day inside its own window until results close),
  TEST days included while in progress (labelled TEST), in the deployment's
  state (STATE_CODE); and the party leadership page;
- one election + one area (a state, a Senate district, a House of Reps or
  State House of Assembly constituency, an LGA or a ward): that election's
  races that meet the area. An area smaller than its race (an LGA, a ward)
  is shown on its own, with the trend of the whole race. If the election or
  area no longer exists they see nothing; the scope never widens. Anything
  else (another race, area, incident or photo, the leadership page) is 403.

Figures: approved results only (the current version, when Checked), each
polling unit once, always with how many units they cover. Every figure is
party-agent reported and room-approved, never official. Never an agent's
name, phone number or PIN, nor who in the room did what.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, false, func, or_, select, true
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.auth import EXEC_AREA_LEVELS, User, UserRole
from app.models.election import Election, ElectionDay
from app.models.geography import LGA, Ward
from app.models.incidents import (
    CATEGORIES,
    DANGER_LABEL,
    KIND_DANGER,
    SEVERITIES,
    STATUS_RESOLVED,
    Incident,
    IncidentEvent,
    IncidentPhoto,
)
from app.services import elections as election_service
from app.services import exec_trend
from app.services import incidents as incident_service
from app.services import races as race_service
from app.services.election_days import short_label
from app.services.lead import OTHERS, Lead, own_lead, standing
from app.services.results_national import AREA_COLUMN, AREA_TABLE, tracked_parties
from app.services.storage import StorageAdapter, ViewLink

FEED_LIMIT = 50
FIGURES_NOTE = "Party-agent reported, approved by the situation room. Not official. Only INEC's declaration is final."
ALL_SCOPE = "All elections and areas"
NOT_IN_SCOPE = "This is not in your area."
CHANGE_WINDOW = timedelta(minutes=60)
COUNT_KEYS = ("critical", "serious", "low", "open", "resolved", "critical_open")


class ExecutiveError(Exception):
    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


# --- Scope -----------------------------------------------------------------------------------------

LEVEL_WORD = {
    "state": "state", "senatorial_district": "Senate district", "federal_constituency": "federal constituency",
    "state_constituency": "state constituency", "lga": "LGA", "ward": "ward",
}


def check_scope(db: Session, election_id: uuid.UUID | None, level: str | None,
                area_id: uuid.UUID | None) -> None:
    """For the Staff screen: none of the three, or all three and real."""
    given = [x is not None for x in (election_id, level, area_id)]
    if not any(given):
        return
    if not all(given):
        raise ExecutiveError("Choose both an election and an area, or neither (everything).")
    if level not in EXEC_AREA_LEVELS:
        raise ExecutiveError("The area must be a state, a Senate district, a federal or state constituency, "
                             "an LGA or a ward.")
    election = db.get(Election, election_id)
    if election is None or election.archived_at is not None:
        raise ExecutiveError("That election does not exist.")
    if db.get(AREA_TABLE[level], area_id) is None:
        raise ExecutiveError(f"That {LEVEL_WORD[level]} does not exist.")


def area_name(db: Session, level: str | None, area_id: uuid.UUID | None) -> str | None:
    if level not in EXEC_AREA_LEVELS or area_id is None:
        return None
    area = db.get(AREA_TABLE[level], area_id)
    if area is None:
        return None
    if level == "ward":
        return f"{area.name} ward, {area.lga.name}"
    if level == "lga":
        return f"{area.name} LGA"
    if level == "state":
        return f"{area.name} State"
    return f"{area.name} ({LEVEL_WORD[level]})"


def scope_label(db: Session, user: User) -> str:
    if user.exec_election_id is None:
        return ALL_SCOPE
    election = db.get(Election, user.exec_election_id)
    area = area_name(db, user.exec_area_level, user.exec_area_id)
    if election is None or area is None:
        return "Nothing (the election or area no longer exists)"
    return f"{election.name} · {area}"


def is_everything(user: User) -> bool:
    return user.role == UserRole.EXECUTIVE and user.exec_election_id is None


def _scope_alive(db: Session, user: User) -> bool:
    if user.exec_election_id is None:
        return True
    return area_name(db, user.exec_area_level, user.exec_area_id) is not None


def elections_in_scope(db: Session, user: User) -> list[Election]:
    if user.role != UserRole.EXECUTIVE or not _scope_alive(db, user):
        return []
    if user.exec_election_id is not None:
        election = db.get(Election, user.exec_election_id)
        return [election] if election is not None and election.archived_at is None else []
    return elections_in_progress(db)


def elections_in_progress(db: Session, now: datetime | None = None) -> list[Election]:
    """Every non-archived election of each election day in progress, by the
    live site's rule (``live_site.day_in_progress``), TEST days included; real
    days first, then by start, then in the usual type order. An older election
    with no day counts when it is dated today (Lagos)."""
    from app.services.live_site import day_in_progress

    now = now or datetime.now(timezone.utc)
    today = election_service.lagos_today(now)
    days = [d for d in db.scalars(select(ElectionDay).where(
        (ElectionDay.is_current.is_(True)) | (ElectionDay.day_date == today)
        | ((ElectionDay.starts_at <= now) & (ElectionDay.ends_at >= now))))
        if day_in_progress(d, now)]
    rank = {d.id: (d.is_test, d.starts_at) for d in days}
    elections = list(db.scalars(
        select(Election)
        .where(Election.archived_at.is_(None),
               (Election.election_day_id.in_(list(rank))) if rank else false())
        .order_by(election_service.election_type_rank(), Election.name)
    ))
    elections.sort(key=lambda e: rank[e.election_day_id])  # stable: type order kept within a day
    elections += list(db.scalars(
        select(Election)
        .where(Election.election_day_id.is_(None), Election.archived_at.is_(None),
               Election.election_date == today)
        .order_by(election_service.election_type_rank(), Election.name)
    ))
    return elections


def races_in_scope(db: Session, user: User) -> list[race_service.Race]:
    """The races the executive may open, in the elections' order."""
    out: list[race_service.Race] = []
    if user.exec_election_id is None:
        within = _home_parents(db)
        for election in elections_in_scope(db, user):
            out += race_service.races_of(db, election, within)
        return out
    for election in elections_in_scope(db, user):
        out += race_service.races_of(db, election, {user.exec_area_level: user.exec_area_id})
    return out


def find_race(db: Session, user: User, election_id: uuid.UUID | None,
              area_id: uuid.UUID | None) -> tuple[race_service.Race | None, list[race_service.Race]]:
    """The race asked for (the first in scope when none is named); 403 for
    one outside the scope."""
    scope = races_in_scope(db, user)
    if election_id is None and area_id is None:
        return (scope[0] if scope else None), scope
    for race in scope:
        if race.election.id == election_id and (area_id is None or race.area_id == area_id):
            return race, scope
    raise ExecutiveError(NOT_IN_SCOPE, 403)


def require_everything(user: User) -> None:
    if not is_everything(user):
        raise ExecutiveError("Only executives who follow every race see party leadership.", 403)


# --- Incidents' area -------------------------------------------------------------------------------


def _incident_in(level: str, area_id: uuid.UUID):
    """Filter on Incident: reported in this area. An incident reported for a
    whole LGA belongs to an area made of wards only when all that LGA's wards
    are in it (a ward-level view never shows one)."""
    if level == "lga":
        return Incident.lga_id == area_id
    if level == "ward":
        return Incident.ward_id == area_id
    if level in ("state", "senatorial_district"):
        return Incident.lga_id.in_(select(LGA.id).where(AREA_COLUMN[level] == area_id))
    if level in ("federal_constituency", "state_constituency"):
        column = AREA_COLUMN[level]
        inside = select(Ward.lga_id).where(column == area_id)
        outside = select(Ward.lga_id).where(or_(column != area_id, column.is_(None)))
        return or_(Incident.ward_id.in_(select(Ward.id).where(column == area_id)),
                   and_(Incident.ward_id.is_(None), Incident.lga_id.in_(inside), Incident.lga_id.not_in(outside)))
    return false()


def _incident_area(parents: dict[str, uuid.UUID]):
    clauses = [_incident_in(level, area_id) for level, area_id in parents.items()]
    return and_(*clauses) if clauses else true()


def _day_ids(elections: list[Election]) -> list[uuid.UUID]:
    return sorted({e.election_day_id for e in elections if e.election_day_id is not None}, key=str)


def _home_parents(db: Session) -> dict[str, uuid.UUID]:
    home = race_service.home_state(db)
    return {"state": home.id} if home is not None else {}


def _scope_parents(db: Session, user: User) -> dict[str, uuid.UUID]:
    """The executive's own area (everything: the deployment's state)."""
    if user.exec_election_id is not None:
        return {user.exec_area_level: user.exec_area_id}
    return _home_parents(db)


def may_view_incident(db: Session, user: User, incident: Incident) -> bool:
    if incident.election_day_id not in _day_ids(elections_in_scope(db, user)):
        return False
    return bool(db.scalar(select(func.count()).select_from(Incident)
                          .where(Incident.id == incident.id, _incident_area(_scope_parents(db, user)))))


# --- The race view ---------------------------------------------------------------------------------


@dataclass
class TrendPoint:
    at: datetime
    margin: int
    rival: str | None
    our_votes: int
    rival_votes: int
    approved_units: int


@dataclass
class ChildRow:
    id: uuid.UUID
    name: str
    our_votes: int
    rival_votes: int
    margin: int
    approved: int
    units: int
    differs: int


@dataclass
class RaceView:
    race: race_service.Race
    type_label: str
    view_name: str  # the race, or the executive's smaller area within it
    whole_race: bool  # False: an area smaller than the race (the trend is the whole race's)
    our_party: str | None
    parties: list[tuple[str, str, int]]  # code, name, approved votes
    lead: Lead | None
    others: int
    units: int
    approved: int
    waiting: int
    inec_running: bool
    differs: int
    change: int | None  # margin now minus the point nearest an hour ago (whole race only)
    change_since: datetime | None
    trend: list[TrendPoint]
    trend_available: bool  # False: no trend for this race (a presidential race outside our state)
    child_level: str
    child_title: str
    children: list[ChildRow] = field(default_factory=list)


def _trend(db: Session, race: race_service.Race) -> tuple[bool, list[TrendPoint]]:
    key = race_service.trend_key(db, race)
    if key is None:
        return False, []
    return True, [TrendPoint(p.taken_at, p.our_votes - p.rival_votes, p.rival_party_code, p.our_votes,
                             p.rival_votes, p.approved_units) for p in exec_trend.points(db, *key)]


def change_since(trend: list[TrendPoint], margin: int, now: datetime) -> tuple[int | None, datetime | None]:
    """Margin now minus the margin at the trend point nearest an hour ago."""
    if not trend:
        return None, None
    target = now - CHANGE_WINDOW
    point = min(trend, key=lambda p: abs((p.at - target).total_seconds()))
    return margin - point.margin, point.at


def view_parents(user: User, race: race_service.Race) -> dict[str, uuid.UUID]:
    """The area the race view covers: the race, within the executive's area."""
    parents = {race.level: race.area_id}
    if user.exec_election_id is not None and user.exec_area_level != race.level:
        parents[user.exec_area_level] = user.exec_area_id
    return parents


def race_view(db: Session, user: User, race: race_service.Race, now: datetime | None = None) -> RaceView:
    now = now or datetime.now(timezone.utc)
    election = race.election
    codes = race_service.codes_of(db, election)
    names = dict(tracked_parties(db, election))
    parents = {race.level: race.area_id}
    view_name, view_level, whole = race.name, race.level, True
    narrowed = view_parents(user, race)
    if narrowed != parents and (race_service.tally(db, election, narrowed, []).units
                                < race_service.tally(db, election, parents, []).units):
        parents, whole = narrowed, False
        view_level = user.exec_area_level
        view_name = race_service.area_label(db, view_level, user.exec_area_id) or race.name
    t = race_service.tally(db, election, parents, codes)
    own = election_service.our_party(db, election)
    lead = own_lead(codes, t.totals, own)
    available, trend = _trend(db, race)
    change, since = change_since(trend, lead.margin, now) if whole and lead is not None else (None, None)
    child_level, kids = race_service.children(db, election, parents, view_level, codes)
    rival = lead.rival if lead else None
    rows = []
    for k in kids:
        ours = k.tally.totals.get(own, 0) if own else 0
        theirs = k.tally.totals.get(rival, 0) if rival else 0
        rows.append(ChildRow(k.id, k.name, ours, theirs, ours - theirs, k.tally.approved, k.tally.units,
                             k.tally.differs))
    # Closest margin first; areas with nothing approved last.
    rows.sort(key=lambda r: (r.approved == 0, abs(r.margin), r.name))
    return RaceView(
        race=race, type_label=short_label(election), view_name=view_name, whole_race=whole, our_party=own,
        parties=[(c, names.get(c, c), t.totals.get(c, 0)) for c in codes], lead=lead,
        others=t.totals.get(OTHERS, 0), units=t.units, approved=t.approved, waiting=t.waiting,
        inec_running=race_service.inec_running(db, election), differs=t.differs,
        change=change, change_since=since, trend=trend, trend_available=available,
        child_level=child_level, child_title=race_service.CHILD_TITLE[child_level], children=rows,
    )


# --- Party leadership ------------------------------------------------------------------------------


@dataclass
class LeadershipRow:
    race: race_service.Race
    standing: str
    our_votes: int
    rival: str | None
    rival_votes: int
    margin: int | None
    approved: int
    units: int


@dataclass
class LeadershipGroup:
    election: Election
    type_label: str
    rows: list[LeadershipRow]


def leadership(db: Session, user: User) -> list[LeadershipGroup]:
    require_everything(user)
    within = _home_parents(db)
    groups = []
    for election in elections_in_scope(db, user):
        race_list = race_service.races_of(db, election, within)
        if not race_list:
            continue
        codes = race_service.codes_of(db, election)
        own = election_service.our_party(db, election)
        by = race_service.tally_by(db, election, within, codes, race_list[0].level)
        rows = []
        for race in race_list:
            t = by.get(race.area_id) or race_service.Tally()
            lead = own_lead(codes, t.totals, own)
            rows.append(LeadershipRow(race, standing(lead, t.approved), lead.own_votes if lead else 0,
                                      lead.rival if lead else None, lead.rival_votes if lead else 0,
                                      lead.margin if lead else None, t.approved, t.units))
        # Closest first; races with no results (or no party set) last.
        rows.sort(key=lambda r: (r.standing in ("none", "unset"), abs(r.margin or 0), r.race.name))
        groups.append(LeadershipGroup(election, short_label(election), rows))
    return groups


# --- Incidents -------------------------------------------------------------------------------------


@dataclass
class FeedItem:
    incident: Incident
    category: str
    has_photo: bool


@dataclass
class Feed:
    total: int
    counts: dict[str, int]  # critical, serious, low, open, resolved, critical_open
    items: list[FeedItem]


def _category(incident: Incident) -> str:
    if incident.kind == KIND_DANGER:
        return DANGER_LABEL
    return CATEGORIES.get(incident.category or "", "Other")


def _feed(db: Session, days: list[uuid.UUID], area, limit: int) -> Feed:
    if not days:
        return Feed(0, {k: 0 for k in COUNT_KEYS}, [])
    where = (Incident.election_day_id.in_(days), area)
    resolved = Incident.status == STATUS_RESOLVED
    row = db.execute(select(
        func.count(),
        func.count().filter(Incident.severity == "critical"),
        func.count().filter(Incident.severity == "serious"),
        func.count().filter(Incident.severity == "low"),
        func.count().filter(~resolved),
        func.count().filter(resolved),
        func.count().filter(Incident.severity == "critical", ~resolved),
    ).select_from(Incident).where(*where)).one()
    rows = list(db.scalars(
        select(Incident).where(*where)
        .options(joinedload(Incident.polling_unit), joinedload(Incident.ward), joinedload(Incident.lga),
                 selectinload(Incident.photos))
        .order_by(Incident.received_at.desc(), Incident.id).limit(limit)
    ).unique())
    return Feed(int(row[0]), dict(zip(COUNT_KEYS, (int(x) for x in row[1:]))), [
        FeedItem(i, _category(i), any(p.status == "stored" for p in i.photos)) for i in rows])


def race_feed(db: Session, user: User, race: race_service.Race, *, limit: int = FEED_LIMIT) -> Feed:
    """Incidents of the race's day, in the area the race view covers, newest first."""
    return _feed(db, _day_ids([race.election]), _incident_area(view_parents(user, race)), limit)


def leadership_feed(db: Session, user: User, *, limit: int = FEED_LIMIT) -> Feed:
    require_everything(user)
    return _feed(db, _day_ids(elections_in_scope(db, user)), _incident_area(_home_parents(db)), limit)


def severity_label(incident: Incident) -> str:
    return SEVERITIES.get(incident.severity, incident.severity)


# What the room has done, in words; never who did it, and never the notes.
STEP_TEXT = {
    "reported": "Reported by our agent",
    "taken": "Room acknowledged",
    "sent_to_legal": "With the legal team",
    "resolved": "Resolved",
    "reopened": "Reopened",
}


@dataclass
class IncidentDetail:
    incident: Incident
    category: str
    photo_ids: list[uuid.UUID]
    steps: list[tuple[str, datetime]]


def incident_detail(db: Session, user: User, incident_id: uuid.UUID) -> IncidentDetail:
    incident = db.scalar(select(Incident).where(Incident.id == incident_id).options(
        joinedload(Incident.polling_unit), joinedload(Incident.ward), joinedload(Incident.lga),
        selectinload(Incident.photos)))
    if incident is None:
        raise ExecutiveError("Incident not found.", 404)
    if not may_view_incident(db, user, incident):
        raise ExecutiveError(NOT_IN_SCOPE, 403)
    steps: list[tuple[str, datetime]] = []
    taken = False
    for event in db.scalars(select(IncidentEvent).where(IncidentEvent.incident_id == incident.id)
                            .order_by(IncidentEvent.created_at, IncidentEvent.id)):
        if event.kind not in STEP_TEXT:
            continue
        if event.kind == "taken":
            if taken:
                continue  # taken over by someone else: still "acknowledged"
            taken = True
        words = STEP_TEXT[event.kind]
        if event.kind == "reported" and incident.polling_unit_id is not None:
            words = "Reported by our agent at the unit"
        steps.append((words, event.created_at))
    photos = [p.id for p in sorted(incident.photos, key=lambda p: p.captured_at) if p.status == "stored"]
    return IncidentDetail(incident, _category(incident), photos, steps)


def view_photo(db: Session, user: User, photo_id: uuid.UUID, storage: StorageAdapter, *,
               ip: str | None) -> ViewLink:
    """A short-lived link to an incident photo in the executive's scope (403
    outside it). Audited (incident_photo.viewed)."""
    photo = db.get(IncidentPhoto, photo_id)
    if photo is None:
        raise ExecutiveError("Photo not found.", 404)
    incident = db.get(Incident, photo.incident_id)
    if incident is None or not may_view_incident(db, user, incident):
        raise ExecutiveError(NOT_IN_SCOPE, 403)
    try:
        return incident_service.view_photo(db, user, photo_id, storage, ip=ip, allowed=lambda _: True)
    except incident_service.IncidentError as exc:
        raise ExecutiveError(exc.message, exc.status_code) from None
