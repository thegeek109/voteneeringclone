"""Sign-in end to end (needs TEST_DATABASE_URL)."""

from datetime import datetime, timedelta, timezone

import pyotp
from sqlalchemy import select

from app.models.agents import AuditLog
from app.models.auth import AuthSession, User

PHONE = "08030000001"


# --- Agents ----------------------------------------------------------------

def test_an_agent_without_a_pin_is_told_to_call_the_room(client, db, make_user):
    make_user("agent", phone="+2348030000001", full_name="Ada Agent")
    r = client.post("/api/v1/auth/agent/login", json={"phone": PHONE, "pin": "258046"})
    assert r.status_code == 401
    assert r.json()["detail"] == "You do not have a PIN yet. Call the situation room."
    # Not a wrong guess: nothing counted.
    assert db.scalar(select(AuditLog).where(AuditLog.action == "auth.failed")) is None


def test_agent_sign_in_needs_six_digits(client, db, make_user):
    agent = make_user("agent", phone="+2348030000001", pin="2580")  # an old 4-digit PIN
    for pin in ("2580", "25804", "2580461", "25804a", ""):
        r = client.post("/api/v1/auth/agent/login", json={"phone": PHONE, "pin": pin})
        assert r.status_code == 422, pin
        assert r.json()["detail"] == "Enter your 6-digit PIN."
    db.refresh(agent)
    assert agent.failed_attempts == agent.stranger_failed_attempts == 0


def test_agent_signs_in_with_phone_and_pin(client, make_user):
    make_user("agent", phone="+2348030000001", full_name="Ada Agent", pin="258046")
    r = client.post(
        "/api/v1/auth/agent/login", json={"phone": "+234 803 000 0001", "pin": " 258046 "}
    )
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "agent" and r.json()["pin_set"] is True
    assert client.get("/api/v1/auth/me").json()["full_name"] == "Ada Agent"


def test_unknown_numbers_and_wrong_pins_get_the_same_answer(client, make_user):
    make_user("agent", phone="+2348030000001", pin="258046")
    unknown = client.post("/api/v1/auth/agent/login", json={"phone": "08099999999", "pin": "258046"})
    wrong = client.post("/api/v1/auth/agent/login", json={"phone": PHONE, "pin": "258047"})
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json() == {"detail": "Phone number or PIN is wrong."}


def test_the_sms_code_endpoints_are_gone(client, make_user):
    make_user("agent", phone="+2348030000001")
    assert client.post("/api/v1/auth/agent/request-code", json={"phone": PHONE}).status_code == 404
    r = client.post("/api/v1/auth/agent/set-pin",
                    json={"phone": PHONE, "code": "123456", "pin": "258046"})
    assert r.status_code == 404


def test_five_wrong_pins_lock_the_account(client, db, make_user):
    make_user("agent", phone="+2348030000001", pin="258046")
    for _ in range(4):
        r = client.post("/api/v1/auth/agent/login", json={"phone": PHONE, "pin": "999999"})
        assert r.status_code == 401
    r = client.post("/api/v1/auth/agent/login", json={"phone": PHONE, "pin": "999999"})
    assert r.status_code == 429
    # Locked: even the right PIN is refused.
    r = client.post("/api/v1/auth/agent/login", json={"phone": PHONE, "pin": "258046"})
    assert r.status_code == 429

    failures = db.scalars(select(AuditLog).where(AuditLog.action == "auth.failed")).all()
    assert len(failures) == 5


def test_deactivated_agent_cannot_sign_in_or_use_session(client, client_as, db, make_user):
    agent = make_user("agent", phone="+2348030000001", pin="258046")
    signed_in = client_as(agent)
    assert signed_in.get("/api/v1/auth/me").status_code == 200
    agent.is_active = False
    db.commit()
    assert signed_in.get("/api/v1/auth/me").status_code == 401
    r = client.post("/api/v1/auth/agent/login", json={"phone": PHONE, "pin": "258046"})
    assert r.status_code == 401


def test_logout_revokes_the_session(client, db, make_user):
    make_user("agent", phone="+2348030000001", pin="258046")
    client.post("/api/v1/auth/agent/login", json={"phone": PHONE, "pin": "258046"})
    token = client.cookies.get("bi_session")
    assert client.post("/api/v1/auth/logout").status_code == 204
    client.cookies.set("bi_session", token)
    assert client.get("/api/v1/auth/me").status_code == 401


def test_expired_session_is_refused(client_as, db, make_user):
    agent = make_user("agent", phone="+2348030000001")
    c = client_as(agent)
    session = db.scalar(select(AuthSession).where(AuthSession.user_id == agent.id))
    session.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    assert c.get("/api/v1/auth/me").status_code == 401


def test_session_token_is_stored_hashed(client, db, make_user):
    make_user("agent", phone="+2348030000001", pin="258046")
    client.post("/api/v1/auth/agent/login", json={"phone": PHONE, "pin": "258046"})
    token = client.cookies.get("bi_session")
    stored = db.scalars(select(AuthSession.token_hash)).all()
    assert token not in stored
    assert len(stored) == 1 and len(stored[0]) == 64


# --- Staff -----------------------------------------------------------------

def test_staff_first_login_enrols_mfa_then_signs_in(client, db, make_user):
    make_user("admin", email="admin@example.com", password="correct-horse-battery")

    r = client.post(
        "/api/v1/auth/staff/login",
        json={"email": "Admin@Example.com", "password": "correct-horse-battery"},
    )
    assert r.status_code == 200
    assert r.json() == {"mfa_enrolled": False, "password_change_required": False}

    # Password alone grants nothing.
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/lgas").status_code == 401

    setup = client.post("/api/v1/auth/staff/mfa/setup").json()
    assert setup["otpauth_uri"].startswith("otpauth://totp/")
    code = pyotp.TOTP(setup["secret"]).now()

    r = client.post("/api/v1/auth/staff/mfa", json={"code": code})
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "admin"
    assert client.get("/api/v1/auth/me").status_code == 200

    # Enrolment cannot be restarted once MFA is on.
    client.cookies.clear()
    r = client.post(
        "/api/v1/auth/staff/login",
        json={"email": "admin@example.com", "password": "correct-horse-battery"},
    )
    assert r.json() == {"mfa_enrolled": True, "password_change_required": False}
    assert client.post("/api/v1/auth/staff/mfa/setup").status_code == 409
    # The same TOTP code cannot be replayed.
    assert client.post("/api/v1/auth/staff/mfa", json={"code": code}).status_code == 401


def test_staff_wrong_password(client, make_user):
    make_user("admin", email="admin@example.com", password="correct-horse-battery")
    r = client.post(
        "/api/v1/auth/staff/login",
        json={"email": "admin@example.com", "password": "wrong-password-123"},
    )
    assert r.status_code == 401
    assert r.json()["detail"] == "Email or password is wrong."


def test_agents_cannot_use_staff_login(client, make_user):
    make_user("agent", phone="+2348030000001", email=None)
    r = client.post(
        "/api/v1/auth/staff/login",
        json={"email": "agent@example.com", "password": "correct-horse-battery"},
    )
    assert r.status_code == 401


def test_mfa_step_requires_pending_session(client):
    assert client.post("/api/v1/auth/staff/mfa", json={"code": "123456"}).status_code == 401
