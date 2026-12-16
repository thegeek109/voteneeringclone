"""Review of polling-unit results by situation-room staff (spec 6, 7, 8.4).

Reviewers never change a figure. They record what they decided about one
version of a result:

- Checked: compared with the photo (dashboards show it as "Confirmed").
  Admins, super admins, and coordinators inside their LGA or ward.
- Rejected: set aside with a reason; the PU drops out of the totals (each PU
  counts from its current version only). Admins and super admins only.
- Reopen: undo Checked or Rejected, with a reason. Admins and super admins
  only. The status then follows the checks again (Flagged if any finding
  needs a human, else Awaiting check).
- "Looked at, fine" / "Escalate" on one flag, with a note: anyone who may
  mark Checked. The result's status does not change.

A re-check that adds findings after a reviewer acted keeps the status and
lists them as "new findings since check" (results.recheck_version). A
decision on such a flag takes it off that list; Checked, Rejected or Reopen
clears the list.

Every action is a row in the append-only ``result_reviews`` table and an
entry in the audit log. Repeating an action on the same version (a double
click, a retried request) returns the first row instead of adding another.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session, selectinload

from app.models.agents import AuditLog
from app.models.auth import User, UserRole
from app.models.election import Election
from app.models.geography import LGA, PollingUnit, Ward
from app.models.results import (
    FINDING_ACTIONS,
    RED_FLAG_PREDICATE,
    Result,
    ResultReview,
    ResultStatus,
    ResultVersion,
    ReviewAction,
)
from app.services import audit, inec, publishing
from app.services.checks import SHEET_NOT_VERIFIED_CODES
from app.services.scope import can_see_polling_unit, polling_unit_clause

MAX_NOTE = 500
NEW_FINDINGS_PREDICATE = "result_versions.new_findings_since_review <> '[]'::jsonb"
# "Sheet not verified": a note that the sheet's header could not be checked.
SHEET_NOT_VERIFIED_PREDICATE = "(" + " OR ".join(
    f"""result_versions.findings @> '[{{"code": "{code}"}}]'::jsonb"""
    for code in SHEET_NOT_VERIFIED_CODES
) + ")"
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

ACTION_LABELS = {
    ReviewAction.CHECKED: "Marked checked",
    ReviewAction.REJECTED: "Rejected",
    ReviewAction.REOPEN: "Reopened",
    ReviewAction.FINDING_FINE: "Looked at, fine",
    ReviewAction.FINDING_ESCALATE: "Escalated",
}
AUDIT_ACTIONS = {
    ReviewAction.CHECKED: "result.checked",
    ReviewAction.REJECTED: "result.rejected",
    ReviewAction.REOPEN: "result.reopened",
    ReviewAction.FINDING_FINE: "result.finding_reviewed",
    ReviewAction.FINDING_ESCALATE: "result.finding_reviewed",
}
DECISIONS = {"fine": ReviewAction.FINDING_FINE, "escalate": ReviewAction.FINDING_ESCALATE}


class ReviewError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass
class Reviewed:
    result: Result
    review: ResultReview
    created: bool


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean(note: str | None) -> str:
    return " ".join((note or "").split())


# --- Who may do what -------------------------------------------------------------------------


def may_check(user: User) -> bool:
    """Mark Checked and review flags (scope is checked separately)."""
    return user.is_admin or user.role == UserRole.COORDINATOR


def may_edit(user: User) -> bool:
    """Edit a result's figures (a room correction): admins and super admins
    only (spec 8.21, changed 15 Dec 2026). Coordinators approve and review
    flags but never change figures; the legal team and executives never."""
    return user.is_admin


def may_reject(user: User) -> bool:
    """Reject and reopen."""
    return user.is_admin


def allowed_actions(user: User, version: ResultVersion) -> dict[str, bool]:
    """The buttons this reviewer may press on this version now."""
    status = version.status
    return {
        "check": may_check(user) and status in (ResultStatus.AWAITING_CHECK, ResultStatus.FLAGGED),
        "reject": may_reject(user) and status != ResultStatus.REJECTED,
        "reopen": may_reject(user) and version.reviewed_at is not None
        and status in (ResultStatus.CHECKED, ResultStatus.REJECTED),
        "review_findings": may_check(user),
    }


def _findings_status(findings: list[dict[str, Any]]) -> ResultStatus:
    """What the checks alone say (as after a submission or a re-check)."""
    needs_human = any(f.get("kind") != "info" for f in findings)
    return ResultStatus.FLAGGED if needs_human else ResultStatus.AWAITING_CHECK


def _locked_result(db: Session, user: User, result_id: uuid.UUID) -> Result:
    # The row lock serialises reviews of one result, so a repeated action
    # sees the first one and two reviewers cannot both act on stale state.
    result = db.scalar(select(Result).where(Result.id == result_id).with_for_update())
    if result is None or not can_see_polling_unit(user, result.polling_unit):
        raise ReviewError("Result not found.", 404)
    return result


def _current_version(db: Session, result: Result, version_id: uuid.UUID | None) -> ResultVersion:
    if version_id is not None and version_id != result.current_version_id:
        number = db.scalar(
            select(ResultVersion.version_number).where(ResultVersion.id == result.current_version_id)
        )
        raise ReviewError(
            f"This result has a newer version (version {number}). Reload the page and review "
            "the latest version.",
            409,
        )
    version = db.scalar(
        select(ResultVersion).where(ResultVersion.id == result.current_version_id).with_for_update()
    )
    if version is None:  # pragma: no cover - a result always has a version
        raise ReviewError("Result not found.", 404)
    return version


def _last_review(db: Session, version: ResultVersion, *, finding_code: str | None = None,
                 finding: bool = False) -> ResultReview | None:
    query = select(ResultReview).where(ResultReview.version_id == version.id)
    if finding:
        query = query.where(ResultReview.finding_code == finding_code)
    else:
        query = query.where(ResultReview.finding_code.is_(None))
    return db.scalar(query.order_by(ResultReview.created_at.desc(), ResultReview.id.desc()).limit(1))


def _record(
    db: Session, user: User, result: Result, version: ResultVersion, action: ReviewAction,
    *, before: ResultStatus, after: ResultStatus, note: str | None,
    finding_code: str | None = None, ip: str | None,
) -> ResultReview:
    review = ResultReview(
        id=uuid.uuid4(), result_id=result.id, version_id=version.id, action=action,
        finding_code=finding_code, note=note or None, status_before=before.value,
        status_after=after.value, actor_id=user.id, created_at=_now(),
    )
    db.add(review)
    audit.record(
        db, AUDIT_ACTIONS[action], actor_id=user.id, entity_type="result", entity_id=result.id,
        ip=ip,
        details={
            "review_id": str(review.id), "action": action.value,
            "version_id": str(version.id), "version": version.version_number,
            "pu_code": result.polling_unit.full_code, "finding_code": finding_code,
            "status_before": before.value, "status_after": after.value, "note": note or None,
        },
    )
    return review


# --- Checked / Rejected / Reopen ---------------------------------------------------------------


def review(
    db: Session, user: User, result_id: uuid.UUID, action: ReviewAction, *,
    reason: str | None, version_id: uuid.UUID, ip: str | None,
) -> Reviewed:
    """Mark the current version Checked or Rejected, or reopen it. Commits."""
    if action in FINDING_ACTIONS:
        raise ReviewError("Use the flag review for a single flag.", 422)
    result = _locked_result(db, user, result_id)
    if action == ReviewAction.CHECKED and not may_check(user):
        raise ReviewError("You cannot review results.", 403)
    if action in (ReviewAction.REJECTED, ReviewAction.REOPEN) and not may_reject(user):
        raise ReviewError("Only an admin can reject or reopen a result.", 403)
    note = _clean(reason)
    if action in (ReviewAction.REJECTED, ReviewAction.REOPEN) and not note:
        word = "rejecting" if action == ReviewAction.REJECTED else "reopening"
        raise ReviewError(f"Give a reason for {word} this result.", 422)
    if len(note) > MAX_NOTE:
        raise ReviewError(f"Keep the reason under {MAX_NOTE} characters.", 422)
    version = _current_version(db, result, version_id)
    before = version.status
    last = _last_review(db, version)

    # The same action again on the same version: return the first one.
    if last is not None and last.action == action and (
        (action == ReviewAction.CHECKED and before == ResultStatus.CHECKED)
        or (action == ReviewAction.REJECTED and before == ResultStatus.REJECTED)
        or (action == ReviewAction.REOPEN and version.reviewed_at is None)
    ):
        db.rollback()
        return Reviewed(result, last, False)

    if action == ReviewAction.CHECKED:
        if before == ResultStatus.REJECTED:
            raise ReviewError("This result was rejected. An admin must reopen it first.", 409)
        if before == ResultStatus.CHECKED:
            raise ReviewError("This result is already marked checked.", 409)
        after = ResultStatus.CHECKED
    elif action == ReviewAction.REJECTED:
        if before == ResultStatus.REJECTED:
            raise ReviewError("This result is already rejected.", 409)
        after = ResultStatus.REJECTED
    else:
        if version.reviewed_at is None or before not in (ResultStatus.CHECKED, ResultStatus.REJECTED):
            raise ReviewError("This result is not checked or rejected, so there is nothing to reopen.", 409)
        after = _findings_status(version.findings)

    row = _record(db, user, result, version, action, before=before, after=after, note=note, ip=ip)
    version.status = after
    version.new_findings_since_review = []
    if action == ReviewAction.REOPEN:
        # Unreviewed again: re-checks may move the status with the findings.
        version.reviewed_by_id = None
        version.reviewed_at = None
    else:
        version.reviewed_by_id = user.id
        version.reviewed_at = row.created_at
    result.updated_at = row.created_at
    if action in (ReviewAction.REJECTED, ReviewAction.REOPEN):
        # Not approved any more: off the live site until approved and published again.
        publishing.unpublish_on_change(db, result, actor_id=user.id, because=f"result {action.value}", ip=ip)
        # A rejected result leaves the INEC comparison; reopening brings it back.
        inec.refresh(db, result.election_id, result.polling_unit_id, because=f"result.{action.value}",
                     actor_id=user.id)
    db.commit()
    return Reviewed(result, row, True)


# --- One flag: "Looked at, fine" / "Escalate" --------------------------------------------------


def review_finding(
    db: Session, user: User, result_id: uuid.UUID, code: str, decision: str, *,
    note: str | None, version_id: uuid.UUID | None, ip: str | None,
) -> Reviewed:
    """Record a decision on one flag of the current version. Commits. The
    result's status does not change."""
    action = DECISIONS.get(decision)
    if action is None:
        raise ReviewError('Choose "fine" or "escalate".', 422)
    result = _locked_result(db, user, result_id)
    if not may_check(user):
        raise ReviewError("You cannot review results.", 403)
    note = _clean(note)
    if action == ReviewAction.FINDING_ESCALATE and not note:
        raise ReviewError("Add a note saying why you are escalating this flag.", 422)
    if len(note) > MAX_NOTE:
        raise ReviewError(f"Keep the note under {MAX_NOTE} characters.", 422)
    version = _current_version(db, result, version_id)
    if not any(f.get("code") == code and f.get("kind") != "info" for f in version.findings):
        raise ReviewError("That flag is not on the latest version of this result.", 404)
    last = _last_review(db, version, finding_code=code, finding=True)
    if last is not None and last.action == action and (last.note or "") == note:
        db.rollback()
        return Reviewed(result, last, False)
    row = _record(db, user, result, version, action, before=version.status, after=version.status,
                  note=note, finding_code=code, ip=ip)
    if code in (version.new_findings_since_review or []):
        version.new_findings_since_review = [
            c for c in version.new_findings_since_review if c != code]
    db.commit()
    return Reviewed(result, row, True)


