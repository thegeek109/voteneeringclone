"""Photo registration, local signed uploads, confirmation and audited viewing
(needs TEST_DATABASE_URL, except the client_ip tests)."""

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select
from starlette.requests import Request

from app.api.deps import client_ip
from app.core.config import settings
from app.models.agents import AgentAssignment, AuditLog
from app.models.evidence import EvidencePhoto, PhotoStatus
from app.services.agents import assign
from app.services.elections import load_election
from conftest import current_election_id

SAMPLE = json.loads(
    (Path(__file__).parent / "sample-data" / "test-election.json").read_text(encoding="utf-8")
)
JPEG = b"\xff\xd8\xff\xe0" + b"EC8A test photo " * 1000 + b"\xff\xd9"



# Agents send for the election held today (Lagos date) and must name it.
pytestmark = pytest.mark.usefixtures("on_current_election_day")

def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture
def store_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_local_dir", tmp_path / "uploads")
    monkeypatch.setattr(settings, "storage_provider", "local")
    return tmp_path / "uploads"


@pytest.fixture
def setup(db, geo, make_user, client_as, store_dir):
    load_election(db, SAMPLE, actor_id=None)
    admin = make_user("admin", email="admin@example.com")
    agent = make_user("agent", phone="+2348030000021")
    assign(db, agent, geo["31-12-02-006"], actor_id=admin.id)
    db.commit()
    return {"admin": admin, "agent": agent, "phone": client_as(agent), "geo": geo}


def body(data: bytes = JPEG, **overrides) -> dict:
    raw = {
        "election_id": current_election_id(),
        "client_id": str(uuid.uuid4()),
        "pu_code": "31-12-02-006",
        "sha256": sha(data),
        "size": len(data),
        "content_type": "image/jpeg",
        "captured_at": now().isoformat(),
        "latitude": 9.5,
        "longitude": 9.9,
        "gps_accuracy_m": 12.0,
    }
    raw.update(overrides)
    return raw


def put(client, upload: dict, data: bytes, content_type: str | None = None):
    headers = dict(upload["headers"])
    if content_type is not None:
        headers["Content-Type"] = content_type
    return client.request(upload["method"], upload["url"], content=data, headers=headers)


def audit_count(db, action: str) -> int:
    return db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == action))


# --- Register ------------------------------------------------------------------------


def test_register_upload_confirm(db, setup, store_dir):
    phone = setup["phone"]
    request = body()
    first = phone.post("/api/v1/me/photos", json=request)
    assert first.status_code == 201, first.text
    photo = first.json()
    assert photo["status"] == "awaiting_upload"
    assert photo["upload"]["method"] == "PUT"
    assert photo["upload"]["headers"] == {"Content-Type": "image/jpeg"}
    assert photo["upload"]["url"].startswith("/api/v1/dev-storage/upload?token=")

    assert put(phone, photo["upload"], JPEG).status_code == 200
    confirmed = phone.post(f"/api/v1/me/photos/{photo['id']}/uploaded")
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "stored"
    assert confirmed.json()["stored_at"] is not None

    row = db.scalar(select(EvidencePhoto))
    assert row.storage_key == f"ec8a/{row.election_id}/31-12-02-006/{row.id}.jpg"
    assert (store_dir / row.storage_key).read_bytes() == JPEG
    assert (row.latitude, row.longitude, row.gps_accuracy_m) == (9.5, 9.9, 12.0)
    assert audit_count(db, "photo.registered") == 1
    assert audit_count(db, "photo.stored") == 1


def test_every_step_can_be_repeated(db, setup):
    phone = setup["phone"]
    request = body()
    photo = phone.post("/api/v1/me/photos", json=request).json()
    again = phone.post("/api/v1/me/photos", json=request)
    assert again.status_code == 200
    assert again.json()["id"] == photo["id"]
    assert again.json()["upload"] is not None  # a fresh link while not stored

    assert put(phone, photo["upload"], JPEG).status_code == 200
    assert put(phone, again.json()["upload"], JPEG).status_code == 200  # same bytes: fine
    for _ in range(2):
        assert phone.post(f"/api/v1/me/photos/{photo['id']}/uploaded").json()["status"] == "stored"
    stored = phone.post("/api/v1/me/photos", json=request).json()
    assert stored["status"] == "stored" and stored["upload"] is None

    assert db.scalar(select(func.count()).select_from(EvidencePhoto)) == 1
    assert audit_count(db, "photo.registered") == 1
    assert audit_count(db, "photo.stored") == 1


