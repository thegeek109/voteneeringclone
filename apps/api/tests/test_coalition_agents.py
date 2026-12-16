"""Three agent types: ward and local government coalition agents, their
areas, the collation sheets they send (EC8B / EC8C totals), the room's ward
and LGA results beside the polling units' sums, the Agents screen's lists,
the agent list import with a type column, the append-only guards, the
migration up and down, and that polling-unit agents are unchanged (needs a
test database)."""

import hashlib
import importlib.util
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.agents import AuditLog
from app.models.auth import User
from app.models.collation import (
    CoalitionAssignment,
    CollationPhoto,
    CollationReading,
    CollationResult,
    CollationResultVersion,
)
from app.models.results import Result
from app.services import coalition
from app.services.agents import CapturedInFuture, assign
from test_agent_lists import K1, K2, K3, KN, KOGI, csv_file, confirm, conflicts, problems, room, upload  # noqa: F401
from test_election_days import _open_now

JPEG = (Path(__file__).parent / "sample-data" / "tiny-sheet.jpg").read_bytes()
CHEDI, BADUME, ICHALA = "20-24-01", "20-05-01", "22-10-01"  # wards
MUNICIPAL, BICHI, IDAH = "20-24", "20-05", "22-10"  # local governments


def run_jobs() -> int:
    """Every queued job, with storage (the photo checks need it)."""
    from app.services.ocr import FakeOcrProvider
    from app.services.photo_jobs import HANDLERS, JobContext
    from app.services.storage import get_storage
    from app.worker import Worker

    return Worker(session_factory=SessionLocal, handlers=HANDLERS,
                  context=JobContext(storage=get_storage(), ocr=FakeOcrProvider()), worker_id="t").drain()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def store_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_local_dir", tmp_path / "uploads")
    monkeypatch.setattr(settings, "storage_provider", "local")
    return tmp_path / "uploads"


def coalition_agent(room, make_user, name, phone, kind, code, day):
    db = room["db"]
    a = make_user("agent", phone=phone, full_name=name, agent_type=kind)
    coalition.assign(db, a, coalition.find_area(db, code, kind), day, actor_id=room["admin"].id)
    db.commit()
    return a


def pu_agent(room, make_user, name, phone, code, elections):
    db = room["db"]
    a = make_user("agent", phone=phone, full_name=name)
    assign(db, a, room["pus"][code], elections=elections, actor_id=room["admin"].id)
    db.commit()
    return a


def parties(election_id_or_obj, *, pdp=60, apc=30, adc=5, lp=3, ndc=1, others=1) -> dict:
    return {"PDP": pdp, "APC": apc, "ADC": adc, "LP": lp, "NDC": ndc, "OTHERS": others}


def sheet_photo(client, election, code, data=JPEG, **over):
    body = {"election_id": str(election.id), "client_id": str(uuid.uuid4()), "area_code": code,
            "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "content_type": "image/jpeg",
            "captured_at": now_utc().isoformat(), **over}
    return client.post("/api/v1/me/collation/photos", json=body)


def stored_sheet(client, election, code, data=JPEG) -> dict:
    r = sheet_photo(client, election, code, data)
    assert r.status_code == 201, r.text
    photo = r.json()
    up = photo["upload"]
    assert client.request(up["method"], up["url"], content=data, headers=up["headers"]).status_code in (200, 201)
    assert client.post(f"/api/v1/me/collation/photos/{photo['id']}/uploaded").status_code == 200
    return photo


def sheet(client, election, code, photo_id=None, *, key=None, valid=100, **party):
    body = {"election_id": str(election.id), "idempotency_key": key or str(uuid.uuid4()), "area_code": code,
            "fields": {"valid": valid}, "parties": {**parties(election), **{k.upper(): v for k, v in party.items()}},
            "sn": "B-0042",
            "photo_id": photo_id, "submitted_at": now_utc().isoformat()}
    return client.post("/api/v1/me/collation/results", json=body), body


def pu_result(client, election, code, *, pdp, apc, others=0):
    """A polling-unit agent's EC8A for ``code`` (no photo: the election allows none here)."""
    valid = pdp + apc + others
    reg = max(900, valid + 100)
    fields = {"registered": reg, "accredited": valid, "issued": reg, "unused": reg - valid, "spoiled": 0,
              "rejected": 0, "valid": valid, "used": valid}
    p = {"PDP": pdp, "APC": apc, "ADC": 0, "LP": 0, "NDC": 0, "OTHERS": others}
    r = client.post("/api/v1/me/results", json={
        "election_id": str(election.id), "idempotency_key": str(uuid.uuid4()), "pu_code": code, "fields": fields,
        "parties": p, "photo_id": None, "submitted_at": now_utc().isoformat()})
    assert r.status_code == 201, r.text
    return r.json()


def allow_no_photo(db, *elections):
    for e in elections:
        e.settings = {**(e.settings or {}), "allow_no_photo": True}
    db.commit()


# --- The type and the area --------------------------------------------------------------------


