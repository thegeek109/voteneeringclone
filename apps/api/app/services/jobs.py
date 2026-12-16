"""A job queue in Postgres.

- ``enqueue`` adds a job inside the caller's transaction, so the job exists
  exactly when the work that asked for it is committed. The same
  ``dedupe_key`` again is ignored.
- ``claim`` takes one due job with FOR UPDATE SKIP LOCKED, so two workers
  never take the same job, and holds it for a lease. A job whose worker died
  is taken again once its lease runs out.
- ``run_one`` runs the handler and marks the job done in the handler's own
  transaction, but only while this worker still holds the job. A worker that
  lost its lease cannot commit, so a repeat never double-processes.
- A failed attempt is retried after a growing wait (10 s, 20 s, 40 s, ... up
  to 10 min) until ``max_attempts``; then the job is ``failed``.
  ``PermanentJobError`` fails it at once.
- ``Throttled`` (e.g. the OCR provider answered "too many requests"): the job
  waits and is tried again without using up an attempt, and this process
  takes no more jobs of that kind until the wait is over, so the workers slow
  down instead of failing jobs.
- Jobs are claimed in priority order (``PRIORITY``), then oldest first: a
  photo's verification and result re-checks before OCR, the sweep last.
- A long job calls ``renew_lease()`` now and then so no other worker takes
  it over while it is still working.
"""

import contextvars
import logging
import threading
import time
import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, case, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.jobs import Job, JobStatus

log = logging.getLogger("app.jobs")

DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_LEASE = timedelta(minutes=5)
BACKOFF_FIRST = timedelta(seconds=10)
BACKOFF_MAX = timedelta(minutes=10)
WORKER_STOPPED = "The worker stopped during this attempt (lease ran out)."
# Lower runs first. A photo is confirmed stored (photo.verify) before any
# photo is read (photo.ocr); re-checks are quick and keep flags current.
PRIORITY: dict[str, int] = {
    "photo.verify": 0,
    "collation.verify": 0,
    "incident_photo.verify": 0,
    "result.recheck": 1,
    # The public live site's minute rebuild: a few seconds on one thread,
    # ahead of OCR so the site stays fresh while photos queue at the peak.
    "live.build": 4,
    "photo.ocr": 5,
    "photo.sweep": 9,
}
DEFAULT_PRIORITY = 3
THROTTLE_DEFAULT_SECONDS = 30.0
THROTTLE_MAX_SECONDS = 600.0


class PermanentJobError(Exception):
    """Retrying cannot help (e.g. the photo does not exist): fail the job now."""


class Throttled(Exception):
    """The service behind the job asks us to slow down (e.g. HTTP 429). The
    job is tried again after ``retry_after`` seconds without using an attempt,
    and this process takes no job of the same kind until then."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        wait = THROTTLE_DEFAULT_SECONDS if retry_after is None else float(retry_after)
        self.retry_after = min(max(wait, 1.0), THROTTLE_MAX_SECONDS)


# Kinds this process is holding back after a Throttled answer: kind -> monotonic time.
_paused: dict[str, float] = {}
_paused_lock = threading.Lock()


def pause_kind(kind: str, seconds: float) -> None:
    with _paused_lock:
        _paused[kind] = max(_paused.get(kind, 0.0), time.monotonic() + seconds)


def paused_kinds() -> set[str]:
    now = time.monotonic()
    with _paused_lock:
        for kind in [k for k, until in _paused.items() if until <= now]:
            del _paused[kind]
        return set(_paused)


def clear_pauses() -> None:
    with _paused_lock:
        _paused.clear()


@dataclass(frozen=True)
class Claimed:
    id: uuid.UUID
    kind: str
    payload: dict[str, Any]
    attempt: int
    worker_id: str


Handler = Callable[[Session, dict[str, Any], Any], None]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def backoff(attempt: int) -> timedelta:
    """Wait before the next try, after ``attempt`` tries have failed."""
    return min(BACKOFF_FIRST * (2 ** max(attempt - 1, 0)), BACKOFF_MAX)


def enqueue(
    db: Session,
    kind: str,
    payload: dict[str, Any],
    *,
    dedupe_key: str,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    run_after: datetime | None = None,
) -> None:
    """Queue a job in the current transaction (the caller commits)."""
    db.execute(
        pg_insert(Job)
        .values(
            id=uuid.uuid4(),
            kind=kind,
            dedupe_key=dedupe_key,
            payload=payload,
            status=JobStatus.QUEUED,
            attempts=0,
            max_attempts=max_attempts,
            run_after=run_after or _now(),
        )
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
    )


def claim(
    db: Session,
    worker_id: str,
    *,
    now: datetime | None = None,
    lease: timedelta = DEFAULT_LEASE,
    exclude_kinds: Collection[str] = (),
    only_kinds: Collection[str] | None = None,
) -> Claimed | None:
    """Take the next due job for this worker and commit, or return None.
    Highest priority first (``PRIORITY``), then the one due longest.
    ``only_kinds``: take only these kinds (a worker that runs some kinds only)."""
    while True:
        now = now or _now()
        query = (
            select(Job)
            .where(
                or_(
                    and_(Job.status == JobStatus.QUEUED, Job.run_after <= now),
                    and_(Job.status == JobStatus.RUNNING, Job.locked_until < now),
                )
            )
            .order_by(_priority(), Job.run_after, Job.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if exclude_kinds:
            query = query.where(Job.kind.not_in(list(exclude_kinds)))
        if only_kinds is not None:
            query = query.where(Job.kind.in_(list(only_kinds)))
        job = db.scalar(query)
        if job is None:
            db.commit()
            return None
        if job.status == JobStatus.RUNNING:
            # Its worker died or hung. That attempt counts.
            log.warning("job %s (%s): lease ran out, taking it again", job.id, job.kind)
            job.last_error = WORKER_STOPPED
            if job.attempts >= job.max_attempts:
                _release(job, JobStatus.FAILED, now)
                db.commit()
                continue
        job.status = JobStatus.RUNNING
        job.attempts += 1
        job.locked_by = worker_id
        job.locked_until = now + lease
        job.started_at = now
        claimed = Claimed(job.id, job.kind, dict(job.payload), job.attempts, worker_id)
        db.commit()
        return claimed


def _priority():
    return case(PRIORITY, value=Job.kind, else_=DEFAULT_PRIORITY)


def _release(job: Job, status: JobStatus, now: datetime) -> None:
    job.status = status
    job.locked_by = None
    job.locked_until = None
    if status in (JobStatus.DONE, JobStatus.FAILED):
        job.finished_at = now


def _still_mine(db: Session, claimed: Claimed) -> Job | None:
    """Lock the job row; return it only if this worker still holds this attempt."""
    job = db.scalar(select(Job).where(Job.id == claimed.id).with_for_update())
    if (
        job is None
        or job.status != JobStatus.RUNNING
        or job.locked_by != claimed.worker_id
        or job.attempts != claimed.attempt
    ):
        return None
    return job


def finish(db: Session, claimed: Claimed, *, now: datetime | None = None) -> bool:
    """Mark the job done and commit the handler's work with it.

    Returns False (and rolls everything back) if another worker took the job
    over, so its work is not committed twice.
    """
    job = _still_mine(db, claimed)
    if job is None:
        db.rollback()
        log.warning("job %s: lost the lease before finishing; its work was discarded", claimed.id)
        return False
    job.last_error = None
    _release(job, JobStatus.DONE, now or _now())
    db.commit()
    return True


def record_failure(
    db: Session, claimed: Claimed, exc: BaseException, *, now: datetime | None = None
) -> JobStatus | None:
    """After the handler's work was rolled back: retry later, or fail."""
    now = now or _now()
    job = _still_mine(db, claimed)
    if job is None:
        db.rollback()
        return None
    job.last_error = f"{type(exc).__name__}: {exc}"[:2000]
    if isinstance(exc, Throttled):
        # Not the job's fault: wait as asked, and give the attempt back.
        _release(job, JobStatus.QUEUED, now)
        job.attempts = max(job.attempts - 1, 0)
        job.run_after = now + timedelta(seconds=exc.retry_after)
    elif isinstance(exc, PermanentJobError) or job.attempts >= job.max_attempts:
        _release(job, JobStatus.FAILED, now)
    else:
        _release(job, JobStatus.QUEUED, now)
        job.run_after = now + backoff(job.attempts)
    status = job.status
    db.commit()
    return status


