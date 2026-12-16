"""Election management from Admin > Elections (spec 8.18): create days and
elections (idempotent, validated, parties copied, states chosen, a preview),
manage them (rename, make current, counts, locked party lists), and delete
them through the owner-run purge function (super admins only; exactly the
allow-list; tombstone and audit; refused for live real elections; all or
nothing; files removed after the commit, failures kept for a retry). Created
elections behave like seeded ones (Results, INEC comparison, Agents, the
agent app). Needs a test database."""

import hashlib
import uuid
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.db.session import SessionLocal
from app.models.agents import AgentAssignment, AuditLog
from app.models.auth import User
from app.models.collation import CoalitionAssignment, CollationPhoto, CollationResult
from app.models.election import Election, ElectionConstituency, ElectionDay, ElectionTombstone, PoliticalParty
from app.models.evidence import EvidencePhoto
from app.models.geography import LGA, PollingUnit, State, Ward
from app.models.results import Result, ResultVersion
from app.services import coalition
from app.services import election_admin as admin_service
from app.services.agents import assign
from test_agent_lists import K1, K2, room  # noqa: F401
from test_coalition_agents import CHEDI, JPEG, run_jobs, sheet, stored_sheet, store_dir  # noqa: F401
from test_election_days import _open_now

TEST_DATE = date(2027, 1, 9)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@pytest.fixture
def boss(room, make_user, client_as):
    sa = make_user("super_admin", email="boss@example.com", full_name="Sola Super")
    return {"user": sa, "c": client_as(sa)}


def new_day(c, *, name="Rehearsal", when=TEST_DATE, is_test=True, request_id=None, status=201, **kw):
    r = c.post("/api/v1/election-days", json={"name": name, "date": when.isoformat(), "is_test": is_test,
                                               "request_id": request_id or str(uuid.uuid4()), **kw})
    assert r.status_code == status, r.text
    return r.json()


def add(c, day_id, kind, *, status=201, request_id=None, **kw):
    r = c.post(f"/api/v1/election-days/{day_id}/elections",
               json={"type": kind, "request_id": request_id or str(uuid.uuid4()), **kw})
    assert r.status_code == status, r.text
    return r.json()


def election_of(day_json, kind):
    return next(e for e in day_json["elections"] if e["type"] == kind)


def pu_photo_and_result(client, election_id, code, *, pdp=60, apc=40):
    reg = client.post("/api/v1/me/photos", json={
        "election_id": election_id, "client_id": str(uuid.uuid4()), "pu_code": code,
        "sha256": hashlib.sha256(JPEG).hexdigest(), "size": len(JPEG), "content_type": "image/jpeg",
        "captured_at": now_iso()})
    assert reg.status_code == 201, reg.text
    up = reg.json()["upload"]
    assert client.request(up["method"], up["url"], content=JPEG, headers=up["headers"]).status_code in (200, 201)
    assert client.post(f"/api/v1/me/photos/{reg.json()['id']}/uploaded").status_code == 200
    valid = pdp + apc
    fields = {"registered": 900, "accredited": valid, "issued": 900, "unused": 900 - valid, "spoiled": 0,
              "rejected": 0, "valid": valid, "used": valid}
    r = client.post("/api/v1/me/results", json={
        "election_id": election_id, "idempotency_key": str(uuid.uuid4()), "pu_code": code, "fields": fields,
        "parties": {"PDP": pdp, "APC": apc, "ADC": 0, "LP": 0, "NDC": 0, "OTHERS": 0},
        "photo_id": reg.json()["id"], "submitted_at": now_iso()})
    assert r.status_code == 201, r.text
    return r.json()


