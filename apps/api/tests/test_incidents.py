"""Incidents and danger alerts (spec 7 and 8.3): agents report for their own
polling unit or area on their day (offline-safe: a repeat with the same key
returns the first); photos are kept like EC8A photos; the room sees them
worst first, in scope (coordinators their LGA or ward; the legal team reads
only, never a phone number); "I am handling this", notes, resolve and reopen
with a note, "Send to legal desk"; every step append-only and audited; TEST
days labelled and never mixed; deleting a day takes its incidents (needs a
test database)."""

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.db.session import SessionLocal
from app.models.agents import AuditLog
from app.models.election import ElectionDay
from app.models.inec import Escalation
from app.models.incidents import Incident, IncidentEvent, IncidentPhoto
from app.services import incidents as service
from test_agent_lists import K1, K2, KN, room  # noqa: F401
from test_coalition_agents import CHEDI, JPEG, MUNICIPAL, coalition_agent, run_jobs, store_dir  # noqa: F401
from test_election_days import _open_now
from test_overlapping_days import make_test_day, pu_agent

API = "/api/v1"


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def report(client, *, kind="report", category="vote_buying", severity="serious", description="Money at the gate",
           photos=0, key=None, place=None, at=None, lat=None, lon=None):
    body = {"idempotency_key": key or str(uuid.uuid4()), "kind": kind, "reported_at": (at or now_utc()).isoformat(),
            "photos": photos, "place_code": place, "latitude": lat, "longitude": lon}
    if kind == "report":
        body |= {"category": category, "severity": severity, "description": description}
    return client.post(f"{API}/me/incidents", json=body)


def danger(client, **kw):
    return report(client, kind="danger", **kw)


@pytest.fixture
def day(room):
    """The presidential day, open now; an agent at K1 for the presidential election."""
    _open_now(room["db"], room["day1"])
    return room["day1"]


@pytest.fixture
def agent(room, make_user, client_as, day):
    a = pu_agent(room, make_user, "+2348031250001", K1, room["pres"])
    return {"user": a, "c": client_as(a)}


def coordinator(room, make_user, client_as, *, lga=None, ward=None, email="coord@example.com", name="Cole Coord"):
    u = make_user("coordinator", email=email, full_name=name, scope_lga_id=lga, scope_ward_id=ward)
    return u, client_as(u)


def municipal(room):
    return room["pus"][K1].ward.lga


def back_to_16_jan(room):
    """The real presidential day back on its own date, so a test day can be open now."""
    from datetime import date

    from app.services import election_days as days

    d = date(2027, 1, 16)
    starts = datetime(2027, 1, 16, 6, 0, tzinfo=timezone.utc)
    days.update_day(room["db"], room["day1"], day_date=d, starts_at=starts, late_at=starts + timedelta(hours=2),
                    ends_at=starts + timedelta(hours=29), actor_id=None)
    room["db"].commit()


def open_test_day(room, make_user, client_as, phone="+2348031250003"):
    tday, tpres = make_test_day(room["db"], "TEST Rehearsal", now_utc() - timedelta(hours=1))
    return tday, client_as(pu_agent(room, make_user, phone, K2, tpres))


# --- The agent -----------------------------------------------------------------------------------------


def test_an_agent_reports_an_incident_at_their_polling_unit_and_a_retry_returns_the_first(room, agent):
    key, pressed = str(uuid.uuid4()), now_utc()
    r = report(agent["c"], key=key, place=K1, lat=12.0, lon=8.5, at=pressed)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["ref"].startswith("INC-") and body["title"] == "Vote buying" and body["status_label"] == "New"
    assert body["severity_label"] == "Serious" and body["is_test"] is False
    again = report(agent["c"], key=key, place=K1, lat=12.0, lon=8.5, at=pressed)
    assert again.status_code == 200 and again.json()["id"] == body["id"]
    db = room["db"]
    db.expire_all()
    row = db.get(Incident, uuid.UUID(body["id"]))
    assert row.level == "polling_unit" and row.polling_unit_id == room["pus"][K1].id
    assert row.election_day_id == room["day1"].id
    assert db.scalar(select(func.count()).select_from(Incident)) == 1
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "incident.reported")) == 1
    # The same key with other content is refused.
    assert report(agent["c"], key=key, description="Something else").status_code == 409
    mine = agent["c"].get(f"{API}/me/incidents").json()
    assert [m["id"] for m in mine] == [body["id"]]
    assert mine[0]["text"].startswith("Received. Waiting")


