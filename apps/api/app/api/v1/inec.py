"""INEC comparison, escalations and evidence packs.

Figures are agent-reported or read from INEC's IReV images; neither is an
official declared result. Scope is enforced on every request: coordinators
see their LGA or ward; admins, super admins and the legal team the whole
state. A polling unit outside someone's scope is "not found".
"""

import csv
import io
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import client_ip, get_db, not_found, require_room
from app.api.v1.elections import require_current_election
from app.models.auth import User
from app.models.election import Election
from app.models.evidence import EvidencePhoto
from app.models.geography import PollingUnit, Ward
from app.models.inec import (
    Escalation,
    EscalationStatus,
    EscalationUrgency,
    InecComparison,
    IrevDocument,
    IrevReadingSource,
)
from app.models.results import ResultVersion
from app.services import audit, inec, inec_views, irev, test_elections
from app.services import escalations as esc_service
from app.services.agents import find_pu
from app.services.escalations import OPEN, STATUS_LABELS as ESC_LABELS, URGENCY_LABELS
from app.services.irev import IrevError, ReadingIn, may_act, may_view
from app.services.scope import polling_unit_clause
from app.services.storage import StorageAdapter, get_storage

router = APIRouter(tags=["INEC comparison"])


def storage() -> StorageAdapter:
    return get_storage()


def _fail(exc: IrevError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


def _election(db: Session, election_id: uuid.UUID | None) -> Election:
    if election_id is None:
        return require_current_election(db)
    election = db.get(Election, election_id)
    if election is None:
        raise not_found("Election not found.")
    return election


def _pu(db: Session, user: User, code: str) -> PollingUnit:
    pu = find_pu(db, code)
    if pu is None or not may_view(user, pu):
        raise not_found("Polling unit not found.")
    return pu


# --- Shapes ---------------------------------------------------------------------------


class ElectionRefOut(BaseModel):
    id: uuid.UUID
    name: str
    date: str


class PuRefOut(BaseModel):
    code: str
    name: str
    ward_name: str
    lga_name: str


class EscalationRefOut(BaseModel):
    id: uuid.UUID
    case: str
    urgency: str
    urgency_label: str
    status: str
    status_label: str


class PartyPairOut(BaseModel):
    agent: int | None
    irev: int | None


class ComparisonRowOut(BaseModel):
    polling_unit: PuRefOut
    status: str
    status_label: str
    explained: bool
    escalation: EscalationRefOut | None
    summary: str
    differing_lines: int
    max_difference: int
    parties: dict[str, PartyPairOut]
    is_test_data: bool
    status_changed_at: datetime


class PartyTotalOut(BaseModel):
    code: str
    label: str
    agent: int
    irev: int


class TotalsOut(BaseModel):
    units: int  # polling units in these totals, each counted once
    parties: list[PartyTotalOut]


class ComparisonListOut(BaseModel):
    election: ElectionRefOut
    show: str
    counts: dict[str, int]
    coverage: dict[str, int]
    totals: TotalsOut
    items: list[ComparisonRowOut]
    total: int
    page: int
    page_size: int
    test_data: bool
    notice: str = inec.NOTICE
    test_data_notice: str = inec.TEST_DATA_NOTICE


def _esc_ref(e: Escalation | None) -> EscalationRefOut | None:
    if e is None:
        return None
    return EscalationRefOut(id=e.id, case=e.case_ref, urgency=e.urgency.value,
                            urgency_label=URGENCY_LABELS[e.urgency], status=e.status.value,
                            status_label=ESC_LABELS[e.status])


def _pu_ref(pu: PollingUnit) -> PuRefOut:
    return PuRefOut(code=pu.full_code, name=pu.name, ward_name=pu.ward.name, lga_name=pu.ward.lga.name)


def _election_ref(e: Election) -> ElectionRefOut:
    return ElectionRefOut(id=e.id, name=e.name, date=e.election_date.isoformat())


Show = Literal["attention", "leader_changes", "differs", "irev_unclear", "reading_irev", "not_on_irev",
               "no_agent_result", "match", "explained", "escalated", "all"]


@router.get("/inec/comparisons", response_model=ComparisonListOut)
def list_comparisons(
    election_id: uuid.UUID | None = Query(None, alias="election"),
    show: Show = "attention",
    lga: uuid.UUID | None = None, ward: uuid.UUID | None = None,
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=500),
    user: User = Depends(require_room), db: Session = Depends(get_db),
):
    """Every compared polling unit in scope, what most needs a person first
    (leader changes, then the biggest difference). Counts for each filter,
    coverage, and party totals from units where both sides were read."""
    election = _election(db, election_id)
    view = inec_views.list_view(db, user, election, show=show, lga_id=lga, ward_id=ward,
                                page=page, page_size=page_size)
    return ComparisonListOut(
        election=_election_ref(election), show=show, counts=view.counts, coverage=view.coverage,
        totals=TotalsOut(units=view.totals_units, parties=[PartyTotalOut(**t) for t in view.totals]),
        items=[ComparisonRowOut(
            polling_unit=_pu_ref(r.polling_unit), status=r.status.value,
            status_label=inec.STATUS_LABELS[r.status], explained=r.explanation_id is not None,
            escalation=_esc_ref(view.escalations.get(r.polling_unit_id)), summary=r.summary,
            differing_lines=r.differing_lines, max_difference=r.max_difference,
            parties={k: PartyPairOut(**v) for k, v in inec_views.party_pairs(r).items()},
            is_test_data=r.is_test_data, status_changed_at=r.status_changed_at,
        ) for r in view.rows],
        total=view.total_rows, page=page, page_size=page_size, test_data=view.test_data,
    )


