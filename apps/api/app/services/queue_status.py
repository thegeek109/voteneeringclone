"""How the background job queue is keeping up (spec: the room must see when
photos are not being read in time).

``queue_status`` answers: jobs waiting (due now), the longest wait, OCR's own
backlog, when a job last finished, and whether the queue is "behind" with a
plain-words reason. Shown to admins in the room and in /ready.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.jobs import Job, JobStatus

OCR_KIND = "photo.ocr"
# OCR is behind when a photo has waited this long to be read.
OCR_BEHIND_AFTER = timedelta(minutes=5)
# The worker looks stopped when jobs are waiting and none finished this long.
STALLED_AFTER = timedelta(minutes=5)


@dataclass(frozen=True)
class QueueStatus:
    waiting: int  # due now, not yet started
    running: int
    oldest_wait_seconds: int | None  # the job waiting longest
    ocr_waiting: int
    ocr_oldest_wait_seconds: int | None
    last_finished_at: datetime | None
    behind: bool
    message: str  # one line for people


def _minutes(seconds: float) -> str:
    m = int(seconds // 60)
    if m < 1:
        return "under a minute"
    if m < 120:
        return f"{m} minute{'s' if m != 1 else ''}"
    return f"{m // 60} hours"


def queue_status(db: Session, *, now: datetime | None = None) -> QueueStatus:
    now = now or datetime.now(timezone.utc)
    due = (Job.status == JobStatus.QUEUED) & (Job.run_after <= now)
    waiting, oldest = db.execute(select(func.count(), func.min(Job.run_after)).where(due)).one()
    ocr_waiting, ocr_oldest = db.execute(
        select(func.count(), func.min(Job.run_after)).where(due, Job.kind == OCR_KIND)).one()
    running = db.scalar(select(func.count()).where(Job.status == JobStatus.RUNNING))
    last = db.scalar(select(Job.finished_at).where(Job.status == JobStatus.DONE)
                     .order_by(Job.finished_at.desc()).limit(1))

    def age(t: datetime | None) -> int | None:
        return None if t is None else max(int((now - t).total_seconds()), 0)

    oldest_s, ocr_s = age(oldest), age(ocr_oldest)
    reasons = []
    if waiting and (last is None or now - last > STALLED_AFTER) and oldest_s is not None \
            and oldest_s > STALLED_AFTER.total_seconds():
        since = "for " + _minutes((now - last).total_seconds()) if last else "yet"
        reasons.append(f"No background job has finished {since} while {waiting} are waiting. "
                       "The worker may have stopped: check the API service.")
    if ocr_s is not None and ocr_s > OCR_BEHIND_AFTER.total_seconds():
        reasons.append(f"Photo reading (OCR) is falling behind: {ocr_waiting} photo"
                       f"{'s' if ocr_waiting != 1 else ''} waiting, the oldest for {_minutes(ocr_s)}. "
                       "Agents can still type the figures by hand.")
    if reasons:
        message = " ".join(reasons)
    elif waiting:
        message = f"Background jobs: {waiting} waiting, the oldest for {_minutes(oldest_s or 0)}."
    else:
        message = "Background jobs: none waiting."
    return QueueStatus(waiting, running, oldest_s, ocr_waiting, ocr_s, last, bool(reasons), message)
