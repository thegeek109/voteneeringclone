"""After an upload: the queued job, SHA-256 and JPEG verification, fake OCR,
and what the agent's phone sees (needs TEST_DATABASE_URL)."""

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.models.agents import AuditLog
from app.models.evidence import EvidencePhoto, PhotoStatus
from app.models.jobs import Job, JobStatus
from app.models.ocr import ExtractedResult
from app.services import photo_jobs
from app.services.agents import assign
from app.services.elections import load_election
from app.services.ocr import FakeOcrProvider, OcrError
from app.services.storage import get_storage
from app.worker import Worker
from conftest import current_election_id

DATA = Path(__file__).parent / "sample-data"
SAMPLE = json.loads((DATA / "test-election.json").read_text(encoding="utf-8"))
SHEET = (DATA / "tiny-sheet.jpg").read_bytes()
# Starts like a JPEG (so storage accepts it) but is not one.
FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"EC8A test photo " * 1000 + b"\xff\xd9"
LATER = timedelta(hours=1)



# Agents send for the election held today (Lagos date) and must name it.
pytestmark = pytest.mark.usefixtures("on_current_election_day")

def now() -> datetime:
    return datetime.now(timezone.utc)


def sessions():
    from app.db.session import SessionLocal

    return SessionLocal()


@pytest.fixture
def store_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_local_dir", tmp_path / "uploads")
    monkeypatch.setattr(settings, "storage_provider", "local")
    return tmp_path / "uploads"


@pytest.fixture
def setup(db, geo, make_user, client_as, store_dir):
    load_election(db, SAMPLE, actor_id=None)
    admin = make_user("admin", email="admin@example.com")
    agent = make_user("agent", phone="+2348030000031")
    assign(db, agent, geo["31-12-02-006"], actor_id=admin.id)
    db.commit()
    return {"agent": agent, "phone": client_as(agent), "make_user": make_user,
            "client_as": client_as, "admin": admin, "geo": geo}


def send(phone, data: bytes = SHEET, *, confirm: bool = True) -> str:
    """Register, upload and confirm a photo the way the phone does."""
    reg = phone.post("/api/v1/me/photos", json={
        "election_id": current_election_id(),
        "client_id": str(uuid.uuid4()), "pu_code": "31-12-02-006",
        "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
        "content_type": "image/jpeg", "captured_at": now().isoformat(),
    })
    assert reg.status_code == 201, reg.text
    photo = reg.json()
    up = photo["upload"]
    assert phone.request(up["method"], up["url"], content=data, headers=up["headers"]).status_code == 200
    if confirm:
        assert phone.post(f"/api/v1/me/photos/{photo['id']}/uploaded").status_code == 200
    return photo["id"]


def worker(ocr=None) -> Worker:
    ctx = photo_jobs.JobContext(storage=get_storage(), ocr=ocr or FakeOcrProvider())
    return Worker(session_factory=sessions, context=ctx, worker_id="test-worker")


def count(db, model, *where) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model).where(*where))


def audits(db, action: str) -> int:
    return count(db, AuditLog, AuditLog.action == action)


def photo_row(db, photo_id) -> EvidencePhoto:
    db.expire_all()
    return db.get(EvidencePhoto, uuid.UUID(photo_id))


def ocr_view(phone, photo_id):
    response = phone.get(f"/api/v1/me/photos/{photo_id}/ocr")
    assert response.status_code == 200, response.text
    return response.json()


# --- Queuing -------------------------------------------------------------------------------


def test_confirming_an_upload_queues_one_verify_job(db, setup):
    phone = setup["phone"]
    photo_id = send(phone, confirm=False)
    assert count(db, Job) == 0
    for _ in range(3):  # the phone repeats the confirmation on a bad network
        assert phone.post(f"/api/v1/me/photos/{photo_id}/uploaded").status_code == 200
    [job] = db.scalars(select(Job)).all()
    assert (job.kind, job.payload, job.status) == ("photo.verify", {"photo_id": photo_id}, JobStatus.QUEUED)

    view = ocr_view(phone, photo_id)
    assert (view["state"], view["manual_entry_allowed"], view["reading"]) == ("checking", False, None)
    stored_at = photo_row(db, photo_id).stored_at
    assert datetime.fromisoformat(view["manual_entry_from"]) == stored_at + timedelta(seconds=20)


# --- The whole path ------------------------------------------------------------------------


