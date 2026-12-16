"""Sign-in hardening from the pre-election audit (needs a test database):
attempt limits under parallel requests, lockouts strangers cannot impose on
the owner, sliding agent sessions, what account changes do to PINs and
sessions, equal work for known and unknown phones, and audit rows for each
step."""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.core import security
from app.core.config import settings
from app.models.agents import AuditLog
from app.models.auth import AuthSession, User
from app.services.agents import assign

AGENT_PHONE = "+2348030000001"
LOCAL_PHONE = "08030000001"
PIN = "482613"
PASSWORD = "correct-horse-battery"


def now() -> datetime:
    return datetime.now(timezone.utc)


def fresh() -> TestClient:
    from app.main import app

    return TestClient(app)


def parallel(fns):
    start = threading.Barrier(len(fns))

    def run(fn):
        start.wait()
        return fn()

    with ThreadPoolExecutor(len(fns)) as ex:
        return [f.result() for f in [ex.submit(run, fn) for fn in fns]]


def audits(db, action: str, **details) -> int:
    db.expire_all()
    query = select(func.count()).select_from(AuditLog).where(AuditLog.action == action)
    for key, value in details.items():
        query = query.where(AuditLog.details[key].astext == str(value))
    return db.scalar(query)


def reload(db, user: User) -> User:
    db.expire_all()
    return db.get(User, user.id)


def agent_login(c, pin=PIN, phone=LOCAL_PHONE):
    return c.post("/api/v1/auth/agent/login", json={"phone": phone, "pin": pin})


def staff_login(c, password=PASSWORD, email="boss@example.com"):
    return c.post("/api/v1/auth/staff/login", json={"email": email, "password": password})


# --- 4. Attempt limits hold under parallel requests ---------------------------------------


def test_twelve_wrong_pins_at_once_are_limited_to_five(db, make_user):
    agent = make_user("agent", phone=AGENT_PHONE, pin=PIN)
    clients = [fresh() for _ in range(12)]
    res = parallel([lambda c=c, i=i: agent_login(c, f"{700000 + i:06d}").status_code
                    for i, c in enumerate(clients)])
    assert audits(db, "auth.failed", kind="pin") == settings.max_failed_logins
    assert set(res) <= {401, 429} and res.count(429) >= 12 - settings.max_failed_logins
    assert reload(db, agent).stranger_locked_until is not None
    # The right PIN from one of those unknown devices is refused while locked.
    assert agent_login(clients[0]).status_code == 429


def test_twelve_wrong_passwords_at_once_are_limited_to_five(db, make_user):
    make_user("admin", email="boss@example.com")
    clients = [fresh() for _ in range(12)]
    parallel([lambda c=c, i=i: staff_login(c, f"wrong-password-{i:02d}").status_code
              for i, c in enumerate(clients)])
    assert audits(db, "auth.failed", kind="password") == settings.max_failed_logins
    assert staff_login(clients[0]).status_code == 429


def test_twelve_wrong_mfa_codes_at_once_are_limited_to_five(db, make_user):
    make_user("admin", email="boss@example.com")
    c = fresh()
    assert staff_login(c).status_code == 200
    secret = c.post("/api/v1/auth/staff/mfa/setup").json()["secret"]
    good = pyotp.TOTP(secret).now()
    wrong = [f"{(int(good) + i) % 1_000_000:06d}" for i in range(1, 13)]
    clients = []
    for _ in wrong:
        other = fresh()
        other.cookies.set(settings.session_cookie_name, c.cookies.get(settings.session_cookie_name))
        clients.append(other)
    parallel([lambda x=x, w=w: x.post("/api/v1/auth/staff/mfa", json={"code": w}).status_code
              for x, w in zip(clients, wrong)])
    assert audits(db, "auth.failed", kind="mfa") == settings.max_failed_logins
    assert c.post("/api/v1/auth/staff/mfa", json={"code": good}).status_code == 429


# --- 5. A stranger cannot lock the owner out -------------------------------------------------


def test_owner_device_still_signs_in_while_strangers_are_locked(db, make_user):
    agent = make_user("agent", phone=AGENT_PHONE, pin=PIN)
    owner = fresh()
    assert agent_login(owner).status_code == 200
    assert owner.cookies.get(settings.device_cookie_name)
    stranger = fresh()
    for _ in range(settings.max_failed_logins):
        agent_login(stranger, "000000")
    assert agent_login(stranger).status_code == 429
    assert agent_login(owner).status_code == 200
    a = reload(db, agent)
    assert a.locked_until is None and a.stranger_locked_until is not None


def test_owner_device_mistakes_are_counted_apart(db, make_user):
    agent = make_user("agent", phone=AGENT_PHONE, pin=PIN)
    owner = fresh()
    assert agent_login(owner).status_code == 200
    for _ in range(settings.max_failed_logins - 1):
        assert agent_login(owner, "000000").status_code == 401
    assert reload(db, agent).stranger_failed_attempts == 0
    assert agent_login(fresh(), "000000").status_code == 401
    assert agent_login(owner).status_code == 200


