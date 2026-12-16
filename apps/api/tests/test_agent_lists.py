"""Agent lists per election: the rules (one agent per polling unit per
election, one polling unit per agent per day), uploads for one or more
elections by state or by the election's own area, the per-row "elections"
column, the review with the election on every conflict, Move here taking the
agent's other elections along, the agent's forms and submissions limited to
their elections, one check-in a day, the migration copy, scope, re-uploads,
a 13,000-row file through the job, and the Agents screen along each
election's path (needs a test database)."""

import importlib.util
import io
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import func, insert, select, text
from sqlalchemy.exc import IntegrityError

from app.db.session import SessionLocal
from app.models.agents import AgentAssignment, AuditLog
from app.models.auth import User
from app.models.checkins import CheckIn
from app.models.election import ElectionDay, ElectionType
from app.models.geography import (
    LGA,
    FederalConstituency,
    PollingUnit,
    SenatorialDistrict,
    State,
    StateConstituency,
    Ward,
)
from app.services import agent_lists
from app.services import election_days as days
from app.services import national_import as ni
from app.services.agents import (
    CLOCK_AHEAD_ALLOWANCE,
    ENDED_ASSIGNMENT_GRACE,
    CapturedInFuture,
    assign,
    assignment_at_capture,
)
from app.services.photo_jobs import HANDLERS
from app.worker import Worker
from test_election_days import PARTIES, _open_now

K1, K2, K3 = "20-24-01-001", "20-24-01-002", "20-24-01-003"  # Kano Central / Kano Municipal
KN = "20-05-01-001"  # Kano North / Bichi
KOGI = "22-10-01-001"
FCT = "37-01-01-001"
ROWS = [
    ["KANO", "KANO CENTRAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "CHEDI", "CHEDI PRI. SCH.", K1,
     "NORTH WEST"],
    ["KANO", "KANO CENTRAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "CHEDI", "CHEDI MARKET", K2,
     "NORTH WEST"],
    ["KANO", "KANO CENTRAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "CHEDI", "CHEDI CLINIC", K3,
     "NORTH WEST"],
    ["KANO", "KANO NORTH", "BICHI", "BICHI", "BICHI", "BADUME", "BADUME PRI. SCH.", KN, "NORTH WEST"],
    ["KOGI", "KOGI EAST", "IDAH/IGALAMELA-ODOLU/IBAJI/OFU", "IDAH", "IDAH", "ICHALA", "ICHALA HALL", KOGI,
     "NORTH CENTRAL"],
    ["FCT", "FCT", "ABAJI/GWAGWALADA/KWALI/KUJE", None, "ABAJI", "ABAJI CENTRAL", "ABAJI TOWN HALL", FCT,
     "NORTH CENTRAL"],
]


@pytest.fixture
def room(db, tmp_path, make_user, client_as):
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
    db.commit()
    admin = make_user("admin", email="admin@example.com", full_name="Ada Admin")
    d1, d2 = (db.scalar(select(ElectionDay).where(ElectionDay.name == n))
              for n in ("Presidential & National Assembly", "Governorship & State House of Assembly"))
    e = {x.election_type: x for d in (d1, d2) for x in d.elections}
    one = lambda model, name: db.scalar(select(model).where(model.name == name))  # noqa: E731
    return {
        "db": db, "admin": admin, "c": client_as(admin), "day1": d1, "day2": d2,
        "pus": {pu.full_code: pu for pu in db.scalars(select(PollingUnit))},
        "pres": e[ElectionType.PRESIDENTIAL], "senate": e[ElectionType.SENATORIAL],
        "reps": e[ElectionType.HOUSE_OF_REPRESENTATIVES], "gov": e[ElectionType.GUBERNATORIAL],
        "sha": e[ElectionType.STATE_ASSEMBLY],
        "kano": one(State, "KANO"), "kogi": one(State, "KOGI"), "fct": one(State, "FCT"),
        "kano_central": one(SenatorialDistrict, "KANO CENTRAL"), "kano_north": one(SenatorialDistrict, "KANO NORTH"),
        "municipal_fc": one(FederalConstituency, "KANO MUNICIPAL"), "bichi_fc": one(FederalConstituency, "BICHI"),
        "municipal_sc": one(StateConstituency, "KANO MUNICIPAL"), "bichi_sc": one(StateConstituency, "BICHI"),
    }


def run_jobs() -> int:
    return Worker(session_factory=SessionLocal, handlers=HANDLERS, context=object(), worker_id="t").drain()


def csv_file(*rows, header="name,phone,pu_code,notes") -> bytes:
    return ("\n".join([header, *[",".join(r) for r in rows]]) + "\n").encode()


def upload(c, elections, area, content: bytes, *, level="state", name="agents.csv", read=True, status=202):
    day_id = elections[0].election_day_id
    r = c.post("/api/v1/agent-lists", files={"file": (name, content, "text/csv")},
               data={"election_day_id": str(day_id), "election_ids": ",".join(str(e.id) for e in elections),
                     "area_level": level, "area_id": str(area.id)})
    assert r.status_code == status, r.text
    if status != 202:
        return r.json()
    if read:
        run_jobs()
    return c.get(f"/api/v1/agent-lists/{r.json()['id']}").json()


def confirm(c, up, **choice):
    if choice:
        assert c.put(f"/api/v1/agent-lists/{up['id']}/decisions", json=choice).status_code == 200
    r = c.post(f"/api/v1/agent-lists/{up['id']}/confirm")
    assert r.status_code == 202, r.text
    run_jobs()
    return c.get(f"/api/v1/agent-lists/{up['id']}").json()


def conflicts(c, up, kind=None):
    q = f"?type={kind}" if kind else ""
    return c.get(f"/api/v1/agent-lists/{up['id']}/conflicts{q}").json()["items"]


def problems(c, up):
    return {p["line"]: p["problem"] for p in c.get(f"/api/v1/agent-lists/{up['id']}/problems").json()["items"]}


def held(db, election) -> dict[str, str]:
    """PU code -> agent name on the election's list."""
    db.expire_all()
    return dict(db.execute(
        select(PollingUnit.full_code, User.full_name).join(AgentAssignment, AgentAssignment.polling_unit_id == PollingUnit.id)
        .join(User, User.id == AgentAssignment.agent_id)
        .where(AgentAssignment.election_id == election.id, AgentAssignment.ended_at.is_(None))).all())


