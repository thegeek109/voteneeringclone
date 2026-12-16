"""Calls from the situation room to agents.

The room's Call button is a tel: link: the caller's own phone (or a laptop's
linked phone) dials. Pressing it records a call (call.started); the caller
then says how it went (call.outcome), once. Nothing from the agent's phone is
stored. A calling provider (e.g. Africa's Talking) can later fill the same
record (channel "provider", provider_ref, duration_seconds).

Who may call: coordinators (agents in their LGA/ward), admins and super
admins. The legal team cannot. Scope is checked by the routes, which reach an
agent only through the scoped agent query.
"""

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING
from datetime import datetime, timedelta, timezone

from sqlalchemy import ColumnElement, and_, exists, func, select
from sqlalchemy.orm import Session, joinedload

from app.models.agents import AgentAssignment
from app.models.auth import STAFF_ROLES, User
from app.models.calls import AgentCall, CallChannel, CallOutcome
from app.services import audit
from app.services.elections import current_election

if TYPE_CHECKING:
    from app.models.election import Election

OUTCOME_LABELS: dict[str, str] = {
    CallOutcome.REACHED.value: "Reached",
    CallOutcome.NO_ANSWER.value: "No answer",
    CallOutcome.SWITCHED_OFF.value: "Switched off",
    CallOutcome.BUSY.value: "Busy",
    CallOutcome.WRONG_NUMBER.value: "Wrong number",
}
NO_OUTCOME_LABEL = "No outcome recorded"
NOTE_MAX = 280
# "Not reached in the last 2 hours" (Setup > Agents filter).
NOT_REACHED_WINDOW = timedelta(hours=2)
HISTORY_LIMIT = 10


class CallError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def may_call(user: User) -> bool:
    """Coordinators, admins and super admins. Never the legal team or agents."""
    return user.role in STAFF_ROLES and user.is_active


def outcome_label(outcome: str | None) -> str:
    return OUTCOME_LABELS.get(outcome or "", NO_OUTCOME_LABEL)


def call_election(db: Session, agent: User, assignment: AgentAssignment | None,
                  chosen: "Election | None" = None) -> "Election | None":
    """The election a call is filed under: the one the room chose, if the
    agent is on its list; else the election the agent holds on their open
    day (so a TEST day's call goes under its TEST election, never the real
    current one); else the election of the list entry found; else the
    current election."""
    from app.models.election import Election
    from app.services.election_days import agent_active_day

    if chosen is not None and assignment is not None and assignment.election_id == chosen.id:
        return chosen
    day = agent_active_day(db, agent.id)
    if day is not None:
        held = db.scalar(
            select(Election).join(AgentAssignment, AgentAssignment.election_id == Election.id)
            .where(AgentAssignment.agent_id == agent.id, AgentAssignment.ended_at.is_(None),
                   AgentAssignment.election_day_id == day.id, Election.archived_at.is_(None))
            .order_by(Election.name).limit(1))
        if held is not None:
            return held
    if assignment is not None and assignment.election_id is not None:
        return db.get(Election, assignment.election_id)
    return current_election(db)


def start_call(
    db: Session, caller: User, agent: User, assignment: AgentAssignment | None, *, ip: str | None,
    chosen: "Election | None" = None,
) -> AgentCall:
    """Record that `caller` pressed Call for `agent` (already checked in scope).
    The caller commits."""
    if not may_call(caller):
        raise CallError("You cannot call agents.", 403)
    if not agent.is_active:
        raise CallError("This agent is deactivated.", 409)
    if not agent.phone:
        raise CallError("This agent has no phone number.", 409)
    election = call_election(db, agent, assignment, chosen)
    call = AgentCall(
        id=uuid.uuid4(), agent_id=agent.id, caller_id=caller.id,
        polling_unit_id=assignment.polling_unit_id if assignment else None,
        election_id=election.id if election else None,
        phone=agent.phone, channel=CallChannel.PHONE_LINK.value, started_at=_now(),
    )
    db.add(call)
    db.flush()
    audit.record(
        db, "call.started", actor_id=caller.id, entity_type="agent_call", entity_id=call.id,
        details={
            "agent_id": str(agent.id),
            "polling_unit": assignment.polling_unit.full_code if assignment else None,
            "election_id": str(election.id) if election else None,
            "channel": call.channel,
        },
        ip=ip,
    )
    return call


