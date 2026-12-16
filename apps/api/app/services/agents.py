"""Agents and their polling-unit assignments, per election.

Agent lists belong to each election (``agent_lists.py``): on 16 Jan a polling
unit can have a Presidential, a Senate and a House of Representatives agent,
different people or one person for several. One active agent per polling unit
per election; an agent holds one polling unit per day (any number of that
day's elections there, never two polling units). Both are also enforced by
the database. Ending or moving an assignment sets ended_at; rows are never
deleted.

An election that belongs to no day (the earlier rehearsals) uses the day-less
assignments (no election, no day). The per-day rows (election_day_id set, no
election) are history only.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import ColumnElement, and_, select
from sqlalchemy.orm import Session, joinedload

from app.core.security import canonical_pu_code, normalize_phone
from app.models.agents import AgentAssignment
from app.models.auth import User, UserRole
from app.models.election import Election, ElectionDay
from app.models.geography import PollingUnit
from app.services import audit
from app.services.auth import revoke_all_sessions


class AgentError(Exception):
    def __init__(self, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


NOT_LISTED = "You are not on the agent list for this election day. Call the situation room."
NO_PU = "You have not been given a polling unit yet. Call the situation room."


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- Which list ---------------------------------------------------------------------


def list_clause(election: Election | None) -> ColumnElement[bool]:
    """SQL: the assignment is on this election's agent list. An election with
    no day (the earlier rehearsals), or none: the day-less assignments."""
    if election is not None and election.election_day_id is not None:
        return AgentAssignment.election_id == election.id
    return and_(AgentAssignment.election_day_id.is_(None), AgentAssignment.election_id.is_(None))


def day_clause(day_id: uuid.UUID | None) -> ColumnElement[bool]:
    """SQL: a per-election assignment on this day (None: the day-less ones)."""
    if day_id is None:
        return and_(AgentAssignment.election_day_id.is_(None), AgentAssignment.election_id.is_(None))
    return and_(AgentAssignment.election_day_id == day_id, AgentAssignment.election_id.is_not(None))


def active_assignment_for_agent(
    db: Session, agent_id: uuid.UUID, election: Election | None
) -> AgentAssignment | None:
    """The agent's assignment on the election's list."""
    return db.scalar(
        select(AgentAssignment).where(
            AgentAssignment.agent_id == agent_id,
            AgentAssignment.ended_at.is_(None),
            list_clause(election),
        )
    )


def active_assignment_for_pu(
    db: Session, pu_id: uuid.UUID, election: Election | None
) -> AgentAssignment | None:
    """The polling unit's agent on the election's list."""
    return db.scalar(
        select(AgentAssignment).where(
            AgentAssignment.polling_unit_id == pu_id,
            AgentAssignment.ended_at.is_(None),
            list_clause(election),
        )
    )


def day_assignments(db: Session, agent_id: uuid.UUID, day_id: uuid.UUID) -> list[AgentAssignment]:
    """The agent's assignments on the day, one per election they hold (all at
    one polling unit), elections not archived, in the day's order."""
    from app.services.election_days import ordered

    rows = list(db.scalars(
        select(AgentAssignment).join(Election, Election.id == AgentAssignment.election_id)
        .where(AgentAssignment.agent_id == agent_id, AgentAssignment.ended_at.is_(None),
               AgentAssignment.election_day_id == day_id, Election.archived_at.is_(None))
        .options(joinedload(AgentAssignment.election), joinedload(AgentAssignment.polling_unit))
    ).unique())
    order = {e.id: i for i, e in enumerate(ordered([a.election for a in rows]))}
    return sorted(rows, key=lambda a: order[a.election_id])


def pu_day_assignments(db: Session, pu_id: uuid.UUID, day_id: uuid.UUID) -> list[AgentAssignment]:
    """Everyone on the day's lists at this polling unit, one row per election."""
    return list(db.scalars(
        select(AgentAssignment).where(AgentAssignment.polling_unit_id == pu_id, AgentAssignment.ended_at.is_(None),
                                      AgentAssignment.election_day_id == day_id,
                                      AgentAssignment.election_id.is_not(None))
        .options(joinedload(AgentAssignment.agent), joinedload(AgentAssignment.election))
    ).unique())


