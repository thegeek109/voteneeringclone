"""Explaining a difference, and escalating a polling unit to the legal team.

Explain and escalate: admins and super admins, and coordinators within
their scope. Escalation status (seen, handling, closed): the legal team,
admins and super admins. Coordinators see escalations in their scope.
Every step is kept (inec_explanations, escalation_events) and audited.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.auth import User
from app.models.election import Election
from app.models.geography import PollingUnit
from app.models.inec import (
    ComparisonStatus,
    Escalation,
    EscalationEvent,
    EscalationStatus,
    EscalationUrgency,
    InecComparison,
    InecExplanation,
)
from app.services import audit, inec
from app.services.irev import IrevError, may_view, require_act

MAX_TEXT = 1000

URGENCY_LABELS = {EscalationUrgency.ACT_NOW: "Act now", EscalationUrgency.FOR_RECORD: "For the record"}
STATUS_LABELS = {
    EscalationStatus.NEW: "New",
    EscalationStatus.SEEN: "Seen",
    EscalationStatus.HANDLING: "Being handled",
    EscalationStatus.CLOSED: "Closed",
}
# Where each status may go next. Closed can be reopened (to handling).
MOVES = {
    EscalationStatus.NEW: {EscalationStatus.SEEN, EscalationStatus.HANDLING, EscalationStatus.CLOSED},
    EscalationStatus.SEEN: {EscalationStatus.HANDLING, EscalationStatus.CLOSED},
    EscalationStatus.HANDLING: {EscalationStatus.SEEN, EscalationStatus.CLOSED},
    EscalationStatus.CLOSED: {EscalationStatus.HANDLING},
}
OPEN = (EscalationStatus.NEW, EscalationStatus.SEEN, EscalationStatus.HANDLING)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _text(value: str | None, what: str) -> str:
    text = " ".join((value or "").split())
    if not text:
        raise IrevError(f"Give {what}.")
    if len(text) > MAX_TEXT:
        raise IrevError(f"Keep {what} under {MAX_TEXT} characters.")
    return text


def may_change_status(user: User) -> bool:
    return user.is_legal or user.is_admin


def _comparison(db: Session, election_id: uuid.UUID, pu_id: uuid.UUID, *,
                lock: bool = False) -> InecComparison | None:
    q = select(InecComparison).where(InecComparison.election_id == election_id,
                                      InecComparison.polling_unit_id == pu_id)
    return db.scalar(q.with_for_update() if lock else q)


# --- Explained ------------------------------------------------------------------------


def explain(db: Session, user: User, election: Election, pu: PollingUnit, reason: str, *,
            ip: str | None) -> InecExplanation:
    """Record why a difference is not a problem. It counts only while the
    agent's version and the IReV reading stay the ones explained. Commits."""
    require_act(user, pu)
    reason = _text(reason, "a reason")
    row = _comparison(db, election.id, pu.id, lock=True)
    if row is None:
        raise IrevError("There is nothing to compare for this polling unit yet.", 404)
    if row.status == ComparisonStatus.MATCH:
        raise IrevError("Every figure matches, so there is nothing to explain.", 409)
    explanation = InecExplanation(
        id=uuid.uuid4(), election_id=election.id, polling_unit_id=pu.id,
        result_version_id=row.result_version_id, irev_reading_id=row.irev_reading_id,
        irev_document_id=row.irev_document_id, status_at_time=row.status.value, reason=reason,
        actor_id=user.id, created_at=_now(),
    )
    db.add(explanation)
    db.flush()
    inec.audit_comparison(
        db, "inec.explained", election.id, pu.id, actor_id=user.id, ip=ip,
        details={"explanation_id": str(explanation.id), "status": row.status.value,
                 "reason": reason, "pu_code": pu.full_code},
    )
    inec.refresh(db, election.id, pu.id, because="inec.explained", actor_id=user.id)
    db.commit()
    return explanation


# --- Escalations ----------------------------------------------------------------------


@dataclass
class Escalated:
    escalation: Escalation
    created: bool


def _event(db: Session, esc: Escalation, user: User, before: EscalationStatus | None,
           note: str | None) -> None:
    db.add(EscalationEvent(
        id=uuid.uuid4(), escalation_id=esc.id, from_status=before.value if before else None,
        to_status=esc.status.value, handled_by_id=esc.handled_by_id, note=note, actor_id=user.id,
        created_at=_now(),
    ))


