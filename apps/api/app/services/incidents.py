"""Incidents and danger alerts (spec 7 and 8.3).

Agents (polling-unit, ward and local government) report an incident, or
press "I am in danger", for their own polling unit or area on their election
day: the day in progress for them (``agent_active_day``, the same per-agent
day as check-in, photos and results); a report made during a day that has
since closed is still taken for 24 hours after it closed, as long as the
agent held the area when they pressed (the same rule as photos,
``assignment_at_capture``). The phone's clock is not trusted: a time more
than 2 minutes ahead of the server is replaced by the server's time (a danger
alert is never refused for a wrong clock).

The situation room: worst first (open danger alerts on top), filters, scope
(coordinators their LGA or ward; admins all; the legal team reads only),
"I am handling this", notes, resolve and reopen with a note, and "Send to
legal desk" (an escalation linked to the incident). Every step is an
append-only event and an audit entry.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Select, and_, case, false, func, or_, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.auth import User, UserRole
from app.models.election import Election, ElectionDay
from app.models.geography import LGA, PollingUnit, Ward
from app.models.incidents import (
    CATEGORIES,
    DANGER_LABEL,
    KIND_DANGER,
    KIND_REPORT,
    MAX_DESCRIPTION,
    MAX_NOTE,
    MAX_PHOTOS,
    SEVERITIES,
    SEVERITY_RANK,
    STATUS_HANDLING,
    STATUS_OPEN,
    STATUS_RESOLVED,
    STATUSES,
    Incident,
    IncidentEvent,
    IncidentPhoto,
)
from app.services import audit, jobs
from app.services.agents import (
    CLOCK_AHEAD_ALLOWANCE,
    ENDED_ASSIGNMENT_GRACE,
    assignment_at_capture,
    day_assignments,
    find_pu,
)
from app.services.jpeg import NotJpeg, inspect_jpeg
from app.services.storage import StorageAdapter, UploadTarget, ViewLink

VERIFY = "incident_photo.verify"

KEY_REUSED = "This key was already used for something else. The app must make a new key for a new report."
NOT_FOUND = "Incident not found."
NO_DAY = ("There is no election day in progress for you now, so the report was not taken. "
          "Call the situation room.")
NOT_YOURS = "This is not your polling unit or area today, so the report was not taken. Call the situation room."
TAKEN_TEXT = "Someone in the situation room is handling it."
FILTERS = ("open", "critical", "mine", "resolved", "all")
FILTER_LABELS = {"open": "Open", "critical": "Critical", "mine": "Taken by me", "resolved": "Resolved",
                 "all": "All"}
LEVEL_NOUN = {"polling_unit": "polling unit", "ward": "ward", "lga": "local government"}


class IncidentError(Exception):
    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean(value: str | None) -> str:
    return " ".join((value or "").split())


def title_of(incident: Incident) -> str:
    return DANGER_LABEL if incident.kind == KIND_DANGER else CATEGORIES.get(incident.category or "", "Incident")


# --- The agent: reporting -----------------------------------------------------------------------


@dataclass(frozen=True)
class Report:
    """What the phone sends for a report or a danger alert."""

    idempotency_key: uuid.UUID
    kind: str  # report | danger
    client_at: datetime  # phone clock when Send (or the danger button) was pressed
    category: str | None = None
    severity: str | None = None
    description: str | None = None
    # The polling unit or area the phone shows (checked); None: the one the agent holds.
    place_code: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    gps_accuracy_m: float | None = None
    photos: int = 0


def _request_hash(req: Report) -> str:
    body = {"kind": req.kind, "category": req.category, "severity": req.severity,
            "description": req.description, "place": req.place_code, "at": req.client_at.isoformat(),
            "lat": req.latitude, "lon": req.longitude, "acc": req.gps_accuracy_m, "photos": req.photos}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def _checked(req: Report) -> tuple[str | None, str, str | None]:
    """(category, severity, description), or IncidentError in words."""
    if req.kind not in (KIND_REPORT, KIND_DANGER):
        raise IncidentError("Say whether this is an incident report or a danger alert.")
    if not 0 <= req.photos <= MAX_PHOTOS:
        raise IncidentError(f"A report can have at most {MAX_PHOTOS} photos.")
    if (req.latitude is None) != (req.longitude is None):
        raise IncidentError("Send both latitude and longitude, or neither.")
    description = _clean(req.description) or None
    if description is not None and len(description) > MAX_DESCRIPTION:
        raise IncidentError(f"Keep the description under {MAX_DESCRIPTION} characters.")
    if req.kind == KIND_DANGER:
        if req.category is not None or req.photos:
            raise IncidentError("A danger alert has no type or photos: it is sent as it is.")
        return None, "critical", description
    if req.category not in CATEGORIES:
        raise IncidentError("Choose what happened.")
    if req.severity not in SEVERITIES:
        raise IncidentError("Choose how serious it is: low, serious or critical.")
    if description is None:
        raise IncidentError("Describe briefly what happened.")
    return req.category, req.severity, description


@dataclass
class Place:
    day: ElectionDay
    level: str
    pu: PollingUnit | None
    ward: Ward | None
    lga: LGA
    assignment_id: uuid.UUID | None
    coalition_assignment_id: uuid.UUID | None
    ended: bool

    @property
    def code(self) -> str:
        if self.pu is not None:
            return self.pu.full_code
        from app.services.coalition import area_code

        return area_code(self.lga, self.ward)


def _days(db: Session, agent: User, at: datetime, now: datetime) -> list[ElectionDay]:
    """The agent's day in progress, then days whose window held ``at`` and
    that closed less than ENDED_ASSIGNMENT_GRACE ago (newest first)."""
    from app.services.election_days import agent_active_day

    days: list[ElectionDay] = []
    live = agent_active_day(db, agent.id, now)
    if live is not None:
        days.append(live)
    for day in db.scalars(
        select(ElectionDay).where(ElectionDay.starts_at <= at, ElectionDay.ends_at > at,
                                  ElectionDay.ends_at <= now, ElectionDay.ends_at >= now - ENDED_ASSIGNMENT_GRACE)
        .order_by(ElectionDay.starts_at.desc())
    ):
        if day not in days:
            days.append(day)
    return days


def _pu_place(db: Session, agent: User, day: ElectionDay, code: str | None, at: datetime,
              now: datetime) -> Place | None:
    from app.services.election_days import day_elections

    if code:
        pu = find_pu(db, code)
    else:
        held = day_assignments(db, agent.id, day.id)
        pu = held[0].polling_unit if held else None
    if pu is None:
        return None
    for election in [e for e in day_elections(day) if e.archived_at is None]:
        match = assignment_at_capture(db, agent.id, pu.id, at, election=election, now=now)
        if match is not None:
            return Place(day, "polling_unit", pu, pu.ward, pu.ward.lga, match.assignment.id, None, match.ended)
    return None


def _area_place(db: Session, agent: User, day: ElectionDay, code: str | None, at: datetime,
                now: datetime) -> Place | None:
    from app.services import coalition

    if not any(e.archived_at is None for e in day.elections):
        return None
    if code:
        area = coalition.find_area(db, code)
    else:
        held = coalition.active_assignment(db, agent.id, day.id)
        area = coalition.area_of(db, held) if held is not None else None
    if area is None:
        return None
    match = coalition.assignment_at_capture(db, agent.id, area, day.id, at, now=now)
    if match is None:
        return None
    return Place(day, area.level, None, area.ward, area.lga, None, match.assignment.id, match.ended)


def _place(db: Session, agent: User, req: Report, at: datetime, now: datetime) -> Place:
    days = _days(db, agent, at, now)
    if not days:
        raise IncidentError(NO_DAY, 409)
    coalition_agent = agent.agent_type in ("ward", "lga")
    code = _clean(req.place_code) or None
    for day in days:
        place = (_area_place if coalition_agent else _pu_place)(db, agent, day, code, at, now)
        if place is not None:
            return place
    raise IncidentError(NOT_YOURS, 403)


def _distance(db: Session, pu: PollingUnit | None, lat: float | None, lon: float | None) -> float | None:
    if pu is None or lat is None or lon is None:
        return None
    from app.services.checkins import _distance_m

    return _distance_m(db, pu, lat, lon)


def report(db: Session, agent: User, req: Report, *, ip: str | None,
           now: datetime | None = None) -> tuple[Incident, bool]:
    """Store a report or a danger alert. Returns (incident, created). A repeat
    with the same key returns the first (bad network). Commits."""
    request_hash = _request_hash(req)
    replay = db.scalar(select(Incident).where(Incident.idempotency_key == req.idempotency_key))
    if replay is not None:
        if replay.reported_by_id != agent.id or replay.request_sha256 != request_hash:
            raise IncidentError(KEY_REUSED, 409)
        return replay, False
    category, severity, description = _checked(req)
    now = now or _now()
    clock_ahead = req.client_at > now + CLOCK_AHEAD_ALLOWANCE
    at = now if clock_ahead else req.client_at
    place = _place(db, agent, req, at, now)

    has_position = req.latitude is not None
    row = Incident(
        id=uuid.uuid4(), idempotency_key=req.idempotency_key, request_sha256=request_hash,
        election_day_id=place.day.id, is_test=place.day.is_test, kind=req.kind, category=category,
        severity=severity, description=description, level=place.level,
        polling_unit_id=place.pu.id if place.pu else None, ward_id=place.ward.id if place.ward else None,
        lga_id=place.lga.id, reported_by_id=agent.id, assignment_id=place.assignment_id,
        coalition_assignment_id=place.coalition_assignment_id, on_ended_assignment=place.ended,
        clock_ahead=clock_ahead, client_at=req.client_at, received_at=now,
        latitude=req.latitude, longitude=req.longitude,
        gps_accuracy_m=req.gps_accuracy_m if has_position else None,
        distance_m=_distance(db, place.pu, req.latitude, req.longitude), photos_expected=req.photos,
        status=STATUS_OPEN, updated_at=now,
    )
    db.add(row)
    try:
        db.flush()
        db.add(IncidentEvent(id=uuid.uuid4(), incident_id=row.id, kind="reported", to_status=STATUS_OPEN,
                             actor_id=agent.id, created_at=now))
        audit.record(
            db, "incident.danger_alert" if req.kind == KIND_DANGER else "incident.reported", actor_id=agent.id,
            entity_type="incident", entity_id=row.id, ip=ip,
            details={"ref": row.ref if row.ref_number else None, "kind": req.kind, "category": category,
                     "severity": severity, "level": place.level, "place_code": place.code,
                     "election_day_id": str(place.day.id), "is_test": place.day.is_test,
                     "client_at": req.client_at.isoformat(), "clock_ahead": clock_ahead,
                     "position": has_position, "photos": req.photos},
        )
        if place.ended:
            audit.record(db, "incident.accepted_on_ended_assignment", actor_id=agent.id, entity_type="incident",
                         entity_id=row.id, ip=ip,
                         details={"place_code": place.code, "client_at": req.client_at.isoformat()})
        db.commit()
    except IntegrityError:
        # Sent twice at once: the first one stands.
        db.rollback()
        first = db.scalar(select(Incident).where(Incident.idempotency_key == req.idempotency_key))
        if first is not None and first.reported_by_id == agent.id and first.request_sha256 == request_hash:
            return first, False
        raise
    db.refresh(row)
    return row, True


def agent_incidents(db: Session, agent: User, *, now: datetime | None = None) -> list[Incident]:
    """The agent's own reports of the last 3 days, newest first."""
    since = (now or _now()) - timedelta(days=3)
    return list(db.scalars(
        select(Incident).where(Incident.reported_by_id == agent.id, Incident.received_at >= since)
        .options(selectinload(Incident.photos)).order_by(Incident.received_at.desc()).limit(30)
    ))


