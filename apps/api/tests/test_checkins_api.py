"""Agent check-in, status updates, the staff counts and lists, scope and the
audit log (needs a test database)."""

import copy
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError

from app.models.agents import AgentAssignment, AuditLog
from app.models.checkins import CheckIn, StatusUpdate
from app.models.geography import LGA, Ward
from app.services.agents import assign
from app.services import elections as election_service
from app.services.elections import LAGOS, load_election

DATA = Path(__file__).parent / "sample-data"
SAMPLE = json.loads((DATA / "test-election.json").read_text(encoding="utf-8"))
PU = "31-12-02-006"  # ward 12/02, LGA 12 (Mikang)
SAME_WARD_PU = "31-12-02-007"
OTHER_WARD_PU = "31-12-01-001"  # LGA 12, ward 01
OTHER_LGA_PU = "31-05-01-001"  # LGA 05 (Jos North)

# The PU's location and positions near and far from it (lon, lat).
PU_LON, PU_LAT = 9.70, 9.80
NEAR = {"latitude": 9.8009, "longitude": 9.70, "gps_accuracy_m": 15.0}  # ~100 m
FAR = {"latitude": 9.85, "longitude": 9.70, "gps_accuracy_m": 40.0}  # ~5.5 km



# Check-in is only on an election date (Lagos): today is the current election's.
pytestmark = pytest.mark.usefixtures("on_current_election_day")

def now() -> datetime:
    return datetime.now(timezone.utc)


def set_election(db, **election_settings):
    raw = copy.deepcopy(SAMPLE)
    raw["settings"] = {**raw.get("settings", {}), **{
        k: v.isoformat() if isinstance(v, datetime) else v for k, v in election_settings.items()
    }}
    load_election(db, raw, actor_id=None)
    db.commit()


def set_location(db, pu_code, lon=PU_LON, lat=PU_LAT):
    db.execute(
        text("UPDATE polling_units SET location = ST_GeogFromText(:p) WHERE full_code = :c"),
        {"p": f"SRID=4326;POINT({lon} {lat})", "c": pu_code},
    )
    db.commit()


@pytest.fixture
def setup(db, geo, make_user, client_as):
    set_election(db, checkin_opens_at=now() - timedelta(hours=1))
    set_location(db, PU)
    admin = make_user("admin", email="admin@example.com")
    agent = make_user("agent", phone="+2348030000041", full_name="Agent One")
    assign(db, agent, geo[PU], actor_id=admin.id)
    db.commit()
    return {"admin": admin, "agent": agent, "phone": client_as(agent), "geo": geo,
            "make_user": make_user, "client_as": client_as}


def add_agent(setup, db, pu_code, phone, name):
    agent = setup["make_user"]("agent", phone=phone, full_name=name)
    if pu_code:
        assign(db, agent, setup["geo"][pu_code], actor_id=setup["admin"].id)
        db.commit()
    return agent, setup["client_as"](agent)


def coordinator(setup, db, email, *, lga_code=None, ward=None):
    kw = {}
    if lga_code:
        kw["scope_lga_id"] = db.scalar(select(LGA.id).where(LGA.code == lga_code))
    if ward:
        lga_code, ward_code = ward
        kw["scope_ward_id"] = db.scalar(
            select(Ward.id).join(LGA, LGA.id == Ward.lga_id)
            .where(LGA.code == lga_code, Ward.code == ward_code)
        )
    user = setup["make_user"]("coordinator", email=email, **kw)
    return setup["client_as"](user)


def arrival(*, key=None, pu_code=PU, pressed_at=None, position=None) -> dict:
    return {
        "idempotency_key": str(key or uuid.uuid4()), "pu_code": pu_code,
        "pressed_at": (pressed_at or now()).isoformat(), **(position or {}),
    }


def tap(kind, *, key=None, pu_code=PU, pressed_at=None) -> dict:
    return {"idempotency_key": str(key or uuid.uuid4()), "pu_code": pu_code, "kind": kind,
            "pressed_at": (pressed_at or now()).isoformat()}


def arrive(phone, b):
    return phone.post("/api/v1/me/check-in", json=b)


def count(db, model, *where) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model).where(*where))


