"""Agent lists per election (one or more of a day's) and area: upload,
review, decide, confirm.

Admins and super admins only. Reading and confirming run as background jobs
(no request timeout); the screen polls GET /agent-lists/{id} for progress.
"""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_db, not_found, require_admin
from app.models.agents import AgentListUpload
from app.models.auth import User
from app.models.election import ElectionDay
from app.services import agent_lists as service
from app.services.election_days import day_label, ordered
from app.services.elections import election_type_key

router = APIRouter(tags=["Agent lists"])


class ListElectionOut(BaseModel):
    id: uuid.UUID
    type: str
    short_label: str


class UploadOut(BaseModel):
    id: uuid.UUID
    election_day_id: uuid.UUID
    election_day_label: str
    # The elections ticked, in the day's order, and the area.
    elections: list[ListElectionOut]
    area_level: str
    area_id: uuid.UUID
    area_label: str  # "Plateau", "Plateau North senatorial district"
    state_id: uuid.UUID
    state_name: str
    filename: str
    # queued | reading | ready | confirming | confirmed | failed | abandoned
    status: str
    phase: str | None
    progress_done: int
    progress_total: int
    # new, new_people, unchanged, conflicts, problems, rows, assignments,
    # area_pus, no_agent (codes listed with no name and no phone), and one
    # count per conflict type.
    counts: dict[str, int] | None
    decided: int
    undecided: int
    outcome: dict[str, int] | None
    error: str | None
    created_at: datetime
    expires_at: datetime
    confirmed_at: datetime | None


class ConflictOut(BaseModel):
    id: str
    type: Literal["pu_taken", "phone_elsewhere", "name_differs", "area_taken", "area_elsewhere"]
    line: int
    pu_code: str
    # The election(s) it is about ("Senate"; for a phone or name conflict,
    # the row's elections).
    election_ids: list[str]
    elections: str
    now: str
    in_file: str
    # What Move here does (phone conflicts): which elections come along.
    note: str | None = None
    # replace | cancel, or None while undecided.
    choice: str | None


class ProblemOut(BaseModel):
    line: int
    name: str
    phone_last4: str
    pu_code: str
    problem: str


class Paged[T](BaseModel):
    total: int
    items: list[T]


class DecisionsIn(BaseModel):
    decisions: dict[str, Literal["replace", "cancel"]] | None = None
    # Replace all / Cancel all.
    all: Literal["replace", "cancel"] | None = None