def agent_view_status(incident: Incident) -> str:
    """What the agent's phone says about it (staff names are not shown)."""
    from app.services.elections import lagos_text

    if incident.status == STATUS_RESOLVED and incident.resolved_at is not None:
        return f"Dealt with by the situation room at {lagos_text(incident.resolved_at)}."
    if incident.status == STATUS_HANDLING and incident.handled_at is not None:
        return f"{TAKEN_TEXT} Taken at {lagos_text(incident.handled_at)}."
    return "Received. Waiting for someone in the situation room to take it."


# --- The agent: photos ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PhotoRegistration:
    client_id: uuid.UUID
    sha256: str
    size: int
    content_type: str
    captured_at: datetime
    latitude: float | None = None
    longitude: float | None = None
    gps_accuracy_m: float | None = None
    shrunk: bool = False
    original_size: int | None = None
    original_sha256: str | None = None


@dataclass
class RegisteredPhoto:
    photo: IncidentPhoto
    created: bool
    upload: UploadTarget | None


def _same_photo(p: IncidentPhoto, agent: User, incident_id: uuid.UUID, req: PhotoRegistration) -> bool:
    return (p.uploaded_by_id == agent.id and p.incident_id == incident_id and p.sha256 == req.sha256
            and p.size_bytes == req.size and p.content_type == req.content_type and p.shrunk == req.shrunk
            and p.original_size_bytes == req.original_size and p.original_sha256 == req.original_sha256)