def audits(db, action) -> list[AuditLog]:
    db.expire_all()
    return list(db.scalars(select(AuditLog).where(AuditLog.action == action)))


def lagos_clock(at: datetime) -> str:
    return at.astimezone(LAGOS).strftime("%H:%M")


# --- Arriving ------------------------------------------------------------------------


def test_arrive_once_records_both_times_position_and_audit(db, setup):
    pressed = now() - timedelta(seconds=30)
    r = arrive(setup["phone"], arrival(pressed_at=pressed, position=NEAR))
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["pu_code"] == PU
    assert out["position_recorded"] is True
    assert datetime.fromisoformat(out["pressed_at"]) == pressed
    received = datetime.fromisoformat(out["received_at"])
    assert received > pressed  # the server's own clock, kept separately
    assert out["text"] == f"Arrived at {lagos_clock(pressed)}"

    db.expire_all()
    row = db.scalar(select(CheckIn))
    assert (row.latitude, row.longitude, row.gps_accuracy_m) == (9.8009, 9.70, 15.0)
    assert 90 < row.distance_m < 110  # PostGIS, metres
    assert row.on_ended_assignment is False

    [entry] = audits(db, "checkin.arrived")
    assert entry.actor_id == setup["agent"].id
    assert entry.entity_id == str(row.id)
    assert entry.details["pu_code"] == PU
    assert entry.details["position"] is True
    assert entry.details["position_note"] == "near"


def test_retry_with_the_same_key_returns_the_same_check_in(db, setup):
    b = arrival(position=NEAR)
    first = arrive(setup["phone"], b)
    again = arrive(setup["phone"], b)
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["id"] == first.json()["id"]
    assert count(db, CheckIn) == 1
    assert len(audits(db, "checkin.arrived")) == 1


def test_pressing_again_with_a_new_key_returns_the_existing_check_in(db, setup):
    first = arrive(setup["phone"], arrival(position=NEAR))
    again = arrive(setup["phone"], arrival(position=FAR, pressed_at=now() + timedelta(seconds=5)))
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["pressed_at"] == first.json()["pressed_at"]  # the first is kept
    assert count(db, CheckIn) == 1
    assert len(audits(db, "checkin.arrived")) == 1


def test_a_reused_key_with_different_content_is_refused(db, setup):
    key = uuid.uuid4()
    assert arrive(setup["phone"], arrival(key=key)).status_code == 201
    r = arrive(setup["phone"], arrival(key=key, position=FAR))
    assert r.status_code == 409
    assert "key was already used" in r.json()["detail"]


def test_refused_before_check_in_opens(db, setup):
    opens = now() + timedelta(hours=2)
    set_election(db, checkin_opens_at=opens)
    r = arrive(setup["phone"], arrival())
    assert r.status_code == 409
    assert "Check-in opens at" in r.json()["detail"]
    assert "Nigeria time" in r.json()["detail"]
    assert count(db, CheckIn) == 0
    state = setup["phone"].get("/api/v1/me/check-in").json()
    assert (state["state"], state["check_in_open"]) == ("not_arrived", False)
    assert "Check-in opens at" in state["message"]


def test_default_opening_is_election_morning_lagos_time(db, setup):
    set_election(db)  # no setting: 05:00 on 6 Feb 2027, Nigeria time
    r = arrive(setup["phone"], arrival())
    assert r.status_code == 409
    assert "05:00 on Saturday 6 February 2027" in r.json()["detail"]
    state = setup["phone"].get("/api/v1/me/check-in").json()
    assert state["check_in_opens_at"].startswith("2027-02-06T04:00:00")  # UTC


def test_refused_for_a_polling_unit_not_assigned_to_the_agent(db, setup):
    r = arrive(setup["phone"], arrival(pu_code=SAME_WARD_PU))
    assert r.status_code == 403
    assert "not assigned to you" in r.json()["detail"]
    assert arrive(setup["phone"], arrival(pu_code="31-99-99-999")).status_code == 404
    assert count(db, CheckIn) == 0


def test_a_staff_member_cannot_check_in(db, setup):
    admin = setup["client_as"](setup["admin"])
    assert arrive(admin, arrival()).status_code == 403


