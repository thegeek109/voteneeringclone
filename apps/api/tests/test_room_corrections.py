"""Spec 8.21: only approved results count; the room edits figures in the
review queue (a new version, the agent's kept); approved results are
published on the live site one by one or by area (needs a test database)."""

import uuid

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from app.models.agents import AuditLog
from app.models.results import Result, ResultStatus, ResultVersion
from test_reviews_api import (  # noqa: F401
    FIELDS, OTHER_LGA_PU, PARTIES, PU, SAME_WARD_PU, clean_result, count, flagged_result, lagos_day,
    local_photo_storage, review, room, totals,
)


def edit(client, result_id, version_id, *, fields=None, parties=None, reason="Agent typed 900 for 412",
         key=None, sn=None):
    return client.post(f"/api/v1/results/{result_id}/room-correction", json={
        "version_id": version_id, "idempotency_key": key or str(uuid.uuid4()),
        "fields": {**FIELDS, **(fields or {})}, "parties": {**PARTIES, **(parties or {})},
        "sn": sn, "reason": reason,
    })


def staff(client, result_id):
    r = client.get(f"/api/v1/results/{result_id}")
    assert r.status_code == 200, r.text
    return r.json()


def pdp(body):
    return next(p["votes"] for p in body["current_version"]["figures"]["parties"] if p["code"] == "PDP")


# --- Approval decides what counts -----------------------------------------------------------------


def test_totals_ignore_results_waiting_for_approval(db, room):
    _, flagged_id, flagged_version = flagged_result(room, db)
    _, clean_id, clean_version = clean_result(room, db, SAME_WARD_PU)
    counted, votes, statuses = totals(room["as_admin"])
    assert (counted, votes) == (0, 0)  # awaiting check and flagged never count
    assert statuses["awaiting_check"] + statuses["flagged"] == 2
    summary = room["as_admin"].get("/api/v1/results/summary").json()
    assert summary["coverage"]["waiting"] == 2
    assert review(room["as_admin"], clean_id, "checked", clean_version).status_code == 201
    counted, votes, _ = totals(room["as_admin"])
    assert (counted, votes) == (1, 190)
    # Results (national drill-down) says the same: approved in the votes, the rest waiting.
    area = room["as_admin"].get(f"/api/v1/elections/{room['election_id']}/results").json()["area"]
    assert (area["approved"], area["waiting"], area["reported"]) == (1, 1, 2)
    assert area["totals"]["PDP"] == 190


# --- The room's edit -------------------------------------------------------------------------------


def test_an_edit_replaces_the_shown_figures_and_keeps_the_agents_in_history(db, room):
    _, result_id, version_id = flagged_result(room, db)
    # The OCR read 418 accredited; the agent typed 900.
    r = edit(room["as_admin"], result_id, version_id, fields={"accredited": 418})
    assert r.status_code == 201, r.text
    body = r.json()
    current = body["current_version"]
    assert current["version_number"] == 2 and current["source"] == "room_correction"
    assert current["source_label"] == "Corrected by situation room"
    assert current["submitted_by"] == "Ada Admin" and current["change_reason"] == "Agent typed 900 for 412"
    assert current["figures"]["fields"]["accredited"] == 418 and pdp(body) == 190
    assert current["photo_id"] == body["versions"][0]["photo_id"]  # the same photo
    # The checks ran again on the new figures: no more over-voting, so it waits for approval.
    assert body["status"] == "awaiting_check"
    # The agent's version is kept exactly as sent, under History.
    original = body["versions"][0]
    assert original["source"] == "agent" and original["figures"]["fields"]["accredited"] == 900
    # Still needs approving; once approved, the room's figures are the ones counted.
    assert totals(room["as_admin"])[:2] == (0, 0)
    assert review(room["as_admin"], result_id, "checked", current["id"]).status_code == 201
    assert totals(room["as_admin"])[:2] == (1, 190)
    # PU page shows the room's figures as current, the agent's under its versions.
    pu = room["as_admin"].get(f"/api/v1/polling-units/{PU}").json()
    shown = next(e for e in pu["elections"] if e["id"] == room["election_id"])["result"]
    assert shown["current_version"]["source"] == "room_correction" and len(shown["versions"]) == 2
    # Audited with what changed and why.
    entry = db.scalar(select(AuditLog).where(AuditLog.action == "result.room_corrected"))
    assert entry.details["changed"] == ["accredited"]
    assert entry.details["before"]["accredited"] == 900 and entry.details["after"]["accredited"] == 418
    assert entry.details["reason"] == "Agent typed 900 for 412"