def _upload_for(p: IncidentPhoto, storage: StorageAdapter) -> UploadTarget | None:
    if p.status != "awaiting_upload":
        return None
    return storage.presign_put(p.storage_key, sha256=p.sha256, size=p.size_bytes, content_type=p.content_type)


def _own(db: Session, agent: User, incident_id: uuid.UUID) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None or incident.reported_by_id != agent.id:
        raise IncidentError(NOT_FOUND, 404)
    return incident


def _photo_rules_election(db: Session, incident: Incident) -> Election | None:
    from app.services.election_days import day_elections

    day = db.get(ElectionDay, incident.election_day_id)
    elections = day_elections(day) if day is not None else []
    return next((e for e in elections if e.archived_at is None), elections[0] if elections else None)


def register_photo(db: Session, agent: User, incident_id: uuid.UUID, req: PhotoRegistration,
                   storage: StorageAdapter, *, ip: str | None, now: datetime | None = None) -> RegisteredPhoto:
    """Register one of the report's photos; the phone then uploads it
    straight to storage. A repeat with the same client id returns the same
    photo and a fresh link if it has not arrived yet. Commits."""
    from app.services.photos import PhotoError, check_photo_file

    incident = _own(db, agent, incident_id)
    existing = db.scalar(select(IncidentPhoto).where(IncidentPhoto.client_id == req.client_id))
    if existing is not None:
        if not _same_photo(existing, agent, incident.id, req):
            raise IncidentError("This photo was already registered with different details.", 409)
        return RegisteredPhoto(existing, False, _upload_for(existing, storage))
    if len(req.sha256) != 64 or any(c not in "0123456789abcdef" for c in req.sha256) or req.size <= 0:
        raise IncidentError("The photo's SHA-256 or size is not valid.")
    election = _photo_rules_election(db, incident)
    if election is not None:
        try:
            check_photo_file(election, req)  # type: ignore[arg-type] - the same fields
        except PhotoError as exc:
            raise IncidentError(exc.message, exc.status_code) from None
    if req.captured_at > (now or _now()) + CLOCK_AHEAD_ALLOWANCE:
        raise IncidentError("The phone's time is ahead of the server's clock. Set the phone's date and time to "
                            "automatic, then take the photo again.")
    taken = db.scalar(select(func.count()).select_from(IncidentPhoto).where(IncidentPhoto.incident_id == incident.id))
    if taken >= max(incident.photos_expected, 0) or taken >= MAX_PHOTOS:
        raise IncidentError(f"This report already has its {taken} photo{'s' if taken != 1 else ''}.", 409)
    photo_id = uuid.uuid4()
    photo = IncidentPhoto(
        id=photo_id, client_id=req.client_id, incident_id=incident.id, uploaded_by_id=agent.id,
        storage_key=f"incident/{incident.election_day_id}/{incident.ref}/{photo_id}.jpg", sha256=req.sha256,
        size_bytes=req.size, content_type=req.content_type, captured_at=req.captured_at, latitude=req.latitude,
        longitude=req.longitude, gps_accuracy_m=req.gps_accuracy_m, shrunk=req.shrunk,
        original_size_bytes=req.original_size, original_sha256=req.original_sha256,
    )
    db.add(photo)
    audit.record(db, "incident_photo.registered", actor_id=agent.id, entity_type="incident_photo",
                 entity_id=photo_id, ip=ip,
                 details={"incident": incident.ref, "sha256": req.sha256, "size": req.size,
                          "captured_at": req.captured_at.isoformat(), "shrunk": req.shrunk,
                          "original_size": req.original_size, "original_sha256": req.original_sha256})
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(IncidentPhoto).where(IncidentPhoto.client_id == req.client_id))
        if existing is None or not _same_photo(existing, agent, incident.id, req):
            raise IncidentError("This photo was already registered with different details.", 409) from None
        return RegisteredPhoto(existing, False, _upload_for(existing, storage))
    return RegisteredPhoto(photo, True, _upload_for(photo, storage))