# --- Reading -------------------------------------------------------------------------------------


def reviews_of(db: Session, result_id: uuid.UUID) -> list[ResultReview]:
    return list(db.scalars(
        select(ResultReview).where(ResultReview.result_id == result_id)
        .options(selectinload(ResultReview.actor))
        .order_by(ResultReview.created_at, ResultReview.id)
    ))


def finding_decisions(reviews: list[ResultReview], version_id: uuid.UUID) -> dict[str, ResultReview]:
    """The latest decision on each flag of one version."""
    latest: dict[str, ResultReview] = {}
    for r in reviews:
        if r.version_id == version_id and r.finding_code is not None:
            latest[r.finding_code] = r  # reviews are oldest first
    return latest


def audit_trail(db: Session, result: Result) -> list[tuple[AuditLog, User | None]]:
    """Audit entries for the result and for the photos its versions use."""
    photo_ids = [str(v.photo_id) for v in result.versions if v.photo_id is not None]
    where = and_(AuditLog.entity_type == "result", AuditLog.entity_id == str(result.id))
    if photo_ids:
        where = or_(where, and_(AuditLog.entity_type == "evidence_photo",
                                AuditLog.entity_id.in_(photo_ids)))
    return list(db.execute(
        select(AuditLog, User).outerjoin(User, User.id == AuditLog.actor_id)
        .where(where).order_by(AuditLog.created_at, AuditLog.id)
    ).all())


