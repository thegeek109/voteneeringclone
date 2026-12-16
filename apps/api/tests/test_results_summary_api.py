"""Situation-room result summaries against the local PostgreSQL test database."""

import copy
import hashlib
import json
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import text, event, insert, select, update

from app.models.results import Result, ResultStatus, ResultVersion
from app.models.geography import FederalConstituency, SenatorialDistrict
from app.core.config import settings
from app.services import photo_jobs
from app.services.agents import assign
from app.services import elections as election_service
from app.services.elections import lagos_today, load_election
from app.services.ocr import FakeOcrProvider
from app.services.storage import get_storage
from app.worker import Worker
from conftest import current_election_id

DATA = Path(__file__).parent / "sample-data"
SAMPLE = json.loads((DATA / "test-election.json").read_text(encoding="utf-8"))
PU = "31-12-02-006"
FIELDS = {"registered": 812, "accredited": 412, "issued": 450, "unused": 45,
          "spoiled": 3, "rejected": 7, "valid": 395, "used": 405}
PARTIES = {"ADC": 12, "APC": 140, "LP": 20, "NDC": 8, "PDP": 190, "OTHERS": 25}


@pytest.fixture(autouse=True)
def local_photo_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_provider", "local")
    monkeypatch.setattr(settings, "storage_local_dir", tmp_path / "uploads")


@pytest.fixture(autouse=True)
def lagos_day(monkeypatch):
    """Today's date in Nigeria, as the API sees it: the sample election's date
    unless a test moves it (lagos_day["today"] = ...)."""
    day = {"today": date.fromisoformat(SAMPLE["election_date"])}
    monkeypatch.setattr(election_service, "lagos_today", lambda now=None: day["today"])
    return day


def setup_summary(db, geo, make_user, client_as):
    load_election(db, copy.deepcopy(SAMPLE), actor_id=None)
    admin = make_user("admin", email="summary-admin@example.com")
    return {"geo": geo, "admin": admin, "client": client_as(admin),
            "make_user": make_user, "client_as": client_as}


def add_agent(ctx, db, pu_code, suffix):
    agent = ctx["make_user"]("agent", phone=f"+2348030000{suffix}", full_name=f"Agent {suffix}")
    assign(db, agent, ctx["geo"][pu_code], actor_id=ctx["admin"].id)
    db.commit()
    return ctx["client_as"](agent)


def with_photo(client, pu_code, election_id=None):
    content = b"\xff\xd8\xff\xe0" + b"summary test image " * 100 + b"\xff\xd9"
    response = client.post("/api/v1/me/photos", json={
        "client_id": str(uuid.uuid4()), "pu_code": pu_code,
        "election_id": election_id or current_election_id(),
        "sha256": hashlib.sha256(content).hexdigest(), "size": len(content),
        "content_type": "image/jpeg", "captured_at": "2026-11-15T00:00:00Z",
    })
    assert response.status_code == 201, response.text
    photo = response.json()
    upload = photo["upload"]
    assert client.request(upload["method"], upload["url"], content=content,
                          headers=upload["headers"]).status_code == 200
    assert client.post(f"/api/v1/me/photos/{photo['id']}/uploaded").status_code == 200
    context = photo_jobs.JobContext(
        storage=get_storage(),
        ocr=FakeOcrProvider({"fields": FIELDS, "parties": {
            **{code: value for code, value in PARTIES.items() if code != "OTHERS"},
            "A": PARTIES["OTHERS"],
        }}),
    )
    Worker(session_factory=lambda: __import__("app.db.session", fromlist=["SessionLocal"]).SessionLocal(),
           context=context, worker_id="summary-test").drain()
    return photo["id"]


def approve_all(db):
    """Approve every current version: only approved results count in the totals (spec 8.21)."""
    db.execute(update(ResultVersion).where(ResultVersion.id.in_(select(Result.current_version_id)),
                                           ResultVersion.status != ResultStatus.REJECTED)
               .values(status=ResultStatus.CHECKED))
    db.commit()


def submit(client, *, pu_code, valid=395, pdp=190, others=25, photo_id=None, election_id=None):
    fields = {**FIELDS, "valid": valid}
    parties = {**PARTIES, "PDP": pdp, "OTHERS": others}
    return client.post("/api/v1/me/results", json={
        "idempotency_key": str(uuid.uuid4()), "pu_code": pu_code,
        "fields": fields, "parties": parties, "photo_id": photo_id,
        "election_id": election_id or current_election_id(),
        "submitted_at": "2026-11-15T00:00:00Z",
    })