def _move(setup, db, *, ended_ago: timedelta, held_for=timedelta(hours=6)):
    """Move Agent One from PU to OTHER_WARD_PU; the old assignment ended
    ``ended_ago`` and covered the ``held_for`` before that."""
    agent = setup["agent"]
    assign(db, agent, setup["geo"][OTHER_WARD_PU], actor_id=setup["admin"].id)
    db.commit()
    ended_at = now() - ended_ago
    db.execute(
        update(AgentAssignment)
        .where(AgentAssignment.agent_id == agent.id,
               AgentAssignment.polling_unit_id == setup["geo"][PU].id)
        .values(assigned_at=ended_at - held_for, ended_at=ended_at)
    )
    db.commit()
    return ended_at


def test_ended_assignment_rule_edges(db, setup):
    ended_at = _move(setup, db, ended_ago=timedelta(hours=1))
    phone = setup["phone"]
    # Pressed after the move: no longer theirs.
    assert arrive(phone, arrival(pressed_at=ended_at + timedelta(minutes=1))).status_code == 403
    # Pressed while they still held it: accepted, marked and audited.
    r = arrive(phone, arrival(pressed_at=ended_at - timedelta(minutes=5)))
    assert r.status_code == 201, r.text
    db.expire_all()
    assert db.scalar(select(CheckIn)).on_ended_assignment is True
    [note] = audits(db, "checkin.accepted_on_ended_assignment")
    assert note.details["pu_code"] == PU
    # One check-in per agent per day: pressing at their new PU gives the first.
    again = arrive(phone, arrival(pu_code=OTHER_WARD_PU))
    assert again.status_code == 200 and again.json()["id"] == r.json()["id"]


def test_ended_more_than_24_hours_ago_is_refused(db, setup):
    ended_at = _move(setup, db, ended_ago=timedelta(hours=25))
    r = arrive(setup["phone"], arrival(pressed_at=ended_at - timedelta(minutes=5)))
    assert r.status_code == 403


def test_a_time_more_than_2_minutes_ahead_is_refused(db, setup):
    r = arrive(setup["phone"], arrival(pressed_at=now() + timedelta(minutes=3)))
    assert r.status_code == 422
    assert "ahead of the server" in r.json()["detail"]
    assert count(db, CheckIn) == 0
    ok = arrive(setup["phone"], arrival(pressed_at=now() + timedelta(seconds=60)))
    assert ok.status_code == 201


# --- Position ------------------------------------------------------------------------------


def _staff_check_ins(setup, **params):
    admin = setup["client_as"](setup["admin"])
    r = admin.get("/api/v1/check-ins", params=params)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_no_gps_is_accepted_and_noted(db, setup):
    r = arrive(setup["phone"], arrival())
    assert r.status_code == 201
    assert r.json()["position_recorded"] is False
    [c] = _staff_check_ins(setup)
    assert (c["latitude"], c["distance_m"]) == (None, None)
    assert c["position_note"]["code"] == "no_position"
    assert "did not share its location" in c["position_note"]["message"]


def test_half_a_position_is_refused(db, setup):
    r = arrive(setup["phone"], arrival(position={"latitude": 9.8}))
    assert r.status_code == 422


def test_a_far_position_is_noted_but_accepted(db, setup):
    r = arrive(setup["phone"], arrival(position=FAR))
    assert r.status_code == 201
    [c] = _staff_check_ins(setup)
    assert 5000 < c["distance_m"] < 6000
    assert c["position_note"]["code"] == "far"
    assert "about 5.5 km from the polling unit" in c["position_note"]["message"]
    assert "GPS accurate to about 40 m" in c["position_note"]["message"]
    assert "Information only" in c["position_note"]["message"]
    assert [x["id"] for x in _staff_check_ins(setup, far_only="true")] == [c["id"]]


def test_a_near_position_is_not_in_the_far_list(db, setup):
    arrive(setup["phone"], arrival(position=NEAR))
    [c] = _staff_check_ins(setup)
    assert c["position_note"]["code"] == "near"
    assert _staff_check_ins(setup, far_only="true") == []


