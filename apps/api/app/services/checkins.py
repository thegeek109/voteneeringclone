"""Agent check-in on arrival, and "Accreditation started" / "Voting started"
(spec 8.1).

Who may check in for a PU is decided by agents.assignment_at_capture, the
same rule as photos and results. One check-in per assignment per election;
pressing again returns the first one. The position is compared with the PU
location when we hold one; a far position is a note for staff, never a
refusal. Times are stored in UTC; text for people is in Nigeria time.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from geoalchemy2 import Geography
from sqlalchemy import and_, cast, exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models.agents import AgentAssignment
from app.models.auth import User
from app.models.checkins import STATUS_KIND_LABELS, CheckIn, StatusKind, StatusUpdate
from app.models.election import Election
from app.models.geography import LGA, PollingUnit, Ward
from app.services import audit
from app.services.agents import (
    AssignmentMatch,
    CapturedInFuture,
    NO_PU,
    NOT_LISTED,
    active_assignment_for_agent,
    assignment_at_capture,
    day_assignments,
    list_clause,
    find_pu,
)
from app.services.elections import checkin_late_at, checkin_opens_at, lagos_text, settings_of
from app.services.scope import ward_clause


class CheckInError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class Arrival:
    """What the phone sends when the agent presses "I have arrived"."""

    idempotency_key: uuid.UUID
    pu_code: str
    client_at: datetime  # phone clock when pressed
    latitude: float | None = None
    longitude: float | None = None
    gps_accuracy_m: float | None = None


@dataclass(frozen=True)
class StatusTap:
    idempotency_key: uuid.UUID
    pu_code: str
    kind: StatusKind
    client_at: datetime


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def _arrival_hash(req: Arrival) -> str:
    return _hash({
        "kind": "arrival", "pu": req.pu_code, "at": req.client_at.isoformat(),
        "lat": req.latitude, "lon": req.longitude, "acc": req.gps_accuracy_m,
    })


def _tap_hash(req: StatusTap) -> str:
    return _hash({"kind": req.kind.value, "pu": req.pu_code, "at": req.client_at.isoformat()})


KEY_REUSED = (
    "This key was already used for something else. The app must make a new key for a new "
    "press."
)


def _allowed(db: Session, agent: User, pu: PollingUnit, at: datetime,
             now: datetime | None, election: Election) -> AssignmentMatch:
    """Check-in and status taps: the agent holds the polling unit for any
    election of the day (one check-in covers all of them); an election with
    no day: its own (day-less) list."""
    from app.services.election_days import day_elections

    elections = ([e for e in day_elections(election.election_day) if e.archived_at is None]
                 if election.election_day_id is not None else [election])
    match = None
    try:
        for e in elections or [election]:
            match = assignment_at_capture(db, agent.id, pu.id, at, election=e, now=now)
            if match is not None:
                break
    except CapturedInFuture:
        raise CheckInError(
            "The phone's time is ahead of the server's clock. Set the phone's date and time "
            "to automatic, then press again.",
            422,
        ) from None
    if match is None:
        raise CheckInError("This polling unit is not assigned to you. Call the situation room.", 403)
    return match


def _find_pu(db: Session, code: str) -> PollingUnit:
    pu = find_pu(db, code)
    if pu is None:
        raise CheckInError("That polling unit code is not on our list.", 404)
    return pu


def _check_in_for(db: Session, election: Election, agent_id: uuid.UUID) -> CheckIn | None:
    """The agent's check-in on the election's date: one per agent per date,
    covering every election they hold that day."""
    return db.scalar(select(CheckIn).where(
        CheckIn.election_date == election.election_date, CheckIn.agent_id == agent_id
    ))


def _distance_m(db: Session, pu: PollingUnit, lat: float, lon: float) -> float | None:
    """Metres between the position and the PU location (None if we hold none)."""
    point = cast(func.ST_SetSRID(func.ST_MakePoint(lon, lat), 4326), Geography)
    value = db.scalar(
        select(func.ST_Distance(PollingUnit.location, point)).where(PollingUnit.id == pu.id)
    )
    return None if value is None else round(float(value), 1)


# --- The agent --------------------------------------------------------------------------


def check_in(
    db: Session, agent: User, election: Election, req: Arrival, *,
    ip: str | None, now: datetime | None = None,
) -> tuple[CheckIn, bool]:
    """Record the agent's arrival. Returns (check-in, created). Commits."""
    request_hash = _arrival_hash(req)
    replay = db.scalar(select(CheckIn).where(CheckIn.idempotency_key == req.idempotency_key))
    if replay is not None:
        if replay.agent_id != agent.id or replay.request_sha256 != request_hash:
            raise CheckInError(KEY_REUSED, 409)
        return replay, False

    pu = _find_pu(db, req.pu_code)
    opens = checkin_opens_at(election)
    if (now or _now()) < opens:
        raise CheckInError(
            f"Check-in opens at {lagos_text(opens, with_date=True)} (Nigeria time). "
            "Press again when you reach your polling unit on election day.",
            409,
        )
    if (req.latitude is None) != (req.longitude is None):
        raise CheckInError("Send both latitude and longitude, or neither.", 422)
    match = _allowed(db, agent, pu, req.client_at, now, election)
    existing = _check_in_for(db, election, agent.id)
    if existing is not None:
        return existing, False

    has_position = req.latitude is not None
    row = CheckIn(
        id=uuid.uuid4(),
        election_id=election.id,
        election_date=election.election_date,
        agent_id=agent.id,
        assignment_id=match.assignment.id,
        polling_unit_id=pu.id,
        on_ended_assignment=match.ended,
        idempotency_key=req.idempotency_key,
        request_sha256=request_hash,
        client_at=req.client_at,
        latitude=req.latitude,
        longitude=req.longitude,
        gps_accuracy_m=req.gps_accuracy_m if has_position else None,
        distance_m=_distance_m(db, pu, req.latitude, req.longitude) if has_position else None,
    )
    db.add(row)
    try:
        db.flush()
        audit.record(
            db, "checkin.arrived", actor_id=agent.id, entity_type="check_in", entity_id=row.id,
            ip=ip,
            details={
                "pu_code": pu.full_code, "election_id": str(election.id),
                "assignment_id": str(match.assignment.id),
                "client_at": req.client_at.isoformat(),
                "position": has_position, "gps_accuracy_m": row.gps_accuracy_m,
                "distance_m": row.distance_m,
                "position_note": position_note(row, settings_of(election).checkin_far_m)[0],
            },
        )
        if match.ended:
            audit.record(
                db, "checkin.accepted_on_ended_assignment", actor_id=agent.id,
                entity_type="check_in", entity_id=row.id, ip=ip,
                details={
                    "pu_code": pu.full_code, "assignment_id": str(match.assignment.id),
                    "assigned_at": match.assignment.assigned_at.isoformat(),
                    "ended_at": match.assignment.ended_at.isoformat(),
                    "client_at": req.client_at.isoformat(),
                },
            )
        db.commit()
    except IntegrityError:
        # Sent twice at once: return whichever arrived first.
        db.rollback()
        first = db.scalar(select(CheckIn).where(CheckIn.idempotency_key == req.idempotency_key))
        if first is not None and first.agent_id == agent.id and first.request_sha256 == request_hash:
            return first, False
        existing = _check_in_for(db, election, agent.id)
        if existing is not None:
            return existing, False
        raise
    return row, True


