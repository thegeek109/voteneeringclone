"""Agent PINs by SMS through eBulkSMS, against a fake eBulkSMS (httpx
MockTransport), and bulk PIN slips by the day chosen on the screen, with
coalition agents (needs a test database for most tests).

The message is the approved template, one GSM-7 segment; a PIN takes effect
only when eBulkSMS accepts it; INVALID_RECIPIENT is never sent again by the
system; INSUFFICIENT_CREDIT and AUTH_FAILURE pause all sending and alert the
super admins; a timeout is retried with the same msgid; delivery reports are
saved the moment they are read (eBulkSMS gives each once); the balance is
read as plain text; the key and full numbers never reach the log or the
audit log; test agents never get an SMS unless their number is allowlisted
(audited), synthetic numbers never.
"""

import json
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.agents import AuditLog
from app.models.auth import User
from app.models.geography import LGA, Ward
from app.models.jobs import Job
from app.models.sms import SmsControl, SmsMessage
from app.services import coalition
from app.services import sms as sms_service
from app.services import sms_messages
from app.services.agents import assign, room_day
from app.services.sms import (
    PIN_MESSAGE_TEMPLATE,
    EbulkSmsSender,
    SmsProviderError,
    gsm7_length,
    parse_balance,
    parse_reports,
    pin_message,
    report_outcome,
    sms_segments,
)
from test_test_elections import PLATEAU_PU, make_test_day, make_test_presidential, nation, real_presidential  # noqa: F401

USERNAME = "ops@example.org"
API_KEY = "KEY-abc123-secret"
APPROVED = ("Kefiano: Your agent PIN is {pin}. Do not share it with anyone. "
            "Use it to sign in to the Situation Room app.")


# --- A fake eBulkSMS -------------------------------------------------------------------------


class FakeEbulk:
    """Answers like eBulkSMS. ``script``: what the next sends answer (a status
    word, an HTTP status code, or "timeout"); then SUCCESS. Delivery reports
    are given once, as eBulkSMS does."""

    def __init__(self) -> None:
        self.sends: list[dict] = []
        self.script: list[object] = []
        self.reports: list[dict] = []
        self.report_calls = 0
        self.balance_text = "1234.50"
        self.urls: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        path = request.url.path
        if path == "/sendsms.json":
            assert request.method == "POST"
            assert request.headers["content-type"] == "application/json"
            self.sends.append(json.loads(request.content))
            nxt = self.script.pop(0) if self.script else "SUCCESS"
            if nxt == "timeout":
                raise httpx.ReadTimeout("timed out", request=request)
            if isinstance(nxt, int):
                return httpx.Response(nxt, text="busy")
            ok = nxt == "SUCCESS"
            return httpx.Response(200, json={"response": {
                "status": nxt, "totalsent": 1 if ok else 0, "cost": "1.5" if ok else 0}})
        if path == "/getdlr.json":
            assert request.method == "GET"
            self.report_calls += 1
            out, self.reports = self.reports, []
            return httpx.Response(200, json={"dlr": out})
        if path.startswith("/balance/"):
            return httpx.Response(200, text=self.balance_text)
        return httpx.Response(404)

    def text_of(self, i: int = -1) -> str:
        return self.sends[i]["SMS"]["message"]["messagetext"]

    def pin_of(self, i: int = -1) -> str:
        return self.text_of(i).split("PIN is ")[1][:6]

    def msgid_of(self, i: int = -1) -> str:
        return self.sends[i]["SMS"]["recipients"]["gsm"][0]["msgid"]


@pytest.fixture
def ebulk(monkeypatch):
    fake = FakeEbulk()
    cfg = settings.model_copy(update={
        "ebulksms_username": USERNAME, "ebulksms_api_key": API_KEY,
        "ebulksms_base_url": "https://fake-ebulksms.test", "ebulksms_sender": "Kefiano", "ebulksms_dnd": True})
    sender = EbulkSmsSender(cfg, transport=httpx.MockTransport(fake.handle))
    monkeypatch.setattr(sms_service, "_sender", sender)
    monkeypatch.setattr(settings, "sms_provider", "ebulksms")
    monkeypatch.setattr(settings, "sms_min_interval_ms", 0)
    monkeypatch.setattr(settings, "sms_test_allowlist", "")
    monkeypatch.setattr(settings, "ebulksms_low_balance", 500.0)
    # Alembic's log set-up (run before the tests) disables loggers that exist;
    # the log checks below must see what httpx and the app really log.
    for name in ("httpx", "httpcore", "app.sms"):
        monkeypatch.setattr(logging.getLogger(name), "disabled", False)
    yield fake
    sender.close()


