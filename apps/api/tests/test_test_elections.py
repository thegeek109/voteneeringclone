"""Test elections: a rehearsal with synthetic data that never mixes with the
real elections (migration d1f3a5c7e9b2, app/services/test_elections.py).

Separate dates both ways, the flag fixed at creation, never current, the
"limit to states" option for test elections only (refused by the database
for real ones), the coverage queries unchanged for real elections, staff
defaults that never fall back to a test election, agents only on its own
list, no SMS to test agents, the IReV tick, and TEST on exports."""

import csv
import io
import json

from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pytest
from openpyxl import Workbook
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError

from app.core.config import settings
from app.models.agents import AuditLog
from app.models.election import Election, ElectionConstituency, ElectionConstituencyType, ElectionDay, ElectionType
from app.models.geography import LGA, PollingUnit, State, Ward
from app.services import election_days as days
from app.services import national_import as ni
from app.services import sms as sms_service
from app.services import test_elections
from app.services.agents import assign, room_day
from app.services.election_areas import covered_clause
from app.services.results_national import polling_units_in

LAGOS = timezone(timedelta(hours=1))
SAMPLE = json.loads((Path(__file__).parent / "sample-data" / "test-election.json").read_text(encoding="utf-8"))
PARTIES = [(p["code"], p["name"]) for p in SAMPLE["parties"]]
PLATEAU_PU, PLATEAU_PU2, KANO_PU = "31-12-02-006", "31-05-01-001", "20-24-01-001"
ROWS = [
    ["KANO", "KANO CENTRAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "CHEDI", "CHEDI PRI. SCH.",
     KANO_PU, "NORTH WEST"],
    ["PLATEAU", "PLATEAU SOUTH", "MIKANG/QUA'AN PAN/SHENDAM", "MIKANG", "MIKANG", "GARKAWA CENTRAL",
     "GARKAWA CENTRAL PRI. SCH.", PLATEAU_PU, "NORTH CENTRAL"],
    ["PLATEAU", "PLATEAU NORTH", "JOS NORTH/BASSA", "JOS NORTH NORTH CENTRAL", "JOS NORTH", "JENTA ADAMU",
     "JENTA ADAMU PRI. SCH.", PLATEAU_PU2, "NORTH CENTRAL"],
]


@pytest.fixture
def nation(db, tmp_path, make_user):
    """Kano and Plateau, the two 2027 days (real), and an admin."""
    wb = Workbook()
    ws = wb.active
    ws.title = ni.SHEET
    ws.append(["STATE", "SENATORIAL DISTRICT", "FEDERAL CONSTITUENCY", "STATE CONSTITUENCY", "LGA", "Ward", "PU",
               "Delim", "ZONE", "CHECK"])
    for r in ROWS:
        ws.append(r)
    wb.save(tmp_path / "geo.xlsx")
    rows, _ = ni.read_workbook(tmp_path / "geo.xlsx")
    ni.import_national(db, ni.plan_rows(rows), dry_run=False, progress=lambda m: None)
    days.seed_2027(db, PARTIES, dry_run=False)
    real = db.scalar(select(ElectionDay).where(ElectionDay.day_date == date(2027, 1, 16)))
    pus = {pu.full_code: pu for pu in db.scalars(select(PollingUnit))}
    plateau = db.scalar(select(State).where(State.name == "PLATEAU"))
    admin = make_user("admin", email="admin@example.com")
    return {"pus": pus, "real": real, "plateau": plateau, "admin": admin}


def at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm), LAGOS)


def make_test_day(db, nation, when=date(2027, 1, 9), **kw):
    day = days.create_day(db, name="Rehearsal", day_date=when, is_test=True, actor_id=None, **kw)
    days.set_day_parties(db, day, PARTIES, actor_id=None)
    db.commit()
    return day


def make_test_presidential(db, nation, day=None):
    day = day or make_test_day(db, nation)
    e = days.add_election(db, day, ElectionType.PRESIDENTIAL, states=[nation["plateau"]], actor_id=None)
    db.commit()
    return e


def real_presidential(nation) -> Election:
    return next(e for e in nation["real"].elections if e.election_type == ElectionType.PRESIDENTIAL)


def audits(db, action) -> list[AuditLog]:
    db.expire_all()
    return list(db.scalars(select(AuditLog).where(AuditLog.action == action)))