def test_same_client_id_with_different_details_is_refused(db, setup, make_user, client_as):
    request = body()
    setup["phone"].post("/api/v1/me/photos", json=request)
    changed = {**request, "sha256": sha(b"other"), "size": 5}
    assert setup["phone"].post("/api/v1/me/photos", json=changed).status_code == 409
    other = make_user("agent", phone="+2348030000022")
    assign(db, other, setup["geo"]["31-12-02-007"], actor_id=setup["admin"].id)
    db.commit()
    stolen = {**request, "pu_code": "31-12-02-007"}
    assert client_as(other).post("/api/v1/me/photos", json=stolen).status_code == 409


@pytest.mark.parametrize(
    ("overrides", "code", "text"),
    [
        ({"content_type": "image/png"}, 415, "Only JPEG"),
        ({"size": 20_000_001}, 413, "the limit is 20,000,000"),
        ({"pu_code": "31-12-02-007"}, 403, "not assigned to you"),
        ({"pu_code": "31-99-99-999"}, 404, "not on our list"),
    ],
)
def test_register_refusals(db, setup, overrides, code, text):
    response = setup["phone"].post("/api/v1/me/photos", json=body(**overrides))
    assert response.status_code == code
    assert text in response.json()["detail"]
    assert db.scalar(select(func.count()).select_from(EvidencePhoto)) == 0


def test_bad_hash_or_naive_time_is_a_validation_error(setup):
    assert setup["phone"].post("/api/v1/me/photos", json=body(sha256="xyz")).status_code == 422
    naive = body(captured_at=datetime.now().replace(tzinfo=None).isoformat())
    assert setup["phone"].post("/api/v1/me/photos", json=naive).status_code == 422


def test_photo_size_limit_is_an_election_setting(db, setup):
    raw = json.loads(json.dumps(SAMPLE))
    raw["settings"]["photo_max_bytes"] = 1_000_000
    load_election(db, raw, actor_id=None)
    response = setup["phone"].post("/api/v1/me/photos", json=body(size=1_000_001))
    assert response.status_code == 413


def small_limit(db, limit=1_000_000):
    raw = json.loads(json.dumps(SAMPLE))
    raw["settings"]["photo_max_bytes"] = limit
    load_election(db, raw, actor_id=None)


def test_a_shrunk_over_limit_photo_is_recorded(db, setup, store_dir):
    small_limit(db)
    original = sha(b"the camera's 1.5 MB original")
    request = body(shrunk=True, original_size=1_500_000, original_sha256=original.upper())
    r = setup["phone"].post("/api/v1/me/photos", json=request)
    assert r.status_code == 201, r.text
    assert r.json()["shrunk"] is True
    # The shrunk file itself goes through the usual upload and confirm.
    assert put(setup["phone"], r.json()["upload"], JPEG).status_code == 200
    assert setup["phone"].post(f"/api/v1/me/photos/{r.json()['id']}/uploaded").status_code == 200
    row = db.scalar(select(EvidencePhoto))
    assert (row.shrunk, row.original_size_bytes, row.original_sha256) == (True, 1_500_000, original)
    entry = db.scalar(select(AuditLog).where(AuditLog.action == "photo.registered"))
    assert entry.details["shrunk"] is True
    assert entry.details["original_size"] == 1_500_000
    # A retry with the same details is the same photo; different ones are refused.
    assert setup["phone"].post("/api/v1/me/photos", json=request).status_code == 200
    unmarked = {**request, "shrunk": False, "original_size": None, "original_sha256": None}
    assert setup["phone"].post("/api/v1/me/photos", json=unmarked).status_code == 409