def test_summary_is_scoped_and_uses_tracked_party_order(db, geo, make_user, client_as):
    ctx = setup_summary(db, geo, make_user, client_as)
    response = ctx["client"].get("/api/v1/results/summary")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["area"]["level"] == "state"
    assert data["coverage"]["polling_units"] == 6
    assert data["parties"][-1] == {"code": "OTHERS", "name": "All other parties"}
    assert data["statuses"]["not_reported"] == 6
    assert {x["code"] for x in data["children"]} == {"05", "12"}
    assert sum(x["coverage"]["polling_units"] for x in data["children"]) == 6

    coord = make_user("coordinator", email="summary-coord@example.com",
                      scope_lga_id=geo[PU].ward.lga_id)
    db.commit()
    scoped = client_as(coord).get("/api/v1/results/summary")
    assert scoped.status_code == 200
    assert scoped.json()["coverage"]["polling_units"] == 4
    assert client_as(make_user("agent", phone="+2348030000091")).get(
        "/api/v1/results/summary").status_code == 403


def test_rejected_is_reported_but_excluded_from_counted_and_totals(db, geo, make_user, client_as):
    ctx = setup_summary(db, geo, make_user, client_as)
    client = add_agent(ctx, db, PU, "0092")
    response = submit(client, pu_code=PU, photo_id=with_photo(client, PU))
    assert response.status_code == 201, response.text
    result = db.scalar(select(Result).where(Result.polling_unit_id == geo[PU].id))
    result.current_version.status = ResultStatus.REJECTED
    db.commit()
    data = ctx["client"].get("/api/v1/results/summary").json()
    assert data["coverage"]["reported"] == 1
    assert data["coverage"]["counted"] == 0
    assert data["statuses"]["rejected"] == 1
    assert sum(data["totals"].values()) == 0


def test_correction_uses_only_latest_version_figures(db, geo, make_user, client_as):
    ctx = setup_summary(db, geo, make_user, client_as)
    agent = add_agent(ctx, db, PU, "0093")
    first = submit(agent, pu_code=PU, photo_id=with_photo(agent, PU))
    assert first.status_code == 201, first.text
    corrected = agent.post(f"/api/v1/me/results/{first.json()['result_id']}/corrections", json={
        "idempotency_key": str(uuid.uuid4()), "fields": {**FIELDS, "valid": 400},
        "parties": {**PARTIES, "PDP": 195}, "photo_id": with_photo(agent, PU),
        "election_id": current_election_id(), "submitted_at": "2026-11-15T00:00:00Z",
        "reason": "Corrected PDP figure",
    })
    assert corrected.status_code == 201, corrected.text
    approve_all(db)  # only approved results count (spec 8.21)
    data = ctx["client"].get("/api/v1/results/summary").json()
    assert data["coverage"]["reported"] == data["coverage"]["counted"] == 1
    assert data["totals"]["PDP"] == 195
    assert data["total_valid_votes"] == 400 == sum(data["totals"].values())
    assert data["sheet_valid_votes"] == 400
    assert data["sheet_total_mismatches"] == 0
    pu = next(child for child in ctx["client"].get(
        "/api/v1/results/summary", params={"ward": str(geo[PU].ward_id)}
    ).json()["children"] if child["code"] == PU)
    assert pu["version_number"] == 2


def test_only_checked_counts_and_awaiting_and_flagged_are_waiting(db, geo, make_user, client_as):
    ctx = setup_summary(db, geo, make_user, client_as)
    statuses = [ResultStatus.AWAITING_CHECK, ResultStatus.FLAGGED, ResultStatus.CHECKED]
    pu_codes = [PU, "31-12-02-007", "31-12-01-001"]
    result_rows = []
    for i, (pu_code, status) in enumerate(zip(pu_codes, statuses), start=94):
        client = add_agent(ctx, db, pu_code, str(i))
        assert submit(client, pu_code=pu_code, photo_id=with_photo(client, pu_code)).status_code == 201
        result = db.scalar(select(Result).where(Result.polling_unit_id == ctx["geo"][pu_code].id))
        result_rows.append((result, status))
    for result, status in result_rows:
        db.execute(update(ResultVersion).where(
            ResultVersion.result_id == result.id,
            ResultVersion.id == result.current_version_id,
        ).values(status=status, findings=[]))
    db.commit()
    data = ctx["client"].get("/api/v1/results/summary").json()
    # Spec 8.21: only the approved (Checked) result counts; the other two wait for approval.
    assert data["coverage"]["counted"] == 1
    assert data["coverage"]["waiting"] == 2
    assert [data["statuses"][s.value] for s in statuses] == [1, 1, 1]
    assert data["totals"]["PDP"] == 190
    assert data["total_valid_votes"] == 395 == sum(data["totals"].values())
    assert data["sheet_valid_votes"] == 395
    assert data["sheet_total_mismatches"] == 0


