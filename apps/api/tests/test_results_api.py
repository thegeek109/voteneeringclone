"""Result submission, checks, photos, the assignment rule, corrections,
scope and the audit log (needs a test database)."""

import copy
import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError

from app.core.config import settings
from app.models.agents import AgentAssignment, AuditLog
from app.models.evidence import EvidencePhoto
from app.models.results import Result, ResultStatus, ResultVersion
from app.services import photo_jobs
from app.services.agents import assign
from app.services.checks import SHEET_NOT_VERIFIED_CODES
from app.services.elections import load_election
from app.services.ocr import FakeOcrProvider
from app.services.storage import get_storage
from app.worker import Worker
from conftest import current_election_id

DATA = Path(__file__).parent / "sample-data"
SAMPLE = json.loads((DATA / "test-election.json").read_text(encoding="utf-8"))
SHEET = (DATA / "tiny-sheet.jpg").read_bytes()
FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"EC8A test photo " * 1000 + b"\xff\xd9"
PU = "31-12-02-006"  # register 812
SAME_WARD_PU = "31-12-02-007"
OTHER_LGA_PU = "31-05-01-001"

FIELDS = {"registered": 812, "accredited": 412, "issued": 450, "unused": 45,
          "spoiled": 3, "rejected": 7, "valid": 395, "used": 405}
PARTIES = {"ADC": 12, "APC": 140, "LP": 20, "NDC": 8, "PDP": 190, "OTHERS": 25}
SCREEN_ORDER = ["ADC", "APC", "LP", "NDC", "PDP", "OTHERS"]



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


def set_election(db, **election_settings):
    raw = copy.deepcopy(SAMPLE)
    raw["settings"] = {**raw.get("settings", {}), **election_settings}
    load_election(db, raw, actor_id=None)
    db.commit()


@pytest.fixture
def setup(db, geo, make_user, client_as, store_dir):
    load_election(db, SAMPLE, actor_id=None)
    admin = make_user("admin", email="admin@example.com")
    agent = make_user("agent", phone="+2348030000041", full_name="Agent One")
    assign(db, agent, geo[PU], actor_id=admin.id)
    db.commit()
    return {"admin": admin, "agent": agent, "phone": client_as(agent), "geo": geo,
            "make_user": make_user, "client_as": client_as}


def second_agent(setup, db, pu_code=SAME_WARD_PU, phone="+2348030000042"):
    agent = setup["make_user"]("agent", phone=phone, full_name="Agent Two")
    assign(db, agent, setup["geo"][pu_code], actor_id=setup["admin"].id)
    db.commit()
    return agent, setup["client_as"](agent)


def ocr_matching(fields=FIELDS, parties=PARTIES, **extra) -> FakeOcrProvider:
    """A fake OCR that reads exactly these figures (OTHERS goes on party A),
    from a sheet whose header names this PU and the (Governorship) election."""
    rows = {c: v for c, v in parties.items() if c != "OTHERS"}
    rows["A"] = parties["OTHERS"]
    header = {"pu_code": PU, "title": "2027 GENERAL ELECTION - GOVERNORSHIP ELECTION"}
    if "header" in extra:
        header.pop("pu_code")
    return FakeOcrProvider({"fields": fields, "parties": rows, **header, **extra})


def run_worker(ocr=None, **kw):
    ctx = photo_jobs.JobContext(storage=get_storage(), ocr=ocr or ocr_matching())
    Worker(session_factory=sessions, context=ctx, worker_id="test").drain(**kw)


def photo(phone, data=SHEET, *, pu_code=PU, upload=True, confirm=True, captured_at=None) -> str:
    reg = phone.post("/api/v1/me/photos", json={
        "election_id": current_election_id(),
        "client_id": str(uuid.uuid4()), "pu_code": pu_code,
        "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
        "content_type": "image/jpeg", "captured_at": (captured_at or now()).isoformat(),
    })
    assert reg.status_code == 201, reg.text
    p = reg.json()
    if upload:
        up = p["upload"]
        assert phone.request(up["method"], up["url"], content=data, headers=up["headers"]).status_code == 200
        if confirm:
            assert phone.post(f"/api/v1/me/photos/{p['id']}/uploaded").status_code == 200
    return p["id"]