def db_refuses(db, statement: str, **params) -> str:
    """Run raw SQL that the database must refuse; returns the message."""
    from sqlalchemy import text

    with pytest.raises(DBAPIError) as caught:
        db.execute(text(statement), params)
        db.flush()
    db.rollback()
    return str(caught.value.orig)


# --- Names and the flag ----------------------------------------------------------------------


def test_a_test_day_and_its_elections_are_marked_and_named_test(db, nation):
    day = make_test_day(db, nation)
    e = make_test_presidential(db, nation, day)
    assert day.is_test and day.name == "TEST Rehearsal"
    assert e.is_test and e.name == "TEST Presidential 2027"
    assert not real_presidential(nation).is_test
    [created] = [a for a in audits(db, "election_day.created") if a.details["is_test"]]
    assert created.details["name"] == "TEST Rehearsal"
    added = [a for a in audits(db, "election.added") if a.details["is_test"]]
    assert added[0].details["limited_to_states"] == ["PLATEAU"]
    # Renaming keeps TEST in front.
    days.update_day(db, day, name="Mock day", actor_id=None)
    assert day.name == "TEST Mock day"


def test_the_flag_is_set_at_creation_and_never_changed(db, nation):
    day = make_test_day(db, nation)
    e = make_test_presidential(db, nation, day)
    real = real_presidential(nation)
    assert "cannot be changed" in db_refuses(db, "UPDATE election_days SET is_test = false WHERE id = :id", id=day.id)
    assert "cannot be changed" in db_refuses(db, "UPDATE elections SET is_test = false WHERE id = :id", id=e.id)
    assert "cannot be changed" in db_refuses(db, "UPDATE elections SET is_test = true WHERE id = :id", id=real.id)
    # A test election belongs to a test day, a real one to a real day.
    assert "test day" in db_refuses(db, "UPDATE elections SET election_day_id = :d WHERE id = :id",
                                    d=nation["real"].id, id=e.id)
    assert "test day" in db_refuses(db, "UPDATE elections SET election_day_id = :d WHERE id = :id",
                                    d=day.id, id=real.id)


# --- Separate dates, both ways ----------------------------------------------------------------------


def test_a_test_day_cannot_share_a_date_or_overlap_a_real_day(db, nation):
    # Same date as the real 16 Jan day.
    with pytest.raises(days.ElectionDayError) as same:
        days.create_day(db, name="Rehearsal", day_date=date(2027, 1, 16), is_test=True, actor_id=None)
    assert same.value.status_code == 409 and "Presidential & National Assembly" in same.value.message
    db.rollback()
    # 17 Jan, but its window opens before the real day's closes (17 Jan 12:00).
    with pytest.raises(days.ElectionDayError):
        days.create_day(db, name="Rehearsal", day_date=date(2027, 1, 17), starts_at=at(date(2027, 1, 17), 7),
                        late_at=at(date(2027, 1, 17), 9), ends_at=at(date(2027, 1, 17), 20), is_test=True,
                        actor_id=None)
    db.rollback()
    # Starting after the real day's close is fine.
    ok = days.create_day(db, name="Rehearsal", day_date=date(2027, 1, 17), starts_at=at(date(2027, 1, 17), 13),
                         late_at=at(date(2027, 1, 17), 14), ends_at=at(date(2027, 1, 17), 20), is_test=True,
                         actor_id=None)
    db.commit()
    assert ok.is_test
    # Moving the test day onto the real day is refused too.
    with pytest.raises(days.ElectionDayError):
        days.update_day(db, ok, day_date=date(2027, 1, 16), actor_id=None)
    db.rollback()
    # And the database refuses it whatever the code does.
    assert "test day" in db_refuses(
        db, "INSERT INTO election_days (name, day_date, starts_at, late_at, ends_at, is_test) "
            "VALUES ('TEST x', '2027-01-16', :s, :l, :e, true)",
        s=at(date(2027, 1, 16), 13), l=at(date(2027, 1, 16), 14), e=at(date(2027, 1, 16), 15))