def test_a_good_photo_is_verified_then_read(db, setup, store_dir):
    phone = setup["phone"]
    photo_id = send(phone)
    assert worker().drain() == 2  # verify, then OCR

    photo = photo_row(db, photo_id)
    assert (photo.status, photo.sha256_verified) == (PhotoStatus.STORED, True)
    # The original is untouched.
    assert (store_dir / photo.storage_key).read_bytes() == SHEET
    assert [j.status for j in db.scalars(select(Job))] == [JobStatus.DONE, JobStatus.DONE]
    assert audits(db, "photo.verified") == 1
    entry = db.scalar(select(AuditLog).where(AuditLog.action == "photo.verified"))
    assert (entry.details["width"], entry.details["height"]) == (32, 16)

    [reading] = db.scalars(select(ExtractedResult)).all()
    assert (reading.model, reading.model_version) == ("fake", "1")
    assert reading.figures["party_order"] == ["ADC", "APC", "LP", "NDC", "PDP", "OTHERS"]
    assert reading.figures["parties"]["OTHERS"] == 25
    assert reading.figures["fields"]["valid"] == reading.table_total == 395
    assert reading.raw["parties"]["A"] == 25  # every row as read, kept
    assert audits(db, "ocr.read") == 1

    view = ocr_view(phone, photo_id)
    assert view["state"] == "ready"
    assert view["manual_entry_allowed"] is True
    assert view["reading"]["fields"] == reading.figures["fields"]
    assert view["reading"]["parties"] == [
        {"code": "ADC", "value": 12}, {"code": "APC", "value": 140}, {"code": "LP", "value": 20},
        {"code": "NDC", "value": 8}, {"code": "PDP", "value": 190}, {"code": "OTHERS", "value": 25},
    ]
    assert "Check every one" in view["message"]


def test_configured_figures_and_a_suggestion_reach_the_phone(db, setup):
    phone = setup["phone"]
    photo_id = send(phone)
    fake = FakeOcrProvider({
        "parties": {"PDP": 196}, "sn": "3606", "pu_code": "31-12-02-006",
        "unsure": ["party:PDP"], "alternatives": {"party:PDP": [190, 198]},
    })
    worker(fake).drain()
    reading = ocr_view(phone, photo_id)["reading"]
    assert {"code": "PDP", "value": 196} in reading["parties"]  # as read, not "corrected"
    assert reading["unsure"] == ["party:PDP"]
    assert reading["sn"] == "3606"
    assert reading["suggestions"] == [{
        "key": "party:PDP", "read": 196, "suggested": 190,
        "message": "PDP: 196 or 190? With 190 the totals add up.",
    }]


# --- Verification failures ----------------------------------------------------------------------


def test_stored_bytes_that_do_not_match_are_marked_and_not_read(db, setup, store_dir):
    phone = setup["phone"]
    photo_id = send(phone)
    # Storage corrupts the file after it was accepted.
    key = photo_row(db, photo_id).storage_key
    (store_dir / key).write_bytes(SHEET[:-1] + b"\x00")
    assert worker().drain() == 1

    photo = photo_row(db, photo_id)
    assert (photo.status, photo.sha256_verified) == (PhotoStatus.HASH_MISMATCH, False)
    entry = db.scalar(select(AuditLog).where(AuditLog.action == "photo.hash_mismatch"))
    assert entry.details["expected_sha256"] == photo.sha256
    assert entry.details["stored_sha256"] != photo.sha256
    assert count(db, Job, Job.kind == "photo.ocr") == 0
    assert count(db, ExtractedResult) == 0

    view = ocr_view(phone, photo_id)
    assert (view["state"], view["manual_entry_allowed"]) == ("photo_problem", True)
    assert "Take the photo again" in view["message"]


def test_a_file_that_is_not_a_real_jpeg_is_marked_and_not_read(db, setup):
    phone = setup["phone"]
    photo_id = send(phone, FAKE_JPEG)
    worker().drain()
    photo = photo_row(db, photo_id)
    assert (photo.status, photo.sha256_verified) == (PhotoStatus.NOT_JPEG, True)
    assert audits(db, "photo.not_jpeg") == 1
    assert count(db, ExtractedResult) == 0
    assert ocr_view(phone, photo_id)["state"] == "photo_problem"


# --- Repeats never double-process ------------------------------------------------------------------


def test_running_each_job_twice_does_the_work_once(db, setup):
    phone = setup["phone"]
    photo_id = send(phone)
    ctx = photo_jobs.JobContext(storage=get_storage(), ocr=FakeOcrProvider())
    payload = {"photo_id": photo_id}
    for handler in (photo_jobs.verify_photo, photo_jobs.verify_photo,
                    photo_jobs.read_photo, photo_jobs.read_photo):
        with sessions() as s:
            handler(s, payload, ctx)
            s.commit()
    assert audits(db, "photo.verified") == 1
    assert count(db, Job, Job.kind == "photo.ocr") == 1
    assert count(db, ExtractedResult) == 1
    assert audits(db, "ocr.read") == 1
    assert ctx.ocr.calls == 1  # the second run saw the reading and stopped early


# --- OCR failing or slow -------------------------------------------------------------------------