@router.get("/inec/differences.csv")
def differences_csv(
    request: Request, election_id: uuid.UUID | None = Query(None, alias="election"),
    user: User = Depends(require_room), db: Session = Depends(get_db),
):
    """Every unit that needs a person, or is explained or escalated, one row
    per differing line. Audited."""
    election = _election(db, election_id)
    rows = db.scalars(
        inec_views._scoped(user, election.id)
        .where(InecComparison.status.in_(inec.COMPARED_STATUSES),
               InecComparison.status != inec.ComparisonStatus.MATCH)
        .options(selectinload(InecComparison.polling_unit).selectinload(PollingUnit.ward)
                 .selectinload(Ward.lga))
        .order_by(PollingUnit.full_code)
    ).all()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["PU code", "Polling unit", "LGA", "Ward", "Status", "Explained", "Line",
                "Agent-reported", "INEC IReV (read)", "IReV - agent", "Test data"])
    for r in rows:
        pu = r.polling_unit
        for ln in r.lines:
            if not (ln["differs"] or ln["missing"] or ln["unsure"]):
                continue
            w.writerow([pu.full_code, pu.name, pu.ward.lga.name, pu.ward.name,
                        inec.STATUS_LABELS[r.status], "yes" if r.explanation_id else "no", ln["label"],
                        ln["agent"] if ln["agent"] is not None else "",
                        ln["irev"] if ln["irev"] is not None else "",
                        ln["difference"] if ln["difference"] is not None else "",
                        "yes" if r.is_test_data else "no"])
    audit.record(db, "inec.differences_exported", actor_id=user.id, ip=client_ip(request),
                 details={"election_id": str(election.id), "units": len(rows)})
    db.commit()
    heading = "".join(f"{line}\n" for line in (test_elections.export_heading(election) or []))
    filename = test_elections.export_name(election, f"inec-differences-{election.election_date}.csv")
    return Response(
        "﻿" + heading + inec.NOTICE + "\n" + out.getvalue(), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"',
                 "Cache-Control": "no-store"},
    )


# --- One polling unit -----------------------------------------------------------------


class LineOut(BaseModel):
    kind: str
    key: str
    label: str
    number: int | None
    agent: int | str | None
    irev: int | str | None
    differs: bool
    difference: int | None
    missing: bool
    unsure: bool
    # Typed by hand and marked "can't read" (left blank on purpose).
    cant_read: bool = False


class AgentSideOut(BaseModel):
    version_number: int
    received_at: datetime
    photo_id: uuid.UUID | None
    photo_sha256: str | None
    photo_received_at: datetime | None
    # Staff in scope; the legal team gets the name on an escalated unit only.
    agent_name: str | None
    # Staff only. Never sent to the legal team: the key is left out (None).
    agent_phone: str | None = Field(None, exclude_if=lambda v: v is None)


class DocumentOut(BaseModel):
    id: uuid.UUID
    source_url: str
    inec_uploaded_at: datetime | None
    found_at: datetime
    sha256: str
    content_type: str
    status: str
    is_test_data: bool