def good_photo(phone, ocr=None, **kw) -> str:
    """Uploaded, verified and read by (fake) OCR."""
    photo_id = photo(phone, **kw)
    run_worker(ocr)
    return photo_id


def body(photo_id=None, *, fields=None, parties=None, key=None, pu_code=PU, sn="3606",
         submitted_at=None, **extra) -> dict:
    return {
        "idempotency_key": str(key or uuid.uuid4()),
        "election_id": current_election_id(),
        "pu_code": pu_code,
        "fields": {**FIELDS, **(fields or {})},
        "parties": {**PARTIES, **(parties or {})},
        "sn": sn,
        "photo_id": photo_id,
        "submitted_at": (submitted_at or now()).isoformat(),
        **extra,
    }


def submit(phone, b):
    return phone.post("/api/v1/me/results", json=b)


def correct(phone, result_id, b, reason="Misread the PDP figure"):
    b = {k: v for k, v in b.items() if k != "pu_code"}
    return phone.post(f"/api/v1/me/results/{result_id}/corrections", json={**b, "reason": reason})


def codes(response_json) -> list[str]:
    """Finding codes, without the "Sheet not verified" notes (test_sheet_checks_api)."""
    return [f["code"] for f in response_json["version"]["findings"]
            if f["code"] not in SHEET_NOT_VERIFIED_CODES]


def count(db, model, *where) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model).where(*where))


def audits(db, action) -> list[AuditLog]:
    db.expire_all()
    return list(db.scalars(select(AuditLog).where(AuditLog.action == action)))


# --- Submitting -------------------------------------------------------------------------


def test_a_clean_result_is_awaiting_check_and_labelled_agent_reported(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone)
    r = submit(phone, body(photo_id))
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["figures_source"] == "agent_reported"
    assert "Not official" in out["notice"]
    v = out["version"]
    assert (v["version_number"], v["status"], v["status_label"]) == (1, "awaiting_check", "Awaiting check")
    assert v["findings"] == []
    assert v["figures_source"] == "agent_reported"
    assert v["figures"]["fields"] == FIELDS
    assert [p["code"] for p in v["figures"]["parties"]] == SCREEN_ORDER  # from election config
    assert v["photo_id"] == photo_id and v["ocr_reading_id"] is not None
    assert v["submitted_by"] == "Agent One"

    [entry] = audits(db, "result.submitted")
    assert entry.actor_id == setup["agent"].id
    assert entry.details["pu_code"] == PU
    assert entry.details["status"] == "awaiting_check"


def test_pu_code_stays_text_with_leading_zeros(db, setup):
    phone = setup["phone"]
    out = submit(phone, body(good_photo(phone))).json()
    detail = phone.get(f"/api/v1/me/results/{out['result_id']}").json()
    assert detail["pu_code"] == "31-12-02-006"


def test_a_retry_with_the_same_key_returns_the_same_version(db, setup):
    phone = setup["phone"]
    b = body(good_photo(phone))
    first = submit(phone, b)
    again = submit(phone, b)
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["version"]["id"] == first.json()["version"]["id"]
    assert count(db, Result) == 1
    assert count(db, ResultVersion) == 1
    assert len(audits(db, "result.submitted")) == 1


def test_the_same_key_with_different_figures_is_refused(db, setup):
    phone = setup["phone"]
    b = body(good_photo(phone))
    assert submit(phone, b).status_code == 201
    changed = {**b, "fields": {**b["fields"], "rejected": 8}}
    r = submit(phone, changed)
    assert r.status_code == 409
    assert "already used" in r.json()["detail"]
    assert count(db, ResultVersion) == 1