def populated_test_day(room, make_user, client_as, boss):
    """A TEST day with Governorship and State House of Assembly, a polling-unit
    agent (both elections) who checked in and sent a Governorship result with
    its photo, and a ward agent who sent the Governorship sheet."""
    db = room["db"]
    day = new_day(boss["c"])
    add(boss["c"], day["id"], "governorship")
    day = add(boss["c"], day["id"], "state_assembly")
    gov, sha = (db.get(Election, uuid.UUID(election_of(day, k)["id"])) for k in ("governorship", "state_assembly"))
    d = db.get(ElectionDay, uuid.UUID(day["id"]))
    pu = make_user("agent", phone="+2348031260001", full_name="Test PU Agent")
    assign(db, pu, room["pus"][K1], elections=[gov, sha], actor_id=room["admin"].id)
    ward = make_user("agent", phone="+2348031260002", full_name="Test Ward Agent", agent_type="ward")
    coalition.assign(db, ward, coalition.find_area(db, CHEDI, "ward"), d, actor_id=room["admin"].id)
    db.commit()
    _open_now(db, d)
    pc, wc = client_as(pu), client_as(ward)
    assert pc.post("/api/v1/me/check-in", json={"idempotency_key": str(uuid.uuid4()), "pu_code": K1,
                                                 "pressed_at": now_iso()}).status_code == 201
    pu_photo_and_result(pc, str(gov.id), K1)
    photo = stored_sheet(wc, gov, CHEDI)
    sheet(wc, gov, CHEDI, photo["id"], valid=100)
    run_jobs()
    db.expire_all()
    return {"day": d, "gov": gov, "sha": sha, "pu": pu, "ward": ward, "pc": pc, "wc": wc}


# --- Creating ----------------------------------------------------------------------------------------


def test_creating_a_day_and_elections_is_idempotent_validated_and_copies_the_party_list(room, boss):
    c, db = boss["c"], room["db"]
    key = str(uuid.uuid4())
    first = new_day(c, request_id=key)
    again = new_day(c, request_id=key, status=200)
    assert again["id"] == first["id"] and first["name"] == "TEST Rehearsal" and first["is_test"] is True
    # The party list comes from the latest real day (6 Feb), in its ballot order.
    feb = room["day2"]
    assert [p["code"] for p in first["parties"]] == [p.party.party_code for p in feb.parties]
    eid_key = str(uuid.uuid4())
    one = add(c, first["id"], "governorship", request_id=eid_key)
    two = add(c, first["id"], "governorship", request_id=eid_key, status=200)
    assert [e["type"] for e in one["elections"]] == [e["type"] for e in two["elections"]] == ["governorship"]
    r = c.post(f"/api/v1/election-days/{first['id']}/elections", json={"type": "governorship"})
    assert r.status_code == 409 and "already has a Governorship election" in r.json()["detail"]
    r = c.post(f"/api/v1/election-days/{first['id']}/elections", json={"type": "senate", "date": "2027-01-10"})
    assert r.status_code == 422 and "held on its day's date" in r.json()["detail"]
    gov = election_of(one, "governorship")
    assert gov["name"].startswith("TEST") and gov["tracked"] == ["ADC", "APC", "LP", "NDC", "PDP"]
    # Nothing on another day changed.
    assert db.scalar(select(func.count()).select_from(ElectionDay)) == 3


def test_a_day_with_no_party_list_cannot_take_an_election(room, boss):
    c, db = boss["c"], room["db"]
    # No real day with parties to copy from: build one with none.
    day = new_day(c, name="Empty", when=date(2027, 3, 13), is_test=False,
                  parties_from_day_id=str(new_day(c, name="Bare", when=date(2027, 3, 20), is_test=False)["id"]))
    db.execute(text("DELETE FROM election_day_parties WHERE election_day_id = :d"), {"d": day["id"]})
    db.commit()
    r = c.post(f"/api/v1/election-days/{day['id']}/elections", json={"type": "senate"})
    assert r.status_code == 422 and "no party list yet" in r.json()["detail"]


def test_preview_and_chosen_states_cover_what_the_services_create(room, boss):
    c, db = boss["c"], room["db"]
    day = new_day(c, name="Supplementary", when=date(2027, 3, 6), is_test=False)
    p = c.get(f"/api/v1/election-days/{day['id']}/elections/preview?type=governorship&states=20").json()
    # Kano kept; Kogi is off-cycle and the FCT has no governor (not contested), nothing else left out.
    assert (p["areas"], p["polling_units"], p["not_contested"]) == (1, 4, 2)
    assert db.scalar(select(func.count()).select_from(Election)
                     .where(Election.election_day_id == uuid.UUID(day["id"]))) == 0  # the preview saved nothing
    made = add(c, day["id"], "governorship", states=["KANO"])
    gov = election_of(made, "governorship")
    counts = c.get(f"/api/v1/elections/{gov['id']}/counts").json()
    assert (counts["areas"], counts["polling_units"]) == (p["areas"], p["polling_units"])
    # A real Senate election covers all its areas.
    r = c.post(f"/api/v1/election-days/{day['id']}/elections", json={"type": "senate", "states": ["KANO"]})
    assert r.status_code == 422 and "covers all its areas" in r.json()["detail"]
    sha = c.get(f"/api/v1/election-days/{day['id']}/elections/preview?type=state_assembly&states=22").json()
    assert sha["areas"] == 1 and sha["left_out"] >= 2  # Kogi's seat in, Kano's left out