class ReadingOut(BaseModel):
    id: uuid.UUID
    number: int
    source: str
    by: str  # the model, or the person who typed it
    at: datetime
    unsure: list[str]
    note: str | None
    is_test_data: bool


class ExplanationOut(BaseModel):
    reason: str
    by: str
    at: datetime


class EventOut(BaseModel):
    at: datetime
    kind: str
    text: str


class CanOut(BaseModel):
    act: bool  # read again, type figures, explain, escalate
    change_escalations: bool


class PuComparisonOut(BaseModel):
    election: ElectionRefOut
    polling_unit: PuRefOut
    status: str | None
    status_label: str
    summary: str
    lines: list[LineOut]
    # Every line in EC8A order with nothing filled in: the "type figures" form.
    form_lines: list[LineOut]
    differing_lines: int
    leader_agent: list[str]
    leader_irev: list[str]
    explained: ExplanationOut | None
    escalations: list[EscalationRefOut]
    agent: AgentSideOut | None
    document: DocumentOut | None
    earlier_documents: int
    reading: ReadingOut | None
    read_pending: bool
    timeline: list[EventOut]
    can: CanOut
    is_test_data: bool
    notice: str = inec.NOTICE
    test_data_notice: str = inec.TEST_DATA_NOTICE


def _escalated(db: Session, election_id: uuid.UUID, pu_id: uuid.UUID) -> bool:
    """The unit has been escalated to the legal team (open or closed)."""
    return db.scalar(select(func.count()).select_from(Escalation).where(
        Escalation.election_id == election_id, Escalation.polling_unit_id == pu_id)) > 0


def _detail(db: Session, user: User, election: Election, pu: PollingUnit) -> PuComparisonOut:
    row = db.scalar(select(InecComparison).where(InecComparison.election_id == election.id,
                                                 InecComparison.polling_unit_id == pu.id))
    version = db.get(ResultVersion, row.result_version_id) if row and row.result_version_id else None
    agent = None
    if version is not None:
        photo = db.get(EvidencePhoto, version.photo_id) if version.photo_id else None
        # Staff in scope see who sent it; the legal team the name only, on an
        # escalated unit. Phone numbers go to staff only (they call agents).
        named = user.is_staff or (user.is_legal and _escalated(db, election.id, pu.id))
        sender = version.submitted_by
        agent = AgentSideOut(
            version_number=version.version_number, received_at=version.received_at,
            photo_id=photo.id if photo else None, photo_sha256=photo.sha256 if photo else None,
            photo_received_at=photo.stored_at if photo else None,
            agent_name=sender.full_name if named else None,
            agent_phone=sender.phone if user.is_staff else None,
        )
    document = inec.latest_document(db, election.id, pu.id)
    reading = inec.latest_reading(db, document.id) if document else None
    earlier = db.scalar(select(func.count()).select_from(IrevDocument).where(
        IrevDocument.election_id == election.id, IrevDocument.polling_unit_id == pu.id)) or 0
    pending = False
    if document is not None:
        from app.models.jobs import Job, JobStatus

        pending = bool(db.scalar(select(func.count()).select_from(Job).where(
            Job.kind == irev.READ, Job.payload["document_id"].astext == str(document.id),
            Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]))))
    escalations = db.scalars(select(Escalation).where(
        Escalation.election_id == election.id, Escalation.polling_unit_id == pu.id)
        .order_by(Escalation.case_number.desc())).all()
    explanation = row.explanation if row is not None else None
    return PuComparisonOut(
        election=_election_ref(election), polling_unit=_pu_ref(pu),
        status=row.status.value if row else None,
        status_label=inec.STATUS_LABELS[row.status] if row else "Nothing to compare",
        summary=row.summary if row else "No agent result and nothing on IReV for this unit.",
        lines=[LineOut(**ln) for ln in (row.lines if row else [])],
        form_lines=[LineOut(**ln) for ln in inec.form_lines(irev._parties(election))],
        differing_lines=row.differing_lines if row else 0,
        leader_agent=row.leader_agent if row else [], leader_irev=row.leader_irev if row else [],
        explained=ExplanationOut(reason=explanation.reason, by=explanation.actor.full_name,
                                 at=explanation.created_at) if explanation else None,
        escalations=[_esc_ref(e) for e in escalations],
        agent=agent,
        document=DocumentOut(
            id=document.id, source_url=document.source_url, inec_uploaded_at=document.inec_uploaded_at,
            found_at=document.found_at, sha256=document.sha256, content_type=document.content_type,
            status=document.status.value, is_test_data=document.is_test_data,
        ) if document else None,
        earlier_documents=max(earlier - 1, 0),
        reading=ReadingOut(
            id=reading.id, number=reading.reading_number, source=reading.source.value,
            by=(reading.typed_by.full_name if reading.source == IrevReadingSource.TYPED and reading.typed_by
                else reading.model or "OCR"),
            at=reading.created_at, unsure=list(reading.unsure or []), note=reading.note,
            is_test_data=reading.is_test_data,
        ) if reading else None,
        read_pending=pending,
        timeline=[EventOut(at=e.at, kind=e.kind, text=e.text)
                  for e in inec_views.timeline(db, election.id, pu.id)],
        can=CanOut(act=may_act(user, pu), change_escalations=esc_service.may_change_status(user)),
        is_test_data=bool(document and document.is_test_data),
    )