def agent(room, make_user, name, phone, *, pu=None, elections=()):
    a = make_user("agent", phone=phone, full_name=name)
    if pu is not None:
        assign(room["db"], a, room["pus"][pu], elections=list(elections), actor_id=room["admin"].id)
        room["db"].commit()
    return a


def now_utc():
    return datetime.now(timezone.utc)


# --- The rules -----------------------------------------------------------------------------------------


def test_one_agent_per_pu_per_election_and_one_pu_per_agent_per_day(room, make_user):
    db, pres, senate, reps = room["db"], room["pres"], room["senate"], room["reps"]
    # Three different agents at one polling unit, one per election.
    a = agent(room, make_user, "Amina Pres", "+2348031230001", pu=K1, elections=[pres])
    agent(room, make_user, "Bala Senate", "+2348031230002", pu=K1, elections=[senate])
    agent(room, make_user, "Chidi Reps", "+2348031230003", pu=K1, elections=[reps])
    assert (held(db, pres), held(db, senate), held(db, reps)) == (
        {K1: "Amina Pres"}, {K1: "Bala Senate"}, {K1: "Chidi Reps"})
    # One person for several elections at one polling unit.
    d = agent(room, make_user, "Dauda Two", "+2348031230004", pu=K2, elections=[pres, senate])
    assert held(db, pres)[K2] == held(db, senate)[K2] == "Dauda Two"
    # The database refuses a second agent for an election at a PU...
    with pytest.raises(IntegrityError):
        db.execute(insert(AgentAssignment).values(agent_id=d.id, polling_unit_id=room["pus"][K1].id,
                                                  election_day_id=room["day1"].id, election_id=senate.id))
    db.rollback()
    # ...and a second polling unit for an agent on a day (any election).
    with pytest.raises(IntegrityError):
        db.execute(insert(AgentAssignment).values(agent_id=a.id, polling_unit_id=room["pus"][K3].id,
                                                  election_day_id=room["day1"].id, election_id=reps.id))
    db.rollback()
    # assign() moves the agent instead: every election at the old PU ends.
    assign(db, d, room["pus"][K3], elections=[reps], actor_id=room["admin"].id)
    db.commit()
    assert K2 not in held(db, pres) and K2 not in held(db, senate) and held(db, reps)[K3] == "Dauda Two"
    # Another day is not touched by any of this: the same person can be on it.
    assign(db, a, room["pus"][K2], elections=[room["gov"]], actor_id=room["admin"].id)
    db.commit()
    assert held(db, room["gov"]) == {K2: "Amina Pres"} and held(db, pres)[K1] == "Amina Pres"


# --- Uploads: several elections, per-row elections, areas --------------------------------------------


def test_a_list_for_three_elections_gives_each_row_all_three_and_saves_only_on_confirm(room):
    c, db = room["c"], room["db"]
    three = [room["pres"], room["senate"], room["reps"]]
    up = upload(c, three, room["kano"], csv_file(("Amina Bello", "08031230001", K1, "lead agent"),
                                                 ("Bala Musa", "+2348031230002", KN, "")))
    assert up["status"] == "ready" and [e["short_label"] for e in up["elections"]] == [
        "Presidential", "Senate", "House of Reps"]
    assert up["area_label"] == "Kano"
    counts = up["counts"]
    assert (counts["rows"], counts["new"], counts["new_people"], counts["assignments"], counts["problems"]) == (2, 2, 2, 6, 0)
    assert db.scalar(select(func.count()).select_from(AgentAssignment).where(
        AgentAssignment.election_id.is_not(None))) == 0  # nothing before Confirm
    done = confirm(c, up)
    assert done["outcome"]["added"] == 6 and done["outcome"]["new_people"] == 2
    for e in three:
        assert held(db, e) == {K1: "Amina Bello", KN: "Bala Musa"}
    assert held(db, room["gov"]) == {}  # the other day is never touched
    acts = {a.action: a for a in db.scalars(select(AuditLog).where(AuditLog.action.like("agent_list.%")))}
    assert acts["agent_list.uploaded"].details["elections"] == [e.name for e in three]
    assert acts["agent_list.confirmed"].details["outcome"]["added"] == 6


def test_the_elections_column_decides_each_rows_elections_within_the_ticked_ones(room):
    c = room["c"]
    three = [room["pres"], room["senate"], room["reps"]]
    up = upload(c, three, room["kano"], csv_file(
        ("Senate And Reps", "08031230001", K1, "Senate; House of Reps", ""),
        ("Presidential Only", "08031230002", K1, "presidential", ""),
        ("Everything", "08031230003", K2, "", ""),
        ("Not Ticked", "08031230004", K3, "Governorship", ""),
        ("Unknown", "08031230005", K3, "Local council", ""),
        header="name,phone,pu_code,elections,notes"))
    assert up["counts"]["problems"] == 2 and up["counts"]["assignments"] == 2 + 1 + 3
    p = problems(c, up)
    assert p[5] == "Governorship is not one of the elections chosen for this list."
    assert p[6].startswith('"local council" is not an election (write Presidential, Senate')
    confirm(c, up)
    db = room["db"]
    assert held(db, room["pres"]) == {K1: "Presidential Only", K2: "Everything"}
    assert held(db, room["senate"]) == {K1: "Senate And Reps", K2: "Everything"}
    assert held(db, room["reps"]) == {K1: "Senate And Reps", K2: "Everything"}


def test_a_senate_list_by_senatorial_district_only_takes_that_districts_pus(room):
    c = room["c"]
    up = upload(c, [room["senate"]], room["kano_central"], csv_file(
        ("Central Agent", "08031230001", K1, ""), ("North Agent", "08031230002", KN, "")),
        level="senatorial_district")
    assert up["area_label"] == "Kano Central senatorial district"
    assert up["counts"]["new"] == 1 and problems(c, up) == {3: f"{KN} is not in Kano Central senatorial district."}
    confirm(c, up)
    assert held(room["db"], room["senate"]) == {K1: "Central Agent"} and held(room["db"], room["pres"]) == {}