def test_every_agent_is_a_polling_unit_agent_by_default_and_only_agents_have_another_type(room, make_user):
    db = room["db"]
    a = make_user("agent", phone="+2348031240001", full_name="Plain Agent")
    assert a.agent_type == "polling_unit"
    # Written without naming the type (as the code deployed before it does): the default.
    db.execute(text("INSERT INTO users (id, role, full_name, phone) VALUES (gen_random_uuid(), 'agent', 'Raw', "
                    "'+2348031240002')"))
    db.commit()
    assert db.scalar(select(User.agent_type).where(User.phone == "+2348031240002")) == "polling_unit"
    with pytest.raises(IntegrityError):
        make_user("coordinator", email="c@example.com", agent_type="ward", scope_lga_id=room["pus"][K1].ward.lga_id)
    db.rollback()
    with pytest.raises(IntegrityError):
        make_user("agent", phone="+2348031240003", agent_type="state")
    db.rollback()


def test_area_codes_are_text_with_leading_zeros_and_both_state_forms(room):
    db = room["db"]
    assert coalition.parse_area_code("20-24-01") == ("ward", "20-24-01")
    assert coalition.parse_area_code("020-24-01") == ("ward", "20-24-01")
    assert coalition.parse_area_code("20-05") == ("lga", "20-05")
    assert coalition.parse_area_code("20-5") is None and coalition.parse_area_code("2024") is None
    ward = coalition.find_area(db, "020-24-01", "ward")
    assert ward.code == CHEDI and ward.name == "CHEDI" and ward.lga.name == "KANO MUNICIPAL"
    assert coalition.find_area(db, BICHI, "lga").name == "BICHI"
    assert coalition.find_area(db, BICHI, "ward") is None  # an LGA code is not a ward
    assert coalition.find_area(db, "20-99", "lga") is None


def test_the_sheets_follow_the_level_on_each_election_path(room, make_user, client_as):
    db = room["db"]
    ward = client_as(coalition_agent(room, make_user, "Ward Kano", "+2348031240010", "ward", CHEDI, room["day2"]))
    lga = client_as(coalition_agent(room, make_user, "LGA Kano", "+2348031240011", "lga", MUNICIPAL, room["day2"]))
    kogi_lga = client_as(coalition_agent(room, make_user, "LGA Kogi", "+2348031240012", "lga", IDAH, room["day2"]))
    kogi_ward = client_as(coalition_agent(room, make_user, "Ward Kogi", "+2348031240013", "ward", ICHALA, room["day2"]))
    _open_now(db, room["day2"])
    labels = lambda c: [s["short_label"] for s in c.get("/api/v1/me/coalition").json()["sheets"]]  # noqa: E731
    # Every path has a ward; State House of Assembly has no LGA level.
    assert labels(ward) == ["Governorship", "State House of Assembly"]
    assert labels(lga) == ["Governorship"]
    # Kogi elects no governor on 6 Feb (off-cycle): its ward sends only the Assembly sheet, its LGA nothing.
    assert labels(kogi_ward) == ["State House of Assembly"]
    assert labels(kogi_lga) == []
    home = ward.get("/api/v1/me/coalition").json()
    assert home["area"] == {"level": "ward", "form": "EC8B", "form_title": "Ward collation sheet", "code": CHEDI,
                            "name": "CHEDI", "lga_name": "KANO MUNICIPAL", "state_name": "KANO"}
    assert home["type_label"] == "Ward coalition agent" and home["in_progress"] is True
    day = lga.get("/api/v1/me/election-day").json()
    assert day["agent_type"] == "lga" and day["collation"]["form"] == "EC8C" and day["checked_in"] is False
    assert [e["status"] for e in day["elections"]] == ["not_sent"]
    setup = lga.get(f"/api/v1/me/election?election={room['gov'].id}").json()
    assert setup["fields"] == [{"number": 1, "key": "valid", "label": "Total valid votes"}]
    assert setup["polling_unit"] is None and setup["collation"]["code"] == MUNICIPAL
    assert [p["code"] for p in setup["result_parties"]][-1] == "OTHERS"
    # Not their form: the Assembly election has no LGA sheet.
    assert lga.get(f"/api/v1/me/election?election={room['sha'].id}").json()["collation"] is None


def test_a_coalition_agent_not_on_the_day_list_is_told_so(room, make_user, client_as):
    db = room["db"]
    a = client_as(coalition_agent(room, make_user, "Day One Only", "+2348031240020", "ward", CHEDI, room["day1"]))
    _open_now(db, room["day2"])
    home = a.get("/api/v1/me/coalition").json()
    assert home["sheets"] == [] and home["area"] is None
    assert home["message"] == "You are not on the coalition agent list for this election day. Call the situation room."


# --- Sending a sheet ---------------------------------------------------------------------------------