@router.get("/inec/polling-units/{code}", response_model=PuComparisonOut)
def pu_comparison(
    code: str, request: Request, election_id: uuid.UUID | None = Query(None, alias="election"),
    user: User = Depends(require_room), db: Session = Depends(get_db),
):
    """One unit side by side: every line, both images, what happened. Audited."""
    election = _election(db, election_id)
    pu = _pu(db, user, code)
    out = _detail(db, user, election, pu)
    inec.audit_comparison(db, "inec.comparison_viewed", election.id, pu.id, actor_id=user.id,
                          ip=client_ip(request), details={"pu_code": pu.full_code})
    db.commit()
    return out


class ViewLinkOut(BaseModel):
    url: str
    expires_at: datetime


@router.get("/inec/documents/{document_id}/view", response_model=ViewLinkOut)
def view_document(
    document_id: uuid.UUID, request: Request, user: User = Depends(require_room),
    db: Session = Depends(get_db), store: StorageAdapter = Depends(storage),
):
    """A short-lived link to our stored copy of an IReV image. Audited."""
    document = db.get(IrevDocument, document_id)
    if document is None or not may_view(user, document.polling_unit):
        raise not_found("IReV image not found.")
    link = store.presign_get(document.storage_key)
    audit.record(db, "irev.document_viewed", actor_id=user.id, entity_type="irev_document",
                 entity_id=document.id, ip=client_ip(request),
                 details={"pu_code": document.polling_unit.full_code})
    db.commit()
    return ViewLinkOut(url=link.url, expires_at=link.expires_at)


class ElectionIn(BaseModel):
    election_id: uuid.UUID


class ExplainIn(ElectionIn):
    reason: str = Field(max_length=2000)


@router.post("/inec/polling-units/{code}/explain", response_model=PuComparisonOut)
def explain(code: str, body: ExplainIn, request: Request, user: User = Depends(require_room),
            db: Session = Depends(get_db)):
    """Mark the difference explained, with a reason. It no longer counts once
    either side changes."""
    election = _election(db, body.election_id)
    pu = _pu(db, user, code)
    try:
        esc_service.explain(db, user, election, pu, body.reason, ip=client_ip(request))
    except IrevError as exc:
        raise _fail(exc) from None
    return _detail(db, user, election, pu)


@router.post("/inec/polling-units/{code}/read-again", status_code=202, response_model=PuComparisonOut)
def read_again(code: str, body: ElectionIn, request: Request, user: User = Depends(require_room),
               db: Session = Depends(get_db)):
    """Queue the OCR model to read our stored copy of the IReV image again."""
    election = _election(db, body.election_id)
    pu = _pu(db, user, code)
    document = inec.latest_document(db, election.id, pu.id)
    if document is None:
        raise HTTPException(404, "There is no IReV image for this unit yet.")
    try:
        irev.read_again(db, user, document, ip=client_ip(request))
    except IrevError as exc:
        raise _fail(exc) from None
    return _detail(db, user, election, pu)


class TypedIn(ElectionIn):
    # A blank (null) value is allowed only for a line named in cant_read.
    fields: dict[str, int | None]
    parties: dict[str, int | None]
    table_total: int | None
    sn: str | None = Field(None, max_length=30)
    # Lines the person could not read: field keys, "party:<CODE>",
    # "table_total", "sn". The unit stays "IReV image unclear".
    cant_read: list[str] = Field(default_factory=list, max_length=40)
    note: str | None = Field(None, max_length=500)
    # The document the person was looking at; refused if a newer one came.
    document_id: uuid.UUID


