"""Ward and local government collation results (EC8B / EC8C totals).

The same pipeline as the polling-unit EC8A, on its own tables (models/
collation.py): the coalition agent photographs the sheet with the phone's
camera (original bytes, never changed), the phone registers the photo,
uploads it straight to storage and confirms it; a background job re-hashes
it and checks it is a JPEG, then "reads" it (no EC8B/EC8C layout yet, so the
reading says "not read"). The agent types the totals: the election's tracked
parties, "All other parties" and total valid votes. Version 1 is the
submission; a correction adds the next version (reason required). Versions
are append-only (trigger). Every figure is agent-reported, never official.

Checks run on every version and again when the photo is verified or read: the
party figures must add up to total valid votes, the photo must be valid, and
how it arrived (late, on an ended assignment) is noted. A failed check never
changes a figure; it makes the result Flagged for a person. OCR never writes
the agent's figures, never approves, never publishes.

Who may send for a ward or LGA is decided only by
coalition.assignment_at_capture. Each submission carries an idempotency key;
a retry gets the first answer.

Staff (``collation_page``) see, per ward or LGA of the election in their
scope: the status, the agent's figures, the photo, the agent, the time sent,
and beside each figure the sum of the agent results of the polling units
beneath it (each polling unit once, its current version, rejected ones never),
marked where they differ. A difference never changes a figure.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, case, false, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.auth import AgentType, User, UserRole
from app.models.collation import (
    FORM_OF,
    CoalitionAssignment,
    CollationPhoto,
    CollationReading,
    CollationResult,
    CollationResultVersion,
)
from app.models.election import Election, ElectionParty
from app.models.geography import LGA, PollingUnit, State, Ward
from app.models.results import Result, ResultStatus, ResultVersion
from app.services import audit, coalition, jobs
from app.services.agents import CapturedInFuture
from app.services.checks import (
    PHOTO_HASH_MISMATCH,
    PHOTO_MISSING,
    PHOTO_NONE,
    PHOTO_NOT_JPEG,
    PHOTO_NOT_UPLOADED,
    PHOTO_NOT_VERIFIED,
    PHOTO_OK,
    Finding,
    Kind,
    needs_human,
    party_key,
    party_sum_check,
    photo_check,
)
from app.services.ec8a import OTHERS_CODE
from app.services.elections import lagos_text, settings_of, submissions_close_at
from app.services.jpeg import NotJpeg, inspect_jpeg
from app.services.results import (
    MAX_FIGURE,
    MAX_REASON,
    ON_ENDED_ASSIGNMENT,
    SENT_AFTER_DEADLINE,
    result_parties,
)
from app.services.storage import StorageAdapter, UploadTarget, ViewLink

VERIFY = "collation.verify"
OCR = "collation.ocr"
RECHECK = "collation.recheck"
VALID = "valid"
# The one numbered line the coalition agent types besides the party totals.
FIELDS = ({"number": 1, "key": VALID, "label": "Total valid votes"},)
ARRIVAL_CODES = frozenset({SENT_AFTER_DEADLINE, ON_ENDED_ASSIGNMENT})
OCR_DIFFERS = "OCR_DIFFERS"
STATUS_LABELS = {None: "Not reported", "awaiting_check": "Awaiting check", "flagged": "Flagged",
                 "checked": "Checked", "rejected": "Rejected"}
AGENT_REPORTED_NOTICE = ("Agent-reported figures from the collation sheets. Not official INEC results. "
                         "The polling-unit sums are agent-reported too.")
# The polling-unit sums count approved results only, like every room total (spec 8.21).
_COUNTED = (ResultStatus.CHECKED,)
_HELD = ("stored", "hash_mismatch", "not_jpeg")


class CollationError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _level_of(agent: User) -> str:
    level = coalition.level_of_type(agent.agent_type)
    if level is None:
        raise CollationError("Only ward and local government coalition agents send collation sheets.", 403)
    return level


def _area(db: Session, agent: User, code: str | None) -> coalition.Area:
    level = _level_of(agent)
    area = coalition.find_area(db, code or "", level)
    if area is None:
        raise CollationError(f"That {coalition.LEVEL_NOUN[level]} code is not on our list.", 404)
    return area


def require_election(db: Session, election: Election, area: coalition.Area) -> None:
    """The election is on an election day, has the area's level and votes there."""
    if election.election_day_id is None:
        raise CollationError("Collation sheets are sent only for elections on an election day.", 422)
    problem = coalition.election_problem(db, election, area.level, area.id)
    if problem:
        raise CollationError(problem, 422)


def _allowed(db: Session, agent: User, area: coalition.Area, election: Election, captured_at: datetime,
             now: datetime | None = None) -> coalition.CoalitionMatch:
    try:
        match = coalition.assignment_at_capture(db, agent.id, area, election.election_day_id, captured_at, now=now)
    except CapturedInFuture:
        raise CollationError(
            "This sheet's time is ahead of the server's clock. Set the phone's date and time to automatic, "
            "then call the situation room.", 422) from None
    if match is None:
        raise CollationError(coalition.not_assigned_message(area.level), 403)
    return match


# --- Photos -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SheetPhoto:
    client_id: uuid.UUID
    area_code: str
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
class RegisteredSheet:
    photo: CollationPhoto
    created: bool
    upload: UploadTarget | None


def storage_key(level: str, election_id: uuid.UUID, code: str, photo_id: uuid.UUID) -> str:
    return f"{FORM_OF[level].lower()}/{election_id}/{code}/{photo_id}.jpg"


def _same_photo(p: CollationPhoto, agent: User, req: SheetPhoto, area: coalition.Area) -> bool:
    return (p.uploaded_by_id == agent.id and p.level == area.level and (p.ward_id or p.lga_id) == area.id
            and p.sha256 == req.sha256 and p.size_bytes == req.size and p.content_type == req.content_type
            and p.shrunk == req.shrunk and p.original_size_bytes == req.original_size
            and p.original_sha256 == req.original_sha256)


def _upload_for(p: CollationPhoto, storage: StorageAdapter) -> UploadTarget | None:
    if p.status != "awaiting_upload":
        return None
    return storage.presign_put(p.storage_key, sha256=p.sha256, size=p.size_bytes, content_type=p.content_type)


