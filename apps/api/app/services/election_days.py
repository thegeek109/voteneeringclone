"""Election days: several elections on one day, each over its national areas.

A day has a window: check-in opens at ``starts_at``, the "not arrived" list
starts at ``late_at``, and results close at ``ends_at`` (e.g. next day 12:00
Lagos). For agents the day is that window, not the calendar date, so check-in,
status taps and the list of today's forms keep working after midnight.

An election added to a day takes its areas from its type (from the national
areas in the database):

    Presidential               the whole country (one area)
    Senate                     every senatorial district
    House of Representatives   every federal constituency
    Governorship               every state except the off-cycle ones and the FCT
    State House of Assembly    every state constituency (the FCT has none)

An area can be left out (e.g. INEC postponed it), with a reason; its polling
units then do not get that form. A polling unit votes in every election of the
day that covers it. Elections that belong to no day (the older rehearsals)
cover every polling unit and follow their date, as before.

Every change is audited. Nothing here is reachable by agents.

Test days (``is_test``, set at creation, never changed): a rehearsal with
synthetic data. A test day never shares a date or overlaps the window of a
real day (either way round), is never current, and its name starts with
"TEST". Its elections are test elections; only they may be limited to
states (a Plateau-only test presidential election). The database holds
these rules too (migration d1f3a5c7e9b2).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session, selectinload

from app.models.election import (
    Candidate,
    Election,
    ElectionCandidate,
    ElectionCandidateStatus,
    ElectionConstituency,
    ElectionConstituencyType,
    ElectionDay,
    ElectionDayParty,
    ElectionParty,
    ElectionPartyStatus,
    ElectionStatus,
    ElectionType,
    PoliticalParty,
)
from app.models.geography import (
    LGA,
    FederalConstituency,
    PollingUnit,
    SenatorialDistrict,
    State,
    StateConstituency,
    Ward,
)
from app.services import audit
from app.services.ec8a import OTHERS_CODE

LAGOS = timezone(timedelta(hours=1), "WAT")  # Nigeria: UTC+1 all year
DEFAULT_STARTS = time(6, 0)
DEFAULT_LATE = time(9, 0)
DEFAULT_CLOSE = time(12, 0)  # on the next day
DEFAULT_TRACKED = ("PDP", "APC", "ADC", "LP", "NDC")
FCT = "FCT"
# Governorship elections held off-cycle (not on the general election day).
OFF_CYCLE_GOVERNORSHIP = ("ANAMBRA", "BAYELSA", "EDO", "EKITI", "IMO", "KOGI", "ONDO", "OSUN")

TYPE_LABEL = {
    ElectionType.PRESIDENTIAL: "Presidential",
    ElectionType.SENATORIAL: "Senate",
    ElectionType.HOUSE_OF_REPRESENTATIVES: "House of Representatives",
    ElectionType.GUBERNATORIAL: "Governorship",
    ElectionType.STATE_ASSEMBLY: "State House of Assembly",
}
AREA_TYPE = {
    ElectionType.PRESIDENTIAL: ElectionConstituencyType.PRESIDENTIAL,
    ElectionType.SENATORIAL: ElectionConstituencyType.SENATORIAL,
    ElectionType.HOUSE_OF_REPRESENTATIVES: ElectionConstituencyType.FEDERAL_CONSTITUENCY,
    ElectionType.GUBERNATORIAL: ElectionConstituencyType.GOVERNORSHIP,
    ElectionType.STATE_ASSEMBLY: ElectionConstituencyType.STATE_CONSTITUENCY,
}
# What each type's areas are called, for people.
AREA_NOUN = {
    ElectionType.PRESIDENTIAL: ("country", "country"),
    ElectionType.SENATORIAL: ("senatorial district", "senatorial districts"),
    ElectionType.HOUSE_OF_REPRESENTATIVES: ("federal constituency", "federal constituencies"),
    ElectionType.GUBERNATORIAL: ("state", "states"),
    ElectionType.STATE_ASSEMBLY: ("state constituency", "state constituencies"),
}
REASON_MAX = 500
NOT_CONTESTED_OFF_CYCLE = "Off-cycle: this state's governorship election is held on another date."
NOT_CONTESTED_FCT = "The FCT has no governor."
# INEC's seat counts (2027: 1,019 assembly seats after the 2026 restorations).
SEATS_OFFICIAL = {
    ElectionType.PRESIDENTIAL: None,
    ElectionType.SENATORIAL: 109,
    ElectionType.HOUSE_OF_REPRESENTATIVES: 360,
    ElectionType.GUBERNATORIAL: 28,
    ElectionType.STATE_ASSEMBLY: 1019,
}
# "109 seats", "28 states"; the presidential election is "National".
SEAT_NOUN = {
    ElectionType.PRESIDENTIAL: None,
    ElectionType.SENATORIAL: "seats",
    ElectionType.HOUSE_OF_REPRESENTATIVES: "seats",
    ElectionType.GUBERNATORIAL: "states",
    ElectionType.STATE_ASSEMBLY: "seats",
}
# The levels the results screens drill through, from the top.
AREA_PATH = {
    ElectionType.PRESIDENTIAL: ("nigeria", "zone", "state", "lga", "ward", "polling_unit"),
    ElectionType.SENATORIAL: ("nigeria", "zone", "senatorial_district", "lga", "ward", "polling_unit"),
    ElectionType.HOUSE_OF_REPRESENTATIVES: ("nigeria", "zone", "state", "federal_constituency", "lga", "ward",
                                            "polling_unit"),
    ElectionType.GUBERNATORIAL: ("nigeria", "state", "lga", "ward", "polling_unit"),
    ElectionType.STATE_ASSEMBLY: ("nigeria", "state", "state_constituency", "ward", "polling_unit"),
}
LEVEL_LABEL = {
    "nigeria": "Nigeria", "zone": "Zone", "state": "State", "senatorial_district": "Senatorial district",
    "federal_constituency": "Federal constituency", "state_constituency": "State constituency", "lga": "LGA",
    "ward": "Ward", "polling_unit": "Polling unit",
}


# Short names for tabs and the agent's phone.
SHORT_LABEL = {
    ElectionType.PRESIDENTIAL: "Presidential",
    ElectionType.SENATORIAL: "Senate",
    ElectionType.HOUSE_OF_REPRESENTATIVES: "House of Reps",
    ElectionType.GUBERNATORIAL: "Governorship",
    ElectionType.STATE_ASSEMBLY: "State House of Assembly",
}


def short_label(election: Election) -> str:
    """"Senate", "House of Reps"; an election with no day keeps its name."""
    if election.election_day_id is None:
        return election.name
    return SHORT_LABEL.get(election.election_type, election.name)


def seat_label(election: Election, set_up: int) -> str:
    """"National", "109 seats", or "1,019 seats · 1,010 set up" when they differ."""
    noun = SEAT_NOUN.get(election.election_type)
    if noun is None:
        return "National"
    official = election.seats_official
    if official is None:
        return f"{set_up:,} {noun}"
    label = f"{official:,} {noun}"
    return label if official == set_up else f"{label} · {set_up:,} set up"


class ElectionDayError(Exception):
    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean(text: str | None) -> str:
    return " ".join((text or "").split())


def default_window(day: date) -> tuple[datetime, datetime, datetime]:
    """Check-in 06:00, late 09:00, results close next day 12:00 (Lagos)."""
    return (datetime.combine(day, DEFAULT_STARTS, LAGOS), datetime.combine(day, DEFAULT_LATE, LAGOS),
            datetime.combine(day + timedelta(days=1), DEFAULT_CLOSE, LAGOS))


def _check_window(starts: datetime, late: datetime, ends: datetime) -> None:
    for name, value in (("check-in start", starts), ("late time", late), ("results close", ends)):
        if value.tzinfo is None:
            raise ElectionDayError(f"The {name} needs a time zone.")
    if not starts < ends:
        raise ElectionDayError("Results must close after check-in opens.")
    if not starts <= late <= ends:
        raise ElectionDayError("The late time must be between check-in start and results close.")


def _audit(db, action, actor_id, entity_type, entity_id, ip, details):
    audit.record(db, action, actor_id=actor_id, entity_type=entity_type, entity_id=entity_id, ip=ip, details=details)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


# --- Days ------------------------------------------------------------------------------------


TEST_PREFIX = "TEST"


def test_name(name: str) -> str:
    """A test day's or election's name always starts with "TEST", so every
    screen, export and audit line that prints it says so."""
    return name if name.upper().startswith(TEST_PREFIX) else f"{TEST_PREFIX} {name}"


def _lagos_hours(day: ElectionDay) -> str:
    """"07:00 Sat 16 Jan to 12:00 Sun 17 Jan" (Nigeria time)."""
    def at(t: datetime) -> str:
        t = t.astimezone(LAGOS)
        return f"{t:%H:%M} {t:%a} {t.day} {t:%b}"
    return f"{at(day.starts_at)} to {at(day.ends_at)}"


def _check_separate(db: Session, *, is_test: bool, day_date: date, starts: datetime, ends: datetime,
                    exclude_id: uuid.UUID | None = None) -> None:
    """A test day never shares a date or overlaps the window of a real day,
    whichever is created or moved second."""
    where = [ElectionDay.is_test.is_(not is_test),
             or_(ElectionDay.day_date == day_date, and_(ElectionDay.starts_at < ends, ElectionDay.ends_at > starts))]
    if exclude_id is not None:
        where.append(ElectionDay.id != exclude_id)
    clash = db.scalar(select(ElectionDay).where(*where).order_by(ElectionDay.day_date).limit(1))
    if clash is not None:
        if is_test:
            raise ElectionDayError(
                f"A test day cannot share a date or overlap the window of a real election day "
                f"({day_label(clash)}). Choose another date.", 409)
        raise ElectionDayError(
            f"This day would share a date or overlap the window of a test day ({day_label(clash)}). "
            f"Move the test day first.", 409)
    if is_test:
        overlap = [ElectionDay.is_test.is_(True), ElectionDay.starts_at < ends, ElectionDay.ends_at > starts]
        if exclude_id is not None:
            overlap.append(ElectionDay.id != exclude_id)
        other = db.scalar(select(ElectionDay).where(*overlap).order_by(ElectionDay.starts_at).limit(1))
        if other is not None:
            raise ElectionDayError(
                f"This test day's hours would overlap another test day ({day_label(other)}, "
                f"{_lagos_hours(other)}). Agents would not know which one to use. Change the hours, "
                f"or archive the other test day's elections and move it first.", 409)
    if is_test and db.scalar(select(Election.id).where(
            Election.election_day_id.is_(None), Election.election_date == day_date,
            Election.archived_at.is_(None)).limit(1)) is not None:
        raise ElectionDayError("A test day cannot share a date with a real election. Choose another date.", 409)


def create_day(
    db: Session, *, name: str, day_date: date, starts_at: datetime | None = None, late_at: datetime | None = None,
    ends_at: datetime | None = None, is_test: bool = False, actor_id: uuid.UUID | None, ip: str | None = None,
) -> ElectionDay:
    name = _clean(name)
    if not name:
        raise ElectionDayError("Give the day a name.")
    if is_test:
        name = test_name(name)
    if db.scalar(select(ElectionDay.id).where(func.lower(ElectionDay.name) == name.lower(),
                                              ElectionDay.day_date == day_date)):
        raise ElectionDayError("There is already a day with that name on that date.", 409)
    d_start, d_late, d_end = default_window(day_date)
    starts, late, ends = starts_at or d_start, late_at or d_late, ends_at or d_end
    _check_window(starts, late, ends)
    _check_separate(db, is_test=is_test, day_date=day_date, starts=starts, ends=ends)
    day = ElectionDay(id=uuid.uuid4(), name=name, day_date=day_date, starts_at=starts, late_at=late, ends_at=ends,
                      is_test=is_test)
    db.add(day)
    db.flush()
    _audit(db, "election_day.created", actor_id, "election_day", day.id, ip,
           {"name": name, "date": day_date.isoformat(), "starts_at": _iso(starts), "late_at": _iso(late),
            "ends_at": _iso(ends), "is_test": is_test})
    return day


def update_day(
    db: Session, day: ElectionDay, *, name: str | None = None, day_date: date | None = None,
    starts_at: datetime | None = None, late_at: datetime | None = None, ends_at: datetime | None = None,
    actor_id: uuid.UUID | None, ip: str | None = None,
) -> ElectionDay:
    before = {"name": day.name, "date": day.day_date.isoformat(), "starts_at": _iso(day.starts_at),
              "late_at": _iso(day.late_at), "ends_at": _iso(day.ends_at)}
    if name is not None:
        if not _clean(name):
            raise ElectionDayError("Give the day a name.")
        day.name = test_name(_clean(name)) if day.is_test else _clean(name)
    if day_date is not None and day_date != day.day_date:
        # Moving the date moves the default window and every election with it.
        shift = day_date - day.day_date
        day.day_date = day_date
        if starts_at is None:
            day.starts_at += shift
        if late_at is None:
            day.late_at += shift
        if ends_at is None:
            day.ends_at += shift
        for e in day.elections:
            e.election_date = day_date
    starts, late, ends = starts_at or day.starts_at, late_at or day.late_at, ends_at or day.ends_at
    _check_window(starts, late, ends)
    _check_separate(db, is_test=day.is_test, day_date=day.day_date, starts=starts, ends=ends, exclude_id=day.id)
    day.starts_at, day.late_at, day.ends_at = starts, late, ends
    after = {"name": day.name, "date": day.day_date.isoformat(), "starts_at": _iso(starts), "late_at": _iso(late),
             "ends_at": _iso(ends)}
    changed = {k: {"before": before[k], "after": after[k]} for k in after if before[k] != after[k]}
    if changed:
        db.flush()
        _audit(db, "election_day.updated", actor_id, "election_day", day.id, ip, changed)
    return day


def make_current(db: Session, day: ElectionDay, *, actor_id: uuid.UUID | None, ip: str | None = None) -> None:
    """The current day; its first election becomes the current election (the
    room's default). Never a test day."""
    if day.is_test:
        raise ElectionDayError("A test day cannot be the current day: the room never opens on a test election.",
                               409)
    db.execute(update(ElectionDay).where(ElectionDay.id != day.id, ElectionDay.is_current.is_(True))
               .values(is_current=False))
    db.flush()
    day.is_current = True
    first = [e for e in ordered(day.elections) if e.archived_at is None]
    if first:
        db.execute(update(Election).where(Election.id != first[0].id, Election.is_current.is_(True))
                   .values(is_current=False))
        db.flush()
        first[0].is_current = True
    db.flush()
    _audit(db, "election_day.made_current", actor_id, "election_day", day.id, ip,
           {"name": day.name, "current_election": first[0].name if first else None})


def ordered(elections) -> list[Election]:
    order = list(TYPE_LABEL)
    return sorted(elections, key=lambda e: (order.index(e.election_type) if e.election_type in order else 99, e.name))


# --- Parties ---------------------------------------------------------------------------------


def _registry(db: Session, parties: list[tuple[str, str]]) -> dict[str, PoliticalParty]:
    codes = [c for c, _ in parties]
    known = {p.party_code: p for p in db.scalars(select(PoliticalParty).where(PoliticalParty.party_code.in_(codes)))}
    for code, name in parties:
        p = known.get(code)
        if p is None:
            p = PoliticalParty(party_code=code, party_name=name, abbreviation=code)
            db.add(p)
            known[code] = p
        elif p.party_name != name:
            p.party_name = name
    db.flush()
    return known


def _check_parties(parties: list[tuple[str, str]]) -> list[tuple[str, str]]:
    cleaned = []
    for code, name in parties:
        code, name = _clean(code).upper(), _clean(name)
        if not code or not name:
            raise ElectionDayError("Every party needs a code and a name.")
        if code == OTHERS_CODE:
            raise ElectionDayError(f"{OTHERS_CODE} is kept for the combined 'All other parties' figure.")
        if len(code) > 20 or len(name) > 200:
            raise ElectionDayError(f"Party {code!r}: the code is up to 20 characters, the name up to 200.")
        cleaned.append((code, name))
    codes = [c for c, _ in cleaned]
    twice = sorted({c for c in codes if codes.count(c) > 1})
    if twice:
        raise ElectionDayError(f"These codes appear twice: {', '.join(twice)}.")
    if len(cleaned) < 2:
        raise ElectionDayError("A ballot needs at least two parties.")
    return cleaned


def set_day_parties(
    db: Session, day: ElectionDay, parties: list[tuple[str, str]], *, actor_id: uuid.UUID | None, ip: str | None = None,
) -> None:
    """The day's parties, in ballot order. Each election's ballot follows; its
    tracked parties stay (a party taken off the day is no longer tracked)."""
    parties = _check_parties(parties)
    known = _registry(db, parties)
    before = [p.party.party_code for p in day.parties]
    for p in list(day.parties):
        day.parties.remove(p)
    db.flush()
    for order, (code, _) in enumerate(parties, start=1):
        day.parties.append(ElectionDayParty(party=known[code], ballot_order=order))
    db.flush()
    for election in day.elections:
        _sync_ballot(db, election, [known[c] for c, _ in parties])
    _audit(db, "election_day.parties_set", actor_id, "election_day", day.id, ip,
           {"before": before, "after": [c for c, _ in parties]})


def _sync_ballot(db: Session, election: Election, parties: list[PoliticalParty], tracked: set[str] | None = None) -> None:
    existing = {ep.party.party_code: ep for ep in election.election_parties}
    keep_tracked = {code for code, ep in existing.items() if ep.is_tracked}
    want = [p.party_code for p in parties]
    for code in [c for c in existing if c not in want]:
        election.election_parties.remove(existing.pop(code))
    for ep in existing.values():
        ep.ballot_order += 1000  # out of the way: positions never clash
    db.flush()
    tracked = tracked if tracked is not None else (keep_tracked if existing else set(DEFAULT_TRACKED))
    for order, party in enumerate(parties, start=1):
        ep = existing.get(party.party_code)
        if ep is None:
            ep = ElectionParty(party=party, ballot_order=order)
            election.election_parties.append(ep)
        ep.ballot_order = order
        ep.is_tracked = party.party_code in tracked
        ep.status = ElectionPartyStatus.ACTIVE
    db.flush()


def set_tracked(
    db: Session, election: Election, codes: list[str], *, actor_id: uuid.UUID | None, ip: str | None = None,
) -> None:
    """The parties captured one by one; the rest are 'All other parties'."""
    codes = [_clean(c).upper() for c in codes]
    on_ballot = {ep.party.party_code for ep in election.election_parties}
    if not codes:
        raise ElectionDayError("Track at least one party.")
    missing = [c for c in codes if c not in on_ballot]
    if missing:
        raise ElectionDayError(f"Not on this election's ballot: {', '.join(missing)}.")
    if len(set(codes)) == len(on_ballot):
        raise ElectionDayError("Leave at least one party for 'All other parties'.")
    before = sorted(ep.party.party_code for ep in election.election_parties if ep.is_tracked)
    for ep in election.election_parties:
        ep.is_tracked = ep.party.party_code in codes
    db.flush()
    _audit(db, "election.tracked_set", actor_id, "election", election.id, ip,
           {"election": election.name, "before": before, "after": sorted(set(codes))})


# --- Elections and their areas ------------------------------------------------------------------


def add_election(
    db: Session, day: ElectionDay, election_type: ElectionType, *, name: str | None = None,
    states: list[State] | None = None, actor_id: uuid.UUID | None, ip: str | None = None,
) -> Election:
    """Add an election of a type to the day; its areas come from the type.
    ``states`` limits it to those states: test days only (e.g. a
    Plateau-only test presidential election)."""
    if election_type not in TYPE_LABEL:
        raise ElectionDayError("Choose Presidential, Senate, House of Representatives, Governorship or "
                               "State House of Assembly.")
    if any(e.election_type == election_type for e in day.elections):
        raise ElectionDayError(f"This day already has a {TYPE_LABEL[election_type]} election.", 409)
    if states and not day.is_test:
        raise ElectionDayError("Only a test election can be limited to states. A real election covers all its "
                               "areas; leave an area out instead.")
    name = _clean(name) or f"{TYPE_LABEL[election_type]} {day.day_date.year}"
    if day.is_test:
        name = test_name(name)
    election = Election(id=uuid.uuid4(), name=name, election_type=election_type, election_date=day.day_date,
                        status=ElectionStatus.SCHEDULED, election_day_id=day.id, settings={},
                        seats_official=None if states else SEATS_OFFICIAL.get(election_type), is_test=day.is_test)
    db.add(election)
    db.flush()
    _sync_ballot(db, election, [p.party for p in day.parties], tracked=set(DEFAULT_TRACKED))
    areas = create_areas(db, election, states=states)
    db.refresh(day)
    details = {"day": day.name, "type": TYPE_LABEL[election_type], "name": name, "areas": areas,
               "is_test": day.is_test}
    if states:
        details["limited_to_states"] = sorted(s.name for s in states)
    _audit(db, "election.added", actor_id, "election", election.id, ip, details)
    return election


def create_areas(db: Session, election: Election, *, states: list[State] | None = None) -> int:
    """The election's areas from its type and the national areas held. With
    ``states`` (a test election) only the areas in those states; a
    presidential election limited to states gets one area per state."""
    kind = AREA_TYPE[election.election_type]
    rows: list[dict] = []
    ids = [s.id for s in states] if states else None

    def within(statement):
        return statement.where(State.id.in_(ids)) if ids else statement

    if election.election_type == ElectionType.PRESIDENTIAL:
        if states:
            for s in sorted(states, key=lambda s: s.name):
                rows.append({"code": s.code, "name": s.name, "state_id": s.id})
        else:
            rows.append({"code": "NG", "name": "Nigeria"})
    elif election.election_type == ElectionType.SENATORIAL:
        for d, s in db.execute(within(select(SenatorialDistrict, State)
                                      .join(State, State.id == SenatorialDistrict.state_id))):
            rows.append({"code": str(d.id), "name": f"{d.name} ({s.name})", "senatorial_district_id": d.id})
    elif election.election_type == ElectionType.HOUSE_OF_REPRESENTATIVES:
        for f, s in db.execute(within(select(FederalConstituency, State)
                                      .join(State, State.id == FederalConstituency.state_id))):
            rows.append({"code": str(f.id), "name": f"{f.name} ({s.name})", "federal_constituency_id": f.id})
    elif election.election_type == ElectionType.GUBERNATORIAL:
        # Every state is listed; the off-cycle states and the FCT say why
        # there is no election there on this day.
        for s in db.scalars(within(select(State))):
            reason = (NOT_CONTESTED_FCT if s.name.upper() == FCT
                      else NOT_CONTESTED_OFF_CYCLE if s.name.upper() in OFF_CYCLE_GOVERNORSHIP else None)
            rows.append({"code": s.code, "name": s.name, "state_id": s.id, "not_contested_reason": reason})
    elif election.election_type == ElectionType.STATE_ASSEMBLY:
        for a, s in db.execute(within(select(StateConstituency, State)
                                      .join(State, State.id == StateConstituency.state_id))):
            rows.append({"code": str(a.id), "name": f"{a.name} ({s.name})", "state_constituency_id": a.id})
    for r in rows:
        db.add(ElectionConstituency(election_id=election.id, constituency_type=kind, **r))
    db.flush()
    return len(rows)


def _area(db: Session, election: Election, area_id: uuid.UUID) -> ElectionConstituency:
    area = db.get(ElectionConstituency, area_id)
    if area is None or area.election_id != election.id:
        raise ElectionDayError("Area not found in this election.", 404)
    return area


def leave_out(
    db: Session, election: Election, area_id: uuid.UUID, reason: str, *, actor_id: uuid.UUID | None,
    ip: str | None = None,
) -> ElectionConstituency:
    reason = _clean(reason)
    if not reason:
        raise ElectionDayError("Say why the area is left out (e.g. INEC postponed the election there).")
    if len(reason) > REASON_MAX:
        raise ElectionDayError(f"Keep the reason to {REASON_MAX} characters.")
    area = _area(db, election, area_id)
    if election.election_type == ElectionType.PRESIDENTIAL:
        raise ElectionDayError("The presidential election covers the whole country; it cannot be left out.", 409)
    if area.not_contested_reason is not None:
        raise ElectionDayError("There is no election here on this day; nothing to leave out.", 409)
    if area.left_out_at is not None:
        raise ElectionDayError("This area is already left out.", 409)
    area.left_out_at, area.left_out_reason, area.left_out_by_id = _now(), reason, actor_id
    db.flush()
    _audit(db, "election.area_left_out", actor_id, "election", election.id, ip,
           {"election": election.name, "area": area.name, "area_id": str(area.id), "reason": reason})
    return area


def restore(
    db: Session, election: Election, area_id: uuid.UUID, *, actor_id: uuid.UUID | None, ip: str | None = None,
) -> ElectionConstituency:
    area = _area(db, election, area_id)
    if area.left_out_at is None:
        raise ElectionDayError("This area is in the election.", 409)
    was = area.left_out_reason
    area.left_out_at = area.left_out_reason = area.left_out_by_id = None
    db.flush()
    _audit(db, "election.area_restored", actor_id, "election", election.id, ip,
           {"election": election.name, "area": area.name, "area_id": str(area.id), "was_left_out_for": was})
    return area


# --- Candidates (optional) ----------------------------------------------------------------------


def add_candidate(
    db: Session, election: Election, area_id: uuid.UUID, name: str, party_code: str, *,
    actor_id: uuid.UUID | None, ip: str | None = None,
) -> ElectionCandidate:
    name = _clean(name)
    if not name or len(name) > 200:
        raise ElectionDayError("Give the candidate's name (up to 200 characters).")
    area = _area(db, election, area_id)
    ep = next((p for p in election.election_parties if p.party.party_code == _clean(party_code).upper()), None)
    if ep is None:
        raise ElectionDayError("That party is not on this election's ballot.")
    if db.scalar(select(ElectionCandidate.id).where(ElectionCandidate.election_constituency_id == area.id,
                                                    ElectionCandidate.election_party_id == ep.id)):
        raise ElectionDayError(f"{ep.party.party_code} already has a candidate here.", 409)
    person = Candidate(candidate_name=name)
    db.add(person)
    db.flush()
    row = ElectionCandidate(election_id=election.id, election_constituency_id=area.id, candidate_id=person.id,
                            election_party_id=ep.id, ballot_position=ep.ballot_order,
                            status=ElectionCandidateStatus.APPROVED)
    db.add(row)
    db.flush()
    named = db.scalar(select(func.count()).select_from(ElectionCandidate)
                      .where(ElectionCandidate.election_constituency_id == area.id)) or 0
    if (area.candidate_count or 0) < named:
        area.candidate_count = named
    _audit(db, "election.candidate_added", actor_id, "election", election.id, ip,
           {"election": election.name, "area": area.name, "party": ep.party.party_code, "name": name})
    return row


def remove_candidate(
    db: Session, election: Election, candidate_id: uuid.UUID, *, actor_id: uuid.UUID | None, ip: str | None = None,
) -> None:
    row = db.get(ElectionCandidate, candidate_id)
    if row is None or row.election_id != election.id:
        raise ElectionDayError("Candidate not found in this election.", 404)
    details = {"election": election.name, "area": row.constituency.name,
               "party": row.election_party.party.party_code if row.election_party else None,
               "name": row.candidate.candidate_name}
    db.delete(row)
    db.flush()
    _audit(db, "election.candidate_removed", actor_id, "election", election.id, ip, details)


def set_candidate_count(
    db: Session, election: Election, area_id: uuid.UUID, count: int | None, *, actor_id: uuid.UUID | None,
    ip: str | None = None,
) -> ElectionConstituency:
    """How many candidates stand in the area (None: not known)."""
    if count is not None and not 0 <= count <= 200:
        raise ElectionDayError("A candidate count is between 0 and 200.")
    area = _area(db, election, area_id)
    before = area.candidate_count
    area.candidate_count = count
    db.flush()
    _audit(db, "election.candidate_count_set", actor_id, "election", election.id, ip,
           {"election": election.name, "area": area.name, "before": before, "after": count})
    return area


def set_seats(
    db: Session, election: Election, seats: int | None, *, actor_id: uuid.UUID | None, ip: str | None = None,
) -> None:
    """INEC's seat count for the election (None for a national election)."""
    if seats is not None and not 1 <= seats <= 5000:
        raise ElectionDayError("A seat count is between 1 and 5,000.")
    before = election.seats_official
    election.seats_official = seats
    db.flush()
    _audit(db, "election.seats_set", actor_id, "election", election.id, ip,
           {"election": election.name, "before": before, "after": seats})


# --- Which elections a polling unit gets ----------------------------------------------------------


@dataclass
class PuAreas:
    state_id: uuid.UUID | None = None
    district_id: uuid.UUID | None = None
    federal_id: uuid.UUID | None = None
    assembly_id: uuid.UUID | None = None


def pu_areas(db: Session, pu_id: uuid.UUID) -> PuAreas | None:
    row = db.execute(
        select(LGA.state_id, LGA.senatorial_district_id, Ward.federal_constituency_id, Ward.state_constituency_id)
        .select_from(PollingUnit).join(Ward, Ward.id == PollingUnit.ward_id).join(LGA, LGA.id == Ward.lga_id)
        .where(PollingUnit.id == pu_id)
    ).first()
    return PuAreas(*row) if row else None


def covers(db: Session, election: Election, pu_id: uuid.UUID | None, areas: PuAreas | None = None) -> bool:
    """Does this polling unit vote in this election? An election with no day
    (older rehearsals) covers the states it was given as areas
    (``give_state``), or every polling unit if it has none."""
    if pu_id is None:
        return True
    if election.election_day_id is None and db.scalar(
            select(ElectionConstituency.id).where(ElectionConstituency.election_id == election.id).limit(1)) is None:
        return True
    areas = areas or pu_areas(db, pu_id)
    if areas is None:
        return False
    if election.election_day_id is None:
        match = ElectionConstituency.state_id == areas.state_id
        return db.scalar(select(ElectionConstituency.id).where(
            ElectionConstituency.election_id == election.id, match, ElectionConstituency.left_out_at.is_(None),
            ElectionConstituency.not_contested_reason.is_(None),
        ).limit(1)) is not None
    match = {
        # The whole country (an area with no state). A test election limited
        # to states has one area per state; a real presidential area never
        # has a state (database trigger), so real elections are unchanged.
        ElectionType.PRESIDENTIAL: and_(
            ElectionConstituency.constituency_type == ElectionConstituencyType.PRESIDENTIAL,
            or_(ElectionConstituency.state_id.is_(None), ElectionConstituency.state_id == areas.state_id)),
        ElectionType.SENATORIAL: ElectionConstituency.senatorial_district_id == areas.district_id,
        ElectionType.HOUSE_OF_REPRESENTATIVES: ElectionConstituency.federal_constituency_id == areas.federal_id,
        ElectionType.GUBERNATORIAL: ElectionConstituency.state_id == areas.state_id,
        ElectionType.STATE_ASSEMBLY: ElectionConstituency.state_constituency_id == areas.assembly_id,
    }.get(election.election_type)
    if match is None:
        return False
    return db.scalar(select(ElectionConstituency.id).where(
        ElectionConstituency.election_id == election.id, match, ElectionConstituency.left_out_at.is_(None),
        ElectionConstituency.not_contested_reason.is_(None),
    ).limit(1)) is not None


@dataclass
class DoubleForm:
    date: date
    type_label: str
    first: str
    second: str
    polling_units: int


def double_forms(db: Session) -> list[DoubleForm]:
    """Pairs of elections in use (not archived) of the same type on the same
    date that both cover a polling unit: its agent would get two forms of the
    same kind (e.g. an older Plateau governorship rehearsal dated 6 Feb 2027
    beside Governorship 2027). Each with how many polling units it affects."""
    from itertools import combinations

    from app.services.election_areas import covered_clause

    groups: dict[tuple, list[Election]] = {}
    for e in db.scalars(select(Election).where(Election.archived_at.is_(None)).order_by(Election.name)):
        groups.setdefault((e.election_date, e.election_type), []).append(e)
    out = []
    for (when, kind), elections in sorted(groups.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
        for a, b in combinations(elections, 2):
            n = db.scalar(
                select(func.count(PollingUnit.id)).select_from(PollingUnit)
                .join(Ward, Ward.id == PollingUnit.ward_id).join(LGA, LGA.id == Ward.lga_id)
                .where(PollingUnit.is_active.is_(True), covered_clause(a), covered_clause(b))
            ) or 0
            if n:
                out.append(DoubleForm(when, TYPE_LABEL.get(kind, str(kind)), a.name, b.name, n))
    return out


def give_state(db: Session, election: Election, state: State, *, actor_id: uuid.UUID | None,
               ip: str | None = None) -> bool:
    """An election with no day covers only the states given to it this way
    (before the national areas are loaded, so a Plateau rehearsal stays
    Plateau's). False if it already has that state. Audited."""
    if election.election_day_id is not None:
        raise ElectionDayError("This election belongs to an election day: its areas come from its type.")
    if db.scalar(select(ElectionConstituency.id).where(
            ElectionConstituency.election_id == election.id, ElectionConstituency.state_id == state.id)) is not None:
        return False
    kind = (ElectionConstituencyType.GOVERNORSHIP if election.election_type == ElectionType.GUBERNATORIAL
            else ElectionConstituencyType.OTHER)
    db.add(ElectionConstituency(election_id=election.id, constituency_type=kind, code=state.code, name=state.name,
                                state_id=state.id))
    db.flush()
    _audit(db, "election.state_given", actor_id, "election", election.id, ip,
           {"election": election.name, "state": state.name, "state_code": state.code})
    return True


def pu_area_names(db: Session, pu_id: uuid.UUID) -> dict[str, str]:
    """The polling unit's areas by level, for people: state, senatorial
    district, federal and state constituency, LGA."""
    from app.models.geography import FederalConstituency, SenatorialDistrict, StateConstituency

    row = db.execute(
        select(State.name, SenatorialDistrict.name, FederalConstituency.name, StateConstituency.name, LGA.name)
        .select_from(PollingUnit).join(Ward, Ward.id == PollingUnit.ward_id).join(LGA, LGA.id == Ward.lga_id)
        .join(State, State.id == LGA.state_id)
        .outerjoin(SenatorialDistrict, SenatorialDistrict.id == LGA.senatorial_district_id)
        .outerjoin(FederalConstituency, FederalConstituency.id == Ward.federal_constituency_id)
        .outerjoin(StateConstituency, StateConstituency.id == Ward.state_constituency_id)
        .where(PollingUnit.id == pu_id)
    ).first()
    if row is None:
        return {}
    keys = ("state", "senatorial_district", "federal_constituency", "state_constituency", "lga")
    return {k: v for k, v in zip(keys, row) if v}


def election_area_name(election: Election, names: dict[str, str]) -> str | None:
    """The election's area holding the polling unit, as people say it:
    "Nigeria" (Presidential), the state (Governorship), the senatorial
    district, the federal or the state constituency."""
    if election.election_day_id is None:
        return names.get("state")
    return {
        ElectionType.PRESIDENTIAL: "Nigeria",
        ElectionType.SENATORIAL: names.get("senatorial_district"),
        ElectionType.HOUSE_OF_REPRESENTATIVES: names.get("federal_constituency"),
        ElectionType.GUBERNATORIAL: names.get("state"),
        ElectionType.STATE_ASSEMBLY: names.get("state_constituency"),
    }.get(election.election_type)


def covering(db: Session, elections: list[Election], pu_id: uuid.UUID | None) -> list[Election]:
    areas = pu_areas(db, pu_id) if pu_id else None
    return [e for e in elections if covers(db, e, pu_id, areas)]


# --- The agent's day: the window, not the date ----------------------------------------------------


def active_day(db: Session, now: datetime | None = None) -> ElectionDay | None:
    """The day whose window holds ``now`` (the current one first if two overlap)."""
    now = now or _now()
    return db.scalar(
        select(ElectionDay).where(ElectionDay.starts_at <= now, ElectionDay.ends_at > now)
        .order_by(ElectionDay.is_current.desc(), ElectionDay.starts_at)
        .options(selectinload(ElectionDay.elections))
    )


def agent_active_day(db: Session, agent_id: uuid.UUID | None, now: datetime | None = None) -> ElectionDay | None:
    """The day in progress for one agent. Usually the one open day. When more
    than one day's window holds ``now`` (a rehearsal and its replacement),
    the newest-starting open day the agent is listed on: an active polling-unit
    assignment on a non-archived election of the day, or an active ward/LGA
    assignment on a day with a non-archived election. On none of them: the
    current day, else the earliest open day (``active_day``), so the phone can
    say "not on the list". The room's default day is not this (``room_day``)."""
    from app.models.collation import CoalitionAssignment
    from app.models.agents import AgentAssignment

    now = now or _now()
    open_days = list(db.scalars(
        select(ElectionDay).where(ElectionDay.starts_at <= now, ElectionDay.ends_at > now)
        .order_by(ElectionDay.starts_at.desc(), ElectionDay.id)
        .options(selectinload(ElectionDay.elections))
    ))
    if len(open_days) <= 1 or agent_id is None:
        return active_day(db, now) if open_days else None
    ids = [d.id for d in open_days]
    on_pu_list = select(AgentAssignment.election_day_id).join(
        Election, Election.id == AgentAssignment.election_id).where(
        AgentAssignment.agent_id == agent_id, AgentAssignment.ended_at.is_(None),
        AgentAssignment.election_day_id.in_(ids), Election.archived_at.is_(None))
    live_day = select(Election.election_day_id).where(
        Election.election_day_id.in_(ids), Election.archived_at.is_(None))
    on_area_list = select(CoalitionAssignment.election_day_id).where(
        CoalitionAssignment.agent_id == agent_id, CoalitionAssignment.ended_at.is_(None),
        CoalitionAssignment.election_day_id.in_(live_day))
    listed = set(db.scalars(on_pu_list.union(on_area_list)))
    chosen = next((d for d in open_days if d.id in listed), None)
    return chosen if chosen is not None else active_day(db, now)


def next_day(db: Session, now: datetime | None = None) -> ElectionDay | None:
    now = now or _now()
    return db.scalar(select(ElectionDay).where(ElectionDay.starts_at > now).order_by(ElectionDay.starts_at)
                     .options(selectinload(ElectionDay.elections)))


def day_elections(day: ElectionDay) -> list[Election]:
    return ordered(day.elections)


# --- Seed: the 2027 general elections ---------------------------------------------------------------

SEED_DAYS = (
    ("Presidential & National Assembly", date(2027, 1, 16),
     (ElectionType.PRESIDENTIAL, ElectionType.SENATORIAL, ElectionType.HOUSE_OF_REPRESENTATIVES)),
    ("Governorship & State House of Assembly", date(2027, 2, 6),
     (ElectionType.GUBERNATORIAL, ElectionType.STATE_ASSEMBLY)),
)


def day_label(day: ElectionDay) -> str:
    """"Presidential & National Assembly · Sat 16 Jan 2027"."""
    d = day.day_date
    return f"{day.name} · {d.strftime('%a')} {d.day} {d.strftime('%b %Y')}"


@dataclass
class SeedResult:
    days_created: list[str] = field(default_factory=list)
    elections_created: list[tuple[str, str, int]] = field(default_factory=list)  # day, election, areas
    already: list[str] = field(default_factory=list)


def seed_2027(db: Session, parties: list[tuple[str, str]], *, dry_run: bool) -> SeedResult:
    """The two 2027 days and their five elections (check-in 06:00, late 09:00,
    results close next day 12:00 Lagos). Running it again adds only what is missing."""
    out = SeedResult()
    for name, when, types in SEED_DAYS:
        day = db.scalar(select(ElectionDay).where(ElectionDay.name == name, ElectionDay.day_date == when))
        if day is None:
            day = create_day(db, name=name, day_date=when, actor_id=None)
            set_day_parties(db, day, parties, actor_id=None)
            out.days_created.append(name)
        else:
            out.already.append(name)
        for t in types:
            if any(e.election_type == t for e in day.elections):
                out.already.append(f"{name}: {TYPE_LABEL[t]}")
                continue
            e = add_election(db, day, t, actor_id=None)
            areas = db.scalar(select(func.count()).select_from(ElectionConstituency)
                              .where(ElectionConstituency.election_id == e.id))
            out.elections_created.append((name, e.name, areas))
    if dry_run:
        db.rollback()
    else:
        db.commit()
    return out