def confirm_uploaded(db: Session, agent: User, photo_id: uuid.UUID, storage: StorageAdapter, *,
                     ip: str | None) -> IncidentPhoto:
    """The phone says the upload finished: check the file is there with the
    registered size, record it, and queue the check of its bytes. Commits."""
    photo = db.scalar(select(IncidentPhoto).where(IncidentPhoto.id == photo_id).with_for_update())
    if photo is None or photo.uploaded_by_id != agent.id:
        raise IncidentError("Photo not found.", 404)
    if photo.status != "awaiting_upload":
        db.rollback()
        return photo
    stored = storage.head(photo.storage_key)
    if stored is None:
        db.rollback()
        raise IncidentError("The photo has not arrived yet. Send it again.", 409)
    if stored.size != photo.size_bytes:
        db.rollback()
        raise IncidentError("The stored photo is not the size registered. Send it again.", 409)
    now = _now()
    photo.status = "stored"
    photo.stored_at = now
    db.add(IncidentEvent(id=uuid.uuid4(), incident_id=photo.incident_id, kind="photo_received",
                         actor_id=agent.id, created_at=now))
    audit.record(db, "incident_photo.stored", actor_id=agent.id, entity_type="incident_photo", entity_id=photo.id,
                 ip=ip, details={"size": stored.size})
    jobs.enqueue(db, VERIFY, {"incident_photo_id": str(photo.id)}, dedupe_key=f"{VERIFY}:{photo.id}")
    db.commit()
    return photo


# --- Background: check each photo's bytes ----------------------------------------------------------

_HELD = ("stored", "hash_mismatch", "not_jpeg")


def _photo_id(payload: dict[str, Any]) -> uuid.UUID:
    try:
        return uuid.UUID(str(payload["incident_photo_id"]))
    except (KeyError, ValueError):
        raise jobs.PermanentJobError("The job has no valid incident_photo_id.") from None


def mark_missing(db: Session, photo: IncidentPhoto, *, found_by: str) -> bool:
    if photo.status not in _HELD:
        return False
    previous = photo.status
    photo.status = "missing"
    audit.record(db, "incident_photo.missing", actor_id=None, entity_type="incident_photo", entity_id=photo.id,
                 details={"storage_key": photo.storage_key, "previous_status": previous, "found_by": found_by})
    return True