def test_far_threshold_is_an_election_setting(db, setup):
    set_election(db, checkin_opens_at=now() - timedelta(hours=1), checkin_far_m=10_000)
    arrive(setup["phone"], arrival(position=FAR))
    [c] = _staff_check_ins(setup)
    assert c["position_note"]["code"] == "near"


def test_no_polling_unit_location_held(db, setup):
    agent, phone = add_agent(setup, db, SAME_WARD_PU, "+2348030000042", "Agent Two")
    r = arrive(phone, arrival(pu_code=SAME_WARD_PU, position=NEAR))
    assert r.status_code == 201
    [c] = _staff_check_ins(setup)
    assert c["latitude"] == NEAR["latitude"]
    assert c["distance_m"] is None
    assert c["position_note"]["code"] == "no_pu_location"


# --- Status updates -------------------------------------------------------------------------


def test_status_updates_refused_before_check_in(db, setup):
    r = setup["phone"].post("/api/v1/me/status-updates", json=tap("voting_started"))
    assert r.status_code == 409
    assert "I have arrived" in r.json()["detail"]
    assert count(db, StatusUpdate) == 0


def test_status_updates_in_order_once_each(db, setup):
    phone = setup["phone"]
    state = phone.get("/api/v1/me/check-in").json()
    assert state["state"] == "not_arrived"
    assert "Press \"I have arrived\"" in state["message"]

    arrived_at = now() - timedelta(minutes=20)
    arrive(phone, arrival(pressed_at=arrived_at))
    state = phone.get("/api/v1/me/check-in").json()
    assert state["state"] == "arrived"
    assert state["message"] == f"You arrived at {lagos_clock(arrived_at)}."

    acc_at = now() - timedelta(minutes=10)
    key = uuid.uuid4()
    r = phone.post("/api/v1/me/status-updates", json=tap("accreditation_started", key=key,
                                                          pressed_at=acc_at))
    assert r.status_code == 201, r.text
    assert r.json()["label"] == "Accreditation started"
    assert phone.get("/api/v1/me/check-in").json()["state"] == "accreditation_started"
    # Retry (same key) and a second press (new key) return the first.
    same = phone.post("/api/v1/me/status-updates", json=tap("accreditation_started", key=key,
                                                             pressed_at=acc_at))
    again = phone.post("/api/v1/me/status-updates", json=tap("accreditation_started"))
    assert (same.status_code, again.status_code) == (200, 200)
    assert same.json()["id"] == again.json()["id"] == r.json()["id"]

    vote_at = now() - timedelta(minutes=5)
    v = phone.post("/api/v1/me/status-updates", json=tap("voting_started", pressed_at=vote_at))
    assert v.status_code == 201
    state = phone.get("/api/v1/me/check-in").json()
    assert state["state"] == "voting_started"
    assert state["message"] == (
        f"You arrived at {lagos_clock(arrived_at)}. "
        f"Accreditation started at {lagos_clock(acc_at)}. "
        f"Voting started at {lagos_clock(vote_at)}."
    )
    assert [u["kind"] for u in state["updates"]] == ["accreditation_started", "voting_started"]
    assert count(db, StatusUpdate) == 2
    entries = audits(db, "checkin.status_update")
    assert sorted(e.details["kind"] for e in entries) == ["accreditation_started", "voting_started"]
    assert all(e.actor_id == setup["agent"].id for e in entries)


def test_voting_can_be_recorded_before_accreditation(db, setup):
    phone = setup["phone"]
    arrive(phone, arrival())
    assert phone.post("/api/v1/me/status-updates", json=tap("voting_started")).status_code == 201
    assert phone.post("/api/v1/me/status-updates",
                      json=tap("accreditation_started")).status_code == 201
    assert phone.get("/api/v1/me/check-in").json()["state"] == "voting_started"


def test_status_update_rules(db, setup):
    phone = setup["phone"]
    arrive(phone, arrival())
    assert phone.post("/api/v1/me/status-updates", json=tap("counting_started")).status_code == 422
    assert phone.post("/api/v1/me/status-updates",
                      json=tap("voting_started", pu_code=SAME_WARD_PU)).status_code == 403
    r = phone.post("/api/v1/me/status-updates",
                   json=tap("voting_started", pressed_at=now() + timedelta(minutes=3)))
    assert r.status_code == 422