def run_jobs(now: datetime | None = None) -> int:
    from app.services.photo_jobs import HANDLERS
    from app.worker import Worker

    kw = {"now": now} if now else {}
    return Worker(session_factory=SessionLocal, handlers=HANDLERS, context=object(), worker_id="t").drain(**kw)


def later(minutes: int = 15) -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


def login(phone: str, pin: str):
    from app.main import app

    return TestClient(app).post("/api/v1/auth/agent/login", json={"phone": phone, "pin": pin})


def audits(db, action: str) -> list[AuditLog]:
    db.expire_all()
    return list(db.scalars(select(AuditLog).where(AuditLog.action == action)))


def all_audit_text(db) -> str:
    db.expire_all()
    return " ".join(json.dumps(a.details or {}) for a in db.scalars(select(AuditLog)))


def message(db, message_id) -> SmsMessage:
    db.expire_all()
    return db.get(SmsMessage, uuid.UUID(str(message_id)))


def sms_jobs_waiting(db) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(Job).where(Job.kind == "sms.send", Job.status == "queued"))


@pytest.fixture
def team(db, nation, make_user, client_as):
    """Two real agents in Plateau (real-looking numbers), an admin and a super admin."""
    pres = real_presidential(nation)
    one = make_user("agent", phone="+2348030000012", full_name="Real agent one")
    assign(db, one, nation["pus"][PLATEAU_PU], elections=[pres], actor_id=nation["admin"].id)
    two = make_user("agent", phone="+2348030000013", full_name="Real agent two")
    assign(db, two, nation["pus"]["31-05-01-001"], elections=[pres], actor_id=nation["admin"].id)
    superadmin = make_user("super_admin", email="super@example.com")
    db.commit()
    return {"one": one, "two": two, "admin": client_as(nation["admin"]), "super": client_as(superadmin),
            "nation": nation}


def send_pin(c, agent):
    return c.post(f"/api/v1/agents/{agent.id}/pin", json={"deliver": "sms"})


# --- The message -----------------------------------------------------------------------------


def test_the_message_is_the_approved_template_in_one_gsm7_segment():
    assert PIN_MESSAGE_TEMPLATE == APPROVED
    for pin in ("000000", "482613", "999999"):
        text = pin_message(pin)
        assert text == APPROVED.format(pin=pin)
        septets = gsm7_length(text)
        assert septets is not None, "every character is GSM-7 (no UCS-2)"
        assert septets <= 160 and len(text) <= 160
        assert sms_segments(text) == 1
    # The checks themselves: a curly quote or emoji means UCS-2; 161 septets is two pages.
    assert gsm7_length("It’s") is None
    assert sms_segments("a" * 161) == 2
    assert gsm7_length("[]") == 4  # extension characters take two
    with pytest.raises(ValueError):
        pin_message("12345")


def test_the_pin_service_uses_the_one_template():
    from app.services import pins

    assert pins.pin_message is pin_message


# --- Pure parsing ----------------------------------------------------------------------------


def test_balance_is_read_from_plain_text():
    assert parse_balance("1234.50") == Decimal("1234.50")
    assert parse_balance(" 1,234.5\n") == Decimal("1234.5")
    assert parse_balance("0") == Decimal("0")
    for bad in ("AUTH_FAILURE", "", "NaN", "<html>"):
        with pytest.raises(SmsProviderError):
            parse_balance(bad)


