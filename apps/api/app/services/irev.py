"""IReV documents and readings: INEC's EC8A images, our stored copies, and
the figures read from them (by the OCR model, or typed by staff).

There is no IReV fetching yet. Documents come from ``load-irev`` (a JSON
file with one image per polling unit), and are marked as test data.

Who may do what (checked here; the API also requires a signed-in account):
  - see comparisons and evidence: staff in scope, and the legal team;
  - read again, type figures, explain, escalate: admins and super admins,
    and coordinators within their scope. Never the legal team.
"""

import hashlib
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, selectinload

from app.models.auth import User, UserRole
from app.models.election import Election, ElectionParty
from app.models.geography import PollingUnit
from app.models.inec import IrevDocument, IrevDocumentStatus, IrevReading, IrevReadingSource
from app.services import audit, inec, jobs
from app.services.checks import TABLE_TOTAL, party_key
from app.services.ec8a import EC8A_FIELDS
from app.services.ocr import OcrError, to_screen
from app.services.pdf_photo import PdfPhotoError, photo_for_reading
from app.services.scope import can_see_polling_unit

READ = "irev.ocr"
FIELD_KEYS = tuple(f.key for f in EC8A_FIELDS)
MAX_FIGURE = 1_000_000
MAX_NOTE = 500
# Forms INEC publishes: photos (2026 elections), or one-page PDFs wrapping a
# photo (2023). Our copy is stored as found, never changed; a PDF is unwrapped
# only to be read (app/services/pdf_photo.py).
IMAGE_TYPES = {b"\xff\xd8\xff": ("image/jpeg", "jpg"), b"\x89PNG\r\n\x1a\n": ("image/png", "png"),
               b"%PDF-": ("application/pdf", "pdf")}
MAX_IMAGE_BYTES = 30_000_000
TEST_MODEL = "test data (load-irev)"


class IrevError(Exception):
    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- Who may do what ------------------------------------------------------------------


def may_view(user: User, pu: PollingUnit) -> bool:
    return user.is_legal or (user.is_staff and can_see_polling_unit(user, pu))


def may_act(user: User, pu: PollingUnit) -> bool:
    """Read again, type figures, explain, escalate."""
    if user.is_admin:
        return True
    return user.role == UserRole.COORDINATOR and can_see_polling_unit(user, pu)


def require_act(user: User, pu: PollingUnit) -> None:
    if not may_view(user, pu):
        raise IrevError("Polling unit not found.", 404)
    if not may_act(user, pu):
        raise IrevError("You cannot change the INEC comparison.", 403)


# --- Documents -----------------------------------------------------------------------


def image_type(data: bytes) -> tuple[str, str]:
    for magic, kind in IMAGE_TYPES.items():
        if data.startswith(magic):
            return kind
    raise IrevError("The IReV image must be a JPEG, PNG or PDF file.", 415)


