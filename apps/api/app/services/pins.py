"""Agent PINs: the system makes them, admins issue them.

- Every PIN is random (the OS's secure generator) and never weak
  (``generate_pin``). Nobody types one.
- A PIN is shown once, when it is issued, and stored only as a hash. Nobody
  can look up an existing PIN; a lost PIN means issuing a new one.
- Issuing a PIN signs the agent out everywhere and lifts every sign-in lock.
- The audit log records who issued PINs to whom, never a PIN.
- "sms" delivery queues the PIN for the worker to text
  (``app.services.sms_messages``); refused until a real provider is
  configured (``SmsSender.can_deliver``) and for test agents. The new PIN
  takes effect only when eBulkSMS accepts the message, so a message that
  never goes changes nothing. "show" cancels any PIN message still waiting.

Only admins and super admins issue PINs (the routes check the role).
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import and_, case, select, update
from sqlalchemy.orm import Session

from app.core.security import generate_pin, hash_secret
from app.models.agents import AgentAssignment
from app.models.auth import AuthSession, User, UserRole
from app.models.collation import CoalitionAssignment
from app.models.geography import LGA, PollingUnit, Ward
from app.services import audit
from app.services.auth import clear_all_failures, revoke_all_sessions
from app.models.sms import SmsMessage
from app.services import sms_messages
from app.services.sms import SmsRefused, pin_message  # noqa: F401 - pin_message: the one SMS text

# Hashing is deliberately slow (~70 ms a PIN), so one call is capped.
BULK_LIMIT = 1000

SMS_NOT_READY = "SMS sending is not set up yet. Show the PIN and share it yourself."


class PinError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _set_pin(user: User, pin_hash: str, now: datetime) -> None:
    user.pin_hash = pin_hash
    user.pin_set_at = now
    clear_all_failures(user)


@dataclass(frozen=True)
class Issued:
    """"show": the PIN. "sms": the queued message (the PIN is never returned)."""

    pin: str | None
    message: SmsMessage | None = None


def issue_pin(
    db: Session, agent: User, *, deliver: str, actor_id: uuid.UUID, ip: str | None,
) -> Issued:
    """Give one agent a new PIN: shown once ("show"), or queued by SMS
    ("sms": it takes effect when eBulkSMS accepts it). Commits. Refused
    (nothing changes) when SMS is not set up or the agent may not be texted."""
    if agent.role != UserRole.AGENT:
        raise PinError(404, "Agent not found.")
    if not agent.is_active:
        raise PinError(409, "This agent is deactivated. Reactivate them first.")
    allowlisted = False
    if deliver == "sms":
        if not sms_messages.provider_ready():
            raise PinError(409, SMS_NOT_READY)
        try:
            allowlisted = sms_messages.may_text(db, agent)
        except SmsRefused as exc:
            raise PinError(409, str(exc)) from exc
    pin = generate_pin()
    pin_hash = hash_secret(pin)
    # Any PIN message still waiting gives way to this PIN (before the agent's
    # row is locked: the sender locks the message, then the agent).
    sms_messages.cancel_waiting(db, agent.id)
    agent = db.scalar(
        select(User).where(User.id == agent.id).with_for_update()
        .execution_options(populate_existing=True)
    )
    if deliver == "sms":
        message = sms_messages.queue_pin(db, agent, pin, pin_hash, actor_id=actor_id, ip=ip,
                                         allowlisted=allowlisted)
        audit.record(
            db, "agent.pin_issued", actor_id=actor_id, entity_type="user", entity_id=agent.id,
            details={"deliver": "sms", "sms_message_id": str(message.id)}, ip=ip,
        )
        db.commit()
        return Issued(pin=None, message=message)
    _set_pin(agent, pin_hash, _now())
    revoke_all_sessions(db, agent.id)
    audit.record(
        db, "agent.pin_issued", actor_id=actor_id, entity_type="user", entity_id=agent.id,
        details={"deliver": deliver}, ip=ip,
    )
    db.commit()
    return Issued(pin=pin)


@dataclass(frozen=True)
class Target:
    """One agent to issue a PIN to, with where they serve on the day:
    ``level`` "pu" (their polling unit, if any), "ward" or "lga" (coalition)."""

    user: User
    pu: PollingUnit | None
    ward: Ward | None
    lga: LGA | None
    level: str


@dataclass(frozen=True)
class IssuedPin:
    agent_id: uuid.UUID
    full_name: str
    phone: str | None
    pu_code: str | None
    pu_name: str | None
    ward_name: str | None
    lga_name: str | None
    pin: str | None
    level: str = "pu"
    # "sms": the queued message (status queued), or why none was queued.
    sms_message_id: uuid.UUID | None = None
    sms_status: str | None = None
    sms_reason: str | None = None


def bulk_targets(
    db: Session, *, lga_id: uuid.UUID | None, ward_id: uuid.UUID | None,
    agent_ids: list[uuid.UUID] | None, only_without_pin: bool, day_id: uuid.UUID | None = None,
    lga_agents_only: bool = False,
) -> list[Target]:
    """Active agents in the chosen area on the day ``day_id``, or named by id,
    one per person.

    An area means: polling-unit agents with a PU there on the day's agent
    lists (in PU-code order), then the day's ward coalition agents for wards
    there, then (for an LGA) the LGA's coalition agent. ``lga_agents_only``
    (with an LGA) gives only the LGA coalition agent: the room issues a whole
    LGA ward by ward, then this. Agents named by id are shown with their PU,
    or their coalition ward or LGA, on that day."""
    from app.services.agents import day_clause

    chosen = [x for x in (lga_id, ward_id, agent_ids) if x is not None]
    if len(chosen) != 1:
        raise PinError(422, "Choose one LGA, one ward, or a list of agents.")
    if lga_agents_only and lga_id is None:
        raise PinError(422, "LGA coalition agents only goes with an LGA.")
    agent = and_(User.role == UserRole.AGENT, User.is_active.is_(True))
    if only_without_pin:
        agent = and_(agent, User.pin_hash.is_(None))
    ids: set[uuid.UUID] = set()
    if lga_id is not None:
        if db.get(LGA, lga_id) is None:
            raise PinError(404, "LGA not found.")
    elif ward_id is not None:
        if db.get(Ward, ward_id) is None:
            raise PinError(404, "Ward not found.")
    else:
        ids = set(agent_ids or [])
        if not ids:
            raise PinError(422, "Choose at least one agent.")
        if len(ids) > BULK_LIMIT:
            raise PinError(422, f"Choose at most {BULK_LIMIT:,} agents at a time.")
        found = db.scalars(
            select(User.id).where(User.id.in_(ids), User.role == UserRole.AGENT,
                                  User.is_active.is_(True))
        ).all()
        if len(found) != len(ids):
            raise PinError(404, f"{len(ids) - len(found)} of the agents were not found "
                                "or are deactivated.")
        agent = and_(agent, User.id.in_(ids))

    out: list[Target] = []
    seen: set[uuid.UUID] = set()

    def add(user, pu, ward, lga, level):
        if user.id not in seen:
            seen.add(user.id)
            out.append(Target(user, pu, ward, lga, level))

    # Polling-unit agents: one polling unit per agent per day, so one row each.
    if not lga_agents_only:
        held = (select(AgentAssignment.agent_id, AgentAssignment.polling_unit_id)
                .where(AgentAssignment.ended_at.is_(None), day_clause(day_id)).distinct().subquery())
        stmt = (
            select(User, PollingUnit, Ward, LGA)
            .join(held, held.c.agent_id == User.id, isouter=bool(ids))
            .outerjoin(PollingUnit, PollingUnit.id == held.c.polling_unit_id)
            .outerjoin(Ward, Ward.id == PollingUnit.ward_id)
            .outerjoin(LGA, LGA.id == Ward.lga_id)
            .where(agent)
        )
        if lga_id is not None:
            stmt = stmt.where(Ward.lga_id == lga_id)
        elif ward_id is not None:
            stmt = stmt.where(Ward.id == ward_id)
        rows = db.execute(stmt.order_by(PollingUnit.full_code, User.full_name, User.id)).all()
        # Named agents with no PU that day may be coalition agents: shown below.
        for user, pu, ward, lga in rows:
            if pu is not None or not ids:
                add(user, pu, ward, lga, "pu")

    # Coalition agents (ward, then LGA) belong to an election day.
    if day_id is not None:
        coalition = (
            select(User, Ward, LGA, CoalitionAssignment.level)
            .join(CoalitionAssignment, CoalitionAssignment.agent_id == User.id)
            .outerjoin(Ward, Ward.id == CoalitionAssignment.ward_id)
            .join(LGA, LGA.id == CoalitionAssignment.lga_id)
            .where(agent, CoalitionAssignment.ended_at.is_(None),
                   CoalitionAssignment.election_day_id == day_id)
        )
        if lga_agents_only:
            coalition = coalition.where(CoalitionAssignment.level == "lga",
                                        CoalitionAssignment.lga_id == lga_id)
        elif lga_id is not None:
            coalition = coalition.where(CoalitionAssignment.lga_id == lga_id)
        elif ward_id is not None:
            coalition = coalition.where(CoalitionAssignment.level == "ward",
                                        CoalitionAssignment.ward_id == ward_id)
        order = case((CoalitionAssignment.level == "ward", 0), else_=1)
        for user, ward, lga, level in db.execute(
            coalition.order_by(order, LGA.name, Ward.name, User.full_name, User.id)
        ).all():
            add(user, None, ward, lga, level)

    # Named agents holding nothing that day: still issued, with no area.
    if ids:
        for user in db.scalars(select(User).where(agent, User.id.not_in(seen))
                               .order_by(User.full_name, User.id)):
            add(user, None, None, None, "pu")
    return out


def issue_pins(
    db: Session, *, lga_id: uuid.UUID | None = None, ward_id: uuid.UUID | None = None,
    agent_ids: list[uuid.UUID] | None = None, only_without_pin: bool = False,
    actor_id: uuid.UUID, ip: str | None, day_id: uuid.UUID | None = None,
    lga_agents_only: bool = False, deliver: str = "show", batch_id: uuid.UUID | None = None,
) -> list[IssuedPin]:
    """New PINs for every chosen agent, at most BULK_LIMIT. One audit row.
    "show": the PINs are returned once. "sms": each is queued for the worker
    (rate-limited) and none is returned; an agent who may not be texted (no
    phone, a test agent) gets nothing and the item says why. Commits."""
    if deliver == "sms" and not sms_messages.provider_ready():
        raise PinError(409, SMS_NOT_READY)
    rows = bulk_targets(db, lga_id=lga_id, ward_id=ward_id, agent_ids=agent_ids,
                        only_without_pin=only_without_pin, day_id=day_id,
                        lga_agents_only=lga_agents_only)
    if len(rows) > BULK_LIMIT:
        raise PinError(422, f"That is {len(rows):,} agents. Issue PINs for at most "
                            f"{BULK_LIMIT:,} at a time: choose a ward, or only agents "
                            "without a PIN.")
    if not rows:
        db.rollback()
        return []
    # Who may be texted, before any PIN is made.
    refused: dict[uuid.UUID, str] = {}
    allowlisted: dict[uuid.UUID, bool] = {}
    if deliver == "sms":
        for t in rows:
            try:
                allowlisted[t.user.id] = sms_messages.may_text(db, t.user)
            except SmsRefused as exc:
                refused[t.user.id] = str(exc)
    # Hash first, outside the row locks: it is the slow part.
    pins = [None if t.user.id in refused else generate_pin() for t in rows]
    hashes = [hash_secret(pin) if pin else None for pin in pins]
    db.rollback()  # end the read; the rows are locked and changed below

    ids = [t.user.id for t in rows]
    # PIN messages still waiting give way to these PINs (before the agents'
    # rows are locked: the sender locks the message, then the agent).
    sms_messages.cancel_waiting(db, [t.user.id for t, pin in zip(rows, pins) if pin])
    users = {
        u.id: u for u in db.scalars(
            select(User).where(User.id.in_(ids), User.is_active.is_(True))
            .with_for_update().execution_options(populate_existing=True)
        )
    }
    now = _now()
    batch_id = batch_id or (uuid.uuid4() if deliver == "sms" else None)
    issued: list[IssuedPin] = []
    changed: list[uuid.UUID] = []
    queued = 0
    for t, pin, pin_hash in zip(rows, pins, hashes):
        fresh = users.get(t.user.id)
        if fresh is None:  # deactivated meanwhile: skip it
            continue
        where = dict(
            agent_id=fresh.id, full_name=fresh.full_name, phone=fresh.phone,
            pu_code=t.pu.full_code if t.pu else None, pu_name=t.pu.name if t.pu else None,
            ward_name=t.ward.name if t.ward else None, lga_name=t.lga.name if t.lga else None,
            level=t.level,
        )
        if deliver == "sms":
            if pin is None:
                issued.append(IssuedPin(**where, pin=None, sms_status="not_sent",
                                        sms_reason=refused[fresh.id]))
                continue
            message = sms_messages.queue_pin(
                db, fresh, pin, pin_hash, actor_id=actor_id, ip=ip, batch_id=batch_id,
                run_after=sms_messages.spread(queued), allowlisted=allowlisted[fresh.id])
            queued += 1
            issued.append(IssuedPin(**where, pin=None, sms_message_id=message.id,
                                    sms_status=message.status, sms_reason=message.reason))
            continue
        _set_pin(fresh, pin_hash, now)
        changed.append(fresh.id)
        issued.append(IssuedPin(**where, pin=pin))
    if changed:
        db.execute(
            update(AuthSession)
            .where(AuthSession.user_id.in_(changed), AuthSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
    scope = ({"lga_id": str(lga_id)} if lga_id else {"ward_id": str(ward_id)} if ward_id
             else {"agent_ids": len(set(agent_ids or []))})
    if lga_agents_only:
        scope["lga_agents_only"] = True
    details: dict = {"scope": scope, "day_id": str(day_id) if day_id else None,
                     "only_without_pin": only_without_pin, "deliver": deliver,
                     "count": len(changed) if deliver == "show" else queued,
                     "agent_ids": [str(x.agent_id) for x in issued if x.pin or x.sms_message_id]}
    if deliver == "sms":
        details.update(batch_id=str(batch_id), not_sent=len(refused))
    audit.record(db, "agent.pins_issued", actor_id=actor_id, entity_type="users", entity_id=None,
                 details=details, ip=ip)
    db.commit()
    return issued
