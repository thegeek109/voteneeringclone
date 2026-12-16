"""The IReV fetcher against a fake IReV (no network): ward matching, new and
changed documents only, the polite stop on 429/403/challenge pages, back-off,
pacing, the admin's mapping and the health panel, the development-only test
run. Also PDF unwrapping and the R2 storage adapter (moto). Agent figures are
checked unchanged throughout."""

import hashlib
import io
import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from PIL import Image
from sqlalchemy import func, select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.agents import AuditLog
from app.models.election import Election
from app.models.inec import InecComparison, IrevDocument, IrevPosting, IrevReading, IrevSource, IrevWard
from app.models.jobs import Job
from app.models.results import ResultVersion
from app.services import irev, irev_fetch, photo_jobs
from app.services.ocr import FakeOcrProvider
from app.services.pdf_photo import PdfPhotoError, photo_for_reading, photo_from_pdf
from app.services.storage import R2Storage, StorageError, get_storage
from app.worker import Worker
from test_inec_api import IMAGE, lagos_day, local_photo_storage, other_jpeg, room, send  # noqa: F401
from test_reviews_api import FIELDS, PARTIES, PU, SAME_WARD_PU, agent_for

E = "6a7f788adcbc755a763f082a"
LGA_MIKANG, LGA_JOS = "a" * 24, "b" * 24
WARD_01, WARD_02, WARD_JOS = "c" * 24, "d" * 24, "e" * 24
UPLOADED = "2026-11-28T14:05:00.000Z"


class FakeTime:
    def __init__(self):
        self.t = 1000.0
        self.sleeps: list[float] = []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds

    def clock(self):
        return self.t


