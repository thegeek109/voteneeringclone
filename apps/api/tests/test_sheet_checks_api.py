"""The sheet's header through the API: a result whose photo reading names
another polling unit or another election is Flagged with a plain reason; one
whose header could not be read gets a "Sheet not verified" note (not a flag),
which the review queue can filter on. Figures are always stored as sent.
"""

from test_results_api import (  # noqa: F401  (fixtures)
    FIELDS,
    PARTIES,
    PU,
    body,
    good_photo,
    ocr_matching,
    photo,
    run_worker,
    set_election,
    setup,
    store_dir,
    submit,
)

import pytest

from conftest import current_election_id

pytestmark = pytest.mark.usefixtures("on_current_election_day")

WRONG_PU_HEADER = {
    "state": {"name": {"value": "PLATEAU"}, "code": {"value": "031"}},
    "lga": {"name": {"value": "QUA'AN PAN"}, "code": {"value": "014"}},
    "ward": {"name": {"value": "BWALL"}, "code": {"value": "01"}},
    "polling_unit": {"name": {"value": "BWALL CENTRAL TANBA"}, "code": {"value": "001"}},
}
GOV_TITLE = "2027 GENERAL ELECTION - GOVERNORSHIP ELECTION"  # the test election is Governorship


def codes(response_json) -> list[str]:
    return [f["code"] for f in response_json["version"]["findings"]]


def findings(r) -> dict[str, dict]:
    return {f["code"]: f for f in r.json()["version"]["findings"]}


def as_sent(r) -> None:
    v = r.json()["version"]
    assert v["figures"]["fields"] == FIELDS
    assert {p["code"]: p["votes"] for p in v["figures"]["parties"]} == PARTIES


def test_a_sheet_for_another_polling_unit_is_flagged_naming_both(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(header=WRONG_PU_HEADER, title=GOV_TITLE))
    r = submit(phone, body(photo_id))
    assert r.status_code == 201, r.text
    assert r.json()["version"]["status"] == "flagged"
    f = findings(r)["C8_PU_CODE"]
    assert f["kind"] == "check_failed"
    pu_name = setup["geo"][PU].name
    assert f["message"] == (
        "This sheet's polling unit code (31-14-01-001, Qua'an Pan / Bwall Central Tanba) "
        f"differs from the agent's ({PU}, {pu_name})."
    )
    as_sent(r)


def test_a_sheet_for_another_election_is_flagged(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(
        pu_code=PU, title="2027 GENERAL ELECTION - PRESIDENTIAL ELECTION"))
    r = submit(phone, body(photo_id))
    assert r.json()["version"]["status"] == "flagged"
    assert codes(r.json()) == ["C8_ELECTION_TYPE"]
    assert findings(r)["C8_ELECTION_TYPE"]["message"] == (
        "This sheet looks like Presidential but was sent as Governorship.")
    as_sent(r)


def test_a_sheet_with_no_election_in_its_title_is_a_note_and_filterable(db, setup):
    set_election(db, sheet_title_keywords=[])  # the note alone (the keyword setting is an extra)
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(pu_code=PU, title="2027 GENERAL ELECTION"))
    r = submit(phone, body(photo_id))
    assert r.json()["version"]["status"] == "awaiting_check"  # a note does not flag
    f = findings(r)["C8_ELECTION_TYPE_UNREAD"]
    assert (f["kind"], f["message"]) == ("info", "The sheet's title does not say which election it is.")
    as_sent(r)

    room = setup["client_as"](setup["admin"])
    q = room.get("/api/v1/results", params={"election": current_election_id(),
                                            "sheet_not_verified": "true"}).json()
    assert q["total"] == 1 and q["counts"]["sheet_not_verified"] == 1
    item = q["items"][0]
    assert item["flags"] == []
    assert [(n["code"], n["message"]) for n in item["sheet_notes"]] == [
        ("C8_ELECTION_TYPE_UNREAD", "The sheet's title does not say which election it is.")]
    # With the status filter too ("Needs a person" = flagged or awaiting check).
    q = room.get("/api/v1/results", params={"status": "flagged,awaiting_check",
                                            "sheet_not_verified": "true"}).json()
    assert q["total"] == 1


def test_a_sheet_whose_code_could_not_be_read_is_a_note(db, setup):
    phone = setup["phone"]
    unread = {**WRONG_PU_HEADER, "lga": {"name": {"value": "?"}, "code": {"value": None, "unsure": True}}}
    photo_id = good_photo(phone, ocr_matching(header=unread, title=GOV_TITLE))
    r = submit(phone, body(photo_id))
    assert r.json()["version"]["status"] == "awaiting_check"
    assert codes(r.json()) == ["C8_PU_CODE_UNREAD"]
    assert findings(r)["C8_PU_CODE_UNREAD"]["message"] == (
        "The polling unit code on the sheet could not be read.")


def test_a_matching_sheet_passes_and_is_not_in_the_sheet_filter(db, setup):
    phone = setup["phone"]
    photo_id = good_photo(phone, ocr_matching(pu_code=PU, title=GOV_TITLE))
    r = submit(phone, body(photo_id))
    assert codes(r.json()) == [] and r.json()["version"]["status"] == "awaiting_check"
    room = setup["client_as"](setup["admin"])
    q = room.get("/api/v1/results", params={"sheet_not_verified": "true"}).json()
    assert q["total"] == 0 and q["counts"]["sheet_not_verified"] == 0


def test_the_header_is_checked_again_once_ocr_reads_the_photo(db, setup):
    phone = setup["phone"]
    photo_id = photo(phone)  # uploaded, not yet checked or read
    r = submit(phone, body(photo_id))
    assert "SHEET_NOT_READ" in codes(r.json())
    note = findings(r)["SHEET_NOT_READ"]
    assert (note["kind"], note["message"]) == (
        "info", "The photo has not been read yet, so the header was not checked.")
    result_id = r.json()["result_id"]

    run_worker(ocr_matching(pu_code=PU, title="SENATORIAL ELECTION"))
    v = phone.get(f"/api/v1/me/results/{result_id}").json()
    current = v["current_version"]
    found = {f["code"]: f for f in current["findings"]}
    assert "SHEET_NOT_READ" not in found
    assert found["C8_ELECTION_TYPE"]["message"] == "This sheet looks like Senate but was sent as Governorship."
    assert current["status"] == "flagged"


def test_a_reviewed_result_gets_the_new_flag_under_new_since_check(db, setup):
    phone = setup["phone"]
    photo_id = photo(phone)
    r = submit(phone, body(photo_id))
    result_id = r.json()["result_id"]
    version_id = r.json()["version"]["id"]
    room = setup["client_as"](setup["admin"])
    done = room.post(f"/api/v1/results/{result_id}/review",
                     json={"action": "checked", "version_id": version_id, "reason": None})
    assert done.status_code == 201, done.text

    run_worker(ocr_matching(header=WRONG_PU_HEADER, title="PRESIDENTIAL ELECTION"))
    detail = room.get(f"/api/v1/results/{result_id}").json()
    assert detail["status"] == "checked"  # a reviewer acted: the status stays
    assert set(detail["new_findings_since_check"]) == {"C8_PU_CODE", "C8_ELECTION_TYPE"}
    q = room.get("/api/v1/results", params={"new_since_check": "true"}).json()
    assert q["total"] == 1
