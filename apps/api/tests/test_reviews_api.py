"""Review of results: Checked / Rejected / Reopen, flag decisions, the review
queue and PU detail (needs a test database)."""

import copy
import hashlib
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.core.config import settings
from app.models.agents import AuditLog
from app.models.results import Result, ResultReview, ResultStatus
from app.services import elections as election_service
from app.services import photo_jobs
from app.services.agents import assign
from app.services.elections import load_election
from app.services.ocr import FakeOcrProvider
from app.services.storage import get_storage
from app.worker import Worker
from conftest import current_election_id

DATA = Path(__file__).parent / "sample-data"
SAMPLE = json.loads((DATA / "test-election.json").read_text(encoding="utf-8"))
PU = "31-12-02-006"  # Mikang LGA (12), ward 02; register 812
SAME_WARD_PU = "31-12-02-007"
OTHER_LGA_PU = "31-05-01-001"  # Jos North (05)
FIELDS = {"registered": 812, "accredited": 412, "issued": 450, "unused": 45,
          "spoiled": 3, "rejected": 7, "valid": 395, "used": 405}
PARTIES = {"ADC": 12, "APC": 140, "LP": 20, "NDC": 8, "PDP": 190, "OTHERS": 25}
SHEET = (DATA / "tiny-sheet.jpg").read_bytes()


def now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def local_photo_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_provider", "local")
    monkeypatch.setattr(settings, "storage_local_dir", tmp_path / "uploads")


@pytest.fixture(autouse=True)
def lagos_day(monkeypatch):
    day = {"today": date.fromisoformat(SAMPLE["election_date"])}
    monkeypatch.setattr(election_service, "lagos_today", lambda now=None: day["today"])
    return day


@pytest.fixture
def room(db, geo, make_user, client_as):
    spec = copy.deepcopy(SAMPLE)
    spec["settings"] = {**spec.get("settings", {}),
                        "checkin_opens_at": (now() - timedelta(hours=1)).isoformat()}
    election_id = str(load_election(db, spec, actor_id=None).election_id)
    db.commit()
    admin = make_user("admin", email="review-admin@example.com", full_name="Ada Admin")
    in_scope = make_user("coordinator", email="mikang@example.com", full_name="Mikang Coordinator",
                         scope_lga_id=geo[PU].ward.lga_id)
    out_scope = make_user("coordinator", email="josnorth@example.com", full_name="Jos North Coordinator",
                          scope_lga_id=geo[OTHER_LGA_PU].ward.lga_id)
    db.commit()
    return {
        "geo": geo, "election_id": election_id, "admin": admin,
        "as_admin": client_as(admin), "as_coord": client_as(in_scope),
        "as_other_coord": client_as(out_scope), "make_user": make_user, "client_as": client_as,
    }


_phones = iter(range(100, 999))


def agent_for(room, db, pu_code):
    agent = room["make_user"]("agent", phone=f"+2348030000{next(_phones)}", full_name=f"Agent {pu_code}")
    assign(db, agent, room["geo"][pu_code], actor_id=room["admin"].id)
    db.commit()
    return room["client_as"](agent)


def unique_jpeg() -> bytes:
    """The test sheet with a JPEG comment segment, so each photo has its own hash."""
    comment = f"review test {uuid.uuid4()}".encode()
    return SHEET[:2] + b"\xff\xfe" + (len(comment) + 2).to_bytes(2, "big") + comment + SHEET[2:]


def with_photo(client, pu_code, ocr_fields=None):
    content = unique_jpeg()
    response = client.post("/api/v1/me/photos", json={
        "election_id": current_election_id(),
        "client_id": str(uuid.uuid4()), "pu_code": pu_code,
        "sha256": hashlib.sha256(content).hexdigest(), "size": len(content),
        "content_type": "image/jpeg", "captured_at": now().isoformat(),
    })
    assert response.status_code == 201, response.text
    photo = response.json()
    upload = photo["upload"]
    assert client.request(upload["method"], upload["url"], content=content,
                          headers=upload["headers"]).status_code == 200
    assert client.post(f"/api/v1/me/photos/{photo['id']}/uploaded").status_code == 200
    ocr = {"fields": ocr_fields or FIELDS, "parties": {
        **{c: v for c, v in PARTIES.items() if c != "OTHERS"}, "A": PARTIES["OTHERS"]}}
    from app.db.session import SessionLocal
    Worker(session_factory=SessionLocal,
           context=photo_jobs.JobContext(storage=get_storage(), ocr=FakeOcrProvider(ocr)),
           worker_id="review-test").drain()
    return photo["id"]


