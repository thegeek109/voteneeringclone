"""Submission and review hardening from the pre-election audit (needs a test
database): figure limits, late arrivals, election_id required, retries in
flight, findings that need a person, append-only tables, arrivals by date,
paging, audit rows, the docs pages and the photo cap."""

import copy
import hashlib
import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError

from app.core.config import settings
from app.models.agents import AgentAssignment, AuditLog
from app.models.election import Election
from app.services import elections as election_service
from app.services import photo_jobs
from app.services.agents import assign
from app.services.elections import LAGOS, load_election
from app.services.ocr import FakeOcrProvider
from app.services.storage import get_storage
from app.worker import Worker

DATA = Path(__file__).parent / "sample-data"
SAMPLE = json.loads((DATA / "test-election.json").read_text(encoding="utf-8"))
SHEET = (DATA / "tiny-sheet.jpg").read_bytes()
DAY = date.fromisoformat(SAMPLE["election_date"])
PU, SAME_WARD_PU, OTHER_WARD_PU, OTHER_WARD_PU_2 = "31-12-02-006", "31-12-02-007", "31-12-01-001", "31-12-01-002"
OTHER_LGA_PU = "31-05-01-001"
FIELDS = {"registered": 812, "accredited": 412, "issued": 450, "unused": 45,
          "spoiled": 3, "rejected": 7, "valid": 395, "used": 405}
PARTIES = {"ADC": 12, "APC": 140, "LP": 20, "NDC": 8, "PDP": 190, "OTHERS": 25}


def now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def local_photo_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_provider", "local")
    monkeypatch.setattr(settings, "storage_local_dir", tmp_path / "uploads")


@pytest.fixture(autouse=True)
def lagos_day(monkeypatch):
    day = {"today": DAY}
    monkeypatch.setattr(election_service, "lagos_today", lambda now=None: day["today"])
    return day


def load(db, **over) -> str:
    spec = copy.deepcopy(SAMPLE)
    extra = over.pop("settings", {})
    spec.update(over)
    spec["settings"] = {**spec.get("settings", {}),
                        "checkin_opens_at": (now() - timedelta(days=60)).isoformat(), **extra}
    eid = str(load_election(db, spec, actor_id=None).election_id)
    db.commit()
    return eid


@pytest.fixture
def room(db, geo, make_user, client_as):
    eid = load(db)
    admin = make_user("admin", email="admin@example.com", full_name="Ada Admin")
    coord = make_user("coordinator", email="mikang@example.com", full_name="Mikang Coordinator",
                      scope_lga_id=geo[PU].ward.lga_id)
    return {"db": db, "geo": geo, "eid": eid, "admin": admin, "as_admin": client_as(admin),
            "as_coord": client_as(coord), "make_user": make_user, "client_as": client_as}


_phones = iter(range(100, 999))


def agent(room, pu=PU):
    a = room["make_user"]("agent", phone=f"+2348030000{next(_phones)}", full_name=f"Agent {pu}")
    assign(room["db"], a, room["geo"][pu], actor_id=room["admin"].id)
    room["db"].commit()
    return a, room["client_as"](a)


def jpeg() -> bytes:
    comment = f"hardening {uuid.uuid4()}".encode()
    return SHEET[:2] + b"\xff\xfe" + (len(comment) + 2).to_bytes(2, "big") + comment + SHEET[2:]


def drain(fields=None, parties=None):
    from app.db.session import SessionLocal

    p = {**PARTIES, **(parties or {})}
    ocr = {"fields": fields or FIELDS, "parties": {**{c: v for c, v in p.items() if c != "OTHERS"}, "A": p["OTHERS"]}}
    Worker(session_factory=SessionLocal,
           context=photo_jobs.JobContext(storage=get_storage(), ocr=FakeOcrProvider(ocr)),
           worker_id="hardening").drain()


