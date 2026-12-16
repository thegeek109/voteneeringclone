import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_db, not_found, require_agent, require_pu_agent
from app.core.config import settings
from app.api.v1.elections import (
    NOT_TODAY,
    AgentElectionOut,
    election_out,
    is_open_to_agents,
    require_current_election,
)
from app.api.v1.schemas import AssignmentOut, PollingUnitRef
from app.models.auth import User
from app.models.election import Election, ElectionParty
from app.models.results import Result, ResultVersion
from app.models.agents import AgentAssignment
from app.models.checkins import CheckIn
from app.services.agents import active_assignment_for_agent, agent_day
from app.services.election_days import election_area_name, pu_area_names, short_label
from app.services import elections as election_service
from app.services.elections import election_type_key

router = APIRouter(prefix="/me", tags=["Agent"])


class MyElectionOut(BaseModel):
    """One election the agent covers at their polling unit."""
    id: uuid.UUID
    type: str
    label: str  # the election's name ("Senate 2027")
    short_label: str  # "Senate", "House of Reps"
    # The election's area holding the polling unit ("Plateau North").
    area_name: str | None = None


class MyAssignmentOut(AssignmentOut):
    # The election day this polling unit is for (None: the earlier rehearsals).
    election_day_id: uuid.UUID | None = None
    election_day_label: str | None = None
    # The day is being held now; False: the next day the agent is listed for.
    in_progress: bool = False
    # The elections they cover there that day, in the day's order (only theirs).
    elections: list[MyElectionOut] = []


def _my_election(election, names: dict[str, str]) -> MyElectionOut:
    return MyElectionOut(id=election.id, type=election_type_key(election), label=election.name,
                         short_label=short_label(election), area_name=election_area_name(election, names))


@router.get("/assignment", response_model=MyAssignmentOut)
def my_assignment(user: User = Depends(require_pu_agent), db: Session = Depends(get_db)):
    """The signed-in agent's own polling unit for the election day in
    progress; outside a day, for the next day they are listed for. Agents can
    reach nothing else."""
    from app.services.election_days import day_label

    held = agent_day(db, user.id)
    if held.assignment is None:
        raise not_found(held.message or "")
    names = pu_area_names(db, held.assignment.polling_unit_id)
    return MyAssignmentOut(
        **AssignmentOut.of(held.assignment).model_dump(),
        election_day_id=held.day.id if held.day else None,
        election_day_label=day_label(held.day) if held.day else None,
        in_progress=held.in_progress,
        elections=[_my_election(a.election, names) for a in held.assignments if a.election is not None],
    )


@router.get("/election", response_model=AgentElectionOut)
def my_election(
    election_id: uuid.UUID | None = Query(None, alias="election"),
    user: User = Depends(require_agent), db: Session = Depends(get_db),
):
    """An election's set-up, plus the agent's own polling unit. With
    ?election=<id>, that election, from its date on (Lagos), so a phone
    still holding a past election's photo or result can send it; without,
    the current election.

    The phone keeps a copy so the confirm screen and checks work offline.
    """
    if election_id:
        election = db.scalar(select(Election).where(Election.id == election_id).options(
            selectinload(Election.election_parties).selectinload(ElectionParty.party)))
        if election is None or not is_open_to_agents(election):
            raise HTTPException(404, NOT_TODAY)
    else:
        election = require_current_election(db)
    if user.agent_type in ("ward", "lga"):
        from app.api.v1.collation import coalition_election

        return coalition_election(db, user, election)
    # The polling unit on that election's agent list (None: not theirs).
    assignment = active_assignment_for_agent(db, user.id, election)
    return AgentElectionOut(
        **election_out(election).model_dump(),
        polling_unit=PollingUnitRef.of(assignment.polling_unit) if assignment else None,
    )


class DayElectionOut(BaseModel):
    id: uuid.UUID
    type: str
    label: str
    short_label: str = ""
    # The election's area holding the polling unit ("Plateau North").
    area_name: str | None = None
    # "not_sent", or the current version's status.
    status: str
    result_id: uuid.UUID | None
    version_number: int | None
    # False for an earlier election the phone still holds something for.
    on_day: bool = True
    election_date: date | None = None
    # A test election: the phone labels its tab, header and forms TEST.
    is_test: bool = False