def active_assignments_for_agent(db: Session, agent_id: uuid.UUID) -> list[AgentAssignment]:
    """Every active assignment the agent holds, on any list."""
    return list(db.scalars(select(AgentAssignment).where(
        AgentAssignment.agent_id == agent_id, AgentAssignment.ended_at.is_(None))))


# --- Which day ---------------------------------------------------------------------


def room_day(db: Session, now: datetime | None = None) -> ElectionDay | None:
    """The day the room's agent screens show by default: the day in progress,
    else the current day, else None (the day-less assignments). Never a test
    day: the room only shows one when it is asked for."""
    from app.services import election_days

    day = election_days.active_day(db, now)
    if day is not None and not day.is_test:
        return day
    return db.scalar(select(ElectionDay).where(ElectionDay.is_current.is_(True)))


@dataclass
class AgentDay:
    """The agent's day and what they hold on it.

    ``day``: the day in progress, else the next day the agent is listed for,
    else the next day (not listed), else None (the day-less assignment).
    ``assignments``: one per election they hold that day (all at one polling
    unit), in the day's order; for a day-less election, the one day-less row.
    ``in_progress``: the day (or a day-less election) is being held now.
    """

    day: ElectionDay | None
    assignments: list[AgentAssignment] = field(default_factory=list)
    in_progress: bool = False

    @property
    def assignment(self) -> AgentAssignment | None:
        """The first of them (they all name the same polling unit)."""
        return self.assignments[0] if self.assignments else None

    @property
    def election_ids(self) -> set[uuid.UUID]:
        return {a.election_id for a in self.assignments if a.election_id is not None}

    @property
    def message(self) -> str | None:
        if self.assignments:
            return None
        if self.day is None:
            return NO_PU
        if self.in_progress:
            return NOT_LISTED
        from app.services.election_days import day_label

        return f"You are not on the agent list for {day_label(self.day)}. Call the situation room."


def _dayless(db: Session, agent_id: uuid.UUID) -> list[AgentAssignment]:
    a = active_assignment_for_agent(db, agent_id, None)
    return [a] if a is not None else []


def agent_day(db: Session, agent_id: uuid.UUID, now: datetime | None = None) -> AgentDay:
    """What counts for the agent now (forms, check-in, home)."""
    from app.services import election_days
    from app.services.elections import todays_election

    now = now or _now()
    day = election_days.agent_active_day(db, agent_id, now)
    if day is not None:
        return AgentDay(day, day_assignments(db, agent_id, day.id), True)
    held = todays_election(db, now)
    if held is not None and held.election_day_id is None:
        return AgentDay(None, _dayless(db, agent_id), True)
    upcoming = db.scalar(
        select(ElectionDay)
        .join(AgentAssignment, AgentAssignment.election_day_id == ElectionDay.id)
        .join(Election, Election.id == AgentAssignment.election_id)
        .where(AgentAssignment.agent_id == agent_id, AgentAssignment.ended_at.is_(None),
               Election.archived_at.is_(None), ElectionDay.ends_at > now)
        .order_by(ElectionDay.starts_at)
        .limit(1)
    )
    if upcoming is not None:
        return AgentDay(upcoming, day_assignments(db, agent_id, upcoming.id), False)
    nxt = election_days.next_day(db, now)
    if nxt is not None:
        return AgentDay(nxt, [], False)
    return AgentDay(None, _dayless(db, agent_id), False)


# A photo or result taken while the agent held a PU is still accepted after
# they are moved, but only for this long after the move. The capture time
# comes from the phone's clock, so the window is kept short.
ENDED_ASSIGNMENT_GRACE = timedelta(hours=24)
# How far ahead of the server a phone's clock may be. Phones set their time
# from the network, so a larger gap means a wrong or altered clock.
CLOCK_AHEAD_ALLOWANCE = timedelta(minutes=2)


class CapturedInFuture(Exception):
    """The phone says the photo was taken in the future."""


@dataclass(frozen=True)
class AssignmentMatch:
    assignment: AgentAssignment
    # True when the agent no longer holds the PU and was accepted only
    # because they held it when the photo was taken (audit this).
    ended: bool