def test_a_created_election_appears_like_a_seeded_one(room, make_user, client_as, boss):
    c, db = boss["c"], room["db"]
    day = new_day(c)
    made = add(c, day["id"], "governorship")
    gid = election_of(made, "governorship")["id"]
    days = c.get("/api/v1/results/days?archived=true").json()
    shown = next(d for d in days if d["id"] == day["id"])
    assert shown["is_test"] is True and [e["id"] for e in shown["elections"]] == [gid]
    assert c.get(f"/api/v1/elections/{gid}/results").status_code == 200
    inec = c.get(f"/api/v1/inec-comparison?election={gid}&level=nigeria").json()
    assert inec["counts"]["units"] == c.get(f"/api/v1/elections/{gid}/counts").json()["polling_units"] == 4
    assert c.get(f"/api/v1/agent-coverage?election={gid}").status_code == 200
    assert c.get(f"/api/v1/collation-results?election={gid}&level=ward&state=20").json()["totals"]["areas"] == 2
    agent = make_user("agent", phone="+2348031260100", full_name="New Agent")
    assign(db, agent, room["pus"][K2], elections=[db.get(Election, uuid.UUID(gid))], actor_id=room["admin"].id)
    db.commit()
    _open_now(db, db.get(ElectionDay, uuid.UUID(day["id"])))
    mine = client_as(agent).get("/api/v1/me/election-day").json()["elections"]
    assert [e["id"] for e in mine] == [gid]


# --- Managing ---------------------------------------------------------------------------------------


def test_rename_make_current_and_counts(room, make_user, client_as, boss):
    c, db = boss["c"], room["db"]
    sen = next(e for e in room["day1"].elections if e.election_type.value == "SENATORIAL")
    r = c.patch(f"/api/v1/elections/{sen.id}", json={"name": "Senate 2027 (rehearsal check)"})
    assert r.status_code == 200
    db.expire_all()
    assert sen.name == "Senate 2027 (rehearsal check)"
    assert c.post(f"/api/v1/elections/{sen.id}/current").status_code == 200
    db.expire_all()
    assert sen.is_current and room["day1"].is_current
    assert db.scalar(select(func.count()).select_from(Election).where(Election.is_current.is_(True))) == 1
    test = new_day(c)
    tg = election_of(add(c, test["id"], "governorship"), "governorship")
    r = c.post(f"/api/v1/elections/{tg['id']}/current")
    assert r.status_code == 409 and "test election cannot be current" in r.json()["detail"]
    c.patch(f"/api/v1/elections/{tg['id']}", json={"name": "Dry run"})
    assert db.get(Election, uuid.UUID(tg["id"])).name == "TEST Dry run"
    actions = set(db.scalars(select(AuditLog.action)))
    assert {"election.renamed", "election.made_current", "election_day.made_current"} <= actions


def test_the_party_list_locks_once_results_or_photos_arrive(room, make_user, client_as, boss):
    c, db = boss["c"], room["db"]
    t = populated_test_day(room, make_user, client_as, boss)
    parties = [{"code": p.party.party_code, "name": p.party.party_name} for p in t["day"].parties]
    r = c.put(f"/api/v1/election-days/{t['day'].id}/parties", json={"parties": list(reversed(parties))})
    assert r.status_code == 409 and "The party list is locked" in r.json()["detail"]
    r = c.put(f"/api/v1/elections/{t['gov'].id}/tracked", json={"codes": ["PDP", "APC"]})
    assert r.status_code == 409 and "tracked parties are locked" in r.json()["detail"]
    # Its sister election has nothing yet: its tracked parties can change.
    assert c.put(f"/api/v1/elections/{t['sha'].id}/tracked", json={"codes": ["PDP", "APC"]}).status_code == 200
    counts = c.get(f"/api/v1/elections/{t['gov'].id}/counts").json()
    assert (counts["results"], counts["collation_results"], counts["photos"], counts["polling_unit_agents"],
            counts["ward_agents"], counts["lga_agents"]) == (1, 1, 2, 1, 1, 0)
    assert counts["received"] is True and counts["party_lock"] and counts["tracked_lock"]


