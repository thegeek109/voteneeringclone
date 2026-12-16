"""PU detail for the situation room: the polling unit, its agent, the check-in
and status taps for an election date, and its result for every election held
that day. Figures are agent-reported, never official."""

import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import client_ip, get_db, require_staff
from app.api.v1.elections import require_current_election
from app.api.v1.results import AreaRefOut, StaffResultOut, staff_detail
from app.api.v1.schemas import CallOut
from app.models.auth import User
from app.models.checkins import STATUS_KIND_LABELS, CheckIn
from app.models.election import Election
from app.models.results import Result, ResultVersion
from app.services import audit
from app.services import calls as call_service
from app.services import results as result_service
from app.services.agents import active_assignment_for_pu, find_pu
from app.services.checkins import position_note
from app.services.elections import election_type_key, elections_on, settings_of
from app.services.scope import can_see_polling_unit

router = APIRouter(tags=["Polling units"])


class PuAgentOut(BaseModel):
    id: uuid.UUID
    name: str
    phone: str | None
    assigned_at: datetime
    phone_may_be_wrong: bool = False
    last_call: CallOut | None = None


class TapOut(BaseModel):
    kind: str
    label: str
    at: datetime  # phone clock
    received_at: datetime


class PuCheckInOut(BaseModel):
    agent: str
    at: datetime  # phone clock
    received_at: datetime
    position: str  # near | far | no_position | no_pu_location
    position_note: str
    distance_m: float | None
    taps: list[TapOut]


class PuElectionOut(BaseModel):
    id: uuid.UUID
    name: str
    election_type: str
    status: str
    status_label: str
    result: StaffResultOut | None  # None: not reported
    is_test: bool = False
    # The polling unit votes in this election (its tab opens the same unit);
    # else the tab says "Not in this election" (spec 8.22).
    in_election: bool = True


class PuIncidentOut(BaseModel):
    id: uuid.UUID
    ref: str
    kind: str
    title: str
    severity: str
    severity_label: str
    status: str
    status_label: str
    description: str | None
    agent: str
    received_at: datetime
    time_text: str
    handled_by: str | None
    photos: int
    is_test: bool


class PuDetailOut(BaseModel):
    code: str
    name: str
    ward: AreaRefOut
    lga: AreaRefOut
    state: AreaRefOut | None = None
    registered_voters_held: int | None
    election_date: date
    selected_election_id: uuid.UUID
    agent: PuAgentOut | None
    check_in: PuCheckInOut | None
    elections: list[PuElectionOut]
    # Calls about this PU (to whoever held it), newest first, at most 10.
    calls: list[CallOut] = []
    # Incidents reported at this PU on the election's day, worst first.
    incidents: list[PuIncidentOut] = []
    figures_source: str = result_service.AGENT_REPORTED
    notice: str = result_service.AGENT_REPORTED_NOTICE


