"""Archiving elections, making a day current from the command line, and the
double-form warning (needs a test database)."""

import json
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from openpyxl import Workbook
from sqlalchemy import func, select

from app.cli import main as cli_main
from app.models.agents import AgentAssignment, AuditLog
from app.models.election import Election, ElectionDay
from app.models.geography import PollingUnit, State
from app.models.results import Result, ResultStatus, ResultVersion
from app.services import election_days as days
from app.services import elections as election_service
from app.services import national_import as ni
from app.services.agents import assign
from app.services.elections import agent_elections_now, current_election, load_election

LAGOS = ZoneInfo("Africa/Lagos")
SAMPLE = json.loads((Path(__file__).parent / "sample-data" / "test-election.json").read_text(encoding="utf-8"))
PARTIES = [("PDP", "Peoples Democratic Party"), ("APC", "All Progressives Congress")]
NC, NW = "NORTH CENTRAL", "NORTH WEST"
ROWS = [
    ["PLATEAU", "PLATEAU NORTH", "JOS SOUTH/JOS EAST", "JOS SOUTH", "JOS SOUTH", "BUKURU", "PU J1", "31-06-01-001", NC],
    ["PLATEAU", "PLATEAU NORTH", "JOS SOUTH/JOS EAST", "JOS SOUTH", "JOS SOUTH", "GYEL", "PU J2", "31-06-02-001", NC],
    ["KANO", "KANO CENTRAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "CHEDI", "PU K1", "20-24-01-001", NW],
]


def at(d: str, hour: int = 10) -> datetime:
    return datetime.fromisoformat(f"{d}T{hour:02d}:00").replace(tzinfo=LAGOS)


@pytest.fixture
def land(db, tmp_path, make_user, client_as):
    wb = Workbook()
    ws = wb.active
    ws.title = ni.SHEET
    ws.append(list(ni.COLUMNS))
    for r in ROWS:
        ws.append(r)
    wb.save(tmp_path / "geo.xlsx")
    rows, _ = ni.read_workbook(tmp_path / "geo.xlsx")
    ni.import_national(db, ni.plan_rows(rows), dry_run=False, progress=lambda m: None)
    # "TEST Plateau Governorship 2027": no day, dated Sat 6 Feb 2027, current, given Plateau.
    rehearsal = db.get(Election, load_election(db, SAMPLE, actor_id=None).election_id)
    days.give_state(db, rehearsal, db.scalar(select(State).where(State.code == "31")), actor_id=None)
    days.seed_2027(db, PARTIES, dry_run=False)
    pus = {pu.full_code: pu for pu in db.scalars(select(PollingUnit))}
    admin = make_user("admin", email="admin@example.com")
    from app.models.geography import LGA

    coord = make_user("coordinator", email="coord@example.com",
                      scope_lga_id=db.scalar(select(LGA.id).join(State).where(State.code == "31")))
    agent = make_user("agent", phone="+2348030002001", full_name="Plateau Agent")
    assign(db, agent, pus["31-06-01-001"], actor_id=admin.id)
    db.commit()
    by = {e.name: e for e in db.scalars(select(Election))}
    return {"pus": pus, "e": by, "rehearsal": rehearsal, "admin": client_as(admin), "coord": client_as(coord),
            "agent": client_as(agent), "agent_user": agent}


def names(elections) -> list[str]:
    return [e.name for e in elections]


def test_the_current_election_cannot_be_archived(db, land):
    reh = land["rehearsal"]
    assert reh.is_current
    r = land["admin"].post(f"/api/v1/elections/{reh.id}/archive")
    assert r.status_code == 409 and "current election can't be archived" in r.json()["detail"]
    assert cli_main(["archive-election", "--election", reh.name]) == 1
    db.expire_all()
    assert db.get(Election, reh.id).archived_at is None


def test_make_day_current_from_the_command_line(db, land, capsys):
    name = "Presidential & National Assembly"
    assert cli_main(["make-day-current", "--day", name, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "Current election: TEST Plateau Governorship 2027 -> Presidential 2027" in out and "Dry run" in out
    db.expire_all()
    assert current_election(db).name == "TEST Plateau Governorship 2027"
    assert cli_main(["make-day-current", "--day", name]) == 0
    db.expire_all()
    assert current_election(db).name == "Presidential 2027"
    assert db.scalar(select(ElectionDay.name).where(ElectionDay.is_current)) == name
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "election_day.made_current")) == 1
    assert cli_main(["make-day-current", "--day", "No such day"]) == 1


def test_archive_hides_from_pickers_keeps_everything_and_can_be_put_back(db, land):
    assert cli_main(["make-day-current", "--day", "Presidential & National Assembly"]) == 0
    reh = land["rehearsal"]
    # A result sent for the rehearsal before it was archived.
    now = datetime.now(timezone.utc)
    pu = land["pus"]["31-06-01-001"]
    asg = db.scalar(select(AgentAssignment).where(AgentAssignment.polling_unit_id == pu.id))
    res = Result(election_id=reh.id, polling_unit_id=pu.id)
    db.add(res)
    db.flush()
    v = ResultVersion(result_id=res.id, election_id=reh.id, version_number=1, idempotency_key=uuid.uuid4(),
                      request_sha256="0" * 64, submitted_by_id=land["agent_user"].id, assignment_id=asg.id,
                      on_ended_assignment=False, figures={"fields": {"valid": 10}, "parties": {"PDP": 10}},
                      captured_at=now, client_submitted_at=now, received_at=now, status=ResultStatus.CHECKED)
    db.add(v)
    db.flush()
    res.current_version_id = v.id
    db.commit()

    r = land["admin"].post(f"/api/v1/elections/{reh.id}/archive")
    assert r.status_code == 200 and r.json()["archived"] is True
    assert land["admin"].post(f"/api/v1/elections/{reh.id}/archive").status_code == 200  # again: no change
    shown = [e["name"] for d in land["admin"].get("/api/v1/results/days").json() for e in d["elections"]]
    assert reh.name not in shown and "Presidential 2027" in shown
    every = land["admin"].get("/api/v1/results/days", params={"archived": "true"}).json()
    tab = next(e for d in every for e in d["elections"] if e["name"] == reh.name)
    assert tab["archived"] is True
    # Opened directly, it still shows its result, marked archived.
    view = land["admin"].get(f"/api/v1/elections/{reh.id}/results").json()
    assert view["election"]["archived"] is True and view["area"]["reported"] == 1
    assert db.scalar(select(func.count()).select_from(ResultVersion).where(ResultVersion.election_id == reh.id)) == 1
    listed = {e["label"]: e for e in land["admin"].get("/api/v1/elections").json()}
    assert listed[reh.name]["archived"] is True and listed[reh.name]["day_id"] is None
    # Coordinators cannot archive.
    assert land["coord"].post(f"/api/v1/elections/{reh.id}/unarchive").status_code == 403
    # Put back.
    assert land["admin"].post(f"/api/v1/elections/{reh.id}/unarchive").json()["archived"] is False
    assert reh.name in [e["name"] for d in land["admin"].get("/api/v1/results/days").json() for e in d["elections"]]
    actions = list(db.scalars(select(AuditLog.action).where(AuditLog.action.like("election.%archived"))
                              .order_by(AuditLog.created_at)))
    assert actions == ["election.archived", "election.unarchived"]


def test_an_archived_election_gives_no_forms_and_refuses_check_ins_photos_and_results(db, land, monkeypatch):
    assert cli_main(["make-day-current", "--day", "Presidential & National Assembly"]) == 0
    reh, pu = land["rehearsal"], land["pus"]["31-06-01-001"]
    # A date with only the rehearsal (no day open): Fri 5 Feb 2027, its form shows...
    monkeypatch.setattr(reh, "election_date", date(2027, 2, 5))
    db.commit()
    assert names(agent_elections_now(db, pu.id, at("2027-02-05"))) == [reh.name]
    # ...until it is archived.
    assert cli_main(["archive-election", "--election", reh.name, "--dry-run"]) == 0
    db.expire_all()
    assert db.get(Election, reh.id).archived_at is None
    assert cli_main(["archive-election", "--election", reh.name]) == 0
    db.expire_all()
    assert agent_elections_now(db, pu.id, at("2027-02-05")) == []
    monkeypatch.setattr(election_service, "lagos_today", lambda now=None: date(2027, 2, 5))
    monkeypatch.setattr(days, "active_day", lambda db, now=None: None)
    day = land["agent"].get("/api/v1/me/election-day", params={"include": str(reh.id)}).json()
    assert day["elections"] == []
    arrive = land["agent"].post("/api/v1/me/check-in", json={
        "idempotency_key": str(uuid.uuid4()), "pu_code": "31-06-01-001",
        "pressed_at": datetime.now(timezone.utc).isoformat()})
    assert arrive.status_code == 409 and "archived" in arrive.json()["detail"]
    photo = land["agent"].post("/api/v1/me/photos", json={
        "election_id": str(reh.id), "client_id": str(uuid.uuid4()), "pu_code": "31-06-01-001", "sha256": "0" * 64,
        "size": 1000, "content_type": "image/jpeg", "captured_at": datetime.now(timezone.utc).isoformat()})
    assert photo.status_code == 409 and "archived" in photo.json()["detail"]
    # Put back: the form returns.
    assert cli_main(["archive-election", "--election", reh.name, "--undo"]) == 0
    db.expire_all()
    assert names(agent_elections_now(db, pu.id, at("2027-02-05"))) == [reh.name]


def test_an_archived_election_on_a_day_is_left_out_of_that_days_forms(db, land):
    pu = land["pus"]["31-06-01-001"]
    jan16 = at("2027-01-16")
    assert names(agent_elections_now(db, pu.id, jan16)) == ["Presidential 2027", "Senate 2027",
                                                            "House of Representatives 2027"]
    assert cli_main(["archive-election", "--election", "Senate 2027"]) == 0
    db.expire_all()
    assert names(agent_elections_now(db, pu.id, jan16)) == ["Presidential 2027", "House of Representatives 2027"]


def test_double_forms_are_warned_about_until_one_is_archived(db, land):
    assert cli_main(["make-day-current", "--day", "Presidential & National Assembly"]) == 0
    warn = land["admin"].get("/api/v1/elections/double-forms")
    assert warn.status_code == 200
    assert [(w["date"], w["type_label"], sorted([w["first"], w["second"]]), w["polling_units"]) for w in warn.json()] == [
        ("2027-02-06", "Governorship", ["Governorship 2027", "TEST Plateau Governorship 2027"], 2)]
    assert land["coord"].get("/api/v1/elections/double-forms").status_code == 403
    # On 6 Feb the agent's list shows the day's elections only, but the rehearsal still takes
    # photos and results from its date on: the room would count two governorship results.
    pu = land["pus"]["31-06-01-001"]
    assert names(agent_elections_now(db, pu.id, at("2027-02-06"))) == ["Governorship 2027", "State House of Assembly 2027"]
    assert cli_main(["archive-election", "--election", "TEST Plateau Governorship 2027"]) == 0
    assert land["admin"].get("/api/v1/elections/double-forms").json() == []
    assert names(agent_elections_now(db, pu.id, at("2027-02-06"))) == ["Governorship 2027", "State House of Assembly 2027"]
    assert land["admin"].get("/api/v1/elections/double-forms").status_code == 200