def register(phone, pu, eid, *, captured_at=None):
    content = jpeg()
    payload = {"client_id": str(uuid.uuid4()), "pu_code": pu, "sha256": hashlib.sha256(content).hexdigest(),
               "size": len(content), "content_type": "image/jpeg",
               "captured_at": (captured_at or now()).isoformat()}
    if eid is not None:
        payload["election_id"] = eid
    return phone.post("/api/v1/me/photos", json=payload), content


def photo(phone, pu, eid, *, read=True, captured_at=None, fields=None, parties=None) -> str:
    r, content = register(phone, pu, eid, captured_at=captured_at)
    assert r.status_code == 201, r.text
    p = r.json()
    up = p["upload"]
    assert phone.request(up["method"], up["url"], content=content, headers=up["headers"]).status_code == 200
    assert phone.post(f"/api/v1/me/photos/{p['id']}/uploaded").status_code == 200
    if read:
        drain(fields, parties)
    return p["id"]


def body(eid, photo_id=None, *, pu=PU, fields=None, parties=None, key=None, **extra) -> dict:
    b = {"idempotency_key": key or str(uuid.uuid4()), "fields": {**FIELDS, **(fields or {})},
         "parties": {**PARTIES, **(parties or {})}, "photo_id": photo_id,
         "submitted_at": now().isoformat(), "pu_code": pu, **extra}
    if eid is not None:
        b["election_id"] = eid
    return b


def send(room, phone, pu=PU, **kw):
    pid = photo(phone, pu, room["eid"], fields={**FIELDS, **kw.get("fields", {})},
                parties=kw.get("parties"))
    r = phone.post("/api/v1/me/results", json=body(room["eid"], pid, pu=pu, **kw))
    assert r.status_code == 201, r.text
    return r.json()


def correct(room, phone, result_id, pu=PU, reason="Misread the PDP figure", **kw):
    pid = photo(phone, pu, room["eid"], fields={**FIELDS, **kw.get("fields", {})}, parties=kw.get("parties"))
    b = {k: v for k, v in body(room["eid"], pid, pu=pu, **kw).items() if k != "pu_code"}
    return phone.post(f"/api/v1/me/results/{result_id}/corrections", json={**b, "reason": reason})


def codes(version: dict) -> list[str]:
    return [f["code"] for f in version["findings"]]


def review(c, rid, action, vid, reason=None):
    return c.post(f"/api/v1/results/{rid}/review", json={"action": action, "version_id": vid, "reason": reason})


def audits(db, action: str) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == action))


def parallel(fns):
    start = threading.Barrier(len(fns))

    def run(fn):
        start.wait()
        return fn()

    with ThreadPoolExecutor(len(fns)) as ex:
        return [f.result() for f in [ex.submit(run, fn) for fn in fns]]


# --- 1. Figures have a ceiling; no stored value breaks a summary -------------------------------


def test_figures_above_one_million_are_refused(room):
    _, phone = agent(room)
    pid = photo(phone, PU, room["eid"])
    r = phone.post("/api/v1/me/results", json=body(room["eid"], pid, parties={"PDP": 1_000_001}))
    assert r.status_code == 422
    r = phone.post("/api/v1/me/results", json=body(room["eid"], pid, fields={"registered": 1_000_001}))
    assert r.status_code == 422
    r = phone.post("/api/v1/me/results", json=body(room["eid"], pid, parties={"PDP": 1_000_000}))
    assert r.status_code == 201, r.text


