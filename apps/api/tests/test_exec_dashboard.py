"""The candidate / party-leadership pages (spec 8.24 follow-up): our lead
over the strongest other party from approved results only, races at the
election's own level, "our party" per election with CLIENT_PARTY as the
fallback, the new executive scope levels, 403 outside the scope, no names or
phone numbers in any /exec answer, and the lead-over-time points (needs a
test database except the lead vectors)."""

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.db.session import SessionLocal
from app.models.agents import AuditLog
from app.models.exec_trend import ExecTrendPoint
from app.models.jobs import Job
from app.services import elections as election_service
from app.services import exec_trend
from app.services.lead import Lead, own_lead, standing
from test_agent_lists import K1, K2, K3, KN, room  # noqa: F401
from test_coalition_agents import JPEG, run_jobs, store_dir  # noqa: F401
from test_election_management import add, boss, election_of, new_day  # noqa: F401
from test_incidents import agent, day, report, send_photo  # noqa: F401
from test_overlapping_days import pu_agent

API = "/api/v1"
VECTORS = Path(__file__).resolve().parents[3] / "packages" / "lead" / "vectors.json"
FORBIDDEN_KEYS = {"name", "full_name", "phone", "phone_number", "pin", "handled_by", "reported_by", "agent",
                  "agent_name", "email", "actor", "actor_id", "user_id"}


