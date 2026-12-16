"""Sign-in rules.

Agents: phone + 6-digit PIN. Admins issue every PIN (app/services/pins.py);
there is no SMS code and an agent cannot set or change their own PIN.
Staff (coordinator/admin/super admin): email + password, then TOTP code.

Wrong attempts are counted on the user's row under a row lock, so parallel
requests cannot get more guesses than the limit. Attempts from a device that
has signed in to the account before (its signed device cookie) are counted
apart from every other device's: five wrong attempts from the owner's device
lock that device for 15 minutes; five from unknown devices lock unknown
devices for 15 minutes, then 1 hour, then 24 hours, while the owner's device
still works. Admins can unlock an account, and a new PIN lifts every lock
(both audited).
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import (
    MIN_PASSWORD_LENGTH,
    decrypt_mfa_secret,
    device_token_user,
    encrypt_mfa_secret,
    hash_secret,
    is_agent_pin_shaped,
    is_valid_password,
    mfa_provisioning_uri,
    new_device_token,
    new_mfa_secret,
    new_session_token,
    normalize_phone,
    token_digest,
    verify_secret,
    verify_totp,
)
from app.models.auth import (
    ACCOUNT_ROLES,
    AuthSession,
    User,
    UserRole,
)
from app.services import audit

WRONG_PIN = "Phone number or PIN is wrong."
WRONG_PASSWORD = "Email or password is wrong."
PIN_SHAPE = "Enter your 6-digit PIN."
NO_PIN = "You do not have a PIN yet. Call the situation room."
WRONG_MFA = "The 6-digit code is wrong. Check your authenticator app."


class AuthError(Exception):
    def __init__(self, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass
class NewSession:
    token: str
    max_age_seconds: int
    # A fresh device cookie for a completed sign-in (None for MFA pending).
    device_token: str | None = None


# Locks for unknown devices, one after another. The run starts again once
# a day has passed since the last lock ended.
STRANGER_LOCKS = (timedelta(minutes=15), timedelta(hours=1), timedelta(hours=24))
STRANGER_LEVEL_RESET = timedelta(hours=24)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _locked_message(until: datetime) -> str:
    minutes = max(1, -(-int((until - _now()).total_seconds()) // 60))
    wait = f"{minutes} minutes" if minutes < 120 else f"{round(minutes / 60)} hours"
    return (
        f"Too many wrong attempts. Wait {wait} and try again, or call the "
        "situation room."
    )


def known_device(user: User, device_token: str | None) -> bool:
    """This browser signed in to this account before (valid device cookie)."""
    return device_token_user(device_token) == str(user.id)


def _check_not_locked(user: User, known: bool) -> None:
    until = user.locked_until if known else user.stranger_locked_until
    if until is not None and until > _now():
        raise AuthError(_locked_message(until), 429)


def _register_failure(
    db: Session, user: User, ip: str | None, kind: str, known: bool
) -> None:
    """Count a wrong attempt on the locked user row, then commit."""
    now = _now()
    if known:
        user.failed_attempts += 1
        locked = user.failed_attempts >= settings.max_failed_logins
        if locked:
            user.locked_until = now + timedelta(minutes=settings.lockout_minutes)
            user.failed_attempts = 0
        until = user.locked_until
    else:
        user.stranger_failed_attempts += 1
        locked = user.stranger_failed_attempts >= settings.max_failed_logins
        if locked:
            level = user.stranger_lock_level
            last = user.stranger_locked_until
            if last is not None and last < now - STRANGER_LEVEL_RESET:
                level = 0
            user.stranger_locked_until = now + STRANGER_LOCKS[min(level, len(STRANGER_LOCKS) - 1)]
            user.stranger_lock_level = level + 1
            user.stranger_failed_attempts = 0
        until = user.stranger_locked_until
    audit.record(
        db,
        "auth.failed",
        actor_id=user.id,
        entity_type="user",
        entity_id=user.id,
        details={"kind": kind, "locked": locked,
                 "device": "known" if known else "unknown"},
        ip=ip,
    )
    db.commit()
    if locked:
        raise AuthError(_locked_message(until), 429)


def _clear_failures(user: User, known: bool) -> None:
    """A right answer resets the counter for the kind of device it came from."""
    if known:
        user.failed_attempts = 0
        user.locked_until = None
    else:
        user.stranger_failed_attempts = 0
        user.stranger_locked_until = None
        user.stranger_lock_level = 0


def clear_all_failures(user: User) -> None:
    _clear_failures(user, True)
    _clear_failures(user, False)


def unlock(db: Session, user: User, *, actor_id: uuid.UUID, ip: str | None) -> None:
    """An admin lifts every lock on the account (audited). Does not commit."""
    audit.record(
        db, "auth.unlocked", actor_id=actor_id, entity_type="user", entity_id=user.id,
        ip=ip,
        details={
            "locked_until": user.locked_until.isoformat() if user.locked_until else None,
            "stranger_locked_until": user.stranger_locked_until.isoformat()
            if user.stranger_locked_until else None,
            "stranger_lock_level": user.stranger_lock_level,
        },
    )
    clear_all_failures(user)


def create_session(
    db: Session,
    user: User,
    *,
    ip: str | None,
    user_agent: str | None,
    mfa_pending: bool = False,
) -> NewSession:
    if mfa_pending:
        lifetime = timedelta(minutes=settings.mfa_pending_minutes)
    elif user.role == UserRole.AGENT:
        lifetime = timedelta(days=settings.agent_session_days)
    else:
        lifetime = timedelta(hours=settings.staff_session_hours)
    # Agent sessions slide (app/api/deps.py), so the cookie lasts as long as
    # the hard maximum; the server decides when the session ends.
    cookie_age = (
        timedelta(days=settings.agent_session_max_days)
        if user.role == UserRole.AGENT and not mfa_pending
        else lifetime
    )
    token = new_session_token()
    db.add(
        AuthSession(
            user_id=user.id,
            token_hash=token_digest(token),
            is_mfa_pending=mfa_pending,
            expires_at=_now() + lifetime,
            ip=ip,
            user_agent=(user_agent or "")[:500] or None,
        )
    )
    return NewSession(
        token, int(cookie_age.total_seconds()),
        None if mfa_pending else new_device_token(user.id),
    )


def revoke_all_sessions(db: Session, user_id: uuid.UUID) -> None:
    db.execute(
        update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=_now())
    )


def _locked(query):
    """Lock the user row for the rest of the transaction and read it fresh,
    so parallel attempts are counted one after another."""
    return query.with_for_update().execution_options(populate_existing=True)


def _active_agent_by_phone(
    db: Session, raw_phone: str, *, lock: bool = False
) -> User | None:
    phone = normalize_phone(raw_phone)
    if phone is None:
        return None
    query = select(User).where(
        User.phone == phone,
        User.role == UserRole.AGENT,
        User.is_active.is_(True),
    )
    return db.scalar(_locked(query) if lock else query)


# --- Agents ----------------------------------------------------------------

def agent_login(
    db: Session, phone: str, pin: str, *, ip: str | None, user_agent: str | None,
    device_token: str | None = None,
) -> tuple[User, NewSession]:
    pin = (pin or "").strip()
    if not is_agent_pin_shaped(pin):
        # Not a guess at a PIN: not counted, nothing looked up.
        raise AuthError(PIN_SHAPE, 422)
    user = _active_agent_by_phone(db, phone, lock=True)
    if user is None:
        verify_secret(None, pin)  # equal timing
        raise AuthError(WRONG_PIN)
    if user.pin_hash is None:
        verify_secret(None, pin)  # equal timing
        db.rollback()
        raise AuthError(NO_PIN)
    known = known_device(user, device_token)
    try:
        _check_not_locked(user, known)
    except AuthError:
        db.rollback()
        raise
    if not verify_secret(user.pin_hash, pin):
        _register_failure(db, user, ip, "pin", known)
        raise AuthError(WRONG_PIN)
    _clear_failures(user, known)
    user.last_login_at = _now()
    session = create_session(db, user, ip=ip, user_agent=user_agent)
    audit.record(
        db, "auth.login", actor_id=user.id, entity_type="user",
        entity_id=user.id, details={"method": "pin"}, ip=ip,
    )
    db.commit()
    return user, session


# --- Staff -----------------------------------------------------------------

def staff_password_login(
    db: Session,
    email: str,
    password: str,
    *,
    ip: str | None,
    user_agent: str | None,
    device_token: str | None = None,
) -> tuple[User, NewSession]:
    user = db.scalar(_locked(
        select(User).where(
            User.email == (email or "").strip().lower(),
            User.role.in_(ACCOUNT_ROLES),
            User.is_active.is_(True),
        )
    ))
    if user is None:
        verify_secret(None, password)
        raise AuthError(WRONG_PASSWORD)
    known = known_device(user, device_token)
    try:
        _check_not_locked(user, known)
    except AuthError:
        db.rollback()
        raise
    if not verify_secret(user.password_hash, password):
        _register_failure(db, user, ip, "password", known)
        raise AuthError(WRONG_PASSWORD)
    session = create_session(
        db, user, ip=ip, user_agent=user_agent, mfa_pending=True
    )
    audit.record(
        db, "auth.password_ok", actor_id=user.id, entity_type="user",
        entity_id=user.id, ip=ip, details={"device": "known" if known else "unknown"},
    )
    db.commit()
    return user, session


SET_PASSWORD_FIRST = "Set your own password first."


def staff_set_password(
    db: Session, pending: AuthSession, new_password: str, *, ip: str | None = None
) -> None:
    """Replace a temporary password (new account or reset) with the
    person's own, during sign-in: after the temporary password was accepted,
    before the authenticator step. The session stays pending."""
    user = db.scalar(_locked(select(User).where(User.id == pending.user_id)))
    if not user.password_must_change:
        raise AuthError("Your password is already set.", 409)
    if not is_valid_password(new_password):
        raise AuthError(f"Choose a password of at least {MIN_PASSWORD_LENGTH} characters.", 422)
    if verify_secret(user.password_hash, new_password):
        raise AuthError("Choose a new password, not the temporary one.", 422)
    user.password_hash = hash_secret(new_password)
    user.password_must_change = False
    audit.record(
        db, "auth.password_set", actor_id=user.id, entity_type="user",
        entity_id=user.id, ip=ip,
    )
    db.commit()


def staff_mfa_setup(db: Session, user: User, *, ip: str | None = None) -> tuple[str, str]:
    """Start authenticator enrolment. Only before MFA is turned on, and only
    once a temporary password has been replaced."""
    if user.password_must_change:
        raise AuthError(SET_PASSWORD_FIRST, 409)
    if user.mfa_enabled_at is not None:
        raise AuthError(
            "Two-step sign-in is already set up. Ask a super admin to "
            "reset it if you lost your phone.",
            409,
        )
    secret = new_mfa_secret()
    user.mfa_secret_encrypted = encrypt_mfa_secret(secret)
    audit.record(
        db, "auth.mfa_setup_started", actor_id=user.id, entity_type="user",
        entity_id=user.id, ip=ip,
    )
    db.commit()
    return secret, mfa_provisioning_uri(secret, user.email or "")


def staff_mfa_verify(
    db: Session,
    pending: AuthSession,
    code: str,
    *,
    ip: str | None,
    user_agent: str | None,
    device_token: str | None = None,
) -> tuple[User, NewSession]:
    user = db.scalar(_locked(select(User).where(User.id == pending.user_id)))
    if user.password_must_change:
        db.rollback()
        raise AuthError(SET_PASSWORD_FIRST, 409)
    known = known_device(user, device_token)
    try:
        _check_not_locked(user, known)
    except AuthError:
        db.rollback()
        raise
    secret = (
        decrypt_mfa_secret(user.mfa_secret_encrypted)
        if user.mfa_secret_encrypted
        else None
    )
    if secret is None:
        raise AuthError("Set up your authenticator app first.", 409)
    step = verify_totp(secret, code, user.mfa_last_step)
    if step is None:
        _register_failure(db, user, ip, "mfa", known)
        raise AuthError(WRONG_MFA)

    now = _now()
    enrolled_now = user.mfa_enabled_at is None
    user.mfa_last_step = step
    user.mfa_enabled_at = user.mfa_enabled_at or now
    user.last_login_at = now
    _clear_failures(user, known)
    pending.revoked_at = now
    session = create_session(db, user, ip=ip, user_agent=user_agent)
    audit.record(
        db, "auth.login", actor_id=user.id, entity_type="user",
        entity_id=user.id,
        details={"method": "password+mfa", "mfa_enrolled_now": enrolled_now},
        ip=ip,
    )
    db.commit()
    return user, session
