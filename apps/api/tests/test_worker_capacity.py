"""Worker capacity before 16 Jan (audit A1-A3): several jobs at once with no
job run twice, verification before OCR, an OCR rate limit slows the workers
instead of failing jobs, the photo sweep runs in batches, and the queue's
state is visible (needs TEST_DATABASE_URL)."""

import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.models.agents import AuditLog
from app.models.jobs import Job, JobStatus
from app.services import audit, jobs, photo_jobs
from app.services.ocr import FakeOcrProvider
from app.services.queue_status import queue_status
from app.services.storage import get_storage
from app.worker import Worker

T0 = datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc)


def sessions():
    from app.db.session import SessionLocal

    return SessionLocal()


def add(db, key, *, kind="test", run_after=T0, max_attempts=3):
    jobs.enqueue(db, kind, {"key": key}, dedupe_key=key, run_after=run_after, max_attempts=max_attempts)
    db.commit()


def get(db, key) -> Job:
    db.expire_all()
    return db.scalar(select(Job).where(Job.dedupe_key == key))


def done_count(db, key) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.action == "test.job", AuditLog.entity_id == key))


# --- Priority ---------------------------------------------------------------------------------


def test_verification_is_claimed_before_ocr_and_the_sweep_last(db):
    add(db, "sweep", kind="photo.sweep", run_after=T0 - timedelta(hours=2))
    add(db, "ocr-old", kind="photo.ocr", run_after=T0 - timedelta(hours=1))
    add(db, "other", kind="sms.send", run_after=T0 - timedelta(minutes=30))
    add(db, "verify-new", kind="photo.verify", run_after=T0)
    add(db, "recheck", kind="result.recheck", run_after=T0)
    order = []
    with sessions() as s:
        while (c := jobs.claim(s, "w", now=T0 + timedelta(seconds=1))) is not None:
            order.append(c.payload["key"])
    assert order == ["verify-new", "recheck", "other", "ocr-old", "sweep"]


# --- Several at once --------------------------------------------------------------------------


def test_several_jobs_run_at_once_and_none_runs_twice(db):
    for n in range(24):
        add(db, f"j{n}", run_after=None)
    lock = threading.Lock()
    running = {"now": 0, "most": 0}

    def slow(db_, payload, ctx):
        with lock:
            running["now"] += 1
            running["most"] = max(running["most"], running["now"])
        time.sleep(0.15)
        with lock:
            running["now"] -= 1
        audit.record(db_, "test.job", actor_id=None, entity_id=payload["key"])

    w = Worker(session_factory=sessions, handlers={"test": slow}, context=object(), worker_id="cap",
               poll_seconds=0.05, concurrency=4)
    started = time.monotonic()
    w.run(until_idle=True)
    took = time.monotonic() - started
    assert all(done_count(db, f"j{n}") == 1 for n in range(24))
    assert all(get(db, f"j{n}").status == JobStatus.DONE for n in range(24))
    assert running["most"] == 4
    assert took < 24 * 0.15 * 0.6  # well under one-at-a-time


def test_the_worker_pool_is_its_own_sized_to_the_concurrency():
    from app.db.session import engine, worker_sessions

    factory = worker_sessions(8)
    assert factory.kw["bind"] is not engine
    assert factory.kw["bind"].pool.size() == 9


# --- Leases -------------------------------------------------------------------------------------


def test_a_long_job_renews_its_lease_so_no_one_takes_it_over(db):
    add(db, "long", run_after=None)
    seen = {}

    def long_job(db_, payload, ctx):
        with sessions() as s:
            before = s.scalar(select(Job.locked_until).where(Job.dedupe_key == "long"))
        time.sleep(0.05)
        assert jobs.renew_lease() is True
        with sessions() as s:
            seen["after"] = s.scalar(select(Job.locked_until).where(Job.dedupe_key == "long"))
        seen["before"] = before
        audit.record(db_, "test.job", actor_id=None, entity_id=payload["key"])

    jobs.run_one(sessions, "w1", {"test": long_job}, None, lease=timedelta(seconds=30))
    assert seen["after"] > seen["before"]
    assert get(db, "long").status == JobStatus.DONE


def test_renewing_a_lease_another_worker_took_over_says_so(db):
    add(db, "lost", run_after=None)

    def lose_it(db_, payload, ctx):
        with sessions() as s:
            s.execute(Job.__table__.update().where(Job.dedupe_key == "lost").values(locked_by="someone-else"))
            s.commit()
        assert jobs.renew_lease() is False

    jobs.run_one(sessions, "w1", {"test": lose_it}, None)
    assert jobs.renew_lease() is True  # outside a job: nothing to renew


# --- Rate limits --------------------------------------------------------------------------------


