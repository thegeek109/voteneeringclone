"""Background work on a stored EC8A photo, and what the agent's phone sees.

photo.verify  read the stored file, check its SHA-256 and that it is a real
              JPEG; then queue photo.ocr.
photo.ocr     read the figures with the OCR provider into extracted_results.

Both only read the photo; the original is never modified. Both are safe to
run twice: a repeat finds the work already done and does nothing.
"""

import hashlib
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, selectinload

from app.models.election import Election, ElectionParty
from app.models.evidence import EvidencePhoto, PhotoStatus
from app.models.jobs import Job, JobStatus
from app.models.ocr import ExtractedResult
from app.services import audit, jobs, results
from app.services.checks import suggest_readings
from app.services.elections import settings_of
from app.services.jpeg import NotJpeg, inspect_jpeg
from app.services.ocr import OcrError, OcrProvider, get_ocr_provider, to_screen
from app.services.storage import StorageAdapter, get_storage

VERIFY = "photo.verify"
OCR = "photo.ocr"
SWEEP = "photo.sweep"
# How often the worker checks that every stored photo's file is still there.
SWEEP_EVERY = timedelta(minutes=15)
MISSING_MESSAGE = "Photo file missing from storage."
# A photo in one of these states had its file in storage at some point.
_HELD = (PhotoStatus.STORED, PhotoStatus.HASH_MISMATCH, PhotoStatus.NOT_JPEG)


def verify_key(photo_id: uuid.UUID) -> str:
    return f"{VERIFY}:{photo_id}"


def ocr_key(photo_id: uuid.UUID) -> str:
    return f"{OCR}:{photo_id}"


@dataclass
class JobContext:
    storage: StorageAdapter
    ocr: OcrProvider


def default_context() -> JobContext:
    return JobContext(storage=get_storage(), ocr=get_ocr_provider())


def queue_verify(db: Session, photo_id: uuid.UUID) -> None:
    """Called when the upload is confirmed, in the same transaction."""
    jobs.enqueue(db, VERIFY, {"photo_id": str(photo_id)}, dedupe_key=verify_key(photo_id))


def _photo_id(payload: dict[str, Any]) -> uuid.UUID:
    try:
        return uuid.UUID(str(payload["photo_id"]))
    except (KeyError, ValueError):
        raise jobs.PermanentJobError("The job has no valid photo_id.") from None


# --- A stored file that is no longer there ----------------------------------------------


def mark_missing(db: Session, photo: EvidencePhoto, *, found_by: str) -> bool:
    """The file of a stored photo is gone: record it (audited) and re-check every
    result sent with it, which gives each a PHOTO_FILE_MISSING red flag.
    The caller holds the row lock and commits. False if already recorded."""
    if photo.status not in _HELD:
        return False
    previous = photo.status.value
    photo.status = PhotoStatus.MISSING
    audit.record(
        db, "photo.missing", actor_id=None, entity_type="evidence_photo", entity_id=photo.id,
        details={"storage_key": photo.storage_key, "previous_status": previous,
                 "found_by": found_by},
    )
    results.queue_rechecks_for_photo(
        db, photo.id, f"photo.missing:{datetime.now(timezone.utc).isoformat()}"
    )
    return True


def _locked(db: Session, photo_id: uuid.UUID) -> EvidencePhoto | None:
    return db.scalar(select(EvidencePhoto).where(EvidencePhoto.id == photo_id).with_for_update())


def check_still_stored(
    db: Session, photo: EvidencePhoto, storage: StorageAdapter, *, found_by: str
) -> bool:
    """True if the photo's file is in storage; otherwise marks it missing (the
    caller commits) and returns False."""
    if photo.status == PhotoStatus.MISSING:
        return False
    if photo.status not in _HELD or storage.head(photo.storage_key) is not None:
        return True
    locked = _locked(db, photo.id)
    if locked is not None:
        mark_missing(db, locked, found_by=found_by)
    return False


# Photos looked at per sweep job. Each batch is its own short job: the next
# batch is queued behind whatever else is waiting, so the sweep never holds a
# worker for long, and other jobs (OCR, verification) run between batches.
SWEEP_BATCH = 200
# The three kinds of photo, in sweep order: EC8A, collation sheets, incidents.
SWEEP_TABLES = ("ec8a", "collation", "incident")