# --- Deleting -------------------------------------------------------------------------------------------


def test_only_super_admins_can_see_or_use_delete(room, make_user, client_as, boss):
    c, db = boss["c"], room["db"]
    day = new_day(c)
    gid = election_of(add(c, day["id"], "governorship"), "governorship")["id"]
    coord = client_as(make_user("coordinator", email="co@example.com", scope_lga_id=room["pus"][K1].ward.lga_id))
    for client, code in ((room["c"], 403), (coord, 403)):
        assert client.get(f"/api/v1/elections/{gid}/delete-plan").status_code == code
        assert client.post(f"/api/v1/elections/{gid}/delete", json={"confirm_name": "x", "reason": "xyz"}).status_code == code
        assert client.get(f"/api/v1/election-days/{day['id']}/delete-plan").status_code == code
        assert client.get("/api/v1/election-tombstones").status_code == code
    assert coord.get(f"/api/v1/elections/{gid}/counts").status_code == 403
    assert db.get(Election, uuid.UUID(gid)) is not None
    # The database refuses a non-super-admin actor too, whoever calls it.
    with SessionLocal() as s:
        with pytest.raises(DBAPIError, match="only an active super admin"):
            s.execute(text("SELECT purge_election(:e, :a, 'reason', :n, NULL)"),
                      {"e": gid, "a": room["admin"].id, "n": db.get(Election, uuid.UUID(gid)).name})


def _count(db, model, **where):
    stmt = select(func.count()).select_from(model)
    for k, v in where.items():
        stmt = stmt.where(getattr(model, k) == v)
    return db.scalar(stmt)