def test_a_failed_check_after_an_edit_warns_and_never_changes_a_figure(db, room):
    _, result_id, version_id = clean_result(room, db)
    r = edit(room["as_admin"], result_id, version_id, parties={"PDP": 300}, reason="Read again from the photo")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "flagged"  # parties no longer add up to total valid votes
    assert pdp(body) == 300
    assert any(f["kind"] != "info" for f in body["current_findings"])


def test_edit_rules_reason_scope_staleness_and_retries(db, room):
    _, result_id, version_id = flagged_result(room, db)
    for reason in ("", "   "):
        assert edit(room["as_admin"], result_id, version_id, reason=reason).status_code == 422
    assert edit(room["as_other_coord"], result_id, version_id).status_code == 403  # coordinators never edit
    unchanged = room["as_admin"].post(f"/api/v1/results/{result_id}/room-correction", json={
        "version_id": version_id, "idempotency_key": str(uuid.uuid4()),
        "fields": {**FIELDS, "accredited": 900}, "parties": PARTIES, "reason": "nothing"})
    assert unchanged.status_code == 422 and "same figures" in unchanged.json()["detail"]
    key = str(uuid.uuid4())
    first = edit(room["as_admin"], result_id, version_id, fields={"accredited": 412}, key=key)
    assert first.status_code == 201
    again = edit(room["as_admin"], result_id, version_id, fields={"accredited": 412}, key=key)
    assert again.status_code == 200  # a retry of the same save adds nothing
    assert count(db, ResultVersion, ResultVersion.result_id == uuid.UUID(result_id)) == 2
    stale = edit(room["as_admin"], result_id, version_id, fields={"accredited": 413})
    assert stale.status_code == 409 and "newer version" in stale.json()["detail"]
    # A rejected result must be reopened first.
    latest = first.json()["current_version"]["id"]
    assert review(room["as_admin"], result_id, "rejected", latest, "Wrong sheet").status_code == 201
    assert edit(room["as_admin"], result_id, latest, fields={"accredited": 411}).status_code == 409


def test_only_admins_and_super_admins_edit_coordinators_are_refused(db, room):
    """Spec 8.21 (changed 15 Dec 2026): the API refuses coordinators, in their
    scope or not, as the room's screens do; admins and super admins edit."""
    _, result_id, version_id = flagged_result(room, db)
    for who in ("as_coord", "as_other_coord"):
        r = edit(room[who], result_id, version_id, fields={"accredited": 418})
        assert r.status_code == 403, (who, r.text)
        assert r.json()["detail"] == "Only admins and super admins can edit results."
    # The screens get the same answer: no Edit for a coordinator, Edit for admins.
    pu_c = room["as_coord"].get(f"/api/v1/results/{result_id}").json()
    assert pu_c["can"]["edit"] is False and pu_c["can"]["check"] is True  # still approves
    assert room["as_admin"].get(f"/api/v1/results/{result_id}").json()["can"]["edit"] is True
    executive = room["make_user"]("executive", email="exec-edit@example.com")
    db.commit()
    assert edit(room["client_as"](executive), result_id, version_id).status_code == 403
    boss = room["client_as"](room["make_user"]("super_admin", email="super-edit@example.com"))
    r = edit(boss, result_id, version_id, fields={"accredited": 418})
    assert r.status_code == 201, r.text