@router.get("/polling-units/{code}", response_model=PuDetailOut)
def polling_unit_detail(
    code: str, request: Request, election_id: uuid.UUID | None = Query(None, alias="election"),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """One polling unit in the reader's scope (either code form: 31-12-02-006 or 031-12-02-006)."""
    pu = find_pu(db, code)
    if pu is None or not can_see_polling_unit(user, pu):
        raise HTTPException(404, "Polling unit not found.")
    election = db.get(Election, election_id) if election_id else require_current_election(db)
    if election is None:
        raise HTTPException(404, "Election not found")

    # The agent on that election's day's list.
    assignment = active_assignment_for_pu(db, pu.id, election)
    agent = None
    if assignment is not None:
        last = call_service.last_calls(db, [assignment.agent.id]).get(assignment.agent.id)
        agent = PuAgentOut(id=assignment.agent.id, name=assignment.agent.full_name,
                           phone=assignment.agent.phone, assigned_at=assignment.assigned_at,
                           phone_may_be_wrong=assignment.agent.phone_suspect_since is not None,
                           last_call=CallOut.of(last) if last else None)

    # The check-in for that date: the current agent's, else the latest one at this PU.
    rows = list(db.scalars(
        select(CheckIn)
        .where(CheckIn.election_date == election.election_date, CheckIn.polling_unit_id == pu.id)
        .options(selectinload(CheckIn.updates), selectinload(CheckIn.agent))
        .order_by(CheckIn.received_at.desc())
    ))
    row = next((r for r in rows if assignment and r.assignment_id == assignment.id), rows[0] if rows else None)
    check_in = None
    if row is not None:
        where, note = position_note(row, settings_of(election).checkin_far_m)
        check_in = PuCheckInOut(
            agent=row.agent.full_name, at=row.client_at, received_at=row.received_at,
            position=where, position_note=note, distance_m=row.distance_m,
            taps=[TapOut(kind=u.kind.value, label=STATUS_KIND_LABELS[u.kind], at=u.client_at,
                         received_at=u.received_at)
                  for u in sorted(row.updates, key=lambda u: u.client_at)],
        )

    day = elections_on(db, election.election_date)
    if all(e.id != election.id for e in day):
        day.append(election)
    results = {
        r.election_id: r for r in db.scalars(
            select(Result)
            .where(Result.polling_unit_id == pu.id, Result.election_id.in_([e.id for e in day]))
            .options(selectinload(Result.versions).selectinload(ResultVersion.submitted_by))
        )
    }
    from app.services.election_areas import covered_clause
    from app.models.geography import LGA, PollingUnit, Ward

    def covers(e: Election) -> bool:
        return bool(db.scalar(
            select(PollingUnit.id).join(Ward, Ward.id == PollingUnit.ward_id).join(LGA, LGA.id == Ward.lga_id)
            .where(PollingUnit.id == pu.id, covered_clause(e))))

    elections = []
    for e in day:
        result = results.get(e.id)
        status = result.current_version.status if result is not None else None
        elections.append(PuElectionOut(
            id=e.id, name=e.name, election_type=election_type_key(e),
            status=status.value if status else "not_reported",
            status_label=result_service.STATUS_LABELS[status],
            result=staff_detail(db, user, result) if result is not None else None,
            is_test=e.is_test,
            in_election=result is not None or covers(e),
        ))
    # Who read it: the page shows the agent's phone and the photos.
    audit.record(db, "polling_unit.viewed", actor_id=user.id, entity_type="polling_unit",
                 entity_id=pu.id, ip=client_ip(request),
                 details={"pu_code": pu.full_code, "election_id": str(election.id)})
    db.commit()
    return PuDetailOut(
        code=pu.full_code, name=pu.name,
        ward=AreaRefOut(id=pu.ward.id, code=pu.ward.code, name=pu.ward.name),
        lga=AreaRefOut(id=pu.ward.lga.id, code=pu.ward.lga.code, name=pu.ward.lga.name),
        state=AreaRefOut(id=pu.ward.lga.state.id, code=pu.ward.lga.state.code, name=pu.ward.lga.state.name),
        registered_voters_held=pu.registered_voters, election_date=election.election_date,
        selected_election_id=election.id, agent=agent, check_in=check_in, elections=elections,
        calls=[CallOut.of(c) for c in call_service.history_for_pu(db, pu.id)],
        incidents=_incidents(db, pu.id, election.election_day_id),
    )


def _incidents(db: Session, pu_id: uuid.UUID, day_id: uuid.UUID | None) -> list[PuIncidentOut]:
    from app.models.incidents import SEVERITIES, STATUSES
    from app.services import incidents as incident_service
    from app.services.elections import lagos_text

    return [PuIncidentOut(
        id=i.id, ref=i.ref, kind=i.kind, title=incident_service.title_of(i), severity=i.severity,
        severity_label=SEVERITIES[i.severity], status=i.status, status_label=STATUSES[i.status],
        description=i.description, agent=i.reported_by.full_name, received_at=i.received_at,
        time_text=lagos_text(i.received_at), handled_by=i.handled_by.full_name if i.handled_by else None,
        photos=sum(1 for p in i.photos if p.status != "awaiting_upload"), is_test=i.is_test,
    ) for i in incident_service.for_polling_unit(db, pu_id, day_id)]
