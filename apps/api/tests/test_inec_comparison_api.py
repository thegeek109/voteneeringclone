"""The INEC comparison pages: the four statuses, roll-ups that add up to the
units, scope, "Check INEC now" (cooldown, audit, pause, running pass) and
"Send to the review queue" (a review item only, never a figure). Needs a test
database."""

import copy
import importlib.util
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from app.models.agents import AuditLog
from app.models.election import Election
from app.models.geography import GeopoliticalZone, State
from app.models.inec import InecComparison, IrevReading, IrevSource
from app.models.jobs import Job, JobStatus
from app.models.results import Result, ResultStatus, ResultVersion
from app.services import inec, irev, irev_fetch
from app.services import inec_comparison as C
from app.services import results as result_service
from test_inec_api import lagos_day, local_photo_storage, now, put_on_irev, reading, room, send  # noqa: F401
from test_reviews_api import OTHER_LGA_PU, PU, SAME_WARD_PU, agent_for

INEC_ONLY_PU = "31-12-01-001"  # Mikang ward 01: on IReV, no agent result
QUIET_PU = "31-12-01-002"  # nothing from anyone
WAITING_PU = OTHER_LGA_PU  # Jos North: agent result, INEC has not posted it


@pytest.fixture(autouse=True)
def fresh_cache():
    C.clear_cache()
    yield
    C.clear_cache()


@pytest.fixture
def plateau(db, room):
    """Plateau in North Central, and one unit in each status:
    PU match (only the spoiled ballots differ, which these pages do not
    compare), SAME_WARD_PU differs (PDP +12, total +12), WAITING_PU waiting,
    INEC_ONLY_PU on IReV with no agent result, QUIET_PU nothing."""
    zone = db.scalar(select(GeopoliticalZone).where(GeopoliticalZone.code == "NC"))
    if zone is None:
        zone = GeopoliticalZone(code="NC", name="NORTH CENTRAL")
        db.add(zone)
        db.flush()
    db.execute(text("UPDATE states SET zone_id = :z WHERE code = '31'"), {"z": zone.id})
    db.commit()
    sent = {}
    for code in (PU, SAME_WARD_PU, WAITING_PU):
        sent[code] = send(agent_for(room, db, code), code)
    put_on_irev(db, room, PU, reading(fields={"spoiled": 4}))
    put_on_irev(db, room, SAME_WARD_PU, reading(parties={"PDP": 202}, fields={"valid": 407}, table_total=407))
    put_on_irev(db, room, INEC_ONLY_PU, reading())
    return sent