def verify_photo(db: Session, payload: dict[str, Any], ctx: Any) -> None:
    """Re-hash the stored file and check it is a real JPEG (as photo.verify)."""
    photo = db.scalar(select(IncidentPhoto).where(IncidentPhoto.id == _photo_id(payload)).with_for_update())
    if photo is None:
        raise jobs.PermanentJobError("Photo not found.")
    if photo.status == "awaiting_upload":
        raise jobs.PermanentJobError("The photo has not been uploaded.")
    if photo.sha256_verified is not None or photo.status != "stored":
        return
    if ctx.storage.head(photo.storage_key) is None:
        mark_missing(db, photo, found_by="verify")
        return
    data = ctx.storage.read(photo.storage_key)
    actual = hashlib.sha256(data).hexdigest()
    if actual != photo.sha256 or len(data) != photo.size_bytes:
        photo.sha256_verified = False
        photo.status = "hash_mismatch"
        audit.record(db, "incident_photo.hash_mismatch", actor_id=None, entity_type="incident_photo",
                     entity_id=photo.id, details={"expected_sha256": photo.sha256, "stored_sha256": actual})
        return
    photo.sha256_verified = True
    try:
        info = inspect_jpeg(data)
    except NotJpeg as exc:
        photo.status = "not_jpeg"
        audit.record(db, "incident_photo.not_jpeg", actor_id=None, entity_type="incident_photo",
                     entity_id=photo.id, details={"reason": str(exc)})
        return
    audit.record(db, "incident_photo.verified", actor_id=None, entity_type="incident_photo", entity_id=photo.id,
                 details={"sha256": actual, "width": info.width, "height": info.height})


def sweep_photos(db: Session, storage: StorageAdapter, *, after: uuid.UUID | None = None,
                 limit: int | None = None) -> uuid.UUID | None:
    """Part of the photo sweep: every incident photo that should have a file
    still has one; a missing file is recorded, a returned one checked again."""
    query = (select(IncidentPhoto.id, IncidentPhoto.storage_key, IncidentPhoto.status)
             .where(IncidentPhoto.status.in_([*_HELD, "missing"])).order_by(IncidentPhoto.id))
    if after is not None:
        query = query.where(IncidentPhoto.id > after)
    if limit is not None:
        query = query.limit(limit)
    rows = db.execute(query).all()
    for n, (photo_id, key, status) in enumerate(rows, 1):
        if n % 50 == 0:
            jobs.renew_lease()
        there = storage.head(key) is not None
        if status == "missing" and there:
            photo = db.scalar(select(IncidentPhoto).where(IncidentPhoto.id == photo_id).with_for_update())
            photo.status, photo.sha256_verified = "stored", None
            audit.record(db, "incident_photo.restored", actor_id=None, entity_type="incident_photo",
                         entity_id=photo_id, details={"storage_key": key})
            jobs.enqueue(db, VERIFY, {"incident_photo_id": str(photo_id)},
                         dedupe_key=f"{VERIFY}:{photo_id}:restored:{_now().isoformat()}")
        elif status != "missing" and not there:
            photo = db.scalar(select(IncidentPhoto).where(IncidentPhoto.id == photo_id).with_for_update())
            if photo is not None:
                mark_missing(db, photo, found_by="sweep")
    # The last photo looked at, if there may be more (a full batch).
    return rows[-1][0] if limit is not None and len(rows) == limit else None


HANDLERS = {VERIFY: verify_photo}


# --- The situation room: who sees what ---------------------------------------------------------------


def scope_clause(user: User):
    """Incidents the user may see (filter on Incident)."""
    if user.sees_whole_state:
        return true()
    if user.role == UserRole.COORDINATOR:
        if user.scope_ward_id is not None:
            return Incident.ward_id == user.scope_ward_id
        if user.scope_lga_id is not None:
            return Incident.lga_id == user.scope_lga_id
    return false()


def may_view(user: User, incident: Incident) -> bool:
    """Coordinators: their LGA (or ward; a ward coordinator never sees an LGA
    agent's report, which covers more than their ward); admins and the legal
    team: all."""
    if user.sees_whole_state:
        return True
    if user.role == UserRole.COORDINATOR:
        if user.scope_ward_id is not None:
            return incident.ward_id == user.scope_ward_id
        if user.scope_lga_id is not None:
            return incident.lga_id == user.scope_lga_id
    return False


def may_act(user: User, incident: Incident) -> bool:
    """Handling is for coordinators in scope, admins and super admins; the
    legal team reads only."""
    return user.is_staff and may_view(user, incident)


def _load(db: Session, user: User, incident_id: uuid.UUID, *, lock: bool = False) -> Incident:
    q = select(Incident).where(Incident.id == incident_id)
    incident = db.scalar(q.with_for_update() if lock else q)
    if incident is None or not may_view(user, incident):
        raise IncidentError(NOT_FOUND, 404)
    return incident


def _require_act(user: User, incident: Incident) -> None:
    if not may_act(user, incident):
        raise IncidentError("The legal team can read incidents but not handle them.", 403)


