"""The background worker: python -m app.worker [--once]

Runs jobs from the Postgres queue (app/services/jobs.py), WORKER_CONCURRENCY
at a time (default 8, one thread each; most of a job's time is spent waiting
for the OCR service). Start as many workers as needed; no job is ever taken
twice (FOR UPDATE SKIP LOCKED). Ctrl+C (or SIGTERM) stops it cleanly: each
thread finishes the job in hand, then it exits. A worker killed outright
loses nothing: its jobs are taken again when their leases run out.

--once  run every job that is due now, then exit (handy in development).

While running, it also queues the photo sweep every 15 minutes (from the
start, so a file lost in a redeploy is found minutes after the deploy): every
stored photo's file must still be in storage, or its results get a red flag.
"""

import argparse
import logging
import os
import signal
import socket
import threading
import uuid
from collections.abc import Callable, Collection, Mapping
import time
from datetime import timedelta

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.startup import check_production_settings
from app.services import jobs
from app.services.photo_jobs import (
    HANDLERS,
    SWEEP,
    SWEEP_EVERY,
    JobContext,
    default_context,
    schedule_sweep,
)

log = logging.getLogger("app.worker")


def new_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"


class Worker:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session] | None = None,
        handlers: Mapping[str, jobs.Handler] = HANDLERS,
        context: JobContext | None = None,
        worker_id: str | None = None,
        poll_seconds: float | None = None,
        lease: timedelta | None = None,
        concurrency: int | None = None,
        only_kinds: Collection[str] | None = None,
    ) -> None:
        self.concurrency = max(1, settings.worker_concurrency if concurrency is None else concurrency)
        if session_factory is None:
            from app.db.session import worker_sessions

            session_factory = worker_sessions(self.concurrency)
        self.session_factory = session_factory
        # A worker that runs some kinds only takes only those (never another's).
        self.only_kinds = None if only_kinds is None else frozenset(only_kinds)
        self.handlers = handlers
        self.context = context or default_context()
        self.worker_id = worker_id or new_worker_id()
        self.poll_seconds = settings.worker_poll_seconds if poll_seconds is None else poll_seconds
        self.lease = lease or timedelta(seconds=settings.job_lease_seconds)
        self.stopping = threading.Event()
        self._next_sweep = 0.0  # monotonic time; 0: at the first loop
        self._next_irev = 0.0
        self._next_sms_reports = 0.0
        self._next_live = 0.0
        self._next_trend = 0.0

    def run_once(self, **kw) -> jobs.Claimed | None:
        return jobs.run_one(
            self.session_factory, self.worker_id, self.handlers, self.context,
            lease=self.lease, only_kinds=self.only_kinds, **kw,
        )

    def drain(self, limit: int = 10_000, **kw) -> int:
        """Run jobs until none is due (or ``stop`` is called). Returns how many ran."""
        count = 0
        while count < limit and not self.stopping.is_set() and self.run_once(**kw):
            count += 1
        return count

    def run(self, *, until_idle: bool = False) -> None:
        """Run jobs until stopped: ``concurrency`` threads, each claiming and
        running one job at a time; this thread queues the periodic jobs.
        ``until_idle``: stop once no thread has found a due job (measuring,
        tests); the periodic jobs are not queued then."""
        log.info("worker %s started, %d at a time", self.worker_id, self.concurrency)
        self._idle = [False] * self.concurrency
        threads = [threading.Thread(target=self._loop, args=(n, until_idle), name=f"job-{n}", daemon=True)
                   for n in range(self.concurrency)]
        for t in threads:
            t.start()
        while not self.stopping.is_set():
            if until_idle:
                if all(self._idle):
                    break
            else:
                self.schedule_sweep_if_due()
                self.schedule_irev_if_due()
                self.schedule_sms_reports_if_due()
                self.schedule_live_if_due()
                self.schedule_trend_if_due()
            self.stopping.wait(min(self.poll_seconds, 1.0))
        self.stopping.set()
        for t in threads:
            t.join()
        log.info("worker %s stopped", self.worker_id)

    def _loop(self, n: int, until_idle: bool) -> None:
        worker_id = self.worker_id if self.concurrency == 1 else f"{self.worker_id}/{n}"
        while not self.stopping.is_set():
            self._idle[n] = False
            try:
                ran = jobs.run_one(self.session_factory, worker_id, self.handlers, self.context, lease=self.lease,
                                   only_kinds=self.only_kinds)
            except Exception:  # noqa: BLE001 - e.g. the database is unreachable
                log.exception("could not claim a job; trying again shortly")
                ran = None
            if ran is None:
                self._idle[n] = True  # found nothing due (the main thread may stop when all are)
                self.stopping.wait(self.poll_seconds)

    def schedule_sweep_if_due(self) -> None:
        # Only a worker that can run the sweep queues it.
        if SWEEP not in self.handlers or time.monotonic() < self._next_sweep:
            return
        try:
            with self.session_factory() as db:
                schedule_sweep(db)
                db.commit()
            self._next_sweep = time.monotonic() + SWEEP_EVERY.total_seconds()
        except Exception:  # noqa: BLE001 - tried again on the next loop
            log.exception("could not queue the photo sweep")

    def schedule_irev_if_due(self) -> None:
        """Queue this period's IReV cycle for each mapped election (once,
        however many workers ask). Looked at every minute."""
        from app.services import irev_fetch

        if irev_fetch.FETCH not in self.handlers or time.monotonic() < self._next_irev:
            return
        try:
            with self.session_factory() as db:
                irev_fetch.schedule_due(db)
                db.commit()
            self._next_irev = time.monotonic() + 60
        except Exception:  # noqa: BLE001 - tried again on the next loop
            log.exception("could not queue the IReV fetch")

    def schedule_sms_reports_if_due(self) -> None:
        """Queue an SMS delivery-report fetch while messages await one
        (looked at every minute; at most one fetch per 2 minutes)."""
        from app.services import sms_messages

        if sms_messages.REPORTS not in self.handlers or time.monotonic() < self._next_sms_reports:
            return
        try:
            with self.session_factory() as db:
                sms_messages.schedule_reports(db)
                db.commit()
            self._next_sms_reports = time.monotonic() + 60
        except Exception:  # noqa: BLE001 - tried again on the next loop
            log.exception("could not queue the SMS delivery-report fetch")

    def schedule_live_if_due(self) -> None:
        """Queue this minute's rebuild of the public live site, while any
        election is published (looked at every 15 s; one job a minute)."""
        from app.services import live_site

        if live_site.BUILD not in self.handlers or time.monotonic() < self._next_live:
            return
        try:
            with self.session_factory() as db:
                live_site.schedule_build(db)
                db.commit()
            self._next_live = time.monotonic() + 15
        except Exception:  # noqa: BLE001 - tried again on the next loop
            log.exception("could not queue the live site build")

    def schedule_trend_if_due(self) -> None:
        """Queue the executive pages' 5-minute trend round while an election
        day is in progress (looked at every minute; one job per 5 minutes)."""
        from app.services import exec_trend

        if exec_trend.TREND not in self.handlers or time.monotonic() < self._next_trend:
            return
        try:
            with self.session_factory() as db:
                exec_trend.schedule(db)
                db.commit()
            self._next_trend = time.monotonic() + 60
        except Exception:  # noqa: BLE001 - tried again on the next loop
            log.exception("could not queue the executive trend round")

    def stop(self, *_: object) -> None:
        if not self.stopping.is_set():
            log.info("stopping after the current job")
        self.stopping.set()