def test_reps_by_federal_constituency_and_assembly_by_state_constituency(room):
    c = room["c"]
    up = upload(c, [room["reps"]], room["bichi_fc"], csv_file(("Bichi Agent", "08031230001", KN, ""),
                                                              ("Municipal Agent", "08031230002", K1, "")),
                level="federal_constituency")
    assert up["counts"]["new"] == 1 and problems(c, up)[3] == f"{K1} is not in Bichi federal constituency."
    up = upload(c, [room["sha"]], room["municipal_sc"], csv_file(("Assembly Agent", "08031230003", K2, "")),
                level="state_constituency")
    assert up["area_label"] == "Kano Municipal state constituency" and up["counts"]["new"] == 1


def test_the_area_must_suit_the_elections(room):
    c = room["c"]
    # Several elections: a state only.
    r = upload(c, [room["pres"], room["senate"]], room["kano_central"], b"", level="senatorial_district", status=422)
    assert r["detail"] == "With more than one election ticked, choose a state."
    # Presidential / Governorship: a state only.
    r = upload(c, [room["pres"]], room["kano_central"], b"", level="senatorial_district", status=422)
    assert r["detail"] == "For Presidential, choose a state."
    # Senate: its own kind of area, not another kind.
    r = upload(c, [room["senate"]], room["bichi_fc"], b"", level="federal_constituency", status=422)
    assert r["detail"] == "For Senate, choose a state or a senatorial district."
    # An area with no such election that day.
    r = upload(c, [room["gov"], room["sha"]], room["kogi"], b"", status=422)
    assert r["detail"] == "Kogi has no Governorship election on this day."
    r = upload(c, [room["sha"]], room["fct"], b"", status=422)
    assert r["detail"] == "Fct has no State House of Assembly election on this day."
    # Elections of one day.
    bad = c.post("/api/v1/agent-lists", files={"file": ("a.csv", b"x", "text/csv")}, data={
        "election_day_id": str(room["day1"].id), "election_ids": f"{room['pres'].id},{room['gov'].id}",
        "area_level": "state", "area_id": str(room["kano"].id)})
    assert bad.status_code == 404 and bad.json()["detail"] == "That election is not on this day."


def test_the_area_picker_lists_the_elections_own_areas(room):
    c = room["c"]
    got = c.get(f"/api/v1/agent-lists/areas?day={room['day1'].id}&elections={room['senate'].id}"
                "&level=senatorial_district").json()
    assert [(a["name"], a["state_name"]) for a in got] == [("FCT", "FCT"), ("KANO CENTRAL", "KANO"),
                                                           ("KANO NORTH", "KANO"), ("KOGI EAST", "KOGI")]
    states = c.get(f"/api/v1/agent-lists/areas?day={room['day2'].id}&elections={room['gov'].id},{room['sha'].id}"
                   "&level=state").json()
    assert [s["name"] for s in states] == ["KANO"]  # Kogi has no governorship; the FCT no election that day
    assert c.get(f"/api/v1/agent-lists/areas?day={room['day1'].id}&elections={room['pres'].id}"
                 "&level=senatorial_district").status_code == 422


def test_problems_per_row(room, make_user):
    c = room["c"]
    make_user("admin", email="staff@example.com", phone="+2348031238888")
    two = [room["pres"], room["senate"]]
    up = upload(c, two, room["kano"], csv_file(
        ("Good Agent", "08031230001", K1, "", ""),
        ("", "08031230002", K2, "", ""),  # no name
        ("Bad Phone", "12345", K2, "", ""),
        ("Same Phone Elsewhere", "08031230001", K3, "", ""),  # one polling unit a day
        ("Same PU Same Election", "08031230005", K1, "Senate", ""),
        ("Kogi Agent", "08031230006", KOGI, "", ""),  # not in Kano
        ("Nowhere", "08031230007", "20-99-99-999", "", ""),
        ("Staff", "08031238888", K3, "", ""),
        (",,,,", "", "", "", ""),  # blank template row: skipped
        ("Same PU Other Election", "08031230009", K2, "", ""),  # fine: K2's line 3 was a problem
        header="name,phone,pu_code,elections,notes"))
    p = problems(c, up)
    assert up["counts"]["problems"] == 7 and up["counts"]["new"] == 2
    assert p[3] == "The name is empty."
    assert p[4] == "The phone is not a valid Nigerian mobile number."
    assert p[5] == f"This phone is at {K1} on line 2 (one polling unit a day)."
    assert p[6] == f"{K1} is also on line 2 for Senate."
    assert p[7] == f"{KOGI} is not in Kano."
    assert p[8] == "20-99-99-999 is not on INEC's polling-unit list."
    assert p[9] == "…8888 belongs to a staff account."
    items = c.get(f"/api/v1/agent-lists/{up['id']}/problems").json()["items"]
    assert all("phone" not in x for x in items) and items[0]["phone_last4"] == "…0002"


@pytest.mark.parametrize("header,column", [
    ("Name", "name"), ("Full Name", "name"), ("AGENT NAME", "name"), ("Agent-Name", "name"),
    ("Phone", "phone"), ("Phone Number", "phone"), ("AGENT PHONE", "phone"), ("Phone No", "phone"),
    ("Phone No.", "phone"), ("GSM", "phone"), ("GSM Number", "phone"), ("Agent Phone Number", "phone"),
    ("pu_code", "pu_code"), ("PU Code", "pu_code"), ("Polling Unit Code", "pu_code"),
    ("Delimitation code", "pu_code"), ("DELIMITATION CODE (STATE-LGA-WARD-PU)", "pu_code"),
    ("Delimitation Code (state/lga/ward/pu)", "pu_code"), ("Delim", "pu_code"),
])
def test_column_headers_people_write(header, column):
    others = {"name": "name", "phone": "phone", "pu_code": "pu_code"}
    others[column] = header
    rows = agent_lists.read_file(csv_file(("Amina Bello", "08031110001", K1),
                                          header=",".join(f'"{others[k]}"' for k in ("name", "phone", "pu_code"))))
    assert rows == [(2, {"name": "Amina Bello", "phone": "08031110001", "pu_code": K1})]


@pytest.mark.parametrize("header", ["Delimitation", "Polling Station"])
def test_a_code_column_with_another_name_is_still_refused(header):
    with pytest.raises(agent_lists.ImportFileError) as e:
        agent_lists.read_file(csv_file(("Amina Bello", "08031110001", K1), header=f"name,phone,{header}"))
    assert str(e.value).startswith("Missing column(s): pu_code.")