def _sweep_ec8a(db: Session, storage: StorageAdapter, *, after: uuid.UUID | None,
                limit: int) -> uuid.UUID | None:
    query = (select(EvidencePhoto.id, EvidencePhoto.storage_key, EvidencePhoto.status)
             .where(EvidencePhoto.status.in_([*_HELD, PhotoStatus.MISSING]))
             .order_by(EvidencePhoto.id).limit(limit))
    if after is not None:
        query = query.where(EvidencePhoto.id > after)
    rows = db.execute(query).all()
    for n, (photo_id, key, status) in enumerate(rows, 1):
        if n % 50 == 0:
            jobs.renew_lease()  # storage can be slow; keep the job
        there = storage.head(key) is not None
        if status == PhotoStatus.MISSING and there:
            photo = _locked(db, photo_id)
            # Back again (e.g. restored from a backup): verify it from scratch.
            photo.status = PhotoStatus.STORED
            photo.sha256_verified = None
            audit.record(db, "photo.restored", actor_id=None, entity_type="evidence_photo",
                         entity_id=photo_id, details={"storage_key": key})
            jobs.enqueue(db, VERIFY, {"photo_id": str(photo_id)},
                         dedupe_key=f"{verify_key(photo_id)}:restored:"
                                    f"{datetime.now(timezone.utc).isoformat()}")
        elif status != PhotoStatus.MISSING and not there:
            photo = _locked(db, photo_id)
            if photo is not None:
                mark_missing(db, photo, found_by="sweep")
    return rows[-1][0] if len(rows) == limit else None


def sweep_photos(db: Session, payload: dict[str, Any], ctx: "JobContext") -> None:
    """One batch of the sweep: is each photo that should have a file still in
    storage? Gone ones are marked missing (red flag on their results); one
    that is back is checked again. Then the next batch is queued (EC8A
    photos, then the ward and LGA collation sheets' photos (spec item 12),
    then the photos sent with incident reports) until all are done."""
    from app.services import collation, incidents

    table = payload.get("table", SWEEP_TABLES[0])
    if table not in SWEEP_TABLES:
        raise jobs.PermanentJobError(f"Unknown sweep table {table!r}.")
    after = uuid.UUID(payload["after"]) if payload.get("after") else None
    run = payload.get("run") or "once"
    if table == "ec8a":
        last = _sweep_ec8a(db, ctx.storage, after=after, limit=SWEEP_BATCH)
    elif table == "collation":
        last = collation.sweep_photos(db, ctx.storage, after=after, limit=SWEEP_BATCH)
    else:
        last = incidents.sweep_photos(db, ctx.storage, after=after, limit=SWEEP_BATCH)
    if last is not None:
        nxt = {"table": table, "after": str(last), "run": run}
    elif SWEEP_TABLES.index(table) + 1 < len(SWEEP_TABLES):
        nxt = {"table": SWEEP_TABLES[SWEEP_TABLES.index(table) + 1], "after": None, "run": run}
    else:
        return  # the whole sweep is done
    # Committed with this batch's work; runs after whatever is already waiting.
    jobs.enqueue(db, SWEEP, nxt, dedupe_key=f"{SWEEP}:{run}:{nxt['table']}:{nxt['after'] or 'start'}")


def sweep_key(now: datetime) -> str:
    slot = int(now.timestamp() // SWEEP_EVERY.total_seconds())
    return f"{SWEEP}:{slot}"


def schedule_sweep(db: Session, now: datetime | None = None) -> None:
    """Queue this period's sweep (once, however many workers ask), unless the
    last one is still going through its batches. The caller commits."""
    going = db.scalar(select(Job.id).where(
        Job.kind == SWEEP, Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING])).limit(1))
    if going is not None:
        return
    key = sweep_key(now or datetime.now(timezone.utc))
    jobs.enqueue(db, SWEEP, {"table": SWEEP_TABLES[0], "after": None, "run": key}, dedupe_key=key)


# --- photo.verify ------------------------------------------------------------------