@router.post("/inec/polling-units/{code}/irev-figures", status_code=201, response_model=PuComparisonOut)
def type_irev_figures(code: str, body: TypedIn, request: Request, user: User = Depends(require_room),
                      db: Session = Depends(get_db)):
    """Type the figures from INEC's image by hand. Stored as a new reading
    "typed by <name>"; the earlier readings stay."""
    election = _election(db, body.election_id)
    pu = _pu(db, user, code)
    document = inec.latest_document(db, election.id, pu.id)
    if document is None:
        raise HTTPException(404, "There is no IReV image for this unit yet.")
    if document.id != body.document_id:
        raise HTTPException(409, "A newer IReV image arrived for this unit. Look at it, then type again.")
    try:
        irev.type_figures(db, user, document, ReadingIn(body.fields, body.parties, body.table_total,
                                                        body.sn, (), body.note, tuple(body.cant_read)),
                          ip=client_ip(request))
    except IrevError as exc:
        raise _fail(exc) from None
    return _detail(db, user, election, pu)


class EscalateIn(ElectionIn):
    urgency: Literal["act_now", "for_record"]
    reason: str = Field(max_length=2000)


class EscalationOut(BaseModel):
    id: uuid.UUID
    case: str
    election: ElectionRefOut
    polling_unit: PuRefOut
    urgency: str
    urgency_label: str
    reason: str
    status: str
    status_label: str
    by: str
    at: datetime
    handled_by: str | None
    closing_note: str | None
    comparison_status: str | None
    comparison_status_label: str | None
    comparison_summary: str | None
    # The comparison now (it may have changed since).
    current_status: str | None
    current_status_label: str | None
    current_summary: str | None
    explained: bool
    # The agent for the unit. The phone goes to staff only; for the legal team
    # the key is left out.
    agent_name: str | None = None
    agent_phone: str | None = Field(None, exclude_if=lambda v: v is None)
    created: bool = False


class EscalationEventOut(BaseModel):
    at: datetime
    from_status: str | None
    to_status: str
    to_label: str
    by: str
    handled_by: str | None
    note: str | None


class EscalationDetailOut(EscalationOut):
    history: list[EscalationEventOut]
    can_change: bool


def _status_label(value: str | None) -> str | None:
    return inec.STATUS_LABELS[inec.ComparisonStatus(value)] if value else None


def _esc_out(db: Session, user: User, e: Escalation, current: InecComparison | None = None,
             created: bool = False) -> EscalationOut:
    if current is None:
        current = db.scalar(select(InecComparison).where(
            InecComparison.election_id == e.election_id, InecComparison.polling_unit_id == e.polling_unit_id))
    election = db.get(Election, e.election_id)
    agent = _unit_agent(db, e.election_id, e.polling_unit_id)
    return EscalationOut(
        agent_name=agent.full_name if agent else None,
        agent_phone=agent.phone if agent and user.is_staff else None,
        id=e.id, case=e.case_ref, election=_election_ref(election), polling_unit=_pu_ref(e.polling_unit),
        urgency=e.urgency.value, urgency_label=URGENCY_LABELS[e.urgency], reason=e.reason,
        status=e.status.value, status_label=ESC_LABELS[e.status], by=e.created_by.full_name,
        at=e.created_at, handled_by=e.handled_by.full_name if e.handled_by else None,
        closing_note=e.closing_note, comparison_status=e.comparison_status,
        comparison_status_label=_status_label(e.comparison_status),
        comparison_summary=e.comparison_summary,
        current_status=current.status.value if current else None,
        current_status_label=inec.STATUS_LABELS[current.status] if current else None,
        current_summary=current.summary if current else None,
        explained=bool(current and current.explanation_id), created=created,
    )


def _unit_agent(db: Session, election_id: uuid.UUID, pu_id: uuid.UUID) -> User | None:
    """Who sent the unit's current result, else the agent holding it now."""
    version = inec.current_version(db, election_id, pu_id)
    if version is not None:
        return version.submitted_by
    from app.services.agents import active_assignment_for_pu

    election = db.get(Election, election_id)
    assignment = active_assignment_for_pu(db, pu_id, election)
    return db.get(User, assignment.agent_id) if assignment else None


