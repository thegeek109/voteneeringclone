"""The executive pages (spec 8.24): super admins make executive accounts
(every race, or one election plus one area); executives see only /exec/*,
read-only; never an agent's name, phone number or PIN. The race view and
party leadership are in test_exec_dashboard.py (needs a test database)."""

import uuid

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.models.agents import AuditLog
from app.models.auth import User
from test_agent_lists import K1, K2, KN, room  # noqa: F401
from test_coalition_agents import store_dir  # noqa: F401
from test_incidents import agent, day, report, send_photo  # noqa: F401
from test_coalition_agents import run_jobs
from test_exec_dashboard import kano  # noqa: F401
from test_overlapping_days import pu_agent

API = "/api/v1"


def executive(room, make_user, client_as, *, election=None, level=None, area=None, email="exec@example.com"):
    u = make_user("executive", email=email, full_name="Eze Executive",
                  exec_election_id=election.id if election else None, exec_area_level=level,
                  exec_area_id=area.id if area else None)
    return u, client_as(u)


def no_people(payload) -> None:
    """No agent names, phone numbers or PINs anywhere in what executives get."""
    flat = str(payload)
    assert "+234" not in flat and "Agent " not in flat and "pin" not in flat.lower()


# --- Accounts --------------------------------------------------------------------------------------


def test_super_admins_make_executives_with_everything_or_an_election_and_area(room, make_user, client_as):
    sa = client_as(make_user("super_admin", email="sa@example.com"))
    lga = room["pus"][K1].ward.lga
    r = sa.post(f"{API}/users", json={"role": "executive", "full_name": "All Seeing", "email": "all@example.com"})
    assert r.status_code == 201, r.text
    assert r.json()["area"] == "All elections and areas" and r.json()["temporary_password"]
    r = sa.post(f"{API}/users", json={
        "role": "executive", "full_name": "One Area", "email": "one@example.com",
        "exec_election_id": str(room["pres"].id), "exec_area_level": "lga", "exec_area_id": str(lga.id)})
    assert r.status_code == 201, r.text
    assert r.json()["area"] == f"{room['pres'].name} · {lga.name} LGA"
    # Half a scope, an unknown area, or a scope on another role are refused.
    for body in ({"exec_election_id": str(room["pres"].id)},
                 {"exec_election_id": str(room["pres"].id), "exec_area_level": "lga", "exec_area_id": str(uuid.uuid4())},
                 {"exec_election_id": str(room["pres"].id), "exec_area_level": "zone", "exec_area_id": str(lga.id)}):
        r = sa.post(f"{API}/users", json={"role": "executive", "full_name": "X", "email": "x@example.com", **body})
        assert r.status_code == 422, body
    r = sa.post(f"{API}/users", json={"role": "legal", "full_name": "X", "email": "x@example.com",
                                      "exec_election_id": str(room["pres"].id), "exec_area_level": "lga",
                                      "exec_area_id": str(lga.id)})
    assert r.status_code == 422
    # Admins cannot make or change executives.
    admin_try = room["c"].post(f"{API}/users", json={"role": "executive", "full_name": "X", "email": "y@example.com"})
    assert admin_try.status_code == 403
    # A super admin changes the scope (audited; the executive is signed out).
    one = room["db"].scalar(select(User).where(User.email == "one@example.com"))
    r = sa.patch(f"{API}/users/{one.id}", json={"exec_election_id": None, "exec_area_level": None,
                                                 "exec_area_id": None})
    assert r.status_code == 200 and r.json()["area"] == "All elections and areas"


def test_the_database_keeps_scopes_whole_and_for_executives_only(room, make_user):
    db = room["db"]
    with pytest.raises(IntegrityError):
        make_user("executive", email="half@example.com", exec_election_id=room["pres"].id)
    db.rollback()
    with pytest.raises(IntegrityError):
        make_user("legal", email="legal2@example.com", exec_election_id=room["pres"].id, exec_area_level="state",
                  exec_area_id=uuid.uuid4())
    db.rollback()


def test_executives_reach_only_the_dashboard(room, make_user, client_as, day):
    _, c = executive(room, make_user, client_as)
    me = c.get(f"{API}/auth/me").json()
    assert me["role"] == "executive" and me["exec_scope"] == "All elections and areas"
    for path in ("/elections", "/results/summary", "/incidents", "/check-ins/summary", "/users", "/agents",
                 "/inec/escalations", "/sheet-warnings", f"/results/national?election={room['pres'].id}"):
        assert c.get(f"{API}{path}").status_code in (403, 404), path
    # And staff never reach the executive routes.
    assert room["c"].get(f"{API}/exec/dashboard").status_code == 403


# --- The dashboard ---------------------------------------------------------------------------------


def test_a_scope_whose_election_is_gone_shows_nothing(room, make_user, client_as, day):
    u, c = executive(room, make_user, client_as, election=room["pres"], level="state", area=room["kano"])
    room["db"].execute(text("UPDATE users SET exec_election_id = :e WHERE id = :u"), {"e": uuid.uuid4(), "u": u.id})
    room["db"].commit()
    data = c.get(f"{API}/exec/dashboard").json()
    assert data["races"] == [] and data["view"] is None and data["scope"].startswith("Nothing")
    assert c.get(f"{API}/exec/incidents").json()["items"] == []