def test_delivery_reports_are_read_loosely_and_numbers_masked():
    reports = parse_reports({"dlr": [
        {"uniqueid": "bi1", "status": "DELIVRD", "mobilenumber": "2348031234567"},
        {"msgid": "bi2", "dlrstatus": "UNDELIV"},
        "junk",
    ]})
    assert [(r.msgid, r.status) for r in reports] == [("bi1", "DELIVRD"), ("bi2", "UNDELIV")]
    assert "2348031234567" not in json.dumps(reports[0].raw) and "4567" in json.dumps(reports[0].raw)
    assert parse_reports([{"id": "bi3", "status": "SENT"}])[0].msgid == "bi3"
    assert parse_reports({"something": "else"}) == []
    assert report_outcome("DELIVRD") == "delivered" and report_outcome("UNDELIV") == "failed"
    assert report_outcome("EXPIRED") == "failed" and report_outcome("SENT") is None


# --- Bulk PIN slips: the day chosen, coalition agents ----------------------------------------


def test_bulk_slips_use_the_day_chosen_test_days_included_and_list_coalition_agents(
        db, nation, make_user, client_as):
    test_day = make_test_day(db, nation)
    test_pres = make_test_presidential(db, nation, day=test_day)
    admin = client_as(nation["admin"])
    pu_agent = make_user("agent", phone="+2347000000101", full_name="TEST PU agent")
    assign(db, pu_agent, nation["pus"][PLATEAU_PU], elections=[test_pres], actor_id=nation["admin"].id)
    ward_agent = make_user("agent", phone="+2347000000201", full_name="TEST Ward agent", agent_type="ward")
    coalition.assign(db, ward_agent, coalition.find_area(db, "31-12-02", "ward"), test_day,
                     actor_id=nation["admin"].id)
    lga_agent = make_user("agent", phone="+2347000000301", full_name="TEST LGA agent", agent_type="lga")
    coalition.assign(db, lga_agent, coalition.find_area(db, "31-12", "lga"), test_day,
                     actor_id=nation["admin"].id)
    db.commit()
    assert room_day(db) is None or not room_day(db).is_test  # the room's own day is never a TEST day
    ward = db.scalar(select(Ward).join(LGA).where(LGA.code == "12", Ward.code == "02"))
    mikang = ward.lga_id

    # Without the day: the room's day, where none of them is listed.
    r = admin.post("/api/v1/agents/pins", json={"ward_id": str(ward.id)})
    assert r.status_code == 200 and r.json()["count"] == 0

    # The TEST day chosen on the screen: the PU agent, then the ward coalition agent.
    r = admin.post("/api/v1/agents/pins", json={"ward_id": str(ward.id), "day_id": str(test_day.id)})
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert [(x["full_name"], x["level"]) for x in items] == [("TEST PU agent", "pu"), ("TEST Ward agent", "ward")]
    assert items[0]["pu_code"] == PLATEAU_PU
    assert items[1]["pu_code"] is None and items[1]["ward_name"] and items[1]["lga_name"]
    for x in items:
        assert login(x["phone"], x["pin"]).status_code == 200

    # A whole LGA ward by ward, then its LGA coalition agent on its own.
    r = admin.post("/api/v1/agents/pins", json={"lga_id": str(mikang), "day_id": str(test_day.id),
                                                 "lga_agents_only": True})
    assert [(x["full_name"], x["level"]) for x in r.json()["items"]] == [("TEST LGA agent", "lga")]
    # The LGA in one call: all three, PU agents first.
    r = admin.post("/api/v1/agents/pins", json={"lga_id": str(mikang), "day_id": str(test_day.id)})
    assert [x["level"] for x in r.json()["items"]] == ["pu", "ward", "lga"]
    # lga_agents_only goes with an LGA only.
    r = admin.post("/api/v1/agents/pins", json={"ward_id": str(ward.id), "lga_agents_only": True})
    assert r.status_code == 422
    [*_, last] = audits(db, "agent.pins_issued")
    assert last.details["day_id"] == str(test_day.id)


# --- Sending -----------------------------------------------------------------------------------


