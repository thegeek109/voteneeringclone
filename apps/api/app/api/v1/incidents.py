"""Incidents and danger alerts (spec 7 and 8.3).

Agents: POST /me/incidents (a report or "I am in danger"), its photos, and
GET /me/incidents (their own, with how the room is handling them).
Situation room: the list (worst first), one incident, the danger-alert
banner, and the handling actions. Coordinators see their LGA or ward only;
the legal team reads every incident but cannot act and never receives an
agent's phone number. Out-of-scope incidents are reported as not found.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import AwareDatetime, BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_db, require_agent, require_room
from app.models.auth import User
from app.models.election import Election, ElectionDay
from app.models.incidents import (
    CATEGORIES,
    KIND_DANGER,
    SEVERITIES,
    STATUSES,
    Incident,
    IncidentPhoto,
)
from app.services import incidents as service
from app.services.election_days import day_label
from app.services.elections import lagos_text
from app.services.situation import place_name
from app.services.storage import StorageAdapter, StorageError, get_storage

router = APIRouter(tags=["Incidents"])

NOTICE = ("Incidents are reported by our agents in the field. The room checks them by calling the agent; "
          "they are not verified facts.")


def storage() -> StorageAdapter:
    return get_storage()


def _fail(exc: Exception) -> HTTPException:
    if isinstance(exc, service.IncidentError):
        return HTTPException(exc.status_code, exc.message)
    return HTTPException(502, str(exc))


# --- Agent ------------------------------------------------------------------------------------------


class IncidentIn(BaseModel):
    idempotency_key: uuid.UUID = Field(description="Made on the phone; the same for every retry.")
    kind: str = Field(description="report | danger")
    category: str | None = Field(None, description=f"Reports only: {', '.join(CATEGORIES)}")
    severity: str | None = Field(None, description="Reports only: low | serious | critical")
    description: str | None = Field(None, max_length=2000)
    place_code: str | None = Field(None, max_length=20, description="The PU code or area code the phone shows.")
    reported_at: AwareDatetime = Field(description="Phone clock when Send (or the danger button) was pressed.")
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    gps_accuracy_m: float | None = Field(None, ge=0, le=100_000)
    photos: int = Field(0, ge=0, le=3, description="How many photos follow.")


class MyIncidentOut(BaseModel):
    id: uuid.UUID
    ref: str
    kind: str
    title: str
    severity: str
    severity_label: str
    status: str
    status_label: str
    text: str  # what the phone shows about how it is being handled
    reported_at: datetime  # phone clock
    received_at: datetime
    photos_expected: int
    photos_received: int
    is_test: bool

    @classmethod
    def of(cls, i: Incident) -> "MyIncidentOut":
        return cls(id=i.id, ref=i.ref, kind=i.kind, title=service.title_of(i), severity=i.severity,
                   severity_label=SEVERITIES[i.severity], status=i.status, status_label=STATUSES[i.status],
                   text=service.agent_view_status(i), reported_at=i.client_at, received_at=i.received_at,
                   photos_expected=i.photos_expected,
                   photos_received=sum(1 for p in i.photos if p.status != "awaiting_upload"), is_test=i.is_test)


@router.post("/me/incidents", response_model=MyIncidentOut, status_code=status.HTTP_201_CREATED)
def report_incident(body: IncidentIn, request: Request, response: Response,
                    user: User = Depends(require_agent), db: Session = Depends(get_db)):
    """An incident report or a danger alert, for the agent's own polling unit
    or area on their election day. A repeat with the same key returns the
    first (200)."""
    req = service.Report(
        idempotency_key=body.idempotency_key, kind=body.kind, client_at=body.reported_at, category=body.category,
        severity=body.severity, description=body.description, place_code=body.place_code,
        latitude=body.latitude, longitude=body.longitude, gps_accuracy_m=body.gps_accuracy_m, photos=body.photos,
    )
    try:
        row, created = service.report(db, user, req, ip=client_ip(request))
    except service.IncidentError as exc:
        raise _fail(exc) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return MyIncidentOut.of(row)


@router.get("/me/incidents", response_model=list[MyIncidentOut])
def my_incidents(user: User = Depends(require_agent), db: Session = Depends(get_db)):
    """The agent's own reports of the last 3 days, newest first."""
    return [MyIncidentOut.of(i) for i in service.agent_incidents(db, user)]


class IncidentPhotoIn(BaseModel):
    client_id: uuid.UUID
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


