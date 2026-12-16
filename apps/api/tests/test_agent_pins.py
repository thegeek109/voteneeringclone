"""Admins issue agent PINs (needs a test database).

The system makes every PIN; only admins and super admins issue one; it is in
one response only (not stored by browsers), stored as a hash, never in the
audit log or the server log; issuing ends the agent's sessions and lifts any
lock; SMS delivery is refused until a real provider is set up (eBulkSMS:
test_sms_ebulksms.py).
"""

import logging
import uuid
from collections import Counter

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core import security
from app.core.security import generate_pin, is_valid_pin
from app.models.agents import AuditLog
from app.models.auth import User
from app.models.geography import LGA, Ward
from app.services import pins as pin_service
from app.services import sms as sms_service
from app.services.agents import assign
from app.core.config import settings
from app.models.sms import SmsMessage


def run_jobs() -> int:
    from app.db.session import SessionLocal
    from app.services.photo_jobs import HANDLERS
    from app.worker import Worker

    return Worker(session_factory=SessionLocal, handlers=HANDLERS, context=object(), worker_id="t").drain()


def fresh() -> TestClient:
    from app.main import app

    return TestClient(app)


def login(phone: str, pin: str, client: TestClient | None = None):
    return (client or fresh()).post("/api/v1/auth/agent/login", json={"phone": phone, "pin": pin})


def reload(db, user: User) -> User:
    db.expire_all()
    return db.get(User, user.id)


def audit_rows(db, action: str) -> list[AuditLog]:
    db.expire_all()
    return db.scalars(select(AuditLog).where(AuditLog.action == action)).all()


@pytest.fixture
def people(db, geo, make_user, client_as):
    """An admin, a super admin, a Mikang coordinator and five agents: three in
    Mikang ward 02, one in ward 01, one in Jos North, plus one unassigned."""
    admin = make_user("admin", email="admin@example.com")
    superadmin = make_user("super_admin", email="super@example.com")
    mikang = db.scalar(select(LGA).where(LGA.code == "12"))
    coord = make_user("coordinator", email="coord@example.com", scope_lga_id=mikang.id)
    agents = {}
    for i, code in enumerate(["31-12-02-006", "31-12-02-007", "31-12-01-001", "31-05-01-001"]):
        agent = make_user("agent", phone=f"+23480300001{i:02d}", full_name=f"Agent {code}")
        assign(db, agent, geo[code], actor_id=admin.id)
        agents[code] = agent
    agents["none"] = make_user("agent", phone="+2348030000199", full_name="Agent unassigned")
    db.commit()
    return {"admin": client_as(admin), "super": client_as(superadmin),
            "coord": client_as(coord), "agents": agents, "geo": geo}


def issue(c, agent, deliver="show"):
    return c.post(f"/api/v1/agents/{agent.id}/pin", json={"deliver": deliver})


# --- Generation --------------------------------------------------------------------------


def test_pins_are_random_six_digits_and_never_weak():
    pins = [generate_pin() for _ in range(5000)]
    assert all(len(p) == 6 and p.isdigit() and is_valid_pin(p) for p in pins)
    # 5,000 draws from ~10^6 PINs repeat about 12.5 times on average (birthday
    # problem); 20+ happens in ~2% of runs, which made "> 4980" fail at random.
    # 50+ repeats has odds below 10^-14 for a sound generator, while one drawing
    # from 10^5 values or fewer would repeat 125+ times.
    assert len(set(pins)) > 4950
    digits = Counter("".join(pins))
    assert set(digits) == set("0123456789")
    assert max(digits.values()) < 1.15 * min(digits.values())  # roughly even


def test_exactly_the_weak_pins_are_refused():
    # Every one of the 10^6 six-digit PINs: refused are the 10 repeated-digit
    # ones and the 10 straight runs, nothing else. generate_pin draws again
    # until a PIN is accepted, so it can only return accepted ones.
    refused = {f"{n:06d}" for n in range(1_000_000) if not is_valid_pin(f"{n:06d}")}
    repeated = {d * 6 for d in "0123456789"}
    runs = {"0123456789"[i:i + 6] for i in range(5)} | {"9876543210"[i:i + 6] for i in range(5)}
    assert refused == repeated | runs