def test_a_test_day_in_progress_is_shown_labelled_test_and_one_election_scopes_stay(room, make_user, client_as,
                                                                                    kano):
    """Spec 8.24 (changed 15 Dec 2026): "today" is every day in progress by
    the live site's rule, TEST days included and labelled; a day not in
    progress is not shown; an executive with one election sees only it."""
    from datetime import datetime, timedelta, timezone

    from test_incidents import report
    from test_overlapping_days import make_test_day

    from app.services import election_days as days

    # The real presidential day is the current day (16 Jan): in progress by the live rule.
    days.make_current(room["db"], room["day1"], actor_id=None)
    room["db"].commit()
    now = datetime.now(timezone.utc)
    tday, tpres = make_test_day(room["db"], "TEST Rehearsal", now - timedelta(hours=1))
    later, lpres = make_test_day(room["db"], "TEST Later", now + timedelta(days=6))
    tagent = client_as(pu_agent(room, make_user, "+2348031250021", K2, tpres))
    assert report(tagent, description="Rehearsal: crowd at the gate").status_code == 201

    _, c = executive(room, make_user, client_as)
    races = c.get(f"{API}/exec/dashboard").json()["races"]
    shown = {r["election_id"]: r for r in races}
    assert str(room["pres"].id) in shown and str(tpres.id) in shown
    assert str(lpres.id) not in shown and str(room["gov"].id) not in shown
    assert shown[str(tpres.id)]["is_test"] is True and shown[str(room["pres"].id)]["is_test"] is False
    assert races[0]["is_test"] is False  # real days first
    feed = c.get(f"{API}/exec/incidents", params={"election": str(tpres.id)}).json()["items"]
    assert [i["is_test"] for i in feed] == [True]
    lead = c.get(f"{API}/exec/leadership").json()
    assert lead["includes_test"] is True and lead["headline"].startswith("TEST · Ahead in ")
    assert [g["is_test"] for g in lead["groups"]].count(True) >= 1

    # One election (another day, not in progress): only it, only its area.
    _, one = executive(room, make_user, client_as, election=room["gov"], level="state", area=room["kano"],
                       email="one@example.com")
    data = one.get(f"{API}/exec/dashboard").json()
    assert {r["election_id"] for r in data["races"]} == {str(room["gov"].id)}
    assert one.get(f"{API}/exec/incidents").json()["items"] == []


# --- Incidents -------------------------------------------------------------------------------------


def test_the_incidents_feed_is_newest_first_in_scope_with_audited_photo_links(room, make_user, client_as,
                                                                              agent, store_dir, kano):
    first = report(agent["c"], description="Money at the gate", photos=1).json()
    photo = send_photo(agent["c"], first["id"])
    run_jobs()
    second = report(agent["c"], category="violence", severity="critical", description="Thugs at the gate").json()

    _, c = executive(room, make_user, client_as)
    feed = c.get(f"{API}/exec/incidents").json()
    no_people(feed)
    assert [i["id"] for i in feed["items"]] == [second["id"], first["id"]]
    top = feed["items"][0]
    assert top["title"] == "Violence or threats" and (top["severity"], top["severity_label"]) == ("critical", "Critical")
    assert top["pu_code"] == K1 and top["ward"] and top["lga"] and top["place"].endswith(f"PU {K1}")
    assert (top["has_photo"], feed["items"][1]["has_photo"]) == (False, True)
    assert feed["counts"]["critical"] == 1 and feed["total"] == 2
    detail = c.get(f"{API}/exec/incidents/{first['id']}").json()
    assert detail["photo_ids"] == [photo["id"]]
    view = c.get(f"{API}/exec/incident-photos/{photo['id']}/view")
    assert view.status_code == 200, view.text
    assert room["db"].scalar(select(func.count()).select_from(AuditLog)
                             .where(AuditLog.action == "incident_photo.viewed")) == 1

    # Another area: nothing, and the photo is refused.
    _, far = executive(room, make_user, client_as, election=room["pres"], level="lga",
                       area=room["pus"][KN].ward.lga, email="far@example.com")
    assert far.get(f"{API}/exec/incidents").json()["items"] == []
    assert far.get(f"{API}/exec/incident-photos/{photo['id']}/view").status_code == 403
    # Another day's election: nothing either.
    _, gov = executive(room, make_user, client_as, election=room["gov"], level="state", area=room["kano"],
                       email="gov@example.com")
    assert gov.get(f"{API}/exec/incidents").json()["total"] == 0


def test_the_executive_migration_goes_down_and_up(room):
    from alembic import command

    from app.db.session import SessionLocal
    from test_coalition_agents import _alembic

    room["db"].close()
    cfg = _alembic()
    command.downgrade(cfg, "c2e4a6b8d0f1")
    with SessionLocal() as s:
        cols = set(s.scalars(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'users'")))
        assert not cols & {"exec_election_id", "exec_area_level", "exec_area_id"}
        check = s.scalar(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'user_role_enum'"))
        assert "legal" in check and "executive" not in check
    command.upgrade(cfg, "head")
    with SessionLocal() as s:
        check = s.scalar(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'user_role_enum'"))
        assert "executive" in check
        assert s.scalar(text("SELECT count(*) FROM pg_constraint WHERE conname = 'ck_users_executive_scope'")) == 1