def test_headline_is_the_party_sum_and_a_mismatched_sheet_is_counted_at_every_level(
    db, geo, make_user, client_as
):
    """One sheet says valid 400 but its parties add up to 395; another adds up."""
    ctx = setup_summary(db, geo, make_user, client_as)
    mikang = geo[PU].ward.lga
    district = SenatorialDistrict(code="SD-T", name="SD Test", state_id=mikang.state_id)
    federal = FederalConstituency(code="FC-T", name="FC Test", state_id=mikang.state_id)
    db.add_all([district, federal])
    db.flush()
    mikang.senatorial_district_id, mikang.federal_constituency_id = district.id, federal.id
    db.commit()
    agent = add_agent(ctx, db, PU, "0096")
    response = submit(agent, pu_code=PU, valid=400, photo_id=with_photo(agent, PU))
    assert response.status_code == 201, response.text
    good_pu = "31-12-02-007"
    other = add_agent(ctx, db, good_pu, "0098")
    assert submit(other, pu_code=good_pu, photo_id=with_photo(other, good_pu)).status_code == 201

    client = ctx["client"]
    approve_all(db)  # only approved results count (spec 8.21)
    views = {
        "state": client.get("/api/v1/results/summary").json(),
        "lga": client.get("/api/v1/results/summary", params={"lga": str(mikang.id)}).json(),
        "ward": client.get("/api/v1/results/summary", params={"ward": str(geo[PU].ward_id)}).json(),
        "senatorial_district": client.get("/api/v1/results/summary", params={"senatorial_district": str(district.id)}).json(),
        "federal_constituency": client.get("/api/v1/results/summary", params={"federal_constituency": str(federal.id)}).json(),
    }
    for level, data in views.items():
        assert data["area"]["level"] == level
        assert "total_valid_votes_from_parties" not in data
        assert data["total_valid_votes"] == 395 * 2 == sum(data["totals"].values()), level
        assert data["sheet_valid_votes"] == 400 + 395, level
        assert data["sheet_total_mismatches"] == 1, level
        for child in data["children"]:
            assert "total_valid_votes_from_parties" not in child
            assert child["total_valid_votes"] == sum(child["totals"].values())
            assert {"sheet_valid_votes", "sheet_total_mismatches"} <= child.keys()
        assert sum(c["sheet_total_mismatches"] for c in data["children"]) == 1, level
        assert sum(c["sheet_valid_votes"] for c in data["children"]) == 795, level
    pus = {c["code"]: c for c in views["ward"]["children"]}
    assert (pus[PU]["total_valid_votes"], pus[PU]["sheet_valid_votes"], pus[PU]["sheet_total_mismatches"]) == (395, 400, 1)
    assert pus[PU]["status"] == "checked"  # flagged by the arithmetic check, then approved: it counts

    # Rejected: out of every total, including the mismatch count.
    result = db.scalar(select(Result).where(Result.polling_unit_id == geo[PU].id))
    result.current_version.status = ResultStatus.REJECTED
    db.commit()
    data = client.get("/api/v1/results/summary").json()
    assert (data["total_valid_votes"], data["sheet_valid_votes"], data["sheet_total_mismatches"]) == (395, 395, 0)


def test_ward_children_include_string_codes_status_and_zero_noncounted_totals(
    db, geo, make_user, client_as
):
    ctx = setup_summary(db, geo, make_user, client_as)
    client = add_agent(ctx, db, PU, "0097")
    assert submit(client, pu_code=PU, photo_id=with_photo(client, PU)).status_code == 201
    result = db.scalar(select(Result).where(Result.polling_unit_id == geo[PU].id))
    db.execute(update(ResultVersion).where(ResultVersion.id == result.current_version_id)
               .values(status=ResultStatus.AWAITING_CHECK, findings=[]))
    db.commit()
    one = ctx["client"].get("/api/v1/results/summary", params={"ward": str(geo[PU].ward_id)})
    assert one.status_code == 200, one.text
    data = one.json()
    assert data["area"]["parent"] == {
        "id": str(geo[PU].ward.lga_id), "name": geo[PU].ward.lga.name,
    }
    reported = next(child for child in data["children"] if child["code"] == PU)
    assert reported["level"] == "pu" and isinstance(reported["code"], str)
    assert reported["code"] == "31-12-02-006"
    assert (reported["status"], reported["status_label"], reported["version_number"]) == (
        "awaiting_check", "Awaiting check", 1)
    assert reported["result_id"]
    unreported = next(child for child in data["children"] if child["status"] == "not_reported")
    assert unreported["version_number"] is None and unreported["result_id"] is None
    assert set(unreported["totals"].values()) == {0}
    rejected_client = add_agent(ctx, db, "31-12-02-007", "0098")
    assert submit(rejected_client, pu_code="31-12-02-007",
                  photo_id=with_photo(rejected_client, "31-12-02-007")).status_code == 201
    result = db.scalar(select(Result).where(Result.polling_unit_id == geo["31-12-02-007"].id))
    db.execute(update(ResultVersion).where(ResultVersion.id == result.current_version_id)
               .values(status=ResultStatus.REJECTED))
    db.commit()
    data = ctx["client"].get("/api/v1/results/summary", params={"ward": str(geo[PU].ward_id)}).json()
    rejected = next(child for child in data["children"] if child["status"] == "rejected")
    assert set(rejected["totals"].values()) == {0}


