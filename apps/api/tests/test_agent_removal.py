"""remove-agents (app.cli): deletes every agent with no history, with their
assignments, sessions and one-time codes, in one transaction with one audit
entry under the named super admin. Agents with history are kept (and can be
deactivated with the usual service); staff are never touched. A dry run
changes nothing. Needs a test database."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, text

from app import cli
from app.models.agents import AgentAssignment, AgentListUpload, AuditLog
from app.models.auth import AuthSession, OneTimeCode, OneTimeCodePurpose, User, UserRole
from app.models.collation import CoalitionAssignment
from app.services import agent_removal, coalition
from app.services.agents import assign
from test_agent_lists import K1, K2, K3, room  # noqa: F401
from test_coalition_agents import CHEDI, store_dir  # noqa: F401
from test_election_management import boss, populated_test_day  # noqa: F401

BOSS = "boss@example.com"


def table_counts(db) -> dict[str, int]:
    db.rollback()
    names = db.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")).all()
    return {t: db.scalar(text(f'SELECT count(*) FROM "{t}"')) for t in names}


@pytest.fixture
def staged(room, make_user, client_as, boss, store_dir):  # noqa: F811
    """Shaped like staging: dummy agents on both 2027 days (every election,
    the per-day copies), one on a ward, with sessions and a one-time code; plus
    a TEST day where a PU agent and a ward agent sent things (history)."""
    db = room["db"]
    hist = populated_test_day(room, make_user, client_as, boss)
    dummies = []
    for i, code in enumerate((K1, K2, K3)):
        a = make_user("agent", phone=f"+23480312700{i:02d}", full_name=f"Dummy Agent {i}")
        assign(db, a, room["pus"][code], elections=[room["pres"], room["senate"], room["reps"]],
               actor_id=room["admin"].id)
        assign(db, a, room["pus"][code], elections=[room["gov"], room["sha"]], actor_id=room["admin"].id)
        dummies.append(a)
    ward = make_user("agent", phone="+2348031270099", full_name="Dummy Ward", agent_type="ward")
    coalition.assign(db, ward, coalition.find_area(db, CHEDI, "ward"), room["day2"], actor_id=room["admin"].id)
    dummies.append(ward)
    # An older day-less row and copies of it, like staging's migrated rows.
    old = AgentAssignment(agent_id=dummies[0].id, polling_unit_id=room["pus"][K1].id)
    db.add(old)
    db.flush()
    copy = AgentAssignment(agent_id=dummies[0].id, polling_unit_id=room["pus"][K1].id,
                           election_day_id=room["day1"].id, copied_from_id=old.id, ended_at=datetime.now(timezone.utc))
    db.add(copy)
    db.flush()
    db.add(AgentAssignment(agent_id=dummies[0].id, polling_unit_id=room["pus"][K1].id,
                           election_day_id=room["day1"].id, election_id=room["pres"].id, copied_from_id=copy.id,
                           ended_at=datetime.now(timezone.utc)))
    db.add(OneTimeCode(user_id=dummies[1].id, purpose=OneTimeCodePurpose.SET_PIN, code_hash="x",
                       expires_at=datetime.now(timezone.utc) + timedelta(minutes=5)))
    db.commit()
    client_as(dummies[0])
    client_as(dummies[2])
    legal = make_user("legal", email="legal@example.com", full_name="Lara Legal")
    coord = make_user("coordinator", email="coord@example.com", full_name="Cory Coord",
                      scope_lga_id=room["pus"][K1].ward.lga_id)
    return {**room, "hist": hist, "dummies": dummies, "staff": [boss["user"], room["admin"], legal, coord]}


def run(*args: str) -> int:
    return cli.main(["remove-agents", "--actor-email", BOSS, *args])


def test_dry_run_prints_the_plan_and_changes_nothing(staged, capsys):
    db = staged["db"]
    before = table_counts(db)
    assert run() == 0
    out = capsys.readouterr().out
    assert "without history, to delete: 4" in out and "with history, kept: 2" in out
    assert "Test PU Agent" in out and "Test Ward Agent" in out and "Dry run: nothing was written" in out
    assert "+234" not in out  # phones only as their last four digits
    assert table_counts(db) == before


def test_removes_agents_without_history_and_nothing_else(staged, capsys):
    db = staged["db"]
    before = table_counts(db)
    dummy_ids = [a.id for a in staged["dummies"]]
    kept = {staged["hist"]["pu"].id, staged["hist"]["ward"].id}
    assert run("--confirm") == 0
    assert "removed 4 agents" in capsys.readouterr().out
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(User).where(User.id.in_(dummy_ids))) == 0
    assert set(db.scalars(select(User.id).where(User.role == UserRole.AGENT))) == kept
    for model, col in ((AgentAssignment, AgentAssignment.agent_id), (CoalitionAssignment, CoalitionAssignment.agent_id),
                       (AuthSession, AuthSession.user_id), (OneTimeCode, OneTimeCode.user_id)):
        assert db.scalar(select(func.count()).select_from(model).where(col.in_(dummy_ids))) == 0
    # The history agents keep everything: assignments, check-ins, results, sheets.
    assert db.scalar(select(func.count()).select_from(AgentAssignment).where(AgentAssignment.agent_id.in_(kept))) > 0
    after = table_counts(db)
    for t in ("elections", "election_days", "election_day_parties", "election_constituencies", "states", "lgas",
              "wards", "polling_units", "agent_check_ins", "agent_status_updates", "result_versions", "results",
              "evidence_photos", "collation_result_versions", "collation_photos", "political_parties"):
        assert after[t] == before[t], t
    assert after["users"] == before["users"] - 4
    staff = {u.id for u in staged["staff"]}
    assert set(db.scalars(select(User.id).where(User.role != UserRole.AGENT))) == staff
    entry = db.scalar(select(AuditLog).where(AuditLog.action == "agents.removed"))
    assert entry.actor_id == staged["staff"][0].id
    assert entry.details["agents_removed"] == 4 and entry.details["coalition_assignments_removed"] == 1
    assert entry.details["pu_assignments_removed"] == 3 * 5 + 3  # 5 elections each, plus the old copy chain
    assert entry.details["sessions_removed"] == 2 and entry.details["codes_removed"] == 1
    assert sorted(entry.details["skipped_with_history"]) == sorted(str(i) for i in kept)
    # Running it again finds nothing more to remove.
    assert run("--confirm") == 0
    assert "removed 0 agents" in capsys.readouterr().out


def test_skipped_agents_can_be_deactivated_and_unassigned(staged, capsys):
    db = staged["db"]
    assert run("--confirm", "--deactivate-skipped") == 0
    db.expire_all()
    agents = db.scalars(select(User).where(User.role == UserRole.AGENT)).all()
    assert len(agents) == 2 and not any(a.is_active for a in agents)
    assert db.scalar(select(func.count()).select_from(AgentAssignment).where(AgentAssignment.ended_at.is_(None))) == 0
    assert db.scalar(select(func.count()).select_from(CoalitionAssignment)
                     .where(CoalitionAssignment.ended_at.is_(None))) == 0
    assert db.scalar(select(func.count()).select_from(AuthSession).where(
        AuthSession.user_id.in_([a.id for a in agents]), AuthSession.revoked_at.is_(None))) == 0
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "agent.update")) == 2


def test_all_or_nothing(staged, monkeypatch, capsys):
    db = staged["db"]
    before = table_counts(db)
    real = agent_removal._delete

    def failing(session, sql, ids):
        if sql.startswith("DELETE FROM users"):
            raise agent_removal.AgentRemovalError("simulated failure")
        return real(session, sql, ids)

    monkeypatch.setattr(agent_removal, "_delete", failing)
    assert run("--confirm") == 1
    assert "simulated failure" in capsys.readouterr().err
    assert table_counts(db) == before


def test_only_an_active_super_admin_can_run_it(staged, capsys):
    db = staged["db"]
    before = table_counts(db)
    assert cli.main(["remove-agents", "--actor-email", "admin@example.com", "--confirm"]) == 1
    assert cli.main(["remove-agents", "--actor-email", "nobody@example.com", "--confirm"]) == 1
    assert "not an active super admin" in capsys.readouterr().err
    assert table_counts(db) == before


def test_refused_while_an_agent_list_is_being_confirmed(staged, capsys):
    db = staged["db"]
    db.add(AgentListUpload(election_day_id=staged["day2"].id, state_id=staged["kano"].id, filename="x.csv",
                           uploaded_by_id=staged["admin"].id, file_sha256="0" * 64, content=b"", status="confirming",
                           expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
    db.commit()
    before = table_counts(db)
    assert run("--confirm") == 1
    assert "being confirmed" in capsys.readouterr().err
    assert table_counts(db) == before


def test_an_agent_with_another_agents_copy_of_their_row_is_kept(staged):
    """A row of agent B copied from agent A's row counts as history for A."""
    db = staged["db"]
    a, b = staged["dummies"][1], staged["dummies"][2]
    src = db.scalar(select(AgentAssignment).where(AgentAssignment.agent_id == a.id).limit(1))
    db.add(AgentAssignment(agent_id=b.id, polling_unit_id=src.polling_unit_id, copied_from_id=src.id,
                           ended_at=datetime.now(timezone.utc)))
    db.commit()
    p = agent_removal.plan(db)
    db.rollback()
    assert a.id in {s.id for s in p.skipped}
    assert uuid.UUID(str(b.id)) in p.removable