def test_photo_then_totals_then_a_correction_kept_as_versions_with_ocr_not_read(room, make_user, client_as):
    db, gov = room["db"], room["gov"]
    agent = coalition_agent(room, make_user, "Ward Agent", "+2348031240030", "ward", CHEDI, room["day2"])
    c = client_as(agent)
    _open_now(db, room["day2"])
    photo = stored_sheet(c, gov, CHEDI)
    run_jobs()  # verify, then the reader (no layout: "not read")
    db.expire_all()
    p = db.get(CollationPhoto, uuid.UUID(photo["id"]))
    assert (p.status, p.sha256_verified, p.storage_key.split("/")[:3]) == ("stored", True, ["ec8b", str(gov.id), CHEDI])
    reading = db.scalar(select(CollationReading).where(CollationReading.photo_id == p.id))
    assert reading.status == "not_read" and reading.figures == {} and "no EC8B reading layout" in reading.reason

    r, body = sheet(c, gov, CHEDI, photo["id"], valid=100)
    assert r.status_code == 201, r.text
    v1 = r.json()["version"]
    assert (v1["version_number"], v1["status"], v1["total_valid_votes"]) == (1, "awaiting_check", 100)
    assert [x["code"] for x in v1["parties"]] == ["ADC", "APC", "LP", "NDC", "PDP", "OTHERS"]
    assert r.json()["figures_source"] == "agent_reported" and "Not official" in r.json()["notice"]
    # The same request again (bad network): the first answer, nothing new.
    again = c.post("/api/v1/me/collation/results", json=body)
    assert again.status_code == 200 and again.json()["version"]["id"] == v1["id"]
    # The same key with other figures: refused.
    other = {**body, "fields": {"valid": 101}}
    assert c.post("/api/v1/me/collation/results", json=other).status_code == 409
    # A second version 1 for the ward: refused, a correction is the way.
    r2, _ = sheet(c, gov, CHEDI, photo["id"])
    assert r2.status_code == 409 and "send a correction" in r2.json()["detail"]

    result_id = r.json()["result_id"]
    no_reason = c.post(f"/api/v1/me/collation/results/{result_id}/corrections", json={
        **{k: v for k, v in body.items() if k != "area_code"}, "idempotency_key": str(uuid.uuid4()), "reason": " "})
    assert no_reason.status_code == 422
    fixed = c.post(f"/api/v1/me/collation/results/{result_id}/corrections", json={
        **{k: v for k, v in body.items() if k != "area_code"}, "idempotency_key": str(uuid.uuid4()),
        "fields": {"valid": 101}, "parties": {**body["parties"], "PDP": 61}, "reason": "PDP misread"})
    assert fixed.status_code == 201, fixed.text
    mine = c.get(f"/api/v1/me/collation/results/{result_id}").json()
    assert [(v["version_number"], v["total_valid_votes"], v["change_reason"]) for v in mine["versions"]] == [
        (1, 100, None), (2, 101, "PDP misread")]
    assert mine["current_version"]["version_number"] == 2
    db.expire_all()
    actions = list(db.scalars(select(AuditLog.action).where(AuditLog.action.like("collation%"))))
    for a in ("collation_photo.registered", "collation_photo.stored", "collation_photo.verified",
              "collation_ocr.not_read", "collation_result.submitted", "collation_result.corrected"):
        assert a in actions, a


def test_figures_that_do_not_add_up_are_flagged_and_never_changed(room, make_user, client_as):
    db, gov = room["db"], room["gov"]
    c = client_as(coalition_agent(room, make_user, "Ward Agent", "+2348031240040", "ward", CHEDI, room["day2"]))
    _open_now(db, room["day2"])
    photo = stored_sheet(c, gov, CHEDI)
    run_jobs()
    r, _ = sheet(c, gov, CHEDI, photo["id"], valid=150)  # parties add up to 100
    v = r.json()["version"]
    assert v["status"] == "flagged" and v["total_valid_votes"] == 150
    assert [f["code"] for f in v["findings"]] == ["C1_PARTY_SUM"]
    assert v["findings"][0]["message"] == "The party figures add up to 100, but total valid votes is 150."
    run_jobs()
    db.expire_all()
    stored = db.scalar(select(CollationResultVersion))
    assert stored.figures["fields"]["valid"] == 150 and stored.status == "flagged"


def test_a_sheet_sent_before_its_photo_is_checked_is_flagged_then_re_checked(room, make_user, client_as):
    db, gov = room["db"], room["gov"]
    c = client_as(coalition_agent(room, make_user, "Ward Agent", "+2348031240050", "ward", CHEDI, room["day2"]))
    _open_now(db, room["day2"])
    photo = stored_sheet(c, gov, CHEDI)
    r, _ = sheet(c, gov, CHEDI, photo["id"])
    assert r.json()["version"]["status"] == "flagged"
    assert [f["code"] for f in r.json()["version"]["findings"]] == ["PHOTO_NOT_VERIFIED"]
    run_jobs()
    db.expire_all()
    v = db.scalar(select(CollationResultVersion))
    assert v.status == "awaiting_check" and v.findings == [] and v.reading_id is not None


def test_a_missing_photo_file_is_a_red_flag_found_by_the_sweep(room, make_user, client_as, store_dir):
    from app.services.photo_jobs import schedule_sweep

    db, gov = room["db"], room["gov"]
    c = client_as(coalition_agent(room, make_user, "Ward Agent", "+2348031240055", "ward", CHEDI, room["day2"]))
    _open_now(db, room["day2"])
    photo = stored_sheet(c, gov, CHEDI)
    run_jobs()
    sheet(c, gov, CHEDI, photo["id"])
    for f in store_dir.rglob("*.jpg"):
        f.unlink()
    with SessionLocal() as s:
        schedule_sweep(s)
        s.commit()
    run_jobs()
    db.expire_all()
    v = db.scalar(select(CollationResultVersion))
    assert db.get(CollationPhoto, uuid.UUID(photo["id"])).status == "missing"
    assert v.status == "flagged" and v.findings[0]["code"] == "PHOTO_FILE_MISSING"
    assert v.findings[0]["kind"] == "red_flag" and "EC8B photo" in v.findings[0]["message"]


