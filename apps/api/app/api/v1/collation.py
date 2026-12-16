"""Coalition agents and their ward / LGA collation results (EC8B / EC8C).

Agents (ward and local government coalition agents only):
  GET  /me/coalition                         their area, day and today's sheets
  POST /me/collation/photos                  register a sheet photo (then PUT, then confirm)
  POST /me/collation/photos/{id}/uploaded
  POST /me/collation/results                 version 1 (idempotency key)
  POST /me/collation/results/{id}/corrections
  GET  /me/collation/results[/{id}]

Staff (scope enforced on every request):
  GET  /collation-results?election=&level=ward|lga&state=&lga=
  GET  /collation-results/{id}               every version (audited)
  GET  /collation-photos/{id}/view           short-lived link (audited)
  GET  /coalition-agents?day=&level=&q=&page=
  POST /coalition-agents                     admins: add one, with their ward / LGA
  PUT  /coalition-agents/{agent_id}/area     admins: give or move their area
  DELETE /coalition-assignments/{id}         admins: take them off the list (kept as history)

A polling-unit agent gets 403 on every agent route here, and a coalition
agent 403 on the polling-unit ones (deps.require_pu_agent).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import AwareDatetime, BaseModel, Field, StrictInt, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.api.deps import client_ip, get_db, not_found, require_admin, require_coalition_agent, require_staff
from app.api.v1.elections import is_open_to_agents, require_agent_election
from app.models.auth import User, UserRole
from app.models.collation import FORM_OF, CoalitionAssignment, CollationResult, CollationResultVersion
from app.models.election import Election, ElectionDay, ElectionParty
from app.services import audit, coalition
from app.services import collation as service
from app.services.storage import StorageAdapter, StorageError, get_storage

router = APIRouter(tags=["Coalition agents and collation results"])

Figure = Annotated[StrictInt, Field(ge=0, le=service.MAX_FIGURE)]


def storage() -> StorageAdapter:
    return get_storage()


def _fail(exc: service.CollationError | coalition.CoalitionError | StorageError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


# --- Shapes -----------------------------------------------------------------------------------


class AreaOut(BaseModel):
    level: str
    form: str  # EC8B (ward) or EC8C (local government)
    form_title: str  # "Ward collation sheet"
    code: str  # "31-12-02" or "31-12": text, leading zeros kept
    name: str
    lga_name: str
    state_name: str


def area_out(area: coalition.Area) -> AreaOut:
    return AreaOut(level=area.level, form=FORM_OF[area.level], form_title=coalition.FORM_TITLE[area.level],
                   code=area.code, name=area.name, lga_name=area.lga.name, state_name=area.lga.state.name)


class FindingOut(BaseModel):
    code: str
    kind: str
    fields: list[str]
    message: str


class PartyFigureOut(BaseModel):
    code: str
    votes: int


class VersionOut(BaseModel):
    id: uuid.UUID
    version_number: int
    status: str
    status_label: str
    figures_source: str = "agent_reported"
    total_valid_votes: int
    parties: list[PartyFigureOut]
    sn: str | None
    photo_id: uuid.UUID | None
    reading_id: uuid.UUID | None
    findings: list[FindingOut]
    submitted_by: str
    submitted_at: datetime
    received_at: datetime
    change_reason: str | None
    on_ended_assignment: bool

    @classmethod
    def of(cls, v: CollationResultVersion) -> "VersionOut":
        return cls(
            id=v.id, version_number=v.version_number, status=v.status, status_label=service.STATUS_LABELS[v.status],
            total_valid_votes=v.figures["fields"][service.VALID],
            parties=[PartyFigureOut(code=c, votes=n) for c, n in service.ordered_parties(v.figures).items()],
            sn=v.sn, photo_id=v.photo_id, reading_id=v.reading_id,
            findings=[FindingOut(code=f["code"], kind=f["kind"], fields=f.get("fields", []), message=f["message"])
                      for f in v.findings],
            submitted_by=v.submitted_by.full_name, submitted_at=v.client_submitted_at, received_at=v.received_at,
            change_reason=v.change_reason, on_ended_assignment=v.on_ended_assignment,
        )


class ResultOut(BaseModel):
    id: uuid.UUID
    election_id: uuid.UUID
    level: str
    form: str
    area_code: str
    area_name: str
    status: str
    status_label: str
    figures_source: str = "agent_reported"
    notice: str = service.AGENT_REPORTED_NOTICE
    current_version: VersionOut
    versions: list[VersionOut]

    @classmethod
    def of(cls, db: Session, r: CollationResult) -> "ResultOut":
        from app.models.geography import LGA, Ward

        lga = db.get(LGA, r.lga_id)
        ward = db.get(Ward, r.ward_id) if r.ward_id else None
        versions = [VersionOut.of(v) for v in r.versions]
        current = next(v for v in versions if v.id == r.current_version_id)
        return cls(id=r.id, election_id=r.election_id, level=r.level, form=FORM_OF[r.level],
                   area_code=coalition.area_code(lga, ward), area_name=(ward or lga).name, status=current.status,
                   status_label=current.status_label, current_version=current, versions=versions)


class SubmittedOut(BaseModel):
    result_id: uuid.UUID
    version: VersionOut
    figures_source: str = "agent_reported"
    notice: str = service.AGENT_REPORTED_NOTICE


# --- Agent: home --------------------------------------------------------------------------------


class SheetOut(BaseModel):
    """One election's collation sheet on the agent's day."""
    id: uuid.UUID
    type: str
    label: str
    short_label: str
    status: str  # "not_sent", or the current version's status
    result_id: uuid.UUID | None
    version_number: int | None


class CoalitionHomeOut(BaseModel):
    agent_type: str
    type_label: str
    area: AreaOut | None
    election_day_id: uuid.UUID | None
    election_day_label: str | None
    in_progress: bool
    message: str | None
    sheets: list[SheetOut]


def day_sheets(db: Session, user: User, held: coalition.CoalitionDay) -> list[SheetOut]:
    """The day's elections the agent sends a sheet for, with their status."""
    from app.services.election_days import short_label
    from app.services.elections import election_type_key

    if held.assignment is None or held.day is None:
        return []
    area = coalition.area_of(db, held.assignment)
    out = []
    for e in coalition.elections_for(db, held.day, area.level, area.id):
        r = service.result_for(db, e.id, area.level, area.id)
        v = db.get(CollationResultVersion, r.current_version_id) if r and r.current_version_id else None
        out.append(SheetOut(id=e.id, type=election_type_key(e), label=e.name, short_label=short_label(e),
                            status=v.status if v else "not_sent", result_id=r.id if r else None,
                            version_number=v.version_number if v else None))
    return out


