"""PU import, agents, assignments and LGA/ward scope (needs TEST_DATABASE_URL)."""

import pytest
from sqlalchemy import select

from app.models.agents import AgentAssignment, AuditLog
from app.models.geography import LGA, PollingUnit, Ward


def _lga(db, code):
    return db.scalar(select(LGA).where(LGA.code == code))


def _ward(db, lga_code, ward_code):
    return db.scalar(
        select(Ward).join(LGA).where(LGA.code == lga_code, Ward.code == ward_code)
    )


@pytest.fixture
def admin(make_user):
    return make_user("admin", email="admin@example.com")


@pytest.fixture
def mikang_coord(db, geo, make_user):
    return make_user(
        "coordinator", email="mikang@example.com", scope_lga_id=_lga(db, "12").id
    )


@pytest.fixture
def garkawa_central_coord(db, geo, make_user):
    return make_user(
        "coordinator",
        email="garkawa@example.com",
        scope_ward_id=_ward(db, "12", "02").id,
    )


def _assign(c, agent_id, code, **kw):
    return c.put(
        "/api/v1/assignments", json={"agent_id": str(agent_id), "pu_code": code, **kw}
    )


# --- PU import ---------------------------------------------------------------

def test_pu_import_dry_run_then_apply(client_as, db, admin):
    c = client_as(admin)
    csv_bytes = (
        "pu_code,pu_name,ward_name,lga_name,registered_voters\n"
        "31-12-02-006,Garkawa Central Pri. Sch.,Garkawa Central,Mikang,812\n"
    ).encode()

    r = c.post(
        "/api/v1/polling-units/import",
        files={"file": ("pus.csv", csv_bytes, "text/csv")},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["dry_run"] is True and body["created"] == 1
    assert db.scalar(select(PollingUnit)) is None  # dry run wrote nothing

    r = c.post(
        "/api/v1/polling-units/import?dry_run=false",
        files={"file": ("pus.csv", csv_bytes, "text/csv")},
    )
    assert r.json()["created"] == 1
    pu = db.scalar(select(PollingUnit))
    assert pu.full_code == "31-12-02-006"
    assert pu.code == "006"
    assert pu.ward.code == "02" and pu.ward.lga.code == "12"
    assert pu.registered_voters == 812
    assert db.scalar(select(AuditLog).where(AuditLog.action == "polling_units.import"))

    # Re-import is idempotent.
    r = c.post(
        "/api/v1/polling-units/import?dry_run=false",
        files={"file": ("pus.csv", csv_bytes, "text/csv")},
    )
    assert r.json()["unchanged"] == 1 and r.json()["created"] == 0


def test_pu_import_imports_good_rows_and_reports_bad_ones(client_as, db, admin):
    c = client_as(admin)
    csv_bytes = (
        "pu_code,pu_name,ward_name,lga_name\n"
        "31-12-02-006,A,Garkawa Central,Mikang\n"
        "31-12-2-7,B,Garkawa Central,Mikang\n"
    ).encode()
    r = c.post(
        "/api/v1/polling-units/import?dry_run=false",
        files={"file": ("pus.csv", csv_bytes, "text/csv")},
    )
    body = r.json()
    assert body["ok"] is False
    assert body["created"] == 1
    assert body["rows_with_errors"] == 1
    assert body["errors"][0]["line"] == 3
    assert [pu.full_code for pu in db.scalars(select(PollingUnit))] == ["31-12-02-006"]


def test_pu_import_updates_and_reports_missing(client_as, db, admin, geo):
    c = client_as(admin)
    csv_bytes = (
        "pu_code,pu_name,ward_name,lga_name,registered_voters,latitude,longitude\n"
        "31-12-02-006,Garkawa Central Pri. Sch.,Garkawa Central,Mikang,820,9.05,9.61\n"
    ).encode()
    body = c.post(
        "/api/v1/polling-units/import?dry_run=false",
        files={"file": ("pus.csv", csv_bytes, "text/csv")},
    ).json()
    assert body["updated"] == 1
    assert body["not_in_file"] == 5  # reported, never deleted
    assert len(db.scalars(select(PollingUnit)).all()) == 6


def test_coordinators_and_agents_cannot_import(client_as, geo, mikang_coord, make_user):
    agent = make_user("agent")
    for user in (mikang_coord, agent):
        r = client_as(user).post(
            "/api/v1/polling-units/import",
            files={"file": ("p.csv", b"pu_code,pu_name,ward_name,lga_name\n", "text/csv")},
        )
        assert r.status_code == 403


# --- Agents and assignments --------------------------------------------------

def test_admin_creates_agent_with_assignment_and_agent_sees_it(client_as, geo, admin):
    c = client_as(admin)
    r = c.post(
        "/api/v1/agents",
        json={"full_name": "Ada  Agent", "phone": "08031112222", "pu_code": "31-12-02-006"},
    )
    assert r.status_code == 201, r.text
    agent = r.json()
    assert agent["full_name"] == "Ada Agent"
    assert agent["phone"] == "+2348031112222"
    assert (agent["has_pin"], agent["pin_set_at"], agent["locked"]) == (False, None, False)
    assert agent["assignment"]["polling_unit"]["code"] == "31-12-02-006"
    assert agent["assignment"]["polling_unit"]["lga_name"] == "Mikang"


def test_agent_home_shows_only_own_assignment(client_as, db, geo, admin, make_user):
    agent = make_user("agent", phone="+2348031112222")
    _assign(client_as(admin), agent.id, "31-12-02-006")
    me = client_as(agent)
    r = me.get("/api/v1/me/assignment")
    assert r.status_code == 200
    pu = r.json()["polling_unit"]
    assert pu["code"] == "31-12-02-006"
    assert pu["ward_name"] == "Garkawa Central"
    # Agents cannot reach situation-room endpoints.
    for path in ("/api/v1/lgas", "/api/v1/agents", "/api/v1/assignments"):
        assert me.get(path).status_code == 403


def test_agent_without_assignment_gets_clear_message(client_as, make_user):
    agent = make_user("agent")
    r = client_as(agent).get("/api/v1/me/assignment")
    assert r.status_code == 404
    assert "Call the situation room" in r.json()["detail"]


def test_pu_with_agent_is_not_taken_without_replace(client_as, db, geo, admin, make_user):
    a1 = make_user("agent", phone="+2348031110001", full_name="First")
    a2 = make_user("agent", phone="+2348031110002", full_name="Second")
    c = client_as(admin)
    assert _assign(c, a1.id, "31-12-02-006").status_code == 200
    r = _assign(c, a2.id, "31-12-02-006")
    assert r.status_code == 409
    assert "First" in r.json()["detail"]

    assert _assign(c, a2.id, "31-12-02-006", replace=True).status_code == 200
    rows = db.scalars(select(AgentAssignment).order_by(AgentAssignment.assigned_at)).all()
    assert len(rows) == 2  # history kept
    assert rows[0].ended_at is not None and rows[1].ended_at is None


def test_moving_an_agent_ends_the_old_assignment(client_as, db, geo, admin, make_user):
    agent = make_user("agent")
    c = client_as(admin)
    _assign(c, agent.id, "31-12-02-006")
    _assign(c, agent.id, "31-12-02-007")
    active = db.scalars(
        select(AgentAssignment).where(AgentAssignment.ended_at.is_(None))
    ).all()
    assert len(active) == 1
    assert active[0].polling_unit.full_code == "31-12-02-007"
    # 006 is now free.
    r = c.get("/api/v1/assignments", params={"unassigned": True, "q": "031-12-02"})
    assert [row["polling_unit"]["code"] for row in r.json()["items"]] == ["31-12-02-006"]


def test_remove_assignment(client_as, db, geo, admin, make_user):
    agent = make_user("agent")
    c = client_as(admin)
    assignment_id = _assign(c, agent.id, "31-12-02-006").json()["id"]
    assert c.delete(f"/api/v1/assignments/{assignment_id}").status_code == 204
    assert client_as(agent).get("/api/v1/me/assignment").status_code == 404
    assert c.delete(f"/api/v1/assignments/{assignment_id}").status_code == 404


def test_deactivating_agent_ends_assignment_and_sessions(client_as, db, geo, admin, make_user):
    agent = make_user("agent")
    agent_client = client_as(agent)
    c = client_as(admin)
    _assign(c, agent.id, "31-12-02-006")
    r = c.patch(f"/api/v1/agents/{agent.id}", json={"is_active": False})
    assert r.status_code == 200
    assert r.json()["assignment"] is None
    assert agent_client.get("/api/v1/auth/me").status_code == 401


def test_duplicate_phone_is_refused(client_as, admin, make_user):
    make_user("agent", phone="+2348031112222")
    r = client_as(admin).post(
        "/api/v1/agents", json={"full_name": "B", "phone": "2348031112222"}
    )
    assert r.status_code == 409


# The per-day agent list import is tested in test_agent_lists.py.


# --- Scope -------------------------------------------------------------------

def _setup_agents(client_as, admin, make_user):
    c = client_as(admin)
    a_mikang = make_user("agent", phone="+2348031110001", full_name="Mikang Agent")
    a_garkawa = make_user("agent", phone="+2348031110002", full_name="Garkawa Agent")
    a_jos = make_user("agent", phone="+2348031110003", full_name="Jos Agent")
    make_user("agent", phone="+2348031110004", full_name="Unassigned Agent")
    _assign(c, a_mikang.id, "31-12-01-001")
    _assign(c, a_garkawa.id, "31-12-02-006")
    _assign(c, a_jos.id, "31-05-01-001")
    return a_mikang, a_garkawa, a_jos


def test_admin_sees_whole_state(client_as, db, geo, admin, make_user):
    _setup_agents(client_as, admin, make_user)
    c = client_as(admin)
    assert {l["code"] for l in c.get("/api/v1/lgas").json()} == {"05", "12"}
    assert c.get("/api/v1/agents").json()["total"] == 4
    assert c.get("/api/v1/assignments").json()["total"] == 6


def test_lga_coordinator_scope(client_as, db, geo, admin, mikang_coord, make_user):
    _, _, a_jos = _setup_agents(client_as, admin, make_user)
    c = client_as(mikang_coord)

    lgas = c.get("/api/v1/lgas").json()
    assert [l["code"] for l in lgas] == ["12"]
    assert lgas[0]["polling_units"] == 4 and lgas[0]["assigned"] == 2

    agents = c.get("/api/v1/agents").json()
    assert {a["full_name"] for a in agents["items"]} == {"Mikang Agent", "Garkawa Agent"}

    assignments = c.get("/api/v1/assignments").json()
    assert assignments["total"] == 4
    assert all(r["polling_unit"]["code"].startswith("31-12-") for r in assignments["items"])

    # Asking for another LGA by id returns nothing / not found.
    jos = _lga(db, "05")
    assert c.get(f"/api/v1/lgas/{jos.id}/wards").status_code == 404
    jos_ward = _ward(db, "05", "01")
    assert c.get(f"/api/v1/wards/{jos_ward.id}/polling-units").status_code == 404
    assert c.get(f"/api/v1/agents/{a_jos.id}").status_code == 404
    assert c.get("/api/v1/agents", params={"lga_id": str(jos.id)}).json()["total"] == 0
    assert c.get("/api/v1/assignments", params={"lga_id": str(jos.id)}).json()["total"] == 0


def test_ward_coordinator_scope(client_as, db, geo, admin, garkawa_central_coord, make_user):
    a_mikang, a_garkawa, _ = _setup_agents(client_as, admin, make_user)
    c = client_as(garkawa_central_coord)

    assert [l["code"] for l in c.get("/api/v1/lgas").json()] == ["12"]
    mikang = _lga(db, "12")
    wards = c.get(f"/api/v1/lgas/{mikang.id}/wards").json()
    assert [w["code"] for w in wards] == ["02"]
    other_ward = _ward(db, "12", "01")
    assert c.get(f"/api/v1/wards/{other_ward.id}/polling-units").status_code == 404

    assert [a["full_name"] for a in c.get("/api/v1/agents").json()["items"]] == ["Garkawa Agent"]
    assert c.get(f"/api/v1/agents/{a_mikang.id}").status_code == 404
    assert c.get(f"/api/v1/agents/{a_garkawa.id}").status_code == 200
    assert c.get("/api/v1/assignments").json()["total"] == 2


def test_coordinators_cannot_change_agents_or_assignments(
    client_as, db, geo, admin, mikang_coord, make_user
):
    _, a_garkawa, _ = _setup_agents(client_as, admin, make_user)
    c = client_as(mikang_coord)
    assert c.post("/api/v1/agents", json={"full_name": "X", "phone": "08031119999"}).status_code == 403
    assert c.patch(f"/api/v1/agents/{a_garkawa.id}", json={"full_name": "Y"}).status_code == 403
    assert _assign(c, a_garkawa.id, "31-12-02-007").status_code == 403
    assert c.post(f"/api/v1/agents/{a_garkawa.id}/pin", json={"deliver": "show"}).status_code == 403


# --- Staff accounts ----------------------------------------------------------

def test_admin_can_create_coordinator_but_not_admin(client_as, db, geo, admin):
    c = client_as(admin)
    lga = _lga(db, "12")
    r = c.post(
        "/api/v1/users",
        json={
            "role": "coordinator", "full_name": "Coord", "email": "Coord@Example.com", "scope_lga_id": str(lga.id),
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["email"] == "coord@example.com"
    r = c.post(
        "/api/v1/users",
        json={"role": "admin", "full_name": "A2", "email": "a2@example.com"},
    )
    assert r.status_code == 403


def test_coordinator_needs_exactly_one_scope(client_as, db, geo, make_user):
    sa = make_user("super_admin", email="sa@example.com")
    c = client_as(sa)
    base = {"role": "coordinator", "full_name": "C", "email": "c@example.com"}
    assert c.post("/api/v1/users", json=base).status_code == 422
    both = {**base, "scope_lga_id": str(_lga(db, "12").id),
            "scope_ward_id": str(_ward(db, "12", "02").id)}
    assert c.post("/api/v1/users", json=both).status_code == 422


def test_super_admin_resets_mfa(client_as, db, make_user):
    sa = make_user("super_admin", email="sa@example.com")
    admin = make_user("admin", email="admin@example.com")
    admin_client = client_as(admin)
    r = client_as(sa).patch(f"/api/v1/users/{admin.id}", json={"reset_mfa": True})
    assert r.status_code == 200
    assert admin_client.get("/api/v1/auth/me").status_code == 401


def test_cannot_deactivate_self(client_as, make_user):
    sa = make_user("super_admin", email="sa@example.com")
    r = client_as(sa).patch(f"/api/v1/users/{sa.id}", json={"is_active": False})
    assert r.status_code == 422