# --- Scope, server-side ----------------------------------------------------------------------------


def test_each_agent_type_uses_only_its_own_endpoints(room, make_user, client_as):
    db, gov = room["db"], room["gov"]
    ward = client_as(coalition_agent(room, make_user, "Ward Agent", "+2348031240060", "ward", CHEDI, room["day2"]))
    pu = client_as(pu_agent(room, make_user, "PU Agent", "+2348031240061", K1, [gov]))
    _open_now(db, room["day2"])
    for path in ("/api/v1/me/photos", "/api/v1/me/results", "/api/v1/me/check-in", "/api/v1/me/status-updates"):
        r = ward.post(path, json={})
        assert r.status_code == 403 and "polling-unit agents" in r.json()["detail"], path
    assert ward.get("/api/v1/me/assignment").status_code == 403
    assert ward.get("/api/v1/me/results").status_code == 403
    for method, path in (("get", "/api/v1/me/coalition"), ("post", "/api/v1/me/collation/photos"),
                         ("post", "/api/v1/me/collation/results"), ("get", "/api/v1/me/collation/results")):
        r = getattr(pu, method)(path, **({"json": {}} if method == "post" else {}))
        assert r.status_code == 403 and r.json()["detail"] == "This is for ward and local government coalition agents."
    # The polling-unit agent's own flow is unchanged.
    assert pu.get("/api/v1/me/election-day").json()["agent_type"] == "polling_unit"
    assert pu.get("/api/v1/me/assignment").status_code == 200


def test_a_ward_agent_can_only_touch_their_ward_and_an_lga_agent_their_lga(room, make_user, client_as):
    db, gov, sha = room["db"], room["gov"], room["sha"]
    chedi = client_as(coalition_agent(room, make_user, "Chedi", "+2348031240070", "ward", CHEDI, room["day2"]))
    badume = client_as(coalition_agent(room, make_user, "Badume", "+2348031240071", "ward", BADUME, room["day2"]))
    muni = client_as(coalition_agent(room, make_user, "Municipal", "+2348031240072", "lga", MUNICIPAL, room["day2"]))
    _open_now(db, room["day2"])
    allow_no_photo(db, gov, sha)  # so the area rule, not the missing photo, answers
    r = sheet_photo(chedi, gov, BADUME)
    assert r.status_code == 403 and r.json()["detail"].startswith("This ward is not assigned to you")
    assert sheet(chedi, gov, BADUME)[0].status_code == 403
    assert sheet(chedi, gov, MUNICIPAL)[0].status_code == 404  # an LGA code is not a ward
    assert sheet(muni, gov, BICHI)[0].status_code == 403
    r = sheet(muni, sha, MUNICIPAL)[0]
    assert r.status_code == 422 and "no local government level" in r.json()["detail"]
    # A day-1 election is not on their day.
    r = sheet(chedi, room["pres"], CHEDI)[0]
    assert r.status_code in (403, 404)
    first = sheet(chedi, gov, CHEDI)[0]
    assert first.status_code == 201, first.text
    rid = first.json()["result_id"]
    # Another agent cannot read or correct it.
    assert badume.get(f"/api/v1/me/collation/results/{rid}").status_code == 404
    assert badume.post(f"/api/v1/me/collation/results/{rid}/corrections", json={
        "election_id": str(gov.id), "idempotency_key": str(uuid.uuid4()), "fields": {"valid": 1},
        "parties": parties(gov), "submitted_at": now_utc().isoformat(), "reason": "x"}).status_code == 404
    # Someone else's photo cannot be sent with your sheet.
    p = stored_sheet(badume, sha, BADUME)
    r = sheet(chedi, sha, CHEDI, p["id"])[0]
    assert r.status_code == 422 and "not one you took" in r.json()["detail"]


def test_the_capture_time_rule_is_the_polling_unit_rule(room, make_user):
    db = room["db"]
    a = coalition_agent(room, make_user, "Moved", "+2348031240080", "ward", CHEDI, room["day2"])
    area = coalition.find_area(db, CHEDI, "ward")
    now = now_utc()
    with pytest.raises(CapturedInFuture):
        coalition.assignment_at_capture(db, a.id, area, room["day2"].id, now + timedelta(minutes=3), now=now)
    held = coalition.assignment_at_capture(db, a.id, area, room["day2"].id, now, now=now)
    assert held is not None and held.ended is False
    # Moved to Badume: a photo taken at Chedi while they held it is accepted (noted) for 24 hours.
    coalition.assign(db, a, coalition.find_area(db, BADUME, "ward"), room["day2"], actor_id=room["admin"].id)
    db.commit()
    later = now + timedelta(minutes=5)
    old = coalition.assignment_at_capture(db, a.id, area, room["day2"].id, now, now=later)
    assert old is not None and old.ended is True
    assert coalition.assignment_at_capture(db, a.id, area, room["day2"].id, now, now=now + timedelta(hours=25)) is None
    assert coalition.assignment_at_capture(db, a.id, area, room["day2"].id, later, now=later) is None


