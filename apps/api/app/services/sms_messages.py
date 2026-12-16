"""Agent PINs by SMS: the queue, the sender job, delivery reports, pause.

How a PIN goes by SMS:
  1. ``queue_pin`` (in the request that issues the PIN): the agent passes
     the test-agent guard, a row in ``sms_messages`` holds our msgid, the
     encrypted text and the new PIN's hash, and an ``sms.send`` job is
     queued. Any earlier message for the agent still waiting is cancelled
     (only the newest PIN may go). Nothing about the agent's PIN changes yet.
  2. ``send_message`` (worker): one message at a time across all workers, at
     most one per ``SMS_MIN_INTERVAL_MS``. eBulkSMS's answer decides:
       SUCCESS                       sent; the PIN takes effect now (the agent
                                     is signed out, as with every new PIN);
                                     units charged saved
       INVALID_RECIPIENT, MISSING_RECIPIENT
                                     failed, never sent again by the system
       INSUFFICIENT_CREDIT           all sending paused, super admins alerted;
                                     the message waits for Resume
       AUTH_FAILURE, INVALID_SENDER, INVALID_MESSAGE (and other set-up errors)
                                     all sending stopped, super admins alerted;
                                     the message waits for Resume
       no answer, a 5xx, UNKNOWN_ERROR
                                     sent again later with the same msgid (10 s
                                     doubling to 10 min), failed after
                                     ``MAX_ATTEMPTS``
     The text and PIN hash are wiped once the message is sent or given up.
  3. ``fetch_reports`` (worker, every 2 minutes while a message sent in the
     last 24 hours has no final report): eBulkSMS gives each report once, so
     each batch is saved (committed) as soon as it arrives.

A person may resend a failed message (``resend``): that issues a new PIN (old
PINs are never kept). Audit rows never hold a PIN or a full phone number.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import decrypt_text, encrypt_text
from app.models.auth import User, UserRole
from app.models.sms import SmsControl, SmsMessage, SmsStatus
from app.services import audit, jobs
from app.services import sms as sms_service
from app.services.sms import SmsRefused

log = logging.getLogger("app.sms")

SEND = "sms.send"
REPORTS = "sms.dlr"
MAX_ATTEMPTS = 8
REPORTS_EVERY = timedelta(minutes=2)
REPORTS_FOR = timedelta(hours=24)
BALANCE_FRESH = timedelta(seconds=60)
REPORT_PAGE = 1000

NO_PHONE = "This agent has no phone number."
NOT_SENT_YET = "Waiting to be sent."
PAUSED_WAIT = "Waiting: sending is paused."
NEWER_PIN = "A newer PIN was issued before this one was sent."
NO_REPORT = "No delivery report within 24 hours."


def _now() -> datetime:
    return datetime.now(timezone.utc)


def new_msgid() -> str:
    """Ours, unique, 30 characters (letters and digits), sent as eBulkSMS's msgid."""
    return "bi" + uuid.uuid4().hex[:28]


def control(db: Session, *, lock: bool = False, skip_locked: bool = False) -> SmsControl | None:
    stmt = select(SmsControl).where(SmsControl.id == 1)
    if lock:
        stmt = stmt.with_for_update(skip_locked=skip_locked)
    row = db.scalar(stmt)
    if row is None and not skip_locked:
        db.add(SmsControl(id=1))
        db.flush()
        row = db.scalar(stmt)
    return row


# --- Who may be texted ----------------------------------------------------------------------


def may_text(db: Session, agent: User) -> bool:
    """Raises SmsRefused if this agent must not get an SMS. Returns True when
    they may only because their number is on SMS_TEST_ALLOWLIST (a staff
    phone on a TEST day's list: audited by the caller)."""
    from app.services.test_elections import NO_SMS_FOR_TEST_AGENTS, SYNTHETIC_PHONE_PREFIX, is_test_agent

    if not agent.phone:
        raise SmsRefused(NO_PHONE)
    if agent.phone.startswith(SYNTHETIC_PHONE_PREFIX):
        raise SmsRefused(NO_SMS_FOR_TEST_AGENTS)
    if not is_test_agent(db, agent):
        return False
    if agent.phone in sms_service.allowlisted_numbers():
        return True
    raise SmsRefused(NO_SMS_FOR_TEST_AGENTS)