def test_a_huge_stored_figure_does_not_break_the_summaries(room, pg_engine):
    db = room["db"]
    _, phone = agent(room)
    sent = send(room, phone)
    db.commit()
    # Only the owner can switch the trigger off (pg_engine: the owner's connection).
    with pg_engine.begin() as owner:
        owner.execute(text("ALTER TABLE result_versions DISABLE TRIGGER USER"))
        owner.execute(text("UPDATE result_versions SET figures = jsonb_set(figures, '{parties,PDP}', '3000000000') "
                           "WHERE id = :v"), {"v": sent["version"]["id"]})
        owner.execute(text("UPDATE result_versions SET figures = jsonb_set(figures, '{fields,valid}', '99999999999') "
                           "WHERE id = :v"), {"v": sent["version"]["id"]})
        owner.execute(text("ALTER TABLE result_versions ENABLE TRIGGER USER"))
    ward = room["geo"][PU].ward_id
    for path in ("/api/v1/results/summary", f"/api/v1/results/summary?ward={ward}"):
        r = room["as_admin"].get(path)
        assert r.status_code == 200, r.text


# --- 2. Late arrivals ---------------------------------------------------------------------------


def test_the_default_deadline_is_23_59_the_day_after(db):
    election = Election(name="x", election_date=DAY, settings={})
    close = election_service.submissions_close_at(election)
    assert close.astimezone(LAGOS).date() == DAY + timedelta(days=1)
    assert close.astimezone(LAGOS).strftime("%H:%M") == "23:59"


def test_photos_are_accepted_long_after_the_election(room, lagos_day):
    _, phone = agent(room)
    lagos_day["today"] = DAY + timedelta(days=30)
    r, _ = register(phone, PU, room["eid"])
    assert r.status_code == 201, r.text


def test_nothing_is_accepted_before_the_election_date(room, lagos_day):
    _, phone = agent(room)
    lagos_day["today"] = DAY - timedelta(days=1)
    r, _ = register(phone, PU, room["eid"])
    assert r.status_code == 404


def test_a_result_after_the_deadline_is_accepted_and_flagged(room, lagos_day):
    db = room["db"]
    eid = load(db, settings={"submissions_close_at": (now() - timedelta(minutes=1)).isoformat()})
    assert eid == room["eid"]
    _, phone = agent(room)
    lagos_day["today"] = DAY + timedelta(days=3)
    sent = send(room, phone)
    assert "sent_after_deadline" in codes(sent["version"])
    assert sent["version"]["status"] == "flagged"
    # Re-checks keep it.
    drain()
    detail = room["as_admin"].get(f"/api/v1/results/{sent['result_id']}").json()
    assert "sent_after_deadline" in codes(detail["current_version"])
    r = correct(room, phone, sent["result_id"])
    assert r.status_code == 201, r.text
    assert "sent_after_deadline" in codes(r.json()["version"])


def test_a_result_before_the_deadline_has_no_late_finding(room):
    _, phone = agent(room)
    sent = send(room, phone)
    assert "sent_after_deadline" not in codes(sent["version"])


def test_an_admin_can_move_the_deadline(room, client_as, make_user):
    new = (now() + timedelta(days=2)).replace(microsecond=0)
    path = f"/api/v1/elections/{room['eid']}/submissions-close"
    assert room["as_coord"].put(path, json={"submissions_close_at": new.isoformat()}).status_code == 403
    r = room["as_admin"].put(path, json={"submissions_close_at": new.isoformat()})
    assert r.status_code == 200, r.text
    assert datetime.fromisoformat(r.json()["submissions_close_at"]) == new
    assert audits(room["db"], "election.submissions_close_changed") == 1
    r = room["as_admin"].put(path, json={"submissions_close_at": None})
    assert r.status_code == 200
    room["db"].expire_all()
    e = room["db"].get(Election, uuid.UUID(room["eid"]))
    assert election_service.submissions_close_at(e).astimezone(LAGOS).date() == DAY + timedelta(days=1)


def test_election_day_keeps_past_elections_the_phone_still_holds(room, lagos_day):
    _, phone = agent(room)
    lagos_day["today"] = DAY + timedelta(days=3)
    assert phone.get("/api/v1/me/election-day").json()["elections"] == []
    day = phone.get(f"/api/v1/me/election-day?include={room['eid']}").json()
    assert [(e["id"], e["on_day"]) for e in day["elections"]] == [(room["eid"], False)]
    assert phone.get(f"/api/v1/me/election?election={room['eid']}").status_code == 200
    lagos_day["today"] = DAY - timedelta(days=1)
    assert phone.get(f"/api/v1/me/election-day?include={room['eid']}").json()["elections"] == []
    assert phone.get(f"/api/v1/me/election?election={room['eid']}").status_code == 404