# --- Append-only --------------------------------------------------------------------------------------


def test_versions_readings_and_photos_are_guarded_by_the_database(room, make_user, client_as):
    db, gov = room["db"], room["gov"]
    c = client_as(coalition_agent(room, make_user, "Ward Agent", "+2348031240090", "ward", CHEDI, room["day2"]))
    _open_now(db, room["day2"])
    photo = stored_sheet(c, gov, CHEDI)
    run_jobs()
    sheet(c, gov, CHEDI, photo["id"])
    for sql in ("UPDATE collation_result_versions SET figures = '{}'::jsonb",
                "UPDATE collation_result_versions SET sn = 'X'",
                "DELETE FROM collation_result_versions",
                "UPDATE collation_readings SET reason = 'x'",
                "DELETE FROM collation_readings",
                "UPDATE collation_photos SET sha256 = repeat('b', 64)",
                "DELETE FROM collation_photos"):
        with SessionLocal() as s:
            with pytest.raises(DBAPIError):
                s.execute(text(sql))
                s.commit()
    # What may change: the status and findings of a version, the status of a photo.
    with SessionLocal() as s:
        s.execute(text("UPDATE collation_result_versions SET status = 'flagged', findings = '[]'::jsonb"))
        s.execute(text("UPDATE collation_photos SET status = 'missing'"))
        s.commit()


# --- The room: ward and LGA results beside the polling units ----------------------------------------------


def test_ward_results_show_the_sheet_beside_the_polling_units_sum_and_flag_differences(room, make_user, client_as):
    db, gov = room["db"], room["gov"]
    allow_no_photo(db, gov)
    ward = client_as(coalition_agent(room, make_user, "Ward Agent", "+2348031240100", "ward", CHEDI, room["day2"]))
    lga = client_as(coalition_agent(room, make_user, "LGA Agent", "+2348031240101", "lga", MUNICIPAL, room["day2"]))
    p1 = client_as(pu_agent(room, make_user, "PU One", "+2348031240102", K1, [gov]))
    p2 = client_as(pu_agent(room, make_user, "PU Two", "+2348031240103", K2, [gov]))
    p3 = client_as(pu_agent(room, make_user, "PU Three", "+2348031240104", K3, [gov]))
    _open_now(db, room["day2"])
    pu_result(p1, gov, K1, pdp=40, apc=20)
    pu_result(p2, gov, K2, pdp=20, apc=10, others=1)
    rejected = pu_result(p3, gov, K3, pdp=500, apc=500)
    # Only approved polling-unit results count in the sum (spec 8.21); a rejected one never
    # (status only; the trigger allows it).
    db.execute(text("UPDATE result_versions SET status = 'checked' WHERE result_id IN "
                    "(SELECT result_id FROM result_versions WHERE id <> :i)"),
               {"i": rejected["version"]["id"]})
    db.execute(text("UPDATE result_versions SET status = 'rejected' WHERE id = :i"),
               {"i": rejected["version"]["id"]})
    db.commit()
    r, _ = sheet(ward, gov, CHEDI, valid=91, pdp=60, apc=31, adc=0, lp=0, ndc=0, others=0)
    assert r.status_code == 201, r.text
    page = room["c"].get(f"/api/v1/collation-results?election={gov.id}&level=ward&state=20").json()
    assert page["form"] == "EC8B" and page["figures_source"] == "agent_reported" and "Not official" in page["notice"]
    rows = {row["code"]: row for row in page["rows"]}
    assert set(rows) == {CHEDI, BADUME}
    chedi = rows[CHEDI]
    # Sent with no photo (the election allows it): flagged for a person, as for EC8A.
    assert (chedi["polling_units"], chedi["pu_reported"], chedi["status"], chedi["status_label"]) == (
        3, 2, "flagged", "Flagged")
    assert [f["code"] for f in chedi["findings"]] == ["PHOTO_NONE"]
    lines = {l["key"]: (l["reported"], l["pu_sum"], l["differs"]) for l in chedi["lines"]}
    assert lines["PDP"] == (60, 60, False)
    assert lines["APC"] == (31, 30, True)
    assert lines["OTHERS"] == (0, 1, True)
    assert lines["valid"] == (91, 91, False)
    assert chedi["comparison"] == "differs"
    assert chedi["comparison_label"] == "Differs from the polling-unit results (2 of 3 polling units approved)"
    assert (chedi["agent_name"], chedi["sent_by"]) == ("Ward Agent", "Ward Agent")
    assert rows[BADUME]["status"] == "not_reported" and rows[BADUME]["comparison_label"] == "No collation result yet"
    assert all(l["reported"] is None for l in rows[BADUME]["lines"])
    assert page["totals"] == {"areas": 2, "with_agent": 1, "reported": 1, "flagged": 1, "differs": 1,
                              "polling_units": 4, "pu_reported": 2}
    # The sheet's figures are as sent: the difference changed nothing.
    db.expire_all()
    assert db.scalar(select(CollationResultVersion)).figures["parties"]["APC"] == 31
    # LGA page: the LGA sheet, and no LGA level for the Assembly election.
    sheet(lga, gov, MUNICIPAL, valid=91, pdp=60, apc=30, adc=0, lp=0, ndc=0, others=1)
    lpage = room["c"].get(f"/api/v1/collation-results?election={gov.id}&level=lga&state=20").json()
    muni = next(r for r in lpage["rows"] if r["code"] == MUNICIPAL)
    assert muni["comparison"] == "partial" and muni["comparison_label"] == (
        "Same as the polling units so far (2 of 3 approved)")
    r = room["c"].get(f"/api/v1/collation-results?election={room['sha'].id}&level=lga&state=20")
    assert r.status_code == 422 and "no local government level" in r.json()["detail"]


