"""Calls from the situation room to agents (app/services/calls.py).

Coordinators (in scope), admins and super admins; the legal team is refused
(require_staff). An agent is only reached through the scoped agent query, so
a coordinator gets 404 for anyone outside their LGA or ward.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_db, not_found, require_staff
from app.api.v1.agents import _get_agent_in_scope
from app.api.v1.geography import resolve_election
from app.api.v1.schemas import CallOut
from app.models.auth import User
from app.models.calls import AgentCall
from app.services import calls as call_service

router = APIRouter(tags=["Calls to agents"])


def _fail(exc: call_service.CallError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


class StartedCallOut(CallOut):
    # With ?dial=true only (voice and typed calling, which never had the
    # number): what the tel: link dials. Never shown on screen.
    dial: str | None = None


@router.post("/agents/{agent_id}/calls", response_model=StartedCallOut, status_code=status.HTTP_201_CREATED)
def start_call(
    agent_id: uuid.UUID, request: Request,
    dial: bool = Query(False, description="Return the number to dial (the call dialog, which shows only its last 4 digits)."),
    election: uuid.UUID | None = Query(None, description="The election the room has chosen (a TEST election "
                                       "on a TEST day). Default: the one the agent holds on their open day."),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """The caller pressed Call (the phone dials the tel: link). Audited call.started.
    Filed under ``election`` if given and the agent is on its list; else under
    the election the agent holds on their open day; else the current one."""
    # The PU recorded with the call: the agent's on that election's list.
    chosen = resolve_election(db, election) if election is not None else None
    agent, assignment = _get_agent_in_scope(db, user, agent_id, election)
    if assignment is None and election is not None:
        agent, assignment = _get_agent_in_scope(db, user, agent_id)
    try:
        call = call_service.start_call(db, user, agent, assignment, ip=client_ip(request), chosen=chosen)
    except call_service.CallError as exc:
        db.rollback()
        raise _fail(exc) from None
    db.commit()
    db.refresh(call)
    out = StartedCallOut(**CallOut.of(call_service.view(call)).model_dump())
    if dial:
        out.dial = call.phone
    return out


class OutcomeIn(BaseModel):
    outcome: str = Field(description="reached, no_answer, switched_off, busy or wrong_number")
    note: str | None = Field(None, max_length=2000)


@router.post("/calls/{call_id}/outcome", response_model=CallOut)
def record_outcome(
    call_id: uuid.UUID, body: OutcomeIn, request: Request,
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """How the call went, once, by the caller. Audited call.outcome."""
    call = db.scalar(select(AgentCall).where(AgentCall.id == call_id).with_for_update())
    if call is None:
        raise not_found("Call not found.")
    # The agent must still be in the caller's scope.
    _get_agent_in_scope(db, user, call.agent_id)
    try:
        call_service.record_outcome(db, user, call, body.outcome, body.note, ip=client_ip(request))
    except call_service.CallError as exc:
        db.rollback()
        raise _fail(exc) from None
    db.commit()
    db.refresh(call)
    return CallOut.of(call_service.view(call))


@router.get("/agents/{agent_id}/calls", response_model=list[CallOut])
def agent_calls(
    agent_id: uuid.UUID, limit: int = Query(call_service.HISTORY_LIMIT, ge=1, le=50),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """The latest calls to this agent, newest first."""
    agent, _ = _get_agent_in_scope(db, user, agent_id)
    return [CallOut.of(c) for c in call_service.history_for_agent(db, agent.id, limit)]