def test_a_photo_within_the_limit_is_never_shrunk(db, setup):
    r = setup["phone"].post("/api/v1/me/photos", json=body(
        shrunk=True, original_size=19_000_000, original_sha256=sha(b"original")))
    assert r.status_code == 422
    assert "must be sent unchanged" in r.json()["detail"]
    assert db.scalar(select(func.count()).select_from(EvidencePhoto)) == 0


@pytest.mark.parametrize("extra", [
    {"shrunk": True},  # no record of the original
    {"shrunk": True, "original_size": 30_000_000},
    {"original_size": 30_000_000, "original_sha256": "a" * 64},  # not marked shrunk
])
def test_the_shrunk_record_must_be_complete(db, setup, extra):
    assert setup["phone"].post("/api/v1/me/photos", json=body(**extra)).status_code == 422


def test_a_shrunk_photo_must_still_fit_the_limit(db, setup):
    small_limit(db)
    r = setup["phone"].post("/api/v1/me/photos", json=body(
        size=1_200_000, shrunk=True, original_size=4_000_000, original_sha256=sha(b"o")))
    assert r.status_code == 413


def test_an_ordinary_photo_is_not_shrunk(db, setup):
    r = setup["phone"].post("/api/v1/me/photos", json=body())
    assert r.json()["shrunk"] is False
    row = db.scalar(select(EvidencePhoto))
    assert (row.shrunk, row.original_size_bytes, row.original_sha256) == (False, None, None)


def move_agent(db, setup, *, held_from: timedelta, ended: timedelta):
    """Agent held 31-12-02-006 from ``held_from`` ago until ``ended`` ago, then moved."""
    agent, geo = setup["agent"], setup["geo"]
    first = db.scalar(select(AgentAssignment).where(AgentAssignment.agent_id == agent.id))
    assign(db, agent, geo["31-12-01-001"], actor_id=setup["admin"].id)
    db.commit()
    first.assigned_at = now() - held_from
    first.ended_at = now() - ended
    db.commit()
    return first


def test_photo_taken_before_a_recent_move_is_accepted_with_an_audit_note(db, setup):
    first = move_agent(db, setup, held_from=timedelta(hours=5), ended=timedelta(hours=1))
    taken = now() - timedelta(hours=2)
    response = setup["phone"].post("/api/v1/me/photos", json=body(captured_at=taken.isoformat()))
    assert response.status_code == 201, response.text

    note = db.scalar(select(AuditLog).where(AuditLog.action == "photo.accepted_on_ended_assignment"))
    assert note is not None
    assert note.entity_id == response.json()["id"]
    assert note.actor_id == setup["agent"].id
    assert note.details["assignment_id"] == str(first.id)
    assert note.details["pu_code"] == "31-12-02-006"
    assert note.details["captured_at"] == taken.isoformat()
    # The new PU is held now: accepted with no note.
    assert setup["phone"].post("/api/v1/me/photos", json=body(pu_code="31-12-01-001")).status_code == 201
    assert audit_count(db, "photo.accepted_on_ended_assignment") == 1


def test_assignment_that_ended_over_24_hours_ago_is_not_used(db, setup):
    move_agent(db, setup, held_from=timedelta(hours=30), ended=timedelta(hours=25))
    taken = now() - timedelta(hours=26)
    response = setup["phone"].post("/api/v1/me/photos", json=body(captured_at=taken.isoformat()))
    assert response.status_code == 403
    assert "not assigned to you" in response.json()["detail"]
    assert audit_count(db, "photo.accepted_on_ended_assignment") == 0


def test_capture_time_outside_the_ended_assignment_is_refused(db, setup):
    move_agent(db, setup, held_from=timedelta(hours=5), ended=timedelta(hours=1))
    after_move = now() - timedelta(minutes=30)
    before_held = now() - timedelta(hours=6)
    for taken in (after_move, before_held):
        response = setup["phone"].post("/api/v1/me/photos", json=body(captured_at=taken.isoformat()))
        assert response.status_code == 403
    assert db.scalar(select(func.count()).select_from(EvidencePhoto)) == 0