def test_deleting_a_test_election_removes_exactly_the_allow_list(room, make_user, client_as, boss, store_dir):
    c, db = boss["c"], room["db"]
    t = populated_test_day(room, make_user, client_as, boss)
    gov, sha = t["gov"], t["sha"]
    gov_name, sha_name, day_name = gov.name, sha.name, t["day"].name
    gov_id, sha_id, day_id = gov.id, sha.id, t["day"].id
    before = {"pus": _count(db, PollingUnit), "wards": _count(db, Ward), "lgas": _count(db, LGA),
              "states": _count(db, State), "users": _count(db, User), "parties": _count(db, PoliticalParty),
              "audit": _count(db, AuditLog), "real_areas": _count(db, ElectionConstituency, election_id=room["gov"].id),
              "sha_assignments": _count(db, AgentAssignment, election_id=sha_id)}
    files_before = sorted(p.name for p in store_dir.rglob("*.jpg"))
    assert len(files_before) == 2
    plan = c.get(f"/api/v1/elections/{gov_id}/delete-plan").json()
    # Checked in against the Governorship assignment, and the day has another election: the whole day must go.
    assert plan["blocker"] and "Delete the whole day instead" in plan["blocker"]
    r = c.post(f"/api/v1/elections/{gov_id}/delete", json={"confirm_name": gov_name, "reason": "rehearsal over"})
    assert r.status_code == 409 and "whole day" in r.json()["detail"]
    # The State House of Assembly election has no check-ins of its own: it can go alone.
    sha_plan = c.get(f"/api/v1/elections/{sha_id}/delete-plan").json()
    assert sha_plan["blocker"] is None and sha_plan["name"] == sha_name
    assert {l["key"]: l["count"] for l in sha_plan["lines"]}["agent_assignments"] == 1
    wrong = c.post(f"/api/v1/elections/{sha_id}/delete", json={"confirm_name": "TEST State", "reason": "done"})
    assert wrong.status_code == 409 and "exact name" in wrong.json()["detail"]
    done = c.post(f"/api/v1/elections/{sha_id}/delete", json={"confirm_name": sha_name, "reason": "done with it"})
    assert done.status_code == 200, done.text
    assert done.json()["counts"]["agent_assignments"] == 1 and done.json()["files_note"] == "No stored files."
    db.expire_all()
    assert db.get(Election, sha_id) is None
    assert _count(db, AgentAssignment, election_id=sha_id) == 0
    assert db.get(Election, gov_id) is not None  # its sister untouched
    assert _count(db, Result, election_id=gov_id) == 1
    # A result published on the live site (spec 8.21) does not stop the purge.
    db.execute(text("UPDATE results SET published_version_id = current_version_id, published_at = now() "
                    "WHERE election_id = :e"), {"e": gov_id})
    db.commit()
    # The whole day: everything of both elections and the day's own rows.
    dplan = c.get(f"/api/v1/election-days/{t['day'].id}/delete-plan").json()
    lines = {l["key"]: l["count"] for l in dplan["lines"]}
    assert dplan["blocker"] is None and [e["name"] for e in dplan["elections"]] == [gov_name]
    assert (lines["results"], lines["result_versions"], lines["photos"], lines["collation_results"],
            lines["collation_photos"], lines["check_ins"], lines["coalition_assignments"]) == (1, 1, 1, 1, 1, 1, 1)
    assert dplan["files"] == 2
    gone = c.post(f"/api/v1/election-days/{t['day'].id}/delete",
                  json={"confirm_name": day_name, "reason": "rehearsal finished"})
    assert gone.status_code == 200, gone.text
    assert gone.json()["files_note"] == "All 2 stored files removed."
    db.expire_all()
    assert db.get(ElectionDay, day_id) is None and db.get(Election, gov_id) is None
    for model in (Result, ResultVersion, EvidencePhoto, CollationResult, CollationPhoto):
        assert _count(db, model, election_id=gov_id) == 0
    assert _count(db, CoalitionAssignment, election_day_id=day_id) == 0
    assert sorted(p.name for p in store_dir.rglob("*.jpg")) == []
    after = {"pus": _count(db, PollingUnit), "wards": _count(db, Ward), "lgas": _count(db, LGA),
             "states": _count(db, State), "users": _count(db, User), "parties": _count(db, PoliticalParty),
             "real_areas": _count(db, ElectionConstituency, election_id=room["gov"].id)}
    assert {k: after[k] for k in after} == {k: before[k] for k in after}
    # A tombstone per deletion and an audit entry; the audit log only grew.
    tombs = c.get("/api/v1/election-tombstones").json()
    assert [(x["kind"], x["name"], x["reason"]) for x in tombs] == [
        ("day", day_name, "rehearsal finished"), ("election", sha_name, "done with it")]
    assert tombs[0]["deleted_by"] == "Sola Super" and tombs[0]["is_test"] is True
    assert _count(db, AuditLog) > before["audit"]
    assert {"election.deleted", "election_day.deleted", "election.files_removed"} <= set(db.scalars(select(AuditLog.action)))
    # The guards are back on: nobody else can delete what remains.
    triggers = dict(db.execute(text("SELECT tgname, tgenabled FROM pg_trigger WHERE NOT tgisinternal")).all())
    assert all(v == "O" for v in triggers.values())


def test_a_live_or_current_real_election_cannot_be_deleted(room, boss):
    c, db = boss["c"], room["db"]
    gov = room["gov"]
    _open_now(db, room["day2"])
    plan = c.get(f"/api/v1/elections/{gov.id}/delete-plan").json()
    assert "in progress" in plan["blocker"]
    r = c.post(f"/api/v1/elections/{gov.id}/delete", json={"confirm_name": gov.name, "reason": "mistake"})
    assert r.status_code == 409 and "in progress" in r.json()["detail"]
    pres = room["pres"]
    pres.is_current = True
    db.commit()
    assert "current election" in c.get(f"/api/v1/elections/{pres.id}/delete-plan").json()["blocker"]
    db.expire_all()
    assert db.get(Election, gov.id) is not None and db.get(Election, pres.id) is not None
    assert _count(db, ElectionTombstone) == 0


def test_a_real_election_outside_its_day_can_be_deleted_with_name_and_reason(room, boss):
    c, db = boss["c"], room["db"]
    day = new_day(c, name="Supplementary", when=date(2027, 3, 6), is_test=False)
    gid = election_of(add(c, day["id"], "governorship"), "governorship")["id"]
    name = db.get(Election, uuid.UUID(gid)).name
    short = c.post(f"/api/v1/elections/{gid}/delete", json={"confirm_name": name, "reason": "no"})
    assert short.status_code == 422
    ok = c.post(f"/api/v1/elections/{gid}/delete", json={"confirm_name": name, "reason": "created on the wrong day"})
    assert ok.status_code == 200 and ok.json()["is_test"] is False