def test_success_sends_the_approved_text_and_the_pin_takes_effect_then(db, team, ebulk):
    one = team["one"]
    r = send_pin(team["admin"], one)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pin"] is None and body["deliver"] == "sms"
    sms = body["sms"]
    assert sms["status"] == "queued" and sms["phone_last4"] == "0012"
    # Nothing changes until eBulkSMS accepts it.
    db.expire_all()
    assert db.get(User, one.id).pin_hash is None
    assert ebulk.sends == []

    assert run_jobs() >= 1
    [sent] = ebulk.sends
    s = sent["SMS"]
    assert s["auth"] == {"username": USERNAME, "apikey": API_KEY}
    assert s["message"]["sender"] == "Kefiano" and s["message"]["flash"] == "0"
    assert s["dndsender"] == "1"
    [recipient] = s["recipients"]["gsm"]
    assert recipient["msidn"] == "2348030000012"
    m = message(db, sms["id"])
    assert recipient["msgid"] == m.msgid and len(m.msgid) <= 30 and m.msgid.isalnum()
    assert ebulk.text_of() == APPROVED.format(pin=ebulk.pin_of())
    assert m.status == "sent" and m.units == Decimal("1.5") and m.provider_status == "SUCCESS"
    assert m.body_ciphertext is None and m.pin_hash is None and m.pin_applied_at is not None
    assert login(one.phone, ebulk.pin_of()).status_code == 200
    # Followed in the room.
    got = team["admin"].get(f"/api/v1/sms/messages/{sms['id']}").json()
    assert got["status"] == "sent" and Decimal(str(got["units"])) == Decimal("1.5") and got["pin_applied"]
    # Never the PIN or the full number in the audit log.
    text = all_audit_text(db)
    assert ebulk.pin_of() not in text and "2348030000012" not in text
    assert audits(db, "sms.sent")[0].details["phone_last4"] == "0012"


def test_invalid_recipient_fails_and_is_never_sent_again(db, team, ebulk):
    ebulk.script = ["INVALID_RECIPIENT"]
    sms = send_pin(team["admin"], team["one"]).json()["sms"]
    run_jobs()
    run_jobs(later(60))
    assert len(ebulk.sends) == 1
    m = message(db, sms["id"])
    assert m.status == "failed" and m.permanent and m.provider_status == "INVALID_RECIPIENT"
    assert m.reason == "The phone number is not valid for SMS."
    assert m.body_ciphertext is None and m.pin_hash is None
    assert sms_jobs_waiting(db) == 0
    db.expire_all()
    assert db.get(User, team["one"].id).pin_hash is None  # nothing changed
    # A person may resend: a new PIN, a new message.
    r = team["admin"].post(f"/api/v1/sms/messages/{sms['id']}/resend")
    assert r.status_code == 200, r.text
    assert r.json()["id"] != sms["id"]
    run_jobs()
    assert len(ebulk.sends) == 2 and ebulk.msgid_of(0) != ebulk.msgid_of(1)
    assert login(team["one"].phone, ebulk.pin_of()).status_code == 200
    assert audits(db, "sms.resent")
    # Only failed or cancelled messages can be resent.
    assert team["admin"].post(f"/api/v1/sms/messages/{r.json()['id']}/resend").status_code == 409


def test_insufficient_credit_pauses_all_sending_and_alerts_super_admins(db, team, ebulk, caplog):
    ebulk.script = ["INSUFFICIENT_CREDIT"]
    first = send_pin(team["admin"], team["one"]).json()["sms"]
    second = send_pin(team["admin"], team["two"]).json()["sms"]
    with caplog.at_level(logging.ERROR, logger="app.sms"):
        run_jobs()
    assert len(ebulk.sends) == 1  # the second was not tried: sending is paused
    assert message(db, first["id"]).status == "queued"
    assert message(db, second["id"]).status == "queued"
    assert "INSUFFICIENT_CREDIT" in caplog.text and API_KEY not in caplog.text
    [paused] = audits(db, "sms.paused")
    assert paused.details["provider_status"] == "INSUFFICIENT_CREDIT"
    status = team["super"].get("/api/v1/sms/status").json()
    assert status["paused"] and status["paused_reason"] == "INSUFFICIENT_CREDIT"
    assert status["paused_message"] == "The eBulkSMS account is out of credit."
    # Nothing goes until a super admin resumes; admins cannot.
    run_jobs(later(60))
    assert len(ebulk.sends) == 1
    assert team["admin"].post("/api/v1/sms/resume").status_code == 403
    r = team["super"].post("/api/v1/sms/resume")
    assert r.status_code == 200 and r.json()["queued_again"] == 2
    run_jobs(later(1))
    assert len(ebulk.sends) == 3
    assert ebulk.msgid_of(0) == ebulk.msgid_of(1)  # the first message again, same msgid
    assert message(db, first["id"]).status == "sent" and message(db, second["id"]).status == "sent"
    assert audits(db, "sms.resumed")[0].details["queued_again"] == 2
    assert team["super"].get("/api/v1/sms/status").json()["paused"] is False