def send(client, pu_code, *, fields=None, parties=None, result_id=None, reason=None, ocr_fields=None):
    figures = {**FIELDS, **(fields or {})}
    body = {
        "idempotency_key": str(uuid.uuid4()), "election_id": current_election_id(), "fields": figures,
        "parties": {**PARTIES, **(parties or {})},
        "photo_id": with_photo(client, pu_code, ocr_fields or figures),
        "submitted_at": now().isoformat(),
    }
    if result_id:
        response = client.post(f"/api/v1/me/results/{result_id}/corrections", json={**body, "reason": reason})
    else:
        response = client.post("/api/v1/me/results", json={**body, "pu_code": pu_code})
    assert response.status_code == 201, response.text
    return response.json()


def flagged_result(room, db, pu_code=PU):
    """A result with an over-voting red flag (accredited above the register)."""
    phone = agent_for(room, db, pu_code)
    sent = send(phone, pu_code, fields={"accredited": 900}, ocr_fields={**FIELDS, "accredited": 418})
    assert sent["version"]["status"] == "flagged"
    return phone, sent["result_id"], sent["version"]["id"]


def clean_result(room, db, pu_code=PU):
    phone = agent_for(room, db, pu_code)
    sent = send(phone, pu_code)
    return phone, sent["result_id"], sent["version"]["id"]


def review(client, result_id, action, version_id, reason=None):
    return client.post(f"/api/v1/results/{result_id}/review",
                       json={"action": action, "version_id": version_id, "reason": reason})


def count(db, model, *where) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model).where(*where))


def totals(client):
    data = client.get("/api/v1/results/summary").json()
    return data["coverage"]["counted"], data["totals"]["PDP"], data["statuses"]


# --- Checked -------------------------------------------------------------------------------


def test_coordinator_in_scope_marks_checked_and_a_repeat_adds_nothing(db, room):
    _, result_id, version_id = clean_result(room, db)
    first = review(room["as_coord"], result_id, "checked", version_id)
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["result"]["status"] == "checked"
    assert body["result"]["reviewed_by"] == "Mikang Coordinator"
    assert body["review"]["action_label"] == "Marked checked"
    again = review(room["as_coord"], result_id, "checked", version_id)
    assert again.status_code == 200
    assert again.json()["review"]["id"] == body["review"]["id"]
    assert count(db, ResultReview, ResultReview.result_id == uuid.UUID(result_id)) == 1
    assert count(db, AuditLog, AuditLog.action == "result.checked") == 1
    # Figures are untouched.
    assert body["result"]["current_version"]["figures"]["fields"] == FIELDS


def test_coordinator_out_of_scope_and_agents_are_refused(db, room):
    phone, result_id, version_id = clean_result(room, db)
    assert review(room["as_other_coord"], result_id, "checked", version_id).status_code == 404
    assert room["as_other_coord"].get(f"/api/v1/results/{result_id}").status_code == 404
    assert review(phone, result_id, "checked", version_id).status_code == 403
    assert phone.get("/api/v1/results").status_code == 403
    assert phone.get(f"/api/v1/polling-units/{PU}").status_code == 403
    assert count(db, ResultReview) == 0


def test_coordinator_cannot_reject_or_reopen(db, room):
    _, result_id, version_id = flagged_result(room, db)
    r = review(room["as_coord"], result_id, "rejected", version_id, "Wrong sheet")
    assert r.status_code == 403 and "admin" in r.json()["detail"]
    assert review(room["as_admin"], result_id, "checked", version_id).status_code == 201
    r = review(room["as_coord"], result_id, "reopen", version_id, "Look again")
    assert r.status_code == 403
    detail = room["as_coord"].get(f"/api/v1/results/{result_id}").json()
    # Coordinators never edit figures (admins and super admins only, spec 8.21);
    # publishing is for admins.
    assert detail["can"] == {"check": False, "reject": False, "reopen": False, "review_findings": True,
                             "edit": False, "publish": False, "unpublish": False}