def test_the_server_finds_the_polling_unit_when_the_phone_sends_none(room, agent):
    r = report(agent["c"])
    assert r.status_code == 201, r.text
    room["db"].expire_all()
    assert room["db"].get(Incident, uuid.UUID(r.json()["id"])).polling_unit_id == room["pus"][K1].id


def test_reports_are_refused_for_another_polling_unit_or_with_no_day(room, agent, make_user, client_as):
    assert report(agent["c"], place=K2).status_code == 403
    stranger = client_as(make_user("agent", phone="+2348031250009", full_name="No List"))
    assert report(stranger).status_code == 403
    # The day closes: nothing in progress, nothing that held the press time.
    db = room["db"]
    d = room["day1"]
    d.starts_at, d.late_at, d.ends_at = now_utc() + timedelta(days=5), now_utc() + timedelta(days=5, hours=2), \
        now_utc() + timedelta(days=6)
    db.commit()
    r = report(agent["c"])
    assert r.status_code == 409 and "no election day in progress" in r.json()["detail"]


def test_a_report_made_before_the_day_closed_is_taken_up_to_24_hours_later(room, agent):
    db = room["db"]
    d = room["day1"]
    pressed = now_utc() - timedelta(hours=3)
    d.starts_at, d.late_at, d.ends_at = pressed - timedelta(hours=5), pressed - timedelta(hours=4), \
        now_utc() - timedelta(hours=1)
    db.commit()
    r = report(agent["c"], at=pressed)
    assert r.status_code == 201, r.text


def test_the_form_is_checked_in_words(agent):
    r = report(agent["c"], category="weather")
    assert r.status_code == 422 and r.json()["detail"] == "Choose what happened."
    r = report(agent["c"], severity="huge")
    assert "how serious" in r.json()["detail"]
    r = report(agent["c"], description="   ")
    assert r.json()["detail"] == "Describe briefly what happened."
    assert report(agent["c"], photos=4).status_code == 422


def test_a_danger_alert_is_critical_and_never_refused_for_a_phone_clock_ahead(room, agent):
    r = danger(agent["c"], at=now_utc() + timedelta(hours=3), lat=12.0, lon=8.5)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["kind"] == "danger" and body["severity"] == "critical" and body["title"] == "Danger alert (button)"
    room["db"].expire_all()
    row = room["db"].get(Incident, uuid.UUID(body["id"]))
    assert row.clock_ahead is True
    assert room["db"].scalar(select(func.count()).select_from(AuditLog)
                             .where(AuditLog.action == "incident.danger_alert")) == 1


def test_ward_and_lga_agents_report_for_their_area(room, make_user, client_as, day):
    ward = coalition_agent(room, make_user, "Wara Ward", "+2348031250101", "ward", CHEDI, day)
    lga = coalition_agent(room, make_user, "Lola Lga", "+2348031250102", "lga", MUNICIPAL, day)
    r = report(client_as(ward))
    assert r.status_code == 201, r.text
    r2 = danger(client_as(lga), place=MUNICIPAL)
    assert r2.status_code == 201, r2.text
    db = room["db"]
    db.expire_all()
    w = db.get(Incident, uuid.UUID(r.json()["id"]))
    lg = db.get(Incident, uuid.UUID(r2.json()["id"]))
    assert (w.level, w.ward_id is not None, w.polling_unit_id) == ("ward", True, None)
    assert (lg.level, lg.ward_id, lg.lga_id) == ("lga", None, municipal(room).id)
    assert danger(client_as(lga), place=CHEDI).status_code == 403  # not their area


# --- Photos -----------------------------------------------------------------------------------------------