def test_agent_without_a_polling_unit(db, setup):
    _, phone = add_agent(setup, db, None, "+2348030000049", "Unassigned")
    state = phone.get("/api/v1/me/check-in").json()
    assert (state["state"], state["pu_code"]) == ("not_assigned", None)


# --- Check-ins and status updates are never changed -------------------------------------------


def test_check_ins_are_append_only(db, setup):
    arrive(setup["phone"], arrival())
    with pytest.raises(DBAPIError):
        db.execute(update(CheckIn).values(latitude=1.0, longitude=1.0))
        db.commit()
    db.rollback()
    with pytest.raises(DBAPIError):
        db.execute(text("DELETE FROM agent_check_ins"))
        db.commit()
    db.rollback()


def test_one_check_in_per_assignment_per_election(db, setup):
    arrive(setup["phone"], arrival())
    rehearsal = copy.deepcopy(SAMPLE)
    rehearsal["name"] = "TEST Presidential 2027"
    rehearsal["election_date"] = "2027-01-16"
    rehearsal["settings"] = {**rehearsal["settings"],
                             "checkin_opens_at": (now() - timedelta(hours=1)).isoformat()}
    load_election(db, rehearsal, actor_id=None)  # becomes current
    db.commit()
    assert setup["phone"].get("/api/v1/me/check-in").json()["state"] == "not_arrived"
    assert arrive(setup["phone"], arrival()).status_code == 201
    assert count(db, CheckIn) == 2


def test_elections_on_same_date_share_checkin_but_a_different_date_does_not(db, setup):
    first = arrive(setup["phone"], arrival())
    first_id = first.json()["id"]
    same_day = copy.deepcopy(SAMPLE)
    same_day["name"] = "TEST Senate same day"
    same_day["settings"]["checkin_opens_at"] = (now() - timedelta(hours=1)).isoformat()
    load_election(db, same_day, actor_id=None)
    db.commit()
    second = arrive(setup["phone"], arrival())
    assert second.status_code == 200
    assert second.json()["id"] == first_id
    assert count(db, CheckIn) == 1

    next_day = copy.deepcopy(same_day)
    next_day["name"] = "TEST House next day"
    next_day["election_date"] = "2027-01-17"
    load_election(db, next_day, actor_id=None)
    db.commit()
    third = arrive(setup["phone"], arrival())
    assert third.status_code == 201
    assert third.json()["id"] != first_id
    assert count(db, CheckIn) == 2


# --- The situation room ---------------------------------------------------------------------


@pytest.fixture
def three_agents(db, setup):
    """Agent One at PU (12/02), Two at SAME_WARD_PU (12/02), Three in LGA 05."""
    two = add_agent(setup, db, SAME_WARD_PU, "+2348030000042", "Agent Two")
    three = add_agent(setup, db, OTHER_LGA_PU, "+2348030000043", "Agent Three")
    return {"two": two, "three": three}


def summary(client):
    r = client.get("/api/v1/check-ins/summary")
    assert r.status_code == 200, r.text
    return r.json()


def counts(area):
    return (area["polling_units"], area["with_agent"], area["arrived"], area["not_arrived"],
            area["no_agent"])


def by_code(areas, lga_code, code=None):
    return next(a for a in areas if a["lga_code"] == lga_code and a["code"] == (code or lga_code))


def test_counts_per_lga_and_ward(db, setup, three_agents):
    admin = setup["client_as"](setup["admin"])
    s = summary(admin)
    assert counts(s["totals"]) == (6, 3, 0, 3, 3)

    arrive(setup["phone"], arrival())
    s = summary(admin)
    assert counts(s["totals"]) == (6, 3, 1, 2, 3)
    assert counts(by_code(s["lgas"], "12")) == (4, 2, 1, 1, 2)
    assert counts(by_code(s["lgas"], "05")) == (2, 1, 0, 1, 1)
    assert counts(by_code(s["wards"], "12", "02")) == (2, 2, 1, 1, 0)
    assert counts(by_code(s["wards"], "12", "01")) == (2, 0, 0, 0, 2)
    assert counts(by_code(s["wards"], "05", "01")) == (2, 1, 0, 1, 1)
    assert by_code(s["wards"], "12", "02")["name"] == "Garkawa Central"


