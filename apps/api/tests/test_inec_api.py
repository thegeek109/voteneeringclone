"""INEC comparison through the API: statuses kept up to date as either side
changes, explanations cleared, the legal role, escalation history, the
evidence pack and the load-irev test data (needs a test database)."""

import copy
import csv
import hashlib
import io
import json
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.agents import AuditLog
from app.models.election import Election
from app.models.inec import EscalationEvent, InecComparison, IrevDocument, IrevReading
from app.services import elections as election_service
from app.services import irev, photo_jobs
from app.services.elections import load_election
from app.services.ocr import FakeOcrProvider
from app.services.storage import get_storage
from app.worker import Worker
from conftest import current_election_id
from test_reviews_api import FIELDS, OTHER_LGA_PU, PARTIES, PU, SAME_WARD_PU, agent_for, with_photo

DATA = Path(__file__).parent / "sample-data"
SAMPLE = json.loads((DATA / "test-election.json").read_text(encoding="utf-8"))
IMAGE = (DATA / "tiny-sheet.jpg").read_bytes()


def now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def local_photo_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_provider", "local")
    monkeypatch.setattr(settings, "storage_local_dir", tmp_path / "uploads")


@pytest.fixture(autouse=True)
def lagos_day(monkeypatch):
    monkeypatch.setattr(election_service, "lagos_today",
                        lambda now=None: date.fromisoformat(SAMPLE["election_date"]))


@pytest.fixture
def room(db, geo, make_user, client_as):
    spec = copy.deepcopy(SAMPLE)
    election_id = str(load_election(db, spec, actor_id=None).election_id)
    db.commit()
    admin = make_user("admin", email="inec-admin@example.com", full_name="Ada Admin")
    superadmin = make_user("super_admin", email="inec-super@example.com", full_name="Sam Super")
    legal = make_user("legal", email="counsel@example.com", full_name="Lola Counsel")
    in_scope = make_user("coordinator", email="mikang@example.com", full_name="Mikang Coordinator",
                         scope_lga_id=geo[PU].ward.lga_id)
    out_scope = make_user("coordinator", email="josnorth@example.com", full_name="Jos North Coordinator",
                          scope_lga_id=geo[OTHER_LGA_PU].ward.lga_id)
    return {
        "geo": geo, "election_id": election_id, "admin": admin, "legal": legal,
        "as_admin": client_as(admin), "as_super": client_as(superadmin), "as_legal": client_as(legal),
        "as_coord": client_as(in_scope), "as_other_coord": client_as(out_scope),
        "make_user": make_user, "client_as": client_as,
    }


def send(client, pu_code, *, fields=None, parties=None, result_id=None, reason=None, sn="3606"):
    """An agent result (or correction) with a photo and the sheet's S/N."""
    figures = {**FIELDS, **(fields or {})}
    body = {
        "idempotency_key": str(uuid.uuid4()), "election_id": current_election_id(), "fields": figures,
        "parties": {**PARTIES, **(parties or {})}, "sn": sn,
        "photo_id": with_photo(client, pu_code, figures), "submitted_at": now().isoformat(),
    }
    if result_id:
        r = client.post(f"/api/v1/me/results/{result_id}/corrections", json={**body, "reason": reason})
    else:
        r = client.post("/api/v1/me/results", json={**body, "pu_code": pu_code})
    assert r.status_code == 201, r.text
    return r.json()


def reading(**over):
    fields = {**FIELDS, **over.pop("fields", {})}
    parties = {**PARTIES, **over.pop("parties", {})}
    return irev.ReadingIn(fields, parties, over.pop("table_total", fields["valid"]),
                          over.pop("sn", "3606"), tuple(over.pop("unsure", ())))


def put_on_irev(db, room, pu_code, the_reading=None, image=IMAGE):
    """Store an IReV image (test data) and, optionally, a reading of it."""
    election = db.get(Election, uuid.UUID(room["election_id"]))
    document, _ = irev.add_document(
        db, get_storage(), election=election, pu=room["geo"][pu_code], image=image,
        source_url="https://irev.example/test", inec_uploaded_at=now() - timedelta(minutes=5),
        is_test_data=True,
    )
    if the_reading is not None:
        irev.add_loaded_reading(db, document, election, the_reading)
    db.commit()
    return document


def comparison(client, room, pu_code=PU):
    r = client.get(f"/api/v1/inec/polling-units/{pu_code}", params={"election": room["election_id"]})
    assert r.status_code == 200, r.text
    return r.json()