def test_the_purge_is_all_or_nothing(room, make_user, client_as, boss, pg_engine):
    """A row outside the allow-list that still points at the election makes
    the purge fail: nothing is deleted, no tombstone, the guards stay on."""
    db = room["db"]
    t = populated_test_day(room, make_user, client_as, boss)
    db.commit()
    # A table only the owner can create (pg_engine: the owner's connection).
    with pg_engine.begin() as owner:
        owner.execute(text("CREATE TABLE purge_probe (election_id uuid REFERENCES elections(id))"))
        owner.execute(text("INSERT INTO purge_probe VALUES (:e)"), {"e": t["gov"].id})
    try:
        with SessionLocal() as s:
            with pytest.raises(DBAPIError, match="purge_probe"):
                s.execute(text("SELECT purge_election_day(:d, :a, 'reason here', :n, NULL)"),
                          {"d": t["day"].id, "a": boss["user"].id, "n": t["day"].name})
            s.rollback()
        db.expire_all()
        assert db.get(ElectionDay, t["day"].id) is not None
        assert _count(db, Result, election_id=t["gov"].id) == 1
        assert _count(db, ElectionTombstone) == 0
        triggers = dict(db.execute(text("SELECT tgname, tgenabled FROM pg_trigger WHERE NOT tgisinternal")).all())
        assert all(v == "O" for v in triggers.values())
        with SessionLocal() as s:
            with pytest.raises(DBAPIError, match="never deleted"):
                s.execute(text("DELETE FROM result_versions"))
    finally:
        db.rollback()
        with pg_engine.begin() as owner:
            owner.execute(text("DROP TABLE purge_probe"))


def test_tombstones_are_permanent_and_failed_files_are_kept_for_a_retry(room, make_user, client_as, boss, store_dir):
    c, db = boss["c"], room["db"]
    t = populated_test_day(room, make_user, client_as, boss)

    class Broken:
        def remove(self, key):
            raise OSError("storage unreachable")

    done = admin_service.delete_day(db, boss["user"], t["day"].id, confirm_name=t["day"].name,
                                    reason="rehearsal finished", storage=Broken(), ip=None)
    assert done.files_removed == 0 and len(done.files_failed) == 2
    tomb = c.get("/api/v1/election-tombstones").json()[0]
    assert tomb["files_note"] == "2 of 2 stored files could not be removed. Retry to try them again."
    assert len(list(store_dir.rglob("*.jpg"))) == 2
    retried = c.post(f"/api/v1/election-tombstones/{tomb['id']}/retry-files").json()
    assert retried["files_note"] == "All 2 stored files removed." and list(store_dir.rglob("*.jpg")) == []
    for sql in ("UPDATE election_tombstones SET reason = 'changed'", "DELETE FROM election_tombstones"):
        with SessionLocal() as s:
            with pytest.raises(DBAPIError):
                s.execute(text(sql))
                s.commit()


def test_the_purge_migration_goes_down_and_up(room, boss):
    """Additive: down removes only the tombstones table and the functions;
    up again restores them; the elections are untouched both ways."""
    from alembic import command

    from test_coalition_agents import _alembic

    db = room["db"]
    elections = db.scalar(select(func.count()).select_from(Election))
    db.close()
    cfg = _alembic()
    command.downgrade(cfg, "d1f3a5c7e9b2")
    with SessionLocal() as s:
        assert s.scalar(text("SELECT to_regclass('election_tombstones')")) is None
        assert s.scalar(text("SELECT count(*) FROM pg_proc WHERE proname LIKE 'purge_election%'")) == 0
        assert s.scalar(text("SELECT count(*) FROM elections")) == elections
    command.upgrade(cfg, "head")
    with SessionLocal() as s:
        assert s.scalar(text("SELECT count(*) FROM pg_proc WHERE proname LIKE 'purge_election%' AND prosecdef")) == 2
        assert s.scalar(text("SELECT count(*) FROM elections")) == elections