class FakeIrev:
    """IReV's JSON for two Plateau LGAs; documents served from cdn.example."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.files = {"https://cdn.example/31-12-02-006.jpg": IMAGE}
        self.units = {
            WARD_02: [
                {"pu_code": "31/12/02/006", "document": {"url": "https://cdn.example/31-12-02-006.jpg",
                                                         "updated_at": UPLOADED, "size": 1000}},
                {"pu_code": "31/12/02/007", "document": {"url": None}},  # not published yet
                {"pu_code": "31/12/02/099", "document": {"url": "https://cdn.example/unknown.jpg"}},
            ],
            WARD_01: [], WARD_JOS: [],
        }
        self.fail: dict[str, list[httpx.Response]] = {}  # path or url -> answers to give first

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        for key, answers in self.fail.items():
            if key in url and answers:
                answer = answers.pop(0)
                if isinstance(answer, Exception):
                    raise answer
                return answer
        if url in self.files:
            return httpx.Response(200, content=self.files[url], headers={"content-type": "image/jpeg"})
        path = request.url.path.removeprefix("/api/v1")
        if path == f"/elections/{E}/lga":
            election = {"full_name": "Test Governorship", "election_date": "2026-11-28", "state": "Plateau"}
            return httpx.Response(200, json={"success": True, "data": [
                {"lga": {"_id": LGA_MIKANG, "code": 12, "name": "MIKANG"}, "state": {"code": 31}, "election": election},
                {"lga": {"_id": LGA_JOS, "code": 5, "name": "JOS NORTH"}, "state": {"code": 31}, "election": election},
            ]})
        if path == f"/elections/{E}/lga/{LGA_MIKANG}":
            return httpx.Response(200, json={"success": True, "data": {"wards": [
                {"_id": WARD_01, "code": "01"}, {"ward": {"_id": WARD_02, "code": "02"}}]}})
        if path == f"/elections/{E}/lga/{LGA_JOS}":
            return httpx.Response(200, json={"success": True, "data": {"wards": [{"_id": WARD_JOS, "code": 1}]}})
        if path == f"/elections/{E}/pus":
            return httpx.Response(200, json={"success": True, "data": self.units[request.url.params["ward"]]})
        return httpx.Response(404, json={"success": False})

    def paths(self) -> list[str]:
        return [r.url.path.removeprefix("/api/v1") + (f"?ward={r.url.params['ward']}" if "ward" in r.url.params else "")
                if r.url.host != "cdn.example" else str(r.url) for r in self.requests]


@pytest.fixture
def fake():
    return FakeIrev()


@pytest.fixture
def ft():
    return FakeTime()


def client_for(fake, ft, rps=2.0):
    return irev_fetch.IrevClient(base="https://irev.example/api/v1", max_rps=rps,
                                 transport=httpx.MockTransport(fake.handler), sleep=ft.sleep, clock=ft.clock)


def election_of(db, room) -> Election:
    return db.get(Election, uuid.UUID(room["election_id"]))


def mapped(db, room, enabled=True):
    source = irev_fetch.set_source(db, election_of(db, room), E, enabled=enabled, actor_id=room["admin"].id)
    db.commit()
    return source


def cycle(db, room, fake, ft, **kw):
    client = client_for(fake, ft)
    try:
        return irev_fetch.run_cycle(db, get_storage(), election_of(db, room), client=client, **kw)
    finally:
        client.close()


def agent_figures(db):
    return [(v.id, json.dumps(v.figures, sort_keys=True), v.sn, v.photo_id)
            for v in db.scalars(select(ResultVersion).order_by(ResultVersion.id))]


def jobs_of(db, kind):
    return db.scalars(select(Job).where(Job.kind == kind)).all()


def source_of(db, room) -> IrevSource:
    db.expire_all()
    return db.get(IrevSource, uuid.UUID(room["election_id"]))


# --- A cycle -----------------------------------------------------------------------------------


def later(minutes=6):
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


def test_a_watch_state_is_read_in_full_and_new_forms_stored(db, room, fake, ft):
    send(agent_for(room, db, PU), PU)
    before = agent_figures(db)
    mapped(db, room)
    report = cycle(db, room, fake, ft)
    assert report.blocked is None and report.error is None, report
    # Plateau is the default watch state: the LGA list, both LGAs' wards, every
    # ward's list (one request each), and the one form posted.
    paths = fake.paths()
    assert paths[0] == f"/elections/{E}/lga"
    assert sorted(paths[1:3]) == sorted([f"/elections/{E}/lga/{LGA_MIKANG}", f"/elections/{E}/lga/{LGA_JOS}"])
    assert sorted(p for p in paths[3:] if "/pus?ward=" in p) == sorted(
        f"/elections/{E}/pus?ward={w}" for w in (WARD_01, WARD_02, WARD_JOS))
    assert [p for p in paths if "cdn.example" in p] == ["https://cdn.example/31-12-02-006.jpg"]
    assert len(paths) == 7
    assert all("Voteneering" in r.headers["user-agent"] for r in fake.requests)
    assert all("cookie" not in r.headers and "authorization" not in r.headers for r in fake.requests)
    assert (report.wards_checked, report.pus_listed, report.documents_fetched, report.not_our_pu) == (3, 3, 1, 1)
    doc = db.scalars(select(IrevDocument)).one()
    assert doc.polling_unit_id == room["geo"][PU].id
    assert doc.sha256 == hashlib.sha256(IMAGE).hexdigest()
    assert doc.source_url == "https://cdn.example/31-12-02-006.jpg"
    assert doc.inec_uploaded_at == datetime(2026, 11, 28, 14, 5, tzinfo=timezone.utc)
    assert doc.is_test_data is False
    assert get_storage().read(doc.storage_key) == IMAGE  # our copy, unchanged
    assert [j.payload["document_id"] for j in jobs_of(db, irev.READ)] == [str(doc.id)]
    assert db.scalars(select(InecComparison)).one().status.value == "reading_irev"
    s = source_of(db, room)
    assert s.reachable is True and s.last_success_at is not None and s.last_error is None
    assert (s.wards_checked, s.pus_with_result, s.pus_published, s.documents_fetched) == (3, 1, 1, 1)
    assert s.irev_election_name.startswith("Test Governorship")
    assert db.get(IrevWard, (s.election_id, room["geo"][PU].ward_id)).checked_at is not None
    assert agent_figures(db) == before


def test_nothing_new_downloads_nothing_and_a_changed_form_supersedes(db, room, fake, ft):
    send(agent_for(room, db, PU), PU)
    before = agent_figures(db)
    mapped(db, room)
    cycle(db, room, fake, ft)
    fake.requests.clear()
    # Read a minute ago: not due again yet.
    assert cycle(db, room, fake, ft).wards_checked == 0 and fake.requests == []
    again = cycle(db, room, fake, ft, now=later())
    # Ward matches are kept: one request per ward's list; nothing downloaded.
    assert sorted(fake.paths()) == sorted(f"/elections/{E}/pus?ward={w}" for w in (WARD_01, WARD_02, WARD_JOS))
    assert (again.documents_fetched, again.documents_unchanged) == (0, 1)
    assert len(jobs_of(db, irev.READ)) == 1
    # INEC replaces the form: a new address and a newer upload time.
    newer = other_jpeg()
    fake.files["https://cdn.example/31-12-02-006-v2.jpg"] = newer
    fake.units[WARD_02][0]["document"] = {"url": "https://cdn.example/31-12-02-006-v2.jpg",
                                          "updated_at": "2026-11-28T16:00:00.000Z"}
    changed = cycle(db, room, fake, ft, now=later(12))
    assert changed.documents_fetched == 1
    docs = db.scalars(select(IrevDocument).order_by(IrevDocument.found_at)).all()
    assert [d.status.value for d in docs] == ["superseded", "stored"]
    assert docs[1].sha256 == hashlib.sha256(newer).hexdigest()
    assert len(jobs_of(db, irev.READ)) == 2
    # The same bytes at yet another address are the same document.
    fake.files["https://cdn.example/31-12-02-006-v3.jpg"] = newer
    fake.units[WARD_02][0]["document"] = {"url": "https://cdn.example/31-12-02-006-v3.jpg",
                                          "updated_at": "2026-11-28T17:00:00.000Z"}
    same = cycle(db, room, fake, ft, now=later(18))
    assert (same.documents_fetched, same.documents_unchanged) == (0, 1)
    assert db.scalar(select(func.count()).select_from(IrevDocument)) == 2
    assert agent_figures(db) == before


def test_requests_are_paced_to_the_limit(db, room, fake, ft):
    send(agent_for(room, db, PU), PU)
    send(agent_for(room, db, "31-05-01-001"), "31-05-01-001")
    mapped(db, room)
    cycle(db, room, fake, ft)
    assert len(fake.requests) >= 5
    # 2 a second: every request after the first waited half a second (the
    # fake clock only moves when the client sleeps).
    assert ft.sleeps == [pytest.approx(0.5)] * (len(fake.requests) - 1)


# --- Stopping when asked -----------------------------------------------------------------------


@pytest.mark.parametrize(("answer", "says"), [
    (httpx.Response(429, headers={"retry-after": "7200"}, text="slow down"),
     "HTTP 429 (too many requests); Retry-After 7200s"),
    (httpx.Response(403, headers={"content-type": "text/html"}, text="<title>Attention Required!</title>"),
     'HTTP 403 (access refused): page "Attention Required!"'),
    (httpx.Response(200, headers={"content-type": "text/html", "cf-mitigated": "challenge"},
                    text="<html><title>Just a moment...</title></html>"),
     'challenge page (HTTP 200): "Just a moment..."'),
    (httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"},
                    text="<html><title>Verify</title><p>Please verify you are human</p></html>"),
     'challenge page (HTTP 200): "Verify"'),
])
def test_a_block_or_challenge_stops_the_cycle_and_pauses(db, room, fake, ft, answer, says):
    send(agent_for(room, db, PU), PU)
    send(agent_for(room, db, "31-05-01-001"), "31-05-01-001")
    before = agent_figures(db)
    mapped(db, room)
    fake.fail[f"/lga/{LGA_MIKANG}"] = [answer]
    started = datetime.now(timezone.utc)
    report = cycle(db, room, fake, ft)
    assert report.blocked == says
    # Stopped at once: nothing after the blocked request, no retry of it.
    assert fake.paths()[-1] == f"/elections/{E}/lga/{LGA_MIKANG}"
    assert sum(1 for p in fake.paths() if p.endswith(LGA_MIKANG)) == 1
    s = source_of(db, room)
    pause = max(settings.irev_pause_minutes * 60, 7200 if "Retry-After" in says else 0)
    assert s.paused_until >= started + timedelta(seconds=pause - 5)
    assert s.pause_reason == says and s.last_error == f"Stopped: {says}"
    assert s.last_success_at is None
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "irev.fetch_paused")) == 1
    # While paused: no requests at all, and the worker queues nothing.
    fake.requests.clear()
    assert cycle(db, room, fake, ft).skipped.startswith("Paused until")
    assert fake.requests == []
    assert irev_fetch.schedule_due(db) == 0
    assert agent_figures(db) == before


def test_server_errors_back_off_then_succeed(db, room, fake, ft):
    send(agent_for(room, db, PU), PU)
    mapped(db, room)
    fake.fail[f"/elections/{E}/lga"] = [httpx.Response(503), httpx.ConnectError("down")]
    report = cycle(db, room, fake, ft)
    assert report.error is None and report.documents_fetched == 1
    assert [s for s in ft.sleeps if s >= 2] == [2, 4]
    assert source_of(db, room).reachable is True


def test_an_unreachable_site_is_recorded_not_retried_forever(db, room, fake, ft):
    send(agent_for(room, db, PU), PU)
    mapped(db, room)
    fake.fail[f"/elections/{E}/lga"] = [httpx.ConnectError("down")] * 10
    report = cycle(db, room, fake, ft)
    assert "no answer" in report.error
    assert len(fake.requests) == irev_fetch.RETRIES + 1
    s = source_of(db, room)
    assert s.reachable is False and s.last_error.startswith("no answer from irev.example/api/v1/elections/")
    assert s.paused_until is None


def test_a_cycle_stops_at_its_budget_and_starts_with_the_rest_next_time(db, room, fake, ft):
    send(agent_for(room, db, PU), PU)
    send(agent_for(room, db, "31-05-01-001"), "31-05-01-001")
    mapped(db, room)
    first = cycle(db, room, fake, ft, budget_seconds=-1)
    assert (first.wards_checked, first.wards_left) == (0, 3)
    fake.requests.clear()
    second = cycle(db, room, fake, ft)
    assert second.wards_checked == 3


# --- The job and its schedule ------------------------------------------------------------------


def test_the_worker_fetches_reads_and_compares(db, room, fake, ft, monkeypatch):
    send(agent_for(room, db, PU), PU)
    before = agent_figures(db)
    mapped(db, room)
    monkeypatch.setattr(irev_fetch, "_client", lambda: client_for(fake, ft))
    assert irev_fetch.schedule_due(db) == 1
    assert irev_fetch.schedule_due(db) == 1  # the same period: still one job
    db.commit()
    assert len(jobs_of(db, irev_fetch.FETCH)) == 1
    ocr = {"fields": FIELDS, "parties": {**{c: v for c, v in PARTIES.items() if c != "OTHERS"},
                                         "A": PARTIES["OTHERS"]}, "sn": "3606", "table_total": 395}
    Worker(session_factory=SessionLocal,
           context=photo_jobs.JobContext(storage=get_storage(), ocr=FakeOcrProvider(ocr)),
           worker_id="irev-fetch-test").drain()
    db.expire_all()
    assert db.scalars(select(IrevReading)).one().source.value == "ocr"
    assert db.scalars(select(InecComparison)).one().status.value == "match"
    assert agent_figures(db) == before


def test_a_disabled_mapping_is_never_scheduled(db, room):
    mapped(db, room, enabled=False)
    assert irev_fetch.schedule_due(db) == 0


# --- The admin's mapping and the health panel --------------------------------------------------


def test_only_admins_map_an_election_and_staff_see_the_health(db, room):
    path = f"/api/v1/elections/{room['election_id']}/irev-source"
    assert room["as_coord"].put(path, json={"irev_election_id": E}).status_code == 403
    assert room["as_legal"].put(path, json={"irev_election_id": E}).status_code == 403
    bad = room["as_admin"].put(path, json={"irev_election_id": "osun-2026"})
    assert bad.status_code == 422 and "24 letters and digits" in bad.text
    ok = room["as_admin"].put(path, json={"irev_election_id": E.upper()})
    assert ok.status_code == 200, ok.text
    assert ok.json()["irev_election_id"] == E
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "irev.source_set")).one()
    assert audit.actor_id == room["admin"].id and audit.details["irev_election_id"] == E
    for who in ("as_admin", "as_coord", "as_legal"):
        r = room[who].get("/api/v1/inec/fetcher", params={"election": room["election_id"]})
        assert r.status_code == 200, r.text
    body = r.json()
    assert body["mapped"] is True and body["enabled"] is True and body["reachable"] is None
    assert body["last_success_at"] is None and body["pus_published"] == 0
    off = room["as_admin"].put(path, json={"irev_election_id": None})
    assert off.status_code == 200 and off.json()["enabled"] is False


def test_changing_the_irev_election_forgets_ward_matches(db, room, fake, ft):
    send(agent_for(room, db, PU), PU)
    mapped(db, room)
    cycle(db, room, fake, ft)
    assert db.scalar(select(func.count()).select_from(IrevWard)) == 3
    irev_fetch.set_source(db, election_of(db, room), "6a35bb87b4e45d80b33a6e38", actor_id=room["admin"].id)
    db.commit()
    assert db.scalar(select(func.count()).select_from(IrevWard)) == 0


# --- The development-only test run -------------------------------------------------------------


def test_the_test_run_marks_test_data_and_never_runs_on_staging(db, room, fake, ft, monkeypatch):
    send(agent_for(room, db, SAME_WARD_PU), SAME_WARD_PU)
    before = agent_figures(db)
    for env in ("production", "demo"):
        monkeypatch.setattr(settings, "environment", env)
        with pytest.raises(irev_fetch.IrevFetchError) as exc:
            irev_fetch.test_run(db, get_storage(), election_of(db, room), E, client=client_for(fake, ft))
        assert exc.value.status_code == 403
    assert fake.requests == []
    monkeypatch.setattr(settings, "environment", "development")
    report = irev_fetch.test_run(db, get_storage(), election_of(db, room), E, client=client_for(fake, ft),
                                 lga_code="12", max_wards=2)
    assert report.wards_checked == 2 and report.documents_fetched == 1
    assert all(d.is_test_data for d in db.scalars(select(IrevDocument)))
    assert source_of(db, room).enabled is False  # the worker never picks it up
    assert irev_fetch.schedule_due(db) == 0
    assert agent_figures(db) == before


# --- PDF forms (2023) --------------------------------------------------------------------------


def _jpeg(size=(60, 80), colour=(200, 30, 30)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, format="JPEG", quality=90)
    return out.getvalue()


def _pdf(objects: list[bytes]) -> bytes:
    """A minimal PDF from numbered object bodies (1 = catalog), with a correct xref."""
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _stream(header: str, data: bytes) -> bytes:
    return f"<< {header} /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream"


def pdf_with_jpeg(jpeg: bytes) -> bytes:
    draw = b"q 60 0 0 80 0 0 cm /Im0 Do Q"
    return _pdf([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 60 80] /Resources << /XObject << /Im0 5 0 R >> >> "
        b"/Contents 4 0 R >>",
        _stream("", draw),
        _stream("/Type /XObject /Subtype /Image /Width 60 /Height 80 /ColorSpace /DeviceRGB "
                "/BitsPerComponent 8 /Filter /DCTDecode", jpeg),
    ])


def pdf_drawn(pages=1) -> bytes:
    kids = " ".join(f"{3 + i * 2} 0 R" for i in range(pages))
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode()]
    for i in range(pages):
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 72 72] /Contents {4 + i * 2} 0 R >>".encode())
        objects.append(_stream("", b"0 0 1 rg 10 10 50 50 re f"))
    return _pdf(objects)


def test_a_pdf_holding_one_jpeg_gives_its_bytes_unchanged():
    jpeg = _jpeg()
    pdf = pdf_with_jpeg(jpeg)
    assert photo_from_pdf(pdf) == jpeg
    assert photo_for_reading(pdf) == jpeg
    assert photo_for_reading(jpeg) == jpeg  # a JPEG is read as it is


def test_a_pdf_without_a_jpeg_is_rendered_and_several_pages_are_refused():
    rendered = photo_from_pdf(pdf_drawn())
    assert rendered.startswith(b"\xff\xd8\xff")
    image = Image.open(io.BytesIO(rendered))
    assert image.size == (200, 200)  # 1 inch at READ_DPI
    assert image.getpixel((100, 100))[2] > 200  # the blue square
    with pytest.raises(PdfPhotoError, match="2 pages"):
        photo_from_pdf(pdf_drawn(pages=2))
    with pytest.raises(PdfPhotoError, match="Not a readable PDF"):
        photo_from_pdf(b"%PDF-1.4 broken")


class RecordingOcr(FakeOcrProvider):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.images: list[bytes] = []

    def read(self, image, *, ballot):
        self.images.append(image)
        return super().read(image, ballot=ballot)


def test_a_pdf_form_is_kept_as_it_is_and_its_photo_is_read(db, room):
    jpeg = _jpeg(colour=(10, 120, 60))
    pdf = pdf_with_jpeg(jpeg)
    election = election_of(db, room)
    document, created = irev.add_document(db, get_storage(), election=election, pu=room["geo"][PU], image=pdf,
                                          source_url="https://irev-results.example/form.pdf",
                                          inec_uploaded_at=None, is_test_data=True)
    irev.queue_read(db, document, actor_id=None)
    db.commit()
    assert created and document.sha256 == hashlib.sha256(pdf).hexdigest()
    assert get_storage().read(document.storage_key) == pdf  # the original PDF, unchanged
    ocr = RecordingOcr()
    Worker(session_factory=SessionLocal, context=photo_jobs.JobContext(storage=get_storage(), ocr=ocr),
           worker_id="irev-pdf-test").drain()
    assert ocr.images == [jpeg]


# --- R2 storage (moto) -------------------------------------------------------------------------


@pytest.fixture
def r2(monkeypatch):
    moto = pytest.importorskip("moto")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with moto.mock_aws():
        import boto3

        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="irev-test")
        yield R2Storage(bucket="irev-test", endpoint="https://account.r2.cloudflarestorage.com",
                        access_key_id="testing", secret_access_key="testing", client=s3), s3


def test_r2_stores_once_and_never_overwrites(r2):
    storage, s3 = r2
    key = "irev/test/form.jpg"
    assert storage.head(key) is None
    storage.put(key, IMAGE, content_type="image/jpeg")
    storage.put(key, IMAGE, content_type="image/jpeg")  # the same bytes again: fine
    with pytest.raises(StorageError) as exc:
        storage.put(key, other_jpeg(), content_type="image/jpeg")
    assert exc.value.status_code == 409
    assert storage.read(key) == IMAGE
    assert storage.head(key).size == len(IMAGE)


def test_r2_links_are_short_lived_and_signed(monkeypatch):
    # Signing needs no network: the adapter's own client (SigV4, path style).
    storage = R2Storage(bucket="evidence", endpoint="https://acct.r2.cloudflarestorage.com",
                        access_key_id="id", secret_access_key="secret")
    monkeypatch.setattr(settings, "view_link_seconds", 120)
    view = storage.presign_get("irev/test/form.jpg")
    assert view.url.startswith("https://acct.r2.cloudflarestorage.com/evidence/irev/test/form.jpg?")
    assert "X-Amz-Expires=120" in view.url and "X-Amz-Signature=" in view.url
    assert view.expires_at <= datetime.now(timezone.utc) + timedelta(seconds=121)
    sha = hashlib.sha256(IMAGE).hexdigest()
    put = storage.presign_put("photos/x.jpg", sha256=sha, size=len(IMAGE), content_type="image/jpeg")
    assert put.method == "PUT" and "X-Amz-Signature=" in put.url
    assert put.headers["Content-Type"] == "image/jpeg"
    assert put.headers["x-amz-checksum-sha256"] == __import__("base64").b64encode(bytes.fromhex(sha)).decode()


def test_get_storage_builds_r2_from_settings(monkeypatch):
    monkeypatch.setattr(settings, "storage_provider", "r2")
    for name, value in (("r2_account_id", "acct"), ("r2_access_key_id", "id"), ("r2_secret_access_key", "secret"),
                        ("r2_bucket", "evidence"), ("r2_endpoint", None)):
        monkeypatch.setattr(settings, name, value)
    storage = get_storage()
    assert isinstance(storage, R2Storage) and storage.bucket == "evidence"
    assert storage.client.meta.endpoint_url == "https://acct.r2.cloudflarestorage.com"


# --- The scheduler: watch states, the slow pass, the pause switch ---------------------------


def watching(db, room, *codes):
    election = election_of(db, room)
    election.settings = {**(election.settings or {}), "irev_watch_states": list(codes)}
    db.commit()


@pytest.fixture
def jos_elsewhere(monkeypatch, room):
    """Pretend Jos North is in another state (the test geography is all Plateau)."""
    jos_ward = room["geo"]["31-05-01-001"].ward_id
    real = irev_fetch.election_wards

    def wards(db, election):
        return {w: ("20" if w == jos_ward else s) for w, s in real(db, election).items()}

    monkeypatch.setattr(irev_fetch, "election_wards", wards)
    return jos_ward


def ward_lists(fake):
    return [p.split("ward=")[1] for p in fake.paths() if "/pus?ward=" in p]


def test_watch_states_come_first_and_other_states_share_the_slow_pass(db, room, fake, ft, jos_elsewhere,
                                                                      monkeypatch):
    mapped(db, room)
    monkeypatch.setattr(settings, "irev_fetch_every_minutes", 5)
    monkeypatch.setattr(settings, "irev_slow_pass_minutes", 60)
    p = irev_fetch.plan(db, election_of(db, room), datetime.now(timezone.utc))
    # Plateau (watched): both Mikang wards now; Jos North (elsewhere): its share, ceil(1 x 5/60) = 1.
    assert (p.watch_total, p.other_total, len(p.watch), len(p.slow)) == (2, 1, 2, 1)
    report = cycle(db, room, fake, ft)
    lists = ward_lists(fake)
    assert sorted(lists[:2]) == sorted([WARD_01, WARD_02]) and lists[2:] == [WARD_JOS]
    assert (report.watch_checked, report.slow_checked) == (2, 1)
    # Six minutes on: the watch state is due again; Jos North not for an hour.
    fake.requests.clear()
    again = cycle(db, room, fake, ft, now=later(6))
    assert sorted(ward_lists(fake)) == sorted([WARD_01, WARD_02]) and again.slow_checked == 0
    fake.requests.clear()
    cycle(db, room, fake, ft, now=later(61))
    assert WARD_JOS in ward_lists(fake)


def test_the_slow_pass_takes_wards_with_agent_results_first(db, room, fake, ft, monkeypatch):
    mapped(db, room)
    watching(db, room)  # nothing watched: every ward is in the slow pass
    monkeypatch.setattr(settings, "irev_slow_pass_minutes", 15)  # share: ceil(3 x 5/15) = 1 a cycle
    send(agent_for(room, db, "31-05-01-001"), "31-05-01-001")
    cycle(db, room, fake, ft)
    assert ward_lists(fake) == [WARD_JOS]  # the one with an agent result, first


def test_images_only_for_watch_states_and_units_with_an_agent_result(db, room, fake, ft):
    mapped(db, room)
    watching(db, room)  # Plateau not watched
    fake.files["https://cdn.example/31-12-01-001.jpg"] = other_jpeg()
    fake.units[WARD_01] = [{"pu_code": "31/12/01/001", "document": {"url": "https://cdn.example/31-12-01-001.jpg",
                                                                    "updated_at": UPLOADED}}]
    send(agent_for(room, db, PU), PU)
    report = cycle(db, room, fake, ft, wards=[room["geo"][PU].ward_id, room["geo"]["31-12-01-001"].ward_id])
    # Both posted; only the unit with an agent result has its image fetched.
    assert report.documents_fetched == 1 and report.images_not_fetched == 1
    assert "https://cdn.example/31-12-01-001.jpg" not in fake.paths()
    assert db.scalar(select(func.count()).select_from(IrevPosting)) == 2
    page = room["as_admin"].get("/api/v1/inec-comparison/units/31-12-01-001",
                                params={"election": room["election_id"]}).json()
    assert page["status"] == "no_agent" and page["inec_posted"]["image_fetched"] is False
    assert "Its image was not fetched" in page["message"]
    # An agent reports there: the next pass fetches the form from the address
    # already seen, without reading the ward's list again.
    send(agent_for(room, db, "31-12-01-001"), "31-12-01-001")
    fake.requests.clear()
    nxt = cycle(db, room, fake, ft)  # the scheduled cycle
    assert "https://cdn.example/31-12-01-001.jpg" in fake.paths() and nxt.pending_fetched == 1
    assert f"/elections/{E}/pus?ward={WARD_01}" not in fake.paths()
    # Held now: never fetched again.
    fake.requests.clear()
    assert cycle(db, room, fake, ft).pending_fetched == 0
    assert "https://cdn.example/31-12-01-001.jpg" not in fake.paths()


def test_the_admin_pause_stops_everything(db, room, fake, ft, monkeypatch):
    mapped(db, room)
    path = f"/api/v1/elections/{room['election_id']}/irev-pause"
    assert room["as_coord"].put(path, json={"paused": True}).status_code == 403
    r = room["as_admin"].put(path, json={"paused": True, "note": "Checking the mapping"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["paused_by_admin"] is True and body["admin_paused_by"] == "Ada Admin"
    assert body["admin_pause_note"] == "Checking the mapping" and body["paused_until"] is None
    assert body["watch_states"] == [{"code": "31", "name": "Plateau"}]
    # Nothing scheduled, nothing fetched, no press accepted.
    assert irev_fetch.schedule_due(db) == 0
    assert cycle(db, room, fake, ft).skipped == "Paused by an admin." and fake.requests == []
    press = room["as_admin"].post("/api/v1/inec-comparison/check",
                                  json={"election_id": room["election_id"], "scope": "state", "code": "31"}).json()
    assert press["outcome"] == "admin_paused" and not jobs_of(db, irev_fetch.FETCH)
    # A job queued before the pause does nothing either.
    monkeypatch.setattr(irev_fetch, "_client", lambda: client_for(fake, ft))
    irev_fetch.fetch_job(db, {"election_id": room["election_id"]},
                         photo_jobs.JobContext(storage=get_storage(), ocr=None))
    assert fake.requests == []
    assert room["as_admin"].put(path, json={"paused": False}).json()["paused_by_admin"] is False
    actions = db.scalars(select(AuditLog.action).where(AuditLog.action.like("irev.fetch_admin%"))).all()
    assert sorted(actions) == ["irev.fetch_admin_paused", "irev.fetch_admin_resumed"]
    assert irev_fetch.schedule_due(db) == 1


def test_a_pause_takes_effect_in_the_middle_of_a_pass(db, room, fake, ft):
    mapped(db, room)
    real = fake.handler
    seen = []

    def pausing(request):
        if "/pus" in request.url.path and not seen:
            seen.append(1)
            with SessionLocal() as other:
                other.get(IrevSource, uuid.UUID(room["election_id"])).paused_by_admin = True
                other.commit()
        return real(request)

    client = irev_fetch.IrevClient(base="https://irev.example/api/v1", max_rps=2.0,
                                   transport=httpx.MockTransport(pausing), sleep=ft.sleep, clock=ft.clock)
    try:
        report = irev_fetch.run_cycle(db, get_storage(), election_of(db, room), client=client)
    finally:
        client.close()
    assert report.stopped_by_admin is True and report.wards_checked == 1 and report.wards_left == 2
    assert len(ward_lists(fake)) == 1


def test_a_429_in_the_middle_of_a_pass_stops_it(db, room, fake, ft):
    mapped(db, room)
    cycle(db, room, fake, ft)  # wards matched
    fake.requests.clear()
    fake.fail["/pus?ward="] = [httpx.Response(200, json={"success": True, "data": []}),
                               httpx.Response(429, headers={"retry-after": "60"})]
    report = cycle(db, room, fake, ft, now=later())
    assert report.blocked.startswith("HTTP 429") and report.wards_checked == 1
    # Stopped at once: two ward lists asked for, never the third, never retried.
    assert len(fake.requests) == 2
    s = source_of(db, room)
    assert s.paused_until is not None and s.pause_reason.startswith("HTTP 429")
    assert irev_fetch.schedule_due(db) == 0