def record_outcome(
    db: Session, caller: User, call: AgentCall, outcome: str, note: str | None, *, ip: str | None
) -> AgentCall:
    """How the call went: set once, by the person who called. "Wrong number"
    marks the agent's phone as possibly wrong; "Reached" clears that. The
    caller commits."""
    if call.caller_id != caller.id:
        raise CallError("Only the person who made the call can record how it went.", 403)
    if call.outcome is not None:
        raise CallError("This call's outcome is already recorded.", 409)
    if outcome not in OUTCOME_LABELS:
        raise CallError("Choose Reached, No answer, Switched off, Busy or Wrong number.", 422)
    text = " ".join((note or "").split()) or None
    if text and len(text) > NOTE_MAX:
        raise CallError(f"The note is longer than {NOTE_MAX} characters.", 422)

    agent = db.scalar(select(User).where(User.id == call.agent_id).with_for_update())
    call.outcome = outcome
    call.note = text
    call.outcome_at = _now()
    flag = None
    if outcome == CallOutcome.WRONG_NUMBER.value:
        # Only if the call was to the number the agent still has.
        if agent.phone == call.phone and agent.phone_suspect_since is None:
            agent.phone_suspect_since = call.outcome_at
            flag = "set"
    elif outcome == CallOutcome.REACHED.value and agent.phone_suspect_since is not None:
        agent.phone_suspect_since = None
        flag = "cleared"
    audit.record(
        db, "call.outcome", actor_id=caller.id, entity_type="agent_call", entity_id=call.id,
        details={"agent_id": str(call.agent_id), "outcome": outcome, "has_note": text is not None,
                 **({"phone_flag": flag} if flag else {})},
        ip=ip,
    )
    return call


def clear_phone_flag_on_change(agent: User) -> bool:
    """An admin changed the agent's number: the old doubt no longer applies."""
    if agent.phone_suspect_since is None:
        return False
    agent.phone_suspect_since = None
    return True


# --- Reading -------------------------------------------------------------------------------


@dataclass
class CallView:
    id: uuid.UUID
    agent_id: uuid.UUID
    agent_name: str
    caller_name: str
    started_at: datetime
    outcome: str | None
    outcome_label: str
    note: str | None
    pu_code: str | None


def view(call: AgentCall) -> CallView:
    return CallView(
        id=call.id, agent_id=call.agent_id, agent_name=call.agent.full_name,
        caller_name=call.caller.full_name, started_at=call.started_at,
        outcome=call.outcome, outcome_label=outcome_label(call.outcome), note=call.note,
        pu_code=call.polling_unit.full_code if call.polling_unit else None,
    )


_LOAD = (joinedload(AgentCall.agent), joinedload(AgentCall.caller), joinedload(AgentCall.polling_unit))


def last_calls(db: Session, agent_ids: list[uuid.UUID]) -> dict[uuid.UUID, CallView]:
    """The latest call to each of these agents (one query)."""
    if not agent_ids:
        return {}
    ranked = (
        select(
            AgentCall.id,
            func.row_number().over(
                partition_by=AgentCall.agent_id,
                order_by=(AgentCall.started_at.desc(), AgentCall.id.desc()),
            ).label("n"),
        )
        .where(AgentCall.agent_id.in_(agent_ids))
        .subquery()
    )
    latest = select(ranked.c.id).where(ranked.c.n == 1)
    rows = db.scalars(select(AgentCall).where(AgentCall.id.in_(latest)).options(*_LOAD)).unique()
    return {c.agent_id: view(c) for c in rows}


def history_for_pu(db: Session, polling_unit_id: uuid.UUID, limit: int = HISTORY_LIMIT) -> list[CallView]:
    """Calls about this polling unit, newest first (any agent who held it)."""
    rows = db.scalars(
        select(AgentCall).where(AgentCall.polling_unit_id == polling_unit_id)
        .options(*_LOAD).order_by(AgentCall.started_at.desc(), AgentCall.id.desc()).limit(limit)
    ).unique()
    return [view(c) for c in rows]


def history_for_agent(db: Session, agent_id: uuid.UUID, limit: int = HISTORY_LIMIT) -> list[CallView]:
    rows = db.scalars(
        select(AgentCall).where(AgentCall.agent_id == agent_id)
        .options(*_LOAD).order_by(AgentCall.started_at.desc(), AgentCall.id.desc()).limit(limit)
    ).unique()
    return [view(c) for c in rows]


# --- Follow-up filters (Setup > Agents) ----------------------------------------------------

CALL_FILTERS = ("not_reached_2h", "never_called", "wrong_number")


def filter_clause(name: str, now: datetime | None = None) -> ColumnElement[bool]:
    """A WHERE clause on User (agents) for one follow-up filter."""
    if name == "not_reached_2h":
        # Called at least once, and no answer in the last 2 hours. An agent
        # nobody has called yet is on "Never called", not here.
        since = (now or _now()) - NOT_REACHED_WINDOW
        return and_(
            exists().where(AgentCall.agent_id == User.id),
            ~exists().where(and_(
                AgentCall.agent_id == User.id,
                AgentCall.outcome == CallOutcome.REACHED.value,
                AgentCall.started_at >= since,
            )),
        )
    if name == "never_called":
        return ~exists().where(AgentCall.agent_id == User.id)
    if name == "wrong_number":
        return User.phone_suspect_since.is_not(None)
    raise ValueError(name)