def escalate(db: Session, user: User, election: Election, pu: PollingUnit, *, urgency: str,
             reason: str, ip: str | None, incident_id: uuid.UUID | None = None,
             commit: bool = True) -> Escalated:
    """Send a polling unit to the legal team. Commits (unless ``commit`` is
    False: the caller commits with its own record). The same person
    escalating the same unit with the same reason while it is still open
    gets the first case back (a double tap). ``incident_id``: sent from an
    incident ("Send to legal desk")."""
    require_act(user, pu)
    try:
        level = EscalationUrgency(urgency)
    except ValueError:
        raise IrevError("Choose how urgent it is: act now, or for the record.") from None
    reason = _text(reason, "a reason")
    row = _comparison(db, election.id, pu.id, lock=True)
    same = db.scalar(
        select(Escalation).where(
            Escalation.election_id == election.id, Escalation.polling_unit_id == pu.id,
            Escalation.created_by_id == user.id, Escalation.reason == reason,
            Escalation.urgency == level, Escalation.status.in_(OPEN),
        )
    )
    if same is not None:
        if commit:
            db.rollback()
        return Escalated(same, False)
    now = _now()
    esc = Escalation(
        id=uuid.uuid4(), election_id=election.id, polling_unit_id=pu.id, urgency=level,
        reason=reason, comparison_status=row.status.value if row else None,
        comparison_summary=row.summary if row else None, created_by_id=user.id, created_at=now,
        updated_at=now, status=EscalationStatus.NEW, incident_id=incident_id,
    )
    db.add(esc)
    db.flush()
    db.refresh(esc)
    _event(db, esc, user, None, reason)
    audit.record(
        db, "inec.escalated", actor_id=user.id, entity_type="escalation", entity_id=esc.id, ip=ip,
        details={"case": esc.case_ref, "urgency": level.value, "reason": reason,
                 "pu_code": pu.full_code, "comparison_status": esc.comparison_status,
                 "incident_id": str(incident_id) if incident_id else None},
    )
    if commit:
        db.commit()
    return Escalated(esc, True)


def visible(user: User, esc: Escalation) -> bool:
    return may_view(user, esc.polling_unit)


def change_status(db: Session, user: User, escalation_id: uuid.UUID, status: str, *,
                  note: str | None, ip: str | None) -> Escalation:
    """Move an escalation along. Closing needs a note. Handling records who
    is handling it (the person who pressed). Commits."""
    esc = db.scalar(select(Escalation).where(Escalation.id == escalation_id).with_for_update())
    if esc is None or not visible(user, esc):
        raise IrevError("Escalation not found.", 404)
    if not may_change_status(user):
        raise IrevError("Only the legal team or an admin can change an escalation.", 403)
    try:
        target = EscalationStatus(status)
    except ValueError:
        raise IrevError("Unknown status. Use seen, handling or closed.") from None
    clean = " ".join((note or "").split()) or None
    if clean and len(clean) > MAX_TEXT:
        raise IrevError(f"Keep the note under {MAX_TEXT} characters.")
    before = esc.status
    if target == before and target != EscalationStatus.HANDLING:
        db.rollback()
        return esc
    if target == before and esc.handled_by_id == user.id:
        db.rollback()
        return esc
    if target != before and target not in MOVES[before]:
        raise IrevError(f"A case that is {STATUS_LABELS[before].lower()} cannot go to "
                        f"{STATUS_LABELS[target].lower()}.", 409)
    if target == EscalationStatus.CLOSED and not clean:
        raise IrevError("Give a closing note, for example \"objection raised at collation\".")
    if before == EscalationStatus.CLOSED and not clean:
        raise IrevError("Give a reason for reopening the case.")
    esc.status = target
    if target == EscalationStatus.HANDLING:
        esc.handled_by_id = user.id
    if target == EscalationStatus.CLOSED:
        esc.closing_note = clean
    elif before == EscalationStatus.CLOSED:
        esc.closing_note = None
    esc.updated_at = _now()
    db.flush()
    _event(db, esc, user, before, clean)
    audit.record(
        db, "inec.escalation_status", actor_id=user.id, entity_type="escalation", entity_id=esc.id,
        ip=ip,
        details={"case": esc.case_ref, "status_before": before.value, "status_after": target.value,
                 "note": clean, "handled_by_id": str(esc.handled_by_id) if esc.handled_by_id else None},
    )
    db.commit()
    return esc


def open_escalations(db: Session, election_id: uuid.UUID, pu_id: uuid.UUID) -> list[Escalation]:
    return list(db.scalars(
        select(Escalation).where(Escalation.election_id == election_id,
                                 Escalation.polling_unit_id == pu_id, Escalation.status.in_(OPEN))
        .order_by(Escalation.case_number)
    ))