def test_the_legal_team_cannot_edit(db, room):
    _, result_id, version_id = flagged_result(room, db)
    legal = room["make_user"]("legal", email="legal-edit@example.com")
    db.commit()
    r = edit(room["client_as"](legal), result_id, version_id, fields={"accredited": 412})
    assert r.status_code in (403, 404)


def test_the_append_only_guard_still_refuses_changes_to_a_version(db, room):
    _, result_id, version_id = flagged_result(room, db)
    assert edit(room["as_admin"], result_id, version_id, fields={"accredited": 412}).status_code == 201
    vid = uuid.UUID(version_id)
    for change in ({"figures": {"fields": {}, "parties": {}, "party_order": []}},
                   {"source": "room_correction"}, {"submitted_by_id": room["admin"].id}):
        with pytest.raises(DBAPIError, match="never edited"):
            db.execute(update(ResultVersion).where(ResultVersion.id == vid).values(**change))
        db.rollback()
    with pytest.raises(DBAPIError, match="never deleted"):
        db.execute(text("DELETE FROM result_versions WHERE id = :id"), {"id": vid})
    db.rollback()


# --- Publishing -------------------------------------------------------------------------------------


def publish(client, result_id, version_id=None):
    return client.post(f"/api/v1/results/{result_id}/publish", json={"version_id": version_id})


def test_only_an_approved_result_is_published_and_an_edit_unpublishes_it(db, room):
    _, result_id, version_id = clean_result(room, db)
    r = publish(room["as_admin"], result_id, version_id)
    assert r.status_code == 409 and "approve" in r.json()["detail"].lower()
    assert review(room["as_admin"], result_id, "checked", version_id).status_code == 201
    body = staff(room["as_admin"], result_id)
    assert body["live"]["published"] is False and body["live"]["label"] == "Approved, not published"
    assert body["can"]["publish"] is True
    assert publish(room["as_coord"], result_id, version_id).status_code == 403  # admins publish
    r = publish(room["as_admin"], result_id, version_id)
    assert r.status_code == 200 and r.json()["live"]["published"] is True
    assert publish(room["as_admin"], result_id, version_id).status_code == 200  # again: nothing new
    assert count(db, AuditLog, AuditLog.action == "result.published") == 1
    # Editing the approved result takes it off the live site, audited; it must be approved and published again.
    edited = edit(room["as_admin"], result_id, version_id, parties={"PDP": 189, "OTHERS": 26})
    assert edited.status_code == 201
    assert edited.json()["live"]["published"] is False
    assert edited.json()["status"] in ("awaiting_check", "flagged")  # needs approving again
    off = db.scalar(select(AuditLog).where(AuditLog.action == "result.unpublished"))
    assert off.details["automatic"] is True and off.details["because"] == "edited by the situation room"


def test_reopening_or_an_agent_correction_unpublishes(db, room):
    phone, result_id, version_id = clean_result(room, db)
    assert review(room["as_admin"], result_id, "checked", version_id).status_code == 201
    assert publish(room["as_admin"], result_id, version_id).status_code == 200
    assert review(room["as_admin"], result_id, "reopen", version_id, "Look again").status_code == 201
    db.expire_all()
    assert db.get(Result, uuid.UUID(result_id)).published_version_id is None
    assert review(room["as_admin"], result_id, "checked", version_id).status_code == 201
    assert publish(room["as_admin"], result_id, version_id).status_code == 200
    from test_reviews_api import send

    send(phone, PU, result_id=result_id, reason="Recounted", parties={"PDP": 191, "OTHERS": 24})
    db.expire_all()
    assert db.get(Result, uuid.UUID(result_id)).published_version_id is None
    becauses = [a.details["because"] for a in db.scalars(
        select(AuditLog).where(AuditLog.action == "result.unpublished").order_by(AuditLog.created_at))]
    assert becauses == ["result reopen", "a correction from the agent"]