def provider_ready() -> bool:
    try:
        return bool(getattr(sms_service.get_sms_sender(), "can_deliver", False))
    except Exception:  # noqa: BLE001 - not configured
        return False


# --- Queuing ----------------------------------------------------------------------------------


def cancel_waiting(db: Session, agent_id: uuid.UUID | list[uuid.UUID], reason: str = NEWER_PIN) -> int:
    """Cancel the agents' messages not yet sent (a newer PIN replaces them).
    Call it before locking the agents' rows (the sender locks the message,
    then the agent)."""
    ids = agent_id if isinstance(agent_id, list) else [agent_id]
    if not ids:
        return 0
    return db.execute(
        update(SmsMessage)
        .where(SmsMessage.agent_id.in_(ids), SmsMessage.status == SmsStatus.QUEUED.value)
        .values(status=SmsStatus.CANCELLED.value, reason=reason, body_ciphertext=None, pin_hash=None,
                finished_at=_now())
    ).rowcount


def _send_key(message_id: uuid.UUID, attempt: int, resume: str = "") -> str:
    return f"{SEND}:{message_id}:{attempt}{resume}"


def queue_pin(
    db: Session, agent: User, pin: str, pin_hash: str, *, actor_id: uuid.UUID | None,
    ip: str | None, batch_id: uuid.UUID | None = None, run_after: datetime | None = None,
    allowlisted: bool | None = None,
) -> SmsMessage:
    """Queue the agent's new PIN by SMS (the caller checked ``may_text`` or
    passes its answer, and commits). Audits the use of the allowlist."""
    if allowlisted is None:
        allowlisted = may_text(db, agent)
    cancel_waiting(db, agent.id)
    message = SmsMessage(
        id=uuid.uuid4(), msgid=new_msgid(), agent_id=agent.id, purpose="agent_pin",
        phone_last4=sms_service.last4(agent.phone), status=SmsStatus.QUEUED.value, reason=NOT_SENT_YET,
        attempts=0, permanent=False, batch_id=batch_id, created_by_id=actor_id,
        test_allowlisted=allowlisted,
        body_ciphertext=encrypt_text(sms_service.pin_message(pin)), pin_hash=pin_hash,
    )
    db.add(message)
    db.flush()
    if allowlisted:
        audit.record(db, "sms.test_allowlist_used", actor_id=actor_id, entity_type="sms_message",
                     entity_id=message.id, details={"agent_id": str(agent.id),
                                                    "phone_last4": message.phone_last4}, ip=ip)
    jobs.enqueue(db, SEND, {"message_id": str(message.id)}, dedupe_key=_send_key(message.id, 0),
                 run_after=run_after)
    return message


def spread(index: int) -> datetime:
    """When the index-th message of a batch may go: spaced by the rate limit,
    so a batch does not hold up the worker's other jobs."""
    return _now() + timedelta(milliseconds=settings.sms_min_interval_ms * index)


# --- Sending (worker) ---------------------------------------------------------------------------


def _alert(db: Session, ctl: SmsControl, status: str, message: SmsMessage) -> None:
    """Pause all sending and tell the super admins (the room shows them a
    banner; the log line is for the platform's alerts)."""
    now = _now()
    first = ctl.paused_at is None
    ctl.paused_at = ctl.paused_at or now
    ctl.paused_reason = status
    ctl.paused_message = sms_service.provider_reason(status)[:300]
    if first:
        audit.record(db, "sms.paused", actor_id=None, entity_type="sms_control", entity_id=None,
                     details={"provider_status": status, "message_id": str(message.id)})
    log.error("SMS sending paused: eBulkSMS answered %s. A super admin must resume it.", status)


def _wipe(message: SmsMessage) -> None:
    message.body_ciphertext = None
    message.pin_hash = None


def _fail(message: SmsMessage, reason: str, *, permanent: bool, provider_status: str | None = None) -> None:
    message.status = SmsStatus.FAILED.value
    message.reason = reason[:300]
    message.permanent = permanent
    message.provider_status = provider_status or message.provider_status
    message.finished_at = _now()
    _wipe(message)