def test_reject_and_reopen_need_a_reason(db, room):
    _, result_id, version_id = flagged_result(room, db)
    for reason in (None, "", "   "):
        r = review(room["as_admin"], result_id, "rejected", version_id, reason)
        assert r.status_code == 422 and "reason" in r.json()["detail"]
    assert review(room["as_admin"], result_id, "rejected", version_id, "Photo is not a result sheet").status_code == 201
    r = review(room["as_admin"], result_id, "reopen", version_id, " ")
    assert r.status_code == 422
    assert count(db, ResultReview) == 1


def test_a_stale_version_is_refused(db, room):
    phone, result_id, old_version = flagged_result(room, db)
    send(phone, PU, result_id=result_id, reason="Accredited misread")
    r = review(room["as_coord"], result_id, "checked", old_version)
    assert r.status_code == 409 and "newer version" in r.json()["detail"]
    r = room["as_coord"].post(f"/api/v1/results/{result_id}/findings/over_voting_accredited/review",
                              json={"decision": "fine", "version_id": old_version})
    assert r.status_code == 409
    assert count(db, ResultReview) == 0


def test_only_approved_results_count_and_reject_or_reopen_takes_them_out(db, room):
    # Spec 8.21: Awaiting check, Flagged and Rejected never count in a room
    # total; only an approved (Checked) result does.
    _, result_id, version_id = flagged_result(room, db)
    counted, pdp, statuses = totals(room["as_admin"])
    assert (counted, pdp, statuses["flagged"]) == (0, 0, 1)  # waiting for approval, not counted

    assert review(room["as_admin"], result_id, "checked", version_id).status_code == 201
    counted, pdp, statuses = totals(room["as_admin"])
    assert (counted, pdp, statuses["checked"]) == (1, 190, 1)

    rejected = review(room["as_admin"], result_id, "rejected", version_id, "Sheet for another PU")
    assert rejected.status_code == 201
    counted, pdp, statuses = totals(room["as_admin"])
    assert (counted, pdp, statuses["rejected"]) == (0, 0, 1)
    # Repeating the rejection adds nothing.
    assert review(room["as_admin"], result_id, "rejected", version_id, "Again").status_code == 200
    # A coordinator cannot mark a rejected result checked.
    r = review(room["as_coord"], result_id, "checked", version_id)
    assert r.status_code == 409 and "reopen" in r.json()["detail"]

    reopened = review(room["as_admin"], result_id, "reopen", version_id, "Wrong PU on my side")
    assert reopened.status_code == 201
    # The checks still find over-voting, so it is Flagged again, not Awaiting check.
    assert reopened.json()["result"]["status"] == "flagged"
    assert reopened.json()["result"]["reviewed_at"] is None
    counted, pdp, statuses = totals(room["as_admin"])
    assert (counted, pdp, statuses["flagged"], statuses["rejected"]) == (0, 0, 1, 0)  # needs approving again
    # Reopening again: nothing to reopen, no new row.
    assert review(room["as_admin"], result_id, "reopen", version_id, "Again").status_code == 200
    assert count(db, ResultReview) == 3


def test_reopen_of_a_clean_result_goes_back_to_awaiting_check(db, room):
    _, result_id, version_id = clean_result(room, db)
    detail = room["as_admin"].get(f"/api/v1/results/{result_id}").json()
    status_before = detail["status"]
    assert review(room["as_admin"], result_id, "checked", version_id).status_code == 201
    r = review(room["as_admin"], result_id, "reopen", version_id, "Checked by mistake")
    assert r.json()["result"]["status"] == status_before
    # Nothing to reopen on a result nobody reviewed.
    _, other_id, other_version = clean_result(room, db, SAME_WARD_PU)
    assert review(room["as_admin"], other_id, "reopen", other_version, "x").status_code == 409


def test_admin_may_reject_a_checked_result(db, room):
    _, result_id, version_id = clean_result(room, db)
    assert review(room["as_coord"], result_id, "checked", version_id).status_code == 201
    r = review(room["as_admin"], result_id, "rejected", version_id, "Figures not from the sheet")
    assert r.status_code == 201 and r.json()["result"]["status"] == "rejected"


