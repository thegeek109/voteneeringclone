"""The Postgres job queue: claiming, retries, duplicates, a worker crash, and
stopping cleanly (needs TEST_DATABASE_URL)."""

import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.models.agents import AuditLog
from app.models.jobs import Job, JobStatus
from app.services import audit, jobs
from app.worker import Worker

T0 = datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc)
LEASE = timedelta(minutes=5)


def sessions():
    from app.db.session import SessionLocal

    return SessionLocal()


def effects(db, key: str) -> int:
    """How many times a test handler's work was committed for ``key``."""
    db.expire_all()
    return db.scalar(
        select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "test.job", AuditLog.entity_id == key
        )
    )


def record_work(db, payload, ctx):
    audit.record(db, "test.job", actor_id=None, entity_id=payload["key"])


class Flaky:
    """Fails ``times`` times, then works."""

    def __init__(self, times: int, exc: type[Exception] = RuntimeError) -> None:
        self.times, self.exc, self.calls = times, exc, 0

    def __call__(self, db, payload, ctx):
        self.calls += 1
        if self.calls <= self.times:
            raise self.exc(f"failure {self.calls}")
        record_work(db, payload, ctx)


def add(db, key: str, *, kind: str = "test", run_after=T0, max_attempts=3) -> Job:
    jobs.enqueue(db, kind, {"key": key}, dedupe_key=key, run_after=run_after,
                 max_attempts=max_attempts)
    db.commit()
    return db.scalar(select(Job).where(Job.dedupe_key == key))


def job(db, key: str) -> Job:
    db.expire_all()
    return db.scalar(select(Job).where(Job.dedupe_key == key))


def worker(handler, worker_id="w1", **kw) -> Worker:
    return Worker(session_factory=sessions, handlers={"test": handler}, context=object(),
                  worker_id=worker_id, lease=LEASE, **kw)


# --- Queuing and claiming -------------------------------------------------------------


def test_the_same_work_queued_twice_is_one_job(db):
    add(db, "a")
    add(db, "a")
    assert db.scalar(select(func.count()).select_from(Job)) == 1


def test_claim_holds_the_job_for_a_lease(db):
    add(db, "a")
    claimed = jobs.claim(db, "w1", now=T0, lease=LEASE)
    assert (claimed.kind, claimed.payload, claimed.attempt) == ("test", {"key": "a"}, 1)
    row = job(db, "a")
    assert (row.status, row.locked_by, row.locked_until) == (JobStatus.RUNNING, "w1", T0 + LEASE)
    # Nothing else is due; the held job is not handed out again.
    assert jobs.claim(db, "w2", now=T0 + timedelta(minutes=4), lease=LEASE) is None


def test_a_job_is_not_claimed_before_it_is_due(db):
    add(db, "later", run_after=T0 + timedelta(minutes=1))
    assert jobs.claim(db, "w1", now=T0) is None
    assert jobs.claim(db, "w1", now=T0 + timedelta(minutes=1)).payload == {"key": "later"}


def test_two_workers_never_take_the_same_job(db):
    add(db, "a", run_after=T0)
    add(db, "b", run_after=T0 + timedelta(seconds=1))
    first = sessions()
    try:
        # Worker 1 is mid-claim: it holds job "a" locked in an open transaction.
        locked = first.scalar(select(Job).where(Job.dedupe_key == "a").with_for_update())
        assert locked is not None
        with sessions() as second:
            other = jobs.claim(second, "w2", now=T0 + timedelta(seconds=5))
        assert other.payload == {"key": "b"}  # skipped the locked job, did not wait
    finally:
        first.rollback()
        first.close()


def test_a_worker_for_some_kinds_takes_only_those(db):
    # The live site's builder runs as its own service: it never takes (and
    # fails) a photo job, and the main worker never takes a live build.
    add(db, "photo", kind="photo.verify", run_after=T0)
    add(db, "live", kind="live.build", run_after=T0 + timedelta(seconds=1))
    builder = Worker(session_factory=sessions, handlers={"live.build": record_work}, context=object(),
                     worker_id="live", lease=LEASE, only_kinds={"live.build"})
    assert builder.run_once(now=T0 + timedelta(seconds=5)).kind == "live.build"
    assert builder.run_once(now=T0 + timedelta(seconds=5)) is None
    assert job(db, "photo").status == JobStatus.QUEUED


def test_worker_only_and_skip_choose_the_job_kinds():
    from app.worker import HANDLERS, choose_handlers

    handlers, kinds = choose_handlers()
    assert kinds is None and set(handlers) == set(HANDLERS)
    handlers, kinds = choose_handlers(only="live.build")
    assert set(handlers) == kinds == {"live.build"}
    handlers, kinds = choose_handlers(skip="live.build")
    assert "live.build" not in handlers and "photo.verify" in handlers and kinds == set(handlers)
    handlers, _ = choose_handlers(skip="photo.")
    assert not any(k.startswith("photo.") for k in handlers)
    with pytest.raises(SystemExit):
        choose_handlers(only="no.such")


def test_work_and_done_are_committed_together(db):
    add(db, "a")
    ran = worker(record_work).run_once(now=T0)
    assert ran.payload == {"key": "a"}
    row = job(db, "a")
    assert (row.status, row.attempts, row.locked_by) == (JobStatus.DONE, 1, None)
    assert row.finished_at is not None
    assert effects(db, "a") == 1
    assert worker(record_work).run_once(now=T0 + timedelta(hours=1)) is None
    assert effects(db, "a") == 1


# --- Retries ------------------------------------------------------------------------------