def choose_handlers(only: str = "", skip: str = "") -> tuple[dict[str, jobs.Handler], frozenset[str] | None]:
    """The handlers this worker runs, from comma lists of job kinds (or
    prefixes ending in "."): ``only`` runs just those, ``skip`` all but
    those. Returns the handlers and the kinds to claim (None: any)."""
    def names(text: str) -> list[str]:
        return [n.strip() for n in text.split(",") if n.strip()]

    def matches(kind: str, wanted: list[str]) -> bool:
        return any(kind == w or (w.endswith(".") and kind.startswith(w)) for w in wanted)

    wanted, unwanted = names(only), names(skip)
    if not wanted and not unwanted:
        return dict(HANDLERS), None
    for w in wanted + unwanted:
        if not any(matches(kind, [w]) for kind in HANDLERS):
            raise SystemExit(f"app.worker: no job kind {w!r}")
    chosen = {k: h for k, h in HANDLERS.items()
              if (not wanted or matches(k, wanted)) and not matches(k, unwanted)}
    if not chosen:
        raise SystemExit("app.worker: --only/--skip leave no job kinds to run")
    return chosen, frozenset(chosen)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.worker")
    parser.add_argument("--once", action="store_true", help="run due jobs, then exit")
    parser.add_argument("--only", default=os.environ.get("WORKER_ONLY", ""),
                        help="run only these job kinds, comma-separated (env WORKER_ONLY), e.g. live.build")
    parser.add_argument("--skip", default=os.environ.get("WORKER_SKIP", ""),
                        help="run every job kind but these (env WORKER_SKIP)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    check_production_settings(settings)

    handlers, only_kinds = choose_handlers(args.only, args.skip)
    worker = Worker(handlers=handlers, only_kinds=only_kinds)
    if only_kinds is not None:
        log.info("running only: %s", ", ".join(sorted(only_kinds)))
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), worker.stop)
    if args.once:
        log.info("ran %d job(s)", worker.drain())
    else:
        worker.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