COORDINATORS = [
    ("DELIMITATION CODE (STATE-LGA-WARD-PU)", "AGENT NAME", "AGENT PHONE"),
    (K1, "Amina Bello", "08031110001"),  # two-digit state, zeros kept
    ("0" + K2, "Musa Garba", "08031110002"),  # three-digit state ("020-24-01-002")
    ("20-24-1-3", "Lost Zeros", "08031110003"),  # Excel stripped the zeros: never guessed
    (KN, "", ""),  # a polling unit with no agent yet
    ("020-24-01-003", "", ""),  # another, three-digit form
]


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_the_coordinators_sheet_as_it_comes(room, kind):
    if kind == "csv":
        content, name = "".join(",".join(r) + "\n" for r in COORDINATORS).encode(), "coordinators.csv"
    else:
        wb = Workbook()
        for r in COORDINATORS:
            wb.active.append(list(r))
        buf = io.BytesIO()
        wb.save(buf)
        content, name = buf.getvalue(), "coordinators.xlsx"
    c = room["c"]
    up = upload(c, [room["pres"]], room["kano"], content, name=name)
    assert up["status"] == "ready", up
    assert up["counts"]["rows"] == 3 and up["counts"]["new"] == 2 and up["counts"]["problems"] == 1
    # Codes with no name and no phone are said apart, never as problems.
    assert up["counts"]["no_agent"] == 2
    assert problems(c, up) == {4: "20-24-1-3 is not a PU code (e.g. 31-06-01-001)."}
    done = confirm(c, up)
    assert done["status"] == "confirmed"
    assert held(room["db"], room["pres"]) == {K1: "Amina Bello", K2: "Musa Garba"}


def test_a_pu_without_one_of_the_rows_elections_is_a_problem(room):
    c, db = room["c"], room["db"]
    # Leave Kano North senatorial district out of the Senate (e.g. INEC postponed it).
    from app.models.election import ElectionConstituency

    area_id = db.scalar(select(ElectionConstituency.id).where(
        ElectionConstituency.election_id == room["senate"].id,
        ElectionConstituency.senatorial_district_id == room["kano_north"].id))
    days.leave_out(db, room["senate"], area_id, "Postponed by INEC", actor_id=room["admin"].id)
    db.commit()
    up = upload(c, [room["pres"], room["senate"]], room["kano"], csv_file(
        ("North Agent", "08031230001", KN, ""), ("Central Agent", "08031230002", K1, "")))
    assert problems(c, up) == {2: f"{KN} has no Senate election on this day."} and up["counts"]["new"] == 1


# --- Conflicts, with the election --------------------------------------------------------------------------


@pytest.mark.parametrize("choice", ["replace", "cancel"])
def test_a_pu_with_another_agent_for_one_election_is_a_conflict_for_that_election(room, make_user, choice):
    c, db, pres, senate = room["c"], room["db"], room["pres"], room["senate"]
    holder = agent(room, make_user, "Senate Holder", "+2348031239999", pu=K1, elections=[senate])
    up = upload(c, [pres, senate], room["kano"], csv_file(("New Agent", "08031230001", K1, "")))
    [conflict] = conflicts(c, up)
    assert (conflict["type"], conflict["elections"], conflict["election_ids"]) == ("pu_taken", "Senate", [str(senate.id)])
    assert conflict["now"] == f"Senate Holder has {K1}" and conflict["in_file"] == f"New Agent (…0001) for {K1}"
    assert c.post(f"/api/v1/agent-lists/{up['id']}/confirm").status_code == 409  # every conflict needs a choice
    done = confirm(c, up, decisions={conflict["id"]: choice})
    assert held(db, pres) == {K1: "New Agent"}  # Presidential was free: applied either way
    if choice == "replace":
        assert held(db, senate) == {K1: "New Agent"} and done["outcome"]["replaced"] == 1
    else:
        assert held(db, senate) == {K1: "Senate Holder"}
    assert db.get(User, holder.id).is_active  # never deleted
    log = db.scalar(select(AuditLog).where(AuditLog.action == "agent_list.confirmed")).details["decisions"]
    assert log == [{"line": 2, "type": "pu_taken", "choice": choice, "pu_code": K1, "elections": "Senate",
                    "now": conflict["now"], "in_file": conflict["in_file"]}]


@pytest.mark.parametrize("choice", ["replace", "cancel"])
def test_move_here_takes_the_agents_other_elections_along(room, make_user, choice):
    c, db, pres, senate, reps = room["c"], room["db"], room["pres"], room["senate"], room["reps"]
    agent(room, make_user, "Amina Bello", "+2348031230001", pu=K1, elections=[pres, senate, reps])
    # At K2, House of Reps already has someone else: it cannot come along.
    agent(room, make_user, "Reps Holder", "+2348031230002", pu=K2, elections=[reps])
    up = upload(c, [pres], room["kano"], csv_file(("Amina Bello", "08031230001", K2, "")))
    [conflict] = conflicts(c, up)
    assert conflict["type"] == "phone_elsewhere" and conflict["elections"] == "Presidential"
    assert conflict["now"].startswith(f"Amina Bello (…0001) is the agent at {K1}")
    assert conflict["now"].endswith("for Presidential, Senate, House of Reps")
    assert conflict["note"] == (f"Move here: they leave {K1} for every election there (Presidential, Senate, "
                                "House of Reps); Senate comes with them; House of Reps ends (another agent has it here).")
    done = confirm(c, up, decisions={conflict["id"]: choice})
    if choice == "replace":
        assert (held(db, pres), held(db, senate), held(db, reps)) == (
            {K2: "Amina Bello"}, {K2: "Amina Bello"}, {K2: "Reps Holder"})
        assert done["outcome"]["moved"] == 1 and done["outcome"]["carried"] == 1
    else:
        assert held(db, pres) == held(db, senate) == {K1: "Amina Bello"}


