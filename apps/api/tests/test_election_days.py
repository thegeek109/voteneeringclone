"""Election days: the agent's window (not the calendar date), which elections
a polling unit gets, leaving an area out, parties, seats, the area levels for
the results screens, permissions and audit (needs a test database)."""

import json
import uuid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pytest
from openpyxl import Workbook
from sqlalchemy import func, select

from app.models.agents import AuditLog
from app.models.election import Election, ElectionConstituency, ElectionDay, ElectionType
from app.models.geography import PollingUnit
from app.services import election_days as days
from app.services import national_import as ni
from app.services.agents import assign
from app.services.elections import agent_elections_now, load_election, todays_election

LAGOS = timezone(timedelta(hours=1))
SAMPLE = json.loads((Path(__file__).parent / "sample-data" / "test-election.json").read_text(encoding="utf-8"))
PARTIES = [(p["code"], p["name"]) for p in SAMPLE["parties"]]
KANO_PU, KOGI_PU, FCT_PU = "20-24-01-001", "22-10-01-001", "37-01-01-001"
ROWS = [
    ["KANO", "KANO CENTRAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "CHEDI", "CHEDI PRI. SCH.",
     KANO_PU, "NORTH WEST"],
    ["KANO", "KANO CENTRAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "CHEDI", "CHEDI MARKET",
     "20-24-01-002", "NORTH WEST"],
    ["KOGI", "KOGI EAST", "IDAH/IGALAMELA-ODOLU/IBAJI/OFU", "IDAH", "IDAH", "ICHALA", "ICHALA HALL",
     KOGI_PU, "NORTH CENTRAL"],
    ["FCT", "FCT", "ABAJI/GWAGWALADA/KWALI/KUJE", None, "ABAJI", "ABAJI CENTRAL", "ABAJI TOWN HALL",
     FCT_PU, "NORTH CENTRAL"],
]


@pytest.fixture
def nation(db, tmp_path):
    """Kano, Kogi and the FCT, imported as the national import does."""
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
    out = days.seed_2027(db, PARTIES, dry_run=False)
    assert len(out.days_created) == 2
    pus = {pu.full_code: pu for pu in db.scalars(select(PollingUnit))}
    d1, d2 = (db.scalar(select(ElectionDay).where(ElectionDay.day_date == d)) for d in (date(2027, 1, 16), date(2027, 2, 6)))
    return {"pus": pus, "day1": d1, "day2": d2}


def types(elections) -> list[str]:
    return [e.election_type.value for e in elections]


def at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm), LAGOS)


def audits(db, action) -> list[AuditLog]:
    db.expire_all()
    return list(db.scalars(select(AuditLog).where(AuditLog.action == action)))


# --- The seed --------------------------------------------------------------------------------


def test_the_seed_creates_two_days_five_elections_and_their_areas(db, nation):
    d1, d2 = nation["day1"], nation["day2"]
    assert days.day_label(d1) == "Presidential & National Assembly · Sat 16 Jan 2027"
    assert days.day_label(d2) == "Governorship & State House of Assembly · Sat 6 Feb 2027"
    assert (d1.starts_at, d1.late_at, d1.ends_at) == (at(date(2027, 1, 16), 6), at(date(2027, 1, 16), 9),
                                                      at(date(2027, 1, 17), 12))
    assert types(days.day_elections(d1)) == ["PRESIDENTIAL", "SENATORIAL", "HOUSE_OF_REPRESENTATIVES"]
    assert types(days.day_elections(d2)) == ["GUBERNATORIAL", "STATE_ASSEMBLY"]
    count = lambda e, *w: db.scalar(select(func.count()).select_from(ElectionConstituency).where(  # noqa: E731
        ElectionConstituency.election_id == e.id, *w))
    e = {x.election_type: x for x in [*d1.elections, *d2.elections]}
    assert count(e[ElectionType.PRESIDENTIAL]) == 1
    assert count(e[ElectionType.SENATORIAL]) == 3 and count(e[ElectionType.HOUSE_OF_REPRESENTATIVES]) == 3
    assert count(e[ElectionType.STATE_ASSEMBLY]) == 2  # the FCT has none
    # Governorship lists every state: Kogi (off-cycle) and the FCT say why there is no election.
    gov = {a.name: a.not_contested_reason for a in db.scalars(select(ElectionConstituency).where(
        ElectionConstituency.election_id == e[ElectionType.GUBERNATORIAL].id))}
    assert gov["KANO"] is None and gov["KOGI"].startswith("Off-cycle") and gov["FCT"] == "The FCT has no governor."
    # INEC's seat counts, with the areas actually set up beside them.
    assert [e[t].seats_official for t in days.TYPE_LABEL] == [None, 109, 360, 28, 1019]
    assert days.seat_label(e[ElectionType.PRESIDENTIAL], 1) == "National"
    assert days.seat_label(e[ElectionType.STATE_ASSEMBLY], 1019) == "1,019 seats"
    assert days.seat_label(e[ElectionType.STATE_ASSEMBLY], 1010) == "1,019 seats · 1,010 set up"
    assert days.seat_label(e[ElectionType.GUBERNATORIAL], 28) == "28 states"
    # Again: nothing new. A dry run writes nothing.
    again = days.seed_2027(db, PARTIES, dry_run=False)
    assert again.days_created == [] and again.elections_created == []
    assert db.scalar(select(func.count()).select_from(Election)) == 5