def listing(client, room, show="all"):
    r = client.get("/api/v1/inec/comparisons", params={"election": room["election_id"], "show": show})
    assert r.status_code == 200, r.text
    return r.json()


def other_jpeg() -> bytes:
    comment = f"irev {uuid.uuid4()}".encode()
    return IMAGE[:2] + b"\xff\xfe" + (len(comment) + 2).to_bytes(2, "big") + comment + IMAGE[2:]


# --- Statuses follow both sides -------------------------------------------------------


def test_status_follows_each_side_and_agent_figures_never_change(db, room):
    phone = agent_for(room, db, PU)
    sent = send(phone, PU)
    view = comparison(room["as_admin"], room)
    assert view["status"] == "not_on_irev" and view["status_label"] == "Not on IReV yet"

    put_on_irev(db, room, PU)  # found, not read yet
    reading_now = comparison(room["as_admin"], room)
    assert reading_now["status"] == "reading_irev"
    assert reading_now["status_label"] == "Reading INEC's image"

    document = db.scalar(select(IrevDocument))
    irev.add_loaded_reading(db, document, db.get(Election, uuid.UUID(room["election_id"])),
                            reading(parties={"PDP": 160, "APC": 170}))
    db.commit()
    view = comparison(room["as_admin"], room)
    assert view["status"] == "leader_changes"
    assert view["leader_agent"] == ["PDP"] and view["leader_irev"] == ["APC"]
    assert "30 votes moved from PDP to APC" in view["summary"]
    assert view["is_test_data"] is True

    # The agent's figures are what the agent sent, whatever IReV says.
    mine = phone.get(f"/api/v1/me/results/{sent['result_id']}").json()
    pdp = next(p for p in mine["versions"][-1]["figures"]["parties"] if p["code"] == "PDP")
    assert pdp["votes"] == PARTIES["PDP"]

    # A correction that agrees with IReV: the comparison follows.
    send(phone, PU, parties={"PDP": 160, "APC": 170}, result_id=sent["result_id"], reason="Misread")
    assert comparison(room["as_admin"], room)["status"] == "match"


def test_irev_only_unit_is_no_agent_result_and_a_rejected_result_does_not_count(db, room):
    put_on_irev(db, room, PU, reading())
    assert comparison(room["as_admin"], room)["status"] == "no_agent_result"
    phone = agent_for(room, db, PU)
    sent = send(phone, PU)
    assert comparison(room["as_admin"], room)["status"] == "match"
    version_id = sent["version"]["id"]
    r = room["as_admin"].post(f"/api/v1/results/{sent['result_id']}/review",
                              json={"action": "rejected", "reason": "Wrong sheet", "version_id": version_id})
    assert r.status_code == 201, r.text
    assert comparison(room["as_admin"], room)["status"] == "no_agent_result"
    r = room["as_admin"].post(f"/api/v1/results/{sent['result_id']}/review",
                              json={"action": "reopen", "reason": "Right sheet after all", "version_id": version_id})
    assert r.status_code == 201, r.text
    assert comparison(room["as_admin"], room)["status"] == "match"


def test_sn_only_difference_and_unsure_values(db, room):
    send(agent_for(room, db, PU), PU)
    put_on_irev(db, room, PU, reading(sn="3618"))
    view = comparison(room["as_admin"], room)
    assert view["status"] == "differs" and view["differing_lines"] == 1
    assert next(ln for ln in view["lines"] if ln["key"] == "sn")["differs"] is True

    send(agent_for(room, db, SAME_WARD_PU), SAME_WARD_PU)
    put_on_irev(db, room, SAME_WARD_PU, reading(unsure=["party:APC"]))
    assert comparison(room["as_admin"], room, SAME_WARD_PU)["status"] == "irev_unclear"


def test_typing_the_figures_settles_an_unclear_reading(db, room):
    send(agent_for(room, db, PU), PU)
    document = put_on_irev(db, room, PU, reading(unsure=["accredited"]))
    assert comparison(room["as_coord"], room)["status"] == "irev_unclear"
    body = {"election_id": room["election_id"], "document_id": str(document.id), "fields": FIELDS,
            "parties": PARTIES, "table_total": FIELDS["valid"], "sn": "3606", "note": "Read it off the image"}
    incomplete = {**body, "fields": {k: v for k, v in FIELDS.items() if k != "valid"}}
    assert room["as_coord"].post(f"/api/v1/inec/polling-units/{PU}/irev-figures", json=incomplete).status_code == 422
    r = room["as_coord"].post(f"/api/v1/inec/polling-units/{PU}/irev-figures", json=body)
    assert r.status_code == 201, r.text
    view = r.json()
    assert view["status"] == "match"
    assert view["reading"]["source"] == "typed" and view["reading"]["by"] == "Mikang Coordinator"
    assert view["reading"]["number"] == 2
    # Both readings are kept.
    assert db.scalar(select(func.count()).select_from(IrevReading)) == 2