def add_document(
    db: Session, storage, *, election: Election, pu: PollingUnit, image: bytes, source_url: str,
    found_at: datetime | None = None, inec_uploaded_at: datetime | None = None,
    is_test_data: bool, actor_id: uuid.UUID | None = None, refresh: bool = True,
) -> tuple[IrevDocument, bool]:
    """Store our copy of an IReV image and record it. The same image again is
    the same document. A different image for the unit supersedes the earlier
    one (both kept). Does not commit. Refreshes the comparison, unless a
    reading of it follows straight away (refresh=False; the reading refreshes)."""
    if not image or len(image) > MAX_IMAGE_BYTES:
        raise IrevError("The IReV image is empty or too large.")
    content_type, ext = image_type(image)
    if not source_url.strip():
        raise IrevError("Give the IReV address the image came from.")
    sha256 = hashlib.sha256(image).hexdigest()
    existing = db.scalar(
        select(IrevDocument).where(IrevDocument.election_id == election.id,
                                   IrevDocument.polling_unit_id == pu.id, IrevDocument.sha256 == sha256)
    )
    if existing is not None:
        return existing, False
    doc_id = uuid.uuid4()
    key = f"irev/{election.id}/{pu.full_code}/{doc_id}.{ext}"
    storage.put(key, image, content_type=content_type)
    for older in db.scalars(
        select(IrevDocument).where(IrevDocument.election_id == election.id,
                                   IrevDocument.polling_unit_id == pu.id,
                                   IrevDocument.status == IrevDocumentStatus.STORED)
    ):
        older.status = IrevDocumentStatus.SUPERSEDED
    document = IrevDocument(
        id=doc_id, election_id=election.id, polling_unit_id=pu.id, source_url=source_url.strip(),
        inec_uploaded_at=inec_uploaded_at, found_at=found_at or _now(), storage_key=key,
        sha256=sha256, size_bytes=len(image), content_type=content_type, is_test_data=is_test_data,
    )
    db.add(document)
    db.flush()
    audit.record(
        db, "irev.document_stored", actor_id=actor_id, entity_type="irev_document",
        entity_id=doc_id,
        details={"pu_code": pu.full_code, "election_id": str(election.id), "sha256": sha256,
                 "source_url": document.source_url, "is_test_data": is_test_data},
    )
    if refresh:
        inec.refresh(db, election.id, pu.id, because="irev.document_stored", actor_id=actor_id)
    return document, True


# --- Readings ------------------------------------------------------------------------


@dataclass(frozen=True)
class ReadingIn:
    fields: dict[str, Any]
    parties: dict[str, Any]
    table_total: Any = None
    sn: str | None = None
    unsure: tuple[str, ...] = ()
    note: str | None = None
    # Typed by hand: lines the person could not read on INEC's image (same
    # keys as unsure). Their value stays blank and the unit stays "IReV
    # image unclear"; every other line must be typed.
    cant_read: tuple[str, ...] = ()