def test_check_in_only_on_the_election_date(room, lagos_day):
    _, phone = agent(room)
    lagos_day["today"] = DAY + timedelta(days=1)
    r = phone.post("/api/v1/me/check-in", json={"idempotency_key": str(uuid.uuid4()), "pu_code": PU,
                                                "pressed_at": now().isoformat()})
    assert r.status_code == 409, r.text
    assert "no election today" in r.json()["detail"].lower()


# --- 3. election_id is required -------------------------------------------------------------------


def test_photos_results_and_corrections_must_name_the_election(room):
    _, phone = agent(room)
    r, _ = register(phone, PU, None)
    assert r.status_code == 422
    sent = send(room, phone)
    pid = photo(phone, PU, room["eid"])
    r = phone.post("/api/v1/me/results", json=body(None, pid, pu=SAME_WARD_PU))
    assert r.status_code == 422
    b = {k: v for k, v in body(None, pid).items() if k != "pu_code"}
    r = phone.post(f"/api/v1/me/results/{sent['result_id']}/corrections", json={**b, "reason": "x"})
    assert r.status_code == 422


# --- 7. A retry while the first is still running -------------------------------------------------


def test_the_same_request_in_flight_never_gets_409(room):
    seen = []
    for pu in (PU, SAME_WARD_PU, OTHER_WARD_PU, OTHER_WARD_PU_2):
        a, phone = agent(room, pu)
        pid = photo(phone, pu, room["eid"])
        same = body(room["eid"], pid, pu=pu)
        clients = [room["client_as"](a) for _ in range(8)]
        seen += parallel([lambda c=c: c.post("/api/v1/me/results", json=same).status_code for c in clients])
    assert 409 not in seen
    assert seen.count(201) == 4 and seen.count(200) == 28


# --- 8. New findings after a review ------------------------------------------------------------------


def test_new_findings_after_a_check_keep_the_status_and_are_listed(room):
    db = room["db"]
    _, phone = agent(room)
    pid = photo(phone, PU, room["eid"], read=False)
    sent = phone.post("/api/v1/me/results", json=body(room["eid"], pid)).json()
    rid, vid = sent["result_id"], sent["version"]["id"]
    assert review(room["as_coord"], rid, "checked", vid).status_code == 201
    drain(parties={"PDP": 90, "APC": 240})  # OCR reads different party figures
    d = room["as_coord"].get(f"/api/v1/results/{rid}").json()
    assert d["status"] == "checked"
    new = d["new_findings_since_check"]
    assert new and all(c in codes(d["current_version"]) for c in new)
    assert audits(db, "result.new_findings_since_check") == 1
    q = room["as_coord"].get(f"/api/v1/results?election={room['eid']}&new_since_check=true").json()
    assert [i["result_id"] for i in q["items"]] == [rid]
    assert q["items"][0]["new_findings_since_check"] == new
    assert q["counts"]["new_since_check"] == 1
    pu = room["as_coord"].get(f"/api/v1/polling-units/{PU}?election={room['eid']}").json()
    assert pu["elections"][0]["result"]["new_findings_since_check"] == new
    # A decision on each new flag clears it from the list.
    for code in new:
        r = room["as_coord"].post(f"/api/v1/results/{rid}/findings/{code}/review", json={"decision": "fine"})
        assert r.status_code == 201, r.text
    assert room["as_coord"].get(f"/api/v1/results/{rid}").json()["new_findings_since_check"] == []
    q = room["as_coord"].get(f"/api/v1/results?election={room['eid']}&new_since_check=true").json()
    assert q["items"] == []