# --- Which elections a polling unit gets -------------------------------------------------------------


def test_each_polling_unit_gets_exactly_the_elections_that_cover_it(db, nation):
    pus, d1, d2 = nation["pus"], nation["day1"], nation["day2"]
    got = lambda day, code: types(days.covering(db, days.day_elections(day), pus[code].id))  # noqa: E731
    assert got(d1, KANO_PU) == ["PRESIDENTIAL", "SENATORIAL", "HOUSE_OF_REPRESENTATIVES"]
    assert got(d2, KANO_PU) == ["GUBERNATORIAL", "STATE_ASSEMBLY"]
    assert got(d2, KOGI_PU) == ["STATE_ASSEMBLY"]  # Kogi's governorship is off-cycle
    assert got(d2, FCT_PU) == []  # no governor, no assembly
    assert got(d1, FCT_PU) == ["PRESIDENTIAL", "SENATORIAL", "HOUSE_OF_REPRESENTATIVES"]


# --- The window: the day's start to its close, across midnight --------------------------------------


def test_the_agents_day_is_the_window_not_the_calendar_date(db, nation):
    kano = nation["pus"][KANO_PU].id
    jan16, jan17 = date(2027, 1, 16), date(2027, 1, 17)
    assert agent_elections_now(db, kano, at(jan16, 5, 59)) == []  # before check-in opens
    assert types(agent_elections_now(db, kano, at(jan16, 6))) == ["PRESIDENTIAL", "SENATORIAL", "HOUSE_OF_REPRESENTATIVES"]
    assert len(agent_elections_now(db, kano, at(jan17, 0, 30))) == 3  # after midnight: still the day
    assert len(agent_elections_now(db, kano, at(jan17, 11, 59))) == 3
    assert agent_elections_now(db, kano, at(jan17, 12)) == []  # results closed
    assert todays_election(db, at(jan17, 0, 30)).election_type == ElectionType.PRESIDENTIAL
    assert todays_election(db, at(jan17, 12, 1)) is None


def _open_now(db, day: ElectionDay, *, started_hours_ago=1, yesterday=False):
    """Move a day's window around the real clock (the API reads the clock)."""
    now = datetime.now(timezone.utc)
    when = (now.astimezone(LAGOS) - timedelta(days=1)).date() if yesterday else now.astimezone(LAGOS).date()
    days.update_day(db, day, day_date=when, starts_at=now - timedelta(hours=started_hours_ago),
                    late_at=now - timedelta(minutes=30), ends_at=now + timedelta(hours=2), actor_id=None)
    db.commit()
    return when


@pytest.fixture
def agents(db, nation, make_user, client_as):
    admin = make_user("admin", email="admin@example.com", full_name="Ada Admin")
    out = {"admin": admin, "admin_c": client_as(admin)}
    for i, code in enumerate((KANO_PU, KOGI_PU, FCT_PU)):
        a = make_user("agent", phone=f"+23480300002{i}0", full_name=f"Agent {code}")
        # On every list that covers their polling unit, both days, as after
        # the migration copy.
        for day in db.scalars(select(ElectionDay)).all():
            held = days.covering(db, day.elections, nation["pus"][code].id)
            if held:
                assign(db, a, nation["pus"][code], elections=held, actor_id=admin.id)
        out[code] = client_as(a)
    db.commit()
    return out


def arrive(client, code):
    return client.post("/api/v1/me/check-in", json={
        "idempotency_key": str(uuid.uuid4()), "pu_code": code,
        "pressed_at": datetime.now(timezone.utc).isoformat()})