def _figure(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_FIGURE:
        raise IrevError(f"Every figure must be a whole number from 0 to {MAX_FIGURE:,}, or blank.")
    return value


def _parties(election: Election) -> list[str]:
    from app.services.results import result_parties

    return result_parties(election)


def _clean_reading(election: Election, data: ReadingIn, *, complete: bool) -> dict[str, Any]:
    order = _parties(election)
    if set(data.fields) - set(FIELD_KEYS):
        raise IrevError("Unknown numbered field: " + ", ".join(sorted(set(data.fields) - set(FIELD_KEYS))))
    if set(data.parties) - set(order):
        raise IrevError("These parties are not on this election's list ("
                        + ", ".join(order) + "): " + ", ".join(sorted(set(data.parties) - set(order))))
    fields = {k: _figure(data.fields.get(k)) for k in FIELD_KEYS}
    parties = {c: _figure(data.parties.get(c)) for c in order}
    table_total = _figure(data.table_total)
    sn = (data.sn or "").strip() or None
    if sn is not None and len(sn) > 30:
        raise IrevError("The S/N is too long.")
    known = set(FIELD_KEYS) | {party_key(c) for c in order} | {TABLE_TOTAL, inec.SN}
    cant_read = set(data.cant_read)
    if cant_read - known:
        raise IrevError("Unknown lines marked can't read: " + ", ".join(sorted(cant_read - known)))
    if complete:
        values = {**fields, **{party_key(c): v for c, v in parties.items()}, TABLE_TOTAL: table_total,
                  inec.SN: sn}
        blank = {k for k, v in values.items() if v is None}
        if blank - cant_read:
            raise IrevError("Type every line exactly as INEC's image shows it, or mark it \"can't read\" "
                            f"({len(blank - cant_read)} left blank).")
        if cant_read - blank:
            raise IrevError("A line marked \"can't read\" must be left blank.")
    unsure = sorted(set(data.unsure))
    if set(unsure) - known:
        raise IrevError("Unknown unsure keys: " + ", ".join(sorted(set(unsure) - known)))
    note = (data.note or "").strip() or None
    if note is not None and len(note) > MAX_NOTE:
        raise IrevError(f"Keep the note under {MAX_NOTE} characters.")
    return {"figures": {"fields": fields, "parties": parties, "party_order": order},
            "table_total": table_total, "sn": sn, "unsure": unsure, "note": note,
            "cant_read": sorted(cant_read)}


def _add_reading(
    db: Session, document: IrevDocument, *, source: IrevReadingSource, clean: dict[str, Any],
    model: str | None = None, typed_by: User | None = None, raw: dict[str, Any] | None = None,
    is_test_data: bool, ip: str | None = None,
) -> IrevReading:
    # One at a time per document, so reading numbers never collide.
    db.execute(select(IrevDocument.id).where(IrevDocument.id == document.id).with_for_update())
    number = (db.scalar(
        select(func.max(IrevReading.reading_number)).where(IrevReading.document_id == document.id)
    ) or 0) + 1
    reading = IrevReading(
        id=uuid.uuid4(), document_id=document.id, election_id=document.election_id,
        polling_unit_id=document.polling_unit_id, reading_number=number, source=source,
        model=model, typed_by_id=typed_by.id if typed_by else None, figures=clean["figures"],
        table_total=clean["table_total"], sn=clean["sn"], unsure=clean["unsure"],
        raw=raw or {}, note=clean["note"], is_test_data=is_test_data,
    )
    db.add(reading)
    db.flush()
    actor = typed_by.id if typed_by else None
    audit.record(
        db, "irev.reading_added", actor_id=actor, entity_type="irev_document", entity_id=document.id,
        ip=ip,
        details={"reading_id": str(reading.id), "reading_number": number, "source": source.value,
                 "model": model, "unsure": clean["unsure"], "cant_read": clean.get("cant_read", []),
                 "is_test_data": is_test_data,
                 "pu_code": document.polling_unit.full_code},
    )
    inec.refresh(db, document.election_id, document.polling_unit_id,
                 because=f"irev.reading:{reading.id}", actor_id=actor)
    return reading


def add_loaded_reading(db: Session, document: IrevDocument, election: Election, data: ReadingIn,
                       *, model: str = TEST_MODEL) -> IrevReading:
    """A reading given in a load-irev file (test data). Does not commit."""
    clean = _clean_reading(election, data, complete=False)
    return _add_reading(db, document, source=IrevReadingSource.OCR, clean=clean, model=model,
                        is_test_data=True)


def type_figures(db: Session, user: User, document: IrevDocument, data: ReadingIn, *,
                 ip: str | None) -> IrevReading:
    """A member of staff types the figures from INEC's image. Every line is
    typed or marked "can't read"; what is typed is taken as sure. Commits."""
    require_act(user, document.polling_unit)
    election = db.get(Election, document.election_id)
    clean = _clean_reading(election, ReadingIn(data.fields, data.parties, data.table_total, data.sn,
                                               (), data.note, tuple(data.cant_read)), complete=True)
    reading = _add_reading(db, document, source=IrevReadingSource.TYPED, clean=clean, typed_by=user,
                           is_test_data=document.is_test_data, ip=ip)
    db.commit()
    return reading


# --- Read again (OCR job) ------------------------------------------------------------


def read_key(document_id: uuid.UUID, after: int) -> str:
    return f"{READ}:{document_id}:{after}"


def queue_read(db: Session, document: IrevDocument, *, actor_id: uuid.UUID | None,
               ip: str | None = None) -> str:
    """Queue the OCR model to read our stored copy again. Pressing twice
    before it runs queues it once. Does not commit."""
    after = db.scalar(
        select(func.max(IrevReading.reading_number)).where(IrevReading.document_id == document.id)
    ) or 0
    key = read_key(document.id, after)
    jobs.enqueue(db, READ, {"document_id": str(document.id), "after": after}, dedupe_key=key)
    audit.record(db, "irev.read_requested", actor_id=actor_id, entity_type="irev_document",
                 entity_id=document.id, ip=ip, details={"after_reading": after,
                                                         "pu_code": document.polling_unit.full_code})
    return key


def read_again(db: Session, user: User, document: IrevDocument, *, ip: str | None) -> str:
    require_act(user, document.polling_unit)
    if document.status != IrevDocumentStatus.STORED:
        raise IrevError("A newer IReV image replaced this one. Read the newer one.", 409)
    key = queue_read(db, document, actor_id=user.id, ip=ip)
    db.commit()
    return key


def read_document(db: Session, payload: dict[str, Any], ctx: Any) -> None:
    """Job irev.ocr: read our stored copy of an IReV image with the OCR model.
    Safe to run twice: a repeat finds a newer OCR reading and stops."""
    try:
        document_id = uuid.UUID(str(payload["document_id"]))
        after = int(payload.get("after", 0))
    except (KeyError, ValueError, TypeError):
        raise jobs.PermanentJobError("The job has no valid document_id.") from None
    document = db.get(IrevDocument, document_id)
    if document is None:
        raise jobs.PermanentJobError("IReV document not found.")
    done = db.scalar(
        select(IrevReading.id).where(IrevReading.document_id == document_id,
                                     IrevReading.reading_number > after,
                                     IrevReading.source == IrevReadingSource.OCR)
    )
    if done is not None:
        return
    election = db.scalar(
        select(Election).where(Election.id == document.election_id)
        .options(selectinload(Election.election_parties).selectinload(ElectionParty.party))
    )
    ordered = sorted(election.election_parties, key=lambda ep: ep.ballot_order)
    ballot = [ep.party.party_code for ep in ordered]
    tracked = [ep.party.party_code for ep in ordered if ep.is_tracked]
    key, sha256 = document.storage_key, document.sha256
    db.rollback()  # the OCR call can be slow

    data = ctx.storage.read(key)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise jobs.PermanentJobError("Our copy of the IReV image no longer matches its SHA-256.")
    try:
        # A PDF (IReV 2023) is read through the photo inside it; our copy stays the PDF.
        data = photo_for_reading(data)
    except PdfPhotoError as exc:
        raise jobs.PermanentJobError(f"Could not take the photo out of INEC's PDF: {exc}") from exc
    started = time.monotonic()
    try:
        out = ctx.ocr.read(data, ballot=ballot)
    except OcrError as exc:
        if exc.retryable:
            raise
        raise jobs.PermanentJobError(str(exc)) from exc
    duration_ms = round((time.monotonic() - started) * 1000)
    screen = to_screen(out, ballot=ballot, tracked=tracked)
    r = screen.reading
    document = db.get(IrevDocument, document_id)
    election = db.get(Election, document.election_id)
    # Only the compared values' doubts are kept (not words, header or title).
    known = {*FIELD_KEYS, TABLE_TOTAL, inec.SN} | {party_key(c) for c in r.figures.parties}
    unsure = set(r.unsure) | ({inec.SN} if inec.SN in out.unsure else set())
    clean = _clean_reading(election, ReadingIn(
        dict(r.figures.fields), dict(r.figures.parties), r.table_total, screen.sn,
        tuple(sorted(unsure & known)),
    ), complete=False)
    if db.scalar(
        select(IrevReading.id).where(IrevReading.document_id == document_id,
                                     IrevReading.reading_number > after,
                                     IrevReading.source == IrevReadingSource.OCR)
    ):
        return
    _add_reading(db, document, source=IrevReadingSource.OCR, clean=clean,
                 model=f"{ctx.ocr.model} {ctx.ocr.model_version}".strip(),
                 raw={"provider": out.raw, "duration_ms": duration_ms},
                 is_test_data=document.is_test_data)


HANDLERS = {READ: read_document}


# --- Loading test data (no IReV fetching yet) -----------------------------------------


@dataclass
class LoadSummary:
    documents_added: int = 0
    documents_found: int = 0
    readings_added: int = 0
    reads_queued: int = 0


def load_file(db: Session, storage, raw: dict[str, Any], *, base_dir, dry_run: bool) -> LoadSummary:
    """Load IReV images (and optionally readings) from a JSON file. Everything
    loaded is marked as test data. Commits unless dry_run.

    {"election_id": "<id>" (default: the current election),
     "units": [{"pu_code": "31-12-02-006", "image": "images/31-12-02-006.jpg",
                "source_url": "https://...", "inec_uploaded_at": "2027-02-06T16:10:00+01:00",
                "found_at": "...",
                "reading": {"fields": {...}, "parties": {...}, "table_total": 82,
                            "sn": "3606", "unsure": ["party:APC"]}}]}
    A unit without "reading" is queued for the OCR model.
    """
    from pathlib import Path

    from app.services.agents import find_pu
    from app.services.elections import current_election

    problems: list[str] = []
    election = None
    if raw.get("election_id"):
        try:
            election = db.get(Election, uuid.UUID(str(raw["election_id"])))
        except ValueError:
            election = None
        if election is None:
            raise IrevError(f"No election with id {raw['election_id']}.")
    else:
        election = current_election(db)
        if election is None:
            raise IrevError("No current election. Give election_id in the file.")
    units = raw.get("units")
    if not isinstance(units, list) or not units:
        raise IrevError('The file needs a "units" list.')

    def when(value: Any, where: str) -> datetime | None:
        if value in (None, ""):
            return None
        try:
            at = datetime.fromisoformat(str(value))
        except ValueError:
            problems.append(f"{where}: not a date and time: {value}")
            return None
        if at.tzinfo is None:
            problems.append(f"{where}: give a time zone, e.g. +01:00")
            return None
        return at

    prepared = []
    for i, unit in enumerate(units, 1):
        where = f"unit {i}"
        pu = find_pu(db, str(unit.get("pu_code") or ""))
        if pu is None:
            problems.append(f"{where}: polling unit {unit.get('pu_code')!r} is not on our list")
            continue
        where = f"{pu.full_code}"
        path = Path(base_dir) / str(unit.get("image") or "")
        if not unit.get("image") or not path.is_file():
            problems.append(f"{where}: image file not found: {unit.get('image')}")
            continue
        image = path.read_bytes()
        try:
            image_type(image)
        except IrevError as exc:
            problems.append(f"{where}: {exc.message}")
            continue
        reading = None
        if unit.get("reading") is not None:
            r = unit["reading"]
            reading = ReadingIn(dict(r.get("fields") or {}), dict(r.get("parties") or {}),
                                r.get("table_total"), r.get("sn"), tuple(r.get("unsure") or ()))
            try:
                _clean_reading(election, reading, complete=False)
            except IrevError as exc:
                problems.append(f"{where}: {exc.message}")
                continue
        prepared.append((pu, image, str(unit.get("source_url") or "https://irev.inec.gov.ng/ (test data)"),
                         when(unit.get("inec_uploaded_at"), where), when(unit.get("found_at"), where),
                         reading))
    if problems:
        raise IrevError("The file has problems:\n  - " + "\n  - ".join(problems))

    summary = LoadSummary()
    if dry_run:
        summary.documents_added = len(prepared)
        db.rollback()
        return summary
    for pu, image, url, uploaded, found, reading in prepared:
        document, created = add_document(
            db, storage, election=election, pu=pu, image=image, source_url=url, found_at=found,
            inec_uploaded_at=uploaded, is_test_data=True, refresh=reading is None,
        )
        if created:
            summary.documents_added += 1
        else:
            summary.documents_found += 1
        if reading is not None:
            latest = inec.latest_reading(db, document.id)
            same = latest is not None and _clean_reading(election, reading, complete=False) == {
                "figures": latest.figures, "table_total": latest.table_total, "sn": latest.sn,
                "unsure": latest.unsure, "note": latest.note, "cant_read": []}
            if not same:
                add_loaded_reading(db, document, election, reading)
                summary.readings_added += 1
        elif inec.latest_reading(db, document.id) is None:
            queue_read(db, document, actor_id=None)
            summary.reads_queued += 1
    db.commit()
    return summary