def test_capture_time_in_the_future_is_refused(db, setup):
    # Even for the PU the agent holds now: a clock this far ahead is wrong.
    ahead = now() + timedelta(minutes=10)
    response = setup["phone"].post("/api/v1/me/photos", json=body(captured_at=ahead.isoformat()))
    assert response.status_code == 422
    assert "ahead of the server's clock" in response.json()["detail"]
    # ...and it cannot be used to reach an ended assignment either.
    move_agent(db, setup, held_from=timedelta(hours=5), ended=timedelta(hours=1))
    assert setup["phone"].post("/api/v1/me/photos", json=body(captured_at=ahead.isoformat())).status_code == 422
    assert db.scalar(select(func.count()).select_from(EvidencePhoto)) == 0


def test_a_phone_clock_slightly_ahead_is_tolerated(setup):
    slightly = now() + timedelta(seconds=60)
    assert setup["phone"].post("/api/v1/me/photos", json=body(captured_at=slightly.isoformat())).status_code == 201


def test_an_unknown_election_is_refused(db, geo, make_user, client_as, store_dir):
    agent = make_user("agent", phone="+2348030000023")
    response = client_as(agent).post("/api/v1/me/photos", json=body(election_id=str(uuid.uuid4())))
    assert response.status_code == 404
    assert response.json()["detail"] == "Election not found"
    missing = body()
    del missing["election_id"]
    assert client_as(agent).post("/api/v1/me/photos", json=missing).status_code == 422


# --- The signed upload link ----------------------------------------------------------


def register(setup, data: bytes = JPEG, **overrides) -> dict:
    response = setup["phone"].post("/api/v1/me/photos", json=body(data, **overrides))
    assert response.status_code == 201, response.text
    return response.json()


def test_upload_must_be_exactly_what_was_registered(setup, store_dir):
    phone = setup["phone"]
    photo = register(setup)
    upload = photo["upload"]
    tampered = JPEG[:-1] + b"\x00"
    assert put(phone, upload, tampered).status_code == 400  # same size, other bytes
    assert put(phone, upload, JPEG[:-1]).status_code == 400  # wrong size
    assert put(phone, upload, JPEG + b"extra").status_code == 400  # too long
    assert put(phone, upload, JPEG, content_type="image/png").status_code == 415
    assert not any(store_dir.rglob("*.jpg"))
    assert phone.post(f"/api/v1/me/photos/{photo['id']}/uploaded").status_code == 409


def test_upload_must_be_a_jpeg(setup):
    not_jpeg = b"GIF89a" + b"x" * 500
    photo = register(setup, not_jpeg)
    response = put(setup["phone"], photo["upload"], not_jpeg)
    assert response.status_code == 415
    assert "not a JPEG" in response.json()["detail"]


def test_upload_link_must_be_genuine_and_current(setup, monkeypatch):
    phone = setup["phone"]
    photo = register(setup)
    forged = {**photo["upload"], "url": photo["upload"]["url"][:-3] + "abc"}
    assert put(phone, forged, JPEG).status_code == 403
    monkeypatch.setattr(settings, "upload_link_minutes", -1)
    expired = phone.post("/api/v1/me/photos", json=body()).json()["upload"]
    response = put(phone, expired, JPEG)
    assert response.status_code == 403
    assert "expired" in response.json()["detail"]


def test_a_stored_file_is_never_overwritten(db, setup, store_dir):
    phone = setup["phone"]
    photo = register(setup)
    key = db.get(EvidencePhoto, uuid.UUID(photo["id"])).storage_key
    path = store_dir / key
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xd8\xff already here")
    assert put(phone, photo["upload"], JPEG).status_code == 409
    assert path.read_bytes() == b"\xff\xd8\xff already here"


def test_dev_storage_is_off_unless_storage_is_local(setup, monkeypatch):
    photo = register(setup)
    monkeypatch.setattr(settings, "storage_provider", "r2")
    assert put(setup["phone"], photo["upload"], JPEG).status_code == 404