def status_tap(
    db: Session, agent: User, election: Election, req: StatusTap, *,
    ip: str | None, now: datetime | None = None,
) -> tuple[StatusUpdate, bool]:
    """"Accreditation started" or "Voting started", once each after check-in.
    Either order: in Nigeria both usually start together. Commits."""
    request_hash = _tap_hash(req)
    replay = db.scalar(select(StatusUpdate).where(StatusUpdate.idempotency_key == req.idempotency_key))
    if replay is not None:
        if replay.agent_id != agent.id or replay.request_sha256 != request_hash:
            raise CheckInError(KEY_REUSED, 409)
        return replay, False

    pu = _find_pu(db, req.pu_code)
    match = _allowed(db, agent, pu, req.client_at, now, election)
    arrived = _check_in_for(db, election, agent.id)
    if arrived is None:
        raise CheckInError('Press "I have arrived" first, then this.', 409)
    check_in_id = arrived.id
    existing = db.scalar(select(StatusUpdate).where(
        StatusUpdate.check_in_id == arrived.id, StatusUpdate.kind == req.kind
    ))
    if existing is not None:
        return existing, False

    row = StatusUpdate(
        id=uuid.uuid4(), check_in_id=arrived.id, agent_id=agent.id, kind=req.kind,
        on_ended_assignment=match.ended, idempotency_key=req.idempotency_key,
        request_sha256=request_hash, client_at=req.client_at,
    )
    db.add(row)
    try:
        db.flush()
        audit.record(
            db, "checkin.status_update", actor_id=agent.id, entity_type="check_in",
            entity_id=arrived.id, ip=ip,
            details={
                "status_update_id": str(row.id), "kind": req.kind.value,
                "pu_code": pu.full_code, "client_at": req.client_at.isoformat(),
                "on_ended_assignment": match.ended,
            },
        )
        db.commit()
    except IntegrityError:
        # Sent twice at once: return whichever arrived first.
        db.rollback()
        first = db.scalar(select(StatusUpdate).where(
            StatusUpdate.check_in_id == check_in_id, StatusUpdate.kind == req.kind
        ))
        if first is not None:
            return first, False
        raise
    return row, True