def test_a_device_cookie_for_another_account_counts_as_a_stranger(db, make_user):
    make_user("agent", phone=AGENT_PHONE, pin=PIN)
    other = make_user("agent", phone="+2348030000002", pin="593716")
    c = fresh()
    assert agent_login(c, "593716", "08030000002").status_code == 200
    for _ in range(settings.max_failed_logins):
        agent_login(c, "000000")
    assert agent_login(c).status_code == 429
    assert reload(db, other).stranger_locked_until is None


def test_a_forged_device_cookie_counts_as_a_stranger(db, make_user):
    agent = make_user("agent", phone=AGENT_PHONE, pin=PIN)
    c = fresh()
    c.cookies.set(settings.device_cookie_name, f"v1.{agent.id}.{'a' * 22}.1700000000.forged")
    for _ in range(settings.max_failed_logins):
        agent_login(c, "000000")
    assert reload(db, agent).stranger_locked_until is not None
    assert reload(db, agent).locked_until is None


def test_stranger_locks_grow_longer(db, make_user):
    agent = make_user("agent", phone=AGENT_PHONE, pin=PIN)
    stranger = fresh()
    lengths = []
    for _ in range(4):
        for _ in range(settings.max_failed_logins):
            agent_login(stranger, "000000")
        a = reload(db, agent)
        lengths.append(round((a.stranger_locked_until - now()).total_seconds() / 60))
        # The lock has run out: the next round starts.
        db.execute(update(User).where(User.id == agent.id)
                   .values(stranger_locked_until=now() - timedelta(seconds=1)))
        db.commit()
    assert lengths == [15, 60, 24 * 60, 24 * 60]


def test_staff_owner_device_still_signs_in_while_strangers_are_locked(db, make_user):
    admin = make_user("admin", email="boss@example.com")
    owner = fresh()
    assert staff_login(owner).status_code == 200
    secret = owner.post("/api/v1/auth/staff/mfa/setup").json()["secret"]
    assert owner.post("/api/v1/auth/staff/mfa", json={"code": pyotp.TOTP(secret).now()}).status_code == 200
    stranger = fresh()
    for _ in range(settings.max_failed_logins):
        staff_login(stranger, "nope-nope-nope")
    assert staff_login(stranger).status_code == 429
    assert staff_login(owner).status_code == 200
    assert reload(db, admin).locked_until is None


def test_admin_unlocks_an_agent_and_it_is_audited(db, geo, make_user, client_as):
    admin = make_user("admin", email="admin@example.com")
    agent = make_user("agent", phone=AGENT_PHONE, pin=PIN)
    assign(db, agent, geo["31-12-02-006"], actor_id=admin.id)
    db.commit()
    stranger = fresh()
    for _ in range(settings.max_failed_logins):
        agent_login(stranger, "000000")
    assert agent_login(stranger).status_code == 429
    coordinator = make_user("coordinator", email="c@example.com", scope_lga_id=geo["31-12-02-006"].ward.lga_id)
    assert client_as(coordinator).post(f"/api/v1/agents/{agent.id}/unlock").status_code == 403
    assert client_as(admin).post(f"/api/v1/agents/{agent.id}/unlock").status_code == 204
    a = reload(db, agent)
    assert a.stranger_locked_until is None and a.stranger_failed_attempts == 0
    assert a.stranger_lock_level == 0 and a.locked_until is None
    assert audits(db, "auth.unlocked") == 1
    assert agent_login(stranger).status_code == 200


def test_admin_unlocks_a_coordinator_super_admin_needed_for_an_admin(db, make_user, client_as):
    admin = make_user("admin", email="admin@example.com")
    super_admin = make_user("super_admin", email="root@example.com")
    other_admin = make_user("admin", email="other@example.com")
    db.execute(update(User).where(User.id == other_admin.id)
               .values(stranger_locked_until=now() + timedelta(hours=1)))
    db.commit()
    assert client_as(admin).post(f"/api/v1/users/{other_admin.id}/unlock").status_code == 403
    assert client_as(super_admin).post(f"/api/v1/users/{other_admin.id}/unlock").status_code == 204
    assert reload(db, other_admin).stranger_locked_until is None
    assert audits(db, "auth.unlocked") == 1


# --- 6. Agent sessions slide, up to 30 days -------------------------------------------------


def _session(db, client) -> AuthSession:
    db.expire_all()
    return db.scalar(select(AuthSession).where(
        AuthSession.token_hash == security.token_digest(client.cookies.get(settings.session_cookie_name))))


def test_an_active_agent_session_is_extended(db, make_user):
    make_user("agent", phone=AGENT_PHONE, pin=PIN)
    c = fresh()
    assert agent_login(c).status_code == 200
    s = _session(db, c)
    db.execute(update(AuthSession).where(AuthSession.id == s.id).values(expires_at=now() + timedelta(hours=2)))
    db.commit()
    assert c.get("/api/v1/auth/me").status_code == 200
    left = _session(db, c).expires_at - now()
    assert left > timedelta(days=settings.agent_session_days) - timedelta(minutes=5)