def _fail(exc: service.AgentListError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


def _get(db: Session, upload_id: uuid.UUID) -> AgentListUpload:
    upload = db.get(AgentListUpload, upload_id)
    if upload is None:
        raise not_found("Agent list not found.")
    return service.expire_if_due(db, upload)


def _out(db: Session, u: AgentListUpload) -> UploadOut:
    t = service.target_of(db, u)
    ids = service.conflict_ids(u.review) if u.review else {}
    decided = sum(1 for cid in ids if cid in (u.decisions or {}))
    return UploadOut(
        id=u.id, election_day_id=u.election_day_id, election_day_label=day_label(t.day),
        elections=[ListElectionOut(id=e.id, type=election_type_key(e), short_label=service.short(e))
                   for e in t.elections],
        area_level=t.area_level, area_id=t.area_id, area_label=t.area_label,
        state_id=u.state_id, state_name=t.state.name, filename=u.filename, status=u.status, phase=u.phase,
        progress_done=u.progress_done, progress_total=u.progress_total,
        counts=u.review["counts"] if u.review else None, decided=decided, undecided=len(ids) - decided,
        outcome=u.outcome, error=u.error, created_at=u.created_at, expires_at=u.expires_at,
        confirmed_at=u.confirmed_at,
    )


def _ids(raw: str) -> list[uuid.UUID]:
    out = []
    for part in (raw or "").split(","):
        if part.strip():
            try:
                out.append(uuid.UUID(part.strip()))
            except ValueError:
                raise HTTPException(422, f"{part.strip()!r} is not an election id.") from None
    return out


def _target(db: Session, day_id: uuid.UUID, election_ids: str, area_level: str,
            area_id: uuid.UUID) -> service.Target:
    day = db.get(ElectionDay, day_id)
    if day is None:
        raise not_found("Election day not found.")
    try:
        return service.resolve_target(db, day, _ids(election_ids), area_level, area_id)
    except service.AgentListError as exc:
        raise _fail(exc) from None


@router.post("/agent-lists", response_model=UploadOut, status_code=202)
def upload_agent_list(
    request: Request,
    file: UploadFile = File(...),
    election_day_id: uuid.UUID = Form(...),
    election_ids: str = Form(..., description="Comma-separated ids of the day's elections ticked."),
    area_level: Literal["state", "senatorial_district", "federal_constituency", "state_constituency"] = Form(...),
    area_id: uuid.UUID = Form(...),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Keep the file and start reading it in the background. Nothing is saved
    to the agent lists until Confirm."""
    target = _target(db, election_day_id, election_ids, area_level, area_id)
    content = file.file.read(service.MAX_BYTES + 1)
    try:
        upload = service.start(db, target=target, content=content, filename=file.filename or "agents",
                               actor=user, ip=client_ip(request))
    except service.AgentListError as exc:
        raise _fail(exc)
    return _out(db, upload)


@router.get("/agent-lists/template")
def agent_list_template(
    day: uuid.UUID, elections: str, level: str, area: uuid.UUID,
    user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    """An .xlsx with every polling unit of the area that votes in the
    elections, with its agent for each one (if any)."""
    t = _target(db, day, elections, level, area)
    slug = "-".join(service.short(e).lower().replace(" ", "-") for e in t.elections)
    name = f"agents-{slug}-{t.area_name.lower().replace(' ', '-').replace('/', '-')}-{t.day.day_date.isoformat()}.xlsx"
    if t.day.is_test:
        name = f"TEST-{name}"
    return Response(service.template_xlsx(db, t),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


class AreaChoiceOut(BaseModel):
    id: uuid.UUID
    name: str
    state_name: str
    state_id: uuid.UUID


@router.get("/agent-lists/areas", response_model=list[AreaChoiceOut])
def agent_list_areas(
    day: uuid.UUID, elections: str,
    level: Literal["state", "senatorial_district", "federal_constituency", "state_constituency"],
    user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    """The areas of this kind that vote in every one of the elections, for
    the upload form (states, or the election's own areas)."""
    d = db.get(ElectionDay, day)
    if d is None:
        raise not_found("Election day not found.")
    wanted = set(_ids(elections))
    chosen = ordered([e for e in d.elections if e.id in wanted and e.archived_at is None])
    if not chosen:
        raise HTTPException(422, "Tick at least one election of this day.")
    if level not in service.allowed_areas(chosen):
        raise HTTPException(422, "That kind of area is not used for these elections.")
    return [AreaChoiceOut(id=i, name=n, state_name=s, state_id=sid)
            for i, n, s, sid in service.area_choices(db, d, chosen, level)]


@router.get("/agent-lists/{upload_id}", response_model=UploadOut)
def get_agent_list(upload_id: uuid.UUID, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return _out(db, _get(db, upload_id))


@router.get("/agent-lists/{upload_id}/conflicts", response_model=Paged[ConflictOut])
def agent_list_conflicts(
    upload_id: uuid.UUID,
    type: Literal["pu_taken", "phone_elsewhere", "name_differs", "area_taken", "area_elsewhere"] | None = None,
    offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500),
    user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    u = _get(db, upload_id)
    items = [c for r in (u.review or {}).get("rows", []) for c in r["conflicts"] if type is None or c["type"] == type]
    chosen = u.decisions or {}
    return Paged[ConflictOut](total=len(items), items=[
        ConflictOut(**{k: v for k, v in c.items() if k in ConflictOut.model_fields}, choice=chosen.get(c["id"]))
        for c in items[offset:offset + limit]])


@router.get("/agent-lists/{upload_id}/problems", response_model=Paged[ProblemOut])
def agent_list_problems(
    upload_id: uuid.UUID, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500),
    user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    u = _get(db, upload_id)
    items = (u.review or {}).get("problems", [])
    return Paged[ProblemOut](total=len(items), items=[
        ProblemOut(line=p["line"], name=p["name"], phone_last4=service.last4(p["phone"]) if p["phone"] else "",
                   pu_code=p["pu_code"], problem=p["problem"]) for p in items[offset:offset + limit]])


@router.get("/agent-lists/{upload_id}/problems.csv")
def agent_list_problems_csv(upload_id: uuid.UUID, user: User = Depends(require_admin),
                            db: Session = Depends(get_db)):
    u = _get(db, upload_id)
    day = db.get(ElectionDay, u.election_day_id)
    test = bool(day and day.is_test)
    body = service.problems_csv(u)
    if test:
        body = f"TEST ELECTION DAY: {day.name}. Synthetic data, not real agents.\n" + body
    return Response(body, media_type="text/csv",
                    headers={"Content-Disposition":
                             f'attachment; filename="{"TEST-" if test else ""}problems-{u.id}.csv"',
                             "Cache-Control": "no-store"})


@router.put("/agent-lists/{upload_id}/decisions", response_model=UploadOut)
def decide(upload_id: uuid.UUID, body: DecisionsIn, user: User = Depends(require_admin),
           db: Session = Depends(get_db)):
    u = _get(db, upload_id)
    try:
        service.decide(db, u, decisions=body.decisions, all_choice=body.all)
    except service.AgentListError as exc:
        raise _fail(exc)
    return _out(db, u)


@router.post("/agent-lists/{upload_id}/confirm", response_model=UploadOut, status_code=202)
def confirm(upload_id: uuid.UUID, request: Request, user: User = Depends(require_admin),
            db: Session = Depends(get_db)):
    """Save the list with the choices made. Runs in the background."""
    u = _get(db, upload_id)
    try:
        service.request_confirm(db, u, actor=user, ip=client_ip(request))
    except service.AgentListError as exc:
        raise _fail(exc)
    return _out(db, u)


@router.post("/agent-lists/{upload_id}/abandon", response_model=UploadOut)
def abandon(upload_id: uuid.UUID, request: Request, user: User = Depends(require_admin),
            db: Session = Depends(get_db)):
    u = _get(db, upload_id)
    try:
        service.abandon(db, u, actor=user, ip=client_ip(request))
    except service.AgentListError as exc:
        raise _fail(exc)
    return _out(db, u)


@router.get("/agent-lists", response_model=list[UploadOut])
def recent_agent_lists(
    day: uuid.UUID | None = None, state: uuid.UUID | None = None,
    user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    """The latest 20 uploads (for a day, and an area's state, if given), newest first."""
    stmt = select(AgentListUpload).order_by(AgentListUpload.created_at.desc()).limit(20)
    if day is not None:
        stmt = stmt.where(AgentListUpload.election_day_id == day)
    if state is not None:
        stmt = stmt.where(AgentListUpload.state_id == state)
    return [_out(db, service.expire_if_due(db, u)) for u in db.scalars(stmt)]
