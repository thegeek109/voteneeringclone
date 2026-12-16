"""Calls from the situation room to agents: scope, outcomes, follow-up
filters, the wrong-number flag, quick find, and the database guard."""

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.models.agents import AuditLog
from app.models.auth import User
from app.models.calls import AgentCall
from app.services.agents import assign
from app.services.elections import load_election

SAMPLE = json.loads((Path(__file__).parent / "sample-data" / "test-election.json").read_text(encoding="utf-8"))
MIKANG_PU = "31-12-02-006"  # Mikang LGA, Garkawa Central ward
MIKANG_OTHER_WARD_PU = "31-12-01-001"  # Mikang LGA, Garkawa North ward
JOS_PU = "31-05-01-001"  # Jos North LGA


def now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture
def room(db, geo, make_user, client_as):
    load_election(db, SAMPLE, actor_id=None)  # a current election (calls record it)
    admin = make_user("admin", email="admin@example.com", full_name="Ada Admin")
    agents = {}
    for i, (code, name) in enumerate([
        (MIKANG_PU, "Yakubu Danjuma"),
        (MIKANG_OTHER_WARD_PU, "Grace Lar"),
        (JOS_PU, "Musa Bello"),
    ]):
        agent = make_user("agent", phone=f"+23480300001{i}{i}", full_name=name)
        assign(db, agent, geo[code], actor_id=admin.id)
        agents[code] = agent
    db.commit()
    mikang = geo[MIKANG_PU].ward
    lga_coord = make_user("coordinator", email="lga@example.com", full_name="Lami Coordinator",
                          scope_lga_id=mikang.lga_id)
    ward_coord = make_user("coordinator", email="ward@example.com", full_name="Wale Coordinator",
                           scope_ward_id=mikang.id)
    legal = make_user("legal", email="legal@example.com", full_name="Lola Legal")
    return {
        "admin": admin, "agents": agents, "geo": geo,
        "as": client_as,
        "admin_c": client_as(admin), "lga_c": client_as(lga_coord), "ward_c": client_as(ward_coord),
        "legal_c": client_as(legal), "lga_coord": lga_coord,
    }


def start(client, agent):
    return client.post(f"/api/v1/agents/{agent.id}/calls")


def outcome(client, call_id, value, note=None):
    body = {"outcome": value, **({"note": note} if note is not None else {})}
    return client.post(f"/api/v1/calls/{call_id}/outcome", json=body)


def audits(db, action):
    db.expire_all()
    return list(db.scalars(select(AuditLog).where(AuditLog.action == action)))


def listed(client, **params):
    r = client.get("/api/v1/agents", params={"limit": 100, **params})
    assert r.status_code == 200, r.text
    return {a["full_name"]: a for a in r.json()["items"]}


# --- Calling and outcomes -----------------------------------------------------------------


def test_a_call_is_recorded_with_its_outcome_and_shown_as_the_last_call(db, room):
    agent = room["agents"][MIKANG_PU]
    r = start(room["admin_c"], agent)
    assert r.status_code == 201, r.text
    call = r.json()
    assert (call["outcome"], call["outcome_label"], call["pu_code"]) == (None, "No outcome recorded", MIKANG_PU)
    (started,) = audits(db, "call.started")
    assert started.details["polling_unit"] == MIKANG_PU and started.actor_id == room["admin"].id

    r = outcome(room["admin_c"], call["id"], "no_answer", note="  Rang twice,   no answer  ")
    assert r.status_code == 200, r.text
    assert (r.json()["outcome_label"], r.json()["note"]) == ("No answer", "Rang twice, no answer")
    (saved,) = audits(db, "call.outcome")
    assert saved.details == {"agent_id": str(agent.id), "outcome": "no_answer", "has_note": True}

    row = listed(room["admin_c"])["Yakubu Danjuma"]
    assert row["last_call"]["caller_name"] == "Ada Admin"
    assert row["last_call"]["outcome_label"] == "No answer"
    # Nothing from the phone, never a PIN.
    stored = db.get(AgentCall, uuid.UUID(call["id"]))
    assert stored.phone == agent.phone and stored.channel == "phone_link"
    assert stored.election_id is not None  # the current election at the time


def test_closing_without_an_outcome_leaves_no_outcome_recorded(db, room):
    call = start(room["admin_c"], room["agents"][MIKANG_PU]).json()
    row = listed(room["admin_c"])["Yakubu Danjuma"]
    assert row["last_call"]["id"] == call["id"]
    assert (row["last_call"]["outcome"], row["last_call"]["outcome_label"]) == (None, "No outcome recorded")


def test_an_outcome_is_saved_once_by_the_caller_only(db, room):
    call = start(room["lga_c"], room["agents"][MIKANG_PU]).json()
    assert outcome(room["admin_c"], call["id"], "reached").status_code == 403  # not the caller
    assert outcome(room["lga_c"], call["id"], "maybe").status_code == 422
    assert outcome(room["lga_c"], call["id"], "busy", note="x" * 281).status_code == 422
    assert outcome(room["lga_c"], call["id"], "busy", note="x" * 280).status_code == 200
    assert outcome(room["lga_c"], call["id"], "reached").status_code == 409  # already recorded
    assert len(audits(db, "call.outcome")) == 1