def test_an_agent_session_never_outlives_thirty_days(db, make_user):
    make_user("agent", phone=AGENT_PHONE, pin=PIN)
    c = fresh()
    assert agent_login(c).status_code == 200
    s = _session(db, c)
    created = now() - timedelta(days=29, hours=23)
    db.execute(update(AuthSession).where(AuthSession.id == s.id)
               .values(created_at=created, expires_at=now() + timedelta(minutes=30)))
    db.commit()
    assert c.get("/api/v1/auth/me").status_code == 200
    assert _session(db, c).expires_at <= created + timedelta(days=settings.agent_session_max_days)
    db.execute(update(AuthSession).where(AuthSession.id == s.id)
               .values(created_at=now() - timedelta(days=31), expires_at=now() - timedelta(seconds=1)))
    db.commit()
    assert c.get("/api/v1/auth/me").status_code == 401


def test_the_agent_cookie_lasts_as_long_as_the_hard_maximum(db, make_user):
    make_user("agent", phone=AGENT_PHONE, pin=PIN)
    r = agent_login(fresh())
    cookie = next(h for h in r.headers.get_list("set-cookie") if h.startswith(settings.session_cookie_name))
    assert f"Max-Age={settings.agent_session_max_days * 86400}" in cookie


# --- 12. What account changes do to PINs and sessions --------------------------------------


@pytest.fixture
def managed_agent(db, geo, make_user, client_as):
    admin = make_user("admin", email="admin@example.com")
    agent = make_user("agent", phone=AGENT_PHONE)
    assign(db, agent, geo["31-12-02-006"], actor_id=admin.id)
    db.commit()
    return agent, client_as(admin)


def test_a_new_pin_lifts_every_lock(db, managed_agent):
    agent, as_admin = managed_agent
    stranger = fresh()
    for _ in range(settings.max_failed_logins):
        agent_login(stranger, "000000")
    owner = fresh()  # a new phone: no device cookie
    r = as_admin.post(f"/api/v1/agents/{agent.id}/pin", json={"deliver": "show"})
    assert r.status_code == 200
    a = reload(db, agent)
    assert a.stranger_locked_until is None and a.locked_until is None
    assert agent_login(owner, r.json()["pin"]).status_code == 200


def test_a_phone_change_keeps_the_pin_and_ends_sessions(db, managed_agent, client_as):
    agent, as_admin = managed_agent
    pin = as_admin.post(f"/api/v1/agents/{agent.id}/pin", json={"deliver": "show"}).json()["pin"]
    signed_in = client_as(reload(db, agent))
    assert as_admin.patch(f"/api/v1/agents/{agent.id}", json={"phone": "08030000777"}).status_code == 200
    assert signed_in.get("/api/v1/auth/me").status_code == 401
    assert agent_login(fresh(), pin, "08030000777").status_code == 200
    assert agent_login(fresh(), pin).status_code == 401


def test_a_deactivated_agent_gets_no_pin(db, managed_agent):
    agent, as_admin = managed_agent
    assert as_admin.patch(f"/api/v1/agents/{agent.id}", json={"is_active": False}).status_code == 200
    r = as_admin.post(f"/api/v1/agents/{agent.id}/pin", json={"deliver": "show"})
    assert r.status_code == 409
    assert set(r.json()) == {"detail"}


# --- 16. Equal work for known and unknown phones; audit rows ---------------------------------


@pytest.fixture
def hash_calls(monkeypatch):
    calls = {"n": 0}
    real = security._hasher

    class Counting:
        def hash(self, value):
            calls["n"] += 1
            return real.hash(value)

        def verify(self, stored, value):
            calls["n"] += 1
            return real.verify(stored, value)

    monkeypatch.setattr(security, "_hasher", Counting())
    return calls


def _hashes(calls, fn) -> int:
    before = calls["n"]
    fn()
    return calls["n"] - before


def test_pin_sign_in_does_the_same_work_for_unknown_phones_no_pin_and_wrong_pins(
    db, make_user, hash_calls
):
    make_user("agent", phone=AGENT_PHONE, pin=PIN)
    make_user("agent", phone="+2348030000002")  # no PIN yet
    c = fresh()
    unknown = _hashes(hash_calls, lambda: agent_login(c, "000000", "08039999999"))
    no_pin = _hashes(hash_calls, lambda: agent_login(c, "000000", "08030000002"))
    wrong = _hashes(hash_calls, lambda: agent_login(c, "000000"))
    assert unknown == no_pin == wrong == 1


def test_sign_in_steps_are_audited(db, make_user):
    make_user("agent", phone=AGENT_PHONE, pin=PIN)
    make_user("admin", email="boss@example.com")
    c = fresh()
    assert agent_login(c, "000000").status_code == 401
    assert audits(db, "auth.failed", kind="pin") == 1
    assert agent_login(c).status_code == 200
    assert audits(db, "auth.login", method="pin") == 1
    s = fresh()
    assert staff_login(s).status_code == 200
    assert audits(db, "auth.password_ok") == 1
    assert s.post("/api/v1/auth/staff/mfa/setup").status_code == 200
    assert audits(db, "auth.mfa_setup_started") == 1