def test_typed_lines_marked_cant_read_keep_the_unit_unclear(db, room):
    send(agent_for(room, db, PU), PU)
    document = put_on_irev(db, room, PU, reading(unsure=["party:APC"]))
    url = f"/api/v1/inec/polling-units/{PU}/irev-figures"
    body = {"election_id": room["election_id"], "document_id": str(document.id), "fields": FIELDS,
            "parties": {**PARTIES, "APC": None}, "table_total": FIELDS["valid"], "sn": "3606"}
    # Blank without saying so: refused.
    r = room["as_admin"].post(url, json=body)
    assert r.status_code == 422 and "can't read" in r.json()["detail"]
    # Marked can't read but typed anyway: refused.
    r = room["as_admin"].post(url, json={**body, "parties": PARTIES, "cant_read": ["party:APC"]})
    assert r.status_code == 422
    r = room["as_admin"].post(url, json={**body, "cant_read": ["party:APC"]})
    assert r.status_code == 201, r.text
    view = r.json()
    assert view["status"] == "irev_unclear"
    assert view["reading"]["source"] == "typed"
    apc = next(ln for ln in view["lines"] if ln["key"] == "APC")
    assert apc["cant_read"] is True and apc["irev"] is None
    assert sum(ln["cant_read"] for ln in view["lines"]) == 1
    assert "could not be read" in view["summary"]
    # The S/N can be marked too.
    r = room["as_admin"].post(url, json={**body, "parties": PARTIES, "sn": None, "cant_read": ["sn"]})
    assert r.status_code == 201 and r.json()["status"] == "irev_unclear"
    audited = db.scalars(select(AuditLog.details).where(AuditLog.action == "irev.reading_added")).all()
    assert audited[-1]["cant_read"] == ["sn"]


def test_read_again_queues_ocr_on_our_copy(db, room):
    send(agent_for(room, db, PU), PU)
    put_on_irev(db, room, PU, reading(unsure=["valid"]))
    r = room["as_admin"].post(f"/api/v1/inec/polling-units/{PU}/read-again",
                              json={"election_id": room["election_id"]})
    assert r.status_code == 202, r.text
    assert r.json()["read_pending"] is True
    # Pressing again before it runs queues it once.
    room["as_admin"].post(f"/api/v1/inec/polling-units/{PU}/read-again", json={"election_id": room["election_id"]})
    ocr = {"fields": FIELDS, "parties": {**{c: v for c, v in PARTIES.items() if c != "OTHERS"},
                                         "A": PARTIES["OTHERS"]}, "sn": "3606", "table_total": 395}
    Worker(session_factory=SessionLocal,
           context=photo_jobs.JobContext(storage=get_storage(), ocr=FakeOcrProvider(ocr)),
           worker_id="inec-test").drain()
    view = comparison(room["as_admin"], room)
    assert view["reading"]["number"] == 2 and view["reading"]["source"] == "ocr"
    assert view["status"] == "match"
    assert view["read_pending"] is False