def test_a_second_submission_must_be_a_correction(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone)
    assert submit(phone, body(photo_id)).status_code == 201
    r = submit(phone, body(photo_id))
    assert r.status_code == 409
    assert "send a correction" in r.json()["detail"]


@pytest.mark.parametrize(
    ("changes", "detail"),
    [
        ({"fields": {"registered": None}}, None),
        ({"parties": {"APGA": 0}}, "do not match this election's list"),
        ({"parties": {"PDP": -1}}, None),
        ({"parties": {"PDP": "190"}}, None),
    ],
)
def test_bad_figures_are_refused(db, setup, changes, detail):
    phone = setup["phone"]
    b = body(good_photo(phone))
    for part, values in changes.items():
        b[part] = {**b[part], **values}
    r = submit(phone, b)
    assert r.status_code == 422
    if detail:
        assert detail in r.json()["detail"]
    assert count(db, ResultVersion) == 0


# --- Each check -----------------------------------------------------------------------------


OWN_FIGURE_CASES = [
    ("C1_PARTY_SUM", {}, {"PDP": 191}),
    ("C3_USED_SUM", {"used": 406, "issued": 451}, {}),
    ("C4_ISSUED_BALANCE", {"issued": 451}, {}),
    ("C6_REGISTER_HELD", {"registered": 900}, {}),
    ("RF9_ACCREDITED_OVER_REGISTER", {"registered": 400}, {}),
    ("RF9_USED_OVER_ACCREDITED", {"accredited": 400}, {}),
]


@pytest.mark.parametrize(("code", "fields", "parties"), OWN_FIGURE_CASES)
def test_each_failed_check_flags_without_changing_a_figure(db, setup, code, fields, parties):
    phone = setup["phone"]
    sent_fields, sent_parties = {**FIELDS, **fields}, {**PARTIES, **parties}
    # OCR reads what the agent sent, so only the check under test fires.
    photo_id = good_photo(phone, ocr_matching(sent_fields, sent_parties))
    r = submit(phone, body(photo_id, fields=fields, parties=parties))
    assert r.status_code == 201, r.text
    v = r.json()["version"]
    assert code in codes(r.json())
    assert (v["status"], v["status_label"]) == ("flagged", "Flagged")
    assert v["figures"]["fields"] == sent_fields
    assert {p["code"]: p["votes"] for p in v["figures"]["parties"]} == sent_parties
    finding = next(f for f in v["findings"] if f["code"] == code)
    assert finding["message"]  # plain-language reason


def test_a_party_above_accredited_is_a_red_flag(db, setup):
    phone = setup["phone"]
    fields = {"registered": 812, "accredited": 150, "issued": 450, "unused": 45,
              "spoiled": 3, "rejected": 7, "valid": 395, "used": 405}
    photo_id = good_photo(phone, ocr_matching(fields, PARTIES))
    r = submit(phone, body(photo_id, fields=fields))
    assert "RF9_PARTY_OVER_ACCREDITED" in codes(r.json())
    assert r.json()["version"]["status"] == "flagged"


@pytest.mark.parametrize(
    ("code", "ocr_extra", "sent_parties"),
    [
        ("OCR_DIFF", {}, {"APC": 141, "PDP": 189}),
        ("C2_TABLE_TOTAL", {"table_total": 396}, {}),
        ("C7_WORDS", {"party_words": {"PDP": "ONE HUNDRED AND NINETY ONE"}}, {}),
        ("C8_PU_CODE", {"pu_code": SAME_WARD_PU}, {}),
    ],
)
def test_checks_against_the_photo_reading(db, setup, code, ocr_extra, sent_parties):
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(**ocr_extra))
    r = submit(phone, body(photo_id, parties=sent_parties))
    assert code in codes(r.json())
    assert r.json()["version"]["status"] == "flagged"