def test_the_database_keeps_calls_and_outcomes(db, room):
    call = start(room["admin_c"], room["agents"][MIKANG_PU]).json()
    outcome(room["admin_c"], call["id"], "reached")
    for sql in (
        "DELETE FROM agent_calls WHERE id = :id",
        "UPDATE agent_calls SET outcome = 'busy' WHERE id = :id",
        "UPDATE agent_calls SET started_at = now() - interval '1 day' WHERE id = :id",
    ):
        with pytest.raises(DBAPIError):
            db.execute(text(sql), {"id": call["id"]})
        db.rollback()


def test_a_deactivated_agent_cannot_be_called(db, room):
    agent = room["agents"][MIKANG_PU]
    room["admin_c"].patch(f"/api/v1/agents/{agent.id}", json={"is_active": False})
    assert start(room["admin_c"], agent).status_code == 409


# --- Scope ----------------------------------------------------------------------------------


def test_coordinators_call_only_agents_in_their_area(db, room):
    mikang, mikang_ward1, jos = (room["agents"][c] for c in (MIKANG_PU, MIKANG_OTHER_WARD_PU, JOS_PU))
    lga, ward = room["lga_c"], room["ward_c"]
    assert start(lga, mikang).status_code == 201
    assert start(lga, mikang_ward1).status_code == 201
    assert start(lga, jos).status_code == 404
    assert start(ward, mikang).status_code == 201
    assert start(ward, mikang_ward1).status_code == 404  # another ward of the same LGA
    # Nor seen: not listed, no history, no quick-find hit, no outcome on someone else's call.
    assert set(listed(ward)) == {"Yakubu Danjuma"}
    assert lga.get(f"/api/v1/agents/{jos.id}/calls").status_code == 404
    assert lga.get("/api/v1/agents/find", params={"q": "Musa"}).json() == []
    admin_call = start(room["admin_c"], jos).json()
    assert outcome(lga, admin_call["id"], "reached").status_code == 404


def test_the_legal_team_cannot_call_or_find_agents(db, room):
    legal, agent = room["legal_c"], room["agents"][MIKANG_PU]
    assert start(legal, agent).status_code == 403
    assert legal.get("/api/v1/agents/find", params={"q": "Yakubu"}).status_code == 403
    assert legal.get(f"/api/v1/agents/{agent.id}/calls").status_code == 403
    assert legal.get("/api/v1/agents").status_code == 403
    assert legal.get(f"/api/v1/polling-units/{MIKANG_PU}").status_code == 403
    assert audits(db, "call.started") == []


def test_agents_cannot_call(db, room):
    agent = room["agents"][MIKANG_PU]
    phone = room["as"](agent)
    assert start(phone, room["agents"][JOS_PU]).status_code == 403


# --- Follow-up filters -------------------------------------------------------------------------


def _past_call(db, agent, caller, minutes_ago, outcome_value, pu=None):
    at = now() - timedelta(minutes=minutes_ago)
    db.add(AgentCall(
        agent_id=agent.id, caller_id=caller.id, phone=agent.phone, started_at=at,
        polling_unit_id=pu.id if pu else None,
        outcome=outcome_value, outcome_at=at + timedelta(minutes=1) if outcome_value else None,
    ))
    db.commit()


def test_not_reached_in_2_hours_and_never_called(db, room, make_user, geo):
    admin = room["admin"]
    a, b, c = (room["agents"][code] for code in (MIKANG_PU, MIKANG_OTHER_WARD_PU, JOS_PU))
    d = make_user("agent", phone="+2348030009999", full_name="Dauda Gyang")
    assign(db, d, geo["31-12-01-002"], actor_id=admin.id)
    db.commit()
    _past_call(db, a, admin, 30, "reached")       # reached recently: done
    _past_call(db, b, admin, 180, "reached")      # reached 3 h ago: follow up
    _past_call(db, b, admin, 20, "no_answer")
    _past_call(db, d, admin, 10, None)            # called, no outcome: follow up
    # c (Musa Bello) was never called: "Never called", not "Not reached" (audit B3).
    assert set(listed(room["admin_c"], call="not_reached_2h")) == {"Grace Lar", "Dauda Gyang"}
    assert set(listed(room["admin_c"], call="never_called")) == {"Musa Bello"}
    # The filter keeps the coordinator's scope.
    assert set(listed(room["lga_c"], call="not_reached_2h")) == {"Grace Lar", "Dauda Gyang"}


def test_the_last_call_is_the_latest(db, room):
    a = room["agents"][MIKANG_PU]
    _past_call(db, a, room["admin"], 90, "busy")
    _past_call(db, a, room["admin"], 5, "switched_off")
    _past_call(db, a, room["admin"], 50, "reached")
    assert listed(room["admin_c"])["Yakubu Danjuma"]["last_call"]["outcome"] == "switched_off"


