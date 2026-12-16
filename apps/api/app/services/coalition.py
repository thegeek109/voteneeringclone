"""Coalition agents: ward and local government agents and their areas.

An agent's type (``users.agent_type``) says what they send: a polling-unit
agent the EC8A at one polling unit (agents.py, unchanged), a ward coalition
agent the ward collation sheet (EC8B), a local government coalition agent the
LGA collation sheet (EC8C). The type is the gate: a polling-unit agent never
reaches the collation endpoints and a coalition agent never the polling-unit
ones. A coalition agent holds one ward (or LGA) per election day; one active
agent per ward (or LGA) per day. Ending or moving sets ended_at; rows are
never deleted. Every change is audited.

Which elections a coalition agent sends for: the elections of their day that
are not archived, whose results path has their level (every path has a ward;
State House of Assembly has no LGA level, so LGA agents get no form for it)
and that cover their area (some polling unit there votes in it).

Whether an agent may submit a photo or result for an area is decided only by
``assignment_at_capture`` here, the same rule as for polling units: the area
they hold now for that day, or one that ended within the last 24 hours and
covered the phone's capture time (audit-noted); a capture time more than two
minutes ahead of the server is refused.

Area codes are strings with leading zeros kept, as the PU codes write them:
a ward "31-12-02", an LGA "31-12" (state-LGA[-ward]). "031-12-02" means the
same ward.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import exists, select
from sqlalchemy.orm import Session, joinedload

from app.models.auth import AgentType, User, UserRole
from app.models.collation import FORM_OF, CoalitionAssignment, CollationLevel
from app.models.election import Election, ElectionDay
from app.models.geography import LGA, PollingUnit, State, Ward
from app.services import audit
from app.services.agents import CLOCK_AHEAD_ALLOWANCE, ENDED_ASSIGNMENT_GRACE, CapturedInFuture

TYPE_LABEL = {
    AgentType.POLLING_UNIT.value: "Polling unit agent",
    AgentType.WARD.value: "Ward coalition agent",
    AgentType.LGA.value: "Local government coalition agent",
}
LEVEL_NOUN = {"ward": "ward", "lga": "local government"}
FORM_TITLE = {"ward": "Ward collation sheet", "lga": "Local government collation sheet"}

NOT_LISTED = "You are not on the coalition agent list for this election day. Call the situation room."
NO_AREA = "You have not been given a ward or local government yet. Call the situation room."


class CoalitionError(Exception):
    def __init__(self, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def is_coalition(user: User) -> bool:
    return user.role == UserRole.AGENT and user.agent_type in (AgentType.WARD.value, AgentType.LGA.value)


def form_of(level: str) -> str:
    return FORM_OF[level]


# --- Area codes -------------------------------------------------------------------------------

_CODE = re.compile(r"^\s*0?(\d{2})-(\d{2})(?:-(\d{2}))?\s*$")


def parse_area_code(raw: str) -> tuple[str, str] | None:
    """"31-12-02" or "031-12-02" -> ("ward", "31-12-02"); "31-12" -> ("lga",
    "31-12"); None for anything else. Kept as text, leading zeros and all."""
    m = _CODE.match(raw or "")
    if m is None:
        return None
    state, lga, ward = m.groups()
    if ward is None:
        return "lga", f"{state}-{lga}"
    return "ward", f"{state}-{lga}-{ward}"


@dataclass(frozen=True)
class Area:
    level: str
    lga: LGA
    ward: Ward | None
    code: str

    @property
    def id(self) -> uuid.UUID:
        return self.ward.id if self.ward is not None else self.lga.id

    @property
    def name(self) -> str:
        return self.ward.name if self.ward is not None else self.lga.name


def area_code(lga: LGA, ward: Ward | None = None, state: State | None = None) -> str:
    from app.core.security import canonical_state_code

    state = state or lga.state
    base = f"{canonical_state_code(state.code)}-{lga.code}"
    return f"{base}-{ward.code}" if ward is not None else base


def find_area(db: Session, raw: str, level: str | None = None) -> Area | None:
    """The active ward or LGA a code names (and, if given, at that level)."""
    from app.core.security import canonical_state_code

    parsed = parse_area_code(raw)
    if parsed is None or (level is not None and parsed[0] != level):
        return None
    kind, code = parsed
    parts = code.split("-")
    states = [s for s in db.scalars(select(State).where(State.code.in_((parts[0], f"0{parts[0]}"))))
              if canonical_state_code(s.code) == parts[0]]
    if not states:
        return None
    lga = db.scalar(select(LGA).where(LGA.state_id == states[0].id, LGA.code == parts[1], LGA.is_active.is_(True)))
    if lga is None:
        return None
    if kind == "lga":
        return Area("lga", lga, None, code)
    ward = db.scalar(select(Ward).where(Ward.lga_id == lga.id, Ward.code == parts[2], Ward.is_active.is_(True)))
    return Area("ward", lga, ward, code) if ward is not None else None


def area_of(db: Session, a: CoalitionAssignment) -> Area:
    lga = a.lga if a.lga is not None else db.get(LGA, a.lga_id)
    ward = a.ward if a.ward_id is not None else None
    return Area(a.level, lga, ward, area_code(lga, ward))


# --- Which elections ---------------------------------------------------------------------------


def has_level(election: Election, level: str) -> bool:
    from app.services.election_areas import path_of

    return level in path_of(election)


def covers_area(db: Session, election: Election, level: str, area_id: uuid.UUID) -> bool:
    """Some active polling unit in the ward (or LGA) votes in the election."""
    from app.services.election_areas import covered_clause

    column = PollingUnit.ward_id if level == "ward" else Ward.lga_id
    return bool(db.scalar(select(exists().where(
        PollingUnit.is_active.is_(True), column == area_id, covered_clause(election),
        Ward.id == PollingUnit.ward_id, LGA.id == Ward.lga_id))))


def elections_for(db: Session, day: ElectionDay, level: str, area_id: uuid.UUID) -> list[Election]:
    """The day's elections (in the usual order) a coalition agent at this
    area sends for: not archived, with the level on their path, covering it."""
    from app.services.election_days import ordered

    return [e for e in ordered(day.elections)
            if e.archived_at is None and has_level(e, level) and covers_area(db, e, level, area_id)]


def election_problem(db: Session, election: Election, level: str, area_id: uuid.UUID) -> str | None:
    """Why a coalition agent at this area cannot send for this election."""
    from app.services.election_days import short_label

    if not has_level(election, level):
        return (f"{short_label(election)} has no {LEVEL_NOUN[level]} level, so there is no "
                f"{form_of(level)} to send for it.")
    if not covers_area(db, election, level, area_id):
        return f"Your {LEVEL_NOUN[level]} does not vote in {short_label(election)}."
    return None


# --- Assignments ------------------------------------------------------------------------------


def active_assignment(db: Session, agent_id: uuid.UUID, day_id: uuid.UUID) -> CoalitionAssignment | None:
    return db.scalar(
        select(CoalitionAssignment)
        .where(CoalitionAssignment.agent_id == agent_id, CoalitionAssignment.election_day_id == day_id,
               CoalitionAssignment.ended_at.is_(None))
        .options(joinedload(CoalitionAssignment.ward), joinedload(CoalitionAssignment.lga).joinedload(LGA.state))
    )


def holder(db: Session, day_id: uuid.UUID, area: Area) -> CoalitionAssignment | None:
    column = CoalitionAssignment.ward_id if area.level == "ward" else CoalitionAssignment.lga_id
    return db.scalar(select(CoalitionAssignment).where(
        CoalitionAssignment.election_day_id == day_id, CoalitionAssignment.level == area.level,
        column == area.id, CoalitionAssignment.ended_at.is_(None)).options(joinedload(CoalitionAssignment.agent)))


@dataclass
class CoalitionDay:
    """A coalition agent's day: the day in progress, else the next day they
    are listed for, else the next day (not listed); and their area on it."""

    day: ElectionDay | None
    assignment: CoalitionAssignment | None
    in_progress: bool

    @property
    def message(self) -> str | None:
        if self.assignment is not None:
            return None
        if self.day is None:
            return NO_AREA
        if self.in_progress:
            return NOT_LISTED
        from app.services.election_days import day_label

        return f"You are not on the coalition agent list for {day_label(self.day)}. Call the situation room."


def coalition_day(db: Session, agent_id: uuid.UUID, now: datetime | None = None) -> CoalitionDay:
    from app.services import election_days

    now = now or _now()
    day = election_days.agent_active_day(db, agent_id, now)
    if day is not None:
        return CoalitionDay(day, active_assignment(db, agent_id, day.id), True)
    upcoming = db.scalar(
        select(ElectionDay).join(CoalitionAssignment, CoalitionAssignment.election_day_id == ElectionDay.id)
        .where(CoalitionAssignment.agent_id == agent_id, CoalitionAssignment.ended_at.is_(None),
               ElectionDay.ends_at > now)
        .order_by(ElectionDay.starts_at).limit(1)
    )
    if upcoming is not None:
        return CoalitionDay(upcoming, active_assignment(db, agent_id, upcoming.id), False)
    return CoalitionDay(election_days.next_day(db, now), None, False)


@dataclass(frozen=True)
class CoalitionMatch:
    assignment: CoalitionAssignment
    # Accepted only because the agent held the area when the photo was taken.
    ended: bool


def assignment_at_capture(
    db: Session, agent_id: uuid.UUID, area: Area, day_id: uuid.UUID, captured_at: datetime,
    *, now: datetime | None = None,
) -> CoalitionMatch | None:
    """The assignment that lets ``agent_id`` submit for ``area`` on the day.
    The same rule as agents.assignment_at_capture (never widen it):

    1. The agent holds the area for the day now: accepted.
    2. Otherwise an assignment to this area for the day that ended within
       ENDED_ASSIGNMENT_GRACE and covered ``captured_at``: accepted, ``ended``.

    Raises CapturedInFuture if ``captured_at`` is ahead of the server by more
    than CLOCK_AHEAD_ALLOWANCE.
    """
    now = now or _now()
    if captured_at > now + CLOCK_AHEAD_ALLOWANCE:
        raise CapturedInFuture()
    column = CoalitionAssignment.ward_id if area.level == "ward" else CoalitionAssignment.lga_id
    base = (CoalitionAssignment.agent_id == agent_id, CoalitionAssignment.election_day_id == day_id,
            CoalitionAssignment.level == area.level, column == area.id)
    current = db.scalar(select(CoalitionAssignment).where(*base, CoalitionAssignment.ended_at.is_(None)))
    if current is not None:
        return CoalitionMatch(current, ended=False)
    ended = db.scalar(
        select(CoalitionAssignment)
        .where(*base, CoalitionAssignment.ended_at.is_not(None),
               CoalitionAssignment.ended_at >= now - ENDED_ASSIGNMENT_GRACE,
               CoalitionAssignment.assigned_at <= captured_at, CoalitionAssignment.ended_at > captured_at)
        .order_by(CoalitionAssignment.ended_at.desc()).limit(1)
    )
    return CoalitionMatch(ended, ended=True) if ended is not None else None


def not_assigned_message(level: str) -> str:
    return f"This {LEVEL_NOUN[level]} is not assigned to you for this election day. Call the situation room."


def _end(db: Session, a: CoalitionAssignment, actor_id: uuid.UUID, ip: str | None, reason: str) -> None:
    a.ended_at = _now()
    a.ended_by_id = actor_id
    audit.record(db, "coalition_assignment.end", actor_id=actor_id, entity_type="coalition_assignment",
                 entity_id=a.id, ip=ip,
                 details={"agent_id": str(a.agent_id), "level": a.level, "ward_id": str(a.ward_id) if a.ward_id else None,
                          "lga_id": str(a.lga_id), "election_day_id": str(a.election_day_id), "reason": reason})


def assign(
    db: Session, agent: User, area: Area, day: ElectionDay, *, actor_id: uuid.UUID, replace: bool = False,
    ip: str | None = None, notes: str | None = None, source: str | None = None,
) -> CoalitionAssignment:
    """Give a coalition agent their ward (or LGA) for the day. An agent at
    another area that day leaves it (one area a day). Does not commit."""
    if agent.role != UserRole.AGENT:
        raise CoalitionError("Only agents can be given a ward or local government.", 422)
    if not agent.is_active:
        raise CoalitionError("This agent is deactivated.", 422)
    if agent.agent_type != area.level:
        raise CoalitionError(
            f"{agent.full_name} is a {TYPE_LABEL[agent.agent_type].lower()}, not a "
            f"{TYPE_LABEL[area.level].lower()}. Change their type first.", 422)
    if not any(e.archived_at is None for e in day.elections):
        raise CoalitionError("Every election of this day is archived. Choose another day.", 422)
    current = holder(db, day.id, area)
    if current is not None and current.agent_id == agent.id:
        return current
    if current is not None and not replace:
        raise CoalitionError(f"{area.code} already has a {TYPE_LABEL[area.level].lower()} "
                             f"({current.agent.full_name}). Replace them?")
    mine = active_assignment(db, agent.id, day.id)
    if mine is not None:
        _end(db, mine, actor_id, ip, "moved")
    if current is not None:
        _end(db, current, actor_id, ip, "replaced")
    db.flush()
    row = CoalitionAssignment(agent_id=agent.id, election_day_id=day.id, level=area.level,
                              ward_id=area.ward.id if area.ward is not None else None, lga_id=area.lga.id,
                              notes=notes, assigned_by_id=actor_id)
    db.add(row)
    db.flush()
    audit.record(db, "coalition_assignment.set", actor_id=actor_id, entity_type="coalition_assignment",
                 entity_id=row.id, ip=ip,
                 details={"agent_id": str(agent.id), "level": area.level, "area_code": area.code,
                          "election_day_id": str(day.id), "source": source,
                          "replaced_agent_id": str(current.agent_id) if current else None,
                          "previous_area": str((mine.ward_id or mine.lga_id)) if mine else None})
    return row


def end(db: Session, a: CoalitionAssignment, *, actor_id: uuid.UUID, ip: str | None = None) -> None:
    if a.ended_at is None:
        _end(db, a, actor_id, ip, "removed")


def set_type(db: Session, agent: User, agent_type: str, *, actor_id: uuid.UUID, ip: str | None = None) -> None:
    """Change an agent's type. Refused while they hold an assignment of their
    current type (end it first), so nobody holds both kinds. Audited."""
    from app.models.agents import AgentAssignment

    if agent_type not in TYPE_LABEL:
        raise CoalitionError("Choose polling_unit, ward or lga.", 422)
    if agent.role != UserRole.AGENT:
        raise CoalitionError("Only agents have a type.", 422)
    if agent.agent_type == agent_type:
        return
    pu_held = db.scalar(select(AgentAssignment.id).where(
        AgentAssignment.agent_id == agent.id, AgentAssignment.ended_at.is_(None)).limit(1))
    area_held = db.scalar(select(CoalitionAssignment.id).where(
        CoalitionAssignment.agent_id == agent.id, CoalitionAssignment.ended_at.is_(None)).limit(1))
    if pu_held or area_held:
        raise CoalitionError(
            f"{agent.full_name} is still on an agent list as a {TYPE_LABEL[agent.agent_type].lower()}. "
            "Remove them from it first.")
    before = agent.agent_type
    agent.agent_type = agent_type
    audit.record(db, "agent.type_changed", actor_id=actor_id, entity_type="user", entity_id=agent.id, ip=ip,
                 details={"before": before, "after": agent_type})


def level_of_type(agent_type: str) -> str | None:
    return agent_type if agent_type in (CollationLevel.WARD.value, CollationLevel.LGA.value) else None