def test_a_weak_draw_is_thrown_away(monkeypatch):
    draws = iter(["111111", "123456", "654321", "482613"])
    monkeypatch.setattr(security, "new_numeric_code", lambda digits=6: next(draws))
    assert generate_pin() == "482613"


# --- One agent ---------------------------------------------------------------------------


def test_admin_issues_a_pin_shown_once_and_the_agent_signs_in(db, people, caplog):
    caplog.set_level(logging.DEBUG)
    agent = people["agents"]["31-12-02-006"]
    r = issue(people["admin"], agent)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    pin = body["pin"]
    assert (body["agent_id"], body["deliver"]) == (str(agent.id), "show")
    assert len(pin) == 6 and is_valid_pin(pin)

    a = reload(db, agent)
    assert a.pin_hash and pin not in a.pin_hash and security.verify_secret(a.pin_hash, pin)
    assert a.pin_set_at is not None

    phone_client = fresh()
    assert login(a.phone, pin, phone_client).status_code == 200

    # Nowhere else: not in later responses, the audit log or the server log.
    later = [
        people["admin"].get(f"/api/v1/agents/{agent.id}"),
        people["admin"].get("/api/v1/agents?limit=500"),
        people["coord"].get(f"/api/v1/agents/{agent.id}"),
        phone_client.get("/api/v1/auth/me"),
    ]
    for response in later:
        assert response.status_code == 200
        assert pin not in response.text
    detail = later[0].json()
    assert detail["has_pin"] is True and detail["pin_set_at"] is not None
    assert "pin" not in detail
    [row] = audit_rows(db, "agent.pin_issued")
    assert row.details == {"deliver": "show"} and row.entity_id == str(agent.id)
    db.expire_all()
    assert not any(pin in str(x.details) for x in db.scalars(select(AuditLog)))
    assert pin not in caplog.text


def test_super_admin_may_issue_coordinators_and_agents_may_not(db, people, client_as):
    agent = people["agents"]["31-12-02-006"]
    assert issue(people["super"], agent).status_code == 200
    before = reload(db, agent).pin_hash
    r = issue(people["coord"], agent)
    assert r.status_code == 403 and "pin" not in r.json()
    me = client_as(reload(db, agent))
    assert issue(me, agent).status_code == 403
    r = me.post("/api/v1/agents/pins", json={"agent_ids": [str(agent.id)]})
    assert r.status_code == 403
    assert reload(db, agent).pin_hash == before


def test_a_new_pin_replaces_the_old_one_and_ends_every_session(db, people, client_as):
    agent = people["agents"]["31-12-02-006"]
    first = issue(people["admin"], agent).json()["pin"]
    phone = fresh()
    assert login(agent.phone, first, phone).status_code == 200
    other = client_as(reload(db, agent))
    second = issue(people["admin"], agent).json()["pin"]
    assert phone.get("/api/v1/auth/me").status_code == 401
    assert other.get("/api/v1/auth/me").status_code == 401
    if second != first:
        assert login(agent.phone, first).status_code == 401
    assert login(agent.phone, second).status_code == 200


def test_issuing_a_pin_lifts_a_lock_and_the_list_shows_it(db, people):
    agent = people["agents"]["31-12-02-006"]
    pin = issue(people["admin"], agent).json()["pin"]
    wrong = "000000" if pin != "000000" else "111112"
    for _ in range(5):
        login(agent.phone, wrong)
    row = people["admin"].get(f"/api/v1/agents/{agent.id}").json()
    assert row["locked"] is True and row["locked_until"] is not None
    # Unlock (admin) clears it; so does a new PIN.
    assert people["coord"].post(f"/api/v1/agents/{agent.id}/unlock").status_code == 403
    assert people["admin"].post(f"/api/v1/agents/{agent.id}/unlock").status_code == 204
    assert people["admin"].get(f"/api/v1/agents/{agent.id}").json()["locked"] is False
    for _ in range(5):
        login(agent.phone, wrong)
    new = issue(people["admin"], agent).json()["pin"]
    assert people["admin"].get(f"/api/v1/agents/{agent.id}").json()["locked"] is False
    assert login(agent.phone, new).status_code == 200