def register_photo(db: Session, agent: User, election: Election, req: SheetPhoto, storage: StorageAdapter, *,
                   ip: str | None) -> RegisteredSheet:
    area = _area(db, agent, req.area_code)
    existing = db.scalar(select(CollationPhoto).where(CollationPhoto.client_id == req.client_id))
    if existing is not None:
        if not _same_photo(existing, agent, req, area):
            raise CollationError("This photo was already registered with different details.", 409)
        return RegisteredSheet(existing, False, _upload_for(existing, storage))
    # Imported here: photos -> photo_jobs -> collation would be circular.
    from app.services.photos import PhotoError, check_photo_file

    try:
        check_photo_file(election, req)  # type: ignore[arg-type] - the same fields
    except PhotoError as exc:
        raise CollationError(exc.message, exc.status_code) from None
    require_election(db, election, area)
    most = settings_of(election).photo_max_per_pu
    area_col = CollationPhoto.ward_id if area.level == "ward" else CollationPhoto.lga_id
    taken = db.scalar(select(func.count()).select_from(CollationPhoto).where(
        CollationPhoto.uploaded_by_id == agent.id, CollationPhoto.election_id == election.id,
        CollationPhoto.level == area.level, area_col == area.id))
    if taken >= most:
        raise CollationError(f"You have already sent {most} photos for this sheet. Call the situation room "
                             "if you need to send another.", 409)
    match = _allowed(db, agent, area, election, req.captured_at)
    photo_id = uuid.uuid4()
    photo = CollationPhoto(
        id=photo_id, client_id=req.client_id, election_id=election.id, level=area.level,
        ward_id=area.ward.id if area.ward is not None else None, lga_id=area.lga.id, uploaded_by_id=agent.id,
        storage_key=storage_key(area.level, election.id, area.code, photo_id), sha256=req.sha256,
        size_bytes=req.size, content_type=req.content_type, captured_at=req.captured_at, latitude=req.latitude,
        longitude=req.longitude, gps_accuracy_m=req.gps_accuracy_m, shrunk=req.shrunk,
        original_size_bytes=req.original_size, original_sha256=req.original_sha256,
    )
    db.add(photo)
    audit.record(db, "collation_photo.registered", actor_id=agent.id, entity_type="collation_photo",
                 entity_id=photo_id, ip=ip,
                 details={"level": area.level, "area_code": area.code, "election_id": str(election.id),
                          "sha256": req.sha256, "size": req.size, "captured_at": req.captured_at.isoformat(),
                          "shrunk": req.shrunk, "original_size": req.original_size,
                          "original_sha256": req.original_sha256})
    if match.ended:
        audit.record(db, "collation_photo.accepted_on_ended_assignment", actor_id=agent.id,
                     entity_type="collation_photo", entity_id=photo_id, ip=ip,
                     details={"area_code": area.code, "assignment_id": str(match.assignment.id),
                              "ended_at": match.assignment.ended_at.isoformat(),
                              "captured_at": req.captured_at.isoformat()})
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(CollationPhoto).where(CollationPhoto.client_id == req.client_id))
        if existing is None or not _same_photo(existing, agent, req, area):
            raise CollationError("This photo was already registered with different details.", 409) from None
        return RegisteredSheet(existing, False, _upload_for(existing, storage))
    return RegisteredSheet(photo, True, _upload_for(photo, storage))


def confirm_uploaded(db: Session, agent: User, photo_id: uuid.UUID, storage: StorageAdapter, *,
                     ip: str | None) -> CollationPhoto:
    photo = db.scalar(select(CollationPhoto).where(CollationPhoto.id == photo_id).with_for_update())
    if photo is None or photo.uploaded_by_id != agent.id:
        raise CollationError("Photo not found.", 404)
    if photo.status != "awaiting_upload":
        db.rollback()
        return photo
    stored = storage.head(photo.storage_key)
    if stored is None:
        db.rollback()
        raise CollationError("The photo has not arrived yet. Send it again.", 409)
    if stored.size != photo.size_bytes:
        db.rollback()
        raise CollationError("The stored photo is not the size registered. Send it again.", 409)
    photo.status = "stored"
    photo.stored_at = _now()
    audit.record(db, "collation_photo.stored", actor_id=agent.id, entity_type="collation_photo",
                 entity_id=photo.id, ip=ip, details={"size": stored.size})
    jobs.enqueue(db, VERIFY, {"photo_id": str(photo.id)}, dedupe_key=f"{VERIFY}:{photo.id}")
    db.commit()
    return photo


def photo_state(photo: CollationPhoto | None) -> str:
    if photo is None:
        return PHOTO_NONE
    return {"awaiting_upload": PHOTO_NOT_UPLOADED, "hash_mismatch": PHOTO_HASH_MISMATCH,
            "not_jpeg": PHOTO_NOT_JPEG, "missing": PHOTO_MISSING}.get(
        photo.status, PHOTO_OK if photo.sha256_verified is True else PHOTO_NOT_VERIFIED)


def can_see_area(user: User, level: str, ward_id: uuid.UUID | None, lga_id: uuid.UUID) -> bool:
    """Staff scope for a ward or LGA. A ward coordinator sees their ward's
    sheet, never the LGA's (it covers more than their area)."""
    if user.sees_whole_state:
        return True
    if user.role != UserRole.COORDINATOR:
        return False
    if user.scope_ward_id is not None:
        return level == "ward" and ward_id == user.scope_ward_id
    return lga_id == user.scope_lga_id


def mark_missing(db: Session, photo: CollationPhoto, *, found_by: str) -> bool:
    """The file of a stored collation photo is gone: recorded (audited) and
    every version sent with it re-checked (red flag). Caller holds the lock."""
    if photo.status not in _HELD:
        return False
    previous = photo.status
    photo.status = "missing"
    audit.record(db, "collation_photo.missing", actor_id=None, entity_type="collation_photo", entity_id=photo.id,
                 details={"storage_key": photo.storage_key, "previous_status": previous, "found_by": found_by})
    queue_rechecks_for_photo(db, photo.id, f"missing:{_now().isoformat()}")
    return True


def view_link(db: Session, user: User, photo_id: uuid.UUID, storage: StorageAdapter, *, ip: str | None) -> ViewLink:
    photo = db.get(CollationPhoto, photo_id)
    if photo is None or not can_see_area(user, photo.level, photo.ward_id, photo.lga_id):
        raise CollationError("Photo not found.", 404)
    if photo.status == "awaiting_upload":
        raise CollationError("This photo has not been uploaded yet.", 409)
    if photo.status == "missing" or (photo.status in _HELD and storage.head(photo.storage_key) is None):
        locked = db.scalar(select(CollationPhoto).where(CollationPhoto.id == photo.id).with_for_update())
        mark_missing(db, locked, found_by="view")
        db.commit()
        raise CollationError("Photo file missing from storage.", 410)
    link = storage.presign_get(photo.storage_key)
    audit.record(db, "collation_photo.viewed", actor_id=user.id, entity_type="collation_photo", entity_id=photo.id,
                 ip=ip, details={"level": photo.level})
    db.commit()
    return link