def test_a_real_day_cannot_share_a_date_or_overlap_a_test_day(db, nation):
    test = make_test_day(db, nation, when=date(2027, 1, 9))
    with pytest.raises(days.ElectionDayError) as same:
        days.create_day(db, name="Real rerun", day_date=date(2027, 1, 9), actor_id=None)
    assert same.value.status_code == 409 and "TEST Rehearsal" in same.value.message
    db.rollback()
    # 8 Jan, but its window runs past the test day's opening (9 Jan 07:00).
    with pytest.raises(days.ElectionDayError):
        days.create_day(db, name="Real rerun", day_date=date(2027, 1, 8), actor_id=None)
    db.rollback()
    # Moving the real 16 Jan day onto the test day's date is refused.
    with pytest.raises(days.ElectionDayError):
        days.update_day(db, nation["real"], day_date=date(2027, 1, 9), actor_id=None)
    db.rollback()
    assert "test day" in db_refuses(
        db, "INSERT INTO election_days (name, day_date, starts_at, late_at, ends_at, is_test) "
            "VALUES ('Real x', '2027-01-09', :s, :l, :e, false)",
        s=at(date(2027, 1, 9), 18), l=at(date(2027, 1, 9), 19), e=at(date(2027, 1, 9), 20))
    # Moving the real day's window back over the test day, straight in the database.
    assert "test day" in db_refuses(
        db, "UPDATE election_days SET starts_at = :s WHERE id = :id",
        s=at(date(2027, 1, 9), 8), id=nation["real"].id)
    assert test.is_test


def test_the_api_takes_the_test_tick_and_says_so(db, nation, client_as):
    admin = client_as(nation["admin"])
    r = admin.post("/api/v1/election-days", json={"name": "Rehearsal", "date": "2027-01-09", "is_test": True})
    assert r.status_code == 201
    day = r.json()
    assert day["is_test"] is True and day["name"] == "TEST Rehearsal"
    clash = admin.post("/api/v1/election-days", json={"name": "Rehearsal 2", "date": "2027-01-16", "is_test": True})
    assert clash.status_code == 409 and "cannot share a date" in clash.json()["detail"]
    added = admin.post(f"/api/v1/election-days/{day['id']}/elections",
                       json={"type": "presidential", "states": ["31"]})
    assert added.status_code == 201
    [e] = added.json()["elections"]
    assert e["is_test"] is True and e["limited_to_states"] == ["PLATEAU"] and e["name"] == "TEST Presidential 2027"
    listed = {d["id"]: d for d in admin.get("/api/v1/results/days").json() if d["id"]}
    assert listed[day["id"]]["is_test"] is True and listed[day["id"]]["elections"][0]["is_test"] is True
    assert listed[str(nation["real"].id)]["is_test"] is False
    assert {x["id"]: x["is_test"] for x in admin.get("/api/v1/elections").json()}[e["id"]] is True


# --- Never current, never the default ----------------------------------------------------------------


def test_a_test_day_is_never_current(db, nation, client_as):
    day = make_test_day(db, nation)
    make_test_presidential(db, nation, day)
    with pytest.raises(days.ElectionDayError):
        days.make_current(db, day, actor_id=None)
    db.rollback()
    r = client_as(nation["admin"]).post(f"/api/v1/election-days/{day.id}/current")
    assert r.status_code == 409
    assert "check constraint" in db_refuses(db, "UPDATE election_days SET is_current = true WHERE id = :id", id=day.id)


def test_staff_screens_never_fall_back_to_a_test_election(db, nation):
    from app.api.v1.elections import election_or_today

    days.make_current(db, nation["real"], actor_id=None)
    db.commit()
    now = datetime.now(timezone.utc)
    day = make_test_day(db, nation, when=now.astimezone(LAGOS).date(), starts_at=now - timedelta(hours=1),
                   late_at=now - timedelta(minutes=30), ends_at=now + timedelta(hours=2))
    make_test_presidential(db, nation, day)
    # The test day is in progress, but the room's defaults stay on the real current election.
    assert room_day(db).id == nation["real"].id
    assert election_or_today(db, None).id == real_presidential(nation).id
    # Asked for by id, it opens.
    test_id = next(e.id for e in day.elections)
    assert election_or_today(db, test_id).is_test


# --- Limit to states: test elections only ---------------------------------------------------------------