@dataclass
class AgentState:
    state: str  # not_assigned | not_arrived | arrived | accreditation_started | voting_started
    message: str
    opens_at: datetime
    is_open: bool
    pu_code: str | None
    check_in: CheckIn | None


def agent_state(db: Session, agent: User, election: Election, *,
                now: datetime | None = None) -> AgentState:
    opens = checkin_opens_at(election)
    is_open = (now or _now()) >= opens
    if election.election_day_id is not None:
        held = day_assignments(db, agent.id, election.election_day_id)
        assignment = held[0] if held else None
    else:
        assignment = active_assignment_for_agent(db, agent.id, election)
    if assignment is None:
        return AgentState(
            "not_assigned", NOT_LISTED if election.election_day_id else NO_PU,
            opens, is_open, None, None,
        )
    pu_code = assignment.polling_unit.full_code
    row = db.scalar(
        select(CheckIn)
        .where(CheckIn.election_date == election.election_date, CheckIn.agent_id == agent.id)
        .options(selectinload(CheckIn.updates))
    )
    if row is None:
        message = (
            'Not arrived yet. Press "I have arrived" when you reach your polling unit.'
            if is_open else
            f"Not arrived yet. Check-in opens at {lagos_text(opens, with_date=True)}."
        )
        return AgentState("not_arrived", message, opens, is_open, pu_code, None)
    kinds = {u.kind: u for u in row.updates}
    parts = [f"You arrived at {lagos_text(row.client_at)}."]
    for kind in (StatusKind.ACCREDITATION_STARTED, StatusKind.VOTING_STARTED):
        if kind in kinds:
            parts.append(f"{STATUS_KIND_LABELS[kind]} at {lagos_text(kinds[kind].client_at)}.")
    state = (
        "voting_started" if StatusKind.VOTING_STARTED in kinds
        else "accreditation_started" if StatusKind.ACCREDITATION_STARTED in kinds
        else "arrived"
    )
    return AgentState(state, " ".join(parts), opens, is_open, pu_code, row)


@dataclass(frozen=True)
class DayArrival:
    """One agent's day for the Agents screen: arrived (or not), and the taps."""

    arrived_at: datetime | None
    accreditation_started_at: datetime | None
    voting_started_at: datetime | None


def arrivals(db: Session, election: Election, agent_ids: list[uuid.UUID], *,
             now: datetime | None = None) -> dict[uuid.UUID, "DayArrival"]:
    """Each agent's check-in on the election's date (one per agent per day),
    with the two status taps, at the times the phone recorded them. Empty
    before check-in opens (nobody can have arrived yet). One query."""
    if not agent_ids or (now or _now()) < checkin_opens_at(election):
        return {}
    rows = db.scalars(
        select(CheckIn)
        .where(CheckIn.election_date == election.election_date, CheckIn.agent_id.in_(agent_ids))
        .options(selectinload(CheckIn.updates))
    ).all()
    found = {}
    for row in rows:
        kinds = {u.kind: u.client_at for u in row.updates}
        found[row.agent_id] = DayArrival(row.client_at, kinds.get(StatusKind.ACCREDITATION_STARTED),
                                      kinds.get(StatusKind.VOTING_STARTED))
    empty = DayArrival(None, None, None)
    return {a: found.get(a, empty) for a in agent_ids}


# --- Notes for staff -----------------------------------------------------------------------


def _distance_text(metres: float) -> str:
    if metres < 1000:
        return f"about {max(10, round(metres / 10) * 10):,} m"
    return f"about {metres / 1000:.1f} km"


def position_note(row: CheckIn, far_m: int) -> tuple[str, str]:
    """(code, message): no_position | no_pu_location | near | far. Information
    only; nothing is refused because of it."""
    if row.latitude is None:
        return "no_position", "No position: the phone did not share its location."
    if row.distance_m is None:
        return (
            "no_pu_location",
            "Position recorded, but we hold no location for this polling unit, so it was "
            "not compared.",
        )
    accuracy = (
        f" (GPS accurate to {_distance_text(row.gps_accuracy_m)})"
        if row.gps_accuracy_m is not None else ""
    )
    if row.distance_m > far_m:
        return (
            "far",
            f"Checked in {_distance_text(row.distance_m)} from the polling unit{accuracy}. "
            "Information only: call the agent if this is unexpected.",
        )
    return "near", f"Checked in {_distance_text(row.distance_m)} from the polling unit{accuracy}."


# --- The situation room --------------------------------------------------------------------


def _active_assignment_join(election: Election):
    """The polling unit's agent on the election's list."""
    return and_(AgentAssignment.polling_unit_id == PollingUnit.id, AgentAssignment.ended_at.is_(None),
                list_clause(election))