def test_not_arrived_list_changes_after_an_agent_arrives(db, setup, three_agents):
    _, unassigned = add_agent(setup, db, None, "+2348030000049", "Unassigned")
    admin = setup["client_as"](setup["admin"])
    r = admin.get("/api/v1/check-ins/not-arrived").json()
    assert r["count"] == 3
    assert [a["polling_unit"]["code"] for a in r["agents"]] == [OTHER_LGA_PU, PU, SAME_WARD_PU]
    first = next(a for a in r["agents"] if a["polling_unit"]["code"] == PU)
    assert first["agent"] == {"id": str(setup["agent"].id), "full_name": "Agent One",
                              "phone": "+2348030000041"}
    assert (first["polling_unit"]["ward_name"], first["polling_unit"]["lga_name"]) == (
        "Garkawa Central", "Mikang")

    arrive(setup["phone"], arrival())
    r = admin.get("/api/v1/check-ins/not-arrived").json()
    assert [a["agent"]["full_name"] for a in r["agents"]] == ["Agent Three", "Agent Two"]


def test_late_time_is_a_setting(db, setup, three_agents):
    admin = setup["client_as"](setup["admin"])
    r = admin.get("/api/v1/check-ins/not-arrived").json()
    assert r["past_late_time"] is False  # default: 09:00 on election day
    assert r["late_at_text"] == "09:00 on Saturday 6 February 2027"
    set_election(db, checkin_opens_at=now() - timedelta(hours=2),
                 checkin_late_at=now() - timedelta(minutes=1))
    r = admin.get("/api/v1/check-ins/not-arrived").json()
    assert r["past_late_time"] is True
    assert "had not checked in by" in r["message"]


def test_scope_admin_and_in_scope_coordinator(db, setup, three_agents):
    arrive(setup["phone"], arrival(position=FAR))
    arrive(three_agents["three"][1], arrival(pu_code=OTHER_LGA_PU))

    admin = setup["client_as"](setup["admin"])
    assert admin.get("/api/v1/check-ins").json()["total"] == 2
    assert {a["code"] for a in summary(admin)["lgas"]} == {"05", "12"}

    mikang = coordinator(setup, db, "mikang@example.com", lga_code="12")
    s = summary(mikang)
    assert [a["code"] for a in s["lgas"]] == ["12"]
    assert {(w["lga_code"], w["code"]) for w in s["wards"]} == {("12", "01"), ("12", "02")}
    assert counts(s["totals"]) == (4, 2, 1, 1, 2)
    [c] = mikang.get("/api/v1/check-ins").json()["items"]
    assert c["polling_unit"]["code"] == PU
    assert c["position_note"]["code"] == "far"
    assert [a["agent"]["full_name"] for a in
            mikang.get("/api/v1/check-ins/not-arrived").json()["agents"]] == ["Agent Two"]

    ward = coordinator(setup, db, "ward@example.com", ward=("12", "02"))
    assert counts(summary(ward)["totals"]) == (2, 2, 1, 1, 0)
    assert ward.get("/api/v1/check-ins").json()["total"] == 1


def test_scope_out_of_scope_coordinator_and_agent(db, setup, three_agents):
    arrive(setup["phone"], arrival())
    jos = coordinator(setup, db, "jos@example.com", lga_code="05")
    s = summary(jos)
    assert [a["code"] for a in s["lgas"]] == ["05"]
    assert counts(s["totals"]) == (2, 1, 0, 1, 1)
    assert jos.get("/api/v1/check-ins").json()["items"] == []  # Agent One's check-in is not theirs
    assert [a["agent"]["full_name"] for a in
            jos.get("/api/v1/check-ins/not-arrived").json()["agents"]] == ["Agent Three"]

    other_ward = coordinator(setup, db, "w01@example.com", ward=("12", "01"))
    assert counts(summary(other_ward)["totals"]) == (2, 0, 0, 0, 2)
    assert other_ward.get("/api/v1/check-ins").json()["items"] == []

    for path in ("/api/v1/check-ins", "/api/v1/check-ins/summary", "/api/v1/check-ins/not-arrived"):
        assert setup["phone"].get(path).status_code == 403


