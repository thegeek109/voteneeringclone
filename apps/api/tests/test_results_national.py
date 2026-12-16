"""The national Results screen: one area's figures and its child areas, along
each election's own path (needs a test database)."""

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from openpyxl import Workbook
from sqlalchemy import select

from app.models.agents import AgentAssignment
from app.models.election import ElectionConstituency, ElectionDay, ElectionType
from app.models.geography import PollingUnit
from app.models.inec import Escalation, EscalationUrgency
from app.models.results import Result, ResultStatus, ResultVersion
from app.services import election_days as days
from app.services import national_import as ni

PARTIES = [("ACC", "Accord"), ("ADC", "African Democratic Congress"), ("APC", "All Progressives Congress"),
           ("LP", "Labour Party"), ("NDC", "National Democratic Congress"), ("PDP", "Peoples Democratic Party"),
           ("YPP", "Young Progressives Party")]
NC, NW = "NORTH CENTRAL", "NORTH WEST"
# Plateau: the federal constituency JOS SOUTH/JOS EAST takes one of Bassa's two
# wards (Bassa is "part of LGA" there); JOS NORTH/BASSA takes the other.
ROWS = [
    ["PLATEAU", "PLATEAU NORTH", "JOS NORTH/BASSA", "JOS NORTH NORTH", "JOS NORTH", "ABBA NA SHEHU", "PU A1",
     "31-05-01-001", NC],
    ["PLATEAU", "PLATEAU NORTH", "JOS NORTH/BASSA", "JOS NORTH NORTH", "JOS NORTH", "ABBA NA SHEHU", "PU A2",
     "31-05-01-002", NC],
    ["PLATEAU", "PLATEAU NORTH", "JOS NORTH/BASSA", "BASSA", "BASSA", "BUJI", "PU B1", "31-02-01-001", NC],
    ["PLATEAU", "PLATEAU NORTH", "JOS SOUTH/JOS EAST", "BASSA", "BASSA", "KWALL", "PU B2", "31-02-02-001", NC],
    ["PLATEAU", "PLATEAU NORTH", "JOS SOUTH/JOS EAST", "JOS SOUTH", "JOS SOUTH", "BUKURU", "PU J1", "31-06-01-001", NC],
    ["PLATEAU", "PLATEAU NORTH", "JOS SOUTH/JOS EAST", "JOS SOUTH", "JOS SOUTH", "GYEL", "PU J2", "31-06-02-001", NC],
    ["KANO", "KANO CENTRAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "CHEDI", "PU K1", "20-24-01-001", NW],
    ["KOGI", "KOGI EAST", "IDAH/IGALAMELA-ODOLU/IBAJI/OFU", "IDAH", "IDAH", "ICHALA", "PU G1", "22-10-01-001", NC],
    ["FCT", "FCT", "ABAJI/GWAGWALADA/KWALI/KUJE", None, "ABAJI", "ABAJI CENTRAL", "PU F1", "37-01-01-001", NC],
]


@pytest.fixture
def land(db, tmp_path, make_user, client_as):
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
    pus = {pu.full_code: pu for pu in db.scalars(select(PollingUnit))}
    elections = {}
    for d in db.scalars(select(ElectionDay)):
        for e in d.elections:
            elections[e.election_type] = e
    admin = make_user("admin", email="admin@example.com", full_name="Ada Admin")
    agent = make_user("agent", phone="+2348030009999", full_name="Agent Synthetic")
    db.commit()
    return {"pus": pus, "e": elections, "admin": admin, "admin_c": client_as(admin), "agent": agent}


def add_result(db, land, election, code, status, parties):
    pu = land["pus"][code]
    now = datetime.now(timezone.utc)
    asg = AgentAssignment(agent_id=land["agent"].id, polling_unit_id=pu.id, assigned_at=now - timedelta(days=2),
                          ended_at=now - timedelta(days=1))
    db.add(asg)
    db.flush()
    res = Result(election_id=election.id, polling_unit_id=pu.id)
    db.add(res)
    db.flush()
    v = ResultVersion(
        result_id=res.id, election_id=election.id, version_number=1, idempotency_key=uuid.uuid4(),
        request_sha256="0" * 64, submitted_by_id=land["agent"].id, assignment_id=asg.id, on_ended_assignment=False,
        figures={"fields": {"valid": sum(parties.values())}, "parties": parties},
        captured_at=now, client_submitted_at=now, received_at=now, status=status,
    )
    db.add(v)
    db.flush()
    res.current_version_id = v.id
    db.commit()
    return res


def view(client, election, *within):
    r = client.get(f"/api/v1/elections/{election.id}/results", params={"within": list(within)})
    assert r.status_code == 200, r.text
    return r.json()


def child(body, name):
    return next(c for c in body["children"] if c["name"] == name)


VOTES = {"PDP": 10, "APC": 20, "ADC": 3, "LP": 2, "NDC": 1, "OTHERS": 4}


def test_each_polling_unit_counts_once_and_rejected_results_stay_out_of_the_votes(db, land):
    pres = land["e"][ElectionType.PRESIDENTIAL]
    add_result(db, land, pres, "31-06-01-001", ResultStatus.CHECKED, VOTES)
    add_result(db, land, pres, "31-06-02-001", ResultStatus.FLAGGED, VOTES)
    add_result(db, land, pres, "20-24-01-001", ResultStatus.REJECTED, VOTES)
    db.add(Escalation(election_id=pres.id, polling_unit_id=land["pus"]["31-06-01-001"].id,
                      urgency=EscalationUrgency.ACT_NOW, reason="test", created_by_id=land["admin"].id))
    db.add(Escalation(election_id=pres.id, polling_unit_id=land["pus"]["31-06-02-001"].id,
                      urgency=EscalationUrgency.FOR_RECORD, reason="test", created_by_id=land["admin"].id))
    db.commit()
    top = view(land["admin_c"], pres)
    assert top["level"] == "nigeria" and top["child_level"] == "zone"
    a = top["area"]
    assert (a["polling_units"], a["reported"], a["rejected"], a["flagged"], a["act_now"]) == (9, 2, 1, 1, 1)
    # Votes: the approved result only (spec 8.21); the flagged one waits for approval;
    # the rejected one is neither reported nor in the votes.
    assert (a["approved"], a["waiting"]) == (1, 1)
    assert a["totals"]["PDP"] == 10 and a["totals"]["OTHERS"] == 4
    assert [p["code"] for p in top["parties"]][-1] == "OTHERS"
    nc, nw = child(top, NC), child(top, NW)
    assert (nc["figures"]["polling_units"], nc["figures"]["reported"], nc["below"]) == (8, 2, 3)  # Plateau, Kogi, FCT
    # Kano's only result is rejected: not reported (never "1 of 1" with no votes), shown as rejected.
    assert (nw["figures"]["reported"], nw["figures"]["rejected"], nw["figures"]["totals"]["PDP"]) == (0, 1, 0)
    assert top["latest_result_at"] is not None
    # Down the path: zone > state > LGA > ward > polling units.
    states = view(land["admin_c"], pres, f"zone:{nc['id']}")
    plateau = child(states, "PLATEAU")
    assert plateau["figures"]["polling_units"] == 6 and plateau["below"] == 3  # 3 LGAs
    lgas = view(land["admin_c"], pres, f"zone:{nc['id']}", f"state:{plateau['id']}")
    js = child(lgas, "JOS SOUTH")
    assert (js["figures"]["reported"], js["figures"]["act_now"], js["below"]) == (2, 1, 2)  # 2 wards
    assert [c["name"] for c in lgas["crumbs"]] == ["Nigeria", NC, "PLATEAU"]
    wards = view(land["admin_c"], pres, f"zone:{nc['id']}", f"state:{plateau['id']}", f"lga:{js['id']}")
    bukuru = child(wards, "BUKURU")
    pus = view(land["admin_c"], pres, f"zone:{nc['id']}", f"state:{plateau['id']}", f"lga:{js['id']}",
               f"ward:{bukuru['id']}")
    assert pus["child_level"] == "polling_unit"
    assert [(c["code"], c["status"]) for c in pus["children"]] == [("31-06-01-001", "checked")]
    gyel = view(land["admin_c"], pres, f"zone:{nc['id']}", f"state:{plateau['id']}", f"lga:{js['id']}",
                f"ward:{child(wards, 'GYEL')['id']}")
    assert [(c["code"], c["status"]) for c in gyel["children"]] == [("31-06-02-001", "flagged")]


def test_a_constituency_crossing_lgas_shows_only_its_part_of_each_lga(db, land):
    reps = land["e"][ElectionType.HOUSE_OF_REPRESENTATIVES]
    add_result(db, land, reps, "31-02-02-001", ResultStatus.AWAITING_CHECK, VOTES)
    add_result(db, land, reps, "31-02-01-001", ResultStatus.AWAITING_CHECK, VOTES)  # Bassa's other ward
    top = view(land["admin_c"], reps)
    nc = child(top, NC)
    states = view(land["admin_c"], reps, f"zone:{nc['id']}")
    plateau = child(states, "PLATEAU")
    fcs = view(land["admin_c"], reps, f"zone:{nc['id']}", f"state:{plateau['id']}")
    assert {c["name"]: c["figures"]["polling_units"] for c in fcs["children"]} == {
        "JOS NORTH/BASSA": 3, "JOS SOUTH/JOS EAST": 3}
    jse = child(fcs, "JOS SOUTH/JOS EAST")
    lgas = view(land["admin_c"], reps, f"zone:{nc['id']}", f"state:{plateau['id']}", f"federal_constituency:{jse['id']}")
    bassa, js = child(lgas, "BASSA"), child(lgas, "JOS SOUTH")
    assert (bassa["partial"], bassa["figures"]["polling_units"], bassa["figures"]["reported"]) == (True, 1, 1)
    assert (js["partial"], js["figures"]["polling_units"]) == (False, 2)
    assert lgas["area"]["reported"] == 1  # Bassa's other ward is in the other constituency


def test_left_out_and_no_election_areas_have_no_figures_and_say_why(db, land):
    senate, gov = land["e"][ElectionType.SENATORIAL], land["e"][ElectionType.GUBERNATORIAL]
    kc = db.scalar(select(ElectionConstituency).where(
        ElectionConstituency.election_id == senate.id,
        ElectionConstituency.senatorial_district_id == land["pus"]["20-24-01-001"].ward.lga.senatorial_district_id))
    days.leave_out(db, senate, kc.id, "INEC postponed the election here", actor_id=land["admin"].id)
    db.commit()
    top = view(land["admin_c"], senate)
    assert [c["name"] for c in top["children"]] == [NC]  # the North West has nothing left to count
    # Inside the zone, the left-out district shows with its reason and no figures.
    nw = view(land["admin_c"], senate, f"zone:{land['pus']['20-24-01-001'].ward.lga.state.zone_id}")
    assert nw["children"] == [] and nw["area"]["polling_units"] == 0
    assert [(m["name"], m["reason"], m["state_name"]) for m in nw["left_out"]] == [
        ("KANO CENTRAL", "INEC postponed the election here", "KANO")]
    # A zone with nothing at all is not found.
    other = land["admin_c"].get(f"/api/v1/elections/{gov.id}/results",
                                params={"within": [f"state:{land['pus']['37-01-01-001'].ward.lga.state_id}"]})
    assert other.status_code == 404  # the FCT has no governorship election
    nc = child(top, NC)
    districts = view(land["admin_c"], senate, f"zone:{nc['id']}")
    assert {c["name"]: c["state_name"] for c in districts["children"]} == {
        "PLATEAU NORTH": "PLATEAU", "KOGI EAST": "KOGI", "FCT": "FCT"}
    # Governorship: the states with an election; the others listed with the reason.
    g = view(land["admin_c"], gov)
    assert g["child_level"] == "state" and [c["name"] for c in g["children"]] == ["KANO", "PLATEAU"]
    assert {m["name"]: m["reason"][:9] for m in g["not_contested"]} == {"FCT": "The FCT h", "KOGI": "Off-cycle"}
    assert g["area"]["polling_units"] == 7
    # Leaving a state out shows it muted, with the reason.
    kano = db.scalar(select(ElectionConstituency).where(
        ElectionConstituency.election_id == gov.id,
        ElectionConstituency.state_id == land["pus"]["20-24-01-001"].ward.lga.state_id))
    days.leave_out(db, gov, kano.id, "Court order", actor_id=land["admin"].id)
    db.commit()
    g = view(land["admin_c"], gov)
    assert [c["name"] for c in g["children"]] == ["PLATEAU"]
    assert [(m["name"], m["reason"]) for m in g["left_out"]] == [("KANO", "Court order")]


def test_a_coordinator_starts_at_their_area_and_cannot_leave_it(db, land, make_user, client_as):
    pres, sha = land["e"][ElectionType.PRESIDENTIAL], land["e"][ElectionType.STATE_ASSEMBLY]
    add_result(db, land, pres, "31-06-01-001", ResultStatus.CHECKED, VOTES)
    add_result(db, land, pres, "20-24-01-001", ResultStatus.CHECKED, VOTES)
    js_lga = land["pus"]["31-06-01-001"].ward.lga_id
    coord = client_as(make_user("coordinator", email="c@example.com", scope_lga_id=js_lga))
    top = view(coord, pres)
    assert top["moved_home"] is True and top["level"] == "lga"
    assert [c["level"] for c in top["home"]] == ["zone", "state", "lga"]
    assert [c["name"] for c in top["children"]] == ["BUKURU", "GYEL"]
    assert top["area"]["reported"] == 1  # not Kano's
    # Asking for another state, or Kano's LGA, lands on their own LGA again.
    kano_lga = land["pus"]["20-24-01-001"].ward.lga_id
    other = view(coord, pres, f"lga:{kano_lga}")
    assert other["moved_home"] is True and other["crumbs"][-1]["name"] == "JOS SOUTH"
    # Inside their area they move freely.
    ward = top["children"][0]["id"]
    inside = view(coord, pres, *[f"{c['level']}:{c['id']}" for c in top["home"]], f"ward:{ward}")
    assert inside["moved_home"] is False and inside["child_level"] == "polling_unit"
    # State House of Assembly: Jos South is one state constituency, so that is home.
    s = view(coord, sha)
    assert [c["level"] for c in s["home"]] == ["state", "state_constituency"]
    # The legal team does not get Results; admins start at Nigeria.
    legal = client_as(make_user("legal", email="l@example.com"))
    assert legal.get(f"/api/v1/elections/{pres.id}/results").status_code == 403
    assert view(land["admin_c"], pres)["home"] is None


def test_the_party_columns_follow_the_elections_tracked_parties(db, land):
    pres = land["e"][ElectionType.PRESIDENTIAL]
    days.set_tracked(db, pres, ["YPP", "APC"], actor_id=land["admin"].id)
    db.commit()
    add_result(db, land, pres, "31-06-01-001", ResultStatus.CHECKED, {"APC": 5, "YPP": 7, "OTHERS": 30})
    top = view(land["admin_c"], pres)
    # Ballot order (APC before YPP), then All other parties.
    assert [p["code"] for p in top["parties"]] == ["APC", "YPP", "OTHERS"]
    assert top["area"]["totals"] == {"APC": 5, "YPP": 7, "OTHERS": 30}


def test_days_list_the_elections_as_tabs_and_older_elections_on_their_own(db, land, client_as, make_user):
    got = land["admin_c"].get("/api/v1/results/days").json()
    assert [d["label"] for d in got] == ["Presidential & National Assembly · Sat 16 Jan 2027",
                                         "Governorship & State House of Assembly · Sat 6 Feb 2027"]
    assert [(t["type_label"], t["seat_label"]) for t in got[0]["elections"]] == [
        ("Presidential", "National"), ("Senate", "109 seats · 4 set up"),
        ("House of Representatives", "360 seats · 5 set up")]
    assert [t["seat_label"] for t in got[1]["elections"]] == ["28 states · 2 set up", "1,019 seats · 5 set up"]
    # An older election (no day) is listed on its own, with its date.
    from tests.test_election_days import SAMPLE
    from app.services.elections import load_election
    load_election(db, {**SAMPLE, "make_current": False}, actor_id=None)
    db.commit()
    got = land["admin_c"].get("/api/v1/results/days").json()
    assert got[-1]["id"] is None and got[-1]["elections"][0]["seat_label"] == "Earlier election"
    coord = client_as(make_user("coordinator", email="c3@example.com",
                                scope_lga_id=land["pus"]["31-06-01-001"].ward.lga_id))
    assert coord.get("/api/v1/results/days").status_code == 200
    agent = client_as(land["agent"])
    assert agent.get("/api/v1/results/days").status_code == 403
    assert date(2027, 1, 16).isoformat() == got[0]["date"]
    # The legal team's election picker (INEC comparison, legal desk): the same read-only list.
    legal = client_as(make_user("legal", email="legal-days@example.com"))
    seen = legal.get("/api/v1/results/days")
    assert seen.status_code == 200, seen.text
    assert seen.json() == got
    assert legal.post("/api/v1/election-days", json={"name": "X", "date": "2027-03-13"}).status_code == 403


def test_overview_summary_uses_the_elections_coverage_and_can_name_a_state(db, land):
    gov = land["e"][ElectionType.GUBERNATORIAL]
    add_result(db, land, gov, "31-06-01-001", ResultStatus.CHECKED, VOTES)
    whole = land["admin_c"].get("/api/v1/results/summary", params={"election": str(gov.id)}).json()
    # Kogi (off-cycle) and the FCT have no governorship election: their polling units are not counted.
    assert whole["coverage"]["polling_units"] == 7
    plateau = land["pus"]["31-06-01-001"].ward.lga.state_id
    one = land["admin_c"].get("/api/v1/results/summary", params={"election": str(gov.id), "state": str(plateau)}).json()
    assert one["area"]["name"] == "PLATEAU" and one["coverage"]["polling_units"] == 6
    assert {c["name"] for c in one["children"]} == {"JOS NORTH", "BASSA", "JOS SOUTH"}
    assert one["totals"]["PDP"] == 10