def photo_body(data=JPEG, **kw):
    return {"client_id": str(uuid.uuid4()), "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
            "content_type": "image/jpeg", "captured_at": now_utc().isoformat(), **kw}


def send_photo(c, incident_id, data=JPEG):
    r = c.post(f"{API}/me/incidents/{incident_id}/photos", json=photo_body(data))
    assert r.status_code == 201, r.text
    p = r.json()
    up = p["upload"]
    assert c.request(up["method"], up["url"], content=data, headers=up["headers"]).status_code in (200, 201)
    assert c.post(f"{API}/me/incident-photos/{p['id']}/uploaded").status_code == 200
    return p


def test_photos_follow_the_report_are_checked_and_never_more_than_said(room, agent, store_dir):
    inc = report(agent["c"], photos=1).json()
    p = send_photo(agent["c"], inc["id"])
    again = agent["c"].post(f"{API}/me/incidents/{inc['id']}/photos", json=photo_body())
    assert again.status_code == 409 and "already has its 1 photo" in again.json()["detail"]
    run_jobs()
    db = room["db"]
    db.expire_all()
    row = db.get(IncidentPhoto, uuid.UUID(p["id"]))
    assert row.status == "stored" and row.sha256_verified is True
    assert agent["c"].get(f"{API}/me/incidents").json()[0]["photos_received"] == 1
    # What it was registered with never changes; it is never deleted.
    with pytest.raises(DBAPIError):
        with SessionLocal() as s:
            s.execute(text("UPDATE incident_photos SET sha256 = :x WHERE id = :i"), {"x": "b" * 64, "i": row.id})
            s.commit()
    with pytest.raises(DBAPIError):
        with SessionLocal() as s:
            s.execute(text("DELETE FROM incident_photos WHERE id = :i"), {"i": row.id})
            s.commit()


def test_only_the_reporting_agent_adds_photos(room, agent, make_user, client_as, store_dir):
    inc = report(agent["c"], photos=2).json()
    other = client_as(pu_agent(room, make_user, "+2348031250002", K2, room["pres"]))
    assert other.post(f"{API}/me/incidents/{inc['id']}/photos", json=photo_body()).status_code == 404


# --- The room -------------------------------------------------------------------------------------------------


def test_the_room_sees_danger_alerts_first_and_the_banner_until_someone_takes_it(room, agent, make_user,
                                                                                    client_as):
    low = report(agent["c"], severity="low").json()
    crit = report(agent["c"], severity="critical", category="violence").json()
    alert = danger(agent["c"]).json()
    admin = room["c"]
    listed = admin.get(f"{API}/incidents").json()
    assert [i["id"] for i in listed["items"]] == [alert["id"], crit["id"], low["id"]]
    counts = {f["id"]: f["count"] for f in listed["filters"]}
    assert counts == {"open": 3, "critical": 2, "mine": 0, "resolved": 0, "all": 3}
    banner = admin.get(f"{API}/incidents/alerts").json()
    assert banner["total"] == 1 and banner["items"][0]["id"] == alert["id"]
    assert banner["items"][0]["agent_phone"] == agent["user"].phone

    r = admin.post(f"{API}/incidents/{alert['id']}/take")
    assert r.status_code == 200 and r.json()["handled_by"] == "Ada Admin"
    assert admin.get(f"{API}/incidents/alerts").json()["total"] == 0
    assert admin.post(f"{API}/incidents/{alert['id']}/take").status_code == 200  # twice: once
    mine = admin.get(f"{API}/incidents?show=mine").json()
    assert [i["id"] for i in mine["items"]] == [alert["id"]] and mine["items"][0]["handled_by_me"] is True
    # The agent sees someone has taken it (no staff name).
    seen = [m for m in agent["c"].get(f"{API}/me/incidents").json() if m["id"] == alert["id"]][0]
    assert seen["status"] == "handling" and "Someone in the situation room" in seen["text"]
    assert "Ada" not in seen["text"]