def test_only_the_agent_who_registered_can_confirm(db, setup, make_user, client_as):
    photo = register(setup)
    put(setup["phone"], photo["upload"], JPEG)
    other = make_user("agent", phone="+2348030000024")
    assert client_as(other).post(f"/api/v1/me/photos/{photo['id']}/uploaded").status_code == 404
    admin = client_as(setup["admin"])
    assert admin.post(f"/api/v1/me/photos/{photo['id']}/uploaded").status_code == 403


# --- Viewing -----------------------------------------------------------------------------


def stored_photo(setup) -> dict:
    photo = register(setup)
    put(setup["phone"], photo["upload"], JPEG)
    setup["phone"].post(f"/api/v1/me/photos/{photo['id']}/uploaded")
    return photo


def test_staff_in_scope_view_the_original_and_it_is_audited(db, setup, make_user, client_as):
    photo = stored_photo(setup)
    admin = client_as(setup["admin"])
    link = admin.get(f"/api/v1/photos/{photo['id']}/view", headers={"X-Forwarded-For": "1.2.3.4"})
    assert link.status_code == 200
    image = admin.get(link.json()["url"])
    assert image.status_code == 200
    assert image.content == JPEG
    assert image.headers["content-type"] == "image/jpeg"
    assert "no-store" in image.headers["cache-control"]

    entry = db.scalar(select(AuditLog).where(AuditLog.action == "photo.viewed"))
    assert entry.actor_id == setup["admin"].id
    assert entry.details == {"pu_code": "31-12-02-006"}
    # The test client is not a trusted proxy, so its X-Forwarded-For is ignored.
    assert entry.ip != "1.2.3.4"

    geo = setup["geo"]
    inside = make_user("coordinator", email="in@example.com", scope_ward_id=geo["31-12-02-006"].ward_id)
    outside = make_user("coordinator", email="out@example.com", scope_lga_id=geo["31-05-01-001"].ward.lga_id)
    assert client_as(inside).get(f"/api/v1/photos/{photo['id']}/view").status_code == 200
    assert client_as(outside).get(f"/api/v1/photos/{photo['id']}/view").status_code == 404
    assert setup["phone"].get(f"/api/v1/photos/{photo['id']}/view").status_code == 403
    assert audit_count(db, "photo.viewed") == 2


def test_coordinator_outside_the_area_gets_404_not_403(db, setup, make_user, client_as):
    """Out-of-scope photos look exactly like missing ones, and nothing is audited."""
    photo = stored_photo(setup)
    geo = setup["geo"]
    other_lga = make_user("coordinator", email="lga@example.com", scope_lga_id=geo["31-05-01-001"].ward.lga_id)
    # Same LGA (Mikang) as the photo's PU, but a different ward.
    other_ward = make_user("coordinator", email="ward@example.com", scope_ward_id=geo["31-12-01-001"].ward_id)
    missing = client_as(other_lga).get(f"/api/v1/photos/{uuid.uuid4()}/view")
    for coordinator in (other_lga, other_ward):
        response = client_as(coordinator).get(f"/api/v1/photos/{photo['id']}/view")
        assert response.status_code == 404
        assert response.json() == missing.json()
    assert audit_count(db, "photo.viewed") == 0


def test_view_link_expires_and_cannot_upload(setup, client_as, monkeypatch):
    photo = stored_photo(setup)
    admin = client_as(setup["admin"])
    monkeypatch.setattr(settings, "view_link_seconds", -1)
    url = admin.get(f"/api/v1/photos/{photo['id']}/view").json()["url"]
    assert admin.get(url).status_code == 403
    monkeypatch.setattr(settings, "view_link_seconds", 300)
    url = admin.get(f"/api/v1/photos/{photo['id']}/view").json()["url"]
    # A view token is not an upload token.
    upload_url = url.replace("/object?", "/upload?")
    response = admin.put(upload_url, content=JPEG, headers={"Content-Type": "image/jpeg"})
    assert response.status_code == 403


def test_photo_not_uploaded_yet_cannot_be_viewed(setup, client_as):
    photo = register(setup)
    response = client_as(setup["admin"]).get(f"/api/v1/photos/{photo['id']}/view")
    assert response.status_code == 409
    assert client_as(setup["admin"]).get(f"/api/v1/photos/{uuid.uuid4()}/view").status_code == 404