@pytest.fixture
def kano(monkeypatch):
    """The test geography is Kano: make it the deployment's state, PDP our party."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "state_code", "20")
    monkeypatch.setattr(settings, "client_party", "PDP")


def executive(make_user, client_as, *, election=None, level=None, area=None, email="exec@example.com"):
    u = make_user("executive", email=email, full_name="Eze Executive",
                  exec_election_id=election.id if election else None, exec_area_level=level,
                  exec_area_id=area.id if area else None)
    return u, client_as(u)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _photo(c, election, code) -> str:
    reg = c.post(f"{API}/me/photos", json={
        "election_id": str(election.id), "client_id": str(uuid.uuid4()), "pu_code": code,
        "sha256": hashlib.sha256(JPEG).hexdigest(), "size": len(JPEG), "content_type": "image/jpeg",
        "captured_at": now_iso()})
    assert reg.status_code == 201, reg.text
    up = reg.json()["upload"]
    assert c.request(up["method"], up["url"], content=JPEG, headers=up["headers"]).status_code in (200, 201)
    assert c.post(f"{API}/me/photos/{reg.json()['id']}/uploaded").status_code == 200
    return reg.json()["id"]


def _figures(election, parties: dict[str, int], photo_id: str) -> dict:
    full = {"PDP": 0, "APC": 0, "ADC": 0, "LP": 0, "NDC": 0, "OTHERS": 0, **parties}
    valid = sum(full.values())
    registered = max(900, valid)
    fields = {"registered": registered, "accredited": valid, "issued": registered, "unused": registered - valid,
              "spoiled": 0, "rejected": 0, "valid": valid, "used": valid}
    return {"election_id": str(election.id), "idempotency_key": str(uuid.uuid4()), "fields": fields,
            "parties": full, "photo_id": photo_id, "submitted_at": now_iso()}


def send(c, election, code, **parties) -> dict:
    r = c.post(f"{API}/me/results", json={**_figures(election, parties, _photo(c, election, code)), "pu_code": code})
    assert r.status_code == 201, r.text
    return r.json()


def correct(c, election, code, result, **parties) -> dict:
    body = {**_figures(election, parties, _photo(c, election, code)), "reason": "Misread the sheet"}
    r = c.post(f"{API}/me/results/{result['result_id']}/corrections", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def approve(room, result) -> None:
    r = room["c"].post(f"{API}/results/{result['result_id']}/review",
                       json={"action": "checked", "version_id": result["version"]["id"], "reason": None})
    assert r.status_code in (200, 201), r.text


def no_people(payload, path="") -> None:
    """No key that could carry a person: not an agent's, not the room's."""
    if isinstance(payload, dict):
        for k, v in payload.items():
            assert k not in FORBIDDEN_KEYS, f"{path}.{k}"
            no_people(v, f"{path}.{k}")
    elif isinstance(payload, list):
        for i, v in enumerate(payload):
            no_people(v, f"{path}[{i}]")
    elif isinstance(payload, str):
        assert "+234" not in payload and "Agent " not in payload, path


def dash(c, election=None, area=None, status=200):
    q = {}
    if election is not None:
        q["election"] = str(election.id)
    if area is not None:
        q["area"] = str(area.id)
    r = c.get(f"{API}/exec/dashboard", params=q)
    assert r.status_code == status, r.text
    return r.json()


# --- The lead rule ---------------------------------------------------------------------------------


def test_the_lead_follows_the_shared_vectors():
    cases = json.loads(VECTORS.read_text(encoding="utf-8"))["cases"]
    assert len(cases) >= 8
    for case in cases:
        lead = own_lead(case["parties"], case["totals"], case["own"])
        if case["lead"] is None:
            assert lead is None, case["name"]
            continue
        assert (lead.rival, lead.margin) == (case["rival"], case["lead"]), case["name"]


def test_ahead_too_close_behind_and_no_results():
    # Too close: the margin under 1 percentage point of ours + the rival's.
    assert standing(Lead("PDP", 1000, "APC", 995), 3) == "close"  # 5 of 1,995: 0.25 points
    assert standing(Lead("PDP", 995, "APC", 1000), 3) == "close"
    assert standing(Lead("PDP", 1000, "APC", 979), 3) == "ahead"  # 21 of 1,979: 1.06 points
    assert standing(Lead("PDP", 1000, "APC", 990), 3) == "close"  # 10 of 1,990: 0.5 points
    assert standing(Lead("PDP", 900, "APC", 1000), 3) == "behind"
    assert standing(Lead("PDP", 0, "APC", 0), 0) == "none"
    assert standing(None, 5) == "unset"


# --- Our party -------------------------------------------------------------------------------------


def test_our_party_is_set_per_election_and_falls_back_to_client_party(room, make_user, client_as, monkeypatch):
    from app.core.config import settings

    db, pres = room["db"], room["pres"]
    monkeypatch.setattr(settings, "client_party", None)
    assert election_service.our_party(db, pres) is None
    monkeypatch.setattr(settings, "client_party", "PDP")
    assert election_service.our_party(db, pres) == "PDP"
    monkeypatch.setattr(settings, "client_party", "XYZ")  # not tracked: no lead rather than a wrong one
    assert election_service.our_party(db, pres) is None

    r = room["c"].put(f"{API}/elections/{pres.id}/our-party", json={"our_party": "apc"})
    assert r.status_code == 200, r.text
    assert r.json()["our_party"] == "APC" and r.json()["in_use"] == "APC"
    db.expire_all()
    assert election_service.our_party(db, pres) == "APC"
    assert election_service.our_party(db, room["gov"]) is None  # per election
    assert db.scalar(select(func.count()).select_from(AuditLog)
                     .where(AuditLog.action == "election.our_party_changed")) == 1
    bad = room["c"].put(f"{API}/elections/{pres.id}/our-party", json={"our_party": "ZZZ"})
    assert bad.status_code == 422 and "tracked" in bad.json()["detail"]
    coord = client_as(make_user("coordinator", email="co@example.com", scope_lga_id=room["pus"][K1].ward.lga_id))
    assert coord.put(f"{API}/elections/{pres.id}/our-party", json={"our_party": "PDP"}).status_code == 403
    monkeypatch.setattr(settings, "client_party", "PDP")
    cleared = room["c"].put(f"{API}/elections/{pres.id}/our-party", json={"our_party": None})
    assert cleared.status_code == 200
    assert (cleared.json()["our_party"], cleared.json()["in_use"]) == (None, "PDP")


# --- Scope levels ----------------------------------------------------------------------------------


def test_executives_can_follow_a_senate_district_or_a_constituency(room, make_user, client_as):
    sa = client_as(make_user("super_admin", email="sa@example.com"))
    for i, (election, level, area) in enumerate((
            (room["senate"], "senatorial_district", room["kano_central"]),
            (room["reps"], "federal_constituency", room["municipal_fc"]),
            (room["sha"], "state_constituency", room["municipal_sc"]))):
        r = sa.post(f"{API}/users", json={"role": "executive", "full_name": f"Race {i}", "email": f"r{i}@example.com",
                                          "exec_election_id": str(election.id), "exec_area_level": level,
                                          "exec_area_id": str(area.id)})
        assert r.status_code == 201, r.text
        assert r.json()["area"].startswith(f"{election.name} · ")
    # An area of another kind under that level is refused.
    wrong = sa.post(f"{API}/users", json={"role": "executive", "full_name": "X", "email": "x@example.com",
                                          "exec_election_id": str(room["senate"].id),
                                          "exec_area_level": "senatorial_district",
                                          "exec_area_id": str(room["municipal_fc"].id)})
    assert wrong.status_code == 422
    # The pickers list each kind of area by state.
    for path, expect in (("senatorial-districts", room["kano_central"]), ("federal-constituencies", room["municipal_fc"]),
                         ("state-constituencies", room["municipal_sc"])):
        listed = sa.get(f"{API}/{path}", params={"state": str(room["kano"].id)}).json()
        assert str(expect.id) in {x["id"] for x in listed} and {x["state_id"] for x in listed} == {str(room["kano"].id)}
    # And the database refuses any other level.
    with pytest.raises(DBAPIError):
        make_user("executive", email="zone@example.com", exec_election_id=room["senate"].id,
                  exec_area_level="zone", exec_area_id=room["kano_central"].id)
    room["db"].rollback()


# --- The candidate view ----------------------------------------------------------------------------


def test_only_approved_results_count_each_unit_once_and_the_rival_is_the_strongest_now(
        room, make_user, client_as, day, store_dir, kano):
    pres = room["pres"]
    a1, a2, a3 = (client_as(pu_agent(room, make_user, f"+23480312500{n}", code, pres))
                  for n, code in ((31, K1), (32, K2), (33, K3)))
    first = send(a1, pres, K1, PDP=60, APC=40)
    approve(room, first)
    send(a2, pres, K2, PDP=500, APC=10)  # waiting: not in the totals

    _, c = executive(make_user, client_as)
    data = dash(c)
    no_people(data)
    assert data["note"] == ("Party-agent reported, approved by the situation room. Not official. "
                            "Only INEC's declaration is final.")
    assert data["leadership"] is True
    v = data["view"]
    assert v["race"]["election_id"] == str(pres.id) and v["race"]["area_name"] == "Kano State"
    assert (v["approved"], v["waiting"], v["units"]) == (1, 1, 4)
    assert v["covering"] == "covering 1 of 4 units"
    lead = v["lead"]
    assert (lead["own"], lead["rival"], lead["margin"], lead["standing"]) == ("PDP", "APC", 20, "ahead")
    assert v["inec_running"] is False
    assert v["child_level"] == "lga" and v["child_title"] == "Local governments"
    kids = {k["area_name"]: k for k in v["children"]}
    assert (kids["Kano Municipal"]["approved"], kids["Kano Municipal"]["units"], kids["Kano Municipal"]["margin"]) \
        == (1, 3, 20)
    assert v["children"][-1]["approved"] == 0  # nothing approved: last

    # A correction is a new version: not counted until it is approved, then counted once.
    fixed = correct(a1, pres, K1, first, PDP=30, APC=70)
    v = dash(c)["view"]
    assert (v["approved"], v["waiting"]) == (0, 2)
    assert v["lead"]["standing"] == "none" and v["lead"]["margin"] == 0
    approve(room, fixed)
    v = dash(c)["view"]
    assert v["approved"] == 1
    assert {p["code"]: p["votes"] for p in v["parties"]}["PDP"] == 30
    assert (v["lead"]["margin"], v["lead"]["standing"], v["lead"]["standing_label"]) == (-40, "behind", "Behind")

    # The rival is whoever is strongest now, never "All other parties".
    approve(room, send(a3, pres, K3, PDP=10, ADC=200, OTHERS=900))
    v = dash(c)["view"]
    assert (v["lead"]["rival"], v["lead"]["rival_votes"], v["lead"]["margin"]) == ("ADC", 200, -160)
    assert v["others"] == 900


def test_a_sub_area_executive_sees_their_area_and_the_whole_race_trend(room, make_user, client_as, day,
                                                                       store_dir, kano):
    pres = room["pres"]
    a1 = client_as(pu_agent(room, make_user, "+2348031250041", K1, pres))
    approve(room, send(a1, pres, K1, PDP=60, APC=40))
    exec_trend.record(room["db"])
    room["db"].commit()
    lga = room["pus"][K1].ward.lga
    _, c = executive(make_user, client_as, election=pres, level="lga", area=lga, email="lga@example.com")
    data = dash(c)
    assert data["leadership"] is False and len(data["races"]) == 1
    v = data["view"]
    assert v["whole_race"] is False and v["view_name"] == "Kano Municipal" and v["units"] == 3
    assert v["change"] is None  # the change badge is the whole race's: hidden here
    assert v["trend_available"] is True and len(v["trend"]) == 1
    assert v["child_level"] == "ward" and [k["area_name"] for k in v["children"]] == ["Chedi"]
    assert c.get(f"{API}/exec/leadership").status_code == 403


# --- Scope -----------------------------------------------------------------------------------------


def test_a_senate_executive_gets_403_for_any_other_race_area_incident_or_photo(
        room, make_user, client_as, agent, store_dir, kano):
    senate = room["senate"]
    mine = report(agent["c"], description="Money at the gate", photos=1).json()
    photo = send_photo(agent["c"], mine["id"])
    run_jobs()
    north_agent = client_as(pu_agent(room, make_user, "+2348031250051", KN, room["pres"]))
    theirs = report(north_agent, severity="critical", description="Thugs at the gate", photos=1).json()
    their_photo = send_photo(north_agent, theirs["id"])
    run_jobs()

    _, c = executive(make_user, client_as, election=senate, level="senatorial_district", area=room["kano_central"])
    data = dash(c)
    assert [(r["election_id"], r["area_id"]) for r in data["races"]] == [(str(senate.id), str(room["kano_central"].id))]
    assert data["view"]["whole_race"] is True and data["view"]["race"]["type_label"]
    assert dash(c, senate, room["kano_central"])["view"]["race"]["area_name"] == "Kano Central"
    # Another race: the other district, another election, the whole state.
    dash(c, senate, room["kano_north"], status=403)
    dash(c, room["pres"], status=403)
    dash(c, room["gov"], room["kano"], status=403)
    assert c.get(f"{API}/exec/incidents", params={"election": str(room["pres"].id)}).status_code == 403
    assert c.get(f"{API}/exec/leadership").status_code == 403
    # Incidents: theirs only.
    feed = c.get(f"{API}/exec/incidents").json()
    no_people(feed)
    assert [i["id"] for i in feed["items"]] == [mine["id"]]
    assert feed["items"][0]["has_photo"] is True and feed["items"][0]["pu_code"] == K1
    assert c.get(f"{API}/exec/incidents/{theirs['id']}").status_code == 403
    assert c.get(f"{API}/exec/incident-photos/{their_photo['id']}/view").status_code == 403
    assert c.get(f"{API}/exec/incidents/{uuid.uuid4()}").status_code == 404
    # Listing writes no audit rows; opening a photo writes one.
    viewed = lambda: room["db"].scalar(select(func.count()).select_from(AuditLog)  # noqa: E731
                                       .where(AuditLog.action == "incident_photo.viewed"))
    assert viewed() == 0
    detail = c.get(f"{API}/exec/incidents/{mine['id']}")
    assert detail.status_code == 200
    no_people(detail.json())
    assert detail.json()["photo_ids"] == [photo["id"]] and viewed() == 0
    assert c.get(f"{API}/exec/incident-photos/{photo['id']}/view").status_code == 200
    assert viewed() == 1
    # Read-only: nothing to write under /exec.
    assert c.post(f"{API}/exec/dashboard").status_code == 405


def test_the_incident_page_says_what_the_room_did_with_times_never_who(room, make_user, client_as, agent, kano):
    inc = report(agent["c"], severity="critical", description="Ballot box taken").json()
    staff = room["c"]
    for action, body in (("take", {}), ("resolve", {"note": "Police arrived; secret note"})):
        r = staff.post(f"{API}/incidents/{inc['id']}/{action}", json=body)
        assert r.status_code in (200, 201), (action, r.text)
    _, c = executive(make_user, client_as)
    d = c.get(f"{API}/exec/incidents/{inc['id']}").json()
    no_people(d)
    assert d["description"] == "Ballot box taken" and d["severity"] == "critical" and d["status"] == "resolved"
    assert [s["text"] for s in d["steps"]] == ["Reported by our agent at the unit", "Room acknowledged", "Resolved"]
    assert "secret note" not in json.dumps(d) and "Ada" not in json.dumps(d)
    assert d["photo_notice"] == ("Photo links close after 5 minutes and every view is recorded. "
                                 "The reporting agent's name and phone are not shown.")


# --- Party leadership ------------------------------------------------------------------------------


def test_leadership_counts_races_ahead_too_close_and_behind(room, make_user, client_as, day, store_dir, kano):
    pres, senate = room["pres"], room["senate"]
    a1 = client_as(pu_agent(room, make_user, "+2348031250061", K1, pres, senate))
    approve(room, send(a1, pres, K1, PDP=60, APC=40))  # pres, Kano: ahead
    approve(room, send(a1, senate, K1, PDP=1000, APC=995))  # Kano Central: too close
    critical = client_as(pu_agent(room, make_user, "+2348031250062", KN, pres))
    assert report(critical, severity="critical", description="Shots fired").status_code == 201

    _, c = executive(make_user, client_as)
    data = c.get(f"{API}/exec/leadership").json()
    no_people(data)
    assert (data["ahead"], data["close"], data["behind"]) == (1, 1, 0)
    assert data["headline"] == f"Ahead in 1 of {data['races']} races" and data["includes_test"] is False
    assert data["critical_open"] == 1 and data["incidents"]["counts"]["critical_open"] == 1
    groups = {g["election_id"]: g for g in data["groups"]}
    assert data["groups"][0]["election_id"] == str(pres.id)  # ballot order: presidential first
    rows = groups[str(senate.id)]["rows"]
    assert [(r["race"]["area_name"], r["standing"], r["standing_label"]) for r in rows] == [
        ("Kano Central", "close", "Too close"), ("Kano North", "none", "No results yet")]
    assert (rows[0]["margin"], rows[0]["approved"], rows[0]["units"]) == (5, 1, 3)
    assert {r["race"]["area_name"] for g in data["groups"] for r in g["rows"]} >= {"Kano State", "Kano Municipal"}
    # Every row opens that race's view.
    assert dash(c, senate, room["kano_north"])["view"]["lead"]["standing"] == "none"


# --- Lead over the evening -------------------------------------------------------------------------


def test_trend_points_are_written_only_when_the_figures_change(room, make_user, client_as, day, store_dir, kano):
    db, pres = room["db"], room["pres"]
    a1, a2 = (client_as(pu_agent(room, make_user, f"+23480312500{n}", code, pres)) for n, code in ((71, K1), (72, K2)))
    assert exec_trend.record(db) == 0  # nothing approved yet: the chart has not started
    db.commit()
    approve(room, send(a1, pres, K1, PDP=60, APC=40))
    _, c = executive(make_user, client_as)
    assert dash(c)["view"]["trend"] == []

    exec_trend.schedule(db)
    exec_trend.schedule(db)  # same 5 minutes: one job
    db.commit()
    assert db.scalar(select(func.count()).select_from(Job).where(Job.kind == exec_trend.TREND)) == 1
    run_jobs()
    db.expire_all()
    first = exec_trend.points(db, pres.id, None)
    assert [(p.our_party_code, p.our_votes, p.rival_party_code, p.rival_votes, p.approved_units, p.total_units)
            for p in first] == [("PDP", 60, "APC", 40, 1, 4)]
    assert exec_trend.record(db) == 0  # unchanged: nothing written
    approve(room, send(a2, pres, K2, PDP=10, APC=90))
    db.expire_all()
    assert exec_trend.record(db, datetime.now(timezone.utc) + timedelta(minutes=5)) == 1
    db.commit()
    v = dash(c)["view"]
    assert [p["margin"] for p in v["trend"]] == [20, -60]
    assert v["trend_available"] is True and v["change"] is not None

    # Append-only.
    with SessionLocal() as s:
        for sql in ("UPDATE exec_trend_points SET our_votes = 1", "DELETE FROM exec_trend_points"):
            with pytest.raises(DBAPIError, match="trend points are never"):
                s.execute(text(sql))
            s.rollback()


def test_trend_points_go_with_a_deleted_test_election(room, boss):
    c, db = boss["c"], room["db"]
    t = new_day(c)
    gid = uuid.UUID(election_of(add(c, t["id"], "governorship"), "governorship")["id"])
    db.add(ExecTrendPoint(election_id=gid, election_constituency_id=None, our_party_code="PDP", our_votes=5,
                          rival_party_code="APC", rival_votes=3, approved_units=1, total_units=4))
    db.commit()
    plan = c.get(f"{API}/elections/{gid}/delete-plan").json()
    assert {line["key"]: line["count"] for line in plan["lines"]}.get("exec_trend_points") == 1
    name = plan["name"]
    done = c.post(f"{API}/elections/{gid}/delete", json={"confirm_name": name, "reason": "rehearsal over"})
    assert done.status_code == 200, done.text
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(ExecTrendPoint)
                     .where(ExecTrendPoint.election_id == gid)) == 0


def test_the_exec_dashboard_migration_goes_down_and_up(room):
    from alembic import command

    from test_coalition_agents import _alembic

    room["db"].close()
    cfg = _alembic()
    command.downgrade(cfg, "d4f6a8c0e2b5")
    with SessionLocal() as s:
        assert s.scalar(text("SELECT to_regclass('exec_trend_points')")) is None
        check = s.scalar(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                              "WHERE conname = 'ck_users_exec_area_level'"))
        assert "ward" in check and "senatorial_district" not in check
    command.upgrade(cfg, "head")
    with SessionLocal() as s:
        assert s.scalar(text("SELECT to_regclass('exec_trend_points')")) is not None
        check = s.scalar(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                              "WHERE conname = 'ck_users_exec_area_level'"))
        assert "state_constituency" in check
        assert s.scalar(text("SELECT count(*) FROM pg_trigger WHERE tgname LIKE 'exec_trend_points%'")) >= 1
