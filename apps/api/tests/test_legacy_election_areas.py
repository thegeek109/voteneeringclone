"""Elections with no day (older rehearsals): with no area rows they cover every
polling unit, as before; given a state (give-election-state), they cover only
that state, for the agents' forms, submissions and the results screens
(needs a test database)."""

import json
from datetime import date
from pathlib import Path

import pytest
from openpyxl import Workbook
from sqlalchemy import func, select

from app.cli import main as cli_main
from app.models.agents import AuditLog
from app.models.election import ElectionConstituency, ElectionType
from app.models.geography import PollingUnit, State
from app.services import election_areas
from app.services import election_days as days
from app.services import elections as election_service
from app.services import national_import as ni
from app.services.agents import assign
from app.services.elections import load_election

SAMPLE = json.loads((Path(__file__).parent / "sample-data" / "test-election.json").read_text(encoding="utf-8"))
NC, NW = "NORTH CENTRAL", "NORTH WEST"
ROWS = [
    ["PLATEAU", "PLATEAU NORTH", "JOS SOUTH/JOS EAST", "JOS SOUTH", "JOS SOUTH", "BUKURU", "PU J1", "31-06-01-001", NC],
    ["PLATEAU", "PLATEAU NORTH", "JOS SOUTH/JOS EAST", "JOS SOUTH", "JOS SOUTH", "GYEL", "PU J2", "31-06-02-001", NC],
    ["KANO", "KANO CENTRAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "CHEDI", "PU K1", "20-24-01-001", NW],
]


@pytest.fixture
def land(db, tmp_path, make_user, client_as, monkeypatch):
    wb = Workbook()
    ws = wb.active
    ws.title = ni.SHEET
    ws.append(list(ni.COLUMNS))
    for r in ROWS:
        ws.append(r)
    wb.save(tmp_path / "geo.xlsx")
    rows, _ = ni.read_workbook(tmp_path / "geo.xlsx")
    ni.import_national(db, ni.plan_rows(rows), dry_run=False, progress=lambda m: None)
    from app.models.election import Election

    election = db.get(Election, load_election(db, SAMPLE, actor_id=None).election_id)  # no day: an older rehearsal
    db.commit()
    # Today is the rehearsal's date (Lagos).
    monkeypatch.setattr(election_service, "lagos_today", lambda now=None: date.fromisoformat(SAMPLE["election_date"]))
    pus = {pu.full_code: pu for pu in db.scalars(select(PollingUnit))}
    admin = make_user("admin", email="admin@example.com")
    plateau_agent = make_user("agent", phone="+2348030001001", full_name="Plateau Agent")
    kano_agent = make_user("agent", phone="+2348030001002", full_name="Kano Agent")
    assign(db, plateau_agent, pus["31-06-01-001"], actor_id=admin.id)
    assign(db, kano_agent, pus["20-24-01-001"], actor_id=admin.id)
    db.commit()
    return {"e": election, "pus": pus, "admin": admin, "plateau": client_as(plateau_agent),
            "kano": client_as(kano_agent), "admin_c": client_as(admin)}


def forms(client) -> list[str]:
    r = client.get("/api/v1/me/election-day")
    assert r.status_code == 200, r.text
    return [e["label"] for e in r.json()["elections"]]


def plateau(db) -> State:
    return db.scalar(select(State).where(State.code == "31"))


def nigeria_pus(db, land) -> int:
    return election_areas.areas_at(db, land["e"], land["admin"], "nigeria").polling_units


def test_without_areas_an_election_with_no_day_covers_every_polling_unit(db, land):
    e, pus = land["e"], land["pus"]
    assert all(days.covers(db, e, pu.id) for pu in pus.values())
    assert forms(land["plateau"]) == [e.name] and forms(land["kano"]) == [e.name]
    assert nigeria_pus(db, land) == 3


def test_given_plateau_it_covers_only_plateau(db, land):
    e, pus = land["e"], land["pus"]
    assert days.give_state(db, e, plateau(db), actor_id=None) is True
    db.commit()
    # The forms: unchanged for the Plateau agent; none for the Kano agent.
    assert forms(land["plateau"]) == [e.name]
    assert forms(land["kano"]) == []
    # Submissions: a Kano polling unit does not vote in it.
    assert days.covers(db, e, pus["31-06-01-001"].id) and days.covers(db, e, pus["31-06-02-001"].id)
    assert not days.covers(db, e, pus["20-24-01-001"].id)
    # Results and Overview count Plateau only.
    assert nigeria_pus(db, land) == 2
    top = land["admin_c"].get(f"/api/v1/elections/{e.id}/results").json()
    assert [c["name"] for c in top["children"]] == ["PLATEAU"] and top["area"]["polling_units"] == 2
    summary = land["admin_c"].get("/api/v1/results/summary", params={"election": str(e.id)})
    assert summary.status_code == 200, summary.text
    # Audited, and giving it again changes nothing.
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "election.state_given")) == 1
    assert days.give_state(db, e, plateau(db), actor_id=None) is False


