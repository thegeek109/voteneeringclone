"""Staff accounts (coordinators, admins, super admins), the legal team and
executives (spec 8.24: an election and area, or everything; super admins only).

New accounts and password resets get a temporary password the system
generates. It is returned once (the Staff screen shows it once) and stored
only as a hash; the person must set their own at the next sign-in, before the
authenticator step. Nobody can deactivate themselves or reset their own
password or authenticator here, roles never change, and the last active super
admin cannot be deactivated.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import (
    MIN_PASSWORD_LENGTH,
    generate_temporary_password,
    hash_secret,
    is_valid_password,
    normalize_phone,
)
from app.models.auth import ACCOUNT_ROLES, User, UserRole
from app.models.geography import LGA, Ward
from app.services import audit
from app.services.auth import revoke_all_sessions
from app.services import executive as executive_service


class UserError(Exception):
    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass
class CreatedStaff:
    user: User
    # Only when the system made the password (not the CLI's own choice).
    temporary_password: str | None


def can_manage(actor: User, role: UserRole) -> bool:
    """Super admins manage every staff role and the legal team; admins manage
    coordinators."""
    if actor.role == UserRole.SUPER_ADMIN:
        return role in ACCOUNT_ROLES
    if actor.role == UserRole.ADMIN:
        return role == UserRole.COORDINATOR
    return False


def _check_password(password: str) -> None:
    if not is_valid_password(password):
        raise UserError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
        )


def _check_scope(
    db: Session,
    role: UserRole,
    lga_id: uuid.UUID | None,
    ward_id: uuid.UUID | None,
) -> None:
    if role != UserRole.COORDINATOR:
        if lga_id or ward_id:
            raise UserError("Only coordinators have an LGA or ward.")
        return
    if (lga_id is None) == (ward_id is None):
        raise UserError("A coordinator needs exactly one LGA or one ward.")
    if lga_id is not None and db.get(LGA, lga_id) is None:
        raise UserError("That LGA does not exist.")
    if ward_id is not None and db.get(Ward, ward_id) is None:
        raise UserError("That ward does not exist.")


def _check_exec_scope(
    db: Session,
    role: UserRole,
    election_id: uuid.UUID | None,
    level: str | None,
    area_id: uuid.UUID | None,
) -> None:
    """Executives: no scope (everything) or one election plus one area."""
    given = any(x is not None for x in (election_id, level, area_id))
    if role != UserRole.EXECUTIVE:
        if given:
            raise UserError("Only executives have an election and area.")
        return
    try:
        executive_service.check_scope(db, election_id, level, area_id)
    except executive_service.ExecutiveError as exc:
        raise UserError(exc.message) from None


def create_staff(
    db: Session,
    *,
    role: UserRole,
    full_name: str,
    email: str,
    password: str | None = None,
    phone: str | None = None,
    scope_lga_id: uuid.UUID | None = None,
    scope_ward_id: uuid.UUID | None = None,
    exec_election_id: uuid.UUID | None = None,
    exec_area_level: str | None = None,
    exec_area_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None,
    ip: str | None = None,
) -> CreatedStaff:
    """Create a staff account. Does not commit. Without ``password`` (the
    Staff screen) the system makes a temporary one, returned once, which must
    be replaced at the first sign-in. MFA is set up at first sign-in."""
    if role not in ACCOUNT_ROLES:
        raise UserError("Use the agents screen to add agents.")
    name = " ".join((full_name or "").split())
    if not name:
        raise UserError("Enter a name.")
    email = (email or "").strip().lower()
    if "@" not in email or len(email) > 254:
        raise UserError("Enter a valid email address.")
    temporary = None
    if password is None:
        password = temporary = generate_temporary_password()
    _check_password(password)
    normalized_phone = None
    if phone and phone.strip():
        normalized_phone = normalize_phone(phone)
        if normalized_phone is None:
            raise UserError(f"{phone!r} is not a valid Nigerian mobile number.")
        if db.scalar(select(User.id).where(User.phone == normalized_phone)):
            raise UserError(f"{normalized_phone} is already registered.", 409)
    if db.scalar(select(User.id).where(User.email == email)):
        raise UserError(f"{email} is already registered.", 409)
    _check_scope(db, role, scope_lga_id, scope_ward_id)
    _check_exec_scope(db, role, exec_election_id, exec_area_level, exec_area_id)

    user = User(
        role=role,
        full_name=name,
        email=email,
        phone=normalized_phone,
        password_hash=hash_secret(password),
        password_must_change=temporary is not None,
        scope_lga_id=scope_lga_id,
        scope_ward_id=scope_ward_id,
        exec_election_id=exec_election_id,
        exec_area_level=exec_area_level,
        exec_area_id=exec_area_id,
    )
    db.add(user)
    db.flush()
    audit.record(
        db,
        "user.create",
        actor_id=actor_id,
        entity_type="user",
        entity_id=user.id,
        details={
            "role": role.value,
            "email": email,
            "phone": normalized_phone,
            "scope_lga_id": str(scope_lga_id) if scope_lga_id else None,
            "scope_ward_id": str(scope_ward_id) if scope_ward_id else None,
            **({"exec_election_id": str(exec_election_id) if exec_election_id else None,
                "exec_area_level": exec_area_level,
                "exec_area_id": str(exec_area_id) if exec_area_id else None}
               if role == UserRole.EXECUTIVE else {}),
            "temporary_password": temporary is not None,
        },
        ip=ip,
    )
    return CreatedStaff(user, temporary)


def _not_self(user: User, actor: User, what: str) -> None:
    if user.id == actor.id:
        raise UserError(f"You cannot {what} your own account. Ask another super admin.")


def reset_password(db: Session, user: User, *, actor: User, ip: str | None = None) -> str:
    """A new temporary password (returned once), to be replaced at the next
    sign-in. Signs the person out everywhere. Does not commit."""
    _not_self(user, actor, "reset the password of")
    if not user.is_active:
        raise UserError("Reactivate the account first.", 409)
    temporary = generate_temporary_password()
    user.password_hash = hash_secret(temporary)
    user.password_must_change = True
    revoke_all_sessions(db, user.id)
    audit.record(
        db, "user.password_reset", actor_id=actor.id, entity_type="user",
        entity_id=user.id, ip=ip,
    )
    return temporary


def _keep_a_super_admin(db: Session, user: User) -> None:
    """Refuse to deactivate the last active super admin. The active super
    admins are locked (in id order) and read fresh, so two super admins
    deactivating each other at once cannot both succeed."""
    if user.role != UserRole.SUPER_ADMIN:
        return
    active = db.scalars(
        select(User.id)
        .where(User.role == UserRole.SUPER_ADMIN, User.is_active.is_(True))
        .order_by(User.id)
        .with_for_update()
    ).all()
    if not [uid for uid in active if uid != user.id]:
        raise UserError("This is the last active super admin. Add another super admin first.", 409)


def update_staff(
    db: Session,
    user: User,
    *,
    actor: User,
    full_name: str | None = None,
    is_active: bool | None = None,
    scope_lga_id: uuid.UUID | None = None,
    scope_ward_id: uuid.UUID | None = None,
    change_scope: bool = False,
    exec_election_id: uuid.UUID | None = None,
    exec_area_level: str | None = None,
    exec_area_id: uuid.UUID | None = None,
    change_exec_scope: bool = False,
    reset_mfa: bool = False,
    ip: str | None = None,
) -> None:
    """Does not commit. The role never changes here."""
    changes: dict[str, object] = {}
    if full_name is not None:
        name = " ".join(full_name.split())
        if not name:
            raise UserError("Enter a name.")
        user.full_name = changes["full_name"] = name
    if change_scope:
        _check_scope(db, user.role, scope_lga_id, scope_ward_id)
        user.scope_lga_id, user.scope_ward_id = scope_lga_id, scope_ward_id
        changes["scope_lga_id"] = str(scope_lga_id) if scope_lga_id else None
        changes["scope_ward_id"] = str(scope_ward_id) if scope_ward_id else None
        revoke_all_sessions(db, user.id)
    if change_exec_scope:
        if user.role != UserRole.EXECUTIVE:
            raise UserError("Only executives have an election and area.")
        _check_exec_scope(db, user.role, exec_election_id, exec_area_level, exec_area_id)
        user.exec_election_id, user.exec_area_level, user.exec_area_id = (
            exec_election_id, exec_area_level, exec_area_id)
        changes["exec_election_id"] = str(exec_election_id) if exec_election_id else None
        changes["exec_area_level"] = exec_area_level
        changes["exec_area_id"] = str(exec_area_id) if exec_area_id else None
        revoke_all_sessions(db, user.id)
    if reset_mfa:
        _not_self(user, actor, "reset the authenticator of")
        user.mfa_secret_encrypted = None
        user.mfa_enabled_at = None
        user.mfa_last_step = None
        changes["mfa"] = "reset"
        revoke_all_sessions(db, user.id)
    if is_active is not None and is_active != user.is_active:
        if user.id == actor.id and not is_active:
            raise UserError("You cannot deactivate your own account.")
        if not is_active:
            _keep_a_super_admin(db, user)
        user.is_active = changes["is_active"] = is_active
        if not is_active:
            revoke_all_sessions(db, user.id)
    if changes:
        audit.record(
            db,
            "user.update",
            actor_id=actor.id,
            entity_type="user",
            entity_id=user.id,
            details=changes,
            ip=ip,
        )