def test_ocr_values_are_never_copied_into_the_result(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(parties={**PARTIES, "APC": 150, "PDP": 180}))
    r = submit(phone, body(photo_id))
    v = r.json()["version"]
    assert {p["code"]: p["votes"] for p in v["figures"]["parties"]} == PARTIES
    assert "OCR_DIFF" in codes(r.json())


@pytest.mark.parametrize(
    ("code", "fields", "parties"),
    [
        ("RF10_TURNOUT_HIGH", {"accredited": 800}, {}),
        ("RF10_LOPSIDED", {}, {"ADC": 0, "APC": 0, "LP": 0, "NDC": 0, "PDP": 380, "OTHERS": 15}),
    ],
)
def test_implausible_results_are_red_flags(db, setup, code, fields, parties):
    phone = setup["phone"]
    sent_fields, sent_parties = {**FIELDS, **fields}, {**PARTIES, **parties}
    photo_id = good_photo(phone, ocr_matching(sent_fields, sent_parties))
    r = submit(phone, body(photo_id, fields=fields, parties=parties))
    assert codes(r.json()) == [code]
    assert r.json()["version"]["status"] == "flagged"


def test_same_sn_and_same_figures_as_another_pu_are_red_flags(db, setup):
    phone = setup["phone"]
    assert submit(phone, body(good_photo(phone))).status_code == 201
    _, phone2 = second_agent(setup, db)
    other_photo = good_photo(phone2, data=SHEET + b"\x00", pu_code=SAME_WARD_PU)
    r = submit(phone2, body(other_photo, pu_code=SAME_WARD_PU, fields={"registered": 455}))
    found = {f["code"]: f for f in r.json()["version"]["findings"]}
    assert "RF11_SAME_SN" in found and "RF11_SAME_FIGURES" in found
    assert found["RF11_SAME_SN"]["related_pu_code"] == PU
    assert r.json()["version"]["status"] == "flagged"


def test_the_same_photo_for_two_pus_is_a_red_flag(db, setup):
    phone = setup["phone"]
    assert submit(phone, body(good_photo(phone), sn=None)).status_code == 201
    _, phone2 = second_agent(setup, db, OTHER_LGA_PU, "+2348030000043")
    same_bytes = good_photo(phone2, pu_code=OTHER_LGA_PU)
    r = submit(phone2, body(same_bytes, pu_code=OTHER_LGA_PU, sn=None,
                            fields={"registered": 1204}))
    assert "RF11_SAME_PHOTO" in codes(r.json())


# --- No valid photo ----------------------------------------------------------------------------


def test_a_photo_not_yet_verified_is_flagged_then_rechecked(db, setup):
    phone = setup["phone"]
    photo_id = photo(phone)  # stored, worker not run yet
    r = submit(phone, body(photo_id))
    v = r.json()["version"]
    assert codes(r.json()) == ["PHOTO_NOT_VERIFIED"]
    assert v["status"] == "flagged"
    assert "has not been checked yet" in v["findings"][0]["message"]

    run_worker()  # verify, OCR, then the re-checks
    detail = phone.get(f"/api/v1/me/results/{r.json()['result_id']}").json()
    cur = detail["current_version"]
    assert (cur["status"], cur["findings"], cur["version_number"]) == ("awaiting_check", [], 1)
    assert cur["ocr_reading_id"] is not None
    assert cur["figures"]["fields"] == FIELDS  # re-check never changes a figure
    # Once after verification, once after OCR (compared with the reading).
    first, second = sorted(audits(db, "result.rechecked"), key=lambda e: e.created_at)
    assert first.details["findings_before"] == ["PHOTO_NOT_VERIFIED", "SHEET_NOT_READ"]
    assert first.details["status_after"] == "awaiting_check"
    assert second.details["findings_after"] == []


