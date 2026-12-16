from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_admin
from app.db.session import SessionLocal, engine
from app.models.auth import User
from app.services.queue_status import queue_status

router = APIRouter(tags=["System Health"])


# Liveness for uptime monitors and Render's health check: no database call,
# answers GET and HEAD (some monitors send HEAD).
@router.api_route("/health", methods=["GET", "HEAD"])
def health_check():
    return {
        "status": "healthy",
        "application": "Voteneering Situation Room API",
    }


# Readiness: also checks the database is reachable (503 if not). The job
# queue is reported too ("behind" in the body), but a slow queue is still
# ready (200): the API itself is working.
@router.api_route("/ready", methods=["GET", "HEAD"])
def readiness_check():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="Database connection unavailable.",
        )
    body = {"status": "ready", "database": "connected"}
    try:
        with SessionLocal() as db:
            q = queue_status(db)
        body.update(queue="behind" if q.behind else "ok", jobs_waiting=q.waiting,
                    oldest_wait_seconds=q.oldest_wait_seconds, ocr_waiting=q.ocr_waiting,
                    queue_message=q.message)
    except SQLAlchemyError:
        body["queue"] = "unknown"
    return body


class QueueOut(BaseModel):
    waiting: int
    running: int
    oldest_wait_seconds: int | None
    ocr_waiting: int
    ocr_oldest_wait_seconds: int | None
    last_finished_at: datetime | None
    behind: bool
    message: str


@router.get("/system/queue", response_model=QueueOut)
def system_queue(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    """The background job queue for the room's status line (admins and super
    admins): jobs waiting, the longest wait, and a plain-words warning when
    photo reading is falling behind or no job has finished for a while."""
    return QueueOut(**queue_status(db).__dict__)
