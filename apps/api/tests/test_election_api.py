"""Loading elections and reading the current one (needs TEST_DATABASE_URL)."""

import copy
import json
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.cli import main as cli_main
from app.models.agents import AuditLog
from app.models.election import Election, ElectionParty, PoliticalParty
from app.services.agents import assign
from app.services.elections import ElectionFileError, current_election, load_election

SAMPLE = json.loads(
    (Path(__file__).parent / "sample-data" / "test-election.json").read_text(encoding="utf-8")
)


def sample(**overrides) -> dict:
    raw = copy.deepcopy(SAMPLE)
    raw.update(overrides)
    return raw


def party_rows(db, election_id):
    return [
        (ep.party.party_code, ep.ballot_order, ep.is_tracked)
        for ep in db.scalars(
            select(ElectionParty)
            .where(ElectionParty.election_id == election_id)
            .order_by(ElectionParty.ballot_order)
        )
    ]


# --- Loading -----------------------------------------------------------------


def test_load_creates_the_election_in_ballot_order(db):
    result = load_election(db, sample(), actor_id=None)
    assert result.created and result.is_current and result.parties == 19
    # Tracked parties are reported in ballot order, not file order.
    assert result.tracked == ["ADC", "APC", "LP", "NDC", "PDP"]

    rows = party_rows(db, result.election_id)
    assert [code for code, _, _ in rows][:4] == ["A", "AA", "AAC", "ADC"]
    assert [order for _, order, _ in rows] == list(range(1, 20))
    assert {code for code, _, tracked in rows if tracked} == {"PDP", "APC", "ADC", "LP", "NDC"}

    election = db.get(Election, result.election_id)
    assert election.settings["sheet_title_keywords"] == ["GOVERNORSHIP"]
    entry = db.scalar(select(AuditLog).where(AuditLog.action == "election.loaded"))
    assert entry.details["created"] is True


def test_dry_run_writes_nothing(db):
    result = load_election(db, sample(), actor_id=None, dry_run=True)
    assert result.created and result.dry_run
    assert db.scalar(select(func.count()).select_from(Election)) == 0
    assert db.scalar(select(func.count()).select_from(PoliticalParty)) == 0
    assert db.scalar(select(func.count()).select_from(AuditLog)) == 0


def test_loading_again_updates_instead_of_duplicating(db):
    first = load_election(db, sample(), actor_id=None)
    second = load_election(db, sample(), actor_id=None)
    assert not second.created
    assert second.election_id == first.election_id
    assert db.scalar(select(func.count()).select_from(Election)) == 1
    assert db.scalar(select(func.count()).select_from(ElectionParty)) == 19
    assert db.scalar(select(func.count()).select_from(PoliticalParty)) == 19


def test_reload_can_reorder_add_remove_and_retrack(db):
    first = load_election(db, sample(), actor_id=None)
    raw = sample()
    parties = [p for p in raw["parties"] if p["code"] != "BP"]
    parties.reverse()
    parties.append({"code": "XP", "name": "Example Party"})
    raw["parties"] = parties
    raw["tracked"] = ["PDP", "APC"]
    raw["settings"]["lopsided_pct"] = 97

    result = load_election(db, raw, actor_id=None)
    assert result.parties_removed == ["BP"]
    assert result.parties_added == ["XP"]
    rows = party_rows(db, first.election_id)
    assert [code for code, _, _ in rows][:2] == ["ZLP", "YPP"]
    assert rows[-1] == ("XP", 19, False)
    assert {code for code, _, tracked in rows if tracked} == {"PDP", "APC"}
    # The party itself is kept (other elections may use it); only the link goes.
    assert db.scalar(select(PoliticalParty).where(PoliticalParty.party_code == "BP"))
    assert db.get(Election, first.election_id).settings["lopsided_pct"] == 97


def test_bad_file_changes_nothing(db):
    raw = sample(tracked=["PDP", "NOPE"])
    with pytest.raises(ElectionFileError):
        load_election(db, raw, actor_id=None)
    assert db.scalar(select(func.count()).select_from(Election)) == 0