def test_ocr_arriving_later_with_a_difference_flags_the_result(db, setup):
    phone = setup["phone"]
    photo_id = photo(phone)
    r = submit(phone, body(photo_id))
    run_worker(ocr_matching(parties={**PARTIES, "APC": 150, "PDP": 180}))
    cur = phone.get(f"/api/v1/me/results/{r.json()['result_id']}").json()["current_version"]
    assert cur["status"] == "flagged"
    assert {f["code"] for f in cur["findings"]} == {"OCR_DIFF"}


def test_a_photo_that_has_not_arrived_is_flagged(db, setup):
    phone = setup["phone"]
    photo_id = photo(phone, upload=False)
    r = submit(phone, body(photo_id))
    assert codes(r.json()) == ["PHOTO_NOT_UPLOADED"]
    assert r.json()["version"]["status"] == "flagged"


def test_a_damaged_photo_is_no_valid_photo(db, setup, store_dir):
    phone = setup["phone"]
    photo_id = photo(phone)
    key = db.get(EvidencePhoto, uuid.UUID(photo_id)).storage_key
    (store_dir / key).write_bytes(SHEET[:-1] + b"\x00")
    run_worker()
    r = submit(phone, body(photo_id))
    assert codes(r.json()) == ["PHOTO_HASH_MISMATCH"]
    assert "no valid photo" in r.json()["version"]["findings"][0]["message"]
    assert r.json()["version"]["status"] == "flagged"


def test_a_file_that_is_not_a_jpeg_is_no_valid_photo(db, setup):
    phone = setup["phone"]
    photo_id = photo(phone, FAKE_JPEG)
    run_worker()
    r = submit(phone, body(photo_id))
    assert codes(r.json()) == ["PHOTO_NOT_JPEG"]
    assert r.json()["version"]["status"] == "flagged"


def test_a_photo_of_another_pu_or_agent_is_refused(db, setup):
    phone = setup["phone"]
    _, phone2 = second_agent(setup, db)
    theirs = good_photo(phone2, pu_code=SAME_WARD_PU)
    r = submit(phone, body(theirs))
    assert r.status_code == 422
    assert "not one you took" in r.json()["detail"]


def test_no_photo_is_refused_unless_the_election_allows_it(db, setup):
    phone = setup["phone"]
    r = submit(phone, body(None))
    assert r.status_code == 422
    assert "Send the photo" in r.json()["detail"]

    set_election(db, allow_no_photo=True)
    r = submit(phone, body(None))
    assert r.status_code == 201
    assert codes(r.json()) == ["PHOTO_NONE"]
    assert r.json()["version"]["status"] == "flagged"


# --- Who may submit (assignment_at_capture) --------------------------------------------------------


def _held(db, agent, *, assigned_ago, ended_ago):
    db.execute(
        update(AgentAssignment)
        .where(AgentAssignment.agent_id == agent.id)
        .values(assigned_at=now() - assigned_ago, ended_at=now() - ended_ago)
    )
    db.commit()


def test_a_result_taken_before_a_recent_move_is_accepted_and_noted(db, setup):
    phone, agent = setup["phone"], setup["agent"]
    photo_id = good_photo(phone)
    assign(db, agent, setup["geo"][SAME_WARD_PU], actor_id=setup["admin"].id)  # moved now
    db.commit()
    r = submit(phone, body(photo_id))
    assert r.status_code == 201, r.text
    assert r.json()["version"]["on_ended_assignment"] is True
    [note] = audits(db, "result.accepted_on_ended_assignment")
    assert note.details["pu_code"] == PU
    assert note.details["version_id"] == r.json()["version"]["id"]


def test_without_a_photo_the_send_time_is_the_capture_time(db, setup):
    set_election(db, allow_no_photo=True)
    phone, agent = setup["phone"], setup["agent"]
    _held(db, agent, assigned_ago=timedelta(hours=10), ended_ago=timedelta(hours=1))
    inside = submit(phone, body(None, submitted_at=now() - timedelta(hours=2)))
    assert inside.status_code == 201, inside.text
    assert inside.json()["version"]["on_ended_assignment"] is True