# --- Background jobs: verify, read, re-check ------------------------------------------------------


def _photo_id(payload: dict[str, Any]) -> uuid.UUID:
    try:
        return uuid.UUID(str(payload["photo_id"]))
    except (KeyError, ValueError):
        raise jobs.PermanentJobError("The job has no valid photo_id.") from None


def verify_photo(db: Session, payload: dict[str, Any], ctx: Any) -> None:
    """Re-hash the stored file and check it is a real JPEG (as photo.verify)."""
    photo = db.scalar(select(CollationPhoto).where(CollationPhoto.id == _photo_id(payload)).with_for_update())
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
        audit.record(db, "collation_photo.hash_mismatch", actor_id=None, entity_type="collation_photo",
                     entity_id=photo.id, details={"expected_sha256": photo.sha256, "stored_sha256": actual,
                                                   "expected_size": photo.size_bytes, "stored_size": len(data)})
        queue_rechecks_for_photo(db, photo.id, VERIFY)
        return
    photo.sha256_verified = True
    try:
        info = inspect_jpeg(data)
    except NotJpeg as exc:
        photo.status = "not_jpeg"
        audit.record(db, "collation_photo.not_jpeg", actor_id=None, entity_type="collation_photo",
                     entity_id=photo.id, details={"reason": str(exc)})
        queue_rechecks_for_photo(db, photo.id, VERIFY)
        return
    audit.record(db, "collation_photo.verified", actor_id=None, entity_type="collation_photo", entity_id=photo.id,
                 details={"sha256": actual, "width": info.width, "height": info.height})
    jobs.enqueue(db, OCR, {"photo_id": str(photo.id)}, dedupe_key=f"{OCR}:{photo.id}")
    queue_rechecks_for_photo(db, photo.id, VERIFY)


def read_photo(db: Session, payload: dict[str, Any], ctx: Any) -> None:
    """Ask the collation reader. With no EC8B/EC8C layout it records "not
    read" with the reason; a reading is stored apart from the agent's figures."""
    from app.services.ocr import get_collation_ocr_provider

    provider = getattr(ctx, "collation_ocr", None) or get_collation_ocr_provider()
    photo_id = _photo_id(payload)
    photo = db.get(CollationPhoto, photo_id)
    if photo is None:
        raise jobs.PermanentJobError("Photo not found.")
    if photo.status != "stored" or photo.sha256_verified is not True:
        raise jobs.PermanentJobError("The photo has not passed its checks.")
    if db.scalar(select(CollationReading.id).where(
            CollationReading.photo_id == photo_id, CollationReading.model == provider.model,
            CollationReading.model_version == provider.model_version)):
        return
    election = db.scalar(select(Election).where(Election.id == photo.election_id).options(
        selectinload(Election.election_parties).selectinload(ElectionParty.party)))
    ballot = [ep.party.party_code for ep in sorted(election.election_parties, key=lambda ep: ep.ballot_order)]
    key, sha, form, election_id = photo.storage_key, photo.sha256, FORM_OF[photo.level], photo.election_id
    db.rollback()  # the reader can be slow
    if ctx.storage.head(key) is None:
        locked = db.scalar(select(CollationPhoto).where(CollationPhoto.id == photo_id).with_for_update())
        if locked is not None:
            mark_missing(db, locked, found_by="ocr")
        return
    data = ctx.storage.read(key)
    if hashlib.sha256(data).hexdigest() != sha:
        raise jobs.PermanentJobError("The stored photo no longer matches its SHA-256.")
    started = time.monotonic()
    out = provider.read_collation(data, form=form, ballot=ballot)
    duration = round((time.monotonic() - started) * 1000)
    reading_id = uuid.uuid4()
    figures: dict[str, Any] = {}
    if out.read and out.figures:
        order = result_parties(election)
        figures = {"fields": {VALID: out.figures.get("fields", {}).get(VALID)},
                   "parties": {c: out.figures.get("parties", {}).get(c) for c in order}, "party_order": order}
    inserted = db.scalar(
        pg_insert(CollationReading).values(
            id=reading_id, photo_id=photo_id, election_id=election_id, model=provider.model,
            model_version=provider.model_version, status="read" if out.read else "not_read", reason=out.reason,
            figures=figures, raw=out.raw or {}, duration_ms=duration,
        ).on_conflict_do_nothing(constraint="uq_collation_readings_photo_model").returning(CollationReading.id))
    if inserted is None:
        return
    audit.record(db, "collation_ocr.read" if out.read else "collation_ocr.not_read", actor_id=None,
                 entity_type="collation_photo", entity_id=photo_id,
                 details={"reading_id": str(reading_id), "model": provider.model,
                          "model_version": provider.model_version, "reason": out.reason})
    queue_rechecks_for_photo(db, photo_id, f"{OCR}:{reading_id}")


def sweep_photos(db: Session, storage: StorageAdapter, *, after: uuid.UUID | None = None,
                 limit: int | None = None) -> uuid.UUID | None:
    """Every collation photo that should have a file: still in storage? Part
    of the photo sweep (photo.sweep), so missing evidence is never unnoticed."""
    query = (select(CollationPhoto.id, CollationPhoto.storage_key, CollationPhoto.status)
             .where(CollationPhoto.status.in_([*_HELD, "missing"])).order_by(CollationPhoto.id))
    if after is not None:
        query = query.where(CollationPhoto.id > after)
    if limit is not None:
        query = query.limit(limit)
    rows = db.execute(query).all()
    for n, (photo_id, key, status) in enumerate(rows, 1):
        if n % 50 == 0:
            jobs.renew_lease()
        there = storage.head(key) is not None
        if status == "missing" and there:
            photo = db.scalar(select(CollationPhoto).where(CollationPhoto.id == photo_id).with_for_update())
            photo.status, photo.sha256_verified = "stored", None
            audit.record(db, "collation_photo.restored", actor_id=None, entity_type="collation_photo",
                         entity_id=photo_id, details={"storage_key": key})
            jobs.enqueue(db, VERIFY, {"photo_id": str(photo_id)},
                         dedupe_key=f"{VERIFY}:{photo_id}:restored:{_now().isoformat()}")
        elif status != "missing" and not there:
            photo = db.scalar(select(CollationPhoto).where(CollationPhoto.id == photo_id).with_for_update())
            if photo is not None:
                mark_missing(db, photo, found_by="sweep")
    # The last photo looked at, if there may be more (a full batch).
    return rows[-1][0] if limit is not None and len(rows) == limit else None