def test_auth_failure_stops_sending_and_the_key_is_never_logged(db, team, ebulk, caplog):
    ebulk.script = ["AUTH_FAILURE"]
    sms = send_pin(team["admin"], team["one"]).json()["sms"]
    with caplog.at_level(logging.DEBUG):
        run_jobs()
    m = message(db, sms["id"])
    assert m.status == "queued" and m.reason == "eBulkSMS refused the username or API key."
    db.expire_all()
    ctl = db.get(SmsControl, 1)
    assert ctl.paused_reason == "AUTH_FAILURE"
    assert API_KEY not in caplog.text and USERNAME not in caplog.text
    run_jobs(later(60))
    assert len(ebulk.sends) == 1


def test_a_timeout_is_retried_later_with_the_same_msgid(db, team, ebulk):
    ebulk.script = ["timeout", 503]
    sms = send_pin(team["admin"], team["one"]).json()["sms"]
    run_jobs()
    m = message(db, sms["id"])
    assert m.status == "queued" and m.attempts == 1 and m.reason.startswith("Trying again")
    db.expire_all()
    assert db.get(User, team["one"].id).pin_hash is None
    run_jobs(later(5))  # the 503, then success
    assert len(ebulk.sends) == 3 and message(db, sms["id"]).attempts == 3
    assert ebulk.msgid_of(0) == ebulk.msgid_of(1) == ebulk.msgid_of(2) == message(db, sms["id"]).msgid
    assert ebulk.pin_of(0) == ebulk.pin_of(2)  # the same message each time
    assert message(db, sms["id"]).status == "sent"
    assert login(team["one"].phone, ebulk.pin_of()).status_code == 200


def test_after_too_many_tries_it_fails_but_a_person_may_resend(db, team, ebulk, monkeypatch):
    monkeypatch.setattr(sms_messages, "MAX_ATTEMPTS", 2)
    ebulk.script = ["timeout", "timeout"]
    sms = send_pin(team["admin"], team["one"]).json()["sms"]
    run_jobs()
    run_jobs(later(5))
    m = message(db, sms["id"])
    assert m.status == "failed" and not m.permanent and "after 2 tries" in m.reason
    assert team["admin"].get(f"/api/v1/sms/messages/{sms['id']}").json()["can_resend"]


def test_delivery_reports_are_fetched_once_and_saved_at_once(db, team, ebulk):
    sms = send_pin(team["admin"], team["one"]).json()["sms"]
    run_jobs()
    m = message(db, sms["id"])
    ebulk.reports = [
        {"uniqueid": m.msgid, "status": "DELIVRD", "mobilenumber": "2348030000012"},
        {"uniqueid": "not-ours", "status": "DELIVRD"},
    ]
    assert sms_messages.schedule_reports(db)
    db.commit()
    run_jobs()
    assert ebulk.report_calls == 1 and ebulk.reports == []
    assert API_KEY in ebulk.urls[-1]  # sent to eBulkSMS (and only there)
    m = message(db, sms["id"])
    assert m.status == "delivered" and m.dlr_status == "DELIVRD" and m.dlr_at is not None
    assert "2348030000012" not in json.dumps(m.dlr_raw) and "0012" in json.dumps(m.dlr_raw)
    # Nothing left waiting for a report: no more fetches.
    assert not sms_messages.schedule_reports(db)


def test_a_failed_delivery_report_marks_the_message_failed(db, team, ebulk):
    sms = send_pin(team["admin"], team["one"]).json()["sms"]
    run_jobs()
    ebulk.reports = [{"msgid": message(db, sms["id"]).msgid, "dlrstatus": "UNDELIV"}]
    sms_messages.schedule_reports(db)
    db.commit()
    run_jobs()
    m = message(db, sms["id"])
    assert m.status == "failed" and m.reason == "Not delivered: UNDELIV"