def _note(value: str | None, what: str, *, required: bool) -> str | None:
    text = _clean(value) or None
    if required and text is None:
        raise IncidentError(f"Give {what}.")
    if text is not None and len(text) > MAX_NOTE:
        raise IncidentError(f"Keep the note under {MAX_NOTE} characters.")
    return text


def _event(db: Session, incident: Incident, user: User, kind: str, before: str | None, note: str | None,
           now: datetime, **extra: Any) -> None:
    db.add(IncidentEvent(id=uuid.uuid4(), incident_id=incident.id, kind=kind, from_status=before,
                         to_status=incident.status, note=note, actor_id=user.id, created_at=now, **extra))


def _audit(db: Session, action: str, user: User, incident: Incident, ip: str | None, **details: Any) -> None:
    audit.record(db, action, actor_id=user.id, entity_type="incident", entity_id=incident.id, ip=ip,
                 details={"ref": incident.ref, "status": incident.status, **details})


# --- The situation room: actions ------------------------------------------------------------------


def take(db: Session, user: User, incident_id: uuid.UUID, *, ip: str | None) -> Incident:
    """"I am handling this": the named person now handles it (taking it over
    from someone else is allowed and recorded). Commits."""
    incident = _load(db, user, incident_id, lock=True)
    _require_act(user, incident)
    if incident.status == STATUS_RESOLVED:
        raise IncidentError("This incident is resolved. Reopen it first if it needs more work.", 409)
    if incident.status == STATUS_HANDLING and incident.handled_by_id == user.id:
        db.rollback()
        return incident
    now = _now()
    before, previous = incident.status, incident.handled_by
    incident.status, incident.handled_by_id, incident.handled_at, incident.updated_at = (
        STATUS_HANDLING, user.id, now, now)
    note = f"Taken over from {previous.full_name}" if previous is not None and previous.id != user.id else None
    _event(db, incident, user, "taken", before, note, now)
    _audit(db, "incident.taken", user, incident, ip, status_before=before,
           taken_from=str(previous.id) if note else None)
    db.commit()
    return incident


def add_note(db: Session, user: User, incident_id: uuid.UUID, text: str | None, *, ip: str | None) -> Incident:
    incident = _load(db, user, incident_id, lock=True)
    _require_act(user, incident)
    note = _note(text, "a note", required=True)
    now = _now()
    incident.updated_at = now
    _event(db, incident, user, "note", incident.status, note, now)
    _audit(db, "incident.note", user, incident, ip, note=note)
    db.commit()
    return incident


def resolve(db: Session, user: User, incident_id: uuid.UUID, text: str | None, *, ip: str | None) -> Incident:
    """Mark it resolved, with a note saying what was done. Commits."""
    incident = _load(db, user, incident_id, lock=True)
    _require_act(user, incident)
    if incident.status == STATUS_RESOLVED:
        db.rollback()
        return incident
    note = _note(text, "a note saying what was done", required=True)
    now = _now()
    before = incident.status
    incident.status, incident.resolved_at, incident.updated_at = STATUS_RESOLVED, now, now
    if incident.handled_by_id is None:
        incident.handled_by_id, incident.handled_at = user.id, now
    _event(db, incident, user, "resolved", before, note, now)
    _audit(db, "incident.resolved", user, incident, ip, status_before=before, note=note)
    db.commit()
    return incident


def reopen(db: Session, user: User, incident_id: uuid.UUID, text: str | None, *, ip: str | None) -> Incident:
    """Reopen a resolved incident; the person reopening it handles it. Commits."""
    incident = _load(db, user, incident_id, lock=True)
    _require_act(user, incident)
    if incident.status != STATUS_RESOLVED:
        raise IncidentError("Only a resolved incident can be reopened.", 409)
    note = _note(text, "a reason for reopening it", required=True)
    now = _now()
    incident.status, incident.resolved_at = STATUS_HANDLING, None
    incident.handled_by_id, incident.handled_at, incident.updated_at = user.id, now, now
    _event(db, incident, user, "reopened", STATUS_RESOLVED, note, now)
    _audit(db, "incident.reopened", user, incident, ip, note=note)
    db.commit()
    return incident


def _legal_election(db: Session, incident: Incident) -> Election | None:
    """The day's election the case goes under: the current one if it covers
    the polling unit, else the first of the day's that does."""
    from app.services.election_days import covering, day_elections
    from app.services.elections import current_election

    day = db.get(ElectionDay, incident.election_day_id)
    live = [e for e in day_elections(day) if e.archived_at is None]
    covered = covering(db, live, incident.polling_unit_id)
    current = current_election(db)
    return next((e for e in covered if current is not None and e.id == current.id), covered[0] if covered else None)