def area(client, room, level="nigeria", code=None):
    params = {"election": room["election_id"], "level": level}
    if code:
        params["id"] = code
    r = client.get("/api/v1/inec-comparison", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def unit(client, room, code):
    r = client.get(f"/api/v1/inec-comparison/units/{code}", params={"election": room["election_id"]})
    assert r.status_code == 200, r.text
    return r.json()


def adds_up(counts):
    return counts["match"] + counts["differs"] + counts["waiting"] + counts["no_agent"] == counts["units"]


# --- The rule ------------------------------------------------------------------------------


def line(kind, key, agent, irev_value, *, unsure=False):
    differs = irev_value is not None and agent != irev_value
    return {"kind": kind, "key": key, "agent": agent, "irev": irev_value, "differs": differs,
            "difference": None if irev_value is None else irev_value - agent, "missing": irev_value is None,
            "unsure": unsure}


def test_the_four_statuses_compare_party_figures_and_total_valid_votes_only():
    same = [line("party", "PDP", 10, 10), line("party", "APC", 5, 5), line("field", "valid", 15, 15)]
    assert inec.figures_status(True, True, same) == ("match", 0)
    # Another numbered line or the S/N differing is not a difference here.
    assert inec.figures_status(True, True, [*same, line("field", "spoiled", 3, 9), line("sn", "sn", 1, 2)]) == ("match", 0)
    assert inec.figures_status(True, True, [line("party", "PDP", 10, 13), *same[1:]]) == ("differs", 3)
    assert inec.figures_status(True, True, [*same[:2], line("field", "valid", 15, 9)]) == ("differs", 6)
    # INEC not posted, not read yet, or not read in full: waiting for INEC.
    assert inec.figures_status(True, False, []) == ("waiting", 0)
    assert inec.figures_status(True, True, [line("party", "PDP", 10, None), *same[1:]])[0] == "waiting"
    assert inec.figures_status(True, True, [line("party", "PDP", 10, 12, unsure=True), *same[1:]])[0] == "waiting"
    # No current agent result, whatever INEC has: no agent result.
    assert inec.figures_status(False, True, same) == ("no_agent", 0)
    assert inec.figures_status(False, False, []) == ("no_agent", 0)


def test_the_migration_backfill_gives_the_same_status_as_refresh(db, room, plateau):
    path = Path(__file__).parents[1] / "alembic" / "versions" / "b4d6f8a0c2e4_inec_figures_status.py"
    spec = importlib.util.spec_from_file_location("backfill", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    before = dict(db.execute(select(InecComparison.polling_unit_id,
                                    func.concat(InecComparison.figures_status, ":", InecComparison.figures_gap))).all())
    db.execute(text("UPDATE inec_comparisons SET figures_status = 'no_agent', figures_gap = 0"))
    db.execute(text(module.BACKFILL))
    after = dict(db.execute(select(InecComparison.polling_unit_id,
                                   func.concat(InecComparison.figures_status, ":", InecComparison.figures_gap))).all())
    db.rollback()
    assert after == before and sorted(set(before.values())) == ["differs:12", "match:0", "no_agent:0", "waiting:0"]


# --- Roll-ups -----------------------------------------------------------------------------


def test_every_level_adds_up_to_its_units_and_names_each_status(db, room, plateau):
    admin = room["as_admin"]
    top = area(admin, room)
    c = top["counts"]
    assert (c["units"], c["match"], c["differs"], c["waiting"], c["no_agent"]) == (6, 1, 1, 1, 3)
    assert c["compared"] == 2 and adds_up(c)
    # This governorship election (no election day) drills as the result pages
    # do: Nigeria > state > LGA > ward > polling unit, no zone level.
    assert top["path"] == ["nigeria", "state", "lga", "ward", "polling_unit"]
    assert top["child_level"] == "state" and [s["name"] for s in top["children"]] == ["Plateau"]
    assert top["children"][0]["code"] == "31" and top["children"][0]["sub"] == "2 local governments"
    assert top["check"]["scope"] == "election" and top["check"]["can_press"] is False  # not linked to IReV
    assert top["check"]["label"] == "Governorship"  # the election's type, not its full name
    assert "not linked to IReV" in top["check"]["reason"]
    assert "official" in top["notice"] and "agent-reported" in top["notice"]
    zone = admin.get("/api/v1/inec-comparison", params={"election": room["election_id"], "level": "zone", "id": "NC"})
    assert zone.status_code == 422 and "not a level of this election" in zone.json()["detail"]

    state = area(admin, room, "state", "31")
    assert state["area"]["zone"] == "North Central" and [c["level"] for c in state["crumbs"]] == ["nigeria", "state"]
    assert {ch["name"]: ch["counts"]["units"] for ch in state["children"]} == {"Jos North": 2, "Mikang": 4}
    assert all(adds_up(ch["counts"]) for ch in state["children"])
    assert sum(ch["counts"]["units"] for ch in state["children"]) == state["counts"]["units"] == 6
    lga = area(admin, room, "lga", "31-12")
    assert [w["code"] for w in lga["children"]] == ["31-12-02", "31-12-01"] or \
        sorted(w["code"] for w in lga["children"]) == ["31-12-01", "31-12-02"]
    ward = area(admin, room, "ward", "31-12-02")
    assert ward["child_level"] == "polling_unit"
    rows = {r["code"]: r for r in ward["children"]}
    assert rows[PU]["status"] == "match" and rows[PU]["status_label"] == "Match"
    assert rows[SAME_WARD_PU]["status"] == "differs" and rows[SAME_WARD_PU]["status_label"] == "Differs"
    assert (rows[SAME_WARD_PU]["agent_valid"], rows[SAME_WARD_PU]["inec_valid"]) == (395, 407)
    other = {r["code"]: r for r in area(admin, room, "ward", "31-12-01")["children"]}
    assert other[INEC_ONLY_PU]["status"] == "no_agent" and other[INEC_ONLY_PU]["inec_valid"] == 395
    assert other[QUIET_PU]["status_label"] == "No agent result"
    jos = {r["code"]: r for r in area(admin, room, "ward", "31-05-01")["children"]}
    assert jos[WAITING_PU]["status_label"] == "Waiting for INEC" and jos[WAITING_PU]["inec_valid"] is None

    # Votes: the units both sources have (match and differs), agent against INEC.
    votes = state["votes"]
    assert votes["units"] == 2
    pdp = next(p for p in votes["parties"] if p["code"] == "PDP")
    assert (pdp["agent"], pdp["inec"], pdp["difference"]) == (380, 392, 12)
    assert votes["total"] == {"agent": 790, "inec": 802, "difference": 12}
    assert [p["code"] for p in state["parties"]][-1] == "OTHERS"
    # Largest gaps: areas by share at Nigeria and zones, units below.
    assert top["gaps_kind"] == "areas" and top["gaps"][0]["text"] == "1 of 2 compared units differ"
    assert state["gaps_kind"] == "units" and [g["code"] for g in state["gaps"]] == [SAME_WARD_PU]
    assert "PDP +12 at INEC" in state["gaps"][0]["text"]


def test_a_rejected_agent_result_is_no_agent_result_even_when_inec_has_it(db, room, plateau):
    result = db.get(Result, uuid.UUID(plateau[PU]["result_id"]))
    version = db.get(ResultVersion, result.current_version_id)
    version.status = ResultStatus.REJECTED
    db.flush()
    inec.refresh(db, result.election_id, result.polling_unit_id, because="test")
    db.commit()
    assert unit(room["as_admin"], room, PU)["status"] == "no_agent"
    assert area(room["as_admin"], room)["counts"]["no_agent"] == 4


def test_answers_are_cached_per_area_and_scope(db, room, plateau):
    first = area(room["as_admin"], room, "state", "31")
    put_on_irev(db, room, WAITING_PU, reading())
    assert area(room["as_admin"], room, "state", "31")["counts"] == first["counts"]  # cached
    C.clear_cache()
    assert area(room["as_admin"], room, "state", "31")["counts"]["waiting"] == 0


# --- One unit ------------------------------------------------------------------------------


def test_the_unit_page_shows_both_sides_and_its_ward_differences(db, room, plateau):
    body = unit(room["as_admin"], room, SAME_WARD_PU)
    assert body["status"] == "differs" and body["status_label"] == "Differs"
    pdp = next(ln for ln in body["lines"] if ln["code"] == "PDP")
    assert (pdp["agent"], pdp["inec"], pdp["difference"]) == (190, 202, 12)
    assert all(ln["difference"] == 0 for ln in body["lines"] if ln["code"] != "PDP")
    assert body["total"] == {"code": "TOTAL", "name": "Total valid votes", "agent": 395, "inec": 407, "difference": 12}
    assert "PDP +12" in body["message"] and "Neither figure is changed" in body["message"]
    assert body["agent"]["photo"]["url"] and body["inec"]["copy"]["url"]
    assert [c["level"] for c in body["crumbs"]] == ["nigeria", "state", "lga", "ward", "polling_unit"]
    assert body["polling_unit"]["code"] == SAME_WARD_PU and body["polling_unit"]["zone"] == "North Central"
    assert (body["polling_unit"]["ward"], body["polling_unit"]["lga"], body["polling_unit"]["state"]) == (
        "Garkawa Central", "Mikang", "Plateau")
    assert body["ward_differences"] == {"count": 0, "previous": None, "next": None}
    texts = [h["text"] for h in body["history"]]
    assert "Agent confirmed the figures (version 1)." in texts
    assert "INEC copy found on IReV and stored." in texts
    assert "Comparison found a difference. No figure was changed." in texts
    assert body["review"]["can_send"] is True and body["check"]["scope"] == "polling_unit"
    # Viewing the photo and INEC's copy is audited.
    actions = set(db.scalars(select(AuditLog.action)))
    assert {"photo.viewed", "irev.document_viewed", "inec.comparison_viewed"} <= actions

    waiting = unit(room["as_admin"], room, WAITING_PU)
    assert waiting["status_label"] == "Waiting for INEC" and waiting["inec"] is None
    assert waiting["message"] == "The agent has confirmed this result. INEC has not posted this unit yet."
    assert all(ln["inec"] is None and ln["difference"] is None for ln in waiting["lines"])
    only = unit(room["as_admin"], room, INEC_ONLY_PU)
    assert only["status"] == "no_agent" and only["agent"] is None and only["inec"]["copy"]["url"]
    assert only["message"] == "INEC has posted this unit. No agent has confirmed a result for it yet."
    quiet = unit(room["as_admin"], room, QUIET_PU)
    assert quiet["inec"] is None and quiet["review"]["can_send"] is False


def test_previous_and_next_difference_stay_in_the_ward(db, room, plateau):
    # A second difference in the same ward: PU now differs too.
    put_on_irev(db, room, PU, reading(parties={"APC": 141}, fields={"valid": 396}, table_total=396),
                image=b"\xff\xd8\xff\xe0" + b"another" * 50 + b"\xff\xd9")
    body = unit(room["as_admin"], room, PU)
    assert body["status"] == "differs"
    assert body["ward_differences"] == {"count": 1, "previous": SAME_WARD_PU, "next": SAME_WARD_PU}


# --- Scope -----------------------------------------------------------------------------------


def test_a_coordinator_sees_only_their_area(db, room, plateau):
    jos = room["as_other_coord"]  # Jos North LGA
    top = area(jos, room)
    # As on the result pages: the deepest area holding every unit they may see
    # (Jos North's units here are all in one ward).
    assert top["moved_home"] is True and top["area"]["level"] == "ward" and top["area"]["code"] == "31-05-01"
    assert top["counts"]["units"] == 2 and top["counts"]["waiting"] == 1 and adds_up(top["counts"])
    beside = area(jos, room, "lga", "31-12")
    assert beside["moved_home"] is True and beside["crumbs"][-2]["name"] == "Jos North"
    assert beside["votes"]["units"] == 0  # Mikang's compared units are not theirs
    # Units outside their LGA do not exist for them; nor can they check or send there.
    assert jos.get(f"/api/v1/inec-comparison/units/{SAME_WARD_PU}",
                   params={"election": room["election_id"]}).status_code == 404
    assert jos.post(f"/api/v1/inec-comparison/units/{SAME_WARD_PU}/review",
                    json={"election_id": room["election_id"]}).status_code == 404
    assert jos.post("/api/v1/inec-comparison/check", json={
        "election_id": room["election_id"], "scope": "polling_unit", "code": SAME_WARD_PU}).status_code == 404
    mikang = area(room["as_coord"], room, "ward", "31-12-02")
    assert mikang["moved_home"] is False and len(mikang["children"]) == 2
    # Agents and the legal team do not get these pages.
    assert agent_for(room, db, QUIET_PU).get("/api/v1/inec-comparison").status_code == 403
    assert room["as_legal"].get("/api/v1/inec-comparison").status_code == 403


# --- Check INEC now --------------------------------------------------------------------------


def link_irev(db, room):
    election = db.get(Election, uuid.UUID(room["election_id"]))
    irev_fetch.set_source(db, election, "6a7f788adcbc755a763f082a", actor_id=room["admin"].id)
    db.commit()
    return election


def presses(db):
    return db.scalars(select(AuditLog).where(AuditLog.action == "inec.check_requested")
                      .order_by(AuditLog.created_at, AuditLog.id)).all()


def fetch_jobs(db):
    return db.scalars(select(Job).where(Job.kind == irev_fetch.FETCH).order_by(Job.created_at)).all()


def test_check_inec_now_queues_one_pass_then_waits_two_minutes(db, room, plateau):
    url = "/api/v1/inec-comparison/check"
    body = {"election_id": room["election_id"], "scope": "state", "code": "31"}
    # Not linked to IReV: nothing queued, the press is still recorded.
    r = room["as_admin"].post(url, json=body)
    assert r.status_code == 200 and r.json()["outcome"] == "not_linked"
    election = link_irev(db, room)

    first = room["as_admin"].post(url, json=body).json()
    assert first["outcome"] == "queued" and first["message"] == "Checking INEC for Plateau now."
    assert first["check"]["can_press"] is False and "You can check again at" in first["check"]["reason"]
    (job,) = fetch_jobs(db)
    # Every Plateau ward the election covers, agent results or not (INEC posts without them).
    assert len(job.payload["wards"]) == 3 and job.payload["scope"] == "state:31"
    # Pressed again at once (a double tap): nothing more is queued.
    again = room["as_admin"].post(url, json=body).json()
    assert again["outcome"] == "cooldown" and len(fetch_jobs(db)) == 1

    # While that pass is queued or running, any press is a no-op.
    later = C.press_check(db, room["admin"], election, "state", "31", ip=None, now=now() + timedelta(minutes=3))
    assert later["outcome"] == "running"
    job.status = JobStatus.DONE
    db.commit()
    # Within two minutes of the last accepted press: cooldown.
    soon = C.press_check(db, room["admin"], election, "state", "31", ip=None, now=now() + timedelta(seconds=60))
    assert soon["outcome"] == "cooldown" and soon["check"]["next_allowed_at"]
    # Another scope has its own cooldown: one unit.
    pu = C.press_check(db, room["admin"], election, "polling_unit", SAME_WARD_PU, ip=None)
    assert pu["outcome"] == "queued" and fetch_jobs(db)[-1].payload["wards"] == [str(room["geo"][SAME_WARD_PU].ward_id)]
    fetch_jobs(db)[-1].status = JobStatus.DONE
    db.commit()
    # After two minutes it can be pressed again.
    assert C.press_check(db, room["admin"], election, "state", "31", ip=None,
                         now=now() + timedelta(minutes=2, seconds=5))["outcome"] == "queued"

    # Every press is in the audit log, with who pressed it and what happened.
    logged = presses(db)
    assert len(logged) == 7
    assert all(p.actor_id == room["admin"].id for p in logged)
    assert sorted(p.details["outcome"] for p in logged) == sorted(
        ["not_linked", "queued", "cooldown", "running", "cooldown", "queued", "queued"])
    # The unit's press is in its history.
    assert "Checked INEC now." in [h["text"] for h in unit(room["as_admin"], room, SAME_WARD_PU)["history"]]


def test_check_respects_the_pause_and_the_roles(db, room, plateau):
    election = link_irev(db, room)
    source = db.get(IrevSource, election.id)
    source.paused_until = now() + timedelta(minutes=20)
    source.pause_reason = "HTTP 429 (too many requests)"
    db.commit()
    r = room["as_admin"].post("/api/v1/inec-comparison/check",
                              json={"election_id": room["election_id"], "scope": "election"}).json()
    assert r["outcome"] == "paused" and "IReV asked us to wait" in r["message"] and not fetch_jobs(db)
    source.paused_until = None
    source.enabled = False  # the switch: fetching off for this election
    db.commit()
    r = room["as_admin"].post("/api/v1/inec-comparison/check",
                              json={"election_id": room["election_id"], "scope": "election"}).json()
    assert r["outcome"] == "off" and not fetch_jobs(db)
    source.enabled = True
    db.commit()
    # A coordinator checks only their own area's wards, with their own cooldown.
    r = room["as_coord"].post("/api/v1/inec-comparison/check",
                              json={"election_id": room["election_id"], "scope": "election"}).json()
    assert r["outcome"] == "queued"
    mikang = {str(room["geo"][PU].ward_id), str(room["geo"][INEC_ONLY_PU].ward_id)}
    assert set(fetch_jobs(db)[-1].payload["wards"]) == mikang  # their LGA's wards only
    assert set(C.CHECK_ROLES) == {C.UserRole.COORDINATOR, C.UserRole.ADMIN, C.UserRole.SUPER_ADMIN}


# --- Send to the review queue --------------------------------------------------------------


def figures_now(db):
    versions = {str(v.id): (v.figures, v.sn) for v in db.scalars(select(ResultVersion))}
    readings = {str(r.id): (r.figures, r.table_total) for r in db.scalars(select(IrevReading))}
    return versions, readings, db.scalar(select(func.count()).select_from(ResultVersion))


def test_send_to_review_adds_a_review_item_and_changes_no_figure(db, room, plateau):
    url = f"/api/v1/inec-comparison/units/{SAME_WARD_PU}/review"
    before = figures_now(db)
    # A match has nothing to review.
    assert room["as_admin"].post(f"/api/v1/inec-comparison/units/{PU}/review",
                                 json={"election_id": room["election_id"]}).status_code == 409
    r = room["as_admin"].post(url, json={"election_id": room["election_id"]})
    assert r.status_code == 200, r.text
    assert r.json()["already"] is False and r.json()["sent"]["by"] == "Ada Admin"
    # Pressed twice: the same answer, no second item.
    again = room["as_admin"].post(url, json={"election_id": room["election_id"]}).json()
    assert again["already"] is True and again["sent"] == r.json()["sent"]
    db.expire_all()
    assert figures_now(db) == before

    result = db.get(Result, uuid.UUID(plateau[SAME_WARD_PU]["result_id"]))
    version = db.get(ResultVersion, result.current_version_id)
    found = [f for f in version.findings if f["code"] == "inec_differs"]
    assert len(found) == 1 and "PDP 190 vs 202 (+12 at INEC)" in found[0]["message"]
    assert version.status == ResultStatus.FLAGGED
    queue = room["as_admin"].get("/api/v1/results", params={"election": room["election_id"], "status": "flagged"}).json()
    item = next(i for i in queue["items"] if i["pu_code"] == SAME_WARD_PU)
    assert any(f["code"] == "inec_differs" for f in item["flags"])
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "inec.sent_to_review")) == 1
    # A re-check keeps it, like the findings about how a result arrived.
    result_service.recheck_version(db, {"version_id": str(version.id)}, None)
    db.commit()
    db.refresh(version)
    assert any(f["code"] == "inec_differs" for f in version.findings)
    page = unit(room["as_admin"], room, SAME_WARD_PU)
    assert page["review"] == {"can_send": False, "sent": r.json()["sent"]}
    assert "Sent to the review queue from the INEC comparison. No figure was changed." in [
        h["text"] for h in page["history"]]