def test_notes_resolve_and_reopen_need_words_and_are_kept(room, agent):
    inc = report(agent["c"]).json()
    admin = room["c"]
    assert admin.post(f"{API}/incidents/{inc['id']}/notes", json={"note": " "}).status_code == 422
    assert admin.post(f"{API}/incidents/{inc['id']}/notes", json={"note": "Called the agent"}).status_code == 200
    assert admin.post(f"{API}/incidents/{inc['id']}/resolve", json={}).status_code == 422
    r = admin.post(f"{API}/incidents/{inc['id']}/resolve", json={"note": "Police came, crowd left"})
    assert r.status_code == 200 and r.json()["status"] == "resolved"
    assert admin.post(f"{API}/incidents/{inc['id']}/take").status_code == 409
    assert admin.post(f"{API}/incidents/{inc['id']}/reopen", json={}).status_code == 422
    r = admin.post(f"{API}/incidents/{inc['id']}/reopen", json={"note": "Agent says they are back"})
    assert r.status_code == 200 and r.json()["status"] == "handling"
    detail = admin.get(f"{API}/incidents/{inc['id']}").json()
    assert [e["kind"] for e in detail["events"]] == ["reported", "note", "resolved", "reopened"]
    assert detail["events"][2]["text"] == "Resolved by Ada Admin: “Police came, crowd left”"
    db = room["db"]
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.entity_id == inc["id"])))
    assert {"incident.reported", "incident.note", "incident.resolved", "incident.reopened",
            "incident.viewed"} <= actions
    # History is never edited or deleted; what the agent sent never changes.
    for sql in ("UPDATE incident_events SET note = 'x'", "DELETE FROM incident_events",
                "UPDATE incidents SET description = 'changed'", "DELETE FROM incidents"):
        with pytest.raises(DBAPIError):
            with SessionLocal() as s:
                s.execute(text(sql))
                s.commit()


def test_coordinators_see_and_handle_only_their_area(room, agent, make_user, client_as):
    inc = danger(agent["c"]).json()
    _, inside = coordinator(room, make_user, client_as, lga=municipal(room).id)
    bichi = room["pus"][KN].ward.lga
    _, outside = coordinator(room, make_user, client_as, lga=bichi.id, email="far@example.com", name="Far Coord")
    _, ward_c = coordinator(room, make_user, client_as, ward=room["pus"][K1].ward_id, email="w@example.com",
                            name="Ward Coord")
    assert [i["id"] for i in inside.get(f"{API}/incidents").json()["items"]] == [inc["id"]]
    assert inside.get(f"{API}/incidents/alerts").json()["total"] == 1
    assert outside.get(f"{API}/incidents").json()["items"] == []
    assert outside.get(f"{API}/incidents/alerts").json()["total"] == 0
    assert outside.get(f"{API}/incidents/{inc['id']}").status_code == 404
    assert outside.post(f"{API}/incidents/{inc['id']}/take").status_code == 404
    assert ward_c.get(f"{API}/incidents/{inc['id']}").status_code == 200
    assert inside.post(f"{API}/incidents/{inc['id']}/take").json()["handled_by"] == "Cole Coord"


def test_a_ward_coordinator_never_sees_an_lga_agents_report(room, make_user, client_as, day):
    lga = coalition_agent(room, make_user, "Lola Lga", "+2348031250102", "lga", MUNICIPAL, day)
    inc = danger(client_as(lga)).json()
    _, ward_c = coordinator(room, make_user, client_as, ward=room["pus"][K1].ward_id)
    _, lga_c = coordinator(room, make_user, client_as, lga=municipal(room).id, email="l@example.com", name="L C")
    assert ward_c.get(f"{API}/incidents/{inc['id']}").status_code == 404
    assert lga_c.get(f"{API}/incidents/{inc['id']}").status_code == 200