def send_to_legal(db: Session, user: User, incident_id: uuid.UUID, *, urgency: str, reason: str | None,
                  ip: str | None):
    """"Send to legal desk": an escalation (ESC-…) linked to the incident,
    under the day's election that covers its polling unit. A second press
    while that case is open returns it. Returns (escalation, created). Commits."""
    from app.models.inec import Escalation
    from app.services import escalations
    from app.services.irev import IrevError

    incident = _load(db, user, incident_id, lock=True)
    _require_act(user, incident)
    if incident.polling_unit_id is None:
        raise IncidentError("The legal desk works by polling unit, so a ward or local government report cannot "
                            "go there. Add a note instead, or call the legal team.", 409)
    open_case = db.scalar(select(Escalation).where(Escalation.incident_id == incident.id,
                                                   Escalation.status.in_(escalations.OPEN)))
    if open_case is not None:
        db.rollback()
        return open_case, False
    text = _note(reason, "a reason for the legal team", required=True)
    election = _legal_election(db, incident)
    if election is None:
        raise IncidentError("No election of this day covers the polling unit, so there is no case to open.", 409)
    try:
        made = escalations.escalate(
            db, user, election, incident.polling_unit, urgency=urgency,
            reason=f"{incident.ref} ({title_of(incident)}): {text}", ip=ip, incident_id=incident.id, commit=False,
        )
    except IrevError as exc:
        db.rollback()
        raise IncidentError(exc.message, exc.status_code) from None
    esc = made.escalation
    now = _now()
    incident.updated_at = now
    _event(db, incident, user, "sent_to_legal", incident.status, text, now, escalation_id=esc.id,
           escalation_ref=esc.case_ref)
    _audit(db, "incident.sent_to_legal", user, incident, ip, case=esc.case_ref, urgency=urgency,
           election_id=str(election.id))
    db.commit()
    return esc, True


def view_photo(db: Session, user: User, photo_id: uuid.UUID, storage: StorageAdapter, *,
               ip: str | None, allowed=None) -> ViewLink:
    """A short-lived link to the original photo, for staff (and the legal
    team) who may see the incident. Audited. ``allowed``: another scope rule
    (the executive dashboard's) in place of ``may_view``."""
    photo = db.get(IncidentPhoto, photo_id)
    if photo is None:
        raise IncidentError("Photo not found.", 404)
    incident = db.get(Incident, photo.incident_id)
    if incident is None or not (allowed(incident) if allowed else may_view(user, incident)):
        raise IncidentError("Photo not found.", 404)
    if photo.status == "awaiting_upload":
        raise IncidentError("This photo has not arrived yet.", 409)
    if photo.status == "missing" or storage.head(photo.storage_key) is None:
        locked = db.scalar(select(IncidentPhoto).where(IncidentPhoto.id == photo.id).with_for_update())
        mark_missing(db, locked, found_by="view")
        db.commit()
        raise IncidentError("Photo file missing from storage.", 410)
    link = storage.presign_get(photo.storage_key)
    audit.record(db, "incident_photo.viewed", actor_id=user.id, entity_type="incident_photo", entity_id=photo.id,
                 ip=ip, details={"incident": incident.ref})
    db.commit()
    return link


# --- The situation room: lists ------------------------------------------------------------------------


def worst_first(query: Select) -> Select:
    """Open danger alerts on top, then open before being handled before
    resolved, more serious first, newest first."""
    return query.order_by(
        case((and_(Incident.kind == KIND_DANGER, Incident.status != STATUS_RESOLVED), 0), else_=1),
        case((Incident.status == STATUS_OPEN, 0), (Incident.status == STATUS_HANDLING, 1), else_=2),
        case(*[(Incident.severity == k, -v) for k, v in SEVERITY_RANK.items()], else_=0),
        Incident.received_at.desc(), Incident.id,
    )


def _filter(show: str, user: User):
    return {
        "open": Incident.status != STATUS_RESOLVED,
        "critical": and_(Incident.status != STATUS_RESOLVED, Incident.severity == "critical"),
        "mine": and_(Incident.status == STATUS_HANDLING, Incident.handled_by_id == user.id),
        "resolved": Incident.status == STATUS_RESOLVED,
        "all": true(),
    }[show]


def _with_place():
    return (joinedload(Incident.polling_unit), joinedload(Incident.ward), joinedload(Incident.lga),
            joinedload(Incident.reported_by), joinedload(Incident.handled_by), selectinload(Incident.photos))


@dataclass
class Listing:
    day: ElectionDay
    show: str
    counts: dict[str, int]
    total: int
    items: list[Incident]


def listing(db: Session, user: User, day: ElectionDay, *, show: str = "open", page: int = 1,
            page_size: int = 100) -> Listing:
    if show not in FILTERS:
        raise IncidentError("Unknown filter. Use open, critical, mine, resolved or all.")
    base = (Incident.election_day_id == day.id, scope_clause(user))
    counts_row = db.execute(select(
        func.count().filter(Incident.status != STATUS_RESOLVED),
        func.count().filter(and_(Incident.status != STATUS_RESOLVED, Incident.severity == "critical")),
        func.count().filter(and_(Incident.status == STATUS_HANDLING, Incident.handled_by_id == user.id)),
        func.count().filter(Incident.status == STATUS_RESOLVED),
        func.count(),
    ).select_from(Incident).where(*base)).one()
    counts = dict(zip(FILTERS, (int(x or 0) for x in counts_row)))
    query = worst_first(select(Incident).where(*base, _filter(show, user)).options(*_with_place()))
    items = list(db.scalars(query.offset((page - 1) * page_size).limit(page_size)).unique())
    return Listing(day, show, counts, counts[show], items)


