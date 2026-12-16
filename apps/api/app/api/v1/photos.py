"""EC8A photos: agents register and confirm their own; staff view them in scope.

Also the local development store's signed upload and view links, which stand
in for R2 presigned URLs while STORAGE_PROVIDER=local.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import AwareDatetime, BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_db, require_pu_agent, require_room
from app.api.v1.elections import require_agent_election, require_pu_votes
from app.core.config import settings
from app.models.auth import User
from app.models.evidence import EvidencePhoto
from app.services import photo_jobs
from app.services import photos as photo_service
from app.services import sheet_warnings
from app.services.storage import LocalStorage, StorageAdapter, StorageError, get_storage

router = APIRouter(tags=["Photos"])


def storage() -> StorageAdapter:
    return get_storage()


class PhotoIn(BaseModel):
    election_id: uuid.UUID = Field(description="The election (form) this photo is for.")
    client_id: uuid.UUID = Field(description="Made on the phone; the same for every retry.")
    pu_code: str = Field(min_length=1, max_length=20)
    sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    size: int = Field(gt=0)
    content_type: str = Field(max_length=50)
    captured_at: AwareDatetime
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    gps_accuracy_m: float | None = Field(None, ge=0)
    # Only when the camera's original was over the election's photo_max_bytes
    # and the phone shrank it: the original's size and SHA-256.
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


class PhotoOut(BaseModel):
    id: uuid.UUID
    client_id: uuid.UUID
    status: str
    sha256: str
    size: int
    shrunk: bool
    captured_at: datetime
    stored_at: datetime | None
    # Where to send the bytes; null once the photo is stored.
    upload: UploadOut | None = None

    @classmethod
    def of(cls, photo: EvidencePhoto, upload=None) -> "PhotoOut":
        return cls(
            id=photo.id,
            client_id=photo.client_id,
            status=photo.status.value,
            sha256=photo.sha256,
            size=photo.size_bytes,
            shrunk=photo.shrunk,
            captured_at=photo.captured_at,
            stored_at=photo.stored_at,
            upload=UploadOut(**upload.__dict__) if upload else None,
        )


class ViewOut(BaseModel):
    url: str
    expires_at: datetime


def _fail(exc: photo_service.PhotoError | StorageError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


# --- Agent ------------------------------------------------------------------------


@router.post("/me/photos", response_model=PhotoOut, status_code=status.HTTP_201_CREATED)
def register_photo(
    body: PhotoIn,
    request: Request,
    response: Response,
    user: User = Depends(require_pu_agent),
    db: Session = Depends(get_db),
    store: StorageAdapter = Depends(storage),
):
    """Register a photo before uploading it. Repeating the same request
    returns the same photo (200) and, if it is not stored yet, a fresh link."""
    # Accepted at any time from the election date on: a phone may only reach
    # a network days later, and the photo is evidence either way.
    election = require_agent_election(db, body.election_id)
    require_pu_votes(db, election, body.pu_code.strip())
    try:
        result = photo_service.register_photo(
            db, user, election,
            photo_service.PhotoRegistration(**body.model_dump(exclude={"election_id"})), store,
            ip=client_ip(request),
        )
    except photo_service.PhotoError as exc:
        raise _fail(exc) from None
    if not result.created:
        response.status_code = status.HTTP_200_OK
    return PhotoOut.of(result.photo, result.upload)


@router.post("/me/photos/{photo_id}/uploaded", response_model=PhotoOut)
def photo_uploaded(
    photo_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_pu_agent),
    db: Session = Depends(get_db),
    store: StorageAdapter = Depends(storage),
):
    """The upload finished. Safe to repeat."""
    try:
        photo = photo_service.confirm_uploaded(db, user, photo_id, store, ip=client_ip(request))
    except photo_service.PhotoError as exc:
        raise _fail(exc) from None
    return PhotoOut.of(photo)


class OcrSuggestionOut(BaseModel):
    key: str
    read: int
    suggested: int
    message: str


class OcrPartyOut(BaseModel):
    code: str
    value: int | None


class OcrReadingOut(BaseModel):
    """What OCR read. Never the agent's figures: the agent checks and confirms
    every value on the phone."""

    model: str
    model_version: str
    # The eight fields by key, and the party rows in screen order (tracked
    # parties in ballot order, then OTHERS). null = not read.
    fields: dict[str, int | None]
    parties: list[OcrPartyOut]
    table_total: int | None
    party_words: dict[str, str]
    pu_code: str | None
    sn: str | None
    unsure: list[str]
    alternatives: dict[str, list[int]]
    suggestions: list[OcrSuggestionOut]
    read_at: datetime


class SheetLookOut(BaseModel):
    """The photo's sheet is not the one it is being sent as (spec 8.23): the
    phone warns before Send. Never a reason to refuse anything."""

    codes: list[str]
    looks_like: list[str]
    sent_as: str | None
    sheet_pu_code: str | None
    unsure: bool
    message: str


class OcrStateOut(BaseModel):
    photo_id: uuid.UUID
    # not_uploaded | checking | reading | ready | failed | photo_problem
    state: str
    message: str
    # True once OCR has answered or failed, or ocr_wait_seconds have passed
    # since the photo arrived: the agent may then type the figures by hand.
    manual_entry_allowed: bool
    manual_entry_from: datetime | None
    reading: OcrReadingOut | None
    # Set only when the reading's header names another election or polling unit.
    sheet: SheetLookOut | None = None


@router.get("/me/photos/{photo_id}/ocr", response_model=OcrStateOut)
def photo_ocr(
    photo_id: uuid.UUID,
    user: User = Depends(require_pu_agent),
    db: Session = Depends(get_db),
):
    """Poll after confirming the upload: the OCR reading when it is ready,
    and whether the agent may type the figures by hand."""
    try:
        photo = photo_service.own_photo(db, user, photo_id)
    except photo_service.PhotoError as exc:
        raise _fail(exc) from None
    s = photo_jobs.ocr_state(db, photo)
    r = s.reading
    look = sheet_warnings.sheet_look(db, photo) if r is not None else None
    return OcrStateOut(
        sheet=SheetLookOut(codes=list(look.codes), looks_like=list(look.looks_like), sent_as=look.sent_as,
                           sheet_pu_code=look.sheet_pu_code, unsure=look.unsure, message=look.message)
        if look else None,
        photo_id=photo.id,
        state=s.state,
        message=s.message,
        manual_entry_allowed=s.manual_entry_allowed,
        manual_entry_from=s.manual_entry_from,
        reading=None if r is None else OcrReadingOut(
            model=r.model, model_version=r.model_version, fields=r.figures["fields"],
            parties=[OcrPartyOut(code=c, value=r.figures["parties"][c])
                     for c in r.figures["party_order"]],
            table_total=r.table_total, party_words=r.party_words, pu_code=r.pu_code,
            sn=r.sn, unsure=r.unsure, alternatives=r.alternatives,
            suggestions=[OcrSuggestionOut(**x) for x in r.suggestions], read_at=r.created_at,
        ),
    )


# --- Staff ------------------------------------------------------------------------


@router.get("/photos/{photo_id}/view", response_model=ViewOut)
def view_photo(
    photo_id: uuid.UUID,
    request: Request,
    # The legal team sees agents' original photos as evidence (whole state).
    user: User = Depends(require_room),
    db: Session = Depends(get_db),
    store: StorageAdapter = Depends(storage),
):
    """A link to the original photo, valid for a few minutes. Audited."""
    try:
        link = photo_service.view_link(db, user, photo_id, store, ip=client_ip(request))
    except photo_service.PhotoError as exc:
        raise _fail(exc) from None
    return ViewOut(url=link.url, expires_at=link.expires_at)


# --- Local development store (stands in for R2) -----------------------------------


def local_store() -> LocalStorage:
    """Only exists while STORAGE_PROVIDER=local."""
    if settings.storage_provider != "local":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    store = get_storage()
    assert isinstance(store, LocalStorage)
    return store


@router.put("/dev-storage/upload", include_in_schema=False)
async def dev_storage_upload(
    request: Request, token: str = Query(), store: LocalStorage = Depends(local_store)
):
    try:
        claims = store.verify(token, "put")
        # Read at most one byte more than registered, so a huge body is cut off.
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > claims["n"]:
                break
        store.accept_upload(claims, request.headers.get("content-type"), bytes(data))
    except StorageError as exc:
        raise _fail(exc) from None
    return Response(status_code=status.HTTP_200_OK)


@router.get("/dev-storage/object", include_in_schema=False)
def dev_storage_object(token: str = Query(), store: LocalStorage = Depends(local_store)):
    try:
        claims = store.verify(token, "get")
        if store.head(claims["k"]) is None:
            raise StorageError("Not found.", 404)
        data = store.read(claims["k"])
    except StorageError as exc:
        raise _fail(exc) from None
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