@router.get("/me/coalition", response_model=CoalitionHomeOut)
def my_coalition(user: User = Depends(require_coalition_agent), db: Session = Depends(get_db)):
    """The coalition agent's ward or LGA for the election day in progress (or
    their next one), and the sheets they send. Agents reach nothing else."""
    from app.services.election_days import day_label

    held = coalition.coalition_day(db, user.id)
    return CoalitionHomeOut(
        agent_type=user.agent_type, type_label=coalition.TYPE_LABEL[user.agent_type],
        area=area_out(coalition.area_of(db, held.assignment)) if held.assignment else None,
        election_day_id=held.day.id if held.day else None,
        election_day_label=day_label(held.day) if held.day else None, in_progress=held.in_progress,
        message=held.message, sheets=day_sheets(db, user, held),
    )


# --- Agent: photos ------------------------------------------------------------------------------


class SheetPhotoIn(BaseModel):
    election_id: uuid.UUID
    client_id: uuid.UUID
    area_code: str = Field(min_length=1, max_length=20)
    sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    size: int = Field(gt=0)
    content_type: str = Field(max_length=50)
    captured_at: AwareDatetime
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    gps_accuracy_m: float | None = Field(None, ge=0)
    shrunk: bool = False
    original_size: int | None = Field(None, gt=0)
    original_sha256: str | None = Field(None, pattern=r"^[0-9a-fA-F]{64}$")

    @field_validator("sha256", "original_sha256")
    @classmethod
    def _lower(cls, value: str | None) -> str | None:
        return value.lower() if value is not None else None

    @field_validator("content_type")
    @classmethod
    def _type(cls, value: str) -> str:
        return value.strip().lower()


class UploadOut(BaseModel):
    url: str
    method: str
    headers: dict[str, str]
    expires_at: datetime


class SheetPhotoOut(BaseModel):
    id: uuid.UUID
    client_id: uuid.UUID
    status: str
    sha256: str
    size: int
    shrunk: bool
    captured_at: datetime
    stored_at: datetime | None
    upload: UploadOut | None = None