def test_balance_is_shown_to_super_admins_with_a_low_warning_and_the_key_never_logged(
        db, team, ebulk, caplog):
    with caplog.at_level(logging.DEBUG):
        s = team["super"].get("/api/v1/sms/status?refresh=true").json()
    assert Decimal(str(s["balance"])) == Decimal("1234.5") and s["low_balance"] is False
    assert s["ready"] is True and s["provider"] == "ebulksms"
    assert any("/balance/" in u for u in ebulk.urls)
    assert API_KEY not in caplog.text and USERNAME not in caplog.text
    ebulk.balance_text = "120"
    s = team["super"].get("/api/v1/sms/status?refresh=true").json()
    assert s["low_balance"] is True and s["low_balance_below"] == 500
    # Admins see the state, never the balance.
    a = team["admin"].get("/api/v1/sms/status").json()
    assert a["balance"] is None and a["low_balance"] is False
    # An answer that is not a number is shown as an error, without the key.
    ebulk.balance_text = f"AUTH_FAILURE {API_KEY}"
    s = team["super"].get("/api/v1/sms/status?refresh=true").json()
    assert s["balance_error"] and API_KEY not in s["balance_error"]


def test_bulk_sms_queues_one_message_each_and_returns_no_pins(db, team, ebulk, nation):
    ward = db.scalar(select(Ward).join(LGA).where(LGA.code == "12", Ward.code == "02"))
    jos = db.scalar(select(Ward).join(LGA).where(LGA.code == "05"))
    batch = str(uuid.uuid4())
    day = nation["real"].id
    r1 = team["admin"].post("/api/v1/agents/pins", json={"ward_id": str(ward.id), "deliver": "sms",
                                                         "batch_id": batch, "day_id": str(day)})
    r2 = team["admin"].post("/api/v1/agents/pins", json={"ward_id": str(jos.id), "deliver": "sms",
                                                         "batch_id": batch, "day_id": str(day)})
    assert r1.status_code == 200, r1.text
    items = r1.json()["items"] + r2.json()["items"]
    assert len(items) == 2 and all(x["pin"] is None and x["sms_status"] == "queued" for x in items)
    assert r1.json()["batch_id"] == batch
    run_jobs()
    assert len(ebulk.sends) == 2
    listed = team["admin"].get(f"/api/v1/sms/messages?batch_id={batch}").json()
    assert listed["total"] == 2 and {x["status"] for x in listed["items"]} == {"sent"}
    assert {x["phone_last4"] for x in listed["items"]} == {"0012", "0013"}
    assert "+234803" not in json.dumps(listed)
    [row] = [a for a in audits(db, "agent.pins_issued") if a.details["deliver"] == "sms"][:1]
    assert row.details["batch_id"] == batch


def test_show_cancels_a_pin_message_still_waiting(db, team, ebulk):
    sms = send_pin(team["admin"], team["one"]).json()["sms"]
    pin = team["admin"].post(f"/api/v1/agents/{team['one'].id}/pin", json={"deliver": "show"}).json()["pin"]
    run_jobs()
    assert ebulk.sends == []
    m = message(db, sms["id"])
    assert m.status == "cancelled" and m.body_ciphertext is None
    assert login(team["one"].phone, pin).status_code == 200


def test_a_second_sms_cancels_the_first_still_waiting(db, team, ebulk):
    first = send_pin(team["admin"], team["one"]).json()["sms"]
    second = send_pin(team["admin"], team["one"]).json()["sms"]
    run_jobs()
    assert len(ebulk.sends) == 1
    assert message(db, first["id"]).status == "cancelled"
    assert message(db, second["id"]).status == "sent"


# --- Test agents ---------------------------------------------------------------------------------