def test_failures_are_retried_with_growing_waits_then_succeed(db):
    add(db, "a", max_attempts=3)
    handler = Flaky(2)
    w = worker(handler)

    w.run_once(now=T0)
    row = job(db, "a")
    assert (row.status, row.attempts) == (JobStatus.QUEUED, 1)
    assert row.run_after == T0 + timedelta(seconds=10)
    assert row.last_error == "RuntimeError: failure 1"
    assert effects(db, "a") == 0  # the failed attempt's work was rolled back

    assert w.run_once(now=T0 + timedelta(seconds=9)) is None  # not due yet
    w.run_once(now=T0 + timedelta(seconds=10))
    assert job(db, "a").run_after == T0 + timedelta(seconds=30)  # waited 20 s more

    w.run_once(now=T0 + timedelta(seconds=30))
    row = job(db, "a")
    assert (row.status, row.attempts, row.last_error) == (JobStatus.DONE, 3, None)
    assert effects(db, "a") == 1


def test_out_of_attempts_the_job_fails(db):
    add(db, "a", max_attempts=2)
    w = worker(Flaky(5))
    w.run_once(now=T0)
    w.run_once(now=T0 + timedelta(minutes=1))
    row = job(db, "a")
    assert (row.status, row.attempts) == (JobStatus.FAILED, 2)
    assert row.last_error == "RuntimeError: failure 2"
    assert w.run_once(now=T0 + timedelta(hours=1)) is None


def test_a_permanent_error_fails_at_once(db):
    add(db, "a", max_attempts=5)
    worker(Flaky(1, jobs.PermanentJobError)).run_once(now=T0)
    row = job(db, "a")
    assert (row.status, row.attempts) == (JobStatus.FAILED, 1)
    assert row.last_error.startswith("PermanentJobError")


def test_a_job_with_no_handler_fails(db):
    add(db, "a", kind="nobody-handles-this")
    worker(record_work).run_once(now=T0)
    row = job(db, "a")
    assert row.status == JobStatus.FAILED
    assert "No handler" in row.last_error


# --- A worker crash ---------------------------------------------------------------------------


def test_a_crashed_workers_job_is_taken_over_and_done_once(db):
    add(db, "a")
    # Worker 1 claims, starts the work, then dies before finishing.
    with sessions() as s:
        dead = jobs.claim(s, "w1", now=T0, lease=LEASE)

    w2 = worker(record_work, worker_id="w2")
    assert w2.run_once(now=T0 + timedelta(minutes=4)) is None  # lease still held
    ran = w2.run_once(now=T0 + LEASE + timedelta(seconds=1))
    assert ran.attempt == 2
    row = job(db, "a")
    assert (row.status, row.attempts) == (JobStatus.DONE, 2)
    assert effects(db, "a") == 1

    # Worker 1 was only hung, wakes up and tries to finish: refused, rolled back.
    with sessions() as s:
        record_work(s, dead.payload, None)
        assert jobs.finish(s, dead, now=T0 + timedelta(minutes=7)) is False
    assert effects(db, "a") == 1
    assert job(db, "a").status == JobStatus.DONE


def test_a_crash_on_the_last_attempt_fails_the_job(db):
    add(db, "a", max_attempts=1)
    with sessions() as s:
        jobs.claim(s, "w1", now=T0, lease=LEASE)
    assert worker(record_work, worker_id="w2").run_once(now=T0 + timedelta(minutes=6)) is None
    row = job(db, "a")
    assert row.status == JobStatus.FAILED
    assert row.last_error == jobs.WORKER_STOPPED
    assert effects(db, "a") == 0


def test_a_failure_after_losing_the_lease_does_not_touch_the_job(db):
    add(db, "a")
    with sessions() as s:
        dead = jobs.claim(s, "w1", now=T0, lease=LEASE)
    worker(record_work, worker_id="w2").run_once(now=T0 + timedelta(minutes=6))
    with sessions() as s:
        assert jobs.record_failure(s, dead, RuntimeError("late")) is None
    row = job(db, "a")
    assert (row.status, row.last_error) == (JobStatus.DONE, None)


# --- Stopping cleanly ------------------------------------------------------------------------


def test_the_worker_stops_cleanly_when_idle(db):
    w = worker(record_work, poll_seconds=0.05)
    thread = threading.Thread(target=w.run)
    thread.start()
    time.sleep(0.3)
    w.stop()
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_stop_finishes_the_job_in_hand_then_exits(db):
    add(db, "a", run_after=None)  # due now (real time: the worker uses the clock)
    add(db, "b", run_after=None)
    started = threading.Event()
    w = None

    def slow(db_, payload, ctx):
        started.set()
        w.stop()  # the stop signal arrives mid-job
        record_work(db_, payload, ctx)

    w = worker(slow, poll_seconds=0.05, concurrency=1)
    thread = threading.Thread(target=w.run)
    thread.start()
    thread.join(timeout=30)
    assert not thread.is_alive()
    assert started.is_set()
    statuses = sorted(j.status.value for j in db.scalars(select(Job)))
    assert statuses == ["done", "queued"]  # finished one, did not start the other
    assert effects(db, "a") + effects(db, "b") == 1


@pytest.mark.parametrize("signal_name", ["SIGINT"])
def test_main_installs_a_clean_stop_on_signals(monkeypatch, signal_name):
    import signal

    import app.worker as worker_module

    installed = {}
    monkeypatch.setattr(signal, "signal", lambda sig, fn: installed.setdefault(sig, fn))

    class FakeWorker:
        def __init__(self):
            self.stopped = False

        def stop(self, *_):
            self.stopped = True

        def drain(self):
            return 0

    fake = FakeWorker()
    monkeypatch.setattr(worker_module, "Worker", lambda **kw: fake)
    assert worker_module.main(["--once"]) == 0
    installed[getattr(signal, signal_name)]()
    assert fake.stopped