def test_release_phones_frees_the_numbers_and_keeps_the_history(staged, capsys):
    """--release-phones: the kept agents' numbers become a unique placeholder
    (no valid number, no sign-in); a fresh list can then give a number to a
    new person, who gets a clean new account; the history stays put."""
    import json

    from app.core.phone import normalize_phone
    from app.models.checkins import CheckIn
    from app.models.results import ResultVersion
    from test_agent_lists import confirm, csv_file, upload

    db = staged["db"]
    old_pu, old_ward = staged["hist"]["pu"], staged["hist"]["ward"]
    old_numbers = {old_pu.id: old_pu.phone, old_ward.id: old_ward.phone}
    staff_before = {(u.id, u.email, u.role, u.is_active) for u in db.scalars(select(User).where(User.role != UserRole.AGENT))}
    assert run("--deactivate-skipped", "--release-phones") == 0
    out = capsys.readouterr().out
    assert "number ...0001 to be released" in out and "number ...0002 to be released" in out
    assert run("--confirm", "--deactivate-skipped", "--release-phones") == 0
    assert "released 2 phone numbers" in capsys.readouterr().out
    db.expire_all()
    kept = db.scalars(select(User).where(User.role == UserRole.AGENT)).all()
    phones = [a.phone for a in kept]
    assert len(set(phones)) == 2 and all(agent_removal.is_released(p) and len(p) <= 20 for p in phones)
    assert all(normalize_phone(p) is None for p in phones) and not any(a.is_active for a in kept)
    for number in old_numbers.values():
        assert db.scalar(select(func.count()).select_from(User).where(User.phone == number)) == 0
    # The placeholder never signs in.
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        for p in phones:
            assert c.post("/api/v1/auth/agent/login", json={"phone": p, "pin": "123456"}).status_code != 200
    entry = db.scalar(select(AuditLog).where(AuditLog.action == "agents.removed"))
    assert entry.details["phones_released"] == 2
    assert sorted(r["last4"] for r in entry.details["released"]) == ["0001", "0002"]
    text_ = json.dumps(entry.details)
    assert all(n not in text_ and n[4:] not in text_ for n in old_numbers.values())
    assert {(u.id, u.email, u.role, u.is_active) for u in db.scalars(select(User).where(User.role != UserRole.AGENT))} \
        == staff_before
    # A fresh list gives the old polling-unit agent's number to a new person.
    c = staged["c"]
    up = upload(c, [staged["gov"], staged["sha"]], staged["kano"],
                csv_file(["Real New Person", "0" + old_numbers[old_pu.id][4:], K2, ""]))
    assert up["counts"]["new"] == 1 and up["counts"]["problems"] == 0 and up["counts"]["conflicts"] == 0, up["counts"]
    assert confirm(c, up)["status"] == "confirmed"
    db.expire_all()
    new = db.scalar(select(User).where(User.phone == old_numbers[old_pu.id]))
    assert new is not None and new.id != old_pu.id and new.full_name == "Real New Person" and new.is_active
    assert db.scalar(select(func.count()).select_from(AgentAssignment).where(
        AgentAssignment.agent_id == new.id, AgentAssignment.ended_at.is_(None))) == 2
    for model, col in ((CheckIn, CheckIn.agent_id), (ResultVersion, ResultVersion.submitted_by_id),
                       (AuditLog, AuditLog.actor_id)):
        assert db.scalar(select(func.count()).select_from(model).where(col == new.id)) == 0
    # The history stays on the old account.
    assert db.scalar(select(func.count()).select_from(CheckIn).where(CheckIn.agent_id == old_pu.id)) == 1
    assert db.scalar(select(func.count()).select_from(ResultVersion).where(ResultVersion.submitted_by_id == old_pu.id)) == 1


def test_release_phones_needs_deactivate_skipped(staged, capsys):
    db = staged["db"]
    before = table_counts(db)
    assert run("--confirm", "--release-phones") == 1
    assert "needs --deactivate-skipped" in capsys.readouterr().err
    assert table_counts(db) == before