# --- 9, 10, 11. Findings that need a person -------------------------------------------------


def test_a_correction_after_rejection_comes_in_flagged(room):
    _, phone = agent(room)
    sent = send(room, phone)
    assert review(room["as_admin"], sent["result_id"], "rejected", sent["version"]["id"], "Wrong sheet").status_code == 201
    r = correct(room, phone, sent["result_id"])
    assert r.status_code == 201, r.text
    v = r.json()["version"]
    assert v["status"] == "flagged" and "correction_after_rejection" in codes(v)
    drain()
    d = room["as_admin"].get(f"/api/v1/results/{sent['result_id']}").json()
    assert "correction_after_rejection" in codes(d["current_version"])


def test_a_result_on_an_ended_assignment_is_flagged(room):
    db = room["db"]
    old, old_phone = agent(room)
    db.execute(update(AgentAssignment).where(AgentAssignment.agent_id == old.id)
               .values(assigned_at=now() - timedelta(hours=2)))
    db.commit()
    new = room["make_user"]("agent", phone="+2348030000990", full_name="New Agent")
    r = room["as_admin"].put("/api/v1/assignments", json={"agent_id": str(new.id), "pu_code": PU, "replace": True})
    assert r.status_code == 200, r.text
    pid = photo(old_phone, PU, room["eid"], captured_at=now() - timedelta(minutes=30))
    r = old_phone.post("/api/v1/me/results", json=body(room["eid"], pid))
    assert r.status_code == 201, r.text
    v = r.json()["version"]
    assert v["on_ended_assignment"] and "on_ended_assignment" in codes(v) and v["status"] == "flagged"


def test_identical_figures_flag_both_results(room):
    _, p1 = agent(room, PU)
    _, p2 = agent(room, SAME_WARD_PU)
    first = send(room, p1, PU)
    second = send(room, p2, SAME_WARD_PU)
    flagged = [f for f in second["version"]["findings"] if f["related_pu_code"] == PU]
    assert flagged
    drain()
    d = room["as_admin"].get(f"/api/v1/results/{first['result_id']}").json()
    assert any(f["related_pu_code"] == SAME_WARD_PU for f in d["current_version"]["findings"])
    assert d["status"] == "flagged"


# --- 13. Append-only tables ---------------------------------------------------------------------------


def test_audit_log_ocr_readings_and_photo_records_cannot_be_changed(room):
    db = room["db"]
    _, phone = agent(room)
    pid = photo(phone, PU, room["eid"])
    for sql in ("UPDATE audit_log SET action = 'x'", "DELETE FROM audit_log",
                "UPDATE extracted_results SET sn = 'x'", "DELETE FROM extracted_results",
                f"UPDATE evidence_photos SET sha256 = repeat('0', 64) WHERE id = '{pid}'",
                f"UPDATE evidence_photos SET captured_at = now() WHERE id = '{pid}'",
                f"UPDATE evidence_photos SET polling_unit_id = polling_unit_id WHERE id = '{pid}' "
                "AND false",  # no row: allowed
                f"DELETE FROM evidence_photos WHERE id = '{pid}'"):
        try:
            db.execute(text(sql))
            db.commit()
            assert "AND false" in sql, f"allowed: {sql}"
        except DBAPIError:
            db.rollback()
            assert "AND false" not in sql
    # What may change still changes.
    db.execute(text(f"UPDATE evidence_photos SET sha256_verified = sha256_verified WHERE id = '{pid}'"))
    db.commit()


# --- 14, 15. Arrivals by date, with paging ------------------------------------------------------------


@pytest.fixture
def two_dates(db, geo, make_user, client_as, lagos_day):
    gov = load(db, make_current=False)
    jan = load(db, name="TEST Presidential 2027", election_type="presidential",
               election_date=(DAY - timedelta(days=21)).isoformat(), make_current=True)
    admin = make_user("admin", email="admin@example.com")
    room = {"db": db, "geo": geo, "eid": gov, "admin": admin, "as_admin": client_as(admin),
            "make_user": make_user, "client_as": client_as}
    return room, gov, jan


