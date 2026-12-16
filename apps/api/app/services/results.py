"""Agent result submission, corrections and re-checks.

Every figure here is agent-reported, never official. A submission is version
1 of its polling unit's result; a correction adds the next version. Versions
are append-only (a database trigger refuses edits to what was sent). The
checks run on every version; a failed check never changes a figure, it sets
the status to Flagged for a human. OCR values stay in extracted_results and
are only compared, never copied in.

Who may submit for a PU is decided only by agents.assignment_at_capture.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import exists, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models.agents import AgentAssignment
from app.models.auth import User
from app.models.election import Election
from app.models.evidence import EvidencePhoto, PhotoStatus
from app.models.geography import PollingUnit
from app.models.ocr import ExtractedResult
from app.models.results import Result, ResultStatus, ResultVersion, VersionSource
from app.services import audit, inec, jobs, publishing, sheet_warnings
from app.services.agents import (
    AssignmentMatch,
    CapturedInFuture,
    assignment_at_capture,
    find_pu,
    not_assigned_message,
)
from app.services.checks import (
    PHOTO_HASH_MISMATCH,
    PHOTO_MISSING,
    PHOTO_NONE,
    PHOTO_NOT_JPEG,
    PHOTO_NOT_UPLOADED,
    PHOTO_NOT_VERIFIED,
    PHOTO_OK,
    CheckContext,
    Figures,
    Finding,
    Kind,
    OcrReading,
    OtherResult,
    figures_fingerprint,
    needs_human,
    normalise_sn,
    run_checks,
)
from app.services.ec8a import EC8A_FIELDS, OTHERS_CODE
from app.services.elections import lagos_text, settings_of, submissions_close_at
from app.services.sheet_header import header_from_raw

FIELD_KEYS = tuple(f.key for f in EC8A_FIELDS)
RECHECK = "result.recheck"
MAX_REASON = 500
# No polling unit has a million voters: a larger figure is a typing slip, and
# keeping figures small keeps every total well inside the database's numbers.
MAX_FIGURE = 1_000_000

# Findings about how a version arrived, not about its figures. Made when it
# is received and kept by every re-check (re-checks only redo the checks).
SENT_AFTER_DEADLINE = "sent_after_deadline"
CORRECTION_AFTER_REJECTION = "correction_after_rejection"
ON_ENDED_ASSIGNMENT = "on_ended_assignment"
# The agent was warned on the phone that the sheet looked wrong, and sent it
# anyway (spec 8.23).
SENT_DESPITE_WARNING = "sent_despite_sheet_warning"
ARRIVAL_CODES = frozenset({SENT_AFTER_DEADLINE, CORRECTION_AFTER_REJECTION, ON_ENDED_ASSIGNMENT,
                           SENT_DESPITE_WARNING})
# Sent to the review queue from the INEC comparison: the figures differ from
# INEC's (IReV). Added by a person, so, like the arrival findings, every
# re-check keeps it.
INEC_DIFFERS = "inec_differs"
KEPT_CODES = ARRIVAL_CODES | {INEC_DIFFERS}

AGENT_REPORTED = "agent_reported"
AGENT_REPORTED_NOTICE = "Agent-reported figures. Not official INEC results."
STATUS_LABELS = {
    None: "Not reported",
    ResultStatus.AWAITING_CHECK: "Awaiting check",
    ResultStatus.FLAGGED: "Flagged",
    ResultStatus.CHECKED: "Checked",
    ResultStatus.REJECTED: "Rejected",
}


class ResultError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class Submission:
    """What the phone sends. ``pu_code`` is None for a correction (the PU is
    the result's); ``reason`` is required for a correction only."""

    idempotency_key: uuid.UUID
    fields: dict[str, Any]
    parties: dict[str, Any]
    submitted_at: datetime  # phone clock when the agent pressed Send
    pu_code: str | None = None
    sn: str | None = None
    photo_id: uuid.UUID | None = None
    reason: str | None = None
    # The "wrong sheet?" warning the agent sent this despite (spec 8.23).
    sheet_warning_id: uuid.UUID | None = None


@dataclass
class Submitted:
    version: ResultVersion
    created: bool


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- Figures --------------------------------------------------------------------------


def result_parties(election: Election) -> list[str]:
    """Confirm-screen order: tracked parties in ballot order, then OTHERS."""
    ordered = sorted(election.election_parties, key=lambda ep: ep.ballot_order)
    return [ep.party.party_code for ep in ordered if ep.is_tracked] + [OTHERS_CODE]


def _whole(value: Any) -> bool:
    return (isinstance(value, int) and not isinstance(value, bool)
            and 0 <= value <= MAX_FIGURE)


def _figures(election: Election, sub: Submission) -> Figures:
    if set(sub.fields) != set(FIELD_KEYS) or not all(_whole(v) for v in sub.fields.values()):
        raise ResultError(
            "Enter all eight numbered figures from the sheet, as whole numbers "
            f"from 0 to {MAX_FIGURE:,}.", 422
        )
    order = result_parties(election)
    if set(sub.parties) != set(order):
        raise ResultError(
            "The party rows do not match this election's list ("
            + ", ".join(order) + "). Update the app, then send again.",
            422,
        )
    if not all(_whole(v) for v in sub.parties.values()):
        raise ResultError(
            f"Enter every party figure as a whole number from 0 to {MAX_FIGURE:,}.", 422
        )
    return Figures(fields=dict(sub.fields), parties={c: sub.parties[c] for c in order})


def figures_json(figures: Figures) -> dict[str, Any]:
    # JSONB does not keep key order, so the screen order is stored too.
    return {"fields": dict(figures.fields), "parties": dict(figures.parties),
            "party_order": list(figures.parties)}


def figures_from_json(data: dict[str, Any]) -> Figures:
    return Figures(fields=data["fields"], parties={c: data["parties"][c] for c in data["party_order"]})


def _request_hash(kind: str, sub: Submission, result_id: uuid.UUID | None) -> str:
    body = {
        "kind": kind, "result": str(result_id) if result_id else None, "pu": sub.pu_code,
        "fields": sub.fields, "parties": sub.parties, "sn": sub.sn,
        "photo": str(sub.photo_id) if sub.photo_id else None,
        "at": sub.submitted_at.isoformat(), "reason": sub.reason,
    }
    # Only when present, so every earlier submission keeps its hash.
    if sub.sheet_warning_id is not None:
        body["sheet_warning"] = str(sub.sheet_warning_id)
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


# --- The photo ---------------------------------------------------------------------------


def photo_state(photo: EvidencePhoto | None) -> str:
    if photo is None:
        return PHOTO_NONE
    if photo.status == PhotoStatus.AWAITING_UPLOAD:
        return PHOTO_NOT_UPLOADED
    if photo.status == PhotoStatus.HASH_MISMATCH:
        return PHOTO_HASH_MISMATCH
    if photo.status == PhotoStatus.NOT_JPEG:
        return PHOTO_NOT_JPEG
    if photo.status == PhotoStatus.MISSING:
        return PHOTO_MISSING
    if photo.sha256_verified is not True:
        return PHOTO_NOT_VERIFIED
    return PHOTO_OK


def _photo_for(
    db: Session, agent: User, election: Election, pu: PollingUnit, photo_id: uuid.UUID | None
) -> EvidencePhoto | None:
    if photo_id is None:
        if not settings_of(election).allow_no_photo:
            raise ResultError(
                "Send the photo of the result sheet with the result. Take it again if needed.",
                422,
            )
        return None
    photo = db.get(EvidencePhoto, photo_id)
    if (
        photo is None
        or photo.uploaded_by_id != agent.id
        or photo.election_id != election.id
        or photo.polling_unit_id != pu.id
    ):
        raise ResultError(
            "That photo is not one you took of this polling unit's result sheet.", 422
        )
    return photo


def _latest_reading(db: Session, photo: EvidencePhoto | None) -> ExtractedResult | None:
    if photo is None:
        return None
    return db.scalar(
        select(ExtractedResult)
        .where(ExtractedResult.photo_id == photo.id)
        .order_by(ExtractedResult.created_at.desc())
        .limit(1)
    )


def _ocr_reading(er: ExtractedResult) -> OcrReading:
    """The stored reading for the checks. The header (code boxes, names,
    election type) is read again from what the model sent, so readings made
    before three-digit boxes were understood are checked the same way."""
    header = header_from_raw(er.raw)
    unsure = set(er.unsure)
    pu_code = er.pu_code
    if header.has_boxes:
        pu_code = header.pu_code
        unsure.discard("pu_code")
        if header.pu_code_unsure:
            unsure.add("pu_code")
    if header.election_type is not None and header.election_type_unsure:
        unsure.add("election_type")
    return OcrReading(
        figures=figures_from_json(er.figures),
        table_total=er.table_total,
        party_words=er.party_words,
        pu_code=pu_code,
        title=er.title,
        unsure=frozenset(unsure),
        alternatives={k: tuple(v) for k, v in er.alternatives.items()},
        header_names=header.names,
        election_type=header.election_type,
    )


# --- Checks ---------------------------------------------------------------------------------


def _others(
    db: Session, election_id: uuid.UUID, result_id: uuid.UUID | None, pu: PollingUnit,
    sn_norm: str, photo_sha256: str | None, fingerprint: str | None,
) -> tuple[OtherResult, ...]:
    """Latest versions of other PUs' results that could match (spec item 11):
    same S/N, same photo, or the same figures. Indexed lookups, not a scan."""
    matches = []
    if sn_norm:
        matches.append(ResultVersion.sn_normalised == sn_norm)
    if photo_sha256:
        matches.append(EvidencePhoto.sha256 == photo_sha256)
    if fingerprint:
        matches.append(ResultVersion.figures_fingerprint == fingerprint)
    if not matches:
        return ()
    query = (
        select(ResultVersion, PollingUnit, EvidencePhoto.sha256)
        .join(Result, Result.current_version_id == ResultVersion.id)
        .join(PollingUnit, PollingUnit.id == Result.polling_unit_id)
        .outerjoin(EvidencePhoto, EvidencePhoto.id == ResultVersion.photo_id)
        .where(Result.election_id == election_id, Result.polling_unit_id != pu.id, or_(*matches))
    )
    if result_id is not None:
        query = query.where(Result.id != result_id)
    return tuple(
        OtherResult(
            pu_code=other_pu.full_code,
            same_ward=other_pu.ward_id == pu.ward_id,
            sn=v.sn,
            figures=figures_from_json(v.figures),
            photo_sha256=sha,
        )
        for v, other_pu, sha in db.execute(query).all()
    )


def evaluate(
    db: Session, election: Election, pu: PollingUnit, figures: Figures, sn: str | None,
    photo: EvidencePhoto | None, *, result_id: uuid.UUID | None,
) -> tuple[list[Finding], ExtractedResult | None]:
    state = photo_state(photo)
    reading = _latest_reading(db, photo) if state == PHOTO_OK else None
    ctx = CheckContext(
        settings=settings_of(election),
        register_held=pu.registered_voters,
        assigned_pu_code=pu.full_code,
        assigned_pu_name=pu.name,
        election_type=election.election_type.value if election.election_type else None,
        sn=sn,
        photo_sha256=photo.sha256 if photo is not None else None,
        ocr=_ocr_reading(reading) if reading is not None else None,
        others=_others(db, election.id, result_id, pu, normalise_sn(sn),
                       photo.sha256 if photo is not None else None, figures_fingerprint(figures)),
        photo_state=state,
    )
    findings = run_checks(figures, ctx)
    if photo is not None and db.scalar(
        select(EvidencePhoto.id).where(
            EvidencePhoto.polling_unit_id == pu.id,
            EvidencePhoto.election_id != election.id,
            EvidencePhoto.sha256 == photo.sha256,
        ).limit(1)
    ):
        findings.append(Finding(
            code="cross_election_duplicate_photo", kind=Kind.RED_FLAG,
            fields=(), message="This photo was also submitted for another election at this polling unit.",
        ))
    return findings, reading


def arrival_findings(
    election: Election, match: AssignmentMatch, *, received_at: datetime,
    after_rejection: bool = False, sheet_warning_id: uuid.UUID | None = None,
) -> list[Finding]:
    """How this version arrived: late, on an ended assignment, or as a
    correction to a rejected result. Each needs a person."""
    findings = []
    close = submissions_close_at(election)
    if received_at > close:
        findings.append(Finding(
            code=SENT_AFTER_DEADLINE, kind=Kind.CHECK_FAILED, fields=(),
            message=f"Sent after the deadline ({lagos_text(close, with_date=True)}). "
                    "Check why it is late before relying on it.",
            details={"deadline": close.isoformat(), "received_at": received_at.isoformat()},
        ))
    if match.ended:
        findings.append(Finding(
            code=ON_ENDED_ASSIGNMENT, kind=Kind.CHECK_FAILED, fields=(),
            message="Sent by an agent who no longer holds this polling unit. Accepted because "
                    "the phone says it was taken while they did. Confirm with the agent now "
                    "assigned.",
            details={"assignment_id": str(match.assignment.id),
                     "ended_at": match.assignment.ended_at.isoformat()
                     if match.assignment.ended_at else None},
        ))
    if after_rejection:
        findings.append(Finding(
            code=CORRECTION_AFTER_REJECTION, kind=Kind.CHECK_FAILED, fields=(),
            message="A correction sent after this result was rejected. Check it before it counts.",
        ))
    if sheet_warning_id is not None:
        findings.append(Finding(
            code=SENT_DESPITE_WARNING, kind=Kind.CHECK_FAILED, fields=(),
            message="The phone warned the agent that this sheet looked like the wrong one, and the agent "
                    "sent it anyway. Check the photo is the right sheet.",
            details={"sheet_warning_id": str(sheet_warning_id)},
        ))
    return findings


def _status(findings: list[Finding]) -> ResultStatus:
    return ResultStatus.FLAGGED if needs_human(findings) else ResultStatus.AWAITING_CHECK


def _codes(findings) -> list[str]:
    return [f["code"] if isinstance(f, dict) else f.code for f in findings]


# --- Submitting --------------------------------------------------------------------------------


def _check_warning(db: Session, agent: User, sub: Submission, photo: EvidencePhoto | None) -> None:
    if sub.sheet_warning_id is not None and photo is None:
        raise ResultError("A result sent despite a sheet warning must name its photo.", 422)
    try:
        sheet_warnings.check_for_result(db, agent, sub.sheet_warning_id, photo)
    except sheet_warnings.SheetWarningError as exc:
        raise ResultError(exc.message, exc.status_code) from None


def _replay(db: Session, agent: User, key: uuid.UUID, request_hash: str) -> Submitted | None:
    """The same submission sent again (bad network): return what was stored."""
    version = db.scalar(select(ResultVersion).where(ResultVersion.idempotency_key == key))
    if version is None:
        return None
    if version.submitted_by_id != agent.id or version.request_sha256 != request_hash:
        raise ResultError(
            "This submission key was already used for a different result. The app must "
            "make a new key for a new submission.",
            409,
        )
    return Submitted(version, False)


def _allowed(
    db: Session, agent: User, pu: PollingUnit, captured_at: datetime, *, now: datetime | None,
    election: Election,
) -> AssignmentMatch:
    try:
        match = assignment_at_capture(db, agent.id, pu.id, captured_at, election=election, now=now)
    except CapturedInFuture:
        raise ResultError(
            "This result's time is ahead of the server's clock. Set the phone's date and "
            "time to automatic, then call the situation room.",
            422,
        ) from None
    if match is None:
        raise ResultError(not_assigned_message(db, agent.id, pu.id, election), 403)
    return match


def _add_version(
    db: Session, *, agent: User, election: Election, pu: PollingUnit, result: Result,
    number: int, sub: Submission, figures: Figures, photo: EvidencePhoto | None,
    captured_at: datetime, match: AssignmentMatch, request_hash: str, ip: str | None,
    after_rejection: bool = False,
) -> ResultVersion:
    findings, reading = evaluate(db, election, pu, figures, sub.sn, photo, result_id=result.id)
    findings += arrival_findings(election, match, received_at=_now(),
                                 after_rejection=after_rejection,
                                 sheet_warning_id=sub.sheet_warning_id)
    status = _status(findings)
    version = ResultVersion(
        id=uuid.uuid4(),
        result_id=result.id,
        election_id=election.id,
        version_number=number,
        idempotency_key=sub.idempotency_key,
        request_sha256=request_hash,
        submitted_by_id=agent.id,
        assignment_id=match.assignment.id,
        on_ended_assignment=match.ended,
        figures=figures_json(figures),
        sn=sub.sn,
        sn_normalised=normalise_sn(sub.sn) or None,
        figures_fingerprint=figures_fingerprint(figures),
        photo_id=photo.id if photo is not None else None,
        captured_at=captured_at,
        client_submitted_at=sub.submitted_at,
        change_reason=sub.reason,
        findings=[f.as_dict() for f in findings],
        extracted_result_id=reading.id if reading is not None else None,
        status=status,
    )
    db.add(version)
    db.flush()
    # A new version takes the result off the live site until it is approved
    # and published again (spec 8.21).
    publishing.unpublish_on_change(db, result, actor_id=agent.id, because="a correction from the agent", ip=ip)
    result.current_version_id = version.id
    result.updated_at = _now()

    action = "result.submitted" if number == 1 else "result.corrected"
    audit.record(
        db, action, actor_id=agent.id, entity_type="result", entity_id=result.id, ip=ip,
        details={
            "version_id": str(version.id), "version": number, "pu_code": pu.full_code,
            "status": status.value, "findings": _codes(findings),
            "photo_id": str(photo.id) if photo is not None else None,
            "reason": sub.reason,
        },
    )
    if match.ended:
        audit.record(
            db, "result.accepted_on_ended_assignment", actor_id=agent.id, entity_type="result",
            entity_id=result.id, ip=ip,
            details={
                "version_id": str(version.id), "pu_code": pu.full_code,
                "assignment_id": str(match.assignment.id),
                "assigned_at": match.assignment.assigned_at.isoformat(),
                "ended_at": match.assignment.ended_at.isoformat(),
                "captured_at": captured_at.isoformat(),
            },
        )
    # The INEC comparison follows the agent's current version.
    inec.refresh(db, election.id, pu.id, because=action, actor_id=agent.id)
    # If the photo is still being checked or read, check again once it is
    # (the photo jobs also queue a re-check when they finish).
    if photo is not None and (photo_state(photo) == PHOTO_NOT_VERIFIED or reading is None):
        queue_recheck(db, version.id, "submitted")
    # A match with another PU's result (same S/N, photo or figures) flags
    # both: check the other one again now that this one is here.
    for code in {f.related_pu_code for f in findings if f.related_pu_code}:
        other = db.scalar(
            select(Result.current_version_id)
            .join(PollingUnit, PollingUnit.id == Result.polling_unit_id)
            .where(Result.election_id == election.id, PollingUnit.full_code == code)
        )
        if other is not None:
            queue_recheck(db, other, f"matched:{version.id}")
    return version


def submit(
    db: Session, agent: User, election: Election, sub: Submission, *,
    ip: str | None, now: datetime | None = None,
) -> Submitted:
    """Version 1 of a PU's result. Commits."""
    request_hash = _request_hash("submit", sub, None)
    replay = _replay(db, agent, sub.idempotency_key, request_hash)
    if replay:
        return replay
    pu = find_pu(db, sub.pu_code or "")
    if pu is None:
        raise ResultError("That polling unit code is not on our list.", 404)
    figures = _figures(election, sub)
    photo = _photo_for(db, agent, election, pu, sub.photo_id)
    _check_warning(db, agent, sub, photo)
    captured_at = photo.captured_at if photo is not None else sub.submitted_at
    match = _allowed(db, agent, pu, captured_at, now=now, election=election)

    if db.scalar(
        select(Result.id).where(Result.election_id == election.id, Result.polling_unit_id == pu.id)
    ):
        # The same request may have finished since the check above (a retry
        # sent while the first was still running): answer with what it stored.
        replay = _replay(db, agent, sub.idempotency_key, request_hash)
        if replay:
            return replay
        raise ResultError(
            "This polling unit already has a result. To change it, send a correction.", 409
        )
    result = Result(id=uuid.uuid4(), election_id=election.id, polling_unit_id=pu.id)
    db.add(result)
    try:
        db.flush()
        version = _add_version(
            db, agent=agent, election=election, pu=pu, result=result, number=1, sub=sub,
            figures=figures, photo=photo, captured_at=captured_at, match=match,
            request_hash=request_hash, ip=ip,
        )
        db.commit()
    except IntegrityError:
        # Sent twice at once, or another agent's result for this PU won.
        db.rollback()
        replay = _replay(db, agent, sub.idempotency_key, request_hash)
        if replay:
            return replay
        raise ResultError(
            "This polling unit already has a result. To change it, send a correction.", 409
        ) from None
    return Submitted(version, True)


def correct(
    db: Session, agent: User, election: Election, result_id: uuid.UUID, sub: Submission, *,
    ip: str | None, now: datetime | None = None,
) -> Submitted:
    """A new version of a result the agent can see. Commits."""
    request_hash = _request_hash("correct", sub, result_id)
    replay = _replay(db, agent, sub.idempotency_key, request_hash)
    if replay:
        return replay
    result = db.scalar(
        select(Result).where(Result.id == result_id, Result.election_id == election.id)
        .with_for_update()
    )
    if result is None or not agent_can_see(db, agent, result):
        raise ResultError("Result not found.", 404)
    reason = " ".join((sub.reason or "").split())
    if not reason:
        raise ResultError("Say why you are correcting the result.", 422)
    if len(reason) > MAX_REASON:
        raise ResultError(f"Keep the reason under {MAX_REASON} characters.", 422)
    sub = Submission(**{**sub.__dict__, "reason": reason})
    pu = result.polling_unit
    figures = _figures(election, sub)
    photo = _photo_for(db, agent, election, pu, sub.photo_id)
    _check_warning(db, agent, sub, photo)
    captured_at = photo.captured_at if photo is not None else sub.submitted_at
    match = _allowed(db, agent, pu, captured_at, now=now, election=election)
    number = 1 + (db.scalar(
        select(ResultVersion.version_number)
        .where(ResultVersion.result_id == result.id)
        .order_by(ResultVersion.version_number.desc())
        .limit(1)
    ) or 0)
    previous = db.scalar(select(ResultVersion.status).where(ResultVersion.id == result.current_version_id))
    try:
        version = _add_version(
            db, agent=agent, election=election, pu=pu, result=result, number=number, sub=sub,
            figures=figures, photo=photo, captured_at=captured_at, match=match,
            request_hash=request_hash, ip=ip,
            after_rejection=previous == ResultStatus.REJECTED,
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        replay = _replay(db, agent, sub.idempotency_key, request_hash)
        if replay:
            return replay
        raise
    return Submitted(version, True)


# --- The situation room's edit (review queue, spec 8.21) ---------------------------------------


EDITABLE = (ResultStatus.AWAITING_CHECK, ResultStatus.FLAGGED, ResultStatus.CHECKED)
ROOM_CORRECTED_LABEL = "Corrected by situation room"


def room_correct(
    db: Session, user: User, result_id: uuid.UUID, *, version_id: uuid.UUID, idempotency_key: uuid.UUID,
    fields: dict[str, Any], parties: dict[str, Any], sn: str | None, reason: str | None, ip: str | None,
) -> Submitted:
    """The situation room's figures for a result: a new current version by
    the staff user (source room_correction) with the reason, the same photo,
    and the checks run again (a failed check flags, never blocks, never
    changes a figure). The agent's versions, the OCR reading and the audit
    log are never changed. The result then needs approving (and publishing)
    again. Admins and super admins only (coordinators are refused). Commits."""
    from app.services import reviews as review_service
    from app.services.scope import can_see_polling_unit

    if not review_service.may_edit(user):
        raise ResultError("Only admins and super admins can edit results.", 403)
    note = " ".join((reason or "").split())
    sub = Submission(idempotency_key=idempotency_key, fields=fields, parties=parties,
                     submitted_at=_now(), sn=(sn or "").strip() or None, reason=note)
    request_hash = _request_hash("room_correct", Submission(**{**sub.__dict__, "submitted_at": datetime.min}),
                                 result_id)
    replay = db.scalar(select(ResultVersion).where(ResultVersion.idempotency_key == idempotency_key))
    if replay is not None:
        if replay.submitted_by_id != user.id or replay.request_sha256 != request_hash:
            raise ResultError("This save was already used for different figures. Reload the page.", 409)
        return Submitted(replay, False)
    result = db.scalar(select(Result).where(Result.id == result_id).with_for_update())
    if result is None or not can_see_polling_unit(user, result.polling_unit):
        raise ResultError("Result not found.", 404)
    if not note:
        raise ResultError("Give a reason for changing the figures.", 422)
    if len(note) > MAX_REASON:
        raise ResultError(f"Keep the reason under {MAX_REASON} characters.", 422)
    current = db.scalar(select(ResultVersion).where(ResultVersion.id == result.current_version_id))
    if version_id != current.id:
        raise ResultError(
            f"This result has a newer version (version {current.version_number}). Reload the page "
            "and edit the latest version.", 409)
    if current.status not in EDITABLE:
        raise ResultError("This result was rejected. An admin must reopen it before it can be edited.", 409)
    election = db.get(Election, result.election_id)
    figures = _figures(election, sub)
    if figures_json(figures) == current.figures and sub.sn == current.sn:
        raise ResultError("These are the same figures. Change a figure, or close without saving.", 422)
    pu = result.polling_unit
    photo = current.photo
    findings, reading = evaluate(db, election, pu, figures, sub.sn, photo, result_id=result.id)
    # How the agent's result arrived (late, ended assignment, after rejection)
    # and INEC differences sent to the queue still describe this result.
    kept = [f for f in current.findings if f.get("code") in KEPT_CODES]
    all_findings = [f.as_dict() for f in findings if f.code not in KEPT_CODES] + kept
    status = ResultStatus.FLAGGED if any(f["kind"] != Kind.INFO.value for f in all_findings) \
        else ResultStatus.AWAITING_CHECK
    number = 1 + (db.scalar(
        select(ResultVersion.version_number).where(ResultVersion.result_id == result.id)
        .order_by(ResultVersion.version_number.desc()).limit(1)
    ) or 0)
    now = _now()
    version = ResultVersion(
        id=uuid.uuid4(), result_id=result.id, election_id=election.id, version_number=number,
        idempotency_key=idempotency_key, request_sha256=request_hash, submitted_by_id=user.id,
        # The result still belongs to the agent's assignment; the room edited its figures.
        assignment_id=current.assignment_id, on_ended_assignment=current.on_ended_assignment,
        figures=figures_json(figures), sn=sub.sn, sn_normalised=normalise_sn(sub.sn) or None,
        figures_fingerprint=figures_fingerprint(figures), photo_id=current.photo_id,
        captured_at=current.captured_at, client_submitted_at=now, change_reason=note,
        source=VersionSource.ROOM_CORRECTION.value, findings=all_findings,
        extracted_result_id=reading.id if reading is not None else None, status=status,
    )
    db.add(version)
    db.flush()
    publishing.unpublish_on_change(db, result, actor_id=user.id, because="edited by the situation room", ip=ip)
    result.current_version_id = version.id
    result.updated_at = now
    changed = sorted(
        [k for k in figures.fields if figures.fields[k] != current.figures["fields"].get(k)]
        + [c for c in figures.parties if figures.parties[c] != current.figures["parties"].get(c)]
        + (["sn"] if sub.sn != current.sn else []))
    audit.record(
        db, "result.room_corrected", actor_id=user.id, entity_type="result", entity_id=result.id, ip=ip,
        details={
            "version_id": str(version.id), "version": number, "replaces_version": current.version_number,
            "pu_code": pu.full_code, "status_before": current.status.value, "status": status.value,
            "changed": changed, "before": {k: current.figures["fields"].get(k) for k in changed
                                           if k in current.figures["fields"]}
            | {c: current.figures["parties"].get(c) for c in changed if c in current.figures["parties"]},
            "after": {k: figures.fields[k] for k in changed if k in figures.fields}
            | {c: figures.parties[c] for c in changed if c in figures.parties},
            "findings": _codes(all_findings), "reason": note,
        },
    )
    inec.refresh(db, election.id, pu.id, because="result.room_corrected", actor_id=user.id)
    if photo is not None and (photo_state(photo) == PHOTO_NOT_VERIFIED or reading is None):
        queue_recheck(db, version.id, "room_corrected")
    for code in {f.related_pu_code for f in findings if f.related_pu_code}:
        other = db.scalar(
            select(Result.current_version_id).join(PollingUnit, PollingUnit.id == Result.polling_unit_id)
            .where(Result.election_id == election.id, PollingUnit.full_code == code))
        if other is not None:
            queue_recheck(db, other, f"matched:{version.id}")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        replay = db.scalar(select(ResultVersion).where(ResultVersion.idempotency_key == idempotency_key))
        if replay is not None and replay.submitted_by_id == user.id and replay.request_sha256 == request_hash:
            return Submitted(replay, False)
        raise ResultError("Someone else changed this result at the same moment. Reload the page.", 409) from None
    return Submitted(version, True)


# --- Who sees what ---------------------------------------------------------------------------


def agent_can_see(db: Session, agent: User, result: Result) -> bool:
    """An agent sees a result they sent a version of, or their current PU's."""
    sent = db.scalar(
        select(exists().where(
            ResultVersion.result_id == result.id, ResultVersion.submitted_by_id == agent.id
        ))
    )
    if sent:
        return True
    return bool(db.scalar(
        select(exists().where(
            AgentAssignment.agent_id == agent.id,
            AgentAssignment.polling_unit_id == result.polling_unit_id,
            AgentAssignment.ended_at.is_(None),
        ))
    ))


def _with_versions():
    return selectinload(Result.versions).selectinload(ResultVersion.submitted_by)


def agent_results(db: Session, agent: User) -> list[Result]:
    """Every election's results the agent sent, and their current PU's."""
    held = select(AgentAssignment.polling_unit_id).where(
        AgentAssignment.agent_id == agent.id, AgentAssignment.ended_at.is_(None)
    )
    sent = select(ResultVersion.result_id).where(ResultVersion.submitted_by_id == agent.id)
    return list(db.scalars(
        select(Result)
        .where(or_(Result.id.in_(sent), Result.polling_unit_id.in_(held)))
        .options(_with_versions())
        .order_by(Result.created_at)
    ))


def agent_result(db: Session, agent: User, result_id: uuid.UUID) -> Result:
    result = db.scalar(select(Result).where(Result.id == result_id).options(_with_versions()))
    if result is None or not agent_can_see(db, agent, result):
        raise ResultError("Result not found.", 404)
    return result


def staff_result(db: Session, user: User, result_id: uuid.UUID) -> Result:
    from app.services.scope import can_see_polling_unit

    result = db.scalar(select(Result).where(Result.id == result_id).options(_with_versions()))
    if result is None or not can_see_polling_unit(user, result.polling_unit):
        raise ResultError("Result not found.", 404)
    return result


# --- Re-checks (background) ----------------------------------------------------------------------


def queue_recheck(db: Session, version_id: uuid.UUID, because: str) -> None:
    jobs.enqueue(
        db, RECHECK, {"version_id": str(version_id)},
        dedupe_key=f"{RECHECK}:{version_id}:{because}",
    )


def queue_rechecks_for_photo(db: Session, photo_id: uuid.UUID, because: str) -> None:
    """The photo's checks or OCR finished: check again every version that uses it."""
    for version_id in db.scalars(select(ResultVersion.id).where(ResultVersion.photo_id == photo_id)):
        queue_recheck(db, version_id, because)


def recheck_version(db: Session, payload: dict[str, Any], ctx: Any) -> None:
    """Run the checks again with what is known now (photo verified, OCR read,
    a matching result arrived).

    Findings are replaced, except those about how the version arrived (late,
    ended assignment, after rejection), which are kept; figures never change.
    While no reviewer has acted, the status follows the findings (Awaiting
    check or Flagged). After a reviewer acted the status stays, and findings
    the re-check added are listed in new_findings_since_review (audited), so
    the review queue shows them.
    """
    try:
        version_id = uuid.UUID(str(payload["version_id"]))
    except (KeyError, ValueError):
        raise jobs.PermanentJobError("The job has no valid version_id.") from None
    version = db.scalar(select(ResultVersion).where(ResultVersion.id == version_id).with_for_update())
    if version is None:
        raise jobs.PermanentJobError("Result version not found.")
    result = version.result
    election = db.scalar(
        select(Election).where(Election.id == version.election_id)
    )
    findings, reading = evaluate(
        db, election, result.polling_unit, figures_from_json(version.figures), version.sn,
        version.photo, result_id=result.id,
    )
    kept = [f for f in version.findings if f.get("code") in KEPT_CODES]
    new_findings = [f.as_dict() for f in findings if f.code not in KEPT_CODES] + kept
    new_status = version.status
    if version.reviewed_at is None and version.status in (
        ResultStatus.AWAITING_CHECK, ResultStatus.FLAGGED
    ):
        new_status = ResultStatus.FLAGGED if any(
            f["kind"] != Kind.INFO.value for f in new_findings) else ResultStatus.AWAITING_CHECK
    reading_id = reading.id if reading is not None else None
    before_codes = {f.get("code") for f in version.findings}
    # One entry per code (OCR differences share a code, one per figure).
    after_codes = list(dict.fromkeys(f["code"] for f in new_findings if f["kind"] != Kind.INFO.value))
    since = list(version.new_findings_since_review or [])
    added = []
    if version.reviewed_at is not None:
        added = [c for c in after_codes if c not in before_codes and c not in since]
        since = [c for c in [*since, *added] if c in after_codes]
    if (new_findings, new_status, reading_id, since) == (
        version.findings, version.status, version.extracted_result_id,
        list(version.new_findings_since_review or []),
    ):
        return
    audit.record(
        db, "result.rechecked", actor_id=None, entity_type="result", entity_id=result.id,
        details={
            "version_id": str(version.id), "version": version.version_number,
            "findings_before": _codes(version.findings), "findings_after": _codes(new_findings),
            "status_before": version.status.value, "status_after": new_status.value,
        },
    )
    if added:
        audit.record(
            db, "result.new_findings_since_check", actor_id=None, entity_type="result",
            entity_id=result.id,
            details={"version_id": str(version.id), "version": version.version_number,
                     "status": version.status.value, "added": added,
                     "reviewed_at": version.reviewed_at.isoformat()},
        )
    version.findings = new_findings
    version.status = new_status
    version.extracted_result_id = reading_id
    version.new_findings_since_review = since
    version.checked_at = _now()