def test_only_one_election_is_current(db):
    gov = load_election(db, sample(), actor_id=None)
    pres = load_election(
        db,
        sample(
            name="TEST Presidential 2027",
            election_type="PRESIDENTIAL",
            election_date="2027-01-16",
        ),
        actor_id=None,
    )
    assert pres.is_current
    assert db.get(Election, gov.election_id).is_current is False
    assert current_election(db).id == pres.election_id

    # Loading without make_current leaves the current one alone.
    load_election(db, sample(make_current=False), actor_id=None)
    db.expire_all()
    assert current_election(db).id == pres.election_id


def test_database_refuses_two_current_elections(db):
    load_election(db, sample(), actor_id=None)
    db.add(
        Election(
            name="Other", election_type="OTHER", election_date="2027-03-01", is_current=True
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_database_refuses_a_party_called_others(db):
    db.add(PoliticalParty(party_code="OTHERS", party_name="Others"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_cli_load_election(db, tmp_path, capsys):
    path = tmp_path / "election.json"
    path.write_text(json.dumps(sample()), encoding="utf-8")
    assert cli_main(["load-election", "--file", str(path), "--dry-run"]) == 0
    assert "Dry run: would create" in capsys.readouterr().out
    assert cli_main(["load-election", "--file", str(path)]) == 0
    assert "current election: yes" in capsys.readouterr().out

    path.write_text(json.dumps(sample(tracked=["NOPE"])), encoding="utf-8")
    assert cli_main(["load-election", "--file", str(path)]) == 1
    assert "not in the party list: NOPE" in capsys.readouterr().err


# --- API ---------------------------------------------------------------------


@pytest.fixture
def election(db):
    return load_election(db, sample(), actor_id=None)


def test_agent_gets_the_election_and_their_register_figure(db, geo, election, make_user, client_as):
    admin = make_user("admin", email="admin@example.com")
    agent = make_user("agent", phone="+2348030000011")
    assign(db, agent, geo["31-12-02-006"], actor_id=admin.id)
    db.commit()

    body = client_as(agent).get("/api/v1/me/election").json()
    assert body["name"] == "TEST Plateau Governorship 2027"
    assert [f["number"] for f in body["fields"]] == list(range(1, 9))
    assert body["fields"][1] == {"number": 2, "key": "accredited", "label": "Accredited voters"}
    assert [p["code"] for p in body["result_parties"]] == ["ADC", "APC", "LP", "NDC", "PDP", "OTHERS"]
    assert body["result_parties"][-1]["name"] == "All other parties"
    assert len(body["parties"]) == 19
    assert body["settings"]["turnout_low_pct"] == 10
    assert body["settings"]["photo_max_long_edge_px"] == 4000
    assert body["photo_content_types"] == ["image/jpeg"]
    assert body["polling_unit"]["code"] == "31-12-02-006"
    assert body["polling_unit"]["registered_voters"] == 812


def test_unassigned_agent_still_gets_the_election(geo, election, make_user, client_as):
    agent = make_user("agent", phone="+2348030000012")
    body = client_as(agent).get("/api/v1/me/election").json()
    assert body["polling_unit"] is None


def test_no_current_election_is_a_clear_404(db, make_user, client_as):
    load_election(db, sample(make_current=False), actor_id=None)
    agent = make_user("agent", phone="+2348030000013")
    response = client_as(agent).get("/api/v1/me/election")
    assert response.status_code == 404
    assert "No election is open yet" in response.json()["detail"]


def test_staff_read_the_current_election(geo, election, make_user, client_as):
    coordinator = make_user("coordinator", email="c@example.com", scope_lga_id=geo["31-12-02-006"].ward.lga_id)
    body = client_as(coordinator).get("/api/v1/elections/current").json()
    assert body["id"] == str(election.election_id)
    assert "polling_unit" not in body


def test_who_can_read_which(election, make_user, client_as, client):
    agent = make_user("agent", phone="+2348030000014")
    admin = make_user("admin", email="admin2@example.com")
    assert client_as(agent).get("/api/v1/elections/current").status_code == 403
    assert client_as(admin).get("/api/v1/me/election").status_code == 403
    assert client.get("/api/v1/me/election").status_code == 401
    assert client.get("/api/v1/elections/current").status_code == 401