def test_the_legal_team_reads_without_phone_numbers_and_cannot_act(room, agent, make_user, client_as, store_dir):
    inc = report(agent["c"], photos=1).json()
    p = send_photo(agent["c"], inc["id"])
    legal = client_as(make_user("legal", email="counsel@example.com", full_name="Lola Counsel"))
    detail = legal.get(f"{API}/incidents/{inc['id']}").json()
    assert detail["agent"]["phone"] is None and detail["can_act"] is False
    assert legal.get(f"{API}/incidents").json()["items"][0]["agent"]["phone"] is None
    for path, body in (("take", None), ("notes", {"note": "x"}), ("resolve", {"note": "x"}),
                       ("legal", {"urgency": "act_now", "reason": "x"})):
        assert legal.post(f"{API}/incidents/{inc['id']}/{path}", json=body).status_code == 403, path
    view = legal.get(f"{API}/incident-photos/{p['id']}/view")
    assert view.status_code == 200
    assert room["db"].scalar(select(func.count()).select_from(AuditLog)
                             .where(AuditLog.action == "incident_photo.viewed")) == 1


def test_send_to_legal_desk_opens_one_case_linked_to_the_incident(room, agent):
    inc = report(agent["c"], severity="critical", category="ballot_snatching").json()
    admin = room["c"]
    r = admin.post(f"{API}/incidents/{inc['id']}/legal", json={"urgency": "act_now", "reason": "Box taken at 14:00"})
    assert r.status_code == 201, r.text
    case = r.json()
    assert case["case"].startswith("ESC-") and case["election_id"] == str(room["pres"].id)
    again = admin.post(f"{API}/incidents/{inc['id']}/legal", json={"urgency": "act_now", "reason": "again"})
    assert again.status_code == 200 and again.json()["case"] == case["case"]
    db = room["db"]
    db.expire_all()
    esc = db.get(Escalation, uuid.UUID(case["escalation_id"]))
    assert esc.incident_id == uuid.UUID(inc["id"]) and inc["ref"] in esc.reason
    detail = admin.get(f"{API}/incidents/{inc['id']}").json()
    assert detail["escalations"] == [case["case"]]
    assert detail["events"][-1]["kind"] == "sent_to_legal" and case["case"] in detail["events"][-1]["text"]


def test_a_test_days_incidents_are_labelled_and_never_mixed_with_the_real_day(room, make_user, client_as, day):
    real_agent = client_as(pu_agent(room, make_user, "+2348031250001", K1, room["pres"]))
    assert report(real_agent).status_code == 201
    back_to_16_jan(room)
    tday, test_agent = open_test_day(room, make_user, client_as)
    r = report(test_agent)
    assert r.status_code == 201, r.text
    assert r.json()["is_test"] is True
    admin = room["c"]
    real = admin.get(f"{API}/incidents?day={room['day1'].id}").json()
    test = admin.get(f"{API}/incidents?day={tday.id}").json()
    assert real["day"]["is_test"] is False and [i["is_test"] for i in real["items"]] == [False]
    assert test["day"]["is_test"] is True and [i["is_test"] for i in test["items"]] == [True]
    assert {i["id"] for i in real["items"]}.isdisjoint({i["id"] for i in test["items"]})
    # The room's default day is never a test day.
    default = admin.get(f"{API}/incidents").json()["day"]
    assert default is None or default["id"] != str(tday.id)


def test_deleting_a_test_day_takes_its_incidents_and_events(room, make_user, client_as, store_dir):
    db = room["db"]
    tday, test_agent = open_test_day(room, make_user, client_as)
    inc = report(test_agent, photos=1).json()
    send_photo(test_agent, inc["id"])
    room["c"].post(f"{API}/incidents/{inc['id']}/take")
    boss = make_user("super_admin", email="boss@example.com", full_name="Big Boss")
    tday_id = tday.id
    db.expire_all()
    out = db.execute(text("SELECT purge_election_day(:d, :a, 'clearing the rehearsal', 'TEST Rehearsal', NULL)"),
                     {"d": tday_id, "a": boss.id}).scalar()
    db.commit()
    assert out["counts"]["incidents"] == 1 and out["counts"]["incident_photos"] == 1
    assert any(k.startswith("incident/") for k in out["storage_keys"])
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(Incident)) == 0
    assert db.scalar(select(func.count()).select_from(IncidentEvent)) == 0
    assert db.scalar(select(func.count()).select_from(IncidentPhoto)) == 0
    assert db.get(ElectionDay, tday_id) is None