class ElectionDayOut(BaseModel):
    # Today in Nigeria (Africa/Lagos): the agent's election day.
    date: date
    # Checked in today (one check-in covers every election on the date).
    checked_in: bool
    # Today's elections in the usual order, then any earlier ones named in
    # ?include=; empty when there is none.
    elections: list[DayElectionOut]
    # Where the agent votes, for the phone's header ("Kano · Kano Municipal").
    state_name: str | None = None
    lga_name: str | None = None
    # The election day in progress (or the next one) and whether the agent
    # is on its agent list; ``message`` says what to do when not.
    election_day_label: str | None = None
    in_progress: bool = False
    listed: bool = True
    message: str | None = None
    # polling_unit, ward or lga. Coalition agents send a collation sheet per
    # election (no check-in); ``collation`` is their ward or LGA.
    agent_type: str = "polling_unit"
    collation: dict | None = None


def _include_ids(raw: str | None) -> list[uuid.UUID]:
    ids = []
    for part in (raw or "").split(",")[:20]:
        try:
            ids.append(uuid.UUID(part.strip()))
        except ValueError:
            continue
    return ids


@router.get("/election-day", response_model=ElectionDayOut)
def election_day(
    include: str | None = Query(
        None, max_length=800,
        description="Comma-separated ids of earlier elections the phone still holds a "
        "photo, result or draft for. Listed after today's (on_day false).",
    ),
    user: User = Depends(require_agent), db: Session = Depends(get_db),
):
    """Today's forms for the agent's polling unit, each with its status, and
    any earlier election the phone asks for, so nothing it holds is lost."""
    from app.services import election_days

    if user.agent_type in ("ward", "lga"):
        from app.api.v1.collation import coalition_day_out

        return coalition_day_out(db, user, _include_ids(include))
    # The agent's day is an election day's window (across midnight), else today.
    mine = agent_day(db, user.id)
    today = mine.day.day_date if (mine.in_progress and mine.day) else election_service.lagos_today()
    assignment = mine.assignment
    pu_id = assignment.polling_unit_id if assignment else None
    checked = bool(assignment and mine.in_progress and db.scalar(select(CheckIn.id).where(
        CheckIn.agent_id == user.id, CheckIn.election_date == today)))
    # Exactly the elections the agent covers at their polling unit today (only
    # theirs, and only those that cover it); none when not on any list.
    todays = []
    if assignment is not None and mine.in_progress:
        todays = election_service.agent_elections_now(db, pu_id, agent_id=user.id)
        if mine.day is not None:
            todays = [e for e in todays if e.id in mine.election_ids]
    seen = {e.id for e in todays}
    earlier = [
        e for e in db.scalars(
            select(Election).where(Election.id.in_(_include_ids(include)))
            .order_by(Election.election_date, election_service.election_type_rank(), Election.name)
        )
        if e.id not in seen and is_open_to_agents(e) and e.archived_at is None
    ]
    out = []
    names = pu_area_names(db, pu_id) if pu_id else {}
    for election in [*todays, *earlier]:
        # An earlier election's polling unit is the one on its own day's list.
        held_pu = pu_id if election.id in seen else getattr(
            active_assignment_for_agent(db, user.id, election), "polling_unit_id", None)
        result = db.scalar(select(Result).where(Result.election_id == election.id,
                                                Result.polling_unit_id == held_pu)) if held_pu else None
        version = db.get(ResultVersion, result.current_version_id) if result and result.current_version_id else None
        out.append(DayElectionOut(
            id=election.id, type=election_type_key(election), label=election.name,
            short_label=short_label(election),
            area_name=election_area_name(election, names) if held_pu else None,
            status=version.status.value if version else "not_sent",
            result_id=result.id if result else None,
            version_number=version.version_number if version else None,
            on_day=election.id in seen, election_date=election.election_date, is_test=election.is_test,
        ))
    lga = assignment.polling_unit.ward.lga if assignment else None
    return ElectionDayOut(date=today, checked_in=checked, elections=out,
                          state_name=lga.state.name if lga else None, lga_name=lga.name if lga else None,
                          election_day_label=election_days.day_label(mine.day) if mine.day else None,
                          in_progress=mine.in_progress, listed=assignment is not None,
                          message=mine.message)


class ContactOut(BaseModel):
    # +234...; None when SITUATION_ROOM_PHONE is not set (the phone then says
    # "Call the situation room." with no number).
    situation_room_phone: str | None


@router.get("/contact", response_model=ContactOut)
def my_contact(user: User = Depends(require_agent)):
    """The number an agent calls for help (signed-in agents only)."""
    return ContactOut(situation_room_phone=settings.situation_room_phone)