def test_sms_is_refused_until_a_provider_is_set_up_and_changes_nothing(db, people, client_as, sms):
    agent = people["agents"]["31-12-02-006"]
    pin = issue(people["admin"], agent).json()["pin"]
    signed_in = client_as(reload(db, agent))
    before = reload(db, agent).pin_hash
    r = issue(people["admin"], agent, "sms")
    assert r.status_code == 409
    assert r.json()["detail"] == (
        "SMS sending is not set up yet. Show the PIN and share it yourself.")
    assert reload(db, agent).pin_hash == before
    assert signed_in.get("/api/v1/auth/me").status_code == 200
    assert len(audit_rows(db, "agent.pin_issued")) == 1  # only the "show" one
    assert sms.sent == []  # never written to the console log either
    assert login(agent.phone, pin).status_code == 200


def test_sms_delivery_is_queued_and_the_pin_takes_effect_when_sent(db, people, monkeypatch):
    # The full eBulkSMS behaviour is in test_sms_ebulksms.py; this is the adapter seam.
    class RealSender:
        can_deliver = True

        def __init__(self):
            self.sent = []

        def send(self, phone, message, msgid=None):
            self.sent.append((phone, message))
            return sms_service.SendResult("SUCCESS")

    sender = RealSender()
    monkeypatch.setattr(sms_service, "_sender", sender)
    monkeypatch.setattr(settings, "sms_min_interval_ms", 0)
    agent = people["agents"]["31-12-02-006"]
    r = issue(people["admin"], agent, "sms")
    assert r.status_code == 200
    assert r.json()["pin"] is None and r.json()["deliver"] == "sms"
    assert r.json()["sms"]["status"] == "queued"
    assert reload(db, agent).pin_hash is None  # not until it is sent
    run_jobs()
    [(phone, message)] = sender.sent
    assert phone == agent.phone
    pin = message.split("PIN is ")[1][:6]
    assert pin not in r.text
    assert login(agent.phone, pin).status_code == 200


def test_a_failed_sms_changes_nothing(db, people, monkeypatch):
    class BrokenSender:
        can_deliver = True

        def send(self, phone, message, msgid=None):
            raise ConnectionError("provider down")

    monkeypatch.setattr(sms_service, "_sender", BrokenSender())
    agent = people["agents"]["31-12-02-006"]
    r = issue(people["admin"], agent, "sms")
    assert r.status_code == 200
    run_jobs()
    assert reload(db, agent).pin_hash is None
    db.expire_all()
    [m] = db.scalars(select(SmsMessage)).all()
    assert m.status == "queued" and m.reason.startswith("Trying again")


def test_unknown_and_deactivated_agents(db, people):
    assert people["admin"].post(f"/api/v1/agents/{uuid.uuid4()}/pin", json={}).status_code == 404
    agent = people["agents"]["31-12-02-006"]
    people["admin"].patch(f"/api/v1/agents/{agent.id}", json={"is_active": False})
    r = issue(people["admin"], agent)
    assert r.status_code == 409 and set(r.json()) == {"detail"}


# --- Many agents -----------------------------------------------------------------------


def _ward(db, lga_code, ward_code):
    return db.scalar(select(Ward).join(LGA).where(LGA.code == lga_code, Ward.code == ward_code))


def test_bulk_for_one_ward_gives_slips_in_pu_order(db, people, client_as):
    agents = people["agents"]
    signed_in = client_as(reload(db, agents["31-12-02-007"]))
    ward = _ward(db, "12", "02")
    r = people["admin"].post("/api/v1/agents/pins", json={"ward_id": str(ward.id)})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["count"] == 2
    assert [x["pu_code"] for x in body["items"]] == ["31-12-02-006", "31-12-02-007"]
    first = body["items"][0]
    assert first["full_name"] == "Agent 31-12-02-006" and first["phone"] == agents["31-12-02-006"].phone
    assert first["pu_name"] == "Garkawa Central Pri. Sch."
    assert (first["ward_name"], first["lga_name"]) == ("Garkawa Central", "Mikang")
    for item in body["items"]:
        assert login(item["phone"], item["pin"]).status_code == 200
    assert signed_in.get("/api/v1/auth/me").status_code == 401  # sessions ended

    [row] = audit_rows(db, "agent.pins_issued")
    assert row.details["scope"] == {"ward_id": str(ward.id)}
    assert row.details["count"] == 2 and row.details["only_without_pin"] is False
    assert sorted(row.details["agent_ids"]) == sorted(str(agents[c].id) for c in ("31-12-02-006", "31-12-02-007"))
    assert not any(x["pin"] in str(row.details) for x in body["items"])
    # Other agents untouched.
    assert reload(db, agents["31-12-01-001"]).pin_hash is None