def test_list_counts_coverage_and_totals_count_each_unit_once(db, room):
    send(agent_for(room, db, PU), PU)
    put_on_irev(db, room, PU, reading(parties={"PDP": 160, "APC": 170}))
    send(agent_for(room, db, SAME_WARD_PU), SAME_WARD_PU)
    put_on_irev(db, room, SAME_WARD_PU, reading())
    send(agent_for(room, db, OTHER_LGA_PU), OTHER_LGA_PU)  # not on IReV
    put_on_irev(db, room, "31-12-01-001", reading())  # no agent result

    data = listing(room["as_admin"], room, "attention")
    assert data["counts"]["leader_changes"] == 1 and data["counts"]["match"] == 1
    assert data["counts"]["not_on_irev"] == 1 and data["counts"]["no_agent_result"] == 1
    assert data["counts"]["attention"] == 1 and data["counts"]["all"] == 4
    assert [i["polling_unit"]["code"] for i in data["items"]] == [PU]
    assert data["coverage"]["compared"] == 2 and data["coverage"]["polling_units"] == 6
    totals = {p["code"]: p for p in data["totals"]["parties"]}
    assert data["totals"]["units"] == 2
    assert totals["PDP"]["agent"] == 2 * PARTIES["PDP"] and totals["PDP"]["irev"] == 160 + PARTIES["PDP"]
    assert data["test_data"] is True
    assert "official" in data["notice"]

    # Sorted: leader changes first.
    everything = listing(room["as_admin"], room, "all")["items"]
    assert everything[0]["status"] == "leader_changes"
    # A coordinator sees only their LGA.
    mikang = listing(room["as_coord"], room, "all")
    assert {i["polling_unit"]["code"] for i in mikang["items"]} == {PU, SAME_WARD_PU, "31-12-01-001"}
    assert mikang["coverage"]["polling_units"] == 4

    csv_text = room["as_admin"].get("/api/v1/inec/differences.csv",
                                    params={"election": room["election_id"]}).text
    rows = list(csv.reader(io.StringIO(csv_text.split("\n", 1)[1])))
    assert {r[0] for r in rows[1:]} == {PU}


# --- Explained --------------------------------------------------------------------------


def test_explained_is_cleared_when_either_side_changes(db, room):
    phone = agent_for(room, db, PU)
    sent = send(phone, PU)
    document = put_on_irev(db, room, PU, reading(parties={"LP": 25}, fields={"valid": 400}, table_total=400))
    url = f"/api/v1/inec/polling-units/{PU}/explain"
    assert room["as_coord"].post(url, json={"election_id": room["election_id"], "reason": " "}).status_code == 422
    r = room["as_coord"].post(url, json={"election_id": room["election_id"], "reason": "INEC's copy has LP 25; ours 20."})
    assert r.status_code == 200, r.text
    assert r.json()["explained"]["reason"] == "INEC's copy has LP 25; ours 20."
    assert r.json()["status"] == "differs"  # the status stays; explained sits on top
    data = listing(room["as_admin"], room, "explained")
    assert data["counts"]["explained"] == 1 and data["counts"]["attention"] == 0

    # IReV read again: the explanation no longer counts.
    irev.add_loaded_reading(db, document, db.get(Election, uuid.UUID(room["election_id"])),
                            reading(parties={"LP": 25}, fields={"valid": 400}, table_total=400))
    db.commit()
    assert comparison(room["as_admin"], room)["explained"] is None

    # Explained again, then the agent sends a correction: cleared again.
    room["as_admin"].post(url, json={"election_id": room["election_id"], "reason": "Checked with the agent."})
    assert comparison(room["as_admin"], room)["explained"] is not None
    send(phone, PU, parties={"LP": 21}, result_id=sent["result_id"], reason="LP is 21")
    view = comparison(room["as_admin"], room)
    assert view["explained"] is None
    texts = [e["text"] for e in view["timeline"]]
    assert any("no longer applies" in t for t in texts)
    assert any(t.startswith("Explained by Mikang Coordinator") for t in texts)


def test_a_match_cannot_be_explained(db, room):
    send(agent_for(room, db, PU), PU)
    put_on_irev(db, room, PU, reading())
    r = room["as_admin"].post(f"/api/v1/inec/polling-units/{PU}/explain",
                              json={"election_id": room["election_id"], "reason": "Fine"})
    assert r.status_code == 409


# --- Who may do what --------------------------------------------------------------------