def test_coordinators_see_only_their_area_and_a_ward_coordinator_no_lga_sheet(room, make_user, client_as):
    db, gov = room["db"], room["gov"]
    allow_no_photo(db, gov)
    ward = client_as(coalition_agent(room, make_user, "Ward Agent", "+2348031240110", "ward", CHEDI, room["day2"]))
    _open_now(db, room["day2"])
    rid = sheet(ward, gov, CHEDI)[0].json()["result_id"]
    chedi_ward = room["pus"][K1].ward
    bichi_lga = room["pus"][KN].ward.lga
    in_ward = client_as(make_user("coordinator", email="w@example.com", scope_ward_id=chedi_ward.id))
    in_lga = client_as(make_user("coordinator", email="l@example.com", scope_lga_id=chedi_ward.lga_id))
    other = client_as(make_user("coordinator", email="o@example.com", scope_lga_id=bichi_lga.id))
    assert [r["code"] for r in in_ward.get(f"/api/v1/collation-results?election={gov.id}&level=ward").json()["rows"]] == [CHEDI]
    assert [r["code"] for r in in_lga.get(f"/api/v1/collation-results?election={gov.id}&level=lga").json()["rows"]] == [MUNICIPAL]
    assert in_ward.get(f"/api/v1/collation-results?election={gov.id}&level=lga").status_code == 404
    assert [r["code"] for r in other.get(f"/api/v1/collation-results?election={gov.id}&level=ward").json()["rows"]] == [BADUME]
    assert in_lga.get(f"/api/v1/collation-results/{rid}").status_code == 200
    assert other.get(f"/api/v1/collation-results/{rid}").status_code == 404
    assert ward.get(f"/api/v1/collation-results/{rid}").status_code == 403  # agents never reach staff routes
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "collation_result.viewed")) == 1


def test_staff_view_the_sheet_photo_audited_and_in_scope(room, make_user, client_as):
    db, gov = room["db"], room["gov"]
    c = client_as(coalition_agent(room, make_user, "Ward Agent", "+2348031240120", "ward", CHEDI, room["day2"]))
    _open_now(db, room["day2"])
    photo = stored_sheet(c, gov, CHEDI)
    link = room["c"].get(f"/api/v1/collation-photos/{photo['id']}/view")
    assert link.status_code == 200
    assert room["c"].get(link.json()["url"]).content == JPEG
    other = client_as(make_user("coordinator", email="o@example.com", scope_lga_id=room["pus"][KN].ward.lga_id))
    assert other.get(f"/api/v1/collation-photos/{photo['id']}/view").status_code == 404
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "collation_photo.viewed")) == 1


# --- The Agents screen and adding agents ----------------------------------------------------------------


def test_admins_add_coalition_agents_and_the_lists_count_them(room, make_user, client_as):
    db, c = room["db"], room["c"]
    day = room["day2"]
    r = c.post("/api/v1/coalition-agents", json={"full_name": "Bola Ward", "phone": "08031240130",
                                                  "agent_type": "ward", "area_code": CHEDI,
                                                  "election_day_id": str(day.id)})
    assert r.status_code == 201, r.text
    assert r.json()["area"]["code"] == CHEDI and r.json()["agent_type"] == "ward"
    # Through "add agent" too: a type and a ward/LGA code (text, leading zeros kept).
    r = c.post("/api/v1/agents", json={"full_name": "Lami LGA", "phone": "08031240131", "agent_type": "lga",
                                       "area_code": "020-24", "election_day_id": str(day.id)})
    assert r.status_code == 201, r.text
    assert r.json()["agent_type"] == "lga"
    # The ward already has a coalition agent: replace needed.
    r = c.post("/api/v1/coalition-agents", json={"full_name": "Second", "phone": "08031240132", "agent_type": "ward",
                                                  "area_code": CHEDI, "election_day_id": str(day.id)})
    assert r.status_code == 409 and "Replace them?" in r.json()["detail"]
    assert db.scalar(select(User.id).where(User.phone == "+2348031240132")) is None  # nothing half-saved
    # A wrong code, or the wrong kind of code.
    r = c.post("/api/v1/coalition-agents", json={"full_name": "X", "phone": "08031240133", "agent_type": "lga",
                                                  "area_code": CHEDI, "election_day_id": str(day.id)})
    assert r.status_code == 422 and "is not a local government code" in r.json()["detail"]
    assert c.post("/api/v1/agents", json={"full_name": "Y", "phone": "08031240134", "agent_type": "ward",
                                          "pu_code": K1}).status_code == 422
    listed = c.get(f"/api/v1/coalition-agents?level=ward&day={day.id}").json()
    assert listed["total"] == 1 and listed["counts"]["agents"] == 1 and listed["counts"]["pin_issued"] == 0
    item = listed["items"][0]
    assert (item["name"], item["area_code"], item["status"], item["status_label"], item["elections"]) == (
        "Bola Ward", CHEDI, "no_pin", "No PIN yet", 2)
    assert c.get(f"/api/v1/coalition-agents?level=lga&day={day.id}").json()["items"][0]["elections"] == 1
    # Coordinators: their own area only; a ward coordinator gets no LGA agents.
    chedi = room["pus"][K1].ward
    assert client_as(make_user("coordinator", email="w@example.com", scope_ward_id=chedi.id)).get(
        f"/api/v1/coalition-agents?level=lga&day={day.id}").json()["total"] == 0
    assert client_as(make_user("coordinator", email="o@example.com", scope_lga_id=room["pus"][KN].ward.lga_id)).get(
        f"/api/v1/coalition-agents?level=ward&day={day.id}").json()["total"] == 0
    # Coordinators cannot add.
    assert client_as(make_user("coordinator", email="z@example.com", scope_ward_id=chedi.id)).post(
        "/api/v1/coalition-agents", json={}).status_code == 403