def assignment_at_capture(
    db: Session,
    agent_id: uuid.UUID,
    pu_id: uuid.UUID,
    captured_at: datetime,
    *,
    election: Election | None,
    now: datetime | None = None,
) -> AssignmentMatch | None:
    """The assignment that lets ``agent_id`` submit for ``pu_id`` in
    ``election``: on that election's agent list (an election with no day:
    the day-less list). Holding the polling unit for another election of the
    day does not count.

    Used for photos (step 3) and results (step 5); check-in and status taps
    accept any election of the day the agent holds. Keep them on this one rule.

    1. The agent holds the PU for the election now: accepted.
    2. Otherwise, an assignment to this PU for the election that ended within
       ENDED_ASSIGNMENT_GRACE and covered ``captured_at``: accepted, flagged
       as ``ended`` so the caller writes an audit note.

    Raises CapturedInFuture if ``captured_at`` is ahead of the server by more
    than CLOCK_AHEAD_ALLOWANCE (whichever rule would apply).
    """
    now = now or _now()
    if captured_at > now + CLOCK_AHEAD_ALLOWANCE:
        raise CapturedInFuture()
    current = db.scalar(
        select(AgentAssignment).where(
            AgentAssignment.agent_id == agent_id,
            AgentAssignment.polling_unit_id == pu_id,
            AgentAssignment.ended_at.is_(None),
            list_clause(election),
        )
    )
    if current is not None:
        return AssignmentMatch(current, ended=False)
    ended = db.scalar(
        select(AgentAssignment)
        .where(
            AgentAssignment.agent_id == agent_id,
            AgentAssignment.polling_unit_id == pu_id,
            AgentAssignment.ended_at.is_not(None),
            list_clause(election),
            AgentAssignment.ended_at >= now - ENDED_ASSIGNMENT_GRACE,
            AgentAssignment.assigned_at <= captured_at,
            AgentAssignment.ended_at > captured_at,
        )
        .order_by(AgentAssignment.ended_at.desc())
        .limit(1)
    )
    return AssignmentMatch(ended, ended=True) if ended is not None else None


def not_assigned_message(db: Session, agent_id: uuid.UUID, pu_id: uuid.UUID, election: Election | None) -> str:
    """Why a photo, result or correction is refused: the agent does not hold
    the polling unit for this election (naming it when they hold the polling
    unit for another election of the day)."""
    if election is not None and election.election_day_id is not None and db.scalar(
            select(AgentAssignment.id).where(
                AgentAssignment.agent_id == agent_id, AgentAssignment.polling_unit_id == pu_id,
                AgentAssignment.ended_at.is_(None), day_clause(election.election_day_id)).limit(1)):
        return (f"You are not the {election.name} agent at this polling unit: it is not assigned to you "
                "for this election. Call the situation room.")
    return "This polling unit is not assigned to you. Call the situation room."


def find_pu(db: Session, code: str) -> PollingUnit | None:
    """The active PU for a code in either form ("31-05-01-001" or
    "031-05-01-001"); None for anything else."""
    canonical = canonical_pu_code(code)
    if canonical is None:
        return None
    return db.scalar(
        select(PollingUnit).where(
            PollingUnit.full_code == canonical,
            PollingUnit.is_active.is_(True),
        )
    )


def _end(
    db: Session, assignment: AgentAssignment, actor_id: uuid.UUID,
    ip: str | None, reason: str,
) -> None:
    assignment.ended_at = _now()
    assignment.ended_by_id = actor_id
    audit.record(
        db, "assignment.end", actor_id=actor_id, entity_type="assignment",
        entity_id=assignment.id,
        details={
            "agent_id": str(assignment.agent_id),
            "polling_unit_id": str(assignment.polling_unit_id),
            "election_day_id": str(assignment.election_day_id) if assignment.election_day_id else None,
            "election_id": str(assignment.election_id) if assignment.election_id else None,
            "reason": reason,
        },
        ip=ip,
    )


