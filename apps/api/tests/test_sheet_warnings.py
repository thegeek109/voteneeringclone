"""Wrong sheet at upload (spec 8.23).

The phone's OCR poll says when the photo's sheet names another election or
another polling unit (the same two header checks as the server's); nothing
otherwise, and never when the header could not be read. The phone records each
warning it showed and what the agent did; a result sent anyway names the
warning and arrives Flagged. The room lists the warnings in the reader's scope.
"""

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from conftest import current_election_id
from test_results_api import (  # noqa: F401  (fixtures)
    PU,
    SAME_WARD_PU,
    body,
    good_photo,
    ocr_matching,
    photo,
    run_worker,
    second_agent,
    setup,
    store_dir,
    submit,
)
from test_sheet_checks_api import WRONG_PU_HEADER

pytestmark = pytest.mark.usefixtures("on_current_election_day")

SENATE_TITLE = "2027 GENERAL ELECTION - SENATORIAL ELECTION"


def now() -> datetime:
    return datetime.now(timezone.utc)


def ocr_state(phone, photo_id):
    r = phone.get(f"/api/v1/me/photos/{photo_id}/ocr")
    assert r.status_code == 200, r.text
    return r.json()


def warn(phone, photo_id, *, wid=None, outcome=None, message="This looks like a SENATE result sheet."):
    return phone.post("/api/v1/me/sheet-warnings", json={
        "id": str(wid or uuid.uuid4()), "photo_id": photo_id, "election_id": current_election_id(),
        "shown_at": now().isoformat(), "message": message, "outcome": outcome,
        "outcome_at": now().isoformat() if outcome else None,
    })


def test_the_ocr_poll_says_when_the_sheet_is_for_another_election(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(pu_code=PU, title=SENATE_TITLE))
    sheet = ocr_state(phone, photo_id)["sheet"]
    assert sheet["codes"] == ["C8_ELECTION_TYPE"]
    assert sheet["looks_like"] == ["Senate"] and sheet["sent_as"] == "Governorship"
    pu = setup["geo"][PU]
    assert sheet["message"].startswith(
        f"This looks like a SENATE result sheet. You are sending the GOVERNORSHIP result for {PU} ")
    assert pu.name.split()[0].lower() in sheet["message"].lower()


def test_the_ocr_poll_says_when_the_sheet_is_for_another_polling_unit(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(header=WRONG_PU_HEADER, title="2027 GOVERNORSHIP ELECTION"))
    sheet = ocr_state(phone, photo_id)["sheet"]
    assert sheet["codes"] == ["C8_PU_CODE"]
    assert sheet["sheet_pu_code"] == "31-14-01-001"
    assert "The polling unit code on this sheet reads 31-14-01-001." in sheet["message"]


def test_no_warning_for_the_right_sheet_an_unread_header_or_before_the_reading(db, setup):
    phone = setup["phone"]
    assert ocr_state(phone, good_photo(phone))["sheet"] is None  # right sheet
    assert ocr_state(phone, good_photo(phone, ocr_matching(pu_code=None, title=None)))["sheet"] is None
    waiting = photo(phone)  # not read yet
    assert ocr_state(phone, waiting)["sheet"] is None


def test_a_warning_and_its_outcome_are_recorded_once(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(pu_code=PU, title=SENATE_TITLE))
    wid = uuid.uuid4()
    r = warn(phone, photo_id, wid=wid)
    assert r.status_code == 201, r.text
    assert r.json() == {"id": str(wid), "outcome": None}
    assert warn(phone, photo_id, wid=wid).status_code == 200  # a retry
    r = warn(phone, photo_id, wid=wid, outcome="retook")
    assert r.status_code == 200 and r.json()["outcome"] == "retook"
    # The first outcome stays.
    assert warn(phone, photo_id, wid=wid, outcome="left").json()["outcome"] == "retook"
    row = db.execute(text("SELECT sheet, sent_as, outcome FROM sheet_warnings WHERE id = :i"), {"i": wid}).one()
    assert row.sheet["looks_like"] == ["Senate"] and row.sent_as == "GUBERNATORIAL" and row.outcome == "retook"
    assert warn(phone, photo_id, outcome="maybe").status_code == 422


def test_only_the_agents_own_photo_and_the_database_keeps_the_row(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(pu_code=PU, title=SENATE_TITLE))
    _, other = second_agent(setup, db)
    assert warn(other, photo_id).status_code == 404
    wid = uuid.uuid4()
    assert warn(phone, photo_id, wid=wid, outcome="left").status_code == 201
    db.rollback()
    for sql in ("DELETE FROM sheet_warnings WHERE id = :i",
                "UPDATE sheet_warnings SET message = 'changed' WHERE id = :i",
                "UPDATE sheet_warnings SET outcome = 'retook' WHERE id = :i"):
        with pytest.raises(DBAPIError):
            db.execute(text(sql), {"i": wid})
        db.rollback()