def test_lga_children_are_wards_whose_totals_sum_to_lga(db, geo, make_user, client_as):
    ctx = setup_summary(db, geo, make_user, client_as)
    client = add_agent(ctx, db, PU, "0099")
    assert submit(client, pu_code=PU, photo_id=with_photo(client, PU)).status_code == 201
    data = ctx["client"].get("/api/v1/results/summary", params={
        "lga": str(geo[PU].ward.lga_id)}).json()
    assert {child["level"] for child in data["children"]} == {"ward"}
    assert sum(child["coverage"]["polling_units"] for child in data["children"]) == data["coverage"]["polling_units"]
    for code, total in data["totals"].items():
        assert sum(child["totals"][code] for child in data["children"]) == total


def test_summary_selects_election_and_counts_each_pu_once_per_election(db, geo, make_user, client_as):
    ctx = setup_summary(db, geo, make_user, client_as)
    first = ctx["client"].get("/api/v1/elections/current").json()
    agent = add_agent(ctx, db, PU, "0101")
    assert submit(agent, pu_code=PU, photo_id=with_photo(agent, PU), election_id=first["id"]).status_code == 201
    other = copy.deepcopy(SAMPLE)
    other["name"] = "TEST second same-day contest"
    other["make_current"] = True
    second_result = load_election(db, other, actor_id=None)
    db.commit()
    second_id = str(second_result.election_id)
    approve_all(db)  # only approved results count (spec 8.21)
    old_summary = ctx["client"].get("/api/v1/results/summary", params={"election": first["id"]}).json()
    new_summary = ctx["client"].get("/api/v1/results/summary", params={"election": second_id}).json()
    assert old_summary["coverage"]["reported"] == 1
    assert old_summary["coverage"]["counted"] == 1
    assert new_summary["coverage"]["reported"] == 0
    assert sum(area["coverage"]["polling_units"] for area in new_summary["children"]) == 6


def test_same_photo_at_same_pu_in_another_election_flags_result(db, geo, make_user, client_as):
    ctx = setup_summary(db, geo, make_user, client_as)
    first = ctx["client"].get("/api/v1/elections/current").json()
    agent = add_agent(ctx, db, PU, "0102")
    assert submit(agent, pu_code=PU, photo_id=with_photo(agent, PU), election_id=first["id"]).status_code == 201
    second_spec = copy.deepcopy(SAMPLE)
    second_spec["name"] = "TEST another same-day contest"
    second_spec["make_current"] = True
    second = load_election(db, second_spec, actor_id=None)
    db.commit()
    second_id = str(second.election_id)
    second_photo = with_photo(agent, PU, second_id)
    response = submit(agent, pu_code=PU, photo_id=second_photo, election_id=second_id)
    assert response.status_code == 201, response.text
    assert response.json()["version"]["status"] == "flagged"
    assert "cross_election_duplicate_photo" in [f["code"] for f in response.json()["version"]["findings"]]


def test_same_photo_reused_for_same_election_does_not_cross_flag(db, geo, make_user, client_as):
    ctx = setup_summary(db, geo, make_user, client_as)
    election_id = ctx["client"].get("/api/v1/elections/current").json()["id"]
    agent = add_agent(ctx, db, PU, "0104")
    photo_id = with_photo(agent, PU, election_id)
    first = submit(agent, pu_code=PU, photo_id=photo_id, election_id=election_id)
    assert first.status_code == 201, first.text
    correction = agent.post(f"/api/v1/me/results/{first.json()['result_id']}/corrections", json={
        "idempotency_key": str(uuid.uuid4()), "fields": FIELDS, "parties": PARTIES,
        "photo_id": with_photo(agent, PU, election_id), "election_id": election_id,
        "submitted_at": "2026-11-15T00:00:00Z", "reason": "Retake for same contest",
    })
    assert correction.status_code == 201, correction.text
    assert "cross_election_duplicate_photo" not in [
        finding["code"] for finding in correction.json()["version"]["findings"]]


def test_election_day_statuses_and_election_type_api_shapes(db, geo, make_user, client_as):
    ctx = setup_summary(db, geo, make_user, client_as)
    agent = add_agent(ctx, db, PU, "0105")
    election = ctx["client"].get("/api/v1/elections/current").json()
    assert election["election_type"] == "governorship"
    rows = ctx["client"].get("/api/v1/elections").json()
    assert rows and all(set(row) == {"id", "type", "label", "date", "is_current", "day_id", "archived", "archived_at", "is_test"} for row in rows)
    assert rows[0]["type"] == "governorship"
    day = agent.get("/api/v1/me/election-day").json()
    assert set(day) == {"date", "checked_in", "elections", "state_name", "lga_name", "election_day_label",
                        "in_progress", "listed", "message", "agent_type", "collation"}
    # Three agent types: a polling-unit agent's day says so and has no collation sheet.
    assert (day["agent_type"], day["collation"]) == ("polling_unit", None)
    item = next(row for row in day["elections"] if row["id"] == election["id"])
    assert (item["type"], item["status"], item["result_id"], item["version_number"]) == (
        "governorship", "not_sent", None, None)
    photo = with_photo(agent, PU, election["id"])
    sent = submit(agent, pu_code=PU, photo_id=photo, election_id=election["id"])
    assert sent.status_code == 201, sent.text
    day = agent.get("/api/v1/me/election-day").json()
    item = next(row for row in day["elections"] if row["id"] == election["id"])
    assert item["status"] in {"awaiting_check", "flagged"}
    assert item["result_id"] == sent.json()["result_id"] and item["version_number"] == 1