def test_an_agent_with_an_incident_is_kept_by_remove_agents(room, agent):
    from app.services.agent_removal import plan as plan_removal

    report(agent["c"])
    plan = plan_removal(room["db"])
    skipped = {s.id: s for s in plan.skipped}
    assert agent["user"].id in skipped
    assert any(k.startswith("incidents.") for k in skipped[agent["user"].id].history)


def test_pu_detail_lists_the_units_incidents(room, agent):
    inc = report(agent["c"]).json()
    detail = room["c"].get(f"{API}/polling-units/{K1}?election={room['pres'].id}").json()
    assert [i["id"] for i in detail["incidents"]] == [inc["id"]]


def test_the_evidence_pack_holds_the_units_incidents_and_their_photos(room, agent, store_dir):
    import io
    import json
    import zipfile

    inc = report(agent["c"], photos=1, description="Crowd at the gate").json()
    send_photo(agent["c"], inc["id"])
    r = room["c"].get(f"{API}/inec/polling-units/{K1}/evidence-pack", params={"election": str(room["pres"].id)})
    assert r.status_code == 200, r.text
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert "incidents.txt" in names and f"incident-{inc['ref']}-photo-1.jpg" in names
    assert z.read(f"incident-{inc['ref']}-photo-1.jpg") == JPEG
    assert "Crowd at the gate" in z.read("incidents.txt").decode()
    manifest = json.loads(z.read("manifest.json"))
    photo = [f for f in manifest["files"] if f["file"].startswith("incident-")][0]
    assert photo["sha256"] == photo["registered_sha256"] == hashlib.sha256(JPEG).hexdigest()


def test_the_overview_counts_open_incidents_and_puts_danger_alerts_first(room, agent):
    from app.services import situation

    situation.clear_cache()
    danger(agent["c"])
    report(agent["c"], severity="critical", category="violence")
    report(agent["c"], severity="low")
    s = room["c"].get(f"{API}/situation", params={"election": str(room["pres"].id)}).json()
    assert s["incidents"] == {"open": 3, "critical": 2, "danger": 1}
    assert [a["kind"] for a in s["attention"][:2]] == ["danger", "incident"]
    assert s["attention"][0]["href"].startswith("/room/incidents?election=")


def test_the_incidents_migration_goes_down_and_up(room, agent):
    from alembic import command

    from test_coalition_agents import _alembic

    report(agent["c"])
    room["db"].close()
    cfg = _alembic()
    command.downgrade(cfg, "9a3c5e7f1b2d")
    with SessionLocal() as s:
        for table in ("incidents", "incident_events", "incident_photos"):
            assert s.scalar(text(f"SELECT to_regclass('{table}')")) is None
        assert s.scalar(text("SELECT count(*) FROM information_schema.columns WHERE table_name = 'escalations' "
                             "AND column_name = 'incident_id'")) == 0
        body = s.scalar(text("SELECT prosrc FROM pg_proc WHERE proname = 'purge_election_day'"))
        assert "incidents" not in body
        assert s.scalar(text("SELECT count(*) FROM pg_proc WHERE proname LIKE 'purge_election%' AND prosecdef")) == 2
    command.upgrade(cfg, "head")
    with SessionLocal() as s:
        assert s.scalar(text("SELECT to_regclass('incidents')")) is not None
        assert "DELETE FROM incidents" in s.scalar(text("SELECT prosrc FROM pg_proc WHERE proname = 'purge_election_day'"))
        guards = s.scalar(text("SELECT prosrc FROM pg_proc WHERE proname = '_purge_guards'"))
        assert "incidents_fixed" in guards and "incident_photos_fixed" in guards and "evidence_photos_fixed" in guards
        triggers = set(s.scalars(text("SELECT tgname FROM pg_trigger WHERE tgname LIKE 'incident%'")))
        assert triggers == {"incidents_fixed", "incident_events_append_only", "incident_photos_fixed"}