def assign(
    db: Session,
    agent: User,
    pu: PollingUnit,
    *,
    elections: list[Election] | None = None,
    actor_id: uuid.UUID,
    replace: bool = False,
    ip: str | None = None,
    notes: str | None = None,
    source: str | None = None,
) -> AgentAssignment:
    """Give ``agent`` the polling unit ``pu`` for these elections (all of one
    day); none: on the day-less list (the earlier rehearsals). Other
    elections and days are not touched. An agent at another polling unit
    that day leaves it for every election there (one polling unit a day).
    Returns the first election's assignment. Does not commit."""
    if agent.role != UserRole.AGENT:
        raise AgentError("Only agents can be assigned to a polling unit.", 422)
    if not agent.is_active:
        raise AgentError("This agent is deactivated.", 422)
    if (agent.agent_type or "polling_unit") != "polling_unit":
        raise AgentError(
            f"{agent.full_name} is a coalition agent ({agent.agent_type}): give them a ward or local "
            "government, not a polling unit.", 422)
    targets: list[Election | None] = list(elections) if elections else [None]
    days = {e.election_day_id for e in targets if e is not None}
    if len(days) > 1 or None in days:
        raise AgentError("Choose elections of one election day.", 422)
    day_id = next(iter(days)) if days else None

    # Every election's holder first, so nothing changes unless all are clear.
    holders: dict[uuid.UUID | None, AgentAssignment | None] = {}
    for e in targets:
        holder = active_assignment_for_pu(db, pu.id, e)
        if holder is not None and holder.agent_id != agent.id and not replace:
            raise AgentError(
                f"{pu.full_code} already has an agent{f' for {e.name}' if e else ''} "
                f"({holder.agent.full_name}). Replace them?"
            )
        holders[e.id if e else None] = holder

    # One polling unit a day: leave the other one (every election there).
    moved_from = None
    if day_id is None:
        current = active_assignment_for_agent(db, agent.id, None)
        elsewhere = [current] if current is not None and current.polling_unit_id != pu.id else []
    else:
        elsewhere = list(db.scalars(select(AgentAssignment).where(
            AgentAssignment.agent_id == agent.id, AgentAssignment.ended_at.is_(None),
            AgentAssignment.election_day_id == day_id, AgentAssignment.election_id.is_not(None),
            AgentAssignment.polling_unit_id != pu.id)))
    for a in elsewhere:
        moved_from = a.polling_unit_id
        _end(db, a, actor_id, ip, "moved")

    first: AgentAssignment | None = None
    for e in targets:
        holder = holders[e.id if e else None]
        if holder is not None and holder.agent_id == agent.id:
            first = first or holder
            continue
        if holder is not None:
            _end(db, holder, actor_id, ip, "replaced")
        db.flush()
        assignment = AgentAssignment(
            agent_id=agent.id, polling_unit_id=pu.id, election_day_id=day_id,
            election_id=e.id if e else None, assigned_by_id=actor_id, notes=notes,
        )
        db.add(assignment)
        db.flush()
        audit.record(
            db, "assignment.set", actor_id=actor_id, entity_type="assignment",
            entity_id=assignment.id,
            details={
                "agent_id": str(agent.id),
                "polling_unit": pu.full_code,
                "election_day_id": str(day_id) if day_id else None,
                "election_id": str(e.id) if e else None,
                "source": source,
                "replaced_agent_id": str(holder.agent_id) if holder else None,
                "previous_polling_unit_id": str(moved_from) if moved_from else None,
            },
            ip=ip,
        )
        first = first or assignment
    assert first is not None
    return first


def end_assignment(
    db: Session, assignment: AgentAssignment, *, actor_id: uuid.UUID,
    ip: str | None = None,
) -> None:
    if assignment.ended_at is None:
        _end(db, assignment, actor_id, ip, "removed")


def create_agent(
    db: Session,
    *,
    full_name: str,
    phone: str,
    actor_id: uuid.UUID,
    ip: str | None = None,
) -> User:
    """Create an agent with no PIN. Does not commit."""
    name = " ".join((full_name or "").split())
    if not name:
        raise AgentError("Enter the agent's name.", 422)
    normalized = normalize_phone(phone)
    if normalized is None:
        raise AgentError(f"{phone!r} is not a valid Nigerian mobile number.", 422)
    if db.scalar(select(User.id).where(User.phone == normalized)):
        raise AgentError(f"{normalized} is already registered.")
    agent = User(role=UserRole.AGENT, full_name=name, phone=normalized)
    db.add(agent)
    db.flush()
    audit.record(
        db, "agent.create", actor_id=actor_id, entity_type="user",
        entity_id=agent.id, details={"full_name": name, "phone": normalized},
        ip=ip,
    )
    return agent


def deactivate_agent(
    db: Session, agent: User, *, actor_id: uuid.UUID, ip: str | None = None
) -> None:
    agent.is_active = False
    revoke_all_sessions(db, agent.id)
    for current in active_assignments_for_agent(db, agent.id):
        _end(db, current, actor_id, ip, "agent deactivated")
