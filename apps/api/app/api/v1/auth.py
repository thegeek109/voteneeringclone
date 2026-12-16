import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import (
    load_session,
    client_ip,
    current_user,
    get_db,
    pending_mfa_session,
    utcnow,
)
from app.core.config import settings
from app.models.auth import AuthSession, User, UserRole
from app.models.geography import LGA, Ward
from app.services import audit
from app.services import executive as executive_service
from app.services import auth as auth_service

router = APIRouter(prefix="/auth", tags=["Sign-in"])


class AgentLoginIn(BaseModel):
    phone: str
    pin: str


class StaffLoginIn(BaseModel):
    email: str
    password: str


class MfaCodeIn(BaseModel):
    code: str


class ScopeOut(BaseModel):
    level: Literal["lga", "ward"]
    id: uuid.UUID
    name: str
    lga_name: str


class MeOut(BaseModel):
    id: uuid.UUID
    role: str
    full_name: str
    phone: str | None
    email: str | None
    pin_set: bool
    scope: ScopeOut | None
    # The client this deployment serves (CLIENT_NAME), for the header after
    # sign-in. Only signed-in users get it.
    client_name: str | None
    client_party: str | None
    # Agents: polling_unit, ward or lga (which home screen the phone shows).
    agent_type: str = "polling_unit"
    # Executives: what they see ("All elections and areas" or
    # "<election> · <area>").
    exec_scope: str | None = None


class StaffLoginOut(BaseModel):
    mfa_enrolled: bool
    # A temporary password (new account or reset): set your own first
    # (POST /auth/staff/password), then the authenticator step.
    password_change_required: bool


class NewPasswordIn(BaseModel):
    new_password: str


class MfaSetupOut(BaseModel):
    secret: str
    otpauth_uri: str


def _set_cookie(response: Response, new: auth_service.NewSession) -> None:
    response.set_cookie(
        settings.session_cookie_name,
        new.token,
        max_age=new.max_age_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    if new.device_token:
        # Marks this browser as one that signed in to the account, so its
        # wrong attempts are counted apart from strangers' (services/auth.py).
        response.set_cookie(
            settings.device_cookie_name,
            new.device_token,
            max_age=settings.device_cookie_days * 86400,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="lax",
            path="/",
        )


def _device(request: Request) -> str | None:
    return request.cookies.get(settings.device_cookie_name)


def _fail(exc: auth_service.AuthError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


def me_out(db: Session, user: User) -> MeOut:
    scope = None
    if user.scope_ward_id is not None:
        ward = db.get(Ward, user.scope_ward_id)
        if ward is not None:
            scope = ScopeOut(
                level="ward", id=ward.id, name=ward.name,
                lga_name=ward.lga.name,
            )
    elif user.scope_lga_id is not None:
        lga = db.get(LGA, user.scope_lga_id)
        if lga is not None:
            scope = ScopeOut(level="lga", id=lga.id, name=lga.name, lga_name=lga.name)
    return MeOut(
        id=user.id,
        role=user.role.value,
        full_name=user.full_name,
        phone=user.phone,
        email=user.email,
        pin_set=user.pin_hash is not None,
        scope=scope,
        client_name=settings.client_name,
        client_party=settings.client_party,
        agent_type=user.agent_type or "polling_unit",
        exec_scope=executive_service.scope_label(db, user) if user.role == UserRole.EXECUTIVE else None,
    )


@router.post("/agent/login", response_model=MeOut)
def agent_login(
    body: AgentLoginIn, request: Request, response: Response,
    db: Session = Depends(get_db),
):
    try:
        user, new = auth_service.agent_login(
            db, body.phone, body.pin, ip=client_ip(request),
            user_agent=request.headers.get("user-agent"), device_token=_device(request),
        )
    except auth_service.AuthError as exc:
        raise _fail(exc)
    _set_cookie(response, new)
    return me_out(db, user)


@router.post("/staff/login", response_model=StaffLoginOut)
def staff_login(
    body: StaffLoginIn, request: Request, response: Response,
    db: Session = Depends(get_db),
):
    try:
        user, new = auth_service.staff_password_login(
            db, body.email, body.password, ip=client_ip(request),
            user_agent=request.headers.get("user-agent"), device_token=_device(request),
        )
    except auth_service.AuthError as exc:
        raise _fail(exc)
    _set_cookie(response, new)
    return StaffLoginOut(
        mfa_enrolled=user.mfa_enabled_at is not None,
        password_change_required=user.password_must_change,
    )


@router.post("/staff/password", status_code=status.HTTP_204_NO_CONTENT)
def staff_set_password(
    body: NewPasswordIn,
    request: Request,
    pending: AuthSession = Depends(pending_mfa_session),
    db: Session = Depends(get_db),
):
    """Replace a temporary password during sign-in (after it was accepted,
    before the authenticator step)."""
    try:
        auth_service.staff_set_password(db, pending, body.new_password, ip=client_ip(request))
    except auth_service.AuthError as exc:
        raise _fail(exc)


@router.post("/staff/mfa/setup", response_model=MfaSetupOut)
def staff_mfa_setup(
    request: Request,
    pending: AuthSession = Depends(pending_mfa_session),
    db: Session = Depends(get_db),
):
    try:
        secret, uri = auth_service.staff_mfa_setup(db, pending.user, ip=client_ip(request))
    except auth_service.AuthError as exc:
        raise _fail(exc)
    return MfaSetupOut(secret=secret, otpauth_uri=uri)


@router.post("/staff/mfa", response_model=MeOut)
def staff_mfa(
    body: MfaCodeIn, request: Request, response: Response,
    pending: AuthSession = Depends(pending_mfa_session),
    db: Session = Depends(get_db),
):
    try:
        user, new = auth_service.staff_mfa_verify(
            db, pending, body.code, ip=client_ip(request),
            user_agent=request.headers.get("user-agent"), device_token=_device(request),
        )
    except auth_service.AuthError as exc:
        raise _fail(exc)
    _set_cookie(response, new)
    return me_out(db, user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, db: Session = Depends(get_db)):
    auth = load_session(request, db)
    if auth is not None:
        auth.revoked_at = utcnow()
        audit.record(
            db, "auth.logout", actor_id=auth.user_id, entity_type="user",
            entity_id=auth.user_id, ip=client_ip(request),
        )
        db.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(settings.session_cookie_name, path="/")
    return response


@router.get("/me", response_model=MeOut)
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return me_out(db, user)