def test_a_person_is_one_type_of_agent(room, make_user):
    db = room["db"]
    ward_agent = coalition_agent(room, make_user, "Ward Agent", "+2348031240140", "ward", CHEDI, room["day2"])
    with pytest.raises(Exception) as exc:
        assign(db, ward_agent, room["pus"][K1], elections=[room["gov"]], actor_id=room["admin"].id)
    assert "coalition agent" in str(exc.value)
    db.rollback()
    pu = pu_agent(room, make_user, "PU Agent", "+2348031240141", K1, [room["gov"]])
    with pytest.raises(coalition.CoalitionError):
        coalition.assign(db, pu, coalition.find_area(db, CHEDI, "ward"), room["day2"], actor_id=room["admin"].id)
    with pytest.raises(coalition.CoalitionError):
        coalition.set_type(db, pu, "ward", actor_id=room["admin"].id)  # still on a polling-unit list
    db.rollback()


# --- The agent list import with a type column ----------------------------------------------------------------


def test_an_agent_list_with_a_type_column_adds_coalition_agents_beside_polling_unit_agents(room, make_user):
    c, db = room["c"], room["db"]
    pu_agent(room, make_user, "Existing PU", "+2348031240150", KN, [room["gov"]])
    content = csv_file(
        ["Ade PU", "08031240151", K1, "", "", ""],
        ["Bisi Ward", "08031240152", "", "ward", CHEDI, ""],
        ["Chika LGA", "08031240153", "", "LGA", MUNICIPAL, ""],
        ["Dayo Ward", "08031240154", "", "ward", "20-99-01", ""],          # no such ward
        ["Existing PU", "08031240150", "", "ward", BADUME, ""],            # a polling-unit agent already
        ["Eze", "08031240155", "", "senator", CHEDI, ""],                  # unknown type
        ["Femi Ward", "08031240156", "", "ward", CHEDI, ""],                # Chedi twice
        header="name,phone,pu_code,type,area_code,notes")
    up = upload(c, [room["gov"], room["sha"]], room["kano"], content)
    assert up["status"] == "ready", up
    assert (up["counts"]["new"], up["counts"]["coalition"], up["counts"]["problems"]) == (3, 2, 4)
    bad = problems(c, up)
    assert "is not on INEC's list of wards" in bad[5]
    assert "is a polling-unit agent; a person is one type of agent" in bad[6]
    assert '"senator" is not an agent type' in bad[7]
    assert f"{CHEDI} is also on line 3" in bad[8]
    done = confirm(c, up)
    assert done["status"] == "confirmed" and done["outcome"]["coalition_added"] == 2, done
    db.expire_all()
    bisi = db.scalar(select(User).where(User.phone == "+2348031240152"))
    chika = db.scalar(select(User).where(User.phone == "+2348031240153"))
    assert (bisi.agent_type, chika.agent_type) == ("ward", "lga")
    assert coalition.active_assignment(db, bisi.id, room["day2"].id).ward.name == "CHEDI"
    assert db.scalar(select(User.agent_type).where(User.phone == "+2348031240151")) == "polling_unit"
    # The same file again changes nothing.
    again = upload(c, [room["gov"], room["sha"]], room["kano"], content, name="again.csv")
    assert (again["counts"]["new"], again["counts"]["unchanged"]) == (0, 3)