def test_an_assignment_that_ended_over_24_hours_ago_is_not_used(db, setup):
    set_election(db, allow_no_photo=True)
    phone, agent = setup["phone"], setup["agent"]
    _held(db, agent, assigned_ago=timedelta(hours=48), ended_ago=timedelta(hours=25))
    r = submit(phone, body(None, submitted_at=now() - timedelta(hours=30)))
    assert r.status_code == 403
    assert "not assigned to you" in r.json()["detail"]


def test_a_send_time_outside_the_assignment_is_refused(db, setup):
    set_election(db, allow_no_photo=True)
    phone, agent = setup["phone"], setup["agent"]
    _held(db, agent, assigned_ago=timedelta(hours=10), ended_ago=timedelta(hours=1))
    r = submit(phone, body(None, submitted_at=now() - timedelta(minutes=30)))  # after the move
    assert r.status_code == 403


def test_a_capture_time_in_the_future_is_refused(db, setup):
    set_election(db, allow_no_photo=True)
    phone = setup["phone"]
    r = submit(phone, body(None, submitted_at=now() + timedelta(minutes=10)))
    assert r.status_code == 422
    assert "ahead of the server's clock" in r.json()["detail"]
    ok = submit(phone, body(None, submitted_at=now() + timedelta(seconds=60)))
    assert ok.status_code == 201


def test_another_pu_is_not_allowed(db, setup):
    set_election(db, allow_no_photo=True)
    r = submit(setup["phone"], body(None, pu_code=SAME_WARD_PU))
    assert r.status_code == 403


# --- Corrections --------------------------------------------------------------------------------------


def test_a_correction_adds_a_version_and_keeps_the_first(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(parties={**PARTIES, "APC": 141, "PDP": 189}))
    first = submit(phone, body(photo_id)).json()
    assert first["version"]["status"] == "flagged"  # OCR differs

    fixed = body(photo_id, parties={"APC": 141, "PDP": 189})
    r = correct(phone, first["result_id"], fixed)
    assert r.status_code == 201, r.text
    v2 = r.json()["version"]
    assert (v2["version_number"], v2["status"], v2["change_reason"]) == (
        2, "awaiting_check", "Misread the PDP figure"
    )
    detail = phone.get(f"/api/v1/me/results/{first['result_id']}").json()
    assert [v["version_number"] for v in detail["versions"]] == [1, 2]
    assert detail["versions"][0] == first["version"]  # untouched
    assert detail["current_version"]["id"] == v2["id"]
    assert detail["status"] == "awaiting_check"

    again = correct(phone, first["result_id"], fixed)
    assert (again.status_code, again.json()["version"]["id"]) == (200, v2["id"])
    assert count(db, ResultVersion) == 2
    [entry] = audits(db, "result.corrected")
    assert entry.details["version"] == 2
    assert entry.details["reason"] == "Misread the PDP figure"
    assert len(audits(db, "result.submitted")) == 1


def test_a_correction_needs_a_reason(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone)
    first = submit(phone, body(photo_id)).json()
    assert correct(phone, first["result_id"], body(photo_id), reason="   ").status_code == 422
    assert correct(phone, first["result_id"], body(photo_id), reason="").status_code == 422


def test_versions_cannot_be_edited_or_deleted_in_the_database(db, setup):
    phone = setup["phone"]
    first = submit(phone, body(good_photo(phone))).json()
    vid = first["version"]["id"]
    with sessions() as s:
        with pytest.raises(DBAPIError, match="never edited"):
            s.execute(text("UPDATE result_versions SET figures = '{}'::jsonb WHERE id = :id"), {"id": vid})
        s.rollback()
        with pytest.raises(DBAPIError, match="never deleted"):
            s.execute(text("DELETE FROM result_versions WHERE id = :id"), {"id": vid})
        s.rollback()
        # The status may change (review, re-checks), with an audit entry.
        s.execute(update(ResultVersion).where(ResultVersion.id == uuid.UUID(vid))
                  .values(status=ResultStatus.CHECKED))
        s.rollback()