def test_bulk_for_an_lga_only_without_a_pin(db, people):
    agents = people["agents"]
    issue(people["admin"], agents["31-12-02-006"])
    mikang = db.scalar(select(LGA).where(LGA.code == "12"))
    r = people["admin"].post("/api/v1/agents/pins",
                             json={"lga_id": str(mikang.id), "only_without_pin": True})
    assert r.status_code == 200
    assert [x["pu_code"] for x in r.json()["items"]] == ["31-12-01-001", "31-12-02-007"]
    # Unassigned agents and other LGAs are not part of an area.
    assert reload(db, agents["none"]).pin_hash is None
    assert reload(db, agents["31-05-01-001"]).pin_hash is None
    # Again: nobody left without a PIN in Mikang, nothing changes, no audit row.
    again = people["admin"].post("/api/v1/agents/pins",
                                 json={"lga_id": str(mikang.id), "only_without_pin": True})
    assert again.json() == {"count": 0, "items": [], "batch_id": None}
    assert len(audit_rows(db, "agent.pins_issued")) == 1


def test_bulk_for_named_agents_includes_the_unassigned(db, people):
    agents = people["agents"]
    ids = [str(agents["none"].id), str(agents["31-05-01-001"].id)]
    r = people["super"].post("/api/v1/agents/pins", json={"agent_ids": ids})
    assert r.status_code == 200
    items = {x["full_name"]: x for x in r.json()["items"]}
    assert items["Agent unassigned"]["pu_code"] is None
    assert items["Agent 31-05-01-001"]["pu_code"] == "31-05-01-001"
    [row] = audit_rows(db, "agent.pins_issued")
    assert row.details["scope"] == {"agent_ids": 2}
    missing = people["admin"].post("/api/v1/agents/pins",
                                   json={"agent_ids": [str(uuid.uuid4()), ids[0]]})
    assert missing.status_code == 404


def test_bulk_needs_exactly_one_scope_and_coordinators_are_refused(db, people):
    c = people["admin"]
    ward = _ward(db, "12", "02")
    mikang = db.scalar(select(LGA).where(LGA.code == "12"))
    assert c.post("/api/v1/agents/pins", json={}).status_code == 422
    both = {"ward_id": str(ward.id), "lga_id": str(mikang.id)}
    assert c.post("/api/v1/agents/pins", json=both).status_code == 422
    assert c.post("/api/v1/agents/pins", json={"agent_ids": []}).status_code == 422
    assert c.post("/api/v1/agents/pins", json={"ward_id": str(uuid.uuid4())}).status_code == 404
    r = people["coord"].post("/api/v1/agents/pins", json={"ward_id": str(ward.id)})
    assert r.status_code == 403
    assert db.scalar(select(func.count()).select_from(User).where(User.pin_hash.is_not(None))) == 0


def test_bulk_is_limited_per_call_and_changes_nothing_over_it(db, people, monkeypatch):
    monkeypatch.setattr(pin_service, "BULK_LIMIT", 1)
    ward = _ward(db, "12", "02")
    r = people["admin"].post("/api/v1/agents/pins", json={"ward_id": str(ward.id)})
    assert r.status_code == 422
    assert "at most 1" in r.json()["detail"]
    assert db.scalar(select(func.count()).select_from(User).where(User.pin_hash.is_not(None))) == 0
    assert audit_rows(db, "agent.pins_issued") == []


def test_the_api_refuses_more_than_a_thousand_ids():
    from app.api.v1.agents import PinsIn
    from pydantic import ValidationError

    assert pin_service.BULK_LIMIT == 1000
    with pytest.raises(ValidationError):
        PinsIn(agent_ids=[uuid.uuid4() for _ in range(1001)])
