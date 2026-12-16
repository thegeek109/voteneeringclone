"""Polling-unit results: agents submit and correct their own; staff read in scope.

Every figure in these responses is agent-reported, never official; each
response says so (``figures_source`` and ``notice``).
"""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import AwareDatetime, BaseModel, Field, StrictInt
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_db, require_pu_agent, require_staff
from app.api.v1.elections import require_agent_election, require_current_election, require_pu_votes
from app.services import audit
from app.services.checks import SHEET_NOT_VERIFIED_CODES
from app.models.auth import User
from app.models.election import Election
from app.models.ocr import ExtractedResult
from app.models.results import Result, ResultReview, ResultStatus, ResultVersion, ReviewAction
from app.services import results as service
from app.services import publishing
from app.services import reviews as review_service

router = APIRouter(tags=["Results"])

# No polling unit has a million voters; a larger figure is a typing slip.
Figure = Annotated[StrictInt, Field(ge=0, le=service.MAX_FIGURE)]


class _FiguresIn(BaseModel):
    election_id: uuid.UUID = Field(description="The election (form) this result is for.")
    idempotency_key: uuid.UUID = Field(
        description="Made on the phone for this submission; the same for every retry."
    )
    # The eight numbered fields by key (registered, accredited, issued,
    # unused, spoiled, rejected, valid, used).
    fields: dict[str, Figure]
    # Tracked parties by code plus OTHERS ("All other parties"), as in the
    # election's result_parties.
    parties: dict[str, Figure]
    sn: str | None = Field(None, max_length=30, description="S/N printed on the sheet.")
    photo_id: uuid.UUID | None = Field(None, description="The EC8A photo already sent.")
    submitted_at: AwareDatetime = Field(description="Phone clock when Send was pressed.")
    sheet_warning_id: uuid.UUID | None = Field(
        None, description="The phone's \"wrong sheet?\" warning the agent sent this despite: it arrives Flagged.")


class ResultIn(_FiguresIn):
    pu_code: str = Field(min_length=1, max_length=20)


class CorrectionIn(_FiguresIn):
    reason: str = Field(min_length=1, max_length=service.MAX_REASON)


class PartyFigureOut(BaseModel):
    code: str
    votes: int


class FiguresOut(BaseModel):
    fields: dict[str, int]
    # Screen order: tracked parties in ballot order, then OTHERS.
    parties: list[PartyFigureOut]


class FindingOut(BaseModel):
    code: str
    kind: str
    fields: list[str]
    message: str
    details: dict
    related_pu_code: str | None


class VersionOut(BaseModel):
    id: uuid.UUID
    version_number: int
    status: str
    status_label: str
    figures_source: str = service.AGENT_REPORTED
    figures: FiguresOut
    sn: str | None
    photo_id: uuid.UUID | None
    ocr_reading_id: uuid.UUID | None
    findings: list[FindingOut]
    submitted_by: str
    submitted_at: datetime  # phone clock
    received_at: datetime  # server clock
    change_reason: str | None
    on_ended_assignment: bool
    # "agent" or "room_correction" (then submitted_by is the staff user and
    # change_reason their reason); source_label says it in words.
    source: str = "agent"
    source_label: str = "Sent by the agent"

    @classmethod
    def of(cls, v: ResultVersion) -> "VersionOut":
        f = v.figures
        return cls(
            id=v.id,
            version_number=v.version_number,
            status=v.status.value,
            status_label=service.STATUS_LABELS[v.status],
            figures=FiguresOut(
                fields=f["fields"],
                parties=[PartyFigureOut(code=c, votes=f["parties"][c]) for c in f["party_order"]],
            ),
            sn=v.sn,
            photo_id=v.photo_id,
            ocr_reading_id=v.extracted_result_id,
            findings=[FindingOut(**x) for x in v.findings],
            submitted_by=v.submitted_by.full_name,
            submitted_at=v.client_submitted_at,
            received_at=v.received_at,
            change_reason=v.change_reason,
            on_ended_assignment=v.on_ended_assignment,
            source=v.source,
            source_label=service.ROOM_CORRECTED_LABEL if v.source == "room_correction" else "Sent by the agent",
        )