def test_a_result_sent_anyway_arrives_flagged_naming_the_warning(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(pu_code=PU, title=SENATE_TITLE))
    wid = uuid.uuid4()
    assert warn(phone, photo_id, wid=wid, outcome="sent_anyway").status_code == 201
    r = submit(phone, body(photo_id, sheet_warning_id=str(wid)))
    assert r.status_code == 201, r.text
    v = r.json()["version"]
    assert v["status"] == "flagged"
    found = {f["code"]: f for f in v["findings"]}
    assert "sent_despite_sheet_warning" in found and "C8_ELECTION_TYPE" in found
    # Another agent's warning, or one for another photo, is refused.
    _, other = second_agent(setup, db, phone="+2348030000043")
    other_photo = good_photo(other, ocr_matching(pu_code=SAME_WARD_PU, title=SENATE_TITLE), pu_code=SAME_WARD_PU)
    r = submit(other, body(other_photo, pu_code=SAME_WARD_PU, sheet_warning_id=str(wid)))
    assert r.status_code == 422


def test_a_result_sent_before_its_warning_arrives_is_still_flagged(db, setup):
    """The outbox may send the result before the warning: the finding stands."""
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(pu_code=PU, title=SENATE_TITLE))
    r = submit(phone, body(photo_id, sheet_warning_id=str(uuid.uuid4())))
    assert r.status_code == 201
    assert "sent_despite_sheet_warning" in {f["code"] for f in r.json()["version"]["findings"]}


def test_the_room_lists_warnings_in_scope_with_counts_and_filters(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(pu_code=PU, title=SENATE_TITLE))
    warn(phone, photo_id, outcome="retook")
    warn(phone, photo_id, outcome="sent_anyway")
    warn(phone, photo_id)
    admin = setup["client_as"](setup["admin"])
    r = admin.get("/api/v1/sheet-warnings", params={"election": current_election_id()})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["counts"] == {"total": 3, "retook": 1, "sent_anyway": 1, "left": 0, "none": 1}
    item = got["items"][0]
    assert item["agent"]["full_name"] == "Agent One"
    assert item["polling_unit"]["code"] == PU
    assert item["looked_like"] == "Senate sheet" and item["sent_as"] == "Governorship"
    assert [i["received_at"] for i in got["items"]] == sorted((i["received_at"] for i in got["items"]), reverse=True)
    lga_id = str(setup["geo"][PU].ward.lga_id)
    assert [x["id"] for x in got["lgas"]] == [lga_id]
    only = admin.get("/api/v1/sheet-warnings", params={"election": current_election_id(), "outcome": "retook"}).json()
    assert only["count"] == 1 and [i["outcome_label"] for i in only["items"]] == ["Retook the photo"]
    assert admin.get("/api/v1/sheet-warnings", params={"outcome": "nope"}).status_code == 422

    # A coordinator for another LGA sees none; one for this LGA sees all three.
    geo = setup["geo"]
    other_lga = next(p.ward.lga_id for p in geo.values() if hasattr(p, "ward") and p.ward.lga_id != geo[PU].ward.lga_id)
    far = setup["client_as"](setup["make_user"]("coordinator", email="far@example.com", scope_lga_id=other_lga))
    assert far.get("/api/v1/sheet-warnings", params={"election": current_election_id()}).json()["counts"]["total"] == 0
    near = setup["client_as"](setup["make_user"]("coordinator", email="near@example.com",
                                                 scope_lga_id=geo[PU].ward.lga_id))
    assert near.get("/api/v1/sheet-warnings", params={"election": current_election_id()}).json()["count"] == 3
    # Agents cannot read the list.
    assert phone.get("/api/v1/sheet-warnings").status_code == 403


def test_deleting_the_election_removes_its_warnings(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(pu_code=PU, title=SENATE_TITLE))
    warn(phone, photo_id, outcome="left")
    counts = db.execute(text("SELECT election_purge_counts(:e)"), {"e": current_election_id()}).scalar()
    assert counts["sheet_warnings"] == 1
    # The purge's own guard list includes the new guard, so it can delete the rows.
    src = db.execute(text("SELECT prosrc FROM pg_proc WHERE proname = '_purge_guards'")).scalar()
    assert "sheet_warnings_guard" in src and "incidents_fixed" in src and "agent_calls_guard" in src
    rows = db.execute(text("SELECT prosrc FROM pg_proc WHERE proname = '_purge_election_rows'")).scalar()
    assert rows.index("DELETE FROM sheet_warnings") < rows.index("DELETE FROM evidence_photos")