def _apply_pin(db: Session, message: SmsMessage, now: datetime) -> bool:
    """The PIN in a sent message takes effect, unless a newer PIN was issued
    meanwhile. Signs the agent out everywhere and lifts every lock."""
    from app.services.auth import clear_all_failures, revoke_all_sessions

    agent = db.scalar(select(User).where(User.id == message.agent_id).with_for_update()
                      .execution_options(populate_existing=True))
    if agent is None or not agent.is_active or not message.pin_hash:
        return False
    if agent.pin_set_at is not None and agent.pin_set_at > message.created_at:
        return False
    agent.pin_hash = message.pin_hash
    agent.pin_set_at = now
    clear_all_failures(agent)
    revoke_all_sessions(db, agent.id)
    message.pin_applied_at = now
    return True


def _wait_turn(ctl: SmsControl) -> None:
    """At most one message per SMS_MIN_INTERVAL_MS (the control row is locked)."""
    gap = timedelta(milliseconds=settings.sms_min_interval_ms)
    if ctl.last_send_at is not None:
        wait = (ctl.last_send_at + gap - _now()).total_seconds()
        if wait > 0:
            time.sleep(min(wait, gap.total_seconds()))


def send_message(db: Session, payload: dict[str, Any], ctx: Any = None) -> None:
    """Job ``sms.send``: send one queued message. Never raises for an answer
    from eBulkSMS: what happened is saved with the job."""
    # Lock order everywhere: sms_control, then the message, then the agent.
    # One message at a time across all workers; paused means wait for Resume.
    ctl = control(db, lock=True)
    message = db.scalar(select(SmsMessage).where(SmsMessage.id == uuid.UUID(payload["message_id"]))
                        .with_for_update())
    if message is None or message.status != SmsStatus.QUEUED.value:
        return  # sent, failed or cancelled meanwhile
    if ctl.paused_at is not None:
        message.reason = PAUSED_WAIT
        return
    agent = db.get(User, message.agent_id)
    if agent is None or agent.role != UserRole.AGENT or not agent.is_active:
        _fail(message, "The agent is deactivated.", permanent=True)
        return
    try:
        allowlisted = may_text(db, agent)
    except SmsRefused as exc:
        _fail(message, str(exc), permanent=True)
        return
    if allowlisted and not message.test_allowlisted:
        # Became a test agent after it was queued: allowed only by the allowlist, so audited.
        message.test_allowlisted = True
        audit.record(db, "sms.test_allowlist_used", actor_id=None, entity_type="sms_message",
                     entity_id=message.id, details={"agent_id": str(agent.id),
                                                    "phone_last4": sms_service.last4(agent.phone)})
    text = decrypt_text(message.body_ciphertext) if message.body_ciphertext else None
    if text is None:
        _fail(message, "The message could not be read (the server key changed). Resend it.", permanent=False)
        return
    sender = sms_service.get_sms_sender()
    if not getattr(sender, "can_deliver", False):
        message.reason = "Waiting: no SMS provider is set up."
        return
    _wait_turn(ctl)
    now = _now()
    ctl.last_send_at = now
    message.attempts += 1
    message.phone_last4 = sms_service.last4(agent.phone)
    try:
        result = sender.send(agent.phone, text, message.msgid)
    except (sms_service.SmsTransientError, sms_service.SmsProviderError) as exc:
        _retry_later(db, message, str(exc))
        return
    except Exception as exc:  # noqa: BLE001 - never let a provider bug lose the message
        _retry_later(db, message, f"Sending failed ({type(exc).__name__}).")
        return
    status = result.status
    message.provider_status = status[:40]
    if status == sms_service.SUCCESS:
        message.status = SmsStatus.SENT.value
        message.units = result.units
        message.sent_at = now
        applied = _apply_pin(db, message, now)
        message.reason = None if applied else NEWER_PIN
        _wipe(message)
        audit.record(db, "sms.sent", actor_id=None, entity_type="sms_message", entity_id=message.id,
                     details={"agent_id": str(message.agent_id), "phone_last4": message.phone_last4,
                              "units": str(result.units) if result.units is not None else None,
                              "pin_applied": applied})
    elif status in sms_service.PERMANENT:
        _fail(message, sms_service.provider_reason(status), permanent=True, provider_status=status)
        audit.record(db, "sms.failed", actor_id=None, entity_type="sms_message", entity_id=message.id,
                     details={"agent_id": str(message.agent_id), "provider_status": status})
    elif status in sms_service.PAUSE or status in sms_service.STOP:
        # Not this message's fault: it waits, unsent, for Resume.
        message.reason = sms_service.provider_reason(status)
        _alert(db, ctl, status, message)
    else:
        _retry_later(db, message, sms_service.provider_reason(status))


