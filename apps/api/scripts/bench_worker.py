"""Measure the worker's photo throughput locally, with the fake OCR taking a
fixed time per photo. Development only: it refuses any database that is not
on this computer, and never calls a real OCR service.

    DATABASE_URL=postgresql://...@127.0.0.1:<port>/<throwaway db> \
        uv run python -m alembic upgrade head
    DATABASE_URL=... uv run python scripts/bench_worker.py [--delay 5] [--runs 1:12,4:40,8:80]

Each run stores fresh photos (a small JPEG, written to a temporary folder),
queues photo.verify for each, as confirming an upload does, and runs one
worker with the given concurrency until every photo has been verified and
read. Prints photos per hour per run and the time 7,000 photos would take.
"""

import argparse
import hashlib
import os
import shutil
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

API_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(API_DIR))

host = urlsplit(os.environ.get("DATABASE_URL", "")).hostname
if host not in ("127.0.0.1", "localhost"):
    sys.exit("DATABASE_URL must be a throwaway database on this computer (127.0.0.1).")

STORE = Path(tempfile.mkdtemp(prefix="bench-worker-"))
os.environ["STORAGE_PROVIDER"] = "local"
os.environ["STORAGE_LOCAL_DIR"] = str(STORE)
os.environ["OCR_PROVIDER"] = "fake"

import json  # noqa: E402

from sqlalchemy import func, select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.auth import User, UserRole  # noqa: E402
from app.models.evidence import EvidencePhoto, PhotoStatus  # noqa: E402
from app.models.geography import PollingUnit  # noqa: E402
from app.models.ocr import ExtractedResult  # noqa: E402
from app.services import photo_jobs  # noqa: E402
from app.services.elections import load_election  # noqa: E402
from app.services.ocr import FakeOcrProvider  # noqa: E402
from app.services.pu_import import import_polling_units  # noqa: E402
from app.services.storage import get_storage  # noqa: E402
from app.worker import Worker  # noqa: E402

SAMPLES = API_DIR / "tests" / "sample-data"
SHEET = (SAMPLES / "tiny-sheet.jpg").read_bytes()
GEO = ("lga_code,lga_name,ward_code,ward_name,pu_code,pu_name,registered_voters\n"
       "12,Mikang,02,Garkawa Central,31-12-02-006,Garkawa Central Pri. Sch.,812\n")


def seed():
    with SessionLocal() as db:
        agent = db.scalar(select(User).where(User.phone == "+2348030009999"))
        if agent is None:
            admin = User(role=UserRole.SUPER_ADMIN, full_name="Bench admin", email="bench@example.org")
            agent = User(role=UserRole.AGENT, full_name="Bench agent", phone="+2348030009999")
            db.add_all([admin, agent])
            db.commit()
            assert import_polling_units(db, GEO.encode(), actor_id=admin.id, dry_run=False).ok
            sample = json.loads((SAMPLES / "test-election.json").read_text(encoding="utf-8"))
            load_election(db, sample, actor_id=None)
            db.commit()
        pu = db.scalar(select(PollingUnit).where(PollingUnit.full_code == "31-12-02-006"))
        from app.models.election import Election
        election = db.scalar(select(Election).where(Election.is_current.is_(True)))
        return agent.id, pu.id, election.id


def store_photos(n, agent_id, pu_id, election_id) -> list[uuid.UUID]:
    storage, sha = get_storage(), hashlib.sha256(SHEET).hexdigest()
    ids = []
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        for _ in range(n):
            pid = uuid.uuid4()
            key = f"bench/{pid}.jpg"
            storage.put(key, SHEET, content_type="image/jpeg")
            db.add(EvidencePhoto(id=pid, client_id=uuid.uuid4(), election_id=election_id, polling_unit_id=pu_id,
                                 uploaded_by_id=agent_id, storage_key=key, sha256=sha, size_bytes=len(SHEET),
                                 content_type="image/jpeg", status=PhotoStatus.STORED, captured_at=now,
                                 stored_at=now))
            db.flush()
            photo_jobs.queue_verify(db, pid)  # as confirming the upload does
            ids.append(pid)
        db.commit()
    return ids


def run(concurrency, n, delay, ids_for):
    ids = ids_for(n)
    ctx = photo_jobs.JobContext(storage=get_storage(), ocr=FakeOcrProvider(delay_seconds=delay))
    worker = Worker(context=ctx, concurrency=concurrency, poll_seconds=0.2, worker_id=f"bench-{concurrency}")
    started = time.monotonic()
    worker.run(until_idle=True)
    took = time.monotonic() - started
    with SessionLocal() as db:
        read = db.scalar(select(func.count()).select_from(ExtractedResult).where(ExtractedResult.photo_id.in_(ids)))
    assert read == n, f"only {read} of {n} photos were read"
    return took, n / took * 3600


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--delay", type=float, default=5.0, help="fake OCR seconds per photo")
    parser.add_argument("--runs", default="1:12,4:40,8:80", help="concurrency:photos, comma-separated")
    args = parser.parse_args()
    agent_id, pu_id, election_id = seed()
    print(f"fake OCR {args.delay:g} s per photo; verification and OCR both run, as on the day")
    rate8 = None
    try:
        for spec in args.runs.split(","):
            c, n = (int(x) for x in spec.split(":"))
            took, rate = run(c, n, args.delay, lambda k: store_photos(k, agent_id, pu_id, election_id))
            print(f"  {c} at a time: {n} photos in {took:.1f} s -> {rate:,.0f} photos per hour")
            if c == 8:
                rate8 = rate
        if rate8:
            hours = 7000 / rate8
            print(f"7,000 photos at 8 at a time: about {hours:.1f} hours ({hours * 60:.0f} minutes)")
    finally:
        shutil.rmtree(STORE, ignore_errors=True)


if __name__ == "__main__":
    main()