def test_the_new_agent_for_the_pu_can_correct_the_old_agents_result(db, setup):
    phone = setup["phone"]
    first = submit(phone, body(good_photo(phone))).json()
    replacement = setup["make_user"]("agent", phone="+2348030000044")
    assign(db, replacement, setup["geo"][PU], actor_id=setup["admin"].id, replace=True)
    db.commit()
    phone2 = setup["client_as"](replacement)
    assert phone2.get(f"/api/v1/me/results/{first['result_id']}").status_code == 200
    new_photo = good_photo(phone2, data=SHEET + b"\x01")
    r = correct(phone2, first["result_id"], body(new_photo, parties={"APC": 141, "PDP": 189}))
    assert r.status_code == 201, r.text
    assert r.json()["version"]["version_number"] == 2


# --- Scope ----------------------------------------------------------------------------------------------


def test_another_agent_gets_404(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone)
    first = submit(phone, body(photo_id)).json()
    _, phone2 = second_agent(setup, db)
    assert phone2.get(f"/api/v1/me/results/{first['result_id']}").status_code == 404
    r = correct(phone2, first["result_id"], body(photo_id))
    assert r.status_code == 404
    assert phone2.get("/api/v1/me/results").json() == []
    assert [x["id"] for x in phone.get("/api/v1/me/results").json()] == [first["result_id"]]


def test_staff_see_results_only_in_scope(db, setup):
    phone = setup["phone"]
    result_id = submit(phone, body(good_photo(phone))).json()["result_id"]
    geo, make_user, client_as = setup["geo"], setup["make_user"], setup["client_as"]
    admin = client_as(setup["admin"])
    same_ward = make_user("coordinator", email="ward@example.com",
                          scope_ward_id=geo[PU].ward_id)
    other_lga = make_user("coordinator", email="lga@example.com",
                          scope_lga_id=geo[OTHER_LGA_PU].ward.lga_id)
    other_ward = make_user("coordinator", email="ward2@example.com",
                           scope_ward_id=geo["31-12-01-001"].ward_id)

    seen = admin.get(f"/api/v1/results/{result_id}")
    assert seen.status_code == 200
    assert seen.json()["figures_source"] == "agent_reported"
    assert client_as(same_ward).get(f"/api/v1/results/{result_id}").status_code == 200
    missing = client_as(other_lga).get(f"/api/v1/results/{uuid.uuid4()}")
    for coordinator in (other_lga, other_ward):
        r = client_as(coordinator).get(f"/api/v1/results/{result_id}")
        assert r.status_code == 404
        assert r.json() == missing.json()  # gives nothing away
    assert phone.get(f"/api/v1/results/{result_id}").status_code == 403  # agents: own only


# --- A stored photo whose file is gone (red flag) ------------------------------------------


def _missing_setup(db, setup, store_dir):
    phone = setup["phone"]
    photo_id = good_photo(phone)
    r = submit(phone, body(photo_id))
    assert r.json()["version"]["status"] == "awaiting_check"
    key = db.get(EvidencePhoto, uuid.UUID(photo_id)).storage_key
    return phone, photo_id, r.json()["result_id"], store_dir / key


def _current(phone, result_id):
    return phone.get(f"/api/v1/me/results/{result_id}").json()["current_version"]


def _photo_status(db, photo_id) -> str:
    db.expire_all()
    return db.get(EvidencePhoto, uuid.UUID(photo_id)).status.value