def _photo_out(p, upload=None) -> SheetPhotoOut:
    return SheetPhotoOut(id=p.id, client_id=p.client_id, status=p.status, sha256=p.sha256, size=p.size_bytes,
                         shrunk=p.shrunk, captured_at=p.captured_at, stored_at=p.stored_at,
                         upload=UploadOut(**upload.__dict__) if upload else None)


@router.post("/me/collation/photos", response_model=SheetPhotoOut, status_code=status.HTTP_201_CREATED)
def register_sheet_photo(body: SheetPhotoIn, request: Request, response: Response,
                         user: User = Depends(require_coalition_agent), db: Session = Depends(get_db),
                         store: StorageAdapter = Depends(storage)):
    """Register the sheet's photo before uploading it. A repeat returns the
    same photo (200) and, if not stored yet, a fresh link."""
    election = require_agent_election(db, body.election_id)
    try:
        out = service.register_photo(db, user, election,
                                     service.SheetPhoto(**body.model_dump(exclude={"election_id"})), store,
                                     ip=client_ip(request))
    except (service.CollationError, StorageError) as exc:
        raise _fail(exc) from None
    if not out.created:
        response.status_code = status.HTTP_200_OK
    return _photo_out(out.photo, out.upload)


@router.post("/me/collation/photos/{photo_id}/uploaded", response_model=SheetPhotoOut)
def sheet_photo_uploaded(photo_id: uuid.UUID, request: Request, user: User = Depends(require_coalition_agent),
                         db: Session = Depends(get_db), store: StorageAdapter = Depends(storage)):
    try:
        return _photo_out(service.confirm_uploaded(db, user, photo_id, store, ip=client_ip(request)))
    except (service.CollationError, StorageError) as exc:
        raise _fail(exc) from None


# --- Agent: results -----------------------------------------------------------------------------


class _SheetIn(BaseModel):
    election_id: uuid.UUID
    idempotency_key: uuid.UUID
    # {"valid": total valid votes}: the one numbered line besides the parties.
    fields: dict[str, Figure]
    # Tracked parties by code plus OTHERS ("All other parties").
    parties: dict[str, Figure]
    sn: str | None = Field(None, max_length=30)
    photo_id: uuid.UUID | None = None
    submitted_at: AwareDatetime


class SheetIn(_SheetIn):
    area_code: str = Field(min_length=1, max_length=20)


class SheetCorrectionIn(_SheetIn):
    reason: str = Field(min_length=1, max_length=service.MAX_REASON)


def _sub(body: _SheetIn, **extra) -> service.SheetSubmission:
    return service.SheetSubmission(idempotency_key=body.idempotency_key, fields=dict(body.fields),
                                   parties=dict(body.parties), submitted_at=body.submitted_at, sn=body.sn,
                                   photo_id=body.photo_id, **extra)


def _submitted(out: service.SubmittedSheet, response: Response) -> SubmittedOut:
    if not out.created:
        response.status_code = status.HTTP_200_OK
    return SubmittedOut(result_id=out.version.result_id, version=VersionOut.of(out.version))


@router.post("/me/collation/results", response_model=SubmittedOut, status_code=status.HTTP_201_CREATED)
def submit_sheet(body: SheetIn, request: Request, response: Response,
                 user: User = Depends(require_coalition_agent), db: Session = Depends(get_db)):
    """The confirmed totals of the agent's ward or LGA (version 1). A repeat
    returns the same version (200)."""
    election = require_agent_election(db, body.election_id)
    try:
        out = service.submit(db, user, election, _sub(body, area_code=body.area_code.strip()), ip=client_ip(request))
    except service.CollationError as exc:
        raise _fail(exc) from None
    return _submitted(out, response)


@router.post("/me/collation/results/{result_id}/corrections", response_model=SubmittedOut,
             status_code=status.HTTP_201_CREATED)
def correct_sheet(result_id: uuid.UUID, body: SheetCorrectionIn, request: Request, response: Response,
                  user: User = Depends(require_coalition_agent), db: Session = Depends(get_db)):
    election = require_agent_election(db, body.election_id)
    try:
        out = service.correct(db, user, election, result_id, _sub(body, reason=body.reason), ip=client_ip(request))
    except service.CollationError as exc:
        raise _fail(exc) from None
    return _submitted(out, response)