def test_only_super_admins_create_legal_accounts(db, room):
    body = {"role": "legal", "full_name": "New Counsel", "email": "new.counsel@example.com"}
    assert room["as_admin"].post("/api/v1/users", json=body).status_code == 403
    r = room["as_super"].post("/api/v1/users", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["role"] == "legal"
    # Whole state: a legal account never has an LGA or ward.
    lga = str(room["geo"][PU].ward.lga_id)
    scoped = {**body, "email": "scoped.counsel@example.com", "scope_lga_id": lga}
    assert room["as_super"].post("/api/v1/users", json=scoped).status_code == 422


def test_legal_signs_in_with_password_and_mfa(db, room, client):
    r = client.post("/api/v1/auth/staff/login",
                    json={"email": "counsel@example.com", "password": "correct-horse-battery"})
    assert r.status_code == 200, r.text
    assert r.json()["mfa_enrolled"] is False
    # Nothing is reachable until the second step is done.
    assert client.get("/api/v1/inec/comparisons").status_code == 401


def test_legal_sees_comparisons_escalations_and_evidence(db, room):
    sent = send(agent_for(room, db, PU), PU)
    put_on_irev(db, room, PU, reading(parties={"PDP": 160, "APC": 170}))
    legal = room["as_legal"]
    assert listing(legal, room)["counts"]["leader_changes"] == 1
    view = comparison(legal, room)
    assert view["can"] == {"act": False, "change_escalations": True}
    # No agent contact details for the legal team.
    assert view["agent"]["agent_name"] is None and "agent_phone" not in view["agent"]
    assert comparison(room["as_admin"], room)["agent"]["agent_phone"] is not None
    assert legal.get(f"/api/v1/inec/documents/{view['document']['id']}/view").status_code == 200
    assert legal.get(f"/api/v1/photos/{view['agent']['photo_id']}/view").status_code == 200
    assert legal.get("/api/v1/elections").status_code == 200
    assert legal.get(f"/api/v1/inec/polling-units/{PU}/evidence-pack",
                     params={"election": room["election_id"]}).status_code == 200
    assert legal.get("/api/v1/inec/escalations").status_code == 200
    assert sent["result_id"]


def test_legal_sees_the_agent_only_on_escalated_units(db, room):
    send(agent_for(room, db, PU), PU)
    put_on_irev(db, room, PU, reading(parties={"PDP": 160, "APC": 170}))
    send(agent_for(room, db, SAME_WARD_PU), SAME_WARD_PU)
    put_on_irev(db, room, SAME_WARD_PU, reading(fields={"spoiled": 4}))
    legal = room["as_legal"]
    assert "agent_phone" not in comparison(legal, room)["agent"]
    r = room["as_admin"].post(f"/api/v1/inec/polling-units/{PU}/escalations",
                              json={"election_id": room["election_id"], "urgency": "act_now", "reason": "Look"})
    assert r.status_code == 201
    escalated = comparison(legal, room)["agent"]
    # Escalated: the name, never the phone (only staff call agents).
    assert escalated["agent_name"] == f"Agent {PU}" and "agent_phone" not in escalated
    # Not escalated: no name either.
    other = comparison(legal, room, SAME_WARD_PU)["agent"]
    assert other["agent_name"] is None and "agent_phone" not in other
    desk = legal.get("/api/v1/inec/escalations", params={"election": room["election_id"]}).json()
    assert desk["items"][0]["agent_name"] == f"Agent {PU}" and "agent_phone" not in desk["items"][0]
    # The evidence pack, which may be passed on, never carries the phone.
    pack = legal.get(f"/api/v1/inec/polling-units/{PU}/evidence-pack", params={"election": room["election_id"]})
    data = json.loads(zipfile.ZipFile(io.BytesIO(pack.content)).read("comparison.json"))
    assert "agent_phone" not in data["agent"]


def _phones(value, path="") -> list[str]:
    """Every agent_phone key and every +234 number anywhere in a JSON value."""
    found = []
    if isinstance(value, dict):
        for k, v in value.items():
            if k == "agent_phone" or k == "phone":
                found.append(f"{path}.{k}")
            found += _phones(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            found += _phones(v, f"{path}[{i}]")
    elif isinstance(value, str) and "+234" in value:
        found.append(f"{path} = a +234 number")
    return found


def test_the_legal_role_never_receives_agent_phone_numbers(db, room):
    """Not hidden in the screens: the API sends legal no phone field at all,
    on the legal desk (list and detail) and the INEC PU page, even on an
    escalated unit. Staff still get it (they call agents)."""
    send(agent_for(room, db, PU), PU)
    put_on_irev(db, room, PU, reading(parties={"PDP": 160, "APC": 170}))
    r = room["as_admin"].post(f"/api/v1/inec/polling-units/{PU}/escalations",
                              json={"election_id": room["election_id"], "urgency": "act_now", "reason": "Look"})
    assert r.status_code == 201
    assert r.json()["agent_phone"].startswith("+234")  # the admin who escalated is staff
    case_id = r.json()["id"]
    params = {"election": room["election_id"]}
    legal, admin = room["as_legal"], room["as_admin"]
    for url in (
        f"/api/v1/inec/polling-units/{PU}",
        "/api/v1/inec/escalations",
        f"/api/v1/inec/escalations/{case_id}",
    ):
        seen = legal.get(url, params=params)
        assert seen.status_code == 200, (url, seen.text)
        assert _phones(seen.json()) == [], (url, _phones(seen.json()))
        assert "+234" not in seen.text
        # The same endpoint still gives staff the number.
        assert "+234" in admin.get(url, params=params).text, url
    # Moving the case (legal may) answers without a phone too.
    moved = legal.post(f"/api/v1/inec/escalations/{case_id}/status", json={"status": "seen"})
    assert moved.status_code == 200, moved.text
    assert _phones(moved.json()) == []


def test_legal_cannot_reach_agents_pins_review_results_or_setup(db, room):
    sent = send(agent_for(room, db, PU), PU)
    legal = room["as_legal"]
    some_agent = db.execute(text("SELECT id FROM users WHERE role = 'agent' LIMIT 1")).scalar()
    refused = [
        ("get", "/api/v1/agents", None),
        ("get", f"/api/v1/agents/{some_agent}", None),
        ("post", f"/api/v1/agents/{some_agent}/pin", {"deliver": "show"}),
        ("post", "/api/v1/agents/pins", {"lga_id": str(room["geo"][PU].ward.lga_id)}),
        ("post", f"/api/v1/agents/{some_agent}/unlock", None),
        ("get", "/api/v1/results", None),
        ("get", f"/api/v1/results/{sent['result_id']}", None),
        ("post", f"/api/v1/results/{sent['result_id']}/review",
         {"action": "checked", "version_id": sent["version"]["id"]}),
        ("get", "/api/v1/results/summary", None),
        ("get", f"/api/v1/polling-units/{PU}", None),
        ("get", "/api/v1/check-ins/summary", None),
        ("get", "/api/v1/assignments", None),
        ("get", "/api/v1/lgas", None),
        ("post", "/api/v1/polling-units/import", None),
        ("put", f"/api/v1/elections/{room['election_id']}/submissions-close", {"submissions_close_at": None}),
        ("get", "/api/v1/users", None),
        ("post", "/api/v1/users", {"role": "legal", "full_name": "X", "email": "x@example.com"}),
    ]
    for method, url, body in refused:
        r = getattr(legal, method)(url, **({"json": body} if body is not None else {}))
        assert r.status_code in (401, 403, 422) and r.status_code != 200, (url, r.status_code)
        assert r.status_code == 403 or method != "get", (url, r.status_code)
    # Nor change the comparison: escalating, explaining, reading or typing.
    put_on_irev(db, room, PU, reading(fields={"spoiled": 4}))
    election = {"election_id": room["election_id"]}
    for path, body in [("explain", {**election, "reason": "x"}), ("read-again", election),
                       ("escalations", {**election, "urgency": "act_now", "reason": "x"})]:
        assert legal.post(f"/api/v1/inec/polling-units/{PU}/{path}", json=body).status_code == 403


def test_coordinators_act_only_in_scope_and_cannot_move_escalations(db, room):
    send(agent_for(room, db, PU), PU)
    put_on_irev(db, room, PU, reading(fields={"spoiled": 4}))
    body = {"election_id": room["election_id"], "urgency": "for_record", "reason": "Small but odd"}
    url = f"/api/v1/inec/polling-units/{PU}/escalations"
    assert room["as_other_coord"].post(url, json=body).status_code == 404
    assert room["as_other_coord"].get(f"/api/v1/inec/polling-units/{PU}").status_code == 404
    r = room["as_coord"].post(url, json=body)
    assert r.status_code == 201, r.text
    case_id = r.json()["id"]
    assert room["as_coord"].post(f"/api/v1/inec/escalations/{case_id}/status",
                                 json={"status": "seen"}).status_code == 403
    assert room["as_other_coord"].get(f"/api/v1/inec/escalations/{case_id}").status_code == 404
    assert room["as_other_coord"].get("/api/v1/inec/escalations").json()["counts"]["all"] == 0


def test_agents_cannot_reach_the_comparison(db, room):
    phone = agent_for(room, db, PU)
    assert phone.get("/api/v1/inec/comparisons").status_code == 403
    assert phone.get("/api/v1/inec/escalations").status_code == 403


# --- Escalations ------------------------------------------------------------------------


def test_escalation_history_keeps_every_step(db, room):
    send(agent_for(room, db, PU), PU)
    put_on_irev(db, room, PU, reading(parties={"PDP": 160, "APC": 170}))
    body = {"election_id": room["election_id"], "urgency": "act_now",
            "reason": "Checked both images; agent confirmed by phone."}
    r = room["as_admin"].post(f"/api/v1/inec/polling-units/{PU}/escalations", json=body)
    assert r.status_code == 201, r.text
    case = r.json()
    assert case["case"] == "ESC-0001" and case["status"] == "new" and case["created"] is True
    assert case["comparison_status"] == "leader_changes"
    # A double tap gets the same case.
    again = room["as_admin"].post(f"/api/v1/inec/polling-units/{PU}/escalations", json=body).json()
    assert again["id"] == case["id"] and again["created"] is False
    # A different reason is a second case.
    second = room["as_admin"].post(f"/api/v1/inec/polling-units/{PU}/escalations",
                                   json={**body, "urgency": "for_record", "reason": "Keep for petition"}).json()
    assert second["case"] == "ESC-0002"

    assert listing(room["as_admin"], room, "escalated")["items"][0]["escalation"]["case"] == "ESC-0002"
    legal = room["as_legal"]
    desk = legal.get("/api/v1/inec/escalations", params={"election": room["election_id"]}).json()
    assert [i["case"] for i in desk["items"]] == ["ESC-0001", "ESC-0002"]  # act now first
    assert desk["counts"]["act_now"] == 1 and desk["counts"]["open"] == 2

    status = f"/api/v1/inec/escalations/{case['id']}/status"
    assert legal.post(status, json={"status": "seen"}).json()["status"] == "seen"
    handling = legal.post(status, json={"status": "handling"}).json()
    assert handling["status_label"] == "Being handled" and handling["handled_by"] == "Lola Counsel"
    assert legal.post(status, json={"status": "closed"}).status_code == 422  # a note is required
    closed = legal.post(status, json={"status": "closed", "note": "Objection raised at collation"}).json()
    assert closed["status"] == "closed" and closed["closing_note"] == "Objection raised at collation"
    assert legal.post(status, json={"status": "seen"}).status_code == 409  # closed cannot go to seen
    reopened = room["as_admin"].post(status, json={"status": "handling", "note": "New evidence"}).json()
    assert reopened["status"] == "handling" and reopened["closing_note"] is None
    assert [(h["from_status"], h["to_status"], h["by"]) for h in reopened["history"]] == [
        (None, "new", "Ada Admin"), ("new", "seen", "Lola Counsel"), ("seen", "handling", "Lola Counsel"),
        ("handling", "closed", "Lola Counsel"), ("closed", "handling", "Ada Admin"),
    ]
    assert reopened["history"][3]["note"] == "Objection raised at collation"
    # History cannot be edited or deleted.
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE escalation_events SET note = 'changed'"))
    db.rollback()
    with pytest.raises(DBAPIError):
        db.execute(text("DELETE FROM escalation_events"))
    db.rollback()
    assert db.scalar(select(func.count()).select_from(EscalationEvent)) == 6
    audited = db.scalars(select(AuditLog.action).where(AuditLog.action.like("inec.escalat%"))).all()
    assert audited.count("inec.escalated") == 2 and audited.count("inec.escalation_status") == 4
    texts = [e["text"] for e in comparison(room["as_admin"], room)["timeline"]]
    assert any("ESC-0001 (Act now)" in t for t in texts)
    assert any("ESC-0001 closed by Lola Counsel: Objection raised at collation" in t for t in texts)


# --- Evidence pack ----------------------------------------------------------------------


def test_evidence_pack_holds_both_images_the_comparison_and_the_timeline(db, room):
    send(agent_for(room, db, PU), PU)
    image = other_jpeg()
    put_on_irev(db, room, PU, reading(parties={"PDP": 160, "APC": 170}), image=image)
    room["as_admin"].post(f"/api/v1/inec/polling-units/{PU}/escalations",
                          json={"election_id": room["election_id"], "urgency": "act_now", "reason": "Look"})
    r = room["as_legal"].get(f"/api/v1/inec/polling-units/{PU}/evidence-pack",
                             params={"election": room["election_id"]})
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"
    assert f"evidence-{PU}-" in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    assert names == {"README.txt", "agent-photo-version-1.jpg", "irev-image.jpg", "comparison.json",
                     "comparison.csv", "timeline.txt", "manifest.json"}
    manifest = json.loads(z.read("manifest.json"))
    for entry in manifest["files"]:
        assert hashlib.sha256(z.read(entry["file"])).hexdigest() == entry["sha256"]
    photo = next(f for f in manifest["files"] if f["file"] == "agent-photo-version-1.jpg")
    assert photo["sha256"] == photo["registered_sha256"]  # the original, unchanged
    assert z.read("irev-image.jpg") == image
    data = json.loads(z.read("comparison.json"))
    assert data["status"] == "leader_changes" and len(data["lines"]) == 16
    assert "agent_phone" not in data["agent"]
    assert "official" in z.read("README.txt").decode()
    assert "Test data" in z.read("README.txt").decode()
    assert "Escalated to the legal team as ESC-0001" in z.read("timeline.txt").decode()
    table = list(csv.reader(io.StringIO(z.read("comparison.csv").decode("utf-8-sig"))))
    assert table[0][:3] == ["#", "Line", "Agent-reported"]
    assert db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.action == "inec.evidence_pack_downloaded")) == 1
    # Out of scope: not found.
    assert room["as_other_coord"].get(f"/api/v1/inec/polling-units/{PU}/evidence-pack").status_code == 404