def open_alerts(db: Session, user: User, *, limit: int = 10) -> tuple[int, list[Incident]]:
    """Danger alerts nobody has taken yet, in the user's scope, any day,
    newest first: they stay until a named person handles them."""
    where = (Incident.kind == KIND_DANGER, Incident.status == STATUS_OPEN, scope_clause(user))
    total = db.scalar(select(func.count()).select_from(Incident).where(*where)) or 0
    rows = list(db.scalars(select(Incident).where(*where).options(*_with_place())
                           .order_by(Incident.received_at.desc()).limit(limit)).unique())
    return total, rows


def detail(db: Session, user: User, incident_id: uuid.UUID, *, ip: str | None) -> Incident:
    """One incident with its history and photos. Opening it is audited (the
    page shows the agent's phone number)."""
    incident = db.scalar(
        select(Incident).where(Incident.id == incident_id)
        .options(*_with_place(), selectinload(Incident.events).joinedload(IncidentEvent.actor),
                 joinedload(Incident.election_day))
    )
    if incident is None or not may_view(user, incident):
        raise IncidentError(NOT_FOUND, 404)
    audit.record(db, "incident.viewed", actor_id=user.id, entity_type="incident", entity_id=incident.id, ip=ip,
                 details={"ref": incident.ref})
    db.commit()
    return incident


def for_polling_unit(db: Session, pu_id: uuid.UUID, day_id: uuid.UUID | None) -> list[Incident]:
    """A polling unit's incidents on a day (PU detail, the evidence pack), worst first."""
    if day_id is None:
        return []
    return list(db.scalars(worst_first(
        select(Incident).where(Incident.polling_unit_id == pu_id, Incident.election_day_id == day_id)
        .options(*_with_place(), selectinload(Incident.events).joinedload(IncidentEvent.actor))
    )).unique())


def counts_for(db: Session, user: User, day_id: uuid.UUID | None, *, state_id: uuid.UUID | None = None
               ) -> dict[str, int]:
    """Open incidents and open critical ones on a day, in scope (Overview)."""
    if day_id is None:
        return {"open": 0, "critical": 0, "danger": 0}
    query = select(
        func.count().filter(Incident.status != STATUS_RESOLVED),
        func.count().filter(and_(Incident.status != STATUS_RESOLVED, Incident.severity == "critical")),
        func.count().filter(and_(Incident.status == STATUS_OPEN, Incident.kind == KIND_DANGER)),
    ).select_from(Incident).where(Incident.election_day_id == day_id, scope_clause(user))
    if state_id is not None:
        query = query.join(LGA, LGA.id == Incident.lga_id).where(LGA.state_id == state_id)
    open_, critical, danger = db.execute(query).one()
    return {"open": int(open_ or 0), "critical": int(critical or 0), "danger": int(danger or 0)}


# --- Words for people -----------------------------------------------------------------------------------


def place_text(incident: Incident) -> str:
    from app.services.situation import place_name

    if incident.polling_unit is not None:
        return f"{incident.polling_unit.full_code} · {incident.polling_unit.name} · {place_name(incident.lga.name)}"
    if incident.ward is not None:
        return f"{place_name(incident.ward.name)} ward · {place_name(incident.lga.name)}"
    return f"{place_name(incident.lga.name)} local government"


def position_text(incident: Incident) -> str:
    if incident.latitude is None:
        return "no position: the phone did not share its location"
    if incident.distance_m is None:
        return "position found"
    m = incident.distance_m
    far = f"{max(10, round(m / 10) * 10):,} m" if m < 1000 else f"{m / 1000:.1f} km"
    return f"position found, about {far} from the polling unit"


def event_text(e: IncidentEvent, incident: Incident) -> str:
    who = e.actor.full_name if e.actor is not None else "Someone"
    note = f": “{e.note}”" if e.note else ""
    return {
        "reported": f"{'Danger alert sent' if incident.kind == KIND_DANGER else 'Reported'} by {who}",
        "photo_received": "Photo received from the agent",
        "taken": (f"Taken over by {who} ({e.note.lower()})" if e.note else f"Taken by {who}: “I am handling this”"),
        "note": f"Note by {who}{note}",
        "resolved": f"Resolved by {who}{note}",
        "reopened": f"Reopened by {who}{note}",
        "sent_to_legal": f"Sent to the legal desk by {who} as {e.escalation_ref}{note}",
    }.get(e.kind, e.kind)