def test_only_a_test_election_can_be_limited_to_states(db, nation, client_as):
    real_day = days.create_day(db, name="Real rerun", day_date=date(2027, 3, 13), actor_id=None)
    db.commit()
    with pytest.raises(days.ElectionDayError) as refused:
        days.add_election(db, real_day, ElectionType.PRESIDENTIAL, states=[nation["plateau"]], actor_id=None)
    assert "Only a test election" in refused.value.message
    db.rollback()
    r = client_as(nation["admin"]).post(f"/api/v1/election-days/{real_day.id}/elections",
                                        json={"type": "presidential", "states": ["Plateau"]})
    assert r.status_code == 422 and "Only a test election" in r.json()["detail"]
    # The database refuses a real presidential area with a state, however it is written.
    real = real_presidential(nation)
    assert "Only a test election" in db_refuses(
        db, "INSERT INTO election_constituencies (election_id, code, name, constituency_type, state_id) "
            "VALUES (:e, '31', 'PLATEAU', 'PRESIDENTIAL', :s)", e=real.id, s=nation["plateau"].id)
    nationwide = db.scalar(select(ElectionConstituency.id).where(ElectionConstituency.election_id == real.id))
    assert "Only a test election" in db_refuses(
        db, "UPDATE election_constituencies SET state_id = :s WHERE id = :id", s=nation["plateau"].id, id=nationwide)


def _covered_codes(db, election) -> set[str]:
    return set(db.scalars(
        select(PollingUnit.full_code).join(Ward, Ward.id == PollingUnit.ward_id).join(LGA, LGA.id == Ward.lga_id)
        .where(covered_clause(election))))


def _counted_codes(db, election, user) -> list[str]:
    return list(db.scalars(polling_units_in(election, user, {}).with_only_columns(PollingUnit.full_code)))


def test_coverage_queries_real_presidential_unchanged_test_one_plateau_only(db, nation):
    """Regression: the three coverage queries (covers, covered_clause,
    polling_units_in) give a real presidential election every polling unit,
    as before, and a Plateau-only test one only Plateau's, each once."""
    pus, admin = nation["pus"], nation["admin"]
    real = real_presidential(nation)
    test = make_test_presidential(db, nation)
    everywhere = {KANO_PU, PLATEAU_PU, PLATEAU_PU2}

    # Real: the whole country, exactly as before the change.
    assert db.scalar(select(func.count()).select_from(ElectionConstituency).where(
        ElectionConstituency.election_id == real.id)) == 1
    assert all(days.covers(db, real, pus[c].id) for c in everywhere)
    assert _covered_codes(db, real) == everywhere
    assert sorted(_counted_codes(db, real, admin)) == sorted(everywhere)

    # Test, limited to Plateau: one area per state, Plateau's polling units only.
    [area] = db.scalars(select(ElectionConstituency).where(ElectionConstituency.election_id == test.id))
    assert (area.constituency_type, area.state_id) == (ElectionConstituencyType.PRESIDENTIAL, nation["plateau"].id)
    assert days.covers(db, test, pus[PLATEAU_PU].id) and days.covers(db, test, pus[PLATEAU_PU2].id)
    assert not days.covers(db, test, pus[KANO_PU].id)
    assert _covered_codes(db, test) == {PLATEAU_PU, PLATEAU_PU2}
    assert sorted(_counted_codes(db, test, admin)) == [PLATEAU_PU2, PLATEAU_PU]  # each once

    # The real election still covers Kano after the test one was added.
    assert days.covers(db, real, pus[KANO_PU].id)


def test_the_results_screen_counts_only_the_test_elections_area(db, nation, client_as):
    test = make_test_presidential(db, nation)
    admin = client_as(nation["admin"])
    real_view = admin.get(f"/api/v1/elections/{real_presidential(nation).id}/results").json()
    test_view = admin.get(f"/api/v1/elections/{test.id}/results").json()
    assert real_view["area"]["polling_units"] == 3 and real_view["election"]["is_test"] is False
    assert test_view["area"]["polling_units"] == 2 and test_view["election"]["is_test"] is True


# --- Agents ----------------------------------------------------------------------------------------------


def test_only_agents_on_the_test_list_get_its_form(db, nation, make_user, client_as):
    now = datetime.now(timezone.utc)
    day = make_test_day(db, nation, when=now.astimezone(LAGOS).date(), starts_at=now - timedelta(hours=1),
                   late_at=now - timedelta(minutes=30), ends_at=now + timedelta(hours=2))
    test = make_test_presidential(db, nation, day)
    pus = nation["pus"]
    on_list = make_user("agent", phone="+2347000000001", full_name="TEST Agent 001")
    assign(db, on_list, pus[PLATEAU_PU], elections=[test], actor_id=nation["admin"].id)
    real_agent = make_user("agent", phone="+2348030000002", full_name="Real agent")
    assign(db, real_agent, pus[PLATEAU_PU2], elections=[real_presidential(nation)], actor_id=nation["admin"].id)
    db.commit()
    mine = client_as(on_list).get("/api/v1/me/election-day").json()
    assert [(e["label"], e["is_test"]) for e in mine["elections"]] == [(f"TEST Presidential {day.day_date.year}", True)]
    theirs = client_as(real_agent).get("/api/v1/me/election-day").json()
    assert theirs["elections"] == [] and theirs["listed"] is False


