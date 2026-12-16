"""Background jobs, kept in Postgres (no Redis).

A worker claims a job with FOR UPDATE SKIP LOCKED and holds it for a lease.
If the worker dies, the lease runs out and another worker takes the job.
``dedupe_key`` is unique, so queuing the same work twice makes one job.
"""

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.auth import _enum


class JobStatus(str, Enum):
    QUEUED = "queued"  # waiting, or waiting to retry after run_after
    RUNNING = "running"  # claimed by a worker until locked_until
    DONE = "done"
    FAILED = "failed"  # out of attempts, or an error retrying cannot fix


class Job(Base):
    __tablename__ = "jobs"

    __table_args__ = (
        CheckConstraint("attempts >= 0", name="ck_jobs_attempts_not_negative"),
        CheckConstraint("max_attempts >= 1", name="ck_jobs_max_attempts_positive"),
        CheckConstraint(
            "(status = 'running') = (locked_by IS NOT NULL AND locked_until IS NOT NULL)",
            name="ck_jobs_running_is_locked",
        ),
        # The claim query: queued jobs that are due, and running jobs whose
        # lease ran out.
        Index("ix_jobs_due", "status", "run_after"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    kind: Mapped[str] = mapped_column(String(50), nullable=False)
    # e.g. "photo.verify:<photo id>". The same work queued again is ignored.
    dedupe_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb"), nullable=False
    )
    status: Mapped[JobStatus] = mapped_column(
        _enum(JobStatus, "job_status_enum"),
        nullable=False,
        default=JobStatus.QUEUED,
        server_default=JobStatus.QUEUED.value,
    )
    # Attempts started so far (a worker that died mid-attempt counts).
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    locked_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