def _esc_detail(db: Session, user: User, e: Escalation) -> EscalationDetailOut:
    base = _esc_out(db, user, e)
    return EscalationDetailOut(
        **base.model_dump(),
        history=[EscalationEventOut(
            at=ev.created_at, from_status=ev.from_status, to_status=ev.to_status,
            to_label=ESC_LABELS[EscalationStatus(ev.to_status)], by=ev.actor.full_name,
            handled_by=ev.handled_by.full_name if ev.handled_by else None, note=ev.note,
        ) for ev in sorted(e.events, key=lambda x: (x.created_at, str(x.id)))],
        can_change=esc_service.may_change_status(user),
    )


@router.post("/inec/polling-units/{code}/escalations", status_code=201, response_model=EscalationOut)
def escalate(code: str, body: EscalateIn, request: Request, user: User = Depends(require_room),
             db: Session = Depends(get_db)):
    """Send the unit to the legal team. The legal desk shows it at once."""
    election = _election(db, body.election_id)
    pu = _pu(db, user, code)
    try:
        done = esc_service.escalate(db, user, election, pu, urgency=body.urgency, reason=body.reason,
                                    ip=client_ip(request))
    except IrevError as exc:
        raise _fail(exc) from None
    return _esc_out(db, user, done.escalation, created=done.created)


class EscalationListOut(BaseModel):
    election: ElectionRefOut
    show: str
    counts: dict[str, int]
    items: list[EscalationOut]
    notice: str = inec.NOTICE


EscShow = Literal["open", "act_now", "new", "seen", "handling", "closed", "all"]


@router.get("/inec/escalations", response_model=EscalationListOut)
def list_escalations(
    election_id: uuid.UUID | None = Query(None, alias="election"), show: EscShow = "open",
    user: User = Depends(require_room), db: Session = Depends(get_db),
):
    """Escalations in scope: "act now" first, then oldest first."""
    election = _election(db, election_id)
    base = (select(Escalation).join(PollingUnit, PollingUnit.id == Escalation.polling_unit_id)
            .join(Ward, Ward.id == PollingUnit.ward_id)
            .where(Escalation.election_id == election.id, polling_unit_clause(user)))
    rows = db.scalars(base.options(
        selectinload(Escalation.polling_unit).selectinload(PollingUnit.ward).selectinload(Ward.lga),
        selectinload(Escalation.created_by), selectinload(Escalation.handled_by),
    )).all()
    groups = {
        "open": lambda e: e.status in OPEN,
        "act_now": lambda e: e.status in OPEN and e.urgency == EscalationUrgency.ACT_NOW,
        "new": lambda e: e.status == EscalationStatus.NEW,
        "seen": lambda e: e.status == EscalationStatus.SEEN,
        "handling": lambda e: e.status == EscalationStatus.HANDLING,
        "closed": lambda e: e.status == EscalationStatus.CLOSED,
        "all": lambda e: True,
    }
    counts = {k: sum(1 for e in rows if f(e)) for k, f in groups.items()}
    picked = sorted((e for e in rows if groups[show](e)), key=lambda e: (
        e.status == EscalationStatus.CLOSED, e.urgency != EscalationUrgency.ACT_NOW,
        e.status != EscalationStatus.NEW, e.created_at))
    current = {c.polling_unit_id: c for c in db.scalars(select(InecComparison).where(
        InecComparison.election_id == election.id,
        InecComparison.polling_unit_id.in_([e.polling_unit_id for e in picked])))} if picked else {}
    return EscalationListOut(election=_election_ref(election), show=show, counts=counts,
                             items=[_esc_out(db, user, e, current.get(e.polling_unit_id)) for e in picked])


def _escalation(db: Session, user: User, escalation_id: uuid.UUID) -> Escalation:
    e = db.get(Escalation, escalation_id)
    if e is None or not esc_service.visible(user, e):
        raise not_found("Escalation not found.")
    return e


@router.get("/inec/escalations/{escalation_id}", response_model=EscalationDetailOut)
def get_escalation(escalation_id: uuid.UUID, user: User = Depends(require_room),
                   db: Session = Depends(get_db)):
    return _esc_detail(db, user, _escalation(db, user, escalation_id))


class StatusIn(BaseModel):
    status: Literal["seen", "handling", "closed"]
    note: str | None = Field(None, max_length=2000)