# --- SMS: never to a test agent ----------------------------------------------------------------------------


class RealSender:
    """Stands in for a real SMS provider, once one exists."""

    can_deliver = True

    def __init__(self):
        self.sent = []

    def send(self, phone, message, msgid=None):
        self.sent.append((phone, message))
        return sms_service.SendResult("SUCCESS")


def test_test_agents_never_receive_sms_even_with_a_provider(db, nation, make_user, client_as, monkeypatch):
    sender = RealSender()
    monkeypatch.setattr(sms_service, "_sender", sender)
    test = make_test_presidential(db, nation)
    pus, admin = nation["pus"], client_as(nation["admin"])
    # On a test list only (a real-looking number).
    listed = make_user("agent", phone="+2348030000011", full_name="TEST Agent listed")
    assign(db, listed, pus[PLATEAU_PU], elections=[test], actor_id=nation["admin"].id)
    # A synthetic number, on no list at all.
    synthetic = make_user("agent", phone="+2347000000042", full_name="TEST Agent 042")
    # A real agent on a real list.
    real = make_user("agent", phone="+2348030000012", full_name="Real agent")
    assign(db, real, pus[PLATEAU_PU2], elections=[real_presidential(nation)], actor_id=nation["admin"].id)
    db.commit()

    for agent in (listed, synthetic):
        r = admin.post(f"/api/v1/agents/{agent.id}/pin", json={"deliver": "sms"})
        assert r.status_code == 409 and "never receive SMS" in r.json()["detail"]
        db.refresh(agent)
        assert agent.pin_hash is None
        with pytest.raises(sms_service.SmsRefused):
            sms_service.send_to_agent(db, agent, "hello")
    assert sender.sent == []
    # The guard is where messages are sent: no caller can get round it.
    assert test_elections.is_test_agent(db, listed) and test_elections.is_test_agent(db, synthetic)
    assert not test_elections.is_test_agent(db, real)
    r = admin.post(f"/api/v1/agents/{real.id}/pin", json={"deliver": "sms"})
    assert r.status_code == 200 and r.json()["sms"]["status"] == "queued"
    from app.db.session import SessionLocal
    from app.services.photo_jobs import HANDLERS
    from app.worker import Worker

    monkeypatch.setattr(settings, "sms_min_interval_ms", 0)
    Worker(session_factory=SessionLocal, handlers=HANDLERS, context=object(), worker_id="t").drain()
    assert [p for p, _ in sender.sent] == [real.phone]


def test_a_person_on_a_real_list_too_is_not_a_test_agent(db, nation, make_user):
    test = make_test_presidential(db, nation)
    both = make_user("agent", phone="+2348030000013", full_name="On both")
    assign(db, both, nation["pus"][PLATEAU_PU], elections=[test], actor_id=nation["admin"].id)
    senate = next(e for e in nation["real"].elections if e.election_type == ElectionType.SENATORIAL)
    assign(db, both, nation["pus"][PLATEAU_PU], elections=[senate], actor_id=nation["admin"].id)
    db.commit()
    assert not test_elections.is_test_agent(db, both)


# --- IReV: only with the deliberate tick ----------------------------------------------------------------


def test_irev_fetching_for_a_test_election_needs_the_audited_tick(db, nation, client_as):
    test = make_test_presidential(db, nation)
    real = real_presidential(nation)
    admin = client_as(nation["admin"])
    assert test_elections.irev_fetch_allowed(real) is True
    assert test_elections.irev_fetch_allowed(test) is False
    refused = admin.put(f"/api/v1/elections/{real.id}/irev-test-fetch", json={"allowed": True})
    assert refused.status_code == 409
    on = admin.put(f"/api/v1/elections/{test.id}/irev-test-fetch", json={"allowed": True})
    assert on.status_code == 200 and on.json()["allowed"] is True
    db.refresh(test)
    assert test_elections.irev_fetch_allowed(test) is True
    [row] = audits(db, "election.irev_test_fetch_allowed")
    assert row.actor_id == nation["admin"].id and row.details["allowed"] is True
    off = admin.put(f"/api/v1/elections/{test.id}/irev-test-fetch", json={"allowed": False})
    assert off.json()["allowed"] is False and audits(db, "election.irev_test_fetch_withdrawn")
    # The database keeps the tick off real elections.
    assert "check constraint" in db_refuses(db, "UPDATE elections SET irev_test_allowed_at = now() WHERE id = :id",
                                            id=real.id)