def test_check_in_and_todays_forms_work_after_midnight(db, nation, agents):
    when = _open_now(db, nation["day1"], started_hours_ago=20, yesterday=True)  # began yesterday, still open
    day = agents[KANO_PU].get("/api/v1/me/election-day").json()
    assert day["date"] == when.isoformat()  # the day's date, not today's
    assert [e["type"] for e in day["elections"]] == ["presidential", "senate", "house_of_reps"]
    r = arrive(agents[KANO_PU], KANO_PU)
    assert r.status_code == 201, r.text
    tap = agents[KANO_PU].post("/api/v1/me/status-updates", json={
        "idempotency_key": str(uuid.uuid4()), "pu_code": KANO_PU, "kind": "accreditation_started",
        "pressed_at": datetime.now(timezone.utc).isoformat()})
    assert tap.status_code == 201, tap.text


def test_outside_the_window_check_in_is_refused(db, nation, agents):
    now = datetime.now(timezone.utc)
    days.update_day(db, nation["day1"], day_date=now.astimezone(LAGOS).date(), starts_at=now + timedelta(hours=1),
                    late_at=now + timedelta(hours=2), ends_at=now + timedelta(hours=20), actor_id=None)
    db.commit()
    assert arrive(agents[KANO_PU], KANO_PU).status_code == 409  # not started yet
    assert agents[KANO_PU].get("/api/v1/me/election-day").json()["elections"] == []


def test_day_2_lists_kano_two_forms_and_the_fct_none(db, nation, agents):
    _open_now(db, nation["day2"])
    kano = agents[KANO_PU].get("/api/v1/me/election-day").json()
    assert [e["type"] for e in kano["elections"]] == ["governorship", "state_assembly"]
    assert (kano["state_name"], kano["lga_name"]) == ("KANO", "KANO MUNICIPAL")  # for the phone's header
    kogi = agents[KOGI_PU].get("/api/v1/me/election-day").json()
    assert [e["type"] for e in kogi["elections"]] == ["state_assembly"]
    assert agents[FCT_PU].get("/api/v1/me/election-day").json()["elections"] == []
    r = arrive(agents[FCT_PU], FCT_PU)
    # No election there on 6 Feb, so nobody is on a 6 Feb list there.
    assert r.status_code == 403 and r.json()["detail"].startswith("You are not on the agent list")
    # Nor a photo for an election that does not cover the polling unit.
    gov = next(e for e in nation["day2"].elections if e.election_type == ElectionType.GUBERNATORIAL)
    photo = agents[FCT_PU].post("/api/v1/me/photos", json={
        "election_id": str(gov.id), "client_id": str(uuid.uuid4()), "pu_code": FCT_PU, "sha256": "a" * 64,
        "size": 1000, "content_type": "image/jpeg", "captured_at": datetime.now(timezone.utc).isoformat()})
    assert photo.status_code == 422 and "does not vote" in photo.json()["detail"]


# --- Leaving an area out ---------------------------------------------------------------------------


def test_leaving_an_area_out_takes_its_form_away_and_is_audited(db, nation, agents):
    senate = next(e for e in nation["day1"].elections if e.election_type == ElectionType.SENATORIAL)
    area = db.scalar(select(ElectionConstituency).where(ElectionConstituency.election_id == senate.id,
                                                        ElectionConstituency.name.like("KANO CENTRAL%")))
    admin = agents["admin_c"]
    url = f"/api/v1/elections/{senate.id}/areas/{area.id}"
    assert admin.post(f"{url}/leave-out", json={"reason": "  "}).status_code == 422
    r = admin.post(f"{url}/leave-out", json={"reason": "INEC postponed the election here"})
    assert r.status_code == 200 and r.json()["left_out"] is True and r.json()["left_out_by"] == "Ada Admin"
    kano = nation["pus"][KANO_PU].id
    assert types(days.covering(db, days.day_elections(nation["day1"]), kano)) == ["PRESIDENTIAL", "HOUSE_OF_REPRESENTATIVES"]
    (event,) = audits(db, "election.area_left_out")
    assert event.details["reason"] == "INEC postponed the election here" and event.actor_id == agents["admin"].id
    listed = admin.get(f"/api/v1/elections/{senate.id}/areas", params={"show": "left_out"}).json()
    assert [a["name"] for a in listed["items"]] == [area.name] and listed["left_out_total"] == 1
    assert admin.post(f"{url}/restore").status_code == 200
    assert len(days.covering(db, days.day_elections(nation["day1"]), kano)) == 3
    assert len(audits(db, "election.area_restored")) == 1
    # An area with no election on this day cannot be left out.
    gov = next(e for e in nation["day2"].elections if e.election_type == ElectionType.GUBERNATORIAL)
    kogi = db.scalar(select(ElectionConstituency).where(ElectionConstituency.election_id == gov.id,
                                                        ElectionConstituency.name == "KOGI"))
    assert admin.post(f"/api/v1/elections/{gov.id}/areas/{kogi.id}/leave-out",
                      json={"reason": "x"}).status_code == 409