@dataclass(frozen=True)
class _Lease:
    session_factory: Callable[[], Session]
    claimed: Claimed
    lease: timedelta


_current_lease: contextvars.ContextVar[_Lease | None] = contextvars.ContextVar("job_lease", default=None)


def renew_lease() -> bool:
    """Called by a long handler now and then: hold the job for another full
    lease, in a separate short transaction. False if this worker no longer
    holds it (the handler should stop; its work will not be committed).
    Outside a worker (tests calling a handler directly) it does nothing."""
    held = _current_lease.get()
    if held is None:
        return True
    c = held.claimed
    with held.session_factory() as db:
        renewed = db.execute(
            update(Job)
            .where(Job.id == c.id, Job.status == JobStatus.RUNNING, Job.locked_by == c.worker_id,
                   Job.attempts == c.attempt)
            .values(locked_until=_now() + held.lease)
        ).rowcount
        db.commit()
    return bool(renewed)


def run_one(
    session_factory: Callable[[], Session],
    worker_id: str,
    handlers: Mapping[str, Handler],
    context: Any,
    *,
    now: datetime | None = None,
    lease: timedelta = DEFAULT_LEASE,
    only_kinds: Collection[str] | None = None,
) -> Claimed | None:
    """Claim and run one job. Returns the job it ran, or None if none was due."""
    with session_factory() as db:
        claimed = claim(db, worker_id, now=now, lease=lease, exclude_kinds=paused_kinds(),
                        only_kinds=only_kinds)
    if claimed is None:
        return None
    token = _current_lease.set(_Lease(session_factory, claimed, lease))
    with session_factory() as db:
        try:
            handler = handlers.get(claimed.kind)
            if handler is None:
                raise PermanentJobError(f"No handler for job kind {claimed.kind!r}.")
            handler(db, claimed.payload, context)
            finish(db, claimed, now=now)
        except Exception as exc:  # noqa: BLE001 - every failure is recorded on the job
            db.rollback()
            if isinstance(exc, Throttled):
                pause_kind(claimed.kind, exc.retry_after)
                log.warning("job %s (%s): asked to slow down; %s jobs wait %.0f s",
                            claimed.id, claimed.kind, claimed.kind, exc.retry_after)
            else:
                log.warning(
                    "job %s (%s) attempt %s failed: %s", claimed.id, claimed.kind, claimed.attempt,
                    type(exc).__name__,
                )
            try:
                record_failure(db, claimed, exc, now=now)
            except Exception:  # noqa: BLE001 - e.g. the database went away
                # The lease runs out and the job is taken again.
                db.rollback()
                log.exception("job %s: could not record the failure", claimed.id)
        finally:
            _current_lease.reset(token)
    return claimed