def test_audit_rows_history_and_ocr_block(db, room):
    _, result_id, version_id = flagged_result(room, db)
    review(room["as_coord"], result_id, "checked", version_id)
    review(room["as_admin"], result_id, "reopen", version_id, "Recount")
    review(room["as_admin"], result_id, "rejected", version_id, "Not the sheet")
    db.expire_all()
    actions = [a for (a,) in db.execute(
        select(AuditLog.action).where(AuditLog.entity_id == result_id).order_by(AuditLog.created_at))]
    assert actions[0] == "result.submitted"
    assert [a for a in actions if a.startswith("result.") and a not in ("result.submitted", "result.rechecked")] == [
        "result.checked", "result.reopened", "result.rejected"]
    reasons = [a.details["note"] for a in db.scalars(
        select(AuditLog).where(AuditLog.action.in_(["result.reopened", "result.rejected"]))
        .order_by(AuditLog.created_at))]
    assert reasons == ["Recount", "Not the sheet"]

    detail = room["as_admin"].get(f"/api/v1/results/{result_id}").json()
    assert [r["action"] for r in detail["reviews"]] == ["checked", "reopen", "rejected"]
    assert detail["reviews"][0]["by"] == "Mikang Coordinator"
    assert {"result.submitted", "result.checked", "photo.registered"} <= {a["action"] for a in detail["audit"]}
    # OCR is a separate block, never mixed into the agent's figures.
    ocr = detail["ocr"]
    assert ocr["source"] == "ocr" and "Read by the system" in ocr["label"]
    assert ocr["fields"]["accredited"] == 418
    assert detail["current_version"]["figures"]["fields"]["accredited"] == 900
    assert detail["figures_source"] == "agent_reported"
    assert [p["code"] for p in ocr["parties"]] == [p["code"] for p in detail["current_version"]["figures"]["parties"]]


def test_reviews_are_append_only(db, room):
    _, result_id, version_id = clean_result(room, db)
    review(room["as_coord"], result_id, "checked", version_id)
    for statement in ("UPDATE result_reviews SET note = 'changed'", "DELETE FROM result_reviews"):
        with pytest.raises(DBAPIError, match="never edited or deleted"):
            db.execute(text(statement))
        db.rollback()
    assert count(db, ResultReview) == 1


# --- Flags: "Looked at, fine" / "Escalate" -----------------------------------------------------


def test_flag_decisions(db, room):
    _, result_id, version_id = flagged_result(room, db)
    detail = room["as_coord"].get(f"/api/v1/results/{result_id}").json()
    flags = [f for f in detail["current_findings"] if f["kind"] == "red_flag"]
    assert flags, detail["current_findings"]
    code = flags[0]["code"]
    url = f"/api/v1/results/{result_id}/findings/{code}/review"

    r = room["as_coord"].post(url, json={"decision": "escalate", "note": "  "})
    assert r.status_code == 422 and "note" in r.json()["detail"]
    r = room["as_coord"].post(url, json={"decision": "fine", "note": "Matches the photo", "version_id": version_id})
    assert r.status_code == 201, r.text
    assert r.json()["result"]["status"] == "flagged"  # a flag decision never changes the status
    again = room["as_coord"].post(url, json={"decision": "fine", "note": "Matches the photo"})
    assert again.status_code == 200 and again.json()["review"]["id"] == r.json()["review"]["id"]
    esc = room["as_admin"].post(url, json={"decision": "escalate", "note": "Call the agent"})
    assert esc.status_code == 201
    finding = next(f for f in esc.json()["result"]["current_findings"] if f["code"] == code)
    assert finding["decision"]["decision"] == "escalate" and finding["decision"]["by"] == "Ada Admin"

    assert room["as_coord"].post(f"/api/v1/results/{result_id}/findings/no_such_flag/review",
                                 json={"decision": "fine"}).status_code == 404
    assert room["as_other_coord"].post(url, json={"decision": "fine"}).status_code == 404
    assert count(db, ResultReview) == 2
    assert count(db, AuditLog, AuditLog.action == "result.finding_reviewed") == 2


# --- The review queue -------------------------------------------------------------------------