# --- Test data loading ------------------------------------------------------------------


def test_load_irev_file_marks_test_data_and_is_safe_to_repeat(db, room):
    raw = json.loads((DATA / "test-irev.json").read_text(encoding="utf-8"))
    raw["election_id"] = room["election_id"]
    dry = irev.load_file(db, get_storage(), raw, base_dir=DATA, dry_run=True)
    assert dry.documents_added == 2
    assert db.scalar(select(func.count()).select_from(IrevDocument)) == 0
    first = irev.load_file(db, get_storage(), raw, base_dir=DATA, dry_run=False)
    assert (first.documents_added, first.readings_added) == (2, 2)
    again = irev.load_file(db, get_storage(), raw, base_dir=DATA, dry_run=False)
    assert (again.documents_added, again.documents_found, again.readings_added) == (0, 2, 0)
    assert all(d.is_test_data for d in db.scalars(select(IrevDocument)))
    assert all(r.is_test_data for r in db.scalars(select(IrevReading)))
    statuses = {c.status.value for c in db.scalars(select(InecComparison))}
    assert statuses == {"no_agent_result"}
    bad = {**raw, "units": [{"pu_code": "31-99-99-999", "image": "missing.jpg"}]}
    with pytest.raises(irev.IrevError) as exc:
        irev.load_file(db, get_storage(), bad, base_dir=DATA, dry_run=True)
    assert "not on our list" in exc.value.message


