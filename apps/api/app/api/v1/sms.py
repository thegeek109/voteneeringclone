"""SMS in the room: each PIN message's status, resend, the balance and the
pause switch. Admins follow and resend messages; only super admins see the
balance and resume sending. Nothing here shows a PIN or a full phone number."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_db, require_admin, require_super_admin
from app.api.v1.schemas import Page
from app.models.auth import User, UserRole
from app.models.sms import SmsMessage
from app.services import sms_messages

router = APIRouter(tags=["sms"])


class SmsMessageOut(BaseModel):
    id: uuid.UUID
    agent_id: uuid.UUID
    agent_name: str | None
    phone_last4: str | None
    batch_id: uuid.UUID | None
    # queued | sent | delivered | failed | cancelled
    status: str
    reason: str | None
    provider_status: str | None
    units: Decimal | None
    attempts: int
    # Failed for a reason the system never retries (a person may resend).
    permanent: bool
    test_allowlisted: bool
    created_at: datetime
    sent_at: datetime | None
    finished_at: datetime | None
    dlr_status: str | None
    dlr_at: datetime | None
    pin_applied: bool
    can_resend: bool


def sms_message_out(db: Session, m: SmsMessage, name: str | None = None) -> SmsMessageOut:
    if name is None:
        agent = db.get(User, m.agent_id)
        name = agent.full_name if agent else None
    return SmsMessageOut(
        id=m.id, agent_id=m.agent_id, agent_name=name, phone_last4=m.phone_last4, batch_id=m.batch_id,
        status=m.status, reason=m.reason, provider_status=m.provider_status, units=m.units,
        attempts=m.attempts, permanent=m.permanent, test_allowlisted=m.test_allowlisted,
        created_at=m.created_at, sent_at=m.sent_at, finished_at=m.finished_at, dlr_status=m.dlr_status,
        dlr_at=m.dlr_at, pin_applied=m.pin_applied_at is not None,
        can_resend=m.status in ("failed", "cancelled"),
    )


class SmsStatusOut(BaseModel):
    provider: str
    # A real provider is set up: "Send by SMS" can be offered.
    ready: bool
    paused: bool
    paused_at: datetime | None
    paused_reason: str | None
    paused_message: str | None
    # Super admins only (null for admins).
    balance: Decimal | None
    balance_at: datetime | None
    balance_error: str | None
    low_balance: bool
    low_balance_below: float | None
    counts: dict[str, int]


@router.get("/sms/status", response_model=SmsStatusOut)
def sms_status(
    refresh: bool = Query(False, description="Read the balance from eBulkSMS now (super admins)."),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Whether SMS can be sent, whether sending is paused (and why) and how
    many messages are in each state. Super admins also get the balance
    (read from eBulkSMS at most once a minute unless ``refresh``)."""
    is_super = user.role == UserRole.SUPER_ADMIN
    if is_super:
        sms_messages.refresh_balance(db, force=refresh)
        db.commit()
    s = sms_messages.state(db)
    return SmsStatusOut(
        provider=s.provider, ready=s.ready, paused=s.paused, paused_at=s.paused_at,
        paused_reason=s.paused_reason, paused_message=s.paused_message,
        balance=s.balance if is_super else None, balance_at=s.balance_at if is_super else None,
        balance_error=s.balance_error if is_super else None, low_balance=s.low_balance if is_super else False,
        low_balance_below=s.low_balance_below if is_super else None, counts=s.counts,
    )


class ResumeOut(BaseModel):
    queued_again: int


@router.post("/sms/resume", response_model=ResumeOut)
def sms_resume(request: Request, user: User = Depends(require_super_admin), db: Session = Depends(get_db)):
    """Resume sending after a pause (top up the credit, or fix the account,
    first). Every message waiting is queued again. Audited."""
    n = sms_messages.resume(db, actor_id=user.id, ip=client_ip(request))
    db.commit()
    return ResumeOut(queued_again=n)


@router.get("/sms/messages", response_model=Page[SmsMessageOut])
def list_sms_messages(
    batch_id: uuid.UUID | None = None,
    agent_id: uuid.UUID | None = None,
    status: Literal["queued", "sent", "delivered", "failed", "cancelled"] | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=1000),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """PIN messages, newest first: one batch (bulk slips), one agent, or all."""
    where = []
    if batch_id is not None:
        where.append(SmsMessage.batch_id == batch_id)
    if agent_id is not None:
        where.append(SmsMessage.agent_id == agent_id)
    if status is not None:
        where.append(SmsMessage.status == status)
    total = db.scalar(select(func.count()).select_from(SmsMessage).where(*where))
    rows = db.execute(
        select(SmsMessage, User.full_name).join(User, User.id == SmsMessage.agent_id).where(*where)
        .order_by(SmsMessage.created_at.desc(), SmsMessage.id)
        .offset((page - 1) * page_size).limit(page_size)
    ).all()
    return Page[SmsMessageOut](total=total or 0, items=[sms_message_out(db, m, name) for m, name in rows])


@router.get("/sms/messages/{message_id}", response_model=SmsMessageOut)
def get_sms_message(message_id: uuid.UUID, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    m = db.get(SmsMessage, message_id)
    if m is None:
        raise HTTPException(404, "Message not found.")
    return sms_message_out(db, m)


@router.post("/sms/messages/{message_id}/resend", response_model=SmsMessageOut)
def resend_sms_message(
    message_id: uuid.UUID, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    """Send a failed (or cancelled) PIN message again, by a person: a new PIN
    (old PINs are never kept). Audited."""
    try:
        m = sms_messages.resend(db, message_id, actor_id=user.id, ip=client_ip(request))
    except sms_messages.ResendError as exc:
        raise HTTPException(exc.status_code, exc.message)
    db.commit()
    return sms_message_out(db, m)