def test_opening_a_photo_whose_file_is_gone_says_so_and_red_flags_the_result(db, setup, store_dir):
    phone, photo_id, result_id, path = _missing_setup(db, setup, store_dir)
    room = setup["client_as"](setup["admin"])
    assert room.get(f"/api/v1/photos/{photo_id}/view").status_code == 200
    path.unlink()  # e.g. a redeploy wiped the disk

    r = room.get(f"/api/v1/photos/{photo_id}/view")
    assert (r.status_code, r.json()["detail"]) == (410, "Photo file missing from storage.")
    assert _photo_status(db, photo_id) == "missing"
    (event,) = audits(db, "photo.missing")
    assert event.details["found_by"] == "view" and event.details["previous_status"] == "stored"

    run_worker()  # the re-check
    cur = _current(phone, result_id)
    assert cur["status"] == "flagged"
    (finding,) = cur["findings"]
    assert (finding["code"], finding["kind"]) == ("PHOTO_FILE_MISSING", "red_flag")
    assert finding["message"].startswith("Photo file missing from storage")
    assert cur["figures"]["fields"] == FIELDS  # never changes a figure
    queue = room.get("/api/v1/results?red_flags=true").json()
    assert [i["result_id"] for i in queue["items"]] == [result_id]
    assert queue["items"][0]["flags"][0]["code"] == "PHOTO_FILE_MISSING"

    # Asking again: the same answer, recorded once.
    assert room.get(f"/api/v1/photos/{photo_id}/view").status_code == 410
    assert len(audits(db, "photo.missing")) == 1


def test_the_sweep_finds_a_lost_file_without_anyone_opening_it_and_a_restored_one(db, setup, store_dir):
    phone, photo_id, result_id, path = _missing_setup(db, setup, store_dir)
    kept = path.read_bytes()
    path.unlink()
    photo_jobs.schedule_sweep(db)
    photo_jobs.schedule_sweep(db)  # a second worker in the same period: one job
    db.commit()
    assert count(db, photo_jobs.Job, photo_jobs.Job.kind == photo_jobs.SWEEP) == 1
    run_worker()
    assert _photo_status(db, photo_id) == "missing"
    assert audits(db, "photo.missing")[0].details["found_by"] == "sweep"
    assert [f["code"] for f in _current(phone, result_id)["findings"]] == ["PHOTO_FILE_MISSING"]

    # The file comes back (restored from a backup): checked from scratch, flag cleared.
    path.write_bytes(kept)
    photo_jobs.schedule_sweep(db, now() + photo_jobs.SWEEP_EVERY)
    db.commit()
    run_worker()
    db.expire_all()
    p = db.get(EvidencePhoto, uuid.UUID(photo_id))
    assert (p.status.value, p.sha256_verified) == ("stored", True)
    assert len(audits(db, "photo.restored")) == 1
    cur = _current(phone, result_id)
    assert (cur["status"], [f for f in cur["findings"] if f["kind"] != "info"]) == ("awaiting_check", [])


def test_a_file_gone_before_verification_is_a_red_flag_at_once(db, setup, store_dir):
    phone = setup["phone"]
    photo_id = photo(phone)
    (store_dir / db.get(EvidencePhoto, uuid.UUID(photo_id)).storage_key).unlink()
    run_worker()  # verify finds nothing to read
    assert _photo_status(db, photo_id) == "missing"
    assert audits(db, "photo.missing")[0].details["found_by"] == "verify"
    r = submit(phone, body(photo_id))
    assert codes(r.json()) == ["PHOTO_FILE_MISSING"]
    assert r.json()["version"]["status"] == "flagged"
    ocr = phone.get(f"/api/v1/me/photos/{photo_id}/ocr").json()
    assert ocr["manual_entry_allowed"] is True  # the agent can still type the figures


def test_the_running_worker_queues_the_sweep_from_the_start(db, setup):
    ctx = photo_jobs.JobContext(storage=get_storage(), ocr=ocr_matching())
    worker = Worker(session_factory=sessions, context=ctx, worker_id="test")
    worker.schedule_sweep_if_due()
    worker.schedule_sweep_if_due()  # not again until the next period
    assert count(db, photo_jobs.Job, photo_jobs.Job.kind == photo_jobs.SWEEP) == 1