def verify_photo(db: Session, payload: dict[str, Any], ctx: JobContext) -> None:
    photo_id = _photo_id(payload)
    photo = db.scalar(
        select(EvidencePhoto).where(EvidencePhoto.id == photo_id).with_for_update()
    )
    if photo is None:
        raise jobs.PermanentJobError("Photo not found.")
    if photo.status == PhotoStatus.AWAITING_UPLOAD:
        raise jobs.PermanentJobError("The photo has not been uploaded.")
    if photo.sha256_verified is not None or photo.status != PhotoStatus.STORED:
        return  # already checked by an earlier run

    if ctx.storage.head(photo.storage_key) is None:
        mark_missing(db, photo, found_by="verify")
        return
    data = ctx.storage.read(photo.storage_key)  # a storage error is retried
    actual = hashlib.sha256(data).hexdigest()
    if actual != photo.sha256 or len(data) != photo.size_bytes:
        photo.sha256_verified = False
        photo.status = PhotoStatus.HASH_MISMATCH
        audit.record(
            db, "photo.hash_mismatch", actor_id=None, entity_type="evidence_photo",
            entity_id=photo.id,
            details={"expected_sha256": photo.sha256, "stored_sha256": actual,
                     "expected_size": photo.size_bytes, "stored_size": len(data)},
        )
        results.queue_rechecks_for_photo(db, photo.id, VERIFY)
        return
    photo.sha256_verified = True
    try:
        info = inspect_jpeg(data)
    except NotJpeg as exc:
        photo.status = PhotoStatus.NOT_JPEG
        audit.record(
            db, "photo.not_jpeg", actor_id=None, entity_type="evidence_photo",
            entity_id=photo.id, details={"reason": str(exc)},
        )
        results.queue_rechecks_for_photo(db, photo.id, VERIFY)
        return
    audit.record(
        db, "photo.verified", actor_id=None, entity_type="evidence_photo", entity_id=photo.id,
        details={"sha256": actual, "width": info.width, "height": info.height},
    )
    jobs.enqueue(db, OCR, {"photo_id": str(photo.id)}, dedupe_key=ocr_key(photo.id))
    results.queue_rechecks_for_photo(db, photo.id, VERIFY)


# --- photo.ocr -----------------------------------------------------------------------


def read_photo(db: Session, payload: dict[str, Any], ctx: JobContext) -> None:
    photo_id = _photo_id(payload)
    photo = db.get(EvidencePhoto, photo_id)
    if photo is None:
        raise jobs.PermanentJobError("Photo not found.")
    if photo.status != PhotoStatus.STORED or photo.sha256_verified is not True:
        raise jobs.PermanentJobError("The photo has not passed its checks.")
    model, version = ctx.ocr.model, ctx.ocr.model_version
    done = db.scalar(
        select(ExtractedResult.id).where(
            ExtractedResult.photo_id == photo_id,
            ExtractedResult.model == model,
            ExtractedResult.model_version == version,
        )
    )
    if done is not None:
        return
    election = db.scalar(
        select(Election)
        .where(Election.id == photo.election_id)
        .options(selectinload(Election.election_parties).selectinload(ElectionParty.party))
    )
    ordered = sorted(election.election_parties, key=lambda ep: ep.ballot_order)
    ballot = [ep.party.party_code for ep in ordered]
    tracked = [ep.party.party_code for ep in ordered if ep.is_tracked]
    key, sha256 = photo.storage_key, photo.sha256
    election_id, pu_id = photo.election_id, photo.polling_unit_id
    # End the read transaction: the OCR call can be slow.
    db.rollback()

    if ctx.storage.head(key) is None:
        photo = _locked(db, photo_id)
        if photo is not None:
            mark_missing(db, photo, found_by="ocr")
        return
    data = ctx.storage.read(key)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise jobs.PermanentJobError("The stored photo no longer matches its SHA-256.")
    started = time.monotonic()
    try:
        out = ctx.ocr.read(data, ballot=ballot)
    except OcrError as exc:
        if exc.rate_limited:
            # Slow down: this photo waits without using an attempt, and the
            # worker reads no other photo until the wait is over.
            raise jobs.Throttled(str(exc), exc.retry_after) from exc
        if exc.retryable:
            raise
        raise jobs.PermanentJobError(str(exc)) from exc
    duration_ms = round((time.monotonic() - started) * 1000)

    screen = to_screen(out, ballot=ballot, tracked=tracked)
    r = screen.reading
    suggestions = [
        {"key": s.key, "read": s.read, "suggested": s.suggested, "message": s.message}
        for s in suggest_readings(r)
    ]
    result_id = uuid.uuid4()
    inserted = db.scalar(
        pg_insert(ExtractedResult)
        .values(
            id=result_id,
            photo_id=photo_id,
            election_id=election_id,
            polling_unit_id=pu_id,
            model=model,
            model_version=version,
            raw=out.raw,
            # JSONB does not keep key order, so the screen order is stored too.
            figures={"fields": dict(r.figures.fields), "parties": dict(r.figures.parties),
                     "party_order": list(r.figures.parties)},
            table_total=r.table_total,
            party_words=dict(r.party_words),
            pu_code=r.pu_code,
            sn=screen.sn,
            title=r.title,
            unsure=sorted(r.unsure),
            alternatives={k: list(v) for k, v in r.alternatives.items()},
            suggestions=suggestions,
            duration_ms=duration_ms,
        )
        .on_conflict_do_nothing(constraint="uq_extracted_results_photo_model")
        .returning(ExtractedResult.id)
    )
    if inserted is None:
        return  # another run stored it first
    audit.record(
        db, "ocr.read", actor_id=None, entity_type="evidence_photo", entity_id=photo_id,
        details={"extracted_result_id": str(result_id), "model": model, "model_version": version,
                 "duration_ms": duration_ms, "unsure": len(r.unsure),
                 "suggestions": len(suggestions)},
    )
    # A result sent before OCR finished is checked again against the reading.
    results.queue_rechecks_for_photo(db, photo_id, f"{OCR}:{result_id}")