# --- client_ip ------------------------------------------------------------------------------


def make_request(peer: str, forwarded: str | None = None, real_ip: str | list[str] | None = None) -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    for value in [real_ip] if isinstance(real_ip, str) else (real_ip or []):
        headers.append((b"x-real-ip", value.encode()))
    return Request({"type": "http", "client": (peer, 1234), "headers": headers})


def test_client_ip_ignores_forwarded_for_from_strangers():
    assert client_ip(make_request("203.0.113.9", "1.2.3.4")) == "203.0.113.9"


def test_client_ip_reads_ipv4_mapped_addresses_as_ipv4():
    # A dual-stack socket (app.serve) reports IPv4 callers as ::ffff:a.b.c.d.
    assert client_ip(make_request("::ffff:203.0.113.9", "1.2.3.4")) == "203.0.113.9"
    assert client_ip(make_request("::ffff:127.0.0.1", "102.89.1.7")) == "102.89.1.7"
    assert client_ip(make_request("127.0.0.1", "::ffff:102.89.1.7")) == "102.89.1.7"


def test_client_ip_believes_our_own_proxy():
    assert client_ip(make_request("127.0.0.1", "102.89.1.7")) == "102.89.1.7"
    # The right-most address that is not ours: a phone cannot spoof by adding its own.
    assert client_ip(make_request("127.0.0.1", "6.6.6.6, 102.89.1.7")) == "102.89.1.7"
    assert client_ip(make_request("::1", "102.89.1.7, 127.0.0.1")) == "102.89.1.7"


def test_client_ip_falls_back_to_the_peer():
    assert client_ip(make_request("127.0.0.1")) == "127.0.0.1"
    assert client_ip(make_request("127.0.0.1", "not-an-ip")) == "127.0.0.1"
    assert client_ip(make_request("testclient", "1.2.3.4")) == "testclient"


def test_client_ip_uses_the_configured_proxies(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxies", "10.0.0.0/8")
    assert client_ip(make_request("10.1.2.3", "102.89.1.7")) == "102.89.1.7"
    assert client_ip(make_request("127.0.0.1", "102.89.1.7")) == "127.0.0.1"


def test_client_ip_reads_the_edge_header_from_our_proxies(monkeypatch):
    # Railway: phone -> edge (sets X-Real-IP) -> web proxy (adds the edge to
    # X-Forwarded-For) -> API. X-Forwarded-For alone gives the edge.
    monkeypatch.setattr(settings, "trusted_proxies", "10.0.0.0/8,fd00::/8")
    railway = dict(forwarded="102.89.1.7, 46.151.193.241", real_ip="102.89.1.7")
    assert client_ip(make_request("fd12::5", **railway)) == "46.151.193.241"  # header not configured
    monkeypatch.setattr(settings, "client_ip_header", "X-Real-IP")
    assert client_ip(make_request("fd12::5", **railway)) == "102.89.1.7"
    assert client_ip(make_request("::ffff:10.0.0.4", real_ip="::ffff:102.89.1.7")) == "102.89.1.7"


def test_client_ip_header_is_ignored_from_strangers_and_when_unclear(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxies", "10.0.0.0/8")
    monkeypatch.setattr(settings, "client_ip_header", "X-Real-IP")
    # Straight from the internet: nobody's header is believed.
    assert client_ip(make_request("203.0.113.9", "1.2.3.4", real_ip="1.2.3.4")) == "203.0.113.9"
    # Not one address: fall back to X-Forwarded-For.
    assert client_ip(make_request("10.0.0.4", "102.89.1.7", real_ip="not-an-ip")) == "102.89.1.7"
    assert client_ip(make_request("10.0.0.4", "102.89.1.7", real_ip=["1.1.1.1", "2.2.2.2"])) == "102.89.1.7"
    assert client_ip(make_request("10.0.0.4", "102.89.1.7", real_ip="1.1.1.1, 2.2.2.2")) == "102.89.1.7"