# --- Parties, tracked parties, seats, candidates ----------------------------------------------------


def test_parties_are_set_per_day_and_tracked_per_election(db, nation, agents):
    admin, d1 = agents["admin_c"], nation["day1"]
    day = admin.get(f"/api/v1/election-days/{d1.id}").json()
    assert len(day["parties"]) == 19 and day["label"] == "Presidential & National Assembly · Sat 16 Jan 2027"
    assert [e["seat_label"] for e in day["elections"]] == ["National", "109 seats · 3 set up", "360 seats · 3 set up"]
    assert [lv["level"] for lv in day["elections"][1]["area_path"]] == [
        "nigeria", "zone", "senatorial_district", "lga", "ward", "polling_unit"]
    assert day["elections"][0]["tracked"] == ["ADC", "APC", "LP", "NDC", "PDP"]
    r = admin.put(f"/api/v1/election-days/{d1.id}/parties", json={"parties": [
        {"code": "PDP", "name": "Peoples Democratic Party"}, {"code": "APC", "name": "All Progressives Congress"},
        {"code": "NNPP", "name": "New Nigeria Peoples Party"}]})
    assert r.status_code == 200
    first = r.json()["elections"][0]
    assert first["tracked"] == ["PDP", "APC"]  # LP, ADC, NDC left the ballot
    assert admin.put(f"/api/v1/elections/{first['id']}/tracked", json={"codes": ["PDP", "APC", "NNPP"]}).status_code == 422
    assert admin.put(f"/api/v1/elections/{first['id']}/tracked", json={"codes": ["PDP"]}).status_code == 200
    assert admin.put(f"/api/v1/election-days/{d1.id}/parties", json={"parties": [
        {"code": "OTHERS", "name": "x"}, {"code": "PDP", "name": "y"}]}).status_code == 422
    seats = admin.put(f"/api/v1/elections/{day['elections'][1]['id']}/seats", json={"seats_official": 3})
    assert seats.json()["elections"][1]["seat_label"] == "3 seats"
    for action in ("election_day.parties_set", "election.tracked_set", "election.seats_set"):
        assert audits(db, action), action


def test_candidate_counts_and_named_candidates(db, nation, agents):
    admin = agents["admin_c"]
    reps = next(e for e in nation["day1"].elections if e.election_type == ElectionType.HOUSE_OF_REPRESENTATIVES)
    area = db.scalar(select(ElectionConstituency).where(ElectionConstituency.election_id == reps.id).limit(1))
    r = admin.put(f"/api/v1/elections/{reps.id}/areas/{area.id}/candidate-count", json={"candidate_count": 15})
    assert r.status_code == 200 and r.json()["candidate_count"] == 15
    c = admin.post(f"/api/v1/elections/{reps.id}/candidates",
                   json={"area_id": str(area.id), "name": "Amina Yusuf", "party": "PDP"})
    assert c.status_code == 201
    assert admin.post(f"/api/v1/elections/{reps.id}/candidates",
                      json={"area_id": str(area.id), "name": "Other", "party": "PDP"}).status_code == 409
    listed = admin.get(f"/api/v1/elections/{reps.id}/areas", params={"q": area.name[:6]}).json()["items"][0]
    assert listed["candidate_count"] == 15 and listed["candidates"][0]["name"] == "Amina Yusuf"
    assert audits(db, "election.candidate_count_set") and audits(db, "election.candidate_added")


# --- Creating days and elections; making a day current ------------------------------------------------


def test_admins_create_a_day_add_elections_and_make_it_current(db, nation, agents):
    admin = agents["admin_c"]
    r = admin.post("/api/v1/election-days", json={"name": "Rerun", "date": "2027-03-13"})
    assert r.status_code == 201
    new = r.json()
    # Check-in 06:00 Lagos (05:00 UTC), late 09:00, results close next day 12:00.
    assert new["starts_at"].startswith("2027-03-13T05:00") and new["late_at"].startswith("2027-03-13T08:00")
    assert new["ends_at"].startswith("2027-03-14T11:00")  # UTC
    added = admin.post(f"/api/v1/election-days/{new['id']}/elections", json={"type": "senate"})
    assert added.status_code == 201 and added.json()["elections"][0]["areas"] == 3
    assert admin.post(f"/api/v1/election-days/{new['id']}/elections", json={"type": "senate"}).status_code == 409
    bad = admin.patch(f"/api/v1/election-days/{new['id']}", json={"ends_at": "2027-03-13T05:00:00+01:00"})
    assert bad.status_code == 422
    cur = admin.post(f"/api/v1/election-days/{new['id']}/current")
    assert cur.json()["is_current"] is True and cur.json()["elections"][0]["is_current"] is True
    for action in ("election_day.created", "election.added", "election_day.made_current"):
        assert audits(db, action), action


