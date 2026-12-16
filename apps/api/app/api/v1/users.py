import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_db, not_found, require_admin, utcnow
from app.models.auth import ACCOUNT_ROLES, User, UserRole
from app.models.geography import LGA, Ward
from app.services import auth as auth_service
from app.services import executive as executive_service
from app.services import users as user_service

router = APIRouter(prefix="/users", tags=["Staff accounts"])


class StaffOut(BaseModel):
    id: uuid.UUID
    role: str
    full_name: str
    email: str | None
    phone: str | None
    is_active: bool
    mfa_enabled: bool
    # Still on a temporary password (new account or a reset).
    password_must_change: bool
    # Locked out after wrong attempts (owner's device or strangers').
    locked: bool
    scope_lga_id: uuid.UUID | None
    scope_ward_id: uuid.UUID | None
    # Coordinators: "Jos North LGA" or "Gangare ward, Jos North".
    # Executives: "All elections and areas" or "<election> · <area>".
    area: str | None
    exec_election_id: uuid.UUID | None = None
    exec_area_level: str | None = None
    exec_area_id: uuid.UUID | None = None
    last_login_at: datetime | None
    # Whether the signed-in admin may change this account, and whether it is
    # their own (the screen hides what the API would refuse).
    can_manage: bool
    is_self: bool


class StaffCreatedOut(StaffOut):
    # Shown once; never stored or logged in plain text.
    temporary_password: str


class TemporaryPasswordOut(BaseModel):
    temporary_password: str


class StaffCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: UserRole
    full_name: str
    email: str
    phone: str | None = None
    scope_lga_id: uuid.UUID | None = None
    scope_ward_id: uuid.UUID | None = None
    # Executives: all three (one election plus one area: state, lga or
    # ward) or none (every election and area).
    exec_election_id: uuid.UUID | None = None
    exec_area_level: Literal["state", "senatorial_district", "federal_constituency", "state_constituency", "lga", "ward"] | None = None
    exec_area_id: uuid.UUID | None = None


class StaffUpdateIn(BaseModel):
    # No role and no password here: roles never change, and a new password
    # comes only from POST /users/{id}/reset-password.
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = None
    is_active: bool | None = None
    reset_mfa: bool = False
    # Send both (one of them null) to change a coordinator's area.
    scope_lga_id: uuid.UUID | None = None
    scope_ward_id: uuid.UUID | None = None
    # Send all three (all null: everything) to change an executive's scope.
    exec_election_id: uuid.UUID | None = None
    exec_area_level: Literal["state", "senatorial_district", "federal_constituency", "state_constituency", "lga", "ward"] | None = None
    exec_area_id: uuid.UUID | None = None