class IncidentPhotoOut(BaseModel):
    id: uuid.UUID
    client_id: uuid.UUID
    status: str
    sha256: str
    size: int
    shrunk: bool
    captured_at: datetime
    stored_at: datetime | None
    upload: UploadOut | None = None


def _photo_out(p: IncidentPhoto, upload=None) -> IncidentPhotoOut:
    return IncidentPhotoOut(id=p.id, client_id=p.client_id, status=p.status, sha256=p.sha256, size=p.size_bytes,
                            shrunk=p.shrunk, captured_at=p.captured_at, stored_at=p.stored_at,
                            upload=UploadOut(**upload.__dict__) if upload else None)


@router.post("/me/incidents/{incident_id}/photos", response_model=IncidentPhotoOut,
             status_code=status.HTTP_201_CREATED)
def register_incident_photo(incident_id: uuid.UUID, body: IncidentPhotoIn, request: Request, response: Response,
                            user: User = Depends(require_agent), db: Session = Depends(get_db),
                            store: StorageAdapter = Depends(storage)):
    """Register one of the report's photos before uploading it straight to
    storage. A repeat returns the same photo (200) and, if not stored yet, a
    fresh link."""
    try:
        out = service.register_photo(db, user, incident_id, service.PhotoRegistration(**body.model_dump()), store,
                                     ip=client_ip(request))
    except (service.IncidentError, StorageError) as exc:
        raise _fail(exc) from None
    if not out.created:
        response.status_code = status.HTTP_200_OK
    return _photo_out(out.photo, out.upload)


@router.post("/me/incident-photos/{photo_id}/uploaded", response_model=IncidentPhotoOut)
def incident_photo_uploaded(photo_id: uuid.UUID, request: Request, user: User = Depends(require_agent),
                            db: Session = Depends(get_db), store: StorageAdapter = Depends(storage)):
    try:
        return _photo_out(service.confirm_uploaded(db, user, photo_id, store, ip=client_ip(request)))
    except (service.IncidentError, StorageError) as exc:
        raise _fail(exc) from None


# --- Situation room ------------------------------------------------------------------------------------


class DayOut(BaseModel):
    id: uuid.UUID
    label: str
    is_test: bool


class AgentOut(BaseModel):
    id: uuid.UUID
    name: str
    # Never sent to the legal team (spec 8.9).
    phone: str | None


class PhotoOut(BaseModel):
    id: uuid.UUID
    status: str
    sha256: str
    captured_at: datetime
    stored_at: datetime | None
    shrunk: bool


class EventOut(BaseModel):
    at: datetime
    kind: str
    text: str
    by: str | None
    note: str | None
    escalation_ref: str | None


class IncidentOut(BaseModel):
    id: uuid.UUID
    ref: str
    kind: str
    title: str
    category: str | None
    severity: str
    severity_label: str
    status: str
    status_label: str
    description: str | None
    level: str
    place: str  # "31-09-13-006 · Church of Christ, Kabong · Jos North"
    pu_code: str | None
    pu_name: str | None
    ward_name: str | None
    lga_name: str
    agent: AgentOut
    reported_at: datetime  # phone clock
    received_at: datetime
    time_text: str  # Lagos, HH:MM
    position: str
    latitude: float | None
    longitude: float | None
    handled_by: str | None
    handled_by_me: bool
    handled_at: datetime | None
    resolved_at: datetime | None
    photos_expected: int
    photos: list[PhotoOut]
    day: DayOut
    is_test: bool
    clock_ahead: bool
    on_ended_assignment: bool
    can_act: bool


class IncidentDetailOut(IncidentOut):
    events: list[EventOut]
    escalations: list[str] = []


def _day_out(day: ElectionDay) -> DayOut:
    return DayOut(id=day.id, label=day_label(day), is_test=day.is_test)


def _out(user: User, i: Incident, day: ElectionDay, cls=IncidentOut, **extra) -> IncidentOut:
    agent = i.reported_by
    return cls(
        id=i.id, ref=i.ref, kind=i.kind, title=service.title_of(i), category=i.category, severity=i.severity,
        severity_label=SEVERITIES[i.severity], status=i.status, status_label=STATUSES[i.status],
        description=i.description, level=i.level, place=service.place_text(i),
        pu_code=i.polling_unit.full_code if i.polling_unit else None,
        pu_name=i.polling_unit.name if i.polling_unit else None,
        ward_name=place_name(i.ward.name) if i.ward else None, lga_name=place_name(i.lga.name),
        agent=AgentOut(id=agent.id, name=agent.full_name, phone=None if user.is_legal else agent.phone),
        reported_at=i.client_at, received_at=i.received_at, time_text=lagos_text(i.received_at),
        position=service.position_text(i), latitude=i.latitude, longitude=i.longitude,
        handled_by=i.handled_by.full_name if i.handled_by else None,
        handled_by_me=i.handled_by_id == user.id and i.status == "handling", handled_at=i.handled_at,
        resolved_at=i.resolved_at, photos_expected=i.photos_expected,
        photos=[PhotoOut(id=p.id, status=p.status, sha256=p.sha256, captured_at=p.captured_at,
                         stored_at=p.stored_at, shrunk=p.shrunk) for p in i.photos],
        day=_day_out(day), is_test=i.is_test, clock_ahead=i.clock_ahead,
        on_ended_assignment=i.on_ended_assignment, can_act=service.may_act(user, i), **extra,
    )