def test_publish_all_approved_in_a_ward_counts_and_audits_once(db, room):
    ids = []
    for code in (PU, SAME_WARD_PU):
        _, rid, vid = clean_result(room, db, code)
        ids.append((rid, vid))
    _, waiting_id, _ = flagged_result(room, db, OTHER_LGA_PU)
    assert review(room["as_admin"], ids[0][0], "checked", ids[0][1]).status_code == 201
    assert review(room["as_admin"], ids[1][0], "checked", ids[1][1]).status_code == 201
    assert publish(room["as_admin"], ids[0][0], ids[0][1]).status_code == 200
    ward_id = str(room["geo"][PU].ward_id)
    params = {"election": room["election_id"], "level": "ward", "area": ward_id}
    preview = room["as_admin"].get("/api/v1/results-publishing/area", params=params).json()
    assert (preview["approved"], preview["unpublished"]) == (2, 1)
    body = {"election_id": room["election_id"], "area_level": "ward", "area_id": ward_id}
    assert room["as_coord"].post("/api/v1/results-publishing/area", json=body).status_code == 403
    done = room["as_admin"].post("/api/v1/results-publishing/area", json=body)
    assert done.status_code == 200 and done.json()["published_now"] == 1
    db.expire_all()
    assert all(db.get(Result, uuid.UUID(r)).published_version_id is not None for r, _ in ids)
    assert db.get(Result, uuid.UUID(waiting_id)).published_version_id is None  # not approved, other LGA
    rows = list(db.scalars(select(AuditLog).where(AuditLog.action == "result.published_area")))
    assert len(rows) == 1 and rows[0].details["count"] == 1 and rows[0].details["area_level"] == "ward"
    # The ward's polling-unit rows on Results say which are published.
    ward = room["as_admin"].get(f"/api/v1/elections/{room['election_id']}/results",
                                params={"within": [f"ward:{ward_id}"]})
    if ward.status_code == 200:
        rows = {c["code"]: c for c in ward.json()["children"]}
        assert rows[PU]["published"] and rows[SAME_WARD_PU]["published"]


def test_existing_checked_results_start_unpublished(db, room):
    _, result_id, version_id = clean_result(room, db)
    db.execute(update(ResultVersion).where(ResultVersion.id == uuid.UUID(version_id))
               .values(status=ResultStatus.CHECKED))
    db.commit()
    assert staff(room["as_admin"], result_id)["live"]["published"] is False


def test_the_migration_goes_down_and_up_and_the_guard_freezes_source(db, room):
    from alembic import command

    from app.db.session import SessionLocal
    from test_coalition_agents import _alembic

    _, result_id, version_id = flagged_result(room, db)
    assert edit(room["as_admin"], result_id, version_id, fields={"accredited": 418}).status_code == 201
    db.close()
    cfg = _alembic()
    command.downgrade(cfg, "b9d1f3a5c7e0")
    with SessionLocal() as s:
        cols = set(s.scalars(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'results'")))
        assert not {"published_version_id", "published_at", "published_by_id"} & cols
        vcols = set(s.scalars(text("SELECT column_name FROM information_schema.columns "
                                   "WHERE table_name = 'result_versions'")))
        assert "source" not in vcols
    command.upgrade(cfg, "head")
    with SessionLocal() as s:
        from alembic.script import ScriptDirectory
        assert s.scalar(text("SELECT version_num FROM alembic_version")) == ScriptDirectory.from_config(cfg).get_current_head()
        # Every version comes back as the agent's (the room's own marker is lost on the way down).
        assert s.scalar(text("SELECT count(*) FROM result_versions WHERE source <> 'agent'")) == 0
        with pytest.raises(DBAPIError, match="never edited"):
            s.execute(text("UPDATE result_versions SET source = 'room_correction'"))