# --- Exports say TEST ---------------------------------------------------------------------------------------


def test_exports_of_a_test_election_say_test(db, nation, make_user, client_as):
    test = make_test_presidential(db, nation)
    agent = make_user("agent", phone="+2347000000001", full_name="TEST Agent 001")
    assign(db, agent, nation["pus"][PLATEAU_PU], elections=[test], actor_id=nation["admin"].id)
    db.commit()
    admin = client_as(nation["admin"])
    r = admin.get("/api/v1/agent-coverage/download.csv", params={"election": str(test.id), "only": "all"})
    assert r.status_code == 200
    assert 'filename="TEST-all-' in r.headers["content-disposition"]
    first = next(csv.reader(io.StringIO(r.text)))
    assert first[0].startswith("TEST ELECTION: TEST Presidential 2027")
    diff = admin.get("/api/v1/inec/differences.csv", params={"election": str(test.id)})
    assert 'filename="TEST-inec-differences-' in diff.headers["content-disposition"]
    assert diff.text.lstrip("﻿").startswith("TEST ELECTION:")
    real = admin.get("/api/v1/agent-coverage/download.csv",
                     params={"election": str(real_presidential(nation).id), "only": "all"})
    assert "TEST" not in real.headers["content-disposition"] and real.text.startswith("state,")


# --- The local seed ------------------------------------------------------------------------------------------


def test_the_seed_runs_on_local_databases_only():
    from app.services import test_election_seed as seed

    seed.refuse_unless_local("postgresql://u@127.0.0.1:55432/x", "development")
    seed.refuse_unless_local("postgresql://u@localhost/x", "development")
    for url in ("postgresql://u:p@ep-x.eu-central-1.aws.neon.tech/neondb", "postgresql://u@10.0.0.5/x"):
        with pytest.raises(seed.SeedRefused):
            seed.refuse_unless_local(url, "development")
    with pytest.raises(seed.SeedRefused):
        seed.refuse_unless_local("postgresql://u@127.0.0.1/x", "production")


def test_the_synthetic_agent_file(tmp_path):
    from app.services import test_election_seed as seed

    path = seed.write_agents_file(tmp_path / "agents.csv")
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    assert len(rows) == 80
    assert rows[0]["name"] == "TEST Agent 001" and rows[-1]["name"] == "TEST Agent 080"
    assert [r["phone"] for r in rows] == [f"+23470000000{n:02d}" for n in range(1, 81)]
    assert all(r["phone"].startswith(test_elections.SYNTHETIC_PHONE_PREFIX) for r in rows)
    assert len({r["pu_code"] for r in rows}) == 80 and all(r["pu_code"].startswith("31-") for r in rows)
    assert all(r["notes"].startswith("TEST:") for r in rows)


# --- Calls on a TEST day (audit B5) ----------------------------------------------------------------------------


def test_a_call_on_a_test_day_is_filed_under_its_test_election(db, nation, make_user, client_as):
    from app.models.calls import AgentCall

    now = datetime.now(timezone.utc)
    day = make_test_day(db, nation, when=now.astimezone(LAGOS).date(), starts_at=now - timedelta(hours=1),
                        late_at=now - timedelta(minutes=30), ends_at=now + timedelta(hours=2))
    test = make_test_presidential(db, nation, day)
    agent = make_user("agent", phone="+2347000000001", full_name="TEST Agent 001")
    assign(db, agent, nation["pus"][PLATEAU_PU], elections=[test], actor_id=nation["admin"].id)
    db.commit()
    room = client_as(nation["admin"])
    plain = room.post(f"/api/v1/agents/{agent.id}/calls")
    chosen = room.post(f"/api/v1/agents/{agent.id}/calls", params={"election": str(test.id)})
    assert plain.status_code == chosen.status_code == 201, (plain.text, chosen.text)
    db.expire_all()
    filed = {c.election_id for c in db.scalars(select(AgentCall).where(AgentCall.agent_id == agent.id))}
    assert filed == {test.id}  # never the room's current real election