def _room_day(db: Session, day_id: uuid.UUID | None, election_id: uuid.UUID | None) -> ElectionDay | None:
    """The chosen day (``?day=`` or the day of ``?election=``), else the
    room's default day (never a test day unless chosen)."""
    from app.services.agents import room_day

    if day_id is not None:
        day = db.get(ElectionDay, day_id)
        if day is None:
            raise HTTPException(404, "Election day not found.")
        return day
    if election_id is not None:
        election = db.get(Election, election_id)
        if election is None or election.election_day_id is None:
            raise HTTPException(404, "Election not found.")
        return db.get(ElectionDay, election.election_day_id)
    return room_day(db)


class FilterOut(BaseModel):
    id: str
    label: str
    count: int


class IncidentListOut(BaseModel):
    day: DayOut | None
    show: str
    filters: list[FilterOut]
    total: int
    page: int
    page_size: int
    items: list[IncidentOut]
    can_act: bool
    notice: str = NOTICE


@router.get("/incidents", response_model=IncidentListOut)
def list_incidents(
    show: str = Query("open"), day_id: uuid.UUID | None = Query(None, alias="day"),
    election_id: uuid.UUID | None = Query(None, alias="election"),
    page: int = Query(1, ge=1), page_size: int = Query(100, ge=1, le=500),
    user: User = Depends(require_room), db: Session = Depends(get_db),
):
    """The day's incidents in the reader's scope, worst first (open danger
    alerts on top). Filters: open, critical, mine (taken by me), resolved, all."""
    day = _room_day(db, day_id, election_id)
    if day is None:
        return IncidentListOut(day=None, show=show, filters=[FilterOut(id=f, label=service.FILTER_LABELS[f], count=0)
                                                              for f in service.FILTERS],
                               total=0, page=page, page_size=page_size, items=[], can_act=user.is_staff)
    try:
        got = service.listing(db, user, day, show=show, page=page, page_size=page_size)
    except service.IncidentError as exc:
        raise _fail(exc) from None
    return IncidentListOut(
        day=_day_out(day), show=got.show,
        filters=[FilterOut(id=f, label=service.FILTER_LABELS[f], count=got.counts[f]) for f in service.FILTERS],
        total=got.total, page=page, page_size=page_size, items=[_out(user, i, day) for i in got.items],
        can_act=user.is_staff,
    )


class AlertOut(BaseModel):
    id: uuid.UUID
    ref: str
    agent: str
    agent_id: uuid.UUID
    agent_phone: str | None
    place: str
    pu_code: str | None
    time_text: str
    received_at: datetime
    position: str
    is_test: bool
    day_id: uuid.UUID
    can_act: bool


class AlertsOut(BaseModel):
    total: int
    items: list[AlertOut]


@router.get("/incidents/alerts", response_model=AlertsOut)
def danger_alerts(user: User = Depends(require_room), db: Session = Depends(get_db)):
    """Danger alerts nobody has taken yet, in scope: the banner on every room
    page. They stay until a named person presses "I am handling this"."""
    total, rows = service.open_alerts(db, user)
    return AlertsOut(total=total, items=[
        AlertOut(id=i.id, ref=i.ref, agent=i.reported_by.full_name, agent_id=i.reported_by_id,
                 agent_phone=None if user.is_legal else i.reported_by.phone, place=service.place_text(i),
                 pu_code=i.polling_unit.full_code if i.polling_unit else None, time_text=lagos_text(i.received_at),
                 received_at=i.received_at, position=service.position_text(i), is_test=i.is_test,
                 day_id=i.election_day_id, can_act=service.may_act(user, i))
        for i in rows
    ])