class ResultOut(BaseModel):
    id: uuid.UUID
    election_id: uuid.UUID
    pu_code: str
    pu_name: str
    # The latest version's status.
    status: str
    status_label: str
    figures_source: str = service.AGENT_REPORTED
    notice: str = service.AGENT_REPORTED_NOTICE
    current_version: VersionOut
    # Every version, oldest first. Earlier versions are never changed.
    versions: list[VersionOut]

    @classmethod
    def of(cls, result: Result) -> "ResultOut":
        versions = [VersionOut.of(v) for v in result.versions]
        current = next(v for v in versions if v.id == result.current_version_id)
        return cls(
            id=result.id,
            election_id=result.election_id,
            pu_code=result.polling_unit.full_code,
            pu_name=result.polling_unit.name,
            status=current.status,
            status_label=current.status_label,
            current_version=current,
            versions=versions,
        )


class SubmittedOut(BaseModel):
    result_id: uuid.UUID
    version: VersionOut
    figures_source: str = service.AGENT_REPORTED
    notice: str = service.AGENT_REPORTED_NOTICE


def _fail(exc: service.ResultError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


def _submission(body: _FiguresIn, **extra) -> service.Submission:
    return service.Submission(
        idempotency_key=body.idempotency_key, fields=dict(body.fields),
        parties=dict(body.parties), submitted_at=body.submitted_at, sn=body.sn,
        photo_id=body.photo_id, sheet_warning_id=body.sheet_warning_id, **extra,
    )


def _submission_election(db: Session, body: _FiguresIn):
    # From the election date on. After submissions_close_at it is still
    # stored, with a "sent after the deadline" finding for a person.
    return require_agent_election(db, body.election_id)


def _submitted(result: service.Submitted, response: Response) -> SubmittedOut:
    if not result.created:
        response.status_code = status.HTTP_200_OK
    return SubmittedOut(result_id=result.version.result_id, version=VersionOut.of(result.version))


# --- Agent ------------------------------------------------------------------------


@router.post("/me/results", response_model=SubmittedOut, status_code=status.HTTP_201_CREATED)
def submit_result(
    body: ResultIn, request: Request, response: Response,
    user: User = Depends(require_pu_agent), db: Session = Depends(get_db),
):
    """Send the confirmed figures for the agent's polling unit (version 1).
    Repeating the same request returns the same version (200)."""
    election = _submission_election(db, body)
    require_pu_votes(db, election, body.pu_code.strip())
    sub = _submission(body, pu_code=body.pu_code.strip())
    try:
        result = service.submit(db, user, election, sub, ip=client_ip(request))
    except service.ResultError as exc:
        raise _fail(exc) from None
    return _submitted(result, response)


@router.post(
    "/me/results/{result_id}/corrections", response_model=SubmittedOut,
    status_code=status.HTTP_201_CREATED,
)
def correct_result(
    result_id: uuid.UUID, body: CorrectionIn, request: Request, response: Response,
    user: User = Depends(require_pu_agent), db: Session = Depends(get_db),
):
    """Send corrected figures: adds a new version, keeps every earlier one."""
    election = _submission_election(db, body)
    sub = _submission(body, reason=body.reason)
    try:
        result = service.correct(db, user, election, result_id, sub, ip=client_ip(request))
    except service.ResultError as exc:
        raise _fail(exc) from None
    return _submitted(result, response)


@router.get("/me/results", response_model=list[ResultOut])
def my_results(user: User = Depends(require_pu_agent), db: Session = Depends(get_db)):
    """Results the agent sent, and their current polling unit's, for every
    election (each says its election_id)."""
    return [ResultOut.of(r) for r in service.agent_results(db, user)]


@router.get("/me/results/{result_id}", response_model=ResultOut)
def my_result(
    result_id: uuid.UUID, user: User = Depends(require_pu_agent), db: Session = Depends(get_db)
):
    try:
        return ResultOut.of(service.agent_result(db, user, result_id))
    except service.ResultError as exc:
        raise _fail(exc) from None


# --- Staff ------------------------------------------------------------------------

OCR_LABEL = "Read by the system from the photo. Not checked by a person; never used as the agent's figures."


class OcrPartyOut(BaseModel):
    code: str
    votes: int | None  # None: the system could not read it


class OcrOut(BaseModel):
    """What OCR read from the photo. Kept apart from the agent's figures."""

    id: uuid.UUID
    source: str = "ocr"
    label: str = OCR_LABEL
    model: str
    model_version: str
    read_at: datetime
    fields: dict[str, int | None]
    parties: list[OcrPartyOut]
    table_total: int | None
    sn: str | None
    pu_code: str | None
    # Keys the system was unsure of: field keys ("accredited") or "party:PDP".
    unsure: list[str]

    @classmethod
    def of(cls, er: ExtractedResult) -> "OcrOut":
        figures = er.figures or {}
        parties = figures.get("parties") or {}
        order = figures.get("party_order") or list(parties)
        return cls(
            id=er.id, model=er.model, model_version=er.model_version, read_at=er.created_at,
            fields=dict(figures.get("fields") or {}),
            parties=[OcrPartyOut(code=c, votes=parties.get(c)) for c in order],
            table_total=er.table_total, sn=er.sn, pu_code=er.pu_code, unsure=list(er.unsure or []),
        )


class ReviewOut(BaseModel):
    id: uuid.UUID
    version_id: uuid.UUID
    version_number: int
    action: str
    action_label: str
    finding_code: str | None
    note: str | None
    status_before: str
    status_after: str
    by: str
    by_role: str
    at: datetime

    @classmethod
    def of(cls, r: ResultReview, numbers: dict[uuid.UUID, int]) -> "ReviewOut":
        return cls(
            id=r.id, version_id=r.version_id, version_number=numbers.get(r.version_id, 0),
            action=r.action.value, action_label=review_service.ACTION_LABELS[r.action],
            finding_code=r.finding_code, note=r.note, status_before=r.status_before,
            status_after=r.status_after, by=r.actor.full_name, by_role=r.actor.role.value,
            at=r.created_at,
        )


class FindingDecisionOut(BaseModel):
    decision: str  # fine | escalate
    label: str
    note: str | None
    by: str
    at: datetime


class StaffFindingOut(FindingOut):
    needs_human: bool
    decision: FindingDecisionOut | None


class AuditEntryOut(BaseModel):
    at: datetime
    action: str
    by: str  # "System" for background jobs
    details: dict[str, Any]


class ActionsOut(BaseModel):
    check: bool
    reject: bool
    reopen: bool
    review_findings: bool
    # Edit the figures (room correction): awaiting, flagged or approved.
    edit: bool = False
    # Publish on the live site (approved, not published) / take it off.
    publish: bool = False
    unpublish: bool = False


class PublishedStateOut(BaseModel):
    published: bool
    # The last publish (who, when), also while unpublished since.
    published_at: datetime | None
    published_by: str | None
    label: str


class AreaRefOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str


class StaffResultOut(ResultOut):
    ward: AreaRefOut
    lga: AreaRefOut
    registered_voters_held: int | None
    # The current version's flags, each with the latest reviewer decision.
    current_findings: list[StaffFindingOut]
    # OCR reading the current version's checks used (None: not read yet).
    ocr: OcrOut | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    # Findings a re-check added after the reviewer acted; the status stayed.
    new_findings_since_check: list[str]
    reviews: list[ReviewOut]
    audit: list[AuditEntryOut]
    can: ActionsOut
    live: PublishedStateOut | None = None


def _decision(r: ResultReview | None) -> FindingDecisionOut | None:
    if r is None:
        return None
    return FindingDecisionOut(
        decision="fine" if r.action == ReviewAction.FINDING_FINE else "escalate",
        label=review_service.ACTION_LABELS[r.action], note=r.note, by=r.actor.full_name,
        at=r.created_at,
    )


def staff_detail(db: Session, user: User, result: Result) -> StaffResultOut:
    base = ResultOut.of(result)
    current = next(v for v in result.versions if v.id == result.current_version_id)
    reviews = review_service.reviews_of(db, result.id)
    numbers = {v.id: v.version_number for v in result.versions}
    decisions = review_service.finding_decisions(reviews, current.id)
    pu = result.polling_unit
    reviewer = db.get(User, current.reviewed_by_id) if current.reviewed_by_id else None
    return StaffResultOut(
        **base.model_dump(),
        ward=AreaRefOut(id=pu.ward.id, code=pu.ward.code, name=pu.ward.name),
        lga=AreaRefOut(id=pu.ward.lga.id, code=pu.ward.lga.code, name=pu.ward.lga.name),
        registered_voters_held=pu.registered_voters,
        current_findings=[
            StaffFindingOut(**f, needs_human=f["kind"] != "info", decision=_decision(decisions.get(f["code"])))
            for f in current.findings
        ],
        ocr=OcrOut.of(current.extracted_result) if current.extracted_result is not None else None,
        reviewed_by=reviewer.full_name if reviewer else None,
        reviewed_at=current.reviewed_at,
        new_findings_since_check=list(current.new_findings_since_review or []),
        reviews=[ReviewOut.of(r, numbers) for r in reviews],
        audit=[
            AuditEntryOut(at=a.created_at, action=a.action, by=u.full_name if u else "System",
                          details=a.details)
            for a, u in review_service.audit_trail(db, result)
        ],
        can=ActionsOut(**review_service.allowed_actions(user, current),
                       **publishing.allowed(user, result, current)),
        live=_live_state(db, result, current),
    )


def _live_state(db: Session, result: Result, current: ResultVersion) -> PublishedStateOut:
    on = publishing.is_published(result, current)
    by = db.get(User, result.published_by_id) if result.published_by_id else None
    if on:
        label = "Published on the live site"
    elif current.status == ResultStatus.CHECKED:
        label = "Approved, not published"
    else:
        label = "Not published: approve it first"
    return PublishedStateOut(published=on, published_at=result.published_at if result.published_by_id else None,
                             published_by=by.full_name if by else None, label=label)


def _review_fail(exc: review_service.ReviewError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


@router.get("/results/{result_id}", response_model=StaffResultOut)
def staff_result(
    result_id: uuid.UUID, request: Request,
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """One result with every version, the OCR reading, reviews and the audit
    trail, within the reader's LGA or ward."""
    try:
        result = service.staff_result(db, user, result_id)
    except service.ResultError as exc:
        raise _fail(exc) from None
    out = staff_detail(db, user, result)
    # Who read it: the page shows the agent's phone and the photo.
    audit.record(db, "result.viewed", actor_id=user.id, entity_type="result",
                 entity_id=result.id, ip=client_ip(request),
                 details={"pu_code": result.polling_unit.full_code})
    db.commit()
    return out


class ReviewIn(BaseModel):
    action: Literal["checked", "rejected", "reopen"]
    version_id: uuid.UUID = Field(description="The version on screen; refused (409) if newer exists.")
    reason: str | None = Field(None, max_length=2000, description="Required to reject or reopen.")


class ReviewedOut(BaseModel):
    review: ReviewOut
    result: StaffResultOut


@router.post("/results/{result_id}/review", response_model=ReviewedOut, status_code=status.HTTP_201_CREATED)
def review_result(
    result_id: uuid.UUID, body: ReviewIn, request: Request, response: Response,
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """Mark Checked, Rejected (admins) or reopen (admins). Never changes a
    figure. Repeating the same action on the same version returns the first (200)."""
    try:
        done = review_service.review(
            db, user, result_id, ReviewAction(body.action), reason=body.reason,
            version_id=body.version_id, ip=client_ip(request),
        )
    except review_service.ReviewError as exc:
        db.rollback()
        raise _review_fail(exc) from None
    if not done.created:
        response.status_code = status.HTTP_200_OK
    return _reviewed(db, user, result_id, done)


class FindingReviewIn(BaseModel):
    decision: Literal["fine", "escalate"]
    note: str | None = Field(None, max_length=2000, description="Required to escalate.")
    version_id: uuid.UUID | None = Field(None, description="The version on screen, if known.")


@router.post(
    "/results/{result_id}/findings/{code}/review", response_model=ReviewedOut,
    status_code=status.HTTP_201_CREATED,
)
def review_finding(
    result_id: uuid.UUID, code: str, body: FindingReviewIn, request: Request, response: Response,
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """"Looked at, fine" or "Escalate" on one flag of the latest version."""
    try:
        done = review_service.review_finding(
            db, user, result_id, code, body.decision, note=body.note,
            version_id=body.version_id, ip=client_ip(request),
        )
    except review_service.ReviewError as exc:
        db.rollback()
        raise _review_fail(exc) from None
    if not done.created:
        response.status_code = status.HTTP_200_OK
    return _reviewed(db, user, result_id, done)


def _reviewed(db: Session, user: User, result_id: uuid.UUID, done) -> ReviewedOut:
    db.expire_all()
    result = service.staff_result(db, user, result_id)
    numbers = {v.id: v.version_number for v in result.versions}
    review = db.get(ResultReview, done.review.id)
    return ReviewedOut(review=ReviewOut.of(review, numbers), result=staff_detail(db, user, result))


# --- The room's edit and publishing (spec 8.21) -------------------------------------


class RoomCorrectionIn(BaseModel):
    version_id: uuid.UUID = Field(description="The version on screen; refused (409) if newer exists.")
    idempotency_key: uuid.UUID = Field(description="Made when the edit screen opens; the same for every retry.")
    fields: dict[str, Figure]
    parties: dict[str, Figure]
    sn: str | None = Field(None, max_length=30)
    reason: str = Field(min_length=1, max_length=service.MAX_REASON)


@router.post("/results/{result_id}/room-correction", response_model=StaffResultOut,
             status_code=status.HTTP_201_CREATED)
def room_correction(
    result_id: uuid.UUID, body: RoomCorrectionIn, request: Request, response: Response,
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """Save the room's figures as a new current version (reason required).
    The checks run again; the result needs approving again and is off the
    live site until published again. The agent's versions are kept."""
    try:
        done = service.room_correct(
            db, user, result_id, version_id=body.version_id, idempotency_key=body.idempotency_key,
            fields=dict(body.fields), parties=dict(body.parties), sn=body.sn, reason=body.reason,
            ip=client_ip(request),
        )
    except service.ResultError as exc:
        db.rollback()
        raise _fail(exc) from None
    if not done.created:
        response.status_code = status.HTTP_200_OK
    db.expire_all()
    return staff_detail(db, user, service.staff_result(db, user, result_id))


class PublishIn(BaseModel):
    version_id: uuid.UUID | None = Field(None, description="The approved version on screen.")


def _publish_fail(exc: publishing.PublishError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


@router.post("/results/{result_id}/publish", response_model=StaffResultOut)
def publish_result(
    result_id: uuid.UUID, body: PublishIn, request: Request,
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """Show this approved result on the public live site (admins)."""
    try:
        publishing.publish(db, user, result_id, version_id=body.version_id, ip=client_ip(request))
    except publishing.PublishError as exc:
        db.rollback()
        raise _publish_fail(exc) from None
    db.expire_all()
    return staff_detail(db, user, service.staff_result(db, user, result_id))


@router.post("/results/{result_id}/unpublish", response_model=StaffResultOut)
def unpublish_result(
    result_id: uuid.UUID, request: Request,
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """Take this result off the public live site (admins)."""
    try:
        publishing.unpublish(db, user, result_id, ip=client_ip(request))
    except publishing.PublishError as exc:
        db.rollback()
        raise _publish_fail(exc) from None
    db.expire_all()
    return staff_detail(db, user, service.staff_result(db, user, result_id))


class AreaPublishOut(BaseModel):
    election_id: uuid.UUID
    area_level: str
    area_id: uuid.UUID
    area_name: str
    approved: int
    unpublished: int
    published_now: int


class AreaPublishIn(BaseModel):
    election_id: uuid.UUID
    area_level: Literal["ward", "lga"]
    area_id: uuid.UUID


def _area_out(election: Election, a: publishing.AreaPublish) -> AreaPublishOut:
    return AreaPublishOut(election_id=election.id, area_level=a.area_level, area_id=a.area_id,
                          area_name=a.area_name, approved=a.approved, unpublished=a.unpublished,
                          published_now=a.published_now)


@router.get("/results-publishing/area", response_model=AreaPublishOut)
def area_publish_preview(
    election_id: uuid.UUID = Query(alias="election"), area_level: Literal["ward", "lga"] = Query(alias="level"),
    area_id: uuid.UUID = Query(alias="area"),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """How many approved results "Publish all approved here" would publish."""
    election = db.get(Election, election_id)
    if election is None:
        raise HTTPException(404, "Election not found")
    try:
        return _area_out(election, publishing.area_preview(db, user, election, area_level, area_id))
    except publishing.PublishError as exc:
        raise _publish_fail(exc) from None


@router.post("/results-publishing/area", response_model=AreaPublishOut)
def area_publish(
    body: AreaPublishIn, request: Request,
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """Publish every approved, unpublished result in the ward or LGA (one audit row)."""
    election = db.get(Election, body.election_id)
    if election is None:
        raise HTTPException(404, "Election not found")
    try:
        return _area_out(election, publishing.publish_area(
            db, user, election, body.area_level, body.area_id, ip=client_ip(request)))
    except publishing.PublishError as exc:
        db.rollback()
        raise _publish_fail(exc) from None


# --- Review queue -------------------------------------------------------------------


class QueueFlagOut(BaseModel):
    code: str
    kind: str
    message: str
    decision: str | None  # fine | escalate | None


class QueueItemOut(BaseModel):
    result_id: uuid.UUID
    version_id: uuid.UUID
    version_number: int
    pu_code: str
    pu_name: str
    ward: str
    lga: str
    agent: str
    status: str
    status_label: str
    received_at: datetime
    red_flags: int
    # Every finding that needs a human, red flags first.
    flags: list[QueueFlagOut]
    # Findings a re-check added after the reviewer acted (status unchanged).
    new_findings_since_check: list[str]
    # Notes that the sheet's header could not be checked ("Sheet not verified").
    sheet_notes: list[QueueFlagOut] = []
    figures_source: str = service.AGENT_REPORTED


class QueueOut(BaseModel):
    election_id: uuid.UUID
    total: int
    page: int
    page_size: int
    # In the reader's scope, before the status / red-flag filters.
    counts: dict[str, int]
    items: list[QueueItemOut]
    notice: str = service.AGENT_REPORTED_NOTICE


_KIND_ORDER = {"red_flag": 0, "check_failed": 1, "ocr_difference": 2}


@router.get("/results", response_model=QueueOut)
def results_queue(
    election_id: uuid.UUID | None = Query(None, alias="election"),
    status_filter: str | None = Query(
        None, alias="status",
        description="Comma-separated: awaiting_check, flagged, checked, rejected. Omit for all.",
    ),
    red_flags: bool = Query(False, description="Only results with a legal red flag."),
    new_since_check: bool = Query(
        False, description="Only reviewed results a re-check has added findings to since."),
    sheet_not_verified: bool = Query(
        False, description="Only results whose sheet header could not be checked (a note)."),
    lga: uuid.UUID | None = Query(None), ward: uuid.UUID | None = Query(None),
    page: int = Query(1, ge=1), page_size: int = Query(review_service.DEFAULT_PAGE_SIZE, ge=1,
                                                       le=review_service.MAX_PAGE_SIZE),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """Results in the reader's scope, oldest first, with each one's flags."""
    election = db.get(Election, election_id) if election_id else require_current_election(db)
    if election is None:
        raise HTTPException(404, "Election not found")
    statuses = None
    if status_filter:
        try:
            statuses = [ResultStatus(s.strip()) for s in status_filter.split(",") if s.strip()]
        except ValueError:
            raise HTTPException(
                422, "status must be awaiting_check, flagged, checked or rejected."
            ) from None
    data = review_service.queue(
        db, user, election, statuses=statuses, red_flags=red_flags,
        new_since_check=new_since_check, sheet_not_verified=sheet_not_verified,
        lga_id=lga, ward_id=ward,
        page=page, page_size=page_size,
    )
    items = []
    for row in data.rows:
        v = row.version
        flags = sorted(
            (f for f in v.findings if f["kind"] != "info"),
            key=lambda f: _KIND_ORDER.get(f["kind"], 9),
        )
        items.append(QueueItemOut(
            result_id=row.result.id, version_id=v.id, version_number=v.version_number,
            pu_code=row.pu.full_code, pu_name=row.pu.name, ward=row.ward.name, lga=row.lga.name,
            agent=row.agent_name, status=v.status.value, status_label=service.STATUS_LABELS[v.status],
            received_at=v.received_at,
            red_flags=sum(1 for f in flags if f["kind"] == "red_flag"),
            flags=[QueueFlagOut(
                code=f["code"], kind=f["kind"], message=f["message"],
                decision=("fine" if d.action == ReviewAction.FINDING_FINE else "escalate")
                if (d := row.decisions.get(f["code"])) else None,
            ) for f in flags],
            new_findings_since_check=list(v.new_findings_since_review or []),
            sheet_notes=[QueueFlagOut(code=f["code"], kind=f["kind"], message=f["message"], decision=None)
                         for f in v.findings if f["code"] in SHEET_NOT_VERIFIED_CODES],
        ))
    return QueueOut(election_id=election.id, total=data.total, page=data.page,
                    page_size=data.page_size, counts=data.counts, items=items)