def _irev_handlers() -> dict:
    from app.services import irev

    return irev.HANDLERS


def _irev_fetch_handlers() -> dict:
    from app.services import irev_fetch

    return irev_fetch.HANDLERS


def _agent_list_handlers() -> dict:
    from app.services import agent_lists

    return agent_lists.HANDLERS


def _collation_handlers() -> dict:
    from app.services import collation

    return collation.HANDLERS


def _incident_handlers() -> dict:
    from app.services import incidents

    return incidents.HANDLERS


def _live_handlers() -> dict:
    from app.services import live_site

    return live_site.HANDLERS


def _trend_handlers() -> dict:
    from app.services import exec_trend

    return exec_trend.HANDLERS


def _sms_handlers() -> dict:
    from app.services import sms_messages

    return sms_messages.HANDLERS


HANDLERS = {VERIFY: verify_photo, OCR: read_photo, SWEEP: sweep_photos,
            results.RECHECK: results.recheck_version, **_irev_handlers(), **_irev_fetch_handlers(),
            **_agent_list_handlers(), **_collation_handlers(), **_incident_handlers(),
            **_sms_handlers(), **_live_handlers(), **_trend_handlers()}


# --- What the agent's phone sees ---------------------------------------------------------


@dataclass
class OcrState:
    photo: EvidencePhoto
    # not_uploaded | checking | reading | ready | failed | photo_problem
    state: str
    message: str
    manual_entry_allowed: bool
    manual_entry_from: datetime | None
    reading: ExtractedResult | None


MESSAGES = {
    "not_uploaded": "The photo has not arrived yet. Send it again.",
    "checking": "Photo received. Reading the figures…",
    "reading": "Photo received. Reading the figures…",
    "ready": "Figures read from the photo. Check every one against the sheet before you send.",
    "failed": "We could not read the figures from the photo. Type them from the sheet.",
    "photo_problem": "This photo did not arrive intact. Take the photo again and send it.",
}


def ocr_state(db: Session, photo: EvidencePhoto, *, now: datetime | None = None) -> OcrState:
    """Where OCR is for this photo, and whether the agent may type the figures.

    The agent may always type the figures once OCR has an answer, has failed,
    or has taken longer than the election's ocr_wait_seconds since the photo
    arrived. OCR can still finish later; any difference is flagged for review.
    """
    now = now or datetime.now(timezone.utc)
    wait = timedelta(seconds=settings_of(photo.election).ocr_wait_seconds)
    manual_from = photo.stored_at + wait if photo.stored_at else None
    reading = db.scalar(
        select(ExtractedResult)
        .where(ExtractedResult.photo_id == photo.id)
        .order_by(ExtractedResult.created_at.desc())
        .limit(1)
    )
    if photo.status == PhotoStatus.AWAITING_UPLOAD:
        state = "not_uploaded"
    elif photo.status in (PhotoStatus.HASH_MISMATCH, PhotoStatus.NOT_JPEG, PhotoStatus.MISSING):
        state = "photo_problem"
    elif reading is not None:
        state = "ready"
    else:
        statuses = dict(
            db.execute(
                select(Job.dedupe_key, Job.status).where(
                    Job.dedupe_key.in_([verify_key(photo.id), ocr_key(photo.id)])
                )
            ).all()
        )
        if JobStatus.FAILED in statuses.values():
            state = "failed"
        elif photo.sha256_verified:
            state = "reading"
        else:
            state = "checking"
    allowed = state in ("ready", "failed", "photo_problem") or (
        manual_from is not None and now >= manual_from
    )
    return OcrState(photo, state, MESSAGES[state], allowed, manual_from, reading)