@pytest.mark.parametrize("choice", ["replace", "cancel"])
def test_a_phone_with_a_different_name_is_a_conflict(room, make_user, choice):
    c, db = room["c"], room["db"]
    a = agent(room, make_user, "Amina Bello", "+2348031230001", pu=K1, elections=[room["pres"]])
    up = upload(c, [room["pres"]], room["kano"], csv_file(("Amina B. Yusuf", "08031230001", K1, "")))
    [conflict] = conflicts(c, up)
    assert conflict["type"] == "name_differs" and conflict["elections"] == "Presidential"
    assert (conflict["now"], conflict["in_file"]) == ("…0001 is registered as Amina Bello", "…0001 is Amina B. Yusuf")
    confirm(c, up, decisions={conflict["id"]: choice})
    db.expire_all()
    assert db.get(User, a.id).full_name == ("Amina B. Yusuf" if choice == "replace" else "Amina Bello")


def test_replace_all_and_cancel_all(room, make_user):
    c, db, pres = room["c"], room["db"], room["pres"]
    agent(room, make_user, "Holder One", "+2348031239001", pu=K1, elections=[pres])
    agent(room, make_user, "Holder Two", "+2348031239002", pu=K2, elections=[pres])
    up = upload(c, [pres], room["kano"], csv_file(("New One", "08031230001", K1, ""), ("New Two", "08031230002", K2, "")))
    assert up["undecided"] == 2
    r = c.put(f"/api/v1/agent-lists/{up['id']}/decisions", json={"all": "cancel"}).json()
    assert (r["decided"], r["undecided"]) == (2, 0)
    confirm(c, up, all="replace")
    assert held(db, pres) == {K1: "New One", K2: "New Two"}


def test_the_same_person_on_another_day_or_election_is_not_a_conflict(room, make_user):
    c, db = room["c"], room["db"]
    agent(room, make_user, "Amina Bello", "+2348031230001", pu=K2, elections=[room["gov"]])
    agent(room, make_user, "Bala Musa", "+2348031230002", pu=K1, elections=[room["senate"]])
    up = upload(c, [room["pres"]], room["kano"], csv_file(("Amina Bello", "08031230001", K1, ""),
                                                          ("Bala Musa", "08031230002", K1, "x")))
    # Bala at K1 for Senate, now also Presidential at K1: same PU, no conflict; Amina is on day 2 elsewhere.
    assert problems(c, up) == {3: f"{K1} is also on line 2 for Presidential."}
    up = upload(c, [room["pres"]], room["kano"], csv_file(("Bala Musa", "08031230002", K1, "")))
    assert up["counts"]["conflicts"] == 0 and up["counts"]["new"] == 1 and up["counts"]["new_people"] == 0
    confirm(c, up)
    assert held(db, room["pres"]) == held(db, room["senate"]) == {K1: "Bala Musa"}


def test_a_row_that_changed_since_the_review_is_skipped(room, make_user):
    c, db = room["c"], room["db"]
    up = upload(c, [room["pres"]], room["kano"], csv_file(("Amina Bello", "08031230001", K1, "")))
    agent(room, make_user, "Someone Else", "+2348031239999", pu=K1, elections=[room["pres"]])
    done = confirm(c, up)
    assert done["outcome"]["changed_since_review"] == 1 and done["outcome"]["added"] == 0
    assert held(db, room["pres"]) == {K1: "Someone Else"}


# --- Re-uploads, expiry, template, scope -----------------------------------------------------------------------


def test_uploading_the_same_file_again_changes_nothing(room):
    c, db = room["c"], room["db"]
    two = [room["pres"], room["senate"]]
    content = csv_file(("Amina Bello", "08031230001", K1, ""), ("Bala Musa", "08031230002", K2, ""))
    confirm(c, upload(c, two, room["kano"], content))
    before = set(db.scalars(select(AgentAssignment.id).where(AgentAssignment.ended_at.is_(None))))
    again = upload(c, two, room["kano"], content)
    assert again["counts"]["unchanged"] == 2 and again["counts"]["new"] == 0 and again["counts"]["conflicts"] == 0
    done = confirm(c, again)
    assert done["outcome"]["added"] == 0 and done["outcome"]["unchanged"] == 2
    db.expire_all()
    assert set(db.scalars(select(AgentAssignment.id).where(AgentAssignment.ended_at.is_(None)))) == before
    first = upload(c, two, room["kano"], content + b"Chidi Obi,08031230003,,\n", read=False)
    second = upload(c, two, room["kano"], content + b"Chidi Obi,08031230003,,\n", read=False)
    assert first["id"] == second["id"]
    # The same file for other elections is another list.
    third = upload(c, [room["pres"]], room["kano"], content + b"Chidi Obi,08031230003,,\n", read=False)
    assert third["id"] != first["id"]


def test_a_review_expires_after_24_hours_and_can_be_abandoned(room):
    c = room["c"]
    up = upload(c, [room["pres"]], room["kano"], csv_file(("Amina Bello", "08031230001", K1, "")))
    room["db"].execute(text("UPDATE agent_list_uploads SET expires_at = now() - interval '1 minute'"))
    room["db"].commit()
    got = c.get(f"/api/v1/agent-lists/{up['id']}").json()
    assert got["status"] == "abandoned" and got["error"] == "Not confirmed within 24 hours."
    assert c.post(f"/api/v1/agent-lists/{up['id']}/confirm").status_code == 409
    other = upload(c, [room["pres"]], room["kano"], csv_file(("Bala Musa", "08031230002", K2, "")))
    assert c.post(f"/api/v1/agent-lists/{other['id']}/abandon").json()["status"] == "abandoned"
    assert held(room["db"], room["pres"]) == {}


def test_the_template_lists_the_areas_pus_with_the_agent_per_election(room, make_user):
    c = room["c"]
    pres, senate = room["pres"], room["senate"]
    agent(room, make_user, "Both Elections", "+2348031230001", pu=K1, elections=[pres, senate])
    agent(room, make_user, "Senate Only", "+2348031230002", pu=K2, elections=[senate])
    r = c.get(f"/api/v1/agent-lists/template?day={room['day1'].id}&elections={pres.id},{senate.id}"
              f"&level=state&area={room['kano'].id}")
    assert r.status_code == 200 and "agents-presidential-senate-kano-2027-01-16.xlsx" in r.headers["content-disposition"]
    rows = list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
    assert rows[0] == ("name", "phone", "pu_code", "elections", "notes", "pu_name", "ward", "lga")
    got = [(x[0], x[2], x[3]) for x in rows[1:]]
    assert got == [(None, KN, "Presidential; Senate"), ("Both Elections", K1, "Presidential; Senate"),
                   (None, K2, "Presidential"), ("Senate Only", K2, "Senate"), (None, K3, "Presidential; Senate")]
    # Uploaded back as it is: nothing changes.
    up = upload(c, [pres, senate], room["kano"], r.content, name="t.xlsx")
    assert (up["counts"]["unchanged"], up["counts"]["new"], up["counts"]["problems"]) == (2, 0, 0)