def test_an_election_before_its_date_is_refused_for_photo_result_and_correction(
        db, geo, make_user, client_as, lagos_day):
    # Agents may send from the election date on (later ones are kept and,
    # after the deadline, flagged); never before it.
    ctx = setup_summary(db, geo, make_user, client_as)
    agent = add_agent(ctx, db, PU, "0106")
    original = ctx["client"].get("/api/v1/elections/current").json()["id"]
    first = submit(agent, pu_code=PU, photo_id=with_photo(agent, PU), election_id=original)
    assert first.status_code == 201, first.text
    lagos_day["today"] = date(2027, 2, 5)  # the day before the original election

    photo_response = agent.post("/api/v1/me/photos", json={
        "election_id": original, "client_id": str(uuid.uuid4()), "pu_code": PU,
        "sha256": "a" * 64, "size": 100, "content_type": "image/jpeg",
        "captured_at": "2026-11-15T00:00:00Z",
    })
    assert photo_response.status_code == 404
    assert "not on your election day" in photo_response.json()["detail"]
    result_response = submit(agent, pu_code=PU, election_id=original)
    assert result_response.status_code == 404
    assert "not on your election day" in result_response.json()["detail"]
    correction = agent.post(f"/api/v1/me/results/{first.json()['result_id']}/corrections", json={
        "idempotency_key": str(uuid.uuid4()), "fields": FIELDS, "parties": PARTIES,
        "election_id": original, "submitted_at": "2026-11-15T00:00:00Z",
        "reason": "Wrong election day", 
    })
    assert correction.status_code == 404
    assert "not on your election day" in correction.json()["detail"]


def test_senatorial_and_federal_rollups_include_lgas_and_add_up(db, geo, make_user, client_as):
    ctx = setup_summary(db, geo, make_user, client_as)
    mikang = geo[PU].ward.lga
    state_id = mikang.state_id
    other_lga = geo["31-05-01-001"].ward.lga
    district = SenatorialDistrict(code="PLATEAU CENTRAL", name="Plateau Central", state_id=state_id)
    district2 = SenatorialDistrict(code="PLATEAU NORTH", name="Plateau North", state_id=state_id)
    federal = FederalConstituency(code="MIKANG-MANGU", name="Mikang/Mangu", state_id=state_id)
    federal2 = FederalConstituency(code="JOS NORTH", name="Jos North", state_id=state_id)
    db.add_all([district, district2, federal, federal2])
    db.flush()
    mikang.senatorial_district_id = district.id
    mikang.federal_constituency_id = federal.id
    other_lga.senatorial_district_id = district2.id
    other_lga.federal_constituency_id = federal2.id
    db.commit()
    first_agent = add_agent(ctx, db, PU, "0107")
    assert submit(first_agent, pu_code=PU, photo_id=with_photo(first_agent, PU)).status_code == 201
    other_pu = "31-05-01-001"
    second_agent = add_agent(ctx, db, other_pu, "0108")
    assert submit(second_agent, pu_code=other_pu,
                  photo_id=with_photo(second_agent, other_pu)).status_code == 201
    state = ctx["client"].get("/api/v1/results/summary").json()
    district_rows = ctx["client"].get("/api/v1/senatorial-districts").json()
    federal_rows = ctx["client"].get("/api/v1/federal-constituencies").json()
    assert {frozenset(x) for x in district_rows} == {frozenset({"id", "code", "name", "state_id"})}
    assert {frozenset(x) for x in federal_rows} == {frozenset({"id", "code", "name", "state_id"})}
    for filter_key, area_id in (("senatorial_district", district.id), ("federal_constituency", federal.id)):
        response = ctx["client"].get("/api/v1/results/summary", params={filter_key: str(area_id)})
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["area"]["level"] == filter_key
        assert data["children"] and all(child["level"] == "lga" for child in data["children"])
        assert sum(child["coverage"]["polling_units"] for child in data["children"]) == data["coverage"]["polling_units"]
        for code, total in data["totals"].items():
            assert sum(child["totals"][code] for child in data["children"]) == total
    for filter_key, ids in (("senatorial_district", [district.id, district2.id]),
                            ("federal_constituency", [federal.id, federal2.id])):
        rollups = [ctx["client"].get("/api/v1/results/summary", params={filter_key: str(area_id)}).json()
                   for area_id in ids]
        assert sum(area["coverage"]["polling_units"] for area in rollups) == state["coverage"]["polling_units"]
        for code, total in state["totals"].items():
            assert sum(area["totals"][code] for area in rollups) == total