def _retry_later(db: Session, message: SmsMessage, reason: str) -> None:
    if message.attempts >= MAX_ATTEMPTS:
        _fail(message, f"Not sent after {message.attempts} tries: {reason}", permanent=False)
        audit.record(db, "sms.failed", actor_id=None, entity_type="sms_message", entity_id=message.id,
                     details={"agent_id": str(message.agent_id), "attempts": message.attempts})
        return
    message.reason = f"Trying again: {reason}"[:300]
    jobs.enqueue(db, SEND, {"message_id": str(message.id)},
                 dedupe_key=_send_key(message.id, message.attempts),
                 run_after=_now() + jobs.backoff(message.attempts))


# --- Delivery reports (worker) --------------------------------------------------------------------


def reports_key(now: datetime) -> str:
    bucket = int(now.timestamp() // REPORTS_EVERY.total_seconds())
    return f"{REPORTS}:{bucket}"


def schedule_reports(db: Session, now: datetime | None = None) -> bool:
    """Queue a delivery-report fetch if a message sent in the last 24 hours
    has no final report (once per 2 minutes, however many workers ask)."""
    now = now or _now()
    waiting = db.scalar(select(func.count()).select_from(SmsMessage).where(
        SmsMessage.status == SmsStatus.SENT.value, SmsMessage.sent_at > now - REPORTS_FOR))
    if not waiting:
        return False
    jobs.enqueue(db, REPORTS, {}, dedupe_key=reports_key(now), max_attempts=3)
    return True


def save_report(db: Session, report: sms_service.DeliveryReport, now: datetime) -> bool:
    if not report.msgid:
        return False
    message = db.scalar(select(SmsMessage).where(SmsMessage.msgid == report.msgid).with_for_update())
    if message is None:
        return False
    message.dlr_status = (report.status or "")[:60] or None
    message.dlr_at = now
    message.dlr_raw = report.raw
    outcome = sms_service.report_outcome(report.status)
    if outcome == "delivered" and message.status in (SmsStatus.SENT.value, SmsStatus.FAILED.value):
        message.status = SmsStatus.DELIVERED.value
        message.reason = None
        message.finished_at = now
    elif outcome == "failed" and message.status == SmsStatus.SENT.value:
        message.status = SmsStatus.FAILED.value
        message.reason = f"Not delivered: {report.status}"[:300]
        message.finished_at = now
    return True


def fetch_reports(db: Session, payload: dict[str, Any] | None = None, ctx: Any = None) -> None:
    """Job ``sms.dlr``: collect delivery reports. eBulkSMS gives each only
    once, so every batch is committed the moment it is read."""
    sender = sms_service.get_sms_sender()
    fetch = getattr(sender, "delivery_reports", None)
    if fetch is None:
        return
    for _ in range(10):
        reports = fetch()
        now = _now()
        matched = sum(save_report(db, r, now) for r in reports)
        db.commit()
        if len(reports) > matched:
            log.info("SMS delivery reports: %s not ours or not found", len(reports) - matched)
        if len(reports) < REPORT_PAGE:
            break
    now = _now()
    db.execute(
        update(SmsMessage)
        .where(SmsMessage.status == SmsStatus.SENT.value, SmsMessage.sent_at <= now - REPORTS_FOR,
               SmsMessage.dlr_status.is_(None))
        .values(dlr_status=NO_REPORT, reason=NO_REPORT)
    )


HANDLERS = {SEND: send_message, REPORTS: fetch_reports}


# --- For the room ---------------------------------------------------------------------------------


@dataclass
class SmsState:
    provider: str
    ready: bool
    paused: bool
    paused_at: datetime | None
    paused_reason: str | None
    paused_message: str | None
    balance: Decimal | None
    balance_at: datetime | None
    balance_error: str | None
    low_balance: bool
    low_balance_below: float
    counts: dict[str, int]


def refresh_balance(db: Session, *, force: bool = False) -> None:
    """Read the balance from eBulkSMS if the saved one is older than a
    minute (or ``force``). Skipped while a message is being sent."""
    sender = sms_service.get_sms_sender() if provider_ready() else None
    read = getattr(sender, "balance", None)
    if read is None:
        return
    control(db)  # make sure the row exists
    ctl = control(db, lock=True, skip_locked=True)
    if ctl is None:  # a message is being sent: keep the saved balance
        return
    if not force and ctl.balance_at is not None and _now() - ctl.balance_at < BALANCE_FRESH:
        return
    try:
        ctl.balance = read()
        ctl.balance_error = None
    except (sms_service.SmsTransientError, sms_service.SmsProviderError) as exc:
        ctl.balance_error = str(exc)[:200]
    ctl.balance_at = _now()


def state(db: Session) -> SmsState:
    ctl = control(db)
    counts = {s: 0 for s in (st.value for st in SmsStatus)}
    for status, n in db.execute(select(SmsMessage.status, func.count()).group_by(SmsMessage.status)):
        counts[status] = n
    low_below = settings.ebulksms_low_balance
    return SmsState(
        provider=settings.sms_provider, ready=provider_ready(), paused=ctl.paused_at is not None,
        paused_at=ctl.paused_at, paused_reason=ctl.paused_reason, paused_message=ctl.paused_message,
        balance=ctl.balance, balance_at=ctl.balance_at, balance_error=ctl.balance_error,
        low_balance=ctl.balance is not None and ctl.balance < Decimal(str(low_below)),
        low_balance_below=low_below, counts=counts,
    )


def resume(db: Session, *, actor_id: uuid.UUID, ip: str | None) -> int:
    """A super admin resumes sending: every waiting message is queued again.
    Returns how many. The caller commits."""
    ctl = control(db, lock=True)
    was = ctl.paused_reason
    ctl.paused_at = None
    ctl.paused_reason = None
    ctl.paused_message = None
    ctl.resumed_at = _now()
    ctl.resumed_by_id = actor_id
    tag = f":r{int(ctl.resumed_at.timestamp())}"
    waiting = db.scalars(select(SmsMessage).where(SmsMessage.status == SmsStatus.QUEUED.value)
                         .order_by(SmsMessage.created_at)).all()
    for i, message in enumerate(waiting):
        message.reason = NOT_SENT_YET
        jobs.enqueue(db, SEND, {"message_id": str(message.id)},
                     dedupe_key=_send_key(message.id, message.attempts, tag), run_after=spread(i))
    audit.record(db, "sms.resumed", actor_id=actor_id, entity_type="sms_control", entity_id=None,
                 details={"was": was, "queued_again": len(waiting)}, ip=ip)
    return len(waiting)


class ResendError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def resend(db: Session, message_id: uuid.UUID, *, actor_id: uuid.UUID, ip: str | None) -> SmsMessage:
    """A person sends a failed (or cancelled) PIN message again: a new PIN,
    since old PINs are never kept. The caller commits."""
    from app.core.security import generate_pin, hash_secret

    old = db.get(SmsMessage, message_id)
    if old is None:
        raise ResendError(404, "Message not found.")
    if old.status not in (SmsStatus.FAILED.value, SmsStatus.CANCELLED.value):
        raise ResendError(409, "Only a failed or cancelled message can be sent again.")
    if not provider_ready():
        raise ResendError(409, "SMS sending is not set up yet. Show the PIN and share it yourself.")
    agent = db.get(User, old.agent_id)
    if agent is None or agent.role != UserRole.AGENT or not agent.is_active:
        raise ResendError(409, "This agent is deactivated. Reactivate them first.")
    try:
        allowlisted = may_text(db, agent)
    except SmsRefused as exc:
        raise ResendError(409, str(exc)) from exc
    pin = generate_pin()
    message = queue_pin(db, agent, pin, hash_secret(pin), actor_id=actor_id, ip=ip, batch_id=old.batch_id,
                        allowlisted=allowlisted)
    audit.record(db, "sms.resent", actor_id=actor_id, entity_type="sms_message", entity_id=message.id,
                 details={"agent_id": str(agent.id), "previous_message_id": str(old.id)}, ip=ip)
    return message