def test_send_to_review_after_a_check_lists_it_as_new_since_the_check(db, room, plateau):
    result = db.get(Result, uuid.UUID(plateau[SAME_WARD_PU]["result_id"]))
    r = room["as_admin"].post(f"/api/v1/results/{result.id}/review",
                              json={"action": "checked", "version_id": str(result.current_version_id)})
    assert r.status_code in (200, 201), r.text
    room["as_admin"].post(f"/api/v1/inec-comparison/units/{SAME_WARD_PU}/review",
                          json={"election_id": room["election_id"]})
    db.expire_all()
    version = db.get(ResultVersion, result.current_version_id)
    assert version.status == ResultStatus.CHECKED  # a reviewer acted: the status stays
    assert version.new_findings_since_review == ["inec_differs"]


def test_a_missing_image_is_said_in_words_never_a_broken_link(db, room, plateau):
    from app.models.inec import IrevDocument
    from app.services.storage import get_storage

    doc = db.scalars(select(IrevDocument).where(IrevDocument.polling_unit_id == room["geo"][SAME_WARD_PU].id)).one()
    store = get_storage()
    (store.root / doc.storage_key).unlink()
    body = unit(room["as_admin"], room, SAME_WARD_PU)
    assert body["inec"]["copy"]["url"] is None
    assert body["inec"]["copy"]["error"] == C.UNAVAILABLE_COPY
    assert body["status"] == "differs" and body["total"]["inec"] == 407  # the figures are still shown