def test_documents_and_readings_cannot_be_changed(db, room):
    put_on_irev(db, room, PU, reading())
    for sql in ["UPDATE irev_readings SET sn = '1'", "DELETE FROM irev_readings",
                "UPDATE irev_documents SET sha256 = repeat('0', 64)", "DELETE FROM irev_documents"]:
        with pytest.raises(DBAPIError):
            db.execute(text(sql))
        db.rollback()
    # A newer image for the same unit supersedes the older one; both are kept.
    put_on_irev(db, room, PU, reading(), image=other_jpeg())
    docs = db.scalars(select(IrevDocument).order_by(IrevDocument.found_at)).all()
    assert [d.status.value for d in docs] == ["superseded", "stored"]
    view = comparison(room["as_admin"], room)
    assert view["earlier_documents"] == 1 and view["document"]["id"] == str(docs[1].id)



def test_reading_inecs_image_is_neutral_until_the_first_reading(db, room):
    """Stored but not read: never "Not on IReV yet", never a flag; the first
    reading replaces it."""
    send(agent_for(room, db, PU), PU)
    document = put_on_irev(db, room, PU)  # stored, not read
    data = listing(room["as_admin"], room, "all")
    row = data["items"][0]
    assert row["status"] == "reading_irev" and row["status_label"] == "Reading INEC's image"
    assert data["counts"]["reading_irev"] == 1
    assert data["counts"]["not_on_irev"] == 0 and data["counts"]["attention"] == 0
    assert data["coverage"]["reading_irev"] == 1 and data["coverage"]["not_on_irev"] == 0
    assert data["coverage"]["needs_a_person"] == 0 and data["coverage"]["compared"] == 0
    assert listing(room["as_admin"], room, "reading_irev")["items"][0]["polling_unit"]["code"] == PU
    # The first reading arrives: the comparison takes over.
    irev.add_loaded_reading(db, document, db.get(Election, uuid.UUID(room["election_id"])), reading())
    db.commit()
    assert comparison(room["as_admin"], room)["status"] == "match"
    texts = [e["text"] for e in comparison(room["as_admin"], room)["timeline"]]
    assert "Comparison: Reading INEC's image." in texts and "Comparison: Match." in texts