@router.get("/me/collation/results", response_model=list[ResultOut])
def my_sheets(user: User = Depends(require_coalition_agent), db: Session = Depends(get_db)):
    return [ResultOut.of(db, r) for r in service.agent_results(db, user)]


@router.get("/me/collation/results/{result_id}", response_model=ResultOut)
def my_sheet(result_id: uuid.UUID, user: User = Depends(require_coalition_agent), db: Session = Depends(get_db)):
    try:
        return ResultOut.of(db, service.agent_result(db, user, result_id))
    except service.CollationError as exc:
        raise _fail(exc) from None


# --- Staff: ward and local government results ----------------------------------------------------


class LineOut(BaseModel):
    key: str
    label: str
    reported: int | None
    pu_sum: int
    differs: bool


class RowOut(BaseModel):
    level: str
    code: str
    name: str
    lga_name: str
    polling_units: int
    pu_reported: int
    status: str
    status_label: str
    result_id: uuid.UUID | None
    version_number: int | None
    received_at: datetime | None
    findings: list[FindingOut]
    photo_id: uuid.UUID | None
    photo_state: str | None
    agent_name: str | None
    agent_phone: str | None
    sent_by: str | None
    lines: list[LineOut]
    comparison: str
    comparison_label: str


class PageOut(BaseModel):
    election_id: uuid.UUID
    level: str
    form: str
    figures_source: str = "agent_reported"
    notice: str
    states: list[dict[str, str]]
    state_code: str | None
    lgas: list[dict[str, str]]
    lga_code: str | None
    parties: list[dict[str, str]]
    rows: list[RowOut]
    totals: dict[str, int]


def _election(db: Session, election_id: uuid.UUID | None) -> Election:
    from app.api.v1.geography import resolve_election

    election = resolve_election(db, election_id)
    if election is None:
        raise HTTPException(404, "Election not found.")
    return election