@router.post("/inec/escalations/{escalation_id}/status", response_model=EscalationDetailOut)
def change_escalation_status(escalation_id: uuid.UUID, body: StatusIn, request: Request,
                             user: User = Depends(require_room), db: Session = Depends(get_db)):
    """Seen, handling (by the person pressing) or closed (a note is
    required). The legal team, admins and super admins. Every change is kept."""
    _escalation(db, user, escalation_id)
    try:
        e = esc_service.change_status(db, user, escalation_id, body.status, note=body.note,
                                      ip=client_ip(request))
    except IrevError as exc:
        raise _fail(exc) from None
    db.expire_all()
    return _esc_detail(db, user, _escalation(db, user, e.id))


# --- Evidence pack ----------------------------------------------------------------------


@router.get("/inec/polling-units/{code}/evidence-pack")
def evidence_pack(
    code: str, request: Request, election_id: uuid.UUID | None = Query(None, alias="election"),
    user: User = Depends(require_room), db: Session = Depends(get_db),
    store: StorageAdapter = Depends(storage),
):
    """A zip: our agent's original photo, our copy of the IReV image, the
    comparison and the timeline, with a manifest of SHA-256s. Audited."""
    election = _election(db, election_id)
    pu = _pu(db, user, code)
    detail = _detail(db, user, election, pu).model_dump(mode="json", exclude={"can"})
    if detail.get("agent"):
        # The pack may be passed on: no agent contact details in it.
        detail["agent"].pop("agent_phone", None)
    pack = inec_views.evidence_pack(db, store, user, election, pu, detail)
    audit.record(db, "inec.evidence_pack_downloaded", actor_id=user.id, entity_type="polling_unit",
                 entity_id=pu.id, ip=client_ip(request),
                 details={"election_id": str(election.id), "pu_code": pu.full_code,
                          "files": [{"file": f["file"], "sha256": f["sha256"]} for f in pack.files]})
    db.commit()
    return Response(pack.data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{pack.filename}"', "Cache-Control": "no-store"})


# --- The IReV fetcher: the admin's mapping and the health panel -----------------------------------


class FetcherOut(BaseModel):
    election_id: uuid.UUID
    election_name: str
    # Not mapped yet: IReV is not fetched for this election.
    mapped: bool
    irev_election_id: str | None = None
    irev_election_name: str | None = None  # IReV's own name, recorded on first contact
    enabled: bool = False
    set_at: datetime | None = None
    reachable: bool | None = None
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    last_cycle_ms: int | None = None
    wards_checked: int = 0
    pus_with_result: int = 0
    pus_published: int = 0
    documents_fetched: int = 0
    requests_made: int = 0
    last_error: str | None = None
    last_error_at: datetime | None = None
    paused_until: datetime | None = None
    pause_reason: str | None = None
    # The admin's own pause switch (IReV's block-pause is paused_until above).
    paused_by_admin: bool = False
    admin_paused_at: datetime | None = None
    admin_paused_by: str | None = None
    admin_pause_note: str | None = None
    fetch_every_minutes: int
    max_requests_per_second: float
    slow_pass_minutes: int = 60
    # Watch states (read every few minutes, every image) and how far each pass has got.
    watch_states: list[dict[str, str]] = []
    watch_wards: int = 0
    watch_wards_fresh: int = 0  # read within two cycles
    other_wards: int = 0
    other_wards_fresh: int = 0  # read within the slow pass
    pus_posted: int = 0  # units INEC has posted a form for (images fetched or not)


def _fetcher_out(db: Session, election: Election) -> FetcherOut:
    from app.core.config import settings
    from app.models.inec import IrevSource

    from datetime import timedelta

    from app.models.auth import User as UserModel
    from app.models.geography import State
    from app.models.inec import IrevPosting, IrevWard
    from app.services import irev_fetch
    from app.services.inec_comparison import place_name

    s = db.get(IrevSource, election.id)
    codes = irev_fetch.watch_states(election)
    names = dict(db.execute(select(State.code, State.name).where(State.code.in_(codes))).all()) if codes else {}
    base = {"election_id": election.id, "election_name": election.name, "mapped": s is not None,
            "fetch_every_minutes": settings.irev_fetch_every_minutes,
            "max_requests_per_second": settings.irev_max_requests_per_second,
            "slow_pass_minutes": settings.irev_slow_pass_minutes,
            "watch_states": [{"code": c, "name": place_name(names.get(c, c))} for c in codes]}
    if s is None:
        return FetcherOut(**base)
    now = datetime.now(s.set_at.tzinfo)
    wards = irev_fetch.election_wards(db, election)
    checked = dict(db.execute(select(IrevWard.ward_id, IrevWard.checked_at)
                              .where(IrevWard.election_id == election.id)).all())
    watch_fresh = now - timedelta(minutes=2 * settings.irev_fetch_every_minutes)
    slow_fresh = now - timedelta(minutes=settings.irev_slow_pass_minutes)
    watch = [w for w, c in wards.items() if c in codes]
    other = [w for w, c in wards.items() if c not in codes]
    base.update(
        watch_wards=len(watch), other_wards=len(other),
        watch_wards_fresh=sum(1 for w in watch if checked.get(w) and checked[w] >= watch_fresh),
        other_wards_fresh=sum(1 for w in other if checked.get(w) and checked[w] >= slow_fresh),
        pus_posted=db.scalar(select(func.count()).select_from(IrevPosting)
                             .where(IrevPosting.election_id == election.id)) or 0,
        paused_by_admin=s.paused_by_admin, admin_paused_at=s.admin_paused_at,
        admin_paused_by=db.scalar(select(UserModel.full_name).where(UserModel.id == s.admin_paused_by_id))
        if s.admin_paused_by_id else None,
        admin_pause_note=s.admin_pause_note,
    )
    return FetcherOut(**base, irev_election_id=s.irev_election_id, irev_election_name=s.irev_election_name,
                      enabled=s.enabled, set_at=s.set_at, reachable=s.reachable, last_attempt_at=s.last_attempt_at,
                      last_success_at=s.last_success_at, last_cycle_ms=s.last_cycle_ms,
                      wards_checked=s.wards_checked, pus_with_result=s.pus_with_result,
                      pus_published=s.pus_published, documents_fetched=s.documents_fetched,
                      requests_made=s.requests_made, last_error=s.last_error, last_error_at=s.last_error_at,
                      paused_until=s.paused_until, pause_reason=s.pause_reason)


class AdminPauseIn(BaseModel):
    paused: bool
    note: str | None = Field(None, max_length=500)


@router.put("/elections/{election_id}/irev-pause", response_model=FetcherOut)
def set_irev_pause(election_id: uuid.UUID, body: AdminPauseIn, request: Request,
                   user: User = Depends(require_room), db: Session = Depends(get_db)):
    """Admins: pause or resume all IReV fetching for this election (separate
    from IReV's own block-pause). Audited."""
    from app.services import irev_fetch

    if not user.is_admin:
        raise HTTPException(403, "Only admins can pause fetching.")
    election = _election(db, election_id)
    try:
        irev_fetch.set_admin_pause(db, election, body.paused, note=body.note, actor_id=user.id,
                                   ip=client_ip(request))
    except irev_fetch.IrevFetchError as exc:
        raise HTTPException(exc.status_code, exc.message) from None
    db.commit()
    return _fetcher_out(db, election)


@router.get("/inec/fetcher", response_model=FetcherOut)
def irev_fetcher_status(
    election_id: uuid.UUID | None = Query(None, alias="election"),
    user: User = Depends(require_room), db: Session = Depends(get_db),
):
    """The IReV fetcher's health for an election (staff and the legal team):
    reachable, last success, wards checked, polling units published by INEC
    out of those with an agent result, last error or pause."""
    return _fetcher_out(db, _election(db, election_id))


class IrevSourceIn(BaseModel):
    # IReV's election id from its address (/elections/<id>); null stops fetching.
    irev_election_id: str | None = Field(None, max_length=40)
    enabled: bool = True


@router.put("/elections/{election_id}/irev-source", response_model=FetcherOut)
def set_irev_source(election_id: uuid.UUID, body: IrevSourceIn, request: Request,
                    user: User = Depends(require_room), db: Session = Depends(get_db)):
    """Admins: which IReV election this election is (never guessed). Audited."""
    from app.services import irev_fetch

    if not user.is_admin:
        raise HTTPException(403, "Only admins can set the IReV election.")
    election = _election(db, election_id)
    try:
        irev_fetch.set_source(db, election, body.irev_election_id, enabled=body.enabled, actor_id=user.id,
                              ip=client_ip(request))
    except irev_fetch.IrevFetchError as exc:
        raise HTTPException(exc.status_code, exc.message) from None
    db.commit()
    return _fetcher_out(db, election)