def test_coordinators_cannot_upload_or_download_lists(room, make_user, client_as):
    lga = room["db"].scalar(select(LGA).where(LGA.name == "KANO MUNICIPAL"))
    coord = client_as(make_user("coordinator", email="coord@example.com", scope_lga_id=lga.id))
    upload(coord, [room["pres"]], room["kano"], csv_file(), status=403)
    assert coord.get(f"/api/v1/agent-lists/template?day={room['day1'].id}&elections={room['pres'].id}"
                     f"&level=state&area={room['kano'].id}").status_code == 403
    assert coord.get("/api/v1/agent-coverage/download.csv").status_code == 403


# --- The agent: only their elections; one check-in a day --------------------------------------------------------


def arrive(client, code):
    return client.post("/api/v1/me/check-in", json={
        "idempotency_key": str(uuid.uuid4()), "pu_code": code, "pressed_at": now_utc().isoformat()})


def photo(client, election, code):
    return client.post("/api/v1/me/photos", json={
        "election_id": str(election.id), "client_id": str(uuid.uuid4()), "pu_code": code, "sha256": "a" * 64,
        "size": 1000, "content_type": "image/jpeg", "captured_at": now_utc().isoformat()})


def test_an_agent_gets_only_their_elections_forms_and_may_send_only_for_them(room, make_user, client_as):
    pres, senate, reps = room["pres"], room["senate"], room["reps"]
    one = client_as(agent(room, make_user, "Senate Only", "+2348031230001", pu=K1, elections=[senate]))
    three = client_as(agent(room, make_user, "All Three", "+2348031230002", pu=K2, elections=[pres, senate, reps]))
    nobody = client_as(agent(room, make_user, "Not Listed", "+2348031230003"))
    _open_now(room["db"], room["day1"])
    day = one.get("/api/v1/me/election-day").json()
    assert [(e["type"], e["short_label"], e["area_name"]) for e in day["elections"]] == [
        ("senate", "Senate", "KANO CENTRAL")]
    assert [e["short_label"] for e in three.get("/api/v1/me/election-day").json()["elections"]] == [
        "Presidential", "Senate", "House of Reps"]
    me = three.get("/api/v1/me/assignment").json()
    assert [(e["short_label"], e["area_name"]) for e in me["elections"]] == [
        ("Presidential", "Nigeria"), ("Senate", "KANO CENTRAL"), ("House of Reps", "KANO MUNICIPAL")]
    gone = nobody.get("/api/v1/me/election-day").json()
    assert gone["elections"] == [] and gone["message"] == (
        "You are not on the agent list for this election day. Call the situation room.")
    # Submissions: refused for an election they do not cover, even at their PU.
    r = photo(one, pres, K1)
    assert r.status_code == 403 and r.json()["detail"].startswith(f"You are not the {pres.name} agent at this polling unit")
    assert photo(one, senate, K1).status_code == 201
    assert one.get(f"/api/v1/me/election?election={pres.id}").json()["polling_unit"] is None
    assert one.get(f"/api/v1/me/election?election={senate.id}").json()["polling_unit"]["code"] == K1


def test_one_check_in_a_day_covers_all_the_agents_elections_and_each_agent_checks_in(room, make_user, client_as):
    db, pres, senate = room["db"], room["pres"], room["senate"]
    both = agent(room, make_user, "Both", "+2348031230001", pu=K1, elections=[pres, senate])
    reps = agent(room, make_user, "Reps Agent", "+2348031230002", pu=K1, elections=[room["reps"]])
    _open_now(db, room["day1"])
    cb, cr = client_as(both), client_as(reps)
    first = arrive(cb, K1)
    assert first.status_code == 201
    again = arrive(cb, K1)
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]
    assert arrive(cr, K1).status_code == 201  # another agent at the same PU checks in too
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(CheckIn)) == 2
    assert cb.get("/api/v1/me/election-day").json()["checked_in"] is True
    # Arrivals per election: each election's agent.
    c = room["c"]
    for e, arrived in ((pres, 1), (senate, 1), (room["reps"], 1)):
        s = c.get(f"/api/v1/check-ins/summary?election={e.id}").json()
        assert (s["totals"]["with_agent"], s["totals"]["arrived"]) == (1, arrived), (e.name, s["totals"])


def test_agents_screen_shows_arrival_and_never_called_is_its_own_count(room, make_user, client_as):
    """Audit B2 and B3: each agent's arrival ("Arrived 07:42" / "Not arrived")
    with the status taps; "Not reached" counts only agents who were called."""
    db, pres = room["db"], room["pres"]
    came = agent(room, make_user, "Came Early", "+2348031230001", pu=K1, elections=[pres])
    called = agent(room, make_user, "Called Once", "+2348031230002", pu=K2, elections=[pres])
    agent(room, make_user, "Never Rung", "+2348031230003", pu=K3, elections=[pres])
    _open_now(db, room["day1"])
    phone = client_as(came)
    assert arrive(phone, K1).status_code == 201
    r = phone.post("/api/v1/me/status-updates", json={
        "idempotency_key": str(uuid.uuid4()), "pu_code": K1, "kind": "accreditation_started",
        "pressed_at": now_utc().isoformat()})
    assert r.status_code == 201, r.text
    c = room["c"]
    assert c.post(f"/api/v1/agents/{called.id}/calls", params={"election": str(pres.id)}).status_code == 201
    got = c.get("/api/v1/agents", params={"election": str(pres.id), "limit": 100})
    assert got.status_code == 200, got.text
    rows = {a["full_name"]: a["arrival"] for a in got.json()["items"]}
    assert rows["Came Early"]["arrived_at"] and rows["Came Early"]["accreditation_started_at"]
    assert rows["Came Early"]["voting_started_at"] is None
    for name in ("Called Once", "Never Rung"):
        assert rows[name] == {"arrived_at": None, "accreditation_started_at": None, "voting_started_at": None}
    area = cov(c, pres)["area"]
    # The call has no outcome yet: called, not reached. The third was never called.
    assert (area["not_reached"], area["never_called"]) == (1, 2)