def queue_recheck(db: Session, version_id: uuid.UUID, because: str) -> None:
    jobs.enqueue(db, RECHECK, {"version_id": str(version_id)}, dedupe_key=f"{RECHECK}:{version_id}:{because}")


def queue_rechecks_for_photo(db: Session, photo_id: uuid.UUID, because: str) -> None:
    for version_id in db.scalars(select(CollationResultVersion.id).where(CollationResultVersion.photo_id == photo_id)):
        queue_recheck(db, version_id, because)


# --- Figures and checks -------------------------------------------------------------------------


@dataclass(frozen=True)
class SheetSubmission:
    idempotency_key: uuid.UUID
    fields: dict[str, Any]
    parties: dict[str, Any]
    submitted_at: datetime
    area_code: str | None = None  # None for a correction (the result's own area)
    sn: str | None = None
    photo_id: uuid.UUID | None = None
    reason: str | None = None


@dataclass
class SubmittedSheet:
    version: CollationResultVersion
    created: bool


def _whole(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= MAX_FIGURE


def _figures(election: Election, sub: SheetSubmission) -> dict[str, Any]:
    if set(sub.fields) != {VALID} or not _whole(sub.fields[VALID]):
        raise CollationError(f"Enter total valid votes as a whole number from 0 to {MAX_FIGURE:,}.", 422)
    order = result_parties(election)
    if set(sub.parties) != set(order):
        raise CollationError("The party rows do not match this election's list (" + ", ".join(order)
                             + "). Update the app, then send again.", 422)
    if not all(_whole(v) for v in sub.parties.values()):
        raise CollationError(f"Enter every party figure as a whole number from 0 to {MAX_FIGURE:,}.", 422)
    return {"fields": {VALID: sub.fields[VALID]}, "parties": {c: sub.parties[c] for c in order},
            "party_order": order}


def ordered_parties(figures: dict[str, Any]) -> dict[str, int | None]:
    return {c: figures.get("parties", {}).get(c) for c in figures.get("party_order", [])}


def _request_hash(kind: str, sub: SheetSubmission, result_id: uuid.UUID | None) -> str:
    body = {"kind": kind, "result": str(result_id) if result_id else None, "area": sub.area_code,
            "fields": sub.fields, "parties": sub.parties, "sn": sub.sn,
            "photo": str(sub.photo_id) if sub.photo_id else None, "at": sub.submitted_at.isoformat(),
            "reason": sub.reason}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def _latest_reading(db: Session, photo: CollationPhoto | None) -> CollationReading | None:
    if photo is None:
        return None
    return db.scalar(select(CollationReading).where(CollationReading.photo_id == photo.id)
                     .order_by(CollationReading.created_at.desc()).limit(1))


def check_figures(figures: dict[str, Any], *, photo: CollationPhoto | None, reading: CollationReading | None,
                  level: str) -> list[Finding]:
    """Every check on a collation sheet's figures: the party sum (spec item 1),
    the photo, and any difference from a reading OCR was sure of."""
    found = party_sum_check(ordered_parties(figures), figures["fields"].get(VALID))
    found += photo_check(photo_state(photo), FORM_OF[level])
    if reading is not None and reading.status == "read":
        read = {**{party_key(c): v for c, v in reading.figures.get("parties", {}).items()},
                VALID: reading.figures.get("fields", {}).get(VALID)}
        sent = {**{party_key(c): v for c, v in ordered_parties(figures).items()}, VALID: figures["fields"][VALID]}
        for key, value in read.items():
            if value is not None and sent.get(key) is not None and value != sent[key]:
                found.append(Finding(OCR_DIFFERS, Kind.OCR_DIFFERENCE, (key,),
                                     f"The photo reads {value} where {sent[key]} was typed.",
                                     {"read": value, "typed": sent[key]}))
    return found


def arrival_findings(election: Election, match: coalition.CoalitionMatch, *, received_at: datetime) -> list[Finding]:
    found = []
    close = submissions_close_at(election)
    if received_at > close:
        found.append(Finding(SENT_AFTER_DEADLINE, Kind.CHECK_FAILED, (),
                             f"Sent after the deadline ({lagos_text(close, with_date=True)}). Check why it is late "
                             "before relying on it.",
                             {"deadline": close.isoformat(), "received_at": received_at.isoformat()}))
    if match.ended:
        found.append(Finding(ON_ENDED_ASSIGNMENT, Kind.CHECK_FAILED, (),
                             "Sent by an agent who no longer holds this area. Accepted because the phone says the "
                             "photo was taken while they did. Confirm with the agent now assigned.",
                             {"assignment_id": str(match.assignment.id),
                              "ended_at": match.assignment.ended_at.isoformat() if match.assignment.ended_at else None}))
    return found


def _status(findings: list[Finding]) -> str:
    return "flagged" if needs_human(findings) else "awaiting_check"


# --- Submitting --------------------------------------------------------------------------------


def _replay(db: Session, agent: User, key: uuid.UUID, request_hash: str) -> SubmittedSheet | None:
    v = db.scalar(select(CollationResultVersion).where(CollationResultVersion.idempotency_key == key))
    if v is None:
        return None
    if v.submitted_by_id != agent.id or v.request_sha256 != request_hash:
        raise CollationError("This submission key was already used for a different result. The app must make a "
                             "new key for a new submission.", 409)
    return SubmittedSheet(v, False)


def _photo_for(db: Session, agent: User, election: Election, area: coalition.Area,
               photo_id: uuid.UUID | None) -> CollationPhoto | None:
    if photo_id is None:
        if not settings_of(election).allow_no_photo:
            raise CollationError("Send the photo of the collation sheet with the result. Take it again if needed.",
                                 422)
        return None
    photo = db.get(CollationPhoto, photo_id)
    if (photo is None or photo.uploaded_by_id != agent.id or photo.election_id != election.id
            or photo.level != area.level or (photo.ward_id or photo.lga_id) != area.id):
        raise CollationError("That photo is not one you took of this sheet.", 422)
    return photo


def _add_version(db: Session, *, agent: User, election: Election, area: coalition.Area, result: CollationResult,
                 number: int, sub: SheetSubmission, figures: dict[str, Any], photo: CollationPhoto | None,
                 captured_at: datetime, match: coalition.CoalitionMatch, request_hash: str,
                 ip: str | None) -> CollationResultVersion:
    reading = _latest_reading(db, photo) if photo_state(photo) == PHOTO_OK else None
    findings = check_figures(figures, photo=photo, reading=reading, level=area.level)
    findings += arrival_findings(election, match, received_at=_now())
    status = _status(findings)
    version = CollationResultVersion(
        id=uuid.uuid4(), result_id=result.id, election_id=election.id, version_number=number,
        idempotency_key=sub.idempotency_key, request_sha256=request_hash, submitted_by_id=agent.id,
        assignment_id=match.assignment.id, on_ended_assignment=match.ended, figures=figures, sn=sub.sn,
        photo_id=photo.id if photo is not None else None, captured_at=captured_at,
        client_submitted_at=sub.submitted_at, change_reason=sub.reason, findings=[f.as_dict() for f in findings],
        reading_id=reading.id if reading is not None else None, status=status,
    )
    db.add(version)
    db.flush()
    result.current_version_id = version.id
    result.updated_at = _now()
    action = "collation_result.submitted" if number == 1 else "collation_result.corrected"
    audit.record(db, action, actor_id=agent.id, entity_type="collation_result", entity_id=result.id, ip=ip,
                 details={"version_id": str(version.id), "version": number, "level": area.level,
                          "area_code": area.code, "election_id": str(election.id), "status": status,
                          "findings": [f.code for f in findings],
                          "photo_id": str(photo.id) if photo is not None else None, "reason": sub.reason})
    if match.ended:
        audit.record(db, "collation_result.accepted_on_ended_assignment", actor_id=agent.id,
                     entity_type="collation_result", entity_id=result.id, ip=ip,
                     details={"version_id": str(version.id), "area_code": area.code,
                              "assignment_id": str(match.assignment.id), "captured_at": captured_at.isoformat()})
    if photo is not None and (photo_state(photo) == PHOTO_NOT_VERIFIED or reading is None):
        queue_recheck(db, version.id, "submitted")
    return version


def _area_filter(area: coalition.Area):
    column = CollationResult.ward_id if area.level == "ward" else CollationResult.lga_id
    return and_(CollationResult.level == area.level, column == area.id)


def submit(db: Session, agent: User, election: Election, sub: SheetSubmission, *, ip: str | None,
           now: datetime | None = None) -> SubmittedSheet:
    """Version 1 of a ward's or LGA's collation result. Commits."""
    request_hash = _request_hash("submit", sub, None)
    replay = _replay(db, agent, sub.idempotency_key, request_hash)
    if replay:
        return replay
    area = _area(db, agent, sub.area_code)
    require_election(db, election, area)
    figures = _figures(election, sub)
    photo = _photo_for(db, agent, election, area, sub.photo_id)
    captured_at = photo.captured_at if photo is not None else sub.submitted_at
    match = _allowed(db, agent, area, election, captured_at, now)
    if db.scalar(select(CollationResult.id).where(CollationResult.election_id == election.id, _area_filter(area))):
        replay = _replay(db, agent, sub.idempotency_key, request_hash)
        if replay:
            return replay
        raise CollationError(f"This {coalition.LEVEL_NOUN[area.level]} already has a result for this election. "
                             "To change it, send a correction.", 409)
    result = CollationResult(id=uuid.uuid4(), election_id=election.id, level=area.level,
                             ward_id=area.ward.id if area.ward is not None else None, lga_id=area.lga.id)
    db.add(result)
    try:
        db.flush()
        version = _add_version(db, agent=agent, election=election, area=area, result=result, number=1, sub=sub,
                               figures=figures, photo=photo, captured_at=captured_at, match=match,
                               request_hash=request_hash, ip=ip)
        db.commit()
    except IntegrityError:
        db.rollback()
        replay = _replay(db, agent, sub.idempotency_key, request_hash)
        if replay:
            return replay
        raise CollationError(f"This {coalition.LEVEL_NOUN[area.level]} already has a result for this election. "
                             "To change it, send a correction.", 409) from None
    return SubmittedSheet(version, True)


def agent_can_see(db: Session, agent: User, result: CollationResult) -> bool:
    """A coalition agent sees a result they sent a version of, or their
    current area's (any of their days)."""
    if db.scalar(select(CollationResultVersion.id).where(CollationResultVersion.result_id == result.id,
                                                         CollationResultVersion.submitted_by_id == agent.id).limit(1)):
        return True
    column = CoalitionAssignment.ward_id if result.level == "ward" else CoalitionAssignment.lga_id
    area_id = result.ward_id if result.level == "ward" else result.lga_id
    return bool(db.scalar(select(CoalitionAssignment.id).where(
        CoalitionAssignment.agent_id == agent.id, CoalitionAssignment.ended_at.is_(None),
        CoalitionAssignment.level == result.level, column == area_id).limit(1)))


def correct(db: Session, agent: User, election: Election, result_id: uuid.UUID, sub: SheetSubmission, *,
            ip: str | None, now: datetime | None = None) -> SubmittedSheet:
    """A new version of a result the agent can see. Commits."""
    _level_of(agent)
    request_hash = _request_hash("correct", sub, result_id)
    replay = _replay(db, agent, sub.idempotency_key, request_hash)
    if replay:
        return replay
    result = db.scalar(select(CollationResult).where(CollationResult.id == result_id,
                                                     CollationResult.election_id == election.id).with_for_update())
    if result is None or result.level != agent.agent_type or not agent_can_see(db, agent, result):
        raise CollationError("Result not found.", 404)
    reason = " ".join((sub.reason or "").split())
    if not reason:
        raise CollationError("Say why you are correcting the result.", 422)
    if len(reason) > MAX_REASON:
        raise CollationError(f"Keep the reason under {MAX_REASON} characters.", 422)
    sub = SheetSubmission(**{**sub.__dict__, "reason": reason})
    lga = db.get(LGA, result.lga_id)
    ward = db.get(Ward, result.ward_id) if result.ward_id else None
    area = coalition.Area(result.level, lga, ward, coalition.area_code(lga, ward))
    require_election(db, election, area)
    figures = _figures(election, sub)
    photo = _photo_for(db, agent, election, area, sub.photo_id)
    captured_at = photo.captured_at if photo is not None else sub.submitted_at
    match = _allowed(db, agent, area, election, captured_at, now)
    number = 1 + (db.scalar(select(func.max(CollationResultVersion.version_number))
                            .where(CollationResultVersion.result_id == result.id)) or 0)
    try:
        version = _add_version(db, agent=agent, election=election, area=area, result=result, number=number,
                               sub=sub, figures=figures, photo=photo, captured_at=captured_at, match=match,
                               request_hash=request_hash, ip=ip)
        db.commit()
    except IntegrityError:
        db.rollback()
        replay = _replay(db, agent, sub.idempotency_key, request_hash)
        if replay:
            return replay
        raise
    return SubmittedSheet(version, True)


def recheck_version(db: Session, payload: dict[str, Any], ctx: Any) -> None:
    """Run the checks again with what is known now (photo verified, read or
    missing). Arrival findings are kept; figures never change; the status
    follows the findings (no reviewer acts on collation results yet)."""
    try:
        version_id = uuid.UUID(str(payload["version_id"]))
    except (KeyError, ValueError):
        raise jobs.PermanentJobError("The job has no valid version_id.") from None
    v = db.scalar(select(CollationResultVersion).where(CollationResultVersion.id == version_id).with_for_update())
    if v is None:
        raise jobs.PermanentJobError("Collation result version not found.")
    level = v.result.level
    reading = _latest_reading(db, v.photo) if photo_state(v.photo) == PHOTO_OK else None
    findings = [f.as_dict() for f in check_figures(v.figures, photo=v.photo, reading=reading, level=level)]
    findings += [f for f in v.findings if f.get("code") in ARRIVAL_CODES]
    status = v.status
    if v.status in ("awaiting_check", "flagged"):
        status = "flagged" if any(f["kind"] != Kind.INFO.value for f in findings) else "awaiting_check"
    reading_id = reading.id if reading is not None else None
    if (findings, status, reading_id) == (v.findings, v.status, v.reading_id):
        return
    audit.record(db, "collation_result.rechecked", actor_id=None, entity_type="collation_result",
                 entity_id=v.result_id,
                 details={"version_id": str(v.id), "version": v.version_number,
                          "findings_before": [f.get("code") for f in v.findings],
                          "findings_after": [f.get("code") for f in findings],
                          "status_before": v.status, "status_after": status})
    v.findings, v.status, v.reading_id, v.checked_at = findings, status, reading_id, _now()


HANDLERS = {VERIFY: verify_photo, OCR: read_photo, RECHECK: recheck_version}


# --- What the agent sees -----------------------------------------------------------------------


def agent_results(db: Session, agent: User) -> list[CollationResult]:
    sent = select(CollationResultVersion.result_id).where(CollationResultVersion.submitted_by_id == agent.id)
    rows = list(db.scalars(select(CollationResult).where(CollationResult.id.in_(sent))
                           .options(selectinload(CollationResult.versions)).order_by(CollationResult.created_at)))
    seen = {r.id for r in rows}
    for a in db.scalars(select(CoalitionAssignment).where(CoalitionAssignment.agent_id == agent.id,
                                                          CoalitionAssignment.ended_at.is_(None))):
        column = CollationResult.ward_id if a.level == "ward" else CollationResult.lga_id
        for r in db.scalars(select(CollationResult).where(CollationResult.level == a.level,
                                                          column == (a.ward_id or a.lga_id))
                            .options(selectinload(CollationResult.versions))):
            if r.id not in seen:
                rows.append(r)
                seen.add(r.id)
    return rows


def agent_result(db: Session, agent: User, result_id: uuid.UUID) -> CollationResult:
    r = db.scalar(select(CollationResult).where(CollationResult.id == result_id)
                  .options(selectinload(CollationResult.versions)))
    if r is None or not agent_can_see(db, agent, r):
        raise CollationError("Result not found.", 404)
    return r


def result_for(db: Session, election_id: uuid.UUID, level: str, area_id: uuid.UUID) -> CollationResult | None:
    column = CollationResult.ward_id if level == "ward" else CollationResult.lga_id
    return db.scalar(select(CollationResult).where(CollationResult.election_id == election_id,
                                                   CollationResult.level == level, column == area_id))


# --- The room: ward and local government results ------------------------------------------------


@dataclass
class FigureLine:
    key: str  # party code, or "valid"
    label: str
    reported: int | None  # the coalition agent's figure (None: not sent)
    pu_sum: int  # the polling units' agent results beneath it
    differs: bool  # both known and not equal


@dataclass
class CollationRow:
    level: str
    id: uuid.UUID
    code: str
    name: str
    lga_name: str
    polling_units: int  # in the election, in scope
    pu_reported: int  # of them, with an approved current agent result (the only ones summed)
    status: str | None  # None: not reported
    status_label: str
    result_id: uuid.UUID | None
    version_number: int | None
    received_at: datetime | None
    findings: list[dict[str, Any]]
    photo_id: uuid.UUID | None
    photo_state: str | None
    agent_id: uuid.UUID | None
    agent_name: str | None
    agent_phone: str | None
    sent_by: str | None
    lines: list[FigureLine]
    comparison: str  # not_reported | matches | differs | partial
    comparison_label: str


@dataclass
class CollationPage:
    election: Election
    level: str
    form: str
    states: list[tuple[str, str]]  # (code, name) the picker offers
    state_code: str | None
    lgas: list[tuple[str, str]]  # (code, name) for the ward page's LGA picker
    lga_code: str | None
    parties: list[tuple[str, str]]
    rows: list[CollationRow]
    totals: dict[str, int] = field(default_factory=dict)
    notice: str = AGENT_REPORTED_NOTICE


def comparison_of(lines: list[FigureLine], polling_units: int, pu_reported: int, sent: bool) -> tuple[str, str]:
    """How the sheet compares with the polling units beneath it, in words."""
    if not sent:
        return "not_reported", "No collation result yet"
    if any(line.differs for line in lines):
        if pu_reported < polling_units:
            return "differs", (f"Differs from the polling-unit results ({pu_reported:,} of "
                               f"{polling_units:,} polling units approved)")
        return "differs", "Differs from the polling-unit results"
    if pu_reported < polling_units:
        return "partial", f"Same as the polling units so far ({pu_reported:,} of {polling_units:,} approved)"
    return "matches", "Matches the polling-unit results"


class CollationPageError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _states(db: Session, user: User) -> list[State]:
    stmt = select(State).order_by(State.name)
    if not user.sees_whole_state:
        lga_id = None
        if user.scope_lga_id is not None:
            lga_id = user.scope_lga_id
        elif user.scope_ward_id is not None:
            w = db.get(Ward, user.scope_ward_id)
            lga_id = w.lga_id if w else None
        lga = db.get(LGA, lga_id) if lga_id else None
        stmt = stmt.where(State.id == (lga.state_id if lga else None))
    return list(db.scalars(stmt))


def _default_state(db: Session, election: Election, states: list[State], level: str) -> State | None:
    """Where the election's coalition agents are (most), else the first
    state (by name) that votes in the election."""
    from app.services.results_national import polling_units_in

    if not states:
        return None
    if len(states) == 1:
        return states[0]
    if election.election_day_id is not None:
        row = db.execute(
            select(LGA.state_id, func.count()).join(CoalitionAssignment, CoalitionAssignment.lga_id == LGA.id)
            .where(CoalitionAssignment.election_day_id == election.election_day_id,
                   CoalitionAssignment.ended_at.is_(None), CoalitionAssignment.level == level)
            .group_by(LGA.state_id).order_by(func.count().desc()).limit(1)).first()
        if row is not None:
            found = next((s for s in states if s.id == row[0]), None)
            if found is not None:
                return found
    for s in states:
        if db.scalar(polling_units_in(election, None, {"state": s.id}).add_columns(PollingUnit.id).limit(1)):
            return s
    return states[0]


def collation_page(db: Session, election: Election, user: User, level: str, *, state_code: str | None = None,
                   lga_code: str | None = None) -> CollationPage:
    """Every ward (or LGA) of a state that votes in the election, in the
    reader's scope: the coalition agent's figures beside the sum of the
    polling units' agent results beneath it (one grouped query)."""
    from app.core.security import canonical_state_code
    from app.services.election_days import short_label
    from app.services.results_national import _figure, polling_units_in, tracked_parties

    if level not in ("ward", "lga"):
        raise CollationPageError(422, "Choose ward or lga.")
    if not coalition.has_level(election, level):
        raise CollationPageError(422, f"{short_label(election)} has no {coalition.LEVEL_NOUN[level]} level, so there "
                                      f"are no {FORM_OF[level]} results for it.")
    if level == "lga" and not user.sees_whole_state and user.scope_ward_id is not None:
        raise CollationPageError(404, "Local government results are outside your area.")
    states = _states(db, user)
    state = None
    if state_code:
        want = canonical_state_code(state_code)
        state = next((s for s in states if canonical_state_code(s.code) == want), None)
        if state is None:
            raise CollationPageError(404, "State not found.")
    else:
        state = _default_state(db, election, states, level)
    parties = tracked_parties(db, election)
    form = FORM_OF[level]
    page = CollationPage(election=election, level=level, form=form,
                         states=[(canonical_state_code(s.code), s.name) for s in states],
                         state_code=canonical_state_code(state.code) if state else None, lgas=[], lga_code=None,
                         parties=parties, rows=[])
    if state is None:
        return page

    scope_lga = user.scope_lga_id if user.role == UserRole.COORDINATOR else None
    lga_rows = list(db.scalars(select(LGA).where(LGA.state_id == state.id, LGA.is_active.is_(True),
                                                 *( [LGA.id == scope_lga] if scope_lga else []))
                               .order_by(LGA.name)))
    if user.role == UserRole.COORDINATOR and user.scope_ward_id is not None:
        w = db.get(Ward, user.scope_ward_id)
        lga_rows = [lg for lg in lga_rows if w is not None and lg.id == w.lga_id]
    page.lgas = [(lg.code, lg.name) for lg in lga_rows]
    parents: dict[str, uuid.UUID] = {"state": state.id}
    if lga_code:
        lg = next((x for x in lga_rows if x.code == lga_code), None)
        if lg is None:
            raise CollationPageError(404, "Local government not found.")
        parents["lga"] = lg.id
        page.lga_code = lg.code

    group = PollingUnit.ward_id if level == "ward" else Ward.lga_id
    codes = [c for c, _ in parties]
    counted = ResultVersion.status.in_(_COUNTED)
    stmt = (
        polling_units_in(election, user, parents)
        .outerjoin(Result, and_(Result.polling_unit_id == PollingUnit.id, Result.election_id == election.id))
        .outerjoin(ResultVersion, ResultVersion.id == Result.current_version_id)
        .add_columns(group.label("area_id"), func.count(PollingUnit.id).label("pus"),
                     func.sum(case((counted, 1), else_=0)).label("reported"),
                     func.sum(case((counted, _figure(ResultVersion.figures["fields"][VALID])), else_=0)).label("v"),
                     *[func.sum(case((counted, _figure(ResultVersion.figures["parties"][c])), else_=0)).label(f"p{i}")
                       for i, c in enumerate(codes)])
        .group_by(group)
    )
    sums = {r.area_id: r for r in db.execute(stmt)}
    if not sums:
        return page
    ids = list(sums)
    if level == "ward":
        areas = {w.id: (w, w.lga) for w in db.scalars(select(Ward).where(Ward.id.in_(ids))
                                                     .options(joinedload(Ward.lga)))}
    else:
        areas = {lg.id: (None, lg) for lg in db.scalars(select(LGA).where(LGA.id.in_(ids)))}
    res_col = CollationResult.ward_id if level == "ward" else CollationResult.lga_id
    results = {r.ward_id if level == "ward" else r.lga_id: r for r in db.scalars(
        select(CollationResult).where(CollationResult.election_id == election.id, CollationResult.level == level,
                                      res_col.in_(ids))
        .options(joinedload(CollationResult.current_version).joinedload(CollationResultVersion.submitted_by),
                 joinedload(CollationResult.current_version).joinedload(CollationResultVersion.photo)))}
    holders: dict[uuid.UUID, User] = {}
    if election.election_day_id is not None:
        a_col = CoalitionAssignment.ward_id if level == "ward" else CoalitionAssignment.lga_id
        for a in db.scalars(select(CoalitionAssignment).where(
                CoalitionAssignment.election_day_id == election.election_day_id, CoalitionAssignment.level == level,
                CoalitionAssignment.ended_at.is_(None), a_col.in_(ids)).options(joinedload(CoalitionAssignment.agent))):
            holders[a.ward_id if level == "ward" else a.lga_id] = a.agent
    totals = {"areas": 0, "with_agent": 0, "reported": 0, "flagged": 0, "differs": 0, "polling_units": 0,
              "pu_reported": 0}
    for area_id, s in sums.items():
        ward, lga = areas[area_id]
        r = results.get(area_id)
        v = r.current_version if r is not None else None
        reported = ordered_parties(v.figures) if v is not None else {}
        lines = [FigureLine(c, name, reported.get(c) if v is not None else None, int(getattr(s, f"p{i}") or 0),
                            False) for i, (c, name) in enumerate(parties)]
        lines.append(FigureLine(VALID, "Total valid votes", v.figures["fields"].get(VALID) if v is not None else None,
                                int(s.v or 0), False))
        for line in lines:
            line.differs = line.reported is not None and line.reported != line.pu_sum
        pus, pu_reported = int(s.pus or 0), int(s.reported or 0)
        comp, comp_label = comparison_of(lines, pus, pu_reported, v is not None)
        agent = holders.get(area_id)
        code = coalition.area_code(lga, ward, state)
        page.rows.append(CollationRow(
            level=level, id=area_id, code=code, name=(ward or lga).name, lga_name=lga.name, polling_units=pus,
            pu_reported=pu_reported, status=v.status if v is not None else None,
            status_label=STATUS_LABELS[v.status if v is not None else None], result_id=r.id if r else None,
            version_number=v.version_number if v is not None else None,
            received_at=v.received_at if v is not None else None, findings=v.findings if v is not None else [],
            photo_id=v.photo_id if v is not None else None,
            photo_state=photo_state(v.photo) if v is not None and v.photo_id else None,
            agent_id=agent.id if agent else None, agent_name=agent.full_name if agent else None,
            agent_phone=agent.phone if agent else None,
            sent_by=v.submitted_by.full_name if v is not None else None, lines=lines, comparison=comp,
            comparison_label=comp_label,
        ))
        totals["areas"] += 1
        totals["with_agent"] += agent is not None
        totals["reported"] += v is not None
        totals["flagged"] += v is not None and v.status == "flagged"
        totals["differs"] += comp == "differs"
        totals["polling_units"] += pus
        totals["pu_reported"] += pu_reported
    page.rows.sort(key=lambda row: (row.lga_name, row.name) if level == "ward" else (row.name,))
    page.totals = totals
    return page


def staff_result(db: Session, user: User, result_id: uuid.UUID) -> CollationResult:
    r = db.scalar(select(CollationResult).where(CollationResult.id == result_id).options(
        selectinload(CollationResult.versions).joinedload(CollationResultVersion.submitted_by)))
    if r is None or not can_see_area(user, r.level, r.ward_id, r.lga_id):
        raise CollationError("Result not found.", 404)
    return r


# --- Coalition agents in the room (the Agents screen's two new types) -----------------------------


@dataclass
class CoalitionAgentRow:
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
    sent: int  # elections of the day with a result from this area
    elections: int  # elections of the day this area sends for


@dataclass
class CoalitionAgents:
    level: str
    rows: list[CoalitionAgentRow]
    total: int
    counts: dict[str, int]


def coalition_agents(db: Session, user: User, day_id: uuid.UUID, level: str, *, q: str | None = None,
                     page: int = 1, page_size: int = 50) -> CoalitionAgents:
    """The day's coalition agents of one type in the reader's scope, with
    counts: areas in scope, with an agent, PIN issued, signed in, sent."""
    from app.models.election import ElectionDay

    day = db.get(ElectionDay, day_id)
    if day is None:
        raise CollationPageError(404, "Election day not found.")
    base = (select(CoalitionAssignment, User, LGA, Ward, State)
            .join(User, User.id == CoalitionAssignment.agent_id)
            .join(LGA, LGA.id == CoalitionAssignment.lga_id)
            .join(State, State.id == LGA.state_id)
            .outerjoin(Ward, Ward.id == CoalitionAssignment.ward_id)
            .where(CoalitionAssignment.election_day_id == day_id, CoalitionAssignment.level == level,
                   CoalitionAssignment.ended_at.is_(None)))
    if not user.sees_whole_state:
        if user.role != UserRole.COORDINATOR:
            base = base.where(false())
        elif user.scope_ward_id is not None:
            base = base.where(CoalitionAssignment.ward_id == user.scope_ward_id) if level == "ward" else base.where(false())
        else:
            base = base.where(CoalitionAssignment.lga_id == user.scope_lga_id)
    if q and q.strip():
        term = f"%{q.strip()}%"
        digits = "".join(ch for ch in q if ch.isdigit())
        conds = [User.full_name.ilike(term), LGA.name.ilike(term), Ward.name.ilike(term)]
        if len(digits) >= 4:
            conds.append(User.phone.like(f"%{digits}"))
        base = base.where(or_(*conds))
    all_rows = db.execute(base.order_by(State.name, LGA.name, Ward.name, User.full_name)).all()
    elections = [e for e in day.elections if e.archived_at is None and coalition.has_level(e, level)]
    sent_by_area: dict[uuid.UUID, int] = {}
    if all_rows and elections:
        col = CollationResult.ward_id if level == "ward" else CollationResult.lga_id
        area_ids = [(a.ward_id or a.lga_id) for a, *_ in all_rows]
        for area_id, n in db.execute(select(col, func.count()).where(
                CollationResult.level == level, CollationResult.election_id.in_([e.id for e in elections]),
                col.in_(area_ids)).group_by(col)):
            sent_by_area[area_id] = n
    out = []
    for a, u, lga, ward, state in all_rows:
        area_id = a.ward_id or a.lga_id
        out.append(CoalitionAgentRow(
            agent_id=u.id, name=u.full_name, phone=u.phone, level=level, area_code=coalition.area_code(lga, ward, state),
            area_name=(ward.name if ward else lga.name), lga_name=lga.name, state_name=state.name,
            pin_issued=u.pin_hash is not None, signed_in=u.last_login_at is not None,
            sent=sent_by_area.get(area_id, 0), elections=len(elections)))
    counts = {"agents": len(out), "pin_issued": sum(r.pin_issued for r in out),
              "signed_in": sum(r.signed_in for r in out),
              "all_sent": sum(1 for r in out if r.elections and r.sent >= r.elections),
              "none_sent": sum(1 for r in out if r.sent == 0)}
    start = (max(page, 1) - 1) * page_size
    return CoalitionAgents(level=level, rows=out[start:start + page_size], total=len(out), counts=counts)


def agent_status(row: CoalitionAgentRow) -> tuple[str, str]:
    """The agent's status, always in words."""
    if not row.pin_issued:
        return "no_pin", "No PIN yet"
    if not row.signed_in:
        return "not_signed_in", "PIN issued, not signed in"
    if row.elections and row.sent >= row.elections:
        return "all_sent", "All sheets sent"
    if row.sent:
        return "some_sent", f"{row.sent} of {row.elections} sheets sent"
    return "signed_in", "Signed in, nothing sent"


def counted_type(agent: User) -> str:
    return agent.agent_type or AgentType.POLLING_UNIT.value