def test_agent_cannot_select_an_election_from_another_day(db, geo, make_user, client_as, lagos_day):
    ctx = setup_summary(db, geo, make_user, client_as)
    agent = make_user("agent", phone="+2348030000103", full_name="Election Day Agent")
    assign(db, agent, geo[PU], actor_id=ctx["admin"].id)
    db.commit()
    first_id = ctx["client"].get("/api/v1/elections/current").json()["id"]
    next_day = copy.deepcopy(SAMPLE)
    next_day["name"] = "TEST election on another date"
    next_day["election_date"] = "2027-01-17"
    next_day["make_current"] = True
    load_election(db, next_day, actor_id=None)
    db.commit()
    lagos_day["today"] = date(2027, 1, 17)
    response = client_as(agent).get("/api/v1/me/election", params={"election": first_id})
    assert response.status_code == 404
    assert response.json()["detail"] == "This election is not on your election day."


def test_unknown_areas_and_conflicting_area_filters_are_refused(db, geo, make_user, client_as):
    ctx = setup_summary(db, geo, make_user, client_as)
    client = ctx["client"]
    for area, message in (("lga", "LGA not found"), ("ward", "Ward not found")):
        response = client.get("/api/v1/results/summary", params={area: str(uuid.uuid4())})
        assert response.status_code == 404
        assert response.json()["detail"] == message
    response = client.get("/api/v1/results/summary", params={"lga": str(geo[PU].ward.lga_id),
                                                              "ward": str(geo[PU].ward_id)})
    assert response.status_code == 422


def test_coordinator_area_scope_and_signed_out_access(db, geo, make_user, client_as, client):
    ctx = setup_summary(db, geo, make_user, client_as)
    inside = make_user("coordinator", email="summary-in@example.com",
                       scope_lga_id=geo[PU].ward.lga_id)
    outside = make_user("coordinator", email="summary-out@example.com",
                        scope_lga_id=geo["31-05-01-001"].ward.lga_id)
    db.commit()
    inside_client = client_as(inside)
    assert inside_client.get("/api/v1/results/summary", params={"lga": str(geo[PU].ward.lga_id)}).status_code == 200
    assert inside_client.get("/api/v1/results/summary", params={"ward": str(geo[PU].ward_id)}).status_code == 200
    for params in ({"lga": str(geo["31-05-01-001"].ward.lga_id)},
                   {"ward": str(geo["31-05-01-001"].ward_id)}):
        assert inside_client.get("/api/v1/results/summary", params=params).status_code == 404
    outside_client = client_as(outside)
    assert outside_client.get("/api/v1/results/summary", params={"lga": str(geo[PU].ward.lga_id)}).status_code == 404
    assert client.get("/api/v1/results/summary").status_code == 401