def test_a_kano_agent_cannot_send_a_photo_for_the_plateau_rehearsal(db, land):
    days.give_state(db, land["e"], plateau(db), actor_id=None)
    db.commit()
    body = {"election_id": str(land["e"].id), "client_id": "6b0f1c55-1d3e-4c3b-9a66-0b7d3f1a2b01",
            "pu_code": "20-24-01-001", "sha256": "0" * 64, "size": 1000, "content_type": "image/jpeg",
            "captured_at": "2027-02-06T09:00:00Z"}
    r = land["kano"].post("/api/v1/me/photos", json=body)
    assert r.status_code == 422 and r.json()["detail"] == "Your polling unit does not vote in this election."


def test_an_election_with_a_day_is_refused(db, land):
    days.seed_2027(db, [("PDP", "Peoples Democratic Party"), ("APC", "All Progressives Congress")], dry_run=False)
    seeded = next(x for x in db.scalars(select(ElectionConstituency.election_id)) if x != land["e"].id)
    from app.models.election import Election

    with pytest.raises(days.ElectionDayError):
        days.give_state(db, db.get(Election, seeded), plateau(db), actor_id=None)


def test_the_command_dry_run_then_real(db, land, capsys):
    e = land["e"]
    count = lambda: db.scalar(select(func.count()).select_from(ElectionConstituency).where(  # noqa: E731
        ElectionConstituency.election_id == e.id))
    assert cli_main(["give-election-state", "--election", e.name, "--state", "31", "--dry-run"]) == 0
    assert "Would give TEST Plateau Governorship 2027 the state PLATEAU (31)" in capsys.readouterr().out
    db.expire_all()
    assert count() == 0
    assert cli_main(["give-election-state", "--election", str(e.id), "--state", "plateau"]) == 0
    db.expire_all()
    assert count() == 1
    assert cli_main(["give-election-state", "--election", e.name, "--state", "31"]) == 0
    assert "Already there" in capsys.readouterr().out
    assert cli_main(["give-election-state", "--election", "No such election", "--state", "31"]) == 1
    assert cli_main(["give-election-state", "--election", e.name, "--state", "99"]) == 1
    assert e.election_type == ElectionType.GUBERNATORIAL


def test_arrivals_count_only_the_polling_units_the_election_covers(db, land):
    e = land["e"]
    days.give_state(db, e, plateau(db), actor_id=None)
    db.commit()
    r = land["admin_c"].get("/api/v1/check-ins/summary", params={"election": str(e.id), "areas": "false"})
    assert r.status_code == 200, r.text
    body = r.json()
    # Plateau's two polling units, one with an agent; Kano's is not in this election.
    assert (body["totals"]["polling_units"], body["totals"]["with_agent"], body["totals"]["no_agent"]) == (2, 1, 1)
    assert body["lgas"] == [] and body["wards"] == []
    full = land["admin_c"].get("/api/v1/check-ins/summary", params={"election": str(e.id)}).json()
    assert [l["name"] for l in full["lgas"]] == ["JOS SOUTH"] and full["totals"] == body["totals"]
    missing = land["admin_c"].get("/api/v1/check-ins/not-arrived", params={"election": str(e.id)}).json()
    assert missing["count"] == 1 and [a["polling_unit"]["code"] for a in missing["agents"]] == ["31-06-01-001"]


def test_lgas_type_to_find_with_the_state(db, land):
    c = land["admin_c"]
    every = c.get("/api/v1/lgas").json()
    assert [(l["name"], l["state_name"]) for l in every] == [("KANO MUNICIPAL", "KANO"), ("JOS SOUTH", "PLATEAU")]
    assert [l["name"] for l in c.get("/api/v1/lgas", params={"q": "plat"}).json()] == ["JOS SOUTH"]  # by state
    assert [l["name"] for l in c.get("/api/v1/lgas", params={"q": "municipal"}).json()] == ["KANO MUNICIPAL"]
    found = c.get("/api/v1/lgas", params={"q": "o", "limit": 1}).json()
    assert len(found) == 1 and found[0]["polling_units"] >= 1
    assert c.get("/api/v1/lgas", params={"q": "o", "limit": 51}).status_code == 422