def test_coalition_rows_in_a_list_have_their_own_conflicts(room, make_user):
    c, db = room["c"], room["db"]
    coalition_agent(room, make_user, "Holder", "+2348031240160", "ward", CHEDI, room["day2"])
    mover = coalition_agent(room, make_user, "Mover", "+2348031240161", "ward", BADUME, room["day2"])
    content = csv_file(["Taker", "08031240162", "", "ward", CHEDI],
                       ["Mover", "08031240161", "", "ward", CHEDI],
                       header="name,phone,pu_code,type,area_code")
    up = upload(c, [room["gov"]], room["kano"], content)
    assert up["counts"]["problems"] == 1  # Chedi twice: the second row
    kinds = sorted(x["type"] for x in conflicts(c, up))
    assert kinds == ["area_taken"]
    content = csv_file(["Mover", "08031240161", "", "ward", CHEDI], header="name,phone,pu_code,type,area_code")
    up = upload(c, [room["gov"]], room["kano"], content, name="move.csv")
    assert sorted(x["type"] for x in conflicts(c, up)) == ["area_elsewhere", "area_taken"]
    done = confirm(c, up, all="replace")
    assert (done["outcome"]["coalition_added"], done["outcome"]["coalition_replaced"],
            done["outcome"]["coalition_moved"]) == (1, 1, 1)
    db.expire_all()
    assert coalition.active_assignment(db, mover.id, room["day2"].id).ward.name == "CHEDI"
    assert db.scalar(select(func.count()).select_from(CoalitionAssignment)
                     .where(CoalitionAssignment.ended_at.is_not(None))) == 2  # history kept


def test_an_lga_row_for_an_assembly_only_list_is_a_problem(room):
    c = room["c"]
    up = upload(c, [room["sha"]], room["kano"], csv_file(["Lga", "08031240170", "", "lga", MUNICIPAL],
                                                         header="name,phone,pu_code,type,area_code"))
    assert "State House of Assembly has no local government level" in problems(c, up)[2]


# --- Polling-unit behaviour unchanged ------------------------------------------------------------------------


def test_polling_unit_results_and_totals_never_include_collation_figures(room, make_user, client_as):
    db, gov = room["db"], room["gov"]
    allow_no_photo(db, gov)
    ward = client_as(coalition_agent(room, make_user, "Ward Agent", "+2348031240180", "ward", CHEDI, room["day2"]))
    pu = client_as(pu_agent(room, make_user, "PU Agent", "+2348031240181", K1, [gov]))
    _open_now(db, room["day2"])
    pu_result(pu, gov, K1, pdp=40, apc=20)
    sheet(ward, gov, CHEDI, valid=900, pdp=500, apc=400, adc=0, lp=0, ndc=0, others=0)
    assert db.scalar(select(func.count()).select_from(Result)) == 1
    # Room totals count approved results only (spec 8.21).
    db.execute(text("UPDATE result_versions SET status = 'checked'"))
    db.commit()
    view = room["c"].get(f"/api/v1/elections/{gov.id}/results").json()
    assert view["area"]["reported"] == 1
    totals = {p["code"]: p["votes"] for p in view["area"]["totals"]} if isinstance(view["area"]["totals"], list) \
        else view["area"]["totals"]
    assert totals["PDP"] == 40 and totals["APC"] == 20
    assert db.scalar(select(func.count()).select_from(CollationResult)) == 1


# --- The migration --------------------------------------------------------------------------------------------


def _alembic():
    from alembic.config import Config

    api = Path(__file__).resolve().parents[1]
    cfg = Config(str(api / "alembic.ini"))
    cfg.set_main_option("script_location", str(api / "alembic"))
    return cfg


def test_the_migration_goes_down_and_up_keeping_polling_unit_data(room, make_user):
    """Additive only: down removes just the new tables and column; existing
    agents and assignments are untouched both ways; up again defaults every
    agent to polling_unit."""
    from alembic import command

    db = room["db"]
    pu_agent(room, make_user, "PU Agent", "+2348031240190", K1, [room["gov"]])
    coalition_agent(room, make_user, "Ward Agent", "+2348031240191", "ward", CHEDI, room["day2"])
    before = db.execute(text("SELECT count(*) FROM users")).scalar(), \
        db.execute(text("SELECT count(*) FROM agent_assignments")).scalar()
    db.close()
    cfg = _alembic()
    command.downgrade(cfg, "c6e8a0b2d4f6")
    with SessionLocal() as s:
        tables = set(s.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")))
        assert not {"coalition_assignments", "collation_photos", "collation_readings", "collation_results",
                    "collation_result_versions"} & tables
        cols = set(s.scalars(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'users'")))
        assert "agent_type" not in cols
        assert (s.execute(text("SELECT count(*) FROM users")).scalar(),
                s.execute(text("SELECT count(*) FROM agent_assignments")).scalar()) == before
    command.upgrade(cfg, "head")
    with SessionLocal() as s:
        assert set(s.scalars(text("SELECT DISTINCT agent_type FROM users"))) == {"polling_unit"}
        assert s.execute(text("SELECT count(*) FROM coalition_assignments")).scalar() == 0
        assert s.execute(text("SELECT count(*) FROM agent_assignments")).scalar() == before[1]


def test_the_migration_module_is_additive_only():
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "d7f9b1c3e5a7_coalition_agents.py"
    spec = importlib.util.spec_from_file_location("m_coalition", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.down_revision == "c6e8a0b2d4f6"
    source = path.read_text(encoding="utf-8")
    upgrade = source[source.index("def upgrade"):source.index("def downgrade")]
    for word in ("op.drop_", "alter_column", "rename", "DROP ", "DELETE FROM", "UPDATE users", "TRUNCATE"):
        assert word not in upgrade, word