def test_summary_sql_performance_and_fixed_query_count(db, geo, make_user, client_as, capsys):
    """Exercise state/LGA/ward summaries with 5,000 PUs and 15,000 result rows."""
    from app.models.agents import AgentAssignment
    from app.models.election import Election
    from app.models.geography import PollingUnit, Ward
    from app.models.results import Result

    ctx = setup_summary(db, geo, make_user, client_as)
    lga = geo[PU].ward.lga
    election_ids = [uuid.UUID(ctx["client"].get("/api/v1/elections/current").json()["id"])]
    for index, (name, kind) in enumerate((
        ("PERF Senate", "senate"), ("PERF House", "house_of_reps"),
    ), start=1):
        spec = copy.deepcopy(SAMPLE)
        spec["name"] = name
        spec["election_type"] = kind
        spec["make_current"] = True
        loaded = load_election(db, spec, actor_id=None)
        election_ids.append(loaded.election_id)
    db.commit()

    wards = [Ward(lga_id=lga.id, code=f"{index:02d}", name=f"Performance ward {index}")
             for index in range(3, 9)]
    db.add_all(wards)
    db.flush()
    pu_ids = []
    pu_rows = []
    for index in range(5000):
        ward_index = min(index // 834, 5)
        local_number = index % 834 + 1
        ward = wards[ward_index]
        pu_id = uuid.uuid4()
        pu_ids.append(pu_id)
        pu_rows.append({
            "id": pu_id, "ward_id": ward.id, "code": f"{local_number:03d}",
            "full_code": f"31-12-{int(ward.code):02d}-{local_number:03d}",
            "name": f"Performance PU {index + 1}", "is_active": True,
        })
    db.execute(insert(PollingUnit), pu_rows)

    agent = make_user("agent", phone="+2348030000109", full_name="Summary Load Agent")
    assign(db, agent, geo[PU], actor_id=ctx["admin"].id)
    db.flush()
    assignment_id = db.scalar(select(AgentAssignment.id).where(AgentAssignment.agent_id == agent.id))
    timestamp = "2026-11-15T00:00:00+00:00"
    party_figures = {code: 1 for code in PARTIES}
    figures = {"fields": {**FIELDS, "valid": sum(party_figures.values())},
               "parties": party_figures, "party_order": list(PARTIES)}
    result_rows = []
    version_rows = []
    current_ids = []
    for election_id in election_ids:
        for pu_id in pu_ids:
            result_id, version_id = uuid.uuid4(), uuid.uuid4()
            result_rows.append({"id": result_id, "election_id": election_id, "polling_unit_id": pu_id})
            version_rows.append({
                "id": version_id, "result_id": result_id, "election_id": election_id,
                "version_number": 1, "idempotency_key": uuid.uuid4(),
                "request_sha256": "a" * 64, "submitted_by_id": agent.id,
                "assignment_id": assignment_id, "on_ended_assignment": False,
                "figures": figures, "captured_at": timestamp,
                "client_submitted_at": timestamp, "status": ResultStatus.AWAITING_CHECK,
            })
            current_ids.append({"id": result_id, "current_version_id": version_id})
    for offset in range(0, len(result_rows), 1000):
        db.execute(insert(Result), result_rows[offset:offset + 1000])
        db.execute(insert(ResultVersion), version_rows[offset:offset + 1000])
    for offset in range(0, len(current_ids), 1000):
        db.execute(update(Result), current_ids[offset:offset + 1000])
    db.commit()
    # A bulk insert leaves the planner without statistics, so it expects a few
    # rows per ward and probes results by index once per PU (thousands of page
    # reads: cheap from a local cache, slow on Neon's remote storage). In use,
    # autovacuum keeps statistics current; do the same here.
    for table in ("polling_units", "results", "result_versions"):
        db.execute(text(f"ANALYZE {table}"))
    db.commit()

    client = ctx["client"]
    endpoints = (
        ("state", "/api/v1/results/summary", {}),
        ("lga", "/api/v1/results/summary", {"lga": str(lga.id)}),
        ("ward", "/api/v1/results/summary", {"ward": str(wards[0].id)}),
    )
    engine = db.get_bind()
    measurements = []
    for label, path, params in endpoints:
        count = 0

        def counted_statement(*_args, **_kwargs):
            nonlocal count
            count += 1

        event.listen(engine, "before_cursor_execute", counted_statement)
        started = time.perf_counter()
        try:
            response = client.get(path, params=params)
        finally:
            elapsed = time.perf_counter() - started
            event.remove(engine, "before_cursor_execute", counted_statement)
        assert response.status_code == 200, response.text
        assert count <= 10, f"{label} summary executed {count} SQL statements"
        assert elapsed < 5, f"{label} summary took {elapsed:.2f}s"
        assert response.json()["coverage"]["polling_units"] >= 800
        measurements.append(f"{label}={elapsed:.3f}s/{count} queries")
    with capsys.disabled():
        print("SUMMARY_PERFORMANCE " + ", ".join(measurements))


# --- PU code forms ----------------------------------------------------------------------


def test_photo_result_and_correction_accept_both_code_forms_for_the_same_pu(db, geo, make_user, client_as):
    ctx = setup_summary(db, geo, make_user, client_as)
    agent = add_agent(ctx, db, PU, "0111")
    three = "0" + PU  # "031-12-02-006"
    first = submit(agent, pu_code=three, photo_id=with_photo(agent, three))
    assert first.status_code == 201, first.text
    result_id = first.json()["result_id"]
    mine = agent.get(f"/api/v1/me/results/{result_id}").json()
    assert mine["pu_code"] == PU  # always shown in the canonical form
    correction = agent.post(f"/api/v1/me/results/{result_id}/corrections", json={
        "idempotency_key": str(uuid.uuid4()), "fields": FIELDS,
        "parties": {**PARTIES, "PDP": 191, "OTHERS": 24},
        "photo_id": with_photo(agent, PU), "submitted_at": "2026-11-15T00:00:00Z",
        "election_id": current_election_id(), "reason": "Recount of PDP",
    })
    assert correction.status_code == 201, correction.text
    assert len(db.scalars(select(Result).where(Result.polling_unit_id == geo[PU].id)).all()) == 1
    approve_all(db)  # only approved results count (spec 8.21)
    ward = ctx["client"].get("/api/v1/results/summary", params={"ward": str(geo[PU].ward_id)}).json()
    row = next(c for c in ward["children"] if c["code"] == PU)
    assert (row["version_number"], row["totals"]["PDP"]) == (2, 191)
    again = submit(agent, pu_code=PU, photo_id=with_photo(agent, PU))  # same PU whichever form
    assert again.status_code == 409


@pytest.mark.parametrize("bad", ["31-12-2-6", "131-12-02-006", "0031-12-02-006", "31/12/02/006"])
def test_malformed_codes_keep_the_404(db, geo, make_user, client_as, bad):
    ctx = setup_summary(db, geo, make_user, client_as)
    agent = add_agent(ctx, db, PU, "0112")
    photo = agent.post("/api/v1/me/photos", json={
        "election_id": current_election_id(),
        "client_id": str(uuid.uuid4()), "pu_code": bad, "sha256": "a" * 64, "size": 100,
        "content_type": "image/jpeg", "captured_at": "2026-11-15T00:00:00Z",
    })
    assert photo.status_code == 404 and "not on our list" in photo.json()["detail"]
    result = submit(agent, pu_code=bad)
    assert result.status_code == 404 and "not on our list" in result.json()["detail"]


# --- Election order and the election day ---------------------------------------------------


def _load(db, name, kind, day, current=False):
    spec = copy.deepcopy(SAMPLE)
    spec.update(name=name, election_type=kind, election_date=day, make_current=current)
    loaded = load_election(db, spec, actor_id=None)
    db.commit()
    return str(loaded.election_id)


def test_elections_and_the_election_day_list_in_type_order(db, geo, make_user, client_as):
    ctx = setup_summary(db, geo, make_user, client_as)
    day = SAMPLE["election_date"]
    # Names chosen so that alphabetical order would be wrong.
    _load(db, "A State Assembly", "state_assembly", day)
    _load(db, "B House of Reps", "house_of_reps", day)
    _load(db, "C Senate", "senate", day)
    _load(db, "D Presidential", "presidential", day)
    _load(db, "A Earlier day", "governorship", "2027-01-16")
    rows = ctx["client"].get("/api/v1/elections").json()
    assert [r["date"] for r in rows] == ["2027-01-16"] + [day] * 5
    assert [r["type"] for r in rows if r["date"] == day] == [
        "presidential", "senate", "house_of_reps", "governorship", "state_assembly"]
    agent = add_agent(ctx, db, PU, "0113")
    forms = agent.get("/api/v1/me/election-day").json()["elections"]
    assert [f["type"] for f in forms] == [
        "presidential", "senate", "house_of_reps", "governorship", "state_assembly"]
    assert all(r.keys() == {"id", "code", "name"}
               for r in ctx["client"].get("/api/v1/senatorial-districts").json())


def test_election_day_is_the_lagos_calendar_date_not_the_current_flag(db, geo, make_user, client_as, lagos_day):
    ctx = setup_summary(db, geo, make_user, client_as)  # governorship on 2027-02-06 is current
    gov = ctx["client"].get("/api/v1/elections/current").json()["id"]
    tomorrow = _load(db, "TEST next-day assembly", "state_assembly", "2027-02-07")  # not current
    agent = add_agent(ctx, db, PU, "0114")

    day = agent.get("/api/v1/me/election-day").json()
    assert day["date"] == "2027-02-06" and [e["id"] for e in day["elections"]] == [gov]

    lagos_day["today"] = date(2027, 2, 7)  # the current flag still points at 6 Feb
    day = agent.get("/api/v1/me/election-day").json()
    assert day["date"] == "2027-02-07" and [e["id"] for e in day["elections"]] == [tomorrow]
    # Yesterday's election still accepts what a phone was holding.
    late = submit(agent, pu_code=PU, photo_id=with_photo(agent, PU, gov), election_id=gov)
    assert late.status_code == 201, late.text
    assert agent.get("/api/v1/me/election", params={"election": tomorrow}).status_code == 200
    assert submit(agent, pu_code=PU, photo_id=with_photo(agent, PU, tomorrow),
                  election_id=tomorrow).status_code == 201

    lagos_day["today"] = date(2027, 2, 8)  # no election today
    day = agent.get("/api/v1/me/election-day").json()
    assert (day["date"], day["elections"], day["checked_in"]) == ("2027-02-08", [], False)


def test_lagos_today_turns_over_at_midnight_nigeria_time():
    utc = timezone.utc
    assert lagos_today(datetime(2027, 2, 5, 22, 59, tzinfo=utc)) == date(2027, 2, 5)
    assert lagos_today(datetime(2027, 2, 5, 23, 0, tzinfo=utc)) == date(2027, 2, 6)
    assert lagos_today(datetime(2027, 2, 6, 22, 59, tzinfo=utc)) == date(2027, 2, 6)



def test_children_come_in_code_order_at_every_level(db, geo, make_user, client_as):
    ctx = setup_summary(db, geo, make_user, client_as)
    client = ctx["client"]
    state = client.get("/api/v1/results/summary").json()
    codes = [c["code"] for c in state["children"]]
    assert codes == sorted(codes) and len(codes) > 1
    lga = client.get("/api/v1/results/summary", params={"lga": str(geo[PU].ward.lga_id)}).json()
    codes = [c["code"] for c in lga["children"]]
    assert codes == sorted(codes) and len(codes) > 1
    ward = client.get("/api/v1/results/summary", params={"ward": str(geo[PU].ward_id)}).json()
    codes = [c["code"] for c in ward["children"]]
    assert codes == sorted(codes) and len(codes) > 1