def test_ocr_failures_are_retried_and_the_agent_may_type_after_the_wait(db, setup):
    phone = setup["phone"]
    photo_id = send(phone)
    fake = FakeOcrProvider(fail_times=2)
    w = worker(fake)
    w.drain()  # verify succeeds; OCR fails once and waits to retry

    ocr_job = db.scalar(select(Job).where(Job.kind == "photo.ocr"))
    assert (ocr_job.status, ocr_job.attempts) == (JobStatus.QUEUED, 1)
    assert "Fake OCR failure 1" in ocr_job.last_error

    photo = photo_row(db, photo_id)
    with sessions() as s:
        p = s.get(EvidencePhoto, photo.id)
        before = photo_jobs.ocr_state(s, p, now=photo.stored_at + timedelta(seconds=19))
        after = photo_jobs.ocr_state(s, p, now=photo.stored_at + timedelta(seconds=20))
    assert (before.state, before.manual_entry_allowed) == ("reading", False)
    assert (after.state, after.manual_entry_allowed) == ("reading", True)

    w.drain(now=now() + LATER)
    w.drain(now=now() + 2 * LATER)
    ocr_job = db.scalar(select(Job).where(Job.kind == "photo.ocr"))
    db.refresh(ocr_job)
    assert (ocr_job.status, ocr_job.attempts) == (JobStatus.DONE, 3)
    assert count(db, ExtractedResult) == 1
    assert ocr_view(phone, photo_id)["state"] == "ready"


class SlowDownOcr(FakeOcrProvider):
    """The provider answers HTTP 429 (too many requests)."""

    def read(self, image, *, ballot):
        self.calls += 1
        raise OcrError("The OCR service asked us to slow down (HTTP 429).", rate_limited=True, retry_after=20)


def test_an_ocr_rate_limit_slows_the_worker_and_never_fails_the_photo(db, setup):
    from app.services import jobs

    photo_id = send(setup["phone"])
    ocr = SlowDownOcr()
    worker(ocr).drain()
    ocr_job = db.scalar(select(Job).where(Job.kind == "photo.ocr"))
    assert (ocr_job.status, ocr_job.attempts) == (JobStatus.QUEUED, 0)
    assert "slow down" in ocr_job.last_error
    assert ocr.calls == 1  # paused: not tried again straight away
    assert "photo.ocr" in jobs.paused_kinds()
    assert photo_row(db, photo_id).sha256_verified is True  # verified first, as always
    view = ocr_view(setup["phone"], photo_id)
    assert view["state"] == "reading"


def test_ocr_that_cannot_read_the_sheet_fails_and_the_agent_types_at_once(db, setup):
    phone = setup["phone"]
    photo_id = send(phone)
    worker(FakeOcrProvider(fail_times=1, retryable=False)).drain()
    assert db.scalar(select(Job.status).where(Job.kind == "photo.ocr")) == JobStatus.FAILED
    view = ocr_view(phone, photo_id)
    assert (view["state"], view["manual_entry_allowed"], view["reading"]) == ("failed", True, None)
    assert "Type them from the sheet" in view["message"]


# --- Access -------------------------------------------------------------------------------------------


def test_another_agent_cannot_see_the_reading(db, setup):
    photo_id = send(setup["phone"])
    worker().drain()
    other = setup["make_user"]("agent", phone="+2348030000032")
    response = setup["client_as"](other).get(f"/api/v1/me/photos/{photo_id}/ocr")
    assert response.status_code == 404
    staff = setup["client_as"](setup["admin"]).get(f"/api/v1/me/photos/{photo_id}/ocr")
    assert staff.status_code == 403


# --- A vision-model provider through the job ----------------------------------------------------


def test_a_vision_model_reading_is_stored_apart_from_agent_figures(db, setup):
    from test_ocr_vision import FakeAnthropic, claude, sheet

    from app.models.results import ResultVersion

    phone = setup["phone"]
    photo_id = send(phone)
    data = sheet()  # the 2023 sample sheet; this election's ballot also has NDC
    data["parties"][13]["figure"] = {"value": 43, "unsure": True, "alternatives": [48]}
    client = FakeAnthropic(text=json.dumps(data))
    assert worker(claude(client)).drain() == 2

    [reading] = db.scalars(select(ExtractedResult)).all()
    assert (reading.model, reading.model_version) == ("anthropic:claude-haiku-5-5", "ec8a-vision-2")
    assert reading.figures["party_order"] == ["ADC", "APC", "LP", "NDC", "PDP", "OTHERS"]
    # NDC (tracked) has no row on this 2023 sheet: not read, the agent types it.
    assert reading.figures["parties"]["NDC"] is None
    assert reading.figures["parties"]["OTHERS"] == 1  # APGA; every other row read 0
    assert reading.figures["parties"]["PDP"] == 43  # as read, not corrected
    assert {"party:PDP", "party:NDC"} <= set(reading.unsure)
    assert reading.alternatives["party:PDP"] == [48]
    assert (reading.pu_code, reading.sn, reading.table_total) == ("31-12-02-006", "3606", 82)
    assert reading.raw["usage"]["output_tokens"] == 1500
    assert count(db, ResultVersion) == 0  # OCR never creates or approves a result
    view = ocr_view(phone, photo_id)
    assert view["state"] == "ready"