@router.get("/collation-results", response_model=PageOut)
def collation_results(
    level: Literal["ward", "lga"] = Query(...),
    election_id: uuid.UUID | None = Query(None, alias="election"),
    state: str | None = Query(None, max_length=3),
    lga: str | None = Query(None, max_length=3),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """Every ward (or LGA) of a state that votes in the election, in the
    reader's scope: the coalition agent's sheet beside the sum of its polling
    units' agent results. Agent-reported throughout."""
    election = _election(db, election_id)
    try:
        page = service.collation_page(db, election, user, level, state_code=state, lga_code=lga)
    except service.CollationPageError as exc:
        raise HTTPException(exc.status_code, exc.message) from None
    return PageOut(
        election_id=election.id, level=level, form=page.form, notice=page.notice,
        states=[{"code": c, "name": n} for c, n in page.states], state_code=page.state_code,
        lgas=[{"code": c, "name": n} for c, n in page.lgas], lga_code=page.lga_code,
        parties=[{"code": c, "name": n} for c, n in page.parties],
        rows=[RowOut(
            level=r.level, code=r.code, name=r.name, lga_name=r.lga_name, polling_units=r.polling_units,
            pu_reported=r.pu_reported, status=r.status or "not_reported", status_label=r.status_label,
            result_id=r.result_id, version_number=r.version_number, received_at=r.received_at,
            findings=[FindingOut(code=f["code"], kind=f["kind"], fields=f.get("fields", []), message=f["message"])
                      for f in r.findings],
            photo_id=r.photo_id, photo_state=r.photo_state, agent_name=r.agent_name, agent_phone=r.agent_phone,
            sent_by=r.sent_by, lines=[LineOut(**line.__dict__) for line in r.lines], comparison=r.comparison,
            comparison_label=r.comparison_label,
        ) for r in page.rows],
        totals=page.totals,
    )


@router.get("/collation-results/{result_id}", response_model=ResultOut)
def collation_result(result_id: uuid.UUID, request: Request, user: User = Depends(require_staff),
                     db: Session = Depends(get_db)):
    """Every version of one ward's or LGA's sheet (audited)."""
    try:
        r = service.staff_result(db, user, result_id)
    except service.CollationError as exc:
        raise _fail(exc) from None
    out = ResultOut.of(db, r)
    audit.record(db, "collation_result.viewed", actor_id=user.id, entity_type="collation_result", entity_id=r.id,
                 ip=client_ip(request), details={"level": r.level})
    db.commit()
    return out


class ViewOut(BaseModel):
    url: str
    expires_at: datetime


@router.get("/collation-photos/{photo_id}/view", response_model=ViewOut)
def view_sheet_photo(photo_id: uuid.UUID, request: Request, user: User = Depends(require_staff),
                     db: Session = Depends(get_db), store: StorageAdapter = Depends(storage)):
    try:
        link = service.view_link(db, user, photo_id, store, ip=client_ip(request))
    except (service.CollationError, StorageError) as exc:
        raise _fail(exc) from None
    return ViewOut(url=link.url, expires_at=link.expires_at)


# --- Staff: coalition agents ---------------------------------------------------------------------


class CoalitionAgentOut(BaseModel):
    agent_id: uuid.UUID
    name: str
    phone: str | None
    level: str
    area_code: str
    area_name: str
    lga_name: str
    state_name: str
    pin_issued: bool
    signed_in: bool
    sent: int
    elections: int
    status: str
    status_label: str


class CoalitionAgentsOut(BaseModel):
    level: str
    election_day_id: uuid.UUID
    total: int
    page: int
    page_size: int
    counts: dict[str, int]
    items: list[CoalitionAgentOut]


def _day(db: Session, day_id: uuid.UUID | None) -> ElectionDay:
    from app.services.agents import room_day

    day = db.get(ElectionDay, day_id) if day_id else room_day(db)
    if day is None:
        raise not_found("Election day not found.")
    return day


@router.get("/coalition-agents", response_model=CoalitionAgentsOut)
def list_coalition_agents(
    level: Literal["ward", "lga"] = Query(...),
    day_id: uuid.UUID | None = Query(None, alias="day"),
    q: str | None = Query(None, max_length=100),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """The day's ward (or LGA) coalition agents in the reader's scope."""
    day = _day(db, day_id)
    try:
        got = service.coalition_agents(db, user, day.id, level, q=q, page=page, page_size=page_size)
    except service.CollationPageError as exc:
        raise HTTPException(exc.status_code, exc.message) from None
    items = []
    for r in got.rows:
        key, label = service.agent_status(r)
        items.append(CoalitionAgentOut(**r.__dict__, status=key, status_label=label))
    return CoalitionAgentsOut(level=level, election_day_id=day.id, total=got.total, page=page, page_size=page_size,
                              counts=got.counts, items=items)


class CoalitionAgentIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)
    phone: str = Field(min_length=1, max_length=30)
    agent_type: Literal["ward", "lga"]
    area_code: str = Field(min_length=1, max_length=20)
    election_day_id: uuid.UUID | None = None
    replace: bool = False


class AreaIn(BaseModel):
    area_code: str = Field(min_length=1, max_length=20)
    election_day_id: uuid.UUID | None = None
    replace: bool = False


class AssignedOut(BaseModel):
    agent_id: uuid.UUID
    agent_type: str
    assignment_id: uuid.UUID
    election_day_id: uuid.UUID
    area: AreaOut


def assign_area(db: Session, agent: User, agent_type: str, area_code: str, day_id: uuid.UUID | None,
                replace: bool, actor: User, ip: str | None) -> AssignedOut:
    """Give a coalition agent their ward or LGA for a day (default: the room's
    day). Does not commit."""
    area = coalition.find_area(db, area_code, agent_type)
    if area is None:
        noun = coalition.LEVEL_NOUN[agent_type]
        example = "31-12-02" if agent_type == "ward" else "31-12"
        raise coalition.CoalitionError(f"{area_code!r} is not a {noun} code on our list (e.g. {example}).", 422)
    day = _day(db, day_id)
    a = coalition.assign(db, agent, area, day, actor_id=actor.id, replace=replace, ip=ip, source="room")
    return AssignedOut(agent_id=agent.id, agent_type=agent.agent_type, assignment_id=a.id, election_day_id=day.id,
                       area=area_out(area))


@router.post("/coalition-agents", response_model=AssignedOut, status_code=status.HTTP_201_CREATED)
def add_coalition_agent(body: CoalitionAgentIn, request: Request, user: User = Depends(require_admin),
                        db: Session = Depends(get_db)):
    """Add a ward or local government coalition agent with their area (admins)."""
    from app.services import agents as agent_service

    ip = client_ip(request)
    try:
        agent = agent_service.create_agent(db, full_name=body.full_name, phone=body.phone, actor_id=user.id, ip=ip)
        coalition.set_type(db, agent, body.agent_type, actor_id=user.id, ip=ip)
        out = assign_area(db, agent, body.agent_type, body.area_code, body.election_day_id, body.replace, user, ip)
        db.commit()
    except (agent_service.AgentError, coalition.CoalitionError) as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message) from None
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Someone else changed this at the same time. Try again.") from None
    return out