# --- Permissions --------------------------------------------------------------------------------------


def test_only_admins_reach_the_elections_screen(db, nation, agents, make_user, client_as):
    coord = client_as(make_user("coordinator", email="c@example.com",
                                scope_lga_id=nation["pus"][KANO_PU].ward.lga_id))
    legal = client_as(make_user("legal", email="l@example.com"))
    d1 = nation["day1"]
    for client in (coord, legal, agents[KANO_PU]):
        assert client.get("/api/v1/election-days").status_code == 403
        assert client.post("/api/v1/election-days", json={"name": "X", "date": "2027-05-01"}).status_code == 403
        assert client.post(f"/api/v1/election-days/{d1.id}/current").status_code == 403
    assert agents["admin_c"].get("/api/v1/election-days").status_code == 200


# --- The area levels for the results screens ------------------------------------------------------------


def test_areas_at_each_level_with_polling_unit_counts(db, nation, agents, make_user, client_as):
    admin = agents["admin_c"]
    e = {x.election_type: x for x in [*nation["day1"].elections, *nation["day2"].elections]}
    get = lambda client, el, level, *within: client.get(  # noqa: E731
        f"/api/v1/elections/{el.id}/levels/{level}", params={"within": list(within)}).json()
    top = get(admin, e[ElectionType.PRESIDENTIAL], "nigeria")
    assert top["polling_units"] == 4 and [lv["level"] for lv in top["path"]][:3] == ["nigeria", "zone", "state"]
    zones = get(admin, e[ElectionType.PRESIDENTIAL], "zone")
    assert {z["name"]: z["polling_units"] for z in zones["areas"]} == {"NORTH CENTRAL": 2, "NORTH WEST": 2}
    nc = next(z["id"] for z in zones["areas"] if z["name"] == "NORTH CENTRAL")
    states = get(admin, e[ElectionType.PRESIDENTIAL], "state", f"zone:{nc}")
    assert {s["name"] for s in states["areas"]} == {"KOGI", "FCT"}
    # Governorship counts only where there is an election (Kano).
    gov = get(admin, e[ElectionType.GUBERNATORIAL], "state")
    assert [(s["name"], s["polling_units"]) for s in gov["areas"]] == [("KANO", 2)]
    assembly = get(admin, e[ElectionType.STATE_ASSEMBLY], "nigeria")
    assert assembly["polling_units"] == 3  # not the FCT's
    bad = admin.get(f"/api/v1/elections/{e[ElectionType.GUBERNATORIAL].id}/levels/zone")
    assert bad.status_code == 422  # not on the governorship path
    # A coordinator sees their LGA only; the legal team is refused.
    coord = client_as(make_user("coordinator", email="c2@example.com",
                                scope_lga_id=nation["pus"][KANO_PU].ward.lga_id))
    assert get(coord, e[ElectionType.PRESIDENTIAL], "nigeria")["polling_units"] == 2
    legal = client_as(make_user("legal", email="l2@example.com"))
    assert legal.get(f"/api/v1/elections/{e[ElectionType.PRESIDENTIAL].id}/levels/nigeria").status_code == 403


# --- Older elections keep working; load-election can name a day ------------------------------------------


def test_load_election_can_put_an_election_on_a_day(db, nation):
    raw = {**SAMPLE, "name": "Senate rerun", "election_type": "senate", "election_date": "2027-04-10",
           "election_day": "April reruns", "make_current": False}
    load_election(db, raw, actor_id=None)
    e = db.scalar(select(Election).where(Election.name == "Senate rerun"))
    assert e.election_day is not None and e.election_day.name == "April reruns"
    assert db.scalar(select(func.count()).select_from(ElectionConstituency).where(
        ElectionConstituency.election_id == e.id)) == 3
    plain = db.scalar(select(Election).where(Election.name == SAMPLE["name"]))
    assert plain is None or plain.election_day_id is None


def test_the_presidential_election_cannot_be_left_out(db, nation, agents):
    pres = next(e for e in nation["day1"].elections if e.election_type == ElectionType.PRESIDENTIAL)
    area = db.scalar(select(ElectionConstituency).where(ElectionConstituency.election_id == pres.id))
    r = agents["admin_c"].post(f"/api/v1/elections/{pres.id}/areas/{area.id}/leave-out", json={"reason": "x"})
    assert r.status_code == 409 and "whole country" in r.json()["detail"]