def test_queue_is_scoped_oldest_first_and_filters_red_flags(db, room):
    _, red_id, _ = flagged_result(room, db, PU)
    _, clean_id, clean_version = clean_result(room, db, SAME_WARD_PU)
    _, far_id, _ = flagged_result(room, db, OTHER_LGA_PU)

    data = room["as_admin"].get("/api/v1/results").json()
    assert [i["result_id"] for i in data["items"]] == [red_id, clean_id, far_id]
    assert data["total"] == 3 and data["counts"]["red_flags"] == 2
    first = data["items"][0]
    assert first["red_flags"] >= 1 and first["flags"][0]["kind"] == "red_flag"
    assert first["flags"][0]["message"]
    assert first["figures_source"] == "agent_reported"

    reds = room["as_admin"].get("/api/v1/results", params={"red_flags": "true"}).json()
    assert [i["result_id"] for i in reds["items"]] == [red_id, far_id]

    mine = room["as_coord"].get("/api/v1/results").json()
    assert [i["result_id"] for i in mine["items"]] == [red_id, clean_id]
    assert room["as_other_coord"].get("/api/v1/results").json()["total"] == 1

    review(room["as_coord"], clean_id, "checked", clean_version)
    needs = room["as_admin"].get("/api/v1/results", params={"status": "flagged,awaiting_check"}).json()
    assert [i["result_id"] for i in needs["items"]] == [red_id, far_id]
    assert room["as_admin"].get("/api/v1/results", params={"status": "nonsense"}).status_code == 422

    ward = room["geo"][PU].ward_id
    in_ward = room["as_admin"].get("/api/v1/results", params={"ward": str(ward)}).json()
    assert in_ward["total"] == 2
    paged = room["as_admin"].get("/api/v1/results", params={"page": 2, "page_size": 2}).json()
    assert [i["result_id"] for i in paged["items"]] == [far_id] and paged["total"] == 3


def test_red_flag_filter_uses_the_partial_index(db, room):
    db.execute(text("SET LOCAL enable_seqscan = off"))
    plan = "\n".join(db.scalars(text(
        "EXPLAIN SELECT id FROM result_versions WHERE election_id = :e AND "
        """findings @> '[{"kind": "red_flag"}]'::jsonb ORDER BY received_at"""
    ), {"e": room["election_id"]}))
    db.rollback()
    assert "ix_result_versions_red_flags" in plan


# --- PU detail -------------------------------------------------------------------------------


def test_pu_detail_with_check_in_taps_and_results_for_the_day(db, room):
    phone, result_id, _ = flagged_result(room, db)
    pressed = now() - timedelta(minutes=30)
    r = phone.post("/api/v1/me/check-in", json={"idempotency_key": str(uuid.uuid4()), "pu_code": PU,
                                                "pressed_at": pressed.isoformat()})
    assert r.status_code in (200, 201), r.text
    r = phone.post("/api/v1/me/status-updates", json={"idempotency_key": str(uuid.uuid4()), "pu_code": PU,
                                                      "kind": "voting_started", "pressed_at": now().isoformat()})
    assert r.status_code in (200, 201), r.text
    # A second election on the same date (State Assembly), not reported here.
    spec = copy.deepcopy(SAMPLE)
    spec.update(name="TEST State Assembly 2027", election_type="STATE_ASSEMBLY", make_current=False)
    assembly_id = str(load_election(db, spec, actor_id=None).election_id)
    db.commit()

    for code in (PU, "0" + PU):
        data = room["as_coord"].get(f"/api/v1/polling-units/{code}").json()
        assert data["code"] == PU
    assert data["agent"]["name"] == f"Agent {PU}"
    assert data["check_in"]["taps"][0]["label"] == "Voting started"
    assert data["check_in"]["position"] == "no_position"
    by_id = {e["id"]: e for e in data["elections"]}
    assert by_id[room["election_id"]]["result"]["id"] == result_id
    assert by_id[room["election_id"]]["status_label"] == "Flagged"
    assert by_id[assembly_id]["result"] is None and by_id[assembly_id]["status"] == "not_reported"
    assert data["notice"].startswith("Agent-reported")


def test_pu_detail_without_a_result_and_out_of_scope(db, room):
    data = room["as_admin"].get(f"/api/v1/polling-units/{SAME_WARD_PU}").json()
    assert data["agent"] is None and data["check_in"] is None
    assert [e["status"] for e in data["elections"]] == ["not_reported"]
    assert room["as_other_coord"].get(f"/api/v1/polling-units/{PU}").status_code == 404
    assert room["as_admin"].get("/api/v1/polling-units/31-99-99-999").status_code == 404