def test_agent_endpoints_need_sign_in(db, setup, client):
    assert client.post("/api/v1/me/check-in", json=arrival()).status_code == 401
    assert client.get("/api/v1/me/check-in").status_code == 401
    assert client.get("/api/v1/check-ins/summary").status_code == 401



# --- PU code forms, arrivals per election date, and the Lagos calendar day ----------------


def test_check_in_accepts_both_code_forms_and_a_malformed_code_keeps_the_404(db, setup):
    first = arrive(setup["phone"], arrival(pu_code="0" + PU))  # "031-12-02-006"
    assert first.status_code == 201, first.text
    assert first.json()["pu_code"] == PU  # shown in the canonical form
    again = arrive(setup["phone"], arrival(pu_code=PU))
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]
    for bad in ("31-12-2-6", "131-12-02-006", "0031-12-02-006"):
        r = arrive(setup["phone"], arrival(pu_code=bad))
        assert r.status_code == 404 and "not on our list" in r.json()["detail"], bad
    assert count(db, CheckIn) == 1


def _other(db, name, day, kind="senate"):
    spec = copy.deepcopy(SAMPLE)
    spec.update(name=name, election_type=kind, election_date=day, make_current=False)
    spec["settings"] = {**spec["settings"], "checkin_opens_at": (now() - timedelta(hours=1)).isoformat()}
    loaded = load_election(db, spec, actor_id=None)
    db.commit()
    return str(loaded.election_id)


def test_arrivals_summary_counts_the_chosen_elections_date(db, setup, three_agents):
    """Day 1: two elections on SAMPLE's date; day 2: the next date."""
    assert arrive(setup["phone"], arrival()).status_code == 201  # Agent One, current election's date
    same_day = _other(db, "TEST Senate same day", SAMPLE["election_date"])
    next_day = _other(db, "TEST Assembly next day", "2027-02-07", "state_assembly")
    admin = setup["client_as"](setup["admin"])

    def totals(**params):
        r = admin.get("/api/v1/check-ins/summary", params=params)
        assert r.status_code == 200, r.text
        t = r.json()["totals"]
        return t["with_agent"], t["arrived"], t["not_arrived"]

    assert totals() == (3, 1, 2)                       # current election
    assert totals(election=same_day) == (3, 1, 2)      # same date: the same check-in counts
    assert totals(election=next_day) == (3, 0, 3)      # day 2: day 1's check-in does not count
    assert admin.get("/api/v1/check-ins/summary",
                     params={"election": str(uuid.uuid4())}).status_code == 404

    # Scope rules are the same with ?election=: an LGA 05 coordinator sees only LGA 05.
    lga05 = coordinator(setup, db, "c05@example.com", lga_code="05")
    r = lga05.get("/api/v1/check-ins/summary", params={"election": same_day})
    assert r.status_code == 200
    assert [l["code"] for l in r.json()["lgas"]] == ["05"]
    assert setup["phone"].get("/api/v1/check-ins/summary",
                              params={"election": same_day}).status_code == 403


def test_check_in_belongs_to_the_lagos_calendar_day_not_the_current_flag(db, setup, monkeypatch):
    next_day = _other(db, "TEST Assembly next day", "2027-02-07", "state_assembly")
    today = {"value": date.fromisoformat(SAMPLE["election_date"])}
    monkeypatch.setattr(election_service, "lagos_today", lambda now=None: today["value"])

    assert arrive(setup["phone"], arrival()).status_code == 201
    assert setup["phone"].get("/api/v1/me/election-day").json()["checked_in"] is True

    today["value"] = date(2027, 2, 7)  # the current flag still points at day 1
    day = setup["phone"].get("/api/v1/me/election-day").json()
    assert day["checked_in"] is False  # day 1's check-in does not count on day 2
    assert [e["id"] for e in day["elections"]] == [next_day]
    second = arrive(setup["phone"], arrival())
    assert second.status_code == 201
    dates = sorted(str(d) for d in db.scalars(select(CheckIn.election_date)))
    assert dates == [SAMPLE["election_date"], "2027-02-07"]
    assert setup["phone"].get("/api/v1/me/election-day").json()["checked_in"] is True