def _check_in_join(election: Election):
    """That agent's check-in on the election's date: one per agent per day,
    covering every election they hold (an agent moved later that day keeps
    it, since they cannot check in twice)."""
    return and_(CheckIn.agent_id == AgentAssignment.agent_id,
                CheckIn.election_date == election.election_date)


@dataclass
class AreaCount:
    id: uuid.UUID
    code: str
    name: str
    lga_code: str
    lga_name: str
    polling_units: int  # active PUs in the area
    with_agent: int  # PUs with an assigned agent now
    arrived: int  # of those, the agent has checked in for this election
    not_arrived: int
    no_agent: int


def summary(db: Session, user: User, election: Election, *, areas: bool = True) -> tuple[list[AreaCount], list[AreaCount]]:
    """Arrived / not arrived per LGA and per ward, in the user's scope, for the
    polling units the election covers. Each PU counts once: its current agent
    has checked in or not. With ``areas=False``, one row with the totals (the
    Overview tile; nationally the lists are 774 LGAs and 8,809 wards)."""
    from app.services.election_areas import covered_clause

    def rows(*group):
        query = (
            select(
                *group,
                func.count(PollingUnit.id),
                func.count(AgentAssignment.id),
                func.count(CheckIn.id),
            )
            .select_from(PollingUnit)
            .join(Ward, Ward.id == PollingUnit.ward_id)
            .join(LGA, LGA.id == Ward.lga_id)
            .outerjoin(AgentAssignment, _active_assignment_join(election))
            .outerjoin(CheckIn, _check_in_join(election))
            .where(PollingUnit.is_active.is_(True), ward_clause(user), covered_clause(election))
            .group_by(*group)
        )
        return db.execute(query).all()

    def area(id_, code, name, lga_code, lga_name, pus, agents, arrived):
        return AreaCount(id_, code, name, lga_code, lga_name, pus, agents, arrived,
                         agents - arrived, pus - agents)

    if not areas:
        (p, a, r), = [tuple(x) for x in rows()] or [(0, 0, 0)]
        return [area(uuid.UUID(int=0), "", "All", "", "All", p, a, r)], []
    lgas = sorted(
        (area(i, c, n, c, n, p, a, r) for i, c, n, p, a, r in rows(LGA.id, LGA.code, LGA.name)),
        key=lambda x: x.code,
    )
    wards = sorted(
        (area(*r) for r in rows(Ward.id, Ward.code, Ward.name, LGA.code, LGA.name)),
        key=lambda x: (x.lga_code, x.code),
    )
    return lgas, wards


def not_arrived(
    db: Session, user: User, election: Election, *, page: int = 1, page_size: int = 100,
) -> tuple[int, list[AgentAssignment]]:
    """Agents with a polling unit the election covers who have not checked in
    for it, in the user's scope, by LGA, ward and PU: (total, one page)."""
    from app.services.election_areas import covered_clause

    checked_in = exists().where(_check_in_join(election))
    query = (
        select(AgentAssignment)
        .join(PollingUnit, PollingUnit.id == AgentAssignment.polling_unit_id)
        .join(Ward, Ward.id == PollingUnit.ward_id)
        .join(LGA, LGA.id == Ward.lga_id)
        .where(AgentAssignment.ended_at.is_(None), list_clause(election), ward_clause(user),
               ~checked_in, covered_clause(election))
    )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    return total, list(db.scalars(
        query
        .options(
            selectinload(AgentAssignment.agent),
            selectinload(AgentAssignment.polling_unit)
            .selectinload(PollingUnit.ward).selectinload(Ward.lga),
        )
        .order_by(LGA.code, Ward.code, PollingUnit.full_code)
        .offset((page - 1) * page_size).limit(page_size)
    ))


def check_ins(
    db: Session, user: User, election: Election, *, far_only: bool = False,
    page: int = 1, page_size: int = 100,
) -> tuple[int, list[CheckIn]]:
    """Check-ins for this election's date in the user's scope, newest first:
    (total, one page)."""
    query = (
        select(CheckIn)
        .join(PollingUnit, PollingUnit.id == CheckIn.polling_unit_id)
        .join(Ward, Ward.id == PollingUnit.ward_id)
        .where(CheckIn.election_date == election.election_date, ward_clause(user))
    )
    if far_only:
        query = query.where(CheckIn.distance_m > settings_of(election).checkin_far_m)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.options(
            selectinload(CheckIn.agent), selectinload(CheckIn.updates),
            selectinload(CheckIn.polling_unit).selectinload(PollingUnit.ward).selectinload(Ward.lga),
        )
        .order_by(CheckIn.received_at.desc(), CheckIn.id)
        .offset((page - 1) * page_size).limit(page_size)
    )
    return total, list(rows)


def late_state(election: Election, now: datetime | None = None) -> tuple[datetime, bool]:
    late = checkin_late_at(election)
    return late, (now or _now()) >= late