def _fail(exc: user_service.UserError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


def _areas(db: Session, users: list[User]) -> dict[uuid.UUID, str]:
    lga_ids = {u.scope_lga_id for u in users if u.scope_lga_id}
    ward_ids = {u.scope_ward_id for u in users if u.scope_ward_id}
    lgas = {lga.id: lga for lga in db.scalars(select(LGA).where(LGA.id.in_(lga_ids)))} if lga_ids else {}
    wards = {w.id: w for w in db.scalars(select(Ward).where(Ward.id.in_(ward_ids)))} if ward_ids else {}
    out: dict[uuid.UUID, str] = {}
    for u in users:
        if u.role == UserRole.EXECUTIVE:
            out[u.id] = executive_service.scope_label(db, u)
        elif u.scope_ward_id in wards:
            w = wards[u.scope_ward_id]
            out[u.id] = f"{w.name} ward, {w.lga.name}"
        elif u.scope_lga_id in lgas:
            out[u.id] = f"{lgas[u.scope_lga_id].name} LGA"
    return out


def _out(u: User, viewer: User, area: str | None) -> dict:
    now = utcnow()
    locked = any(t is not None and t > now for t in (u.locked_until, u.stranger_locked_until))
    return dict(
        id=u.id,
        role=u.role.value,
        full_name=u.full_name,
        email=u.email,
        phone=u.phone,
        is_active=u.is_active,
        mfa_enabled=u.mfa_enabled_at is not None,
        password_must_change=u.password_must_change,
        locked=locked,
        scope_lga_id=u.scope_lga_id,
        scope_ward_id=u.scope_ward_id,
        area=area,
        exec_election_id=u.exec_election_id,
        exec_area_level=u.exec_area_level,
        exec_area_id=u.exec_area_id,
        last_login_at=u.last_login_at,
        can_manage=user_service.can_manage(viewer, u.role),
        is_self=u.id == viewer.id,
    )


def _one(db: Session, u: User, viewer: User) -> StaffOut:
    return StaffOut(**_out(u, viewer, _areas(db, [u]).get(u.id)))


def _target(db: Session, user_id: uuid.UUID, actor: User) -> User:
    target = db.get(User, user_id)
    if target is None or target.role not in ACCOUNT_ROLES:
        raise not_found("Account not found.")
    if not user_service.can_manage(actor, target.role):
        raise HTTPException(403, "You cannot change this account.")
    return target


@router.get("", response_model=list[StaffOut])
def list_staff(
    user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    rows = list(db.scalars(
        select(User)
        .where(User.role.in_(ACCOUNT_ROLES))
        .order_by(User.role, User.full_name)
    ))
    areas = _areas(db, rows)
    return [StaffOut(**_out(u, user, areas.get(u.id))) for u in rows]


@router.post("", response_model=StaffCreatedOut, status_code=status.HTTP_201_CREATED)
def create_staff(
    body: StaffCreateIn,
    request: Request,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """The system makes a temporary password, returned here once. The
    person sets their own at the first sign-in, then their authenticator."""
    if not user_service.can_manage(user, body.role):
        raise HTTPException(403, "You cannot create this kind of account.")
    try:
        created = user_service.create_staff(
            db,
            role=body.role,
            full_name=body.full_name,
            email=body.email,
            phone=body.phone,
            scope_lga_id=body.scope_lga_id,
            scope_ward_id=body.scope_ward_id,
            exec_election_id=body.exec_election_id,
            exec_area_level=body.exec_area_level,
            exec_area_id=body.exec_area_id,
            actor_id=user.id,
            ip=client_ip(request),
        )
        db.commit()
    except user_service.UserError as exc:
        db.rollback()
        raise _fail(exc)
    assert created.temporary_password is not None
    return StaffCreatedOut(
        **_one(db, created.user, user).model_dump(),
        temporary_password=created.temporary_password,
    )


@router.post("/{user_id}/reset-password", response_model=TemporaryPasswordOut)
def reset_staff_password(
    user_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """A new temporary password, returned once. The old one stops working
    and the person is signed out everywhere (audited)."""
    target = _target(db, user_id, user)
    try:
        temporary = user_service.reset_password(db, target, actor=user, ip=client_ip(request))
        db.commit()
    except user_service.UserError as exc:
        db.rollback()
        raise _fail(exc)
    return TemporaryPasswordOut(temporary_password=temporary)


@router.post("/{user_id}/unlock", status_code=status.HTTP_204_NO_CONTENT)
def unlock_staff(
    user_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Lift every sign-in lock on a staff account (audited). Same rule as
    other changes: admins for coordinators, super admins for every role."""
    target = _target(db, user_id, user)
    auth_service.unlock(db, target, actor_id=user.id, ip=client_ip(request))
    db.commit()


@router.patch("/{user_id}", response_model=StaffOut)
def update_staff(
    user_id: uuid.UUID,
    body: StaffUpdateIn,
    request: Request,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    target = _target(db, user_id, user)
    fields = body.model_fields_set
    try:
        user_service.update_staff(
            db,
            target,
            actor=user,
            full_name=body.full_name,
            is_active=body.is_active,
            reset_mfa=body.reset_mfa,
            change_scope="scope_lga_id" in fields or "scope_ward_id" in fields,
            scope_lga_id=body.scope_lga_id,
            scope_ward_id=body.scope_ward_id,
            change_exec_scope=bool(fields & {"exec_election_id", "exec_area_level", "exec_area_id"}),
            exec_election_id=body.exec_election_id,
            exec_area_level=body.exec_area_level,
            exec_area_id=body.exec_area_id,
            ip=client_ip(request),
        )
        db.commit()
    except user_service.UserError as exc:
        db.rollback()
        raise _fail(exc)
    return _one(db, target, user)
