"""Registering, confirming and viewing EC8A photos.

The phone registers a photo (hash, size, type, time, GPS), uploads the bytes
straight to storage with the signed link it gets back, then confirms. Each
step can be repeated safely on a bad network.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.auth import User
from app.models.election import Election
from app.models.evidence import EvidencePhoto, PhotoStatus
from app.services import audit, photo_jobs
from app.services.agents import CapturedInFuture, assignment_at_capture, find_pu, not_assigned_message
from app.services.ec8a import PHOTO_CONTENT_TYPES
from app.services.elections import settings_of
from app.services.scope import can_see_polling_unit
from app.services.storage import StorageAdapter, UploadTarget, ViewLink


class PhotoError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class PhotoRegistration:
    client_id: uuid.UUID
    pu_code: str
    sha256: str
    size: int
    content_type: str
    captured_at: datetime
    latitude: float | None = None
    longitude: float | None = None
    gps_accuracy_m: float | None = None
    # Set only when the camera's original was over photo_max_bytes and the
    # phone shrank it: the original's size and SHA-256 (its bytes are not kept).
    shrunk: bool = False
    original_size: int | None = None
    original_sha256: str | None = None


@dataclass
class Registered:
    photo: EvidencePhoto
    created: bool
    upload: UploadTarget | None  # None once the file is stored


def _now() -> datetime:
    return datetime.now(timezone.utc)


def storage_key(election_id: uuid.UUID, pu_code: str, photo_id: uuid.UUID) -> str:
    return f"ec8a/{election_id}/{pu_code}/{photo_id}.jpg"


def _same_request(photo: EvidencePhoto, agent: User, req: PhotoRegistration, pu_id) -> bool:
    return (
        photo.uploaded_by_id == agent.id
        and photo.polling_unit_id == pu_id
        and photo.sha256 == req.sha256
        and photo.size_bytes == req.size
        and photo.content_type == req.content_type
        and photo.shrunk == req.shrunk
        and photo.original_size_bytes == req.original_size
        and photo.original_sha256 == req.original_sha256
    )


def _upload_for(photo: EvidencePhoto, storage: StorageAdapter) -> UploadTarget | None:
    if photo.status != PhotoStatus.AWAITING_UPLOAD:
        return None
    return storage.presign_put(
        photo.storage_key,
        sha256=photo.sha256,
        size=photo.size_bytes,
        content_type=photo.content_type,
    )


def check_photo_file(election: Election, req: "PhotoRegistration") -> None:
    """The file rules every result-sheet photo follows (EC8A and the collation
    sheets): a JPEG from the app's camera, within the election's size limit,
    the original bytes unless it was over the limit and shrunk (recorded)."""
    if req.content_type not in PHOTO_CONTENT_TYPES:
        raise PhotoError("Only JPEG photos taken with the app's camera are accepted.", 415)
    limit = settings_of(election).photo_max_bytes
    if req.shrunk:
        # Only a photo over the limit may be shrunk; one within it is sent as
        # the camera made it (the original is never modified).
        if req.original_size is None or req.original_sha256 is None:
            raise PhotoError("A shrunk photo must say the original's size and SHA-256.", 422)
        if req.original_size <= limit:
            raise PhotoError(
                f"The original photo ({req.original_size:,} bytes) is within the limit of "
                f"{limit:,}, so it must be sent unchanged, not shrunk.",
                422,
            )
    elif req.original_size is not None or req.original_sha256 is not None:
        raise PhotoError("Only a shrunk photo has an original size and SHA-256.", 422)
    if req.size > limit:
        raise PhotoError(
            f"The photo is {req.size:,} bytes; the limit is {limit:,}. "
            "Take it again from the app.",
            413,
        )


def register_photo(
    db: Session,
    agent: User,
    election: Election,
    req: PhotoRegistration,
    storage: StorageAdapter,
    *,
    ip: str | None,
) -> Registered:
    pu = find_pu(db, req.pu_code)
    if pu is None:
        raise PhotoError("That polling unit code is not on our list.", 404)

    existing = db.scalar(select(EvidencePhoto).where(EvidencePhoto.client_id == req.client_id))
    if existing is not None:
        if not _same_request(existing, agent, req, pu.id):
            raise PhotoError("This photo was already registered with different details.", 409)
        return Registered(existing, False, _upload_for(existing, storage))

    check_photo_file(election, req)
    most = settings_of(election).photo_max_per_pu
    taken = db.scalar(
        select(func.count()).select_from(EvidencePhoto).where(
            EvidencePhoto.uploaded_by_id == agent.id,
            EvidencePhoto.polling_unit_id == pu.id,
            EvidencePhoto.election_id == election.id,
        )
    )
    if taken >= most:
        raise PhotoError(
            f"You have already sent {most} photos for this form. Call the situation room "
            "if you need to send another.",
            409,
        )
    try:
        match = assignment_at_capture(db, agent.id, pu.id, req.captured_at, election=election)
    except CapturedInFuture:
        raise PhotoError(
            "This photo's time is ahead of the server's clock. Set the phone's date "
            "and time to automatic, then call the situation room.",
            422,
        ) from None
    if match is None:
        raise PhotoError(not_assigned_message(db, agent.id, pu.id, election), 403)

    photo_id = uuid.uuid4()
    photo = EvidencePhoto(
        id=photo_id,
        client_id=req.client_id,
        election_id=election.id,
        polling_unit_id=pu.id,
        uploaded_by_id=agent.id,
        storage_key=storage_key(election.id, pu.full_code, photo_id),
        sha256=req.sha256,
        size_bytes=req.size,
        content_type=req.content_type,
        captured_at=req.captured_at,
        latitude=req.latitude,
        longitude=req.longitude,
        gps_accuracy_m=req.gps_accuracy_m,
        shrunk=req.shrunk,
        original_size_bytes=req.original_size,
        original_sha256=req.original_sha256,
    )
    db.add(photo)
    audit.record(
        db, "photo.registered", actor_id=agent.id, entity_type="evidence_photo",
        entity_id=photo_id, ip=ip,
        details={"pu_code": pu.full_code, "sha256": req.sha256, "size": req.size,
                 "captured_at": req.captured_at.isoformat(), "shrunk": req.shrunk,
                 "original_size": req.original_size, "original_sha256": req.original_sha256},
    )
    if match.ended:
        # Accepted only because the agent held this PU when the phone says the
        # photo was taken. The phone's clock is not trusted, so note it.
        audit.record(
            db, "photo.accepted_on_ended_assignment", actor_id=agent.id,
            entity_type="evidence_photo", entity_id=photo_id, ip=ip,
            details={
                "pu_code": pu.full_code,
                "assignment_id": str(match.assignment.id),
                "assigned_at": match.assignment.assigned_at.isoformat(),
                "ended_at": match.assignment.ended_at.isoformat(),
                "captured_at": req.captured_at.isoformat(),
            },
        )
    try:
        db.commit()
    except IntegrityError:
        # The same registration arrived twice at once; the other one won.
        db.rollback()
        existing = db.scalar(
            select(EvidencePhoto).where(EvidencePhoto.client_id == req.client_id)
        )
        if existing is None or not _same_request(existing, agent, req, pu.id):
            raise PhotoError("This photo was already registered with different details.", 409)
        return Registered(existing, False, _upload_for(existing, storage))
    return Registered(photo, True, _upload_for(photo, storage))


def own_photo(db: Session, agent: User, photo_id: uuid.UUID) -> EvidencePhoto:
    photo = db.get(EvidencePhoto, photo_id)
    if photo is None or photo.uploaded_by_id != agent.id:
        raise PhotoError("Photo not found.", 404)
    return photo


def confirm_uploaded(
    db: Session, agent: User, photo_id: uuid.UUID, storage: StorageAdapter, *, ip: str | None
) -> EvidencePhoto:
    """The phone says the upload finished. Check the file is there, then mark it stored."""
    photo = db.scalar(
        select(EvidencePhoto).where(EvidencePhoto.id == photo_id).with_for_update()
    )
    if photo is None or photo.uploaded_by_id != agent.id:
        raise PhotoError("Photo not found.", 404)
    if photo.status != PhotoStatus.AWAITING_UPLOAD:
        db.rollback()
        return photo
    stored = storage.head(photo.storage_key)
    if stored is None:
        db.rollback()
        raise PhotoError("The photo has not arrived yet. Send it again.", 409)
    if stored.size != photo.size_bytes:
        db.rollback()
        raise PhotoError("The stored photo is not the size registered. Send it again.", 409)
    photo.status = PhotoStatus.STORED
    photo.stored_at = _now()
    audit.record(
        db, "photo.stored", actor_id=agent.id, entity_type="evidence_photo",
        entity_id=photo.id, ip=ip, details={"size": stored.size},
    )
    # Check the stored file, then read it (OCR), in the background. Queued in
    # the same transaction, so a stored photo always has its job.
    photo_jobs.queue_verify(db, photo.id)
    db.commit()
    return photo


def view_link(
    db: Session, user: User, photo_id: uuid.UUID, storage: StorageAdapter, *, ip: str | None
) -> ViewLink:
    """A short-lived link for staff in the photo's area. Every view is audited."""
    photo = db.get(EvidencePhoto, photo_id)
    if photo is None or not can_see_polling_unit(user, photo.polling_unit):
        raise PhotoError("Photo not found.", 404)
    if photo.status == PhotoStatus.AWAITING_UPLOAD:
        raise PhotoError("This photo has not been uploaded yet.", 409)
    # Never hand out a link to nothing: a file gone from storage is recorded
    # (red flag on its results) and the room says so instead of a broken image.
    if not photo_jobs.check_still_stored(db, photo, storage, found_by="view"):
        db.commit()
        raise PhotoError(photo_jobs.MISSING_MESSAGE, 410)
    link = storage.presign_get(photo.storage_key)
    audit.record(
        db, "photo.viewed", actor_id=user.id, entity_type="evidence_photo",
        entity_id=photo.id, ip=ip, details={"pu_code": photo.polling_unit.full_code},
    )
    db.commit()
    return link