@router.get("/incidents/{incident_id}", response_model=IncidentDetailOut)
def get_incident(incident_id: uuid.UUID, request: Request, user: User = Depends(require_room),
                 db: Session = Depends(get_db)):
    """One incident with its history. Opening it is audited."""
    from sqlalchemy import select

    from app.models.inec import Escalation

    try:
        i = service.detail(db, user, incident_id, ip=client_ip(request))
    except service.IncidentError as exc:
        raise _fail(exc) from None
    cases = [e.case_ref for e in db.scalars(select(Escalation).where(Escalation.incident_id == i.id)
                                             .order_by(Escalation.case_number))]
    return _out(user, i, i.election_day, IncidentDetailOut, escalations=cases, events=[
        EventOut(at=e.created_at, kind=e.kind, text=service.event_text(e, i),
                 by=e.actor.full_name if e.actor else None, note=e.note, escalation_ref=e.escalation_ref)
        for e in i.events
    ])


class NoteIn(BaseModel):
    note: str | None = Field(None, max_length=2000)


class LegalIn(BaseModel):
    urgency: str = Field(description="act_now | for_record")
    reason: str = Field(min_length=1, max_length=2000)


class ActedOut(BaseModel):
    id: uuid.UUID
    ref: str
    status: str
    status_label: str
    handled_by: str | None


def _acted(i: Incident) -> ActedOut:
    return ActedOut(id=i.id, ref=i.ref, status=i.status, status_label=STATUSES[i.status],
                    handled_by=i.handled_by.full_name if i.handled_by else None)


def _act(fn, *args, **kwargs) -> ActedOut:
    try:
        return _acted(fn(*args, **kwargs))
    except service.IncidentError as exc:
        raise _fail(exc) from None


@router.post("/incidents/{incident_id}/take", response_model=ActedOut)
def take_incident(incident_id: uuid.UUID, request: Request, user: User = Depends(require_room),
                  db: Session = Depends(get_db)):
    """"I am handling this": the caller is named as handling it."""
    return _act(service.take, db, user, incident_id, ip=client_ip(request))


@router.post("/incidents/{incident_id}/notes", response_model=ActedOut)
def note_incident(incident_id: uuid.UUID, body: NoteIn, request: Request, user: User = Depends(require_room),
                  db: Session = Depends(get_db)):
    return _act(service.add_note, db, user, incident_id, body.note, ip=client_ip(request))


@router.post("/incidents/{incident_id}/resolve", response_model=ActedOut)
def resolve_incident(incident_id: uuid.UUID, body: NoteIn, request: Request, user: User = Depends(require_room),
                     db: Session = Depends(get_db)):
    """Resolved, with a note saying what was done (required)."""
    return _act(service.resolve, db, user, incident_id, body.note, ip=client_ip(request))


@router.post("/incidents/{incident_id}/reopen", response_model=ActedOut)
def reopen_incident(incident_id: uuid.UUID, body: NoteIn, request: Request, user: User = Depends(require_room),
                    db: Session = Depends(get_db)):
    """Reopen a resolved incident, with a reason (required)."""
    return _act(service.reopen, db, user, incident_id, body.note, ip=client_ip(request))


class LegalOut(BaseModel):
    case: str
    escalation_id: uuid.UUID
    election_id: uuid.UUID
    created: bool


@router.post("/incidents/{incident_id}/legal", response_model=LegalOut)
def send_incident_to_legal(incident_id: uuid.UUID, body: LegalIn, request: Request, response: Response,
                           user: User = Depends(require_room), db: Session = Depends(get_db)):
    """"Send to legal desk": an escalation linked to the incident (201; an
    open case for it already: that one, 200)."""
    try:
        esc, created = service.send_to_legal(db, user, incident_id, urgency=body.urgency, reason=body.reason,
                                             ip=client_ip(request))
    except service.IncidentError as exc:
        raise _fail(exc) from None
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return LegalOut(case=esc.case_ref, escalation_id=esc.id, election_id=esc.election_id, created=created)


class ViewOut(BaseModel):
    url: str
    expires_at: datetime


@router.get("/incident-photos/{photo_id}/view", response_model=ViewOut)
def view_incident_photo(photo_id: uuid.UUID, request: Request, user: User = Depends(require_room),
                        db: Session = Depends(get_db), store: StorageAdapter = Depends(storage)):
    """A short-lived link to the original photo. Audited."""
    try:
        link = service.view_photo(db, user, photo_id, store, ip=client_ip(request))
    except (service.IncidentError, StorageError) as exc:
        raise _fail(exc) from None
    return ViewOut(url=link.url, expires_at=link.expires_at)