# --- Wrong number ------------------------------------------------------------------------------


def test_wrong_number_flags_the_agent_until_the_number_changes(db, room):
    agent = room["agents"][MIKANG_PU]
    call = start(room["lga_c"], agent).json()
    r = outcome(room["lga_c"], call["id"], "wrong_number")
    assert audits(db, "call.outcome")[0].details["phone_flag"] == "set"
    row = listed(room["admin_c"])["Yakubu Danjuma"]
    assert row["phone_may_be_wrong"] is True
    assert set(listed(room["admin_c"], call="wrong_number")) == {"Yakubu Danjuma"}
    pu = room["admin_c"].get(f"/api/v1/polling-units/{MIKANG_PU}").json()
    assert pu["agent"]["phone_may_be_wrong"] is True and pu["agent"]["last_call"]["outcome"] == "wrong_number"

    r = room["admin_c"].patch(f"/api/v1/agents/{agent.id}", json={"phone": "08039998877"})
    assert r.status_code == 200 and r.json()["phone_may_be_wrong"] is False
    update = audits(db, "agent.update")[-1]
    assert update.details["phone_flag"] == "cleared"
    assert listed(room["admin_c"], call="wrong_number") == {}


def test_wrong_number_is_cleared_by_a_reached_call(db, room):
    agent = room["agents"][MIKANG_PU]
    first = start(room["admin_c"], agent).json()
    outcome(room["admin_c"], first["id"], "wrong_number")
    second = start(room["ward_c"], agent).json()
    outcome(room["ward_c"], second["id"], "reached")
    db.expire_all()
    assert db.get(User, agent.id).phone_suspect_since is None
    assert audits(db, "call.outcome")[-1].details["phone_flag"] == "cleared"


def test_wrong_number_for_an_old_number_does_not_flag_the_new_one(db, room):
    agent = room["agents"][MIKANG_PU]
    call = start(room["admin_c"], agent).json()
    room["admin_c"].patch(f"/api/v1/agents/{agent.id}", json={"phone": "08039998866"})
    outcome(room["admin_c"], call["id"], "wrong_number")
    db.expire_all()
    assert db.get(User, agent.id).phone_suspect_since is None


# --- Quick find ----------------------------------------------------------------------------------


@pytest.mark.parametrize(("q", "who", "why"), [
    ("yakubu", "Yakubu Danjuma", "name"),
    ("Garkawa Central", "Yakubu Danjuma", "pu_name"),
    ("31-05-01-001", "Musa Bello", "pu_code"),
    ("031-05-01-001", "Musa Bello", "pu_code"),
    ("PHONE", "Grace Lar", "phone"),  # the last 4 digits of her number (filled in below)
])
def test_quick_find_by_name_pu_code_or_last_digits(db, room, q, who, why):
    if q == "PHONE":
        q = room["agents"][MIKANG_OTHER_WARD_PU].phone[-4:]
    found = room["admin_c"].get("/api/v1/agents/find", params={"q": q}).json()
    assert [(f["agent"]["full_name"], f["matched"]) for f in found][:1] == [(who, why)]
    first = found[0]["agent"]
    assert first["assignment"]["polling_unit"]["ward_name"] and first["assignment"]["polling_unit"]["lga_name"]


def test_quick_find_leaves_out_deactivated_agents_and_shows_the_last_call(db, room):
    a, jos = room["agents"][MIKANG_PU], room["agents"][JOS_PU]
    _past_call(db, a, room["admin"], 15, "busy")
    room["admin_c"].patch(f"/api/v1/agents/{jos.id}", json={"is_active": False})
    assert room["admin_c"].get("/api/v1/agents/find", params={"q": "Musa"}).json() == []
    hit = room["admin_c"].get("/api/v1/agents/find", params={"q": "Yakubu"}).json()[0]
    assert hit["agent"]["last_call"]["outcome_label"] == "Busy"


# --- PU page history -------------------------------------------------------------------------------


def test_pu_page_lists_the_latest_10_calls_about_the_pu(db, room):
    agent = room["agents"][MIKANG_PU]
    for i in range(12):
        _past_call(db, agent, room["admin"], 200 - i * 10, "no_answer" if i % 2 else None,
                   pu=room["geo"][MIKANG_PU])
    # A call about another PU is not listed here.
    _past_call(db, room["agents"][JOS_PU], room["admin"], 1, "reached", pu=room["geo"][JOS_PU])
    pu = room["admin_c"].get(f"/api/v1/polling-units/{MIKANG_PU}").json()
    assert len(pu["calls"]) == 10
    times = [c["started_at"] for c in pu["calls"]]
    assert times == sorted(times, reverse=True)
    assert {c["outcome_label"] for c in pu["calls"]} == {"No answer", "No outcome recorded"}