def test_test_agents_get_no_sms_unless_allowlisted_and_synthetic_numbers_never(
        db, nation, make_user, client_as, ebulk, monkeypatch):
    test_pres = make_test_presidential(db, nation)
    admin = client_as(nation["admin"])
    staff = make_user("agent", phone="+2348030000077", full_name="TEST staff phone")
    assign(db, staff, nation["pus"][PLATEAU_PU], elections=[test_pres], actor_id=nation["admin"].id)
    synthetic = make_user("agent", phone="+2347000000042", full_name="TEST Agent 042")
    db.commit()

    r = send_pin(admin, staff)
    assert r.status_code == 409 and "never receive SMS" in r.json()["detail"]

    monkeypatch.setattr(settings, "sms_test_allowlist", "08030000077, +2347000000042")
    r = send_pin(admin, staff)
    assert r.status_code == 200, r.text
    assert r.json()["sms"]["test_allowlisted"] is True
    [used] = audits(db, "sms.test_allowlist_used")
    assert used.details == {"agent_id": str(staff.id), "phone_last4": "0077"}
    r = send_pin(admin, synthetic)
    assert r.status_code == 409  # synthetic numbers never, allowlisted or not
    run_jobs()
    assert [s["SMS"]["recipients"]["gsm"][0]["msidn"] for s in ebulk.sends] == ["2348030000077"]


def test_sms_is_refused_without_a_real_provider(db, team, monkeypatch):
    monkeypatch.setattr(sms_service, "_sender", sms_service.ConsoleSmsSender())
    r = send_pin(team["admin"], team["one"])
    assert r.status_code == 409 and r.json()["detail"].startswith("SMS sending is not set up yet")
    assert db.scalar(select(func.count()).select_from(SmsMessage)) == 0


# --- Start-up checks ------------------------------------------------------------------------------


def test_production_needs_ebulksms_set_up_properly():
    from app.core.startup import production_problems

    def problems(**kw):
        cfg = settings.model_copy(update={"environment": "production", "storage_provider": "r2",
                                          "r2_account_id": "a", "r2_access_key_id": "b",
                                          "r2_secret_access_key": "c", "r2_bucket": "d", **kw})
        return production_problems(cfg, mountinfo=lambda: None)

    assert any("SMS_PROVIDER is 'console'" in p for p in problems(sms_provider="console"))
    missing = problems(sms_provider="ebulksms", ebulksms_username=None, ebulksms_api_key=None)
    assert any("EBULKSMS_USERNAME, EBULKSMS_API_KEY" in p for p in missing)
    ok = dict(sms_provider="ebulksms", ebulksms_username=USERNAME, ebulksms_api_key=API_KEY)
    assert not any("SMS" in p for p in problems(**ok))
    assert any("EBULKSMS_BASE_URL" in p for p in problems(**ok, ebulksms_base_url="http://127.0.0.1:9"))
    assert any("EBULKSMS_SENDER" in p for p in problems(**ok, ebulksms_sender="Far too long a name"))
    assert any("not known" in p for p in problems(sms_provider="twilio"))


# --- The migration ------------------------------------------------------------------------------


def test_the_sms_migration_goes_down_and_up(db, team, ebulk):
    from alembic import command
    from sqlalchemy import text

    from test_coalition_agents import _alembic

    send_pin(team["admin"], team["one"])
    db.close()
    cfg = _alembic()
    command.downgrade(cfg, "a1c3e5f7b9d0")
    with SessionLocal() as s:
        for table in ("sms_messages", "sms_control"):
            assert s.scalar(text(f"SELECT to_regclass('{table}')")) is None
        assert s.scalar(text("SELECT to_regclass('incidents')")) is not None  # the one before is untouched
    command.upgrade(cfg, "head")
    with SessionLocal() as s:
        # The newest migration (one head; it moves with every migration).
        from alembic.script import ScriptDirectory
        assert s.scalar(text("SELECT version_num FROM alembic_version")) == ScriptDirectory.from_config(cfg).get_current_head()
        assert s.scalar(text("SELECT count(*) FROM sms_messages")) == 0
        assert s.scalar(text("SELECT id FROM sms_control")) == 1  # the one control row
        checks = set(s.scalars(text("SELECT conname FROM pg_constraint WHERE conrelid = 'sms_messages'::regclass")))
        assert {"ck_sms_messages_status", "sms_messages_msgid_key"} <= checks