def test_assignment_at_capture_needs_the_election_with_the_same_grace_and_clock_rules(room, make_user):
    """Lists by election only narrowed the rule: holding the PU for another
    election of the day does not count; the same 24-hour grace after an
    assignment ends and the same 2-minute clock allowance."""
    assert (ENDED_ASSIGNMENT_GRACE, CLOCK_AHEAD_ALLOWANCE) == (timedelta(hours=24), timedelta(minutes=2))
    db, pres, senate, reps = room["db"], room["pres"], room["senate"], room["reps"]
    now = now_utc()
    a = agent(room, make_user, "Senate Agent", "+2348031230001", pu=K1, elections=[senate])
    agent(room, make_user, "Presidential Agent", "+2348031230002", pu=K1, elections=[pres])
    pu = room["pus"][K1].id

    def check(election, captured_at=now):
        return assignment_at_capture(db, a.id, pu, captured_at, election=election, now=now)

    assert check(senate) is not None and check(senate).ended is False
    assert check(pres) is None and check(reps) is None and check(room["gov"]) is None
    assert check(None) is None  # the day-less list is not theirs either
    with pytest.raises(CapturedInFuture):
        check(senate, now + timedelta(minutes=10))
    with pytest.raises(CapturedInFuture):
        check(pres, now + timedelta(minutes=10))
    assert check(senate, now + timedelta(seconds=60)) is not None
    row = db.scalar(select(AgentAssignment).where(AgentAssignment.agent_id == a.id))
    row.assigned_at, row.ended_at = now - timedelta(hours=10), now - timedelta(hours=1)
    db.commit()
    got = check(senate, now - timedelta(hours=2))
    assert got is not None and got.ended is True
    assert check(pres, now - timedelta(hours=2)) is None
    assert check(senate, now - timedelta(minutes=30)) is None  # captured after it ended
    row.assigned_at, row.ended_at = now - timedelta(hours=48), now - timedelta(hours=25)
    db.commit()
    assert check(senate, now - timedelta(hours=30)) is None


# --- The migration copy ---------------------------------------------------------------------------------------


def _migration():
    path = Path(__file__).parents[1] / "alembic" / "versions" / "7c4e9a1d3b5f_agent_lists_by_election.py"
    spec = importlib.util.spec_from_file_location("m7c4e", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_copies_each_day_row_to_each_election_that_covers_the_pu(room, make_user):
    db = room["db"]
    people = {code: agent(room, make_user, f"Agent {code}", f"+23480312300{i:02d}")
              for i, code in enumerate((K1, KN, KOGI, FCT))}
    # Per-day rows as migration 5b8d0f2a4c6e left them (no election).
    day_rows = []
    for d in (room["day1"], room["day2"]):
        for code, a in people.items():
            row = AgentAssignment(agent_id=a.id, polling_unit_id=room["pus"][code].id, election_day_id=d.id,
                                  assigned_by_id=room["admin"].id)
            db.add(row)
            day_rows.append(row)
    # A Senate agent already at Kano North: that copy is not made.
    holder = agent(room, make_user, "Senate Holder", "+2348031239999", pu=KN, elections=[room["senate"]])
    db.commit()
    copy = _migration().copy_to_elections
    with SessionLocal() as s:
        first = copy(s.connection())
        s.commit()
    by = {r["election"]: r for r in first}
    assert {k: (v["copied"], v["not_copied"]) for k, v in by.items()} == {
        room["pres"].name: (4, 0), room["senate"].name: (3, 1), room["reps"].name: (4, 0),
        room["gov"].name: (2, 0),  # Kano only: Kogi off-cycle, no FCT
        room["sha"].name: (3, 0),  # Kano and Kogi
    }
    with SessionLocal() as s:
        again = copy(s.connection())
        s.commit()
    assert all(r["copied"] == 0 for r in again)
    assert held(db, room["senate"])[KN] == "Senate Holder" and held(db, room["pres"])[KN] == f"Agent {KN}"
    assert held(db, room["sha"]) == {K1: f"Agent {K1}", KN: f"Agent {KN}", KOGI: f"Agent {KOGI}"}
    # The per-day rows stay as they were.
    db.expire_all()
    assert all(db.get(AgentAssignment, r.id).ended_at is None for r in day_rows)
    assert db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.action == "assignment.copied_to_election")) == 5
    assert holder.is_active


# --- 13,000 rows through the job ----------------------------------------------------------------------------


