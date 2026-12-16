"""Staff screen: accounts, temporary passwords, first sign-in, resets and the
rules on who may change what (needs a test database)."""

import re
from datetime import timedelta

import pyotp
import pytest
from sqlalchemy import select

from app.api.deps import utcnow
from app.models.agents import AuditLog
from app.models.auth import User
from app.models.geography import LGA, Ward
from app.services import users as user_service

TEMP = re.compile(r"^[A-HJKMNP-Z2-9]{4}(-[A-HJKMNP-Z2-9]{4}){3}$")


def _lga(db, code):
    return db.scalar(select(LGA).where(LGA.code == code))


def _ward(db, lga_code, ward_code):
    return db.scalar(select(Ward).join(LGA).where(LGA.code == lga_code, Ward.code == ward_code))


def _audit(db, action, user_id):
    return list(db.scalars(
        select(AuditLog).where(AuditLog.action == action, AuditLog.entity_id == str(user_id))
    ))


def _create(c, **body):
    body = {"role": "legal", "full_name": "New Counsel", "email": "counsel.new@example.com", **body}
    r = c.post("/api/v1/users", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _sign_in(client, email, password):
    return client.post("/api/v1/auth/staff/login", json={"email": email, "password": password})


@pytest.fixture
def sa(make_user):
    return make_user("super_admin", email="sa@example.com", full_name="Sade Super")


# --- Add an account -------------------------------------------------------------------------


def test_new_account_gets_a_temporary_password_shown_once(client_as, db, sa):
    c = client_as(sa)
    made = _create(c)
    temp = made["temporary_password"]
    assert TEMP.match(temp), temp
    assert made["password_must_change"] is True and made["mfa_enabled"] is False
    # Never again: not in the list, not in the audit log, only a hash stored.
    listed = c.get("/api/v1/users").json()
    row = next(u for u in listed if u["id"] == made["id"])
    assert "temporary_password" not in row
    assert all(temp not in str(e.details) for e in db.scalars(select(AuditLog)))
    user = db.get(User, made["id"])
    assert temp not in (user.password_hash or "")
    [entry] = _audit(db, "user.create", made["id"])
    assert entry.details["temporary_password"] is True and entry.details["role"] == "legal"
    # Two accounts never get the same one.
    assert _create(c, email="other@example.com")["temporary_password"] != temp


def test_the_screen_cannot_choose_a_password_or_change_a_role(client_as, db, sa, make_user):
    c = client_as(sa)
    r = c.post("/api/v1/users", json={"role": "legal", "full_name": "X", "email": "x@example.com",
                                      "password": "a-long-enough-password"})
    assert r.status_code == 422
    admin = make_user("admin", email="admin@example.com")
    assert c.patch(f"/api/v1/users/{admin.id}", json={"role": "coordinator"}).status_code == 422
    assert c.patch(f"/api/v1/users/{sa.id}", json={"role": "admin"}).status_code == 422
    assert c.patch(f"/api/v1/users/{admin.id}", json={"password": "a-long-enough-password"}).status_code == 422
    db.refresh(admin), db.refresh(sa)
    assert admin.role.value == "admin" and sa.role.value == "super_admin"


def test_who_may_add_what(client_as, db, geo, sa, make_user):
    admin = make_user("admin", email="admin@example.com")
    lga = str(_lga(db, "12").id)
    a = client_as(admin)
    for role in ("admin", "super_admin", "legal"):
        r = a.post("/api/v1/users", json={"role": role, "full_name": "X", "email": f"{role}.x@example.com"})
        assert r.status_code == 403, role
    made = _create(a, role="coordinator", email="co@example.com", scope_lga_id=lga, phone="0803 111 2222")
    assert made["area"] == f"{_lga(db, '12').name} LGA" and made["phone"] == "+2348031112222"
    s = client_as(sa)
    for role in ("admin", "super_admin", "legal"):
        assert _create(s, role=role, email=f"{role}.y@example.com")["role"] == role
    ward = _ward(db, "12", "02")
    made = _create(s, role="coordinator", email="co.ward@example.com", scope_ward_id=str(ward.id))
    assert made["area"] == f"{ward.name} ward, {ward.lga.name}"


# --- First sign-in ---------------------------------------------------------------------------


def test_first_sign_in_sets_own_password_then_authenticator(client, client_as, db, sa):
    made = _create(client_as(sa))
    email, temp = made["email"], made["temporary_password"]

    r = _sign_in(client, email, temp)
    assert r.status_code == 200
    assert r.json() == {"mfa_enrolled": False, "password_change_required": True}
    # Nothing else until the password is set.
    assert client.post("/api/v1/auth/staff/mfa/setup").status_code == 409
    assert client.post("/api/v1/auth/staff/mfa", json={"code": "123456"}).status_code == 409
    assert client.get("/api/v1/auth/me").status_code == 401
    short = client.post("/api/v1/auth/staff/password", json={"new_password": "too-short"})
    assert short.status_code == 422
    same = client.post("/api/v1/auth/staff/password", json={"new_password": temp})
    assert same.status_code == 422 and "temporary" in same.json()["detail"]
    ok = client.post("/api/v1/auth/staff/password", json={"new_password": "my-own-long-password"})
    assert ok.status_code == 204
    assert _audit(db, "auth.password_set", made["id"])
    # Only once.
    again = client.post("/api/v1/auth/staff/password", json={"new_password": "another-long-password"})
    assert again.status_code == 409

    setup = client.post("/api/v1/auth/staff/mfa/setup").json()
    r = client.post("/api/v1/auth/staff/mfa", json={"code": pyotp.TOTP(setup["secret"]).now()})
    assert r.status_code == 200 and r.json()["role"] == "legal"

    client.post("/api/v1/auth/logout")
    assert _sign_in(client, email, temp).status_code == 401
    r = _sign_in(client, email, "my-own-long-password")
    assert r.json() == {"mfa_enrolled": True, "password_change_required": False}


def test_set_password_needs_the_password_step(client, client_as, sa):
    assert client.post("/api/v1/auth/staff/password", json={"new_password": "my-own-long-password"}).status_code == 401
    # A signed-in session is not a pending one either.
    assert client_as(sa).post("/api/v1/auth/staff/password",
                              json={"new_password": "my-own-long-password"}).status_code == 401


# --- Per-account actions ---------------------------------------------------------------------


def test_reset_password_gives_a_new_temporary_one_and_signs_out(client, client_as, db, sa, make_user):
    admin = make_user("admin", email="admin@example.com")
    signed_in = client_as(admin)
    r = client_as(sa).post(f"/api/v1/users/{admin.id}/reset-password")
    assert r.status_code == 200
    temp = r.json()["temporary_password"]
    assert TEMP.match(temp)
    assert signed_in.get("/api/v1/auth/me").status_code == 401
    assert _sign_in(client, "admin@example.com", "correct-horse-battery").status_code == 401
    assert _sign_in(client, "admin@example.com", temp).json()["password_change_required"] is True
    [entry] = _audit(db, "user.password_reset", admin.id)
    assert entry.actor_id == sa.id and temp not in str(entry.details)


def test_nobody_resets_their_own_password_or_authenticator(client_as, db, sa):
    c = client_as(sa)
    assert c.post(f"/api/v1/users/{sa.id}/reset-password").status_code == 422
    assert c.patch(f"/api/v1/users/{sa.id}", json={"reset_mfa": True}).status_code == 422
    assert c.patch(f"/api/v1/users/{sa.id}", json={"is_active": False}).status_code == 422
    db.refresh(sa)
    assert sa.is_active and not sa.password_must_change


def test_admins_change_only_coordinators(client_as, db, geo, make_user):
    admin = make_user("admin", email="admin@example.com")
    legal = make_user("legal", email="counsel@example.com")
    other = make_user("admin", email="other.admin@example.com")
    coord = make_user("coordinator", email="co@example.com", scope_lga_id=_lga(db, "12").id)
    a = client_as(admin)
    rows = {u["email"]: u for u in a.get("/api/v1/users").json()}
    assert rows["co@example.com"]["can_manage"] is True
    assert rows["counsel@example.com"]["can_manage"] is False
    assert rows["other.admin@example.com"]["can_manage"] is False
    assert rows["admin@example.com"]["is_self"] is True
    for target in (legal, other):
        assert a.post(f"/api/v1/users/{target.id}/reset-password").status_code == 403
        assert a.post(f"/api/v1/users/{target.id}/unlock").status_code == 403
        assert a.patch(f"/api/v1/users/{target.id}", json={"is_active": False}).status_code == 403
        assert a.patch(f"/api/v1/users/{target.id}", json={"reset_mfa": True}).status_code == 403
    assert a.post(f"/api/v1/users/{coord.id}/reset-password").status_code == 200
    assert a.patch(f"/api/v1/users/{coord.id}", json={"reset_mfa": True}).status_code == 200


def test_deactivate_and_reactivate(client, client_as, db, sa, make_user):
    legal = make_user("legal", email="counsel@example.com")
    c = client_as(sa)
    r = c.patch(f"/api/v1/users/{legal.id}", json={"is_active": False})
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert _sign_in(client, "counsel@example.com", "correct-horse-battery").status_code == 401
    # A deactivated account gets no new password until it is reactivated.
    assert c.post(f"/api/v1/users/{legal.id}/reset-password").status_code == 409
    r = c.patch(f"/api/v1/users/{legal.id}", json={"is_active": True})
    assert r.status_code == 200 and r.json()["is_active"] is True
    assert _sign_in(client, "counsel@example.com", "correct-horse-battery").status_code == 200
    changes = [e.details for e in _audit(db, "user.update", legal.id)]
    assert changes == [{"is_active": False}, {"is_active": True}]


def test_unlock_shows_and_clears_a_lock(client_as, db, sa, make_user):
    legal = make_user("legal", email="counsel@example.com")
    legal.stranger_locked_until = utcnow() + timedelta(hours=1)
    db.commit()
    c = client_as(sa)
    row = next(u for u in c.get("/api/v1/users").json() if u["id"] == str(legal.id))
    assert row["locked"] is True
    assert c.post(f"/api/v1/users/{legal.id}/unlock").status_code == 204
    row = next(u for u in c.get("/api/v1/users").json() if u["id"] == str(legal.id))
    assert row["locked"] is False
    assert _audit(db, "auth.unlocked", legal.id)


def test_reset_authenticator_makes_them_set_it_up_again(client, client_as, db, sa, make_user):
    admin = make_user("admin", email="admin@example.com", mfa_enabled_at=utcnow())
    r = client_as(sa).patch(f"/api/v1/users/{admin.id}", json={"reset_mfa": True})
    assert r.status_code == 200 and r.json()["mfa_enabled"] is False
    assert _sign_in(client, "admin@example.com", "correct-horse-battery").json() == {
        "mfa_enrolled": False, "password_change_required": False,
    }
    assert [e.details for e in _audit(db, "user.update", admin.id)] == [{"mfa": "reset"}]


# --- The last super admin ----------------------------------------------------------------------


def test_one_super_admin_may_deactivate_another(client_as, db, sa, make_user):
    other = make_user("super_admin", email="sa2@example.com")
    assert client_as(sa).patch(f"/api/v1/users/{other.id}", json={"is_active": False}).status_code == 200


def test_the_last_active_super_admin_cannot_be_deactivated(db, sa, make_user):
    """Two super admins deactivating each other at the same moment: the second
    finds the first already gone (the rows are locked and read fresh) and is
    refused, so one always stays."""
    other = make_user("super_admin", email="sa2@example.com")
    other.is_active = False  # the first of the two requests has committed
    db.commit()
    with pytest.raises(user_service.UserError) as refused:
        user_service.update_staff(db, sa, actor=other, is_active=False)
    assert refused.value.status_code == 409
    assert "last active super admin" in refused.value.message
    db.rollback()
    db.refresh(sa)
    assert sa.is_active