@dataclass
class QueueRow:
    result: Result
    version: ResultVersion
    pu: PollingUnit
    ward: Ward
    lga: LGA
    agent_name: str
    decisions: dict[str, ResultReview]


@dataclass
class QueuePage:
    total: int
    page: int
    page_size: int
    counts: dict[str, int]
    rows: list[QueueRow]


def queue(
    db: Session, user: User, election: Election, *, statuses: list[ResultStatus] | None,
    red_flags: bool, lga_id: uuid.UUID | None, ward_id: uuid.UUID | None,
    page: int, page_size: int, new_since_check: bool = False, sheet_not_verified: bool = False,
) -> QueuePage:
    """Current versions in the reader's scope, oldest first."""
    page = max(1, page)
    page_size = max(1, min(MAX_PAGE_SIZE, page_size))
    scope = [Result.election_id == election.id, ResultVersion.election_id == election.id,
             polling_unit_clause(user)]
    if lga_id is not None:
        scope.append(Ward.lga_id == lga_id)
    if ward_id is not None:
        scope.append(PollingUnit.ward_id == ward_id)

    def base(*columns):
        return (
            select(*columns)
            .select_from(Result)
            .join(ResultVersion, ResultVersion.id == Result.current_version_id)
            .join(PollingUnit, PollingUnit.id == Result.polling_unit_id)
            .join(Ward, Ward.id == PollingUnit.ward_id)
            .where(*scope)
        )

    red = text(RED_FLAG_PREDICATE)
    new = text(NEW_FINDINGS_PREDICATE)
    unverified = text(SHEET_NOT_VERIFIED_PREDICATE)
    counts_row = db.execute(base(
        *[func.count().filter(ResultVersion.status == s).label(s.value) for s in ResultStatus],
        func.count().filter(red).label("red_flags"),
        func.count().filter(new).label("new_since_check"),
        func.count().filter(unverified).label("sheet_not_verified"),
    )).mappings().one()
    counts = {k: int(v or 0) for k, v in counts_row.items()}

    filters = []
    if statuses:
        filters.append(ResultVersion.status.in_(statuses))
    if red_flags:
        filters.append(red)
    if new_since_check:
        filters.append(new)
    if sheet_not_verified:
        filters.append(unverified)
    total = db.scalar(base(func.count()).where(*filters)) or 0
    rows = db.execute(
        base(Result, ResultVersion, PollingUnit, Ward, LGA, User.full_name)
        .join(LGA, LGA.id == Ward.lga_id)
        .join(User, User.id == ResultVersion.submitted_by_id)
        .where(*filters)
        .order_by(ResultVersion.received_at, Result.id)
        .offset((page - 1) * page_size).limit(page_size)
    ).all()
    version_ids = [v.id for _, v, *_ in rows]
    decisions: dict[uuid.UUID, dict[str, ResultReview]] = {vid: {} for vid in version_ids}
    if version_ids:
        for r in db.scalars(
            select(ResultReview)
            .where(ResultReview.version_id.in_(version_ids), ResultReview.finding_code.is_not(None))
            .order_by(ResultReview.created_at, ResultReview.id)
        ):
            decisions[r.version_id][r.finding_code] = r
    return QueuePage(
        total=int(total), page=page, page_size=page_size, counts=counts,
        rows=[QueueRow(result=r, version=v, pu=pu, ward=w, lga=l, agent_name=name,
                       decisions=decisions[v.id])
              for r, v, pu, w, l, name in rows],
    )