def test_a_rate_limit_waits_without_using_an_attempt_and_pauses_that_kind(db):
    add(db, "ocr-1", kind="photo.ocr", run_after=None, max_attempts=1)
    add(db, "ocr-2", kind="photo.ocr", run_after=None, max_attempts=1)
    add(db, "verify", kind="photo.verify", run_after=None)
    calls = []

    def limited(db_, payload, ctx):
        calls.append(payload["key"])
        raise jobs.Throttled("The OCR service asked us to slow down (HTTP 429).", retry_after=45)

    def verify(db_, payload, ctx):
        calls.append(payload["key"])

    handlers = {"photo.ocr": limited, "photo.verify": verify}
    for _ in range(3):
        jobs.run_one(sessions, "w1", handlers, None)
    # The first OCR job waits 45 s; the second is not tried while paused; verify still runs.
    assert calls == ["verify", "ocr-1"]
    j = get(db, "ocr-1")
    assert (j.status, j.attempts) == (JobStatus.QUEUED, 0)  # not failed, even with max_attempts 1
    assert 40 <= (j.run_after - datetime.now(timezone.utc)).total_seconds() <= 46
    assert "slow down" in j.last_error
    assert get(db, "ocr-2").status == JobStatus.QUEUED and get(db, "ocr-2").attempts == 0
    assert "photo.ocr" in jobs.paused_kinds()


def test_429_and_529_from_a_vision_provider_mean_slow_down():
    from app.services.ocr_vision import _status_error

    class Exc(Exception):
        def __init__(self, code, headers):
            self.status_code = code
            self.response = SimpleNamespace(headers=headers)
            self.body = None

    e = _status_error(Exc(429, {"retry-after": "12"}))
    assert (e.rate_limited, e.retry_after, e.retryable) == (True, 12.0, True)
    assert _status_error(Exc(529, {})).rate_limited is True
    e = _status_error(Exc(503, {}))
    assert (e.rate_limited, e.retryable) == (False, True)


def test_the_ocr_timeout_is_about_30_seconds():
    from app.core.config import Settings

    assert Settings.model_fields["ocr_timeout_seconds"].default == 30.0
    assert Settings.model_fields["worker_concurrency"].default == 8


# --- The sweep in batches -----------------------------------------------------------------------


def test_the_sweep_runs_in_batches_with_other_jobs_between(db, monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "storage_local_dir", tmp_path)
    monkeypatch.setattr(settings, "storage_provider", "local")
    with sessions() as s:
        photo_jobs.schedule_sweep(s)
        s.commit()
    seen = []
    ctx = photo_jobs.JobContext(storage=get_storage(), ocr=FakeOcrProvider())
    handlers = {photo_jobs.SWEEP: lambda d, p, c: (seen.append(p["table"]), photo_jobs.sweep_photos(d, p, c))}
    while jobs.run_one(sessions, "w", handlers, ctx):
        pass
    # No photos: one short job per kind of photo, chained.
    assert seen == ["ec8a", "collation", "incident"]


def test_a_new_sweep_waits_until_the_last_one_has_finished(db):
    with sessions() as s:
        photo_jobs.schedule_sweep(s, T0)
        photo_jobs.schedule_sweep(s, T0 + photo_jobs.SWEEP_EVERY)  # the first is still queued
        s.commit()
        assert s.scalar(select(func.count()).select_from(Job).where(Job.kind == photo_jobs.SWEEP)) == 1


# --- The queue's state --------------------------------------------------------------------------


def test_queue_status_is_ok_when_keeping_up(db):
    now = datetime.now(timezone.utc)
    add(db, "a", run_after=now - timedelta(seconds=30))
    q = queue_status(db, now=now)
    assert (q.waiting, q.behind) == (1, False)
    assert q.message == "Background jobs: 1 waiting, the oldest for under a minute."


def test_queue_status_warns_when_ocr_falls_behind(db):
    now = datetime.now(timezone.utc)
    for n in range(3):
        add(db, f"ocr{n}", kind="photo.ocr", run_after=now - timedelta(minutes=7))
    add(db, "done", run_after=now - timedelta(minutes=8))
    with sessions() as s:
        s.execute(Job.__table__.update().where(Job.dedupe_key == "done")
                  .values(status="done", finished_at=now - timedelta(seconds=20)))
        s.commit()
    q = queue_status(db, now=now)
    assert q.behind
    assert q.message == ("Photo reading (OCR) is falling behind: 3 photos waiting, the oldest for 7 minutes. "
                         "Agents can still type the figures by hand.")


def test_queue_status_warns_when_no_job_has_finished_for_minutes(db):
    now = datetime.now(timezone.utc)
    add(db, "stuck", kind="result.recheck", run_after=now - timedelta(minutes=9))
    q = queue_status(db, now=now)
    assert q.behind
    assert q.message.startswith("No background job has finished yet while 1 are waiting.")


def test_ready_reports_the_queue_and_stays_200_when_behind(db, client):
    now = datetime.now(timezone.utc)
    add(db, "ocr", kind="photo.ocr", run_after=now - timedelta(minutes=10))
    r = client.get("/api/v1/ready")
    assert r.status_code == 200
    body = r.json()
    assert (body["status"], body["queue"], body["ocr_waiting"]) == ("ready", "behind", 1)
    assert "falling behind" in body["queue_message"]


def test_the_queue_line_is_for_admins_only(db, geo, make_user, client_as):
    lga = geo["31-12-02-006"].ward.lga_id
    for role, code in (("admin", 200), ("super_admin", 200), ("coordinator", 403), ("legal", 403)):
        extra = {"scope_lga_id": lga} if role == "coordinator" else {}
        r = client_as(make_user(role, email=f"{role}-q@example.com", **extra)).get("/api/v1/system/queue")
        assert r.status_code == code, (role, r.text)
    body = client_as(make_user("admin", email="a2@example.com")).get("/api/v1/system/queue").json()
    assert set(body) >= {"waiting", "running", "oldest_wait_seconds", "ocr_waiting", "behind", "message"}