def test_a_13000_row_file_goes_through_the_job_with_progress(room):
    db = room["db"]
    lga_id = db.scalar(select(Ward.lga_id).join(PollingUnit).where(PollingUnit.full_code == K1))
    n = 13_000
    wards = [Ward(lga_id=lga_id, code=f"{50 + k}", name=f"SYNTHETIC WARD {k}") for k in range(n // 1000)]
    db.add_all(wards)
    db.flush()
    db.execute(insert(PollingUnit), [
        {"id": uuid.uuid4(), "ward_id": wards[i // 1000].id, "code": f"{i % 1000:03d}",
         "full_code": f"20-24-{50 + i // 1000:02d}-{i % 1000:03d}", "name": f"SYNTHETIC {i}", "is_active": True}
        for i in range(n)])
    db.commit()
    rows = [(f"Agent {i}", f"0803{i:07d}", f"20-24-{50 + i // 1000:02d}-{i % 1000:03d}", "") for i in range(n)]
    c = room["c"]
    up = upload(c, [room["pres"]], room["kano"], csv_file(*rows), read=False)
    assert up["status"] == "queued"
    # Reading room["pres"] above reopened this session's transaction; end it, or it
    # sits idle through both jobs and a slow link's idle-in-transaction timeout cuts it.
    db.rollback()
    run_jobs()
    up = c.get(f"/api/v1/agent-lists/{up['id']}").json()
    assert up["status"] == "ready" and up["counts"]["new"] == n and up["progress_done"] == n
    done = confirm(c, up)
    assert done["outcome"]["added"] == n and len(held(db, room["pres"])) == n


# --- The Agents screen: along each election's path ---------------------------------------------------------------


def cov(c, election, *within):
    q = "".join(f"&within={w}" for w in within)
    r = c.get(f"/api/v1/agent-coverage?election={election.id}{q}")
    assert r.status_code == 200, r.text
    return r.json()


def test_coverage_follows_each_elections_path_and_counts_its_own_agents(room, make_user):
    c, pres, senate, reps = room["c"], room["pres"], room["senate"], room["reps"]
    a = agent(room, make_user, "Both", "+2348031230001", pu=K1, elections=[pres, senate])
    a.pin_hash = "x"
    agent(room, make_user, "Reps Agent", "+2348031230002", pu=K1, elections=[reps])
    agent(room, make_user, "North Senate", "+2348031230003", pu=KN, elections=[senate])
    room["db"].commit()
    top = cov(c, senate)
    assert (top["level"], top["child_level"], top["election"]["short_label"]) == ("nigeria", "zone", "Senate")
    assert top["path"] == ["nigeria", "zone", "senatorial_district", "lga", "ward", "polling_unit"]
    assert top["area"]["with_agent"] == 2 and top["area"]["pin_issued"] == 1
    nw = next(z for z in top["children"] if z["name"] == "NORTH WEST")
    districts = cov(c, senate, f"zone:{nw['id']}")
    assert [(d["name"], d["state_name"], d["counts"]["with_agent"]) for d in districts["children"]] == [
        ("KANO CENTRAL", "KANO", 1), ("KANO NORTH", "KANO", 1)]
    central = next(d for d in districts["children"] if d["name"] == "KANO CENTRAL")
    lgas = cov(c, senate, f"zone:{nw['id']}", f"senatorial_district:{central['id']}")
    lga = lgas["children"][0]
    wards = cov(c, senate, f"zone:{nw['id']}", f"senatorial_district:{central['id']}", f"lga:{lga['id']}")
    ward = wards["children"][0]
    table = cov(c, senate, f"zone:{nw['id']}", f"senatorial_district:{central['id']}", f"lga:{lga['id']}",
                f"ward:{ward['id']}")
    assert table["child_level"] == "polling_unit"
    assert [(x["polling_unit"]["code"], x["agent"]["full_name"]) for x in table["agents"]] == [(K1, "Both")]
    assert [x["short_label"] for x in table["agents"][0]["agent"]["elections"]] == ["Presidential", "Senate"]
    # Everyone on the day's lists there: each person once, with their elections.
    assert sorted((x["agent"]["full_name"], tuple(e["short_label"] for e in x["agent"]["elections"]))
                  for x in table["day_agents"]) == [("Both", ("Presidential", "Senate")), ("Reps Agent", ("House of Reps",))]
    assert [p["code"] for p in table["no_agent"]] == [K2, K3]
    # House of Reps: zone > state > federal constituency.
    reps_top = cov(c, reps)
    assert reps_top["path"] == ["nigeria", "zone", "state", "federal_constituency", "lga", "ward", "polling_unit"]
    kano = cov(c, reps, f"zone:{nw['id']}", f"state:{room['kano'].id}")
    assert kano["child_level"] == "federal_constituency"
    assert {f["name"]: f["counts"]["with_agent"] for f in kano["children"]} == {"BICHI": 0, "KANO MUNICIPAL": 1}
    # Governorship (day 2): no agents yet; the off-cycle states shown with no figures.
    gov = cov(c, room["gov"])
    assert gov["child_level"] == "state" and [s["name"] for s in gov["children"]] == ["KANO"]
    assert {m["name"] for m in gov["not_contested"]} >= {"KOGI"}
    assert room["c"].get(f"/api/v1/agents?election={senate.id}&assigned=true").json()["total"] == 2
    # Follow-up lists by area and election.
    names = c.get(f"/api/v1/agents?election={senate.id}&within=senatorial_district:{central['id']}"
                  "&assigned=true&call=never_called").json()["items"]
    assert [x["full_name"] for x in names] == ["Both"]


def test_coordinators_start_at_their_area_on_every_elections_path(room, make_user, client_as):
    lga = room["db"].scalar(select(LGA).where(LGA.name == "KANO MUNICIPAL"))
    coord = client_as(make_user("coordinator", email="coord@example.com", scope_lga_id=lga.id))
    got = cov(coord, room["senate"])
    # As on Results: the deepest area holding everything they may see (their
    # LGA has one ward here, so down to it).
    assert got["moved_home"] is True and [c["level"] for c in got["home"]] == [
        "zone", "senatorial_district", "lga", "ward"]
    assert got["area"]["polling_units"] == 3  # their LGA only
    sha = cov(coord, room["sha"])
    assert [c["level"] for c in sha["home"]] == ["state", "state_constituency", "ward"]
    assert sha["area"]["polling_units"] == 3


def test_setup_coverage_lists_pus_with_no_agent_for_the_election(room, make_user):
    agent(room, make_user, "Senate", "+2348031230001", pu=K1, elections=[room["senate"]])
    got = room["c"].get(f"/api/v1/agent-coverage/uncovered?election={room['senate'].id}"
                        f"&state={room['kano'].id}").json()
    assert got["total"] == 3 and got["state"]["polling_units"] == 4
    got = room["c"].get(f"/api/v1/agent-coverage/uncovered?election={room['pres'].id}&state={room['kano'].id}").json()
    assert got["total"] == 4
    csv_text = room["c"].get(f"/api/v1/agent-coverage/download.csv?election={room['senate'].id}"
                             f"&within=state:{room['kano'].id}").text
    assert csv_text.splitlines()[0].startswith("state,lga,ward,pu_code,pu_name,election,name")
    assert len(csv_text.splitlines()) == 2 and ",Senate,Senate," in csv_text


def test_an_unknown_upload_is_not_found(room):
    assert room["c"].get(f"/api/v1/agent-lists/{uuid.uuid4()}").status_code == 404


def test_uploads_are_refused_for_an_archived_election(room):
    room["sha"].archived_at = now_utc()
    room["db"].commit()
    r = upload(room["c"], [room["sha"]], room["kano"], b"", status=409)
    assert r["detail"] == f"{room['sha'].name} is archived."