@router.put("/coalition-agents/{agent_id}/area", response_model=AssignedOut)
def set_coalition_area(agent_id: uuid.UUID, body: AreaIn, request: Request, user: User = Depends(require_admin),
                       db: Session = Depends(get_db)):
    agent = db.scalar(select(User).where(User.id == agent_id, User.role == UserRole.AGENT))
    if agent is None or not coalition.is_coalition(agent):
        raise not_found("Coalition agent not found.")
    try:
        out = assign_area(db, agent, agent.agent_type, body.area_code, body.election_day_id, body.replace, user,
                          client_ip(request))
        db.commit()
    except coalition.CoalitionError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message) from None
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Someone else changed this at the same time. Try again.") from None
    return out


@router.delete("/coalition-assignments/{assignment_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_coalition_assignment(assignment_id: uuid.UUID, request: Request, user: User = Depends(require_admin),
                                db: Session = Depends(get_db)):
    a = db.get(CoalitionAssignment, assignment_id)
    if a is None:
        raise not_found("Assignment not found.")
    coalition.end(db, a, actor_id=user.id, ip=client_ip(request))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- The phone's election set-up and day, for coalition agents (called from me.py) ------------------


def coalition_election(db: Session, user: User, election: Election):
    """GET /me/election for a coalition agent: the election's set-up with the
    collation sheet's lines (total valid votes + the party rows)."""
    from app.api.v1.elections import AgentElectionOut, CollationRef, FieldOut, election_out

    held = coalition.coalition_day(db, user.id)
    ref = None
    if (held.assignment is not None and election.election_day_id == held.assignment.election_day_id
            and coalition.election_problem(db, election, held.assignment.level,
                                           held.assignment.ward_id or held.assignment.lga_id) is None):
        a = coalition.area_of(db, held.assignment)
        ref = CollationRef(level=a.level, form=FORM_OF[a.level], form_title=coalition.FORM_TITLE[a.level],
                           code=a.code, name=a.name, lga_name=a.lga.name)
    base = election_out(election).model_dump()
    base["fields"] = [FieldOut(**f) for f in service.FIELDS]
    return AgentElectionOut(**base, polling_unit=None, collation=ref)


def coalition_day_out(db: Session, user: User, include: list[uuid.UUID]):
    """GET /me/election-day for a coalition agent: their sheets today (one per
    election with their level that covers their area), then any earlier
    election the phone still holds something for."""
    from app.api.v1.me import DayElectionOut, ElectionDayOut
    from app.services import election_days
    from app.services import elections as election_service
    from app.services.election_days import short_label
    from app.services.elections import election_type_key

    held = coalition.coalition_day(db, user.id)
    today = held.day.day_date if (held.in_progress and held.day) else election_service.lagos_today()
    a = held.assignment
    area = coalition.area_of(db, a) if a is not None else None
    todays = coalition.elections_for(db, held.day, area.level, area.id) if (area and held.in_progress) else []
    seen = {e.id for e in todays}
    earlier = [e for e in db.scalars(select(Election).where(Election.id.in_(include))
                                     .options(selectinload(Election.election_parties).selectinload(ElectionParty.party)))
               if e.id not in seen and is_open_to_agents(e) and e.archived_at is None]
    out = []
    for e in [*todays, *earlier]:
        r = service.result_for(db, e.id, area.level, area.id) if area else None
        v = db.get(CollationResultVersion, r.current_version_id) if r and r.current_version_id else None
        out.append(DayElectionOut(
            id=e.id, type=election_type_key(e), label=e.name, short_label=short_label(e),
            area_name=area.name if area else None, status=v.status if v else "not_sent",
            result_id=r.id if r else None, version_number=v.version_number if v else None,
            on_day=e.id in seen, election_date=e.election_date, is_test=e.is_test))
    return ElectionDayOut(
        date=today, checked_in=False, elections=out,
        state_name=area.lga.state.name if area else None, lga_name=area.lga.name if area else None,
        election_day_label=election_days.day_label(held.day) if held.day else None,
        in_progress=held.in_progress, listed=a is not None, message=held.message,
        agent_type=user.agent_type,
        collation=area_out(area).model_dump() if area else None,
    )