def check_in(phone, pu):
    return phone.post("/api/v1/me/check-in", json={"idempotency_key": str(uuid.uuid4()), "pu_code": pu,
                                                   "pressed_at": now().isoformat()})


def test_arrival_screens_default_to_todays_election(two_dates):
    room, gov, jan = two_dates
    _, here = agent(room, PU)
    agent(room, SAME_WARD_PU)
    assert check_in(here, PU).status_code == 201
    a = room["as_admin"]
    missing = a.get("/api/v1/check-ins/not-arrived").json()
    assert [x["polling_unit"]["code"] for x in missing["agents"]] == [SAME_WARD_PU]
    assert a.get("/api/v1/check-ins").json()["total"] == 1
    assert a.get("/api/v1/check-ins/summary").json()["totals"]["arrived"] == 1
    old = a.get(f"/api/v1/check-ins/not-arrived?election={jan}").json()
    assert old["count"] == 2
    assert a.get(f"/api/v1/check-ins?election={jan}").json()["total"] == 0


def test_arrival_lists_are_paged(two_dates):
    room, gov, jan = two_dates
    phones = [agent(room, pu)[1] for pu in (PU, SAME_WARD_PU, OTHER_WARD_PU)]
    for phone, pu in zip(phones[:2], (PU, SAME_WARD_PU)):
        assert check_in(phone, pu).status_code == 201
    a = room["as_admin"]
    page = a.get("/api/v1/check-ins?page_size=1&page=2").json()
    assert page["total"] == 2 and len(page["items"]) == 1 and page["page"] == 2
    agent(room, OTHER_WARD_PU_2)
    missing = a.get("/api/v1/check-ins/not-arrived?page_size=1").json()
    assert missing["count"] == 2 and len(missing["agents"]) == 1
    assert a.get("/api/v1/check-ins?page_size=501").status_code == 422
    assert a.get("/api/v1/assignments?limit=201").status_code == 422


# --- 16. Small ones ------------------------------------------------------------------------------------


def test_staff_reads_of_result_and_pu_detail_are_audited(room):
    _, phone = agent(room)
    sent = send(room, phone)
    assert room["as_coord"].get(f"/api/v1/results/{sent['result_id']}").status_code == 200
    assert audits(room["db"], "result.viewed") == 1
    assert room["as_coord"].get(f"/api/v1/polling-units/{PU}?election={room['eid']}").status_code == 200
    assert audits(room["db"], "polling_unit.viewed") == 1


@pytest.mark.parametrize("environment,status", [("production", 404), ("demo", 404), ("development", 200)])
def test_api_docs_only_outside_production_and_demo(monkeypatch, environment, status):
    from fastapi.testclient import TestClient

    from app.main import create_app

    monkeypatch.setattr(settings, "environment", environment)
    c = TestClient(create_app())
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert c.get(path).status_code == status, path


def test_photos_per_pu_are_capped(room):
    _, phone = agent(room)
    for _ in range(20):
        r, _ = register(phone, PU, room["eid"])
        assert r.status_code == 201
    r, _ = register(phone, PU, room["eid"])
    assert r.status_code == 409
    assert "20" in r.json()["detail"]


def test_my_results_cover_every_open_election(room):
    db = room["db"]
    senate = load(db, name="TEST Senate 2027", election_type="senate", make_current=False)
    _, phone = agent(room)
    send(room, phone)
    pid = photo(phone, PU, senate)
    assert phone.post("/api/v1/me/results", json=body(senate, pid)).status_code == 201
    mine = phone.get("/api/v1/me/results").json()
    assert sorted(r["election_id"] for r in mine) == sorted([room["eid"], senate])
