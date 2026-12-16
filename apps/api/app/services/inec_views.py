"""What the INEC comparison screens and the legal desk read: the list with
counts and totals, one unit's timeline, and the evidence pack.

Scope is applied here on every query (polling_unit_clause): coordinators see
their LGA or ward; admins, super admins and the legal team see the whole
state. Totals count each polling unit once and say how many units they cover.
"""

import csv
import hashlib
import io
import json
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Numeric, and_, case, column, exists, false, func, literal_column, select, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session, selectinload

from app.models.agents import AuditLog
from app.models.auth import User
from app.models.election import Election
from app.models.evidence import EvidencePhoto
from app.models.geography import LGA, PollingUnit, Ward
from app.models.inec import (
    ATTENTION_STATUSES,
    ComparisonStatus,
    Escalation,
    EscalationEvent,
    InecComparison,
    InecExplanation,
    IrevDocument,
    IrevReading,
    IrevReadingSource,
)
from app.models.results import Result, ResultReview, ResultVersion, ReviewAction
from app.services import inec
from app.services.escalations import OPEN, STATUS_LABELS as ESC_LABELS, URGENCY_LABELS
from app.services.scope import polling_unit_clause
from app.services.test_elections import TEST_NOTICE, export_name

SHOW = ("attention", "leader_changes", "differs", "irev_unclear", "reading_irev", "not_on_irev",
        "no_agent_result", "match", "explained", "escalated", "all")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def open_escalation_exists():
    return exists().where(
        Escalation.election_id == InecComparison.election_id,
        Escalation.polling_unit_id == InecComparison.polling_unit_id,
        Escalation.status.in_(OPEN),
    )


def _scoped(user: User, election_id: uuid.UUID, *, lga_id: uuid.UUID | None = None,
            ward_id: uuid.UUID | None = None):
    q = (
        select(InecComparison)
        .join(PollingUnit, PollingUnit.id == InecComparison.polling_unit_id)
        .join(Ward, Ward.id == PollingUnit.ward_id)
        .where(InecComparison.election_id == election_id, polling_unit_clause(user))
    )
    if lga_id is not None:
        q = q.where(Ward.lga_id == lga_id)
    if ward_id is not None:
        q = q.where(Ward.id == ward_id)
    return q


def _show_clause(show: str):
    unexplained = InecComparison.explanation_id.is_(None)
    if show == "attention":
        return and_(InecComparison.status.in_(ATTENTION_STATUSES), unexplained)
    if show == "explained":
        return InecComparison.explanation_id.is_not(None)
    if show == "escalated":
        return open_escalation_exists()
    if show == "all":
        return true()
    try:
        return and_(InecComparison.status == ComparisonStatus(show), unexplained)
    except ValueError:
        return false()


@dataclass
class ListView:
    counts: dict[str, int]
    coverage: dict[str, int]
    totals_units: int
    totals: list[dict[str, Any]]
    rows: list[InecComparison]
    total_rows: int
    escalations: dict[uuid.UUID, Escalation] = field(default_factory=dict)
    test_data: bool = False


def list_view(db: Session, user: User, election: Election, *, show: str = "attention",
              lga_id: uuid.UUID | None = None, ward_id: uuid.UUID | None = None,
              page: int = 1, page_size: int = 50) -> ListView:
    base = _scoped(user, election.id, lga_id=lga_id, ward_id=ward_id).subquery()
    c = base.c

    grouped = db.execute(
        select(c.status, c.explanation_id.is_not(None), func.count())
        .group_by(c.status, c.explanation_id.is_not(None))
    ).all()
    counts = {s: 0 for s in SHOW}
    for status, explained, n in grouped:
        if explained:
            counts["explained"] += n
        else:
            counts[status.value] += n
            if status in ATTENTION_STATUSES:
                counts["attention"] += n
        counts["all"] += n
    counts["escalated"] = db.scalar(
        select(func.count()).select_from(
            _scoped(user, election.id, lga_id=lga_id, ward_id=ward_id)
            .where(open_escalation_exists()).subquery())
    ) or 0
    by_status: dict[ComparisonStatus, int] = {}
    for status, _explained, n in grouped:
        by_status[status] = by_status.get(status, 0) + n

    units_q = (select(func.count()).select_from(PollingUnit).join(Ward, Ward.id == PollingUnit.ward_id)
               .where(PollingUnit.is_active.is_(True), polling_unit_clause(user)))
    if lga_id is not None:
        units_q = units_q.where(Ward.lga_id == lga_id)
    if ward_id is not None:
        units_q = units_q.where(Ward.id == ward_id)
    coverage = {
        "polling_units": db.scalar(units_q) or 0,
        "compared": sum(by_status.get(s, 0) for s in inec.COMPARED_STATUSES),
        "match": by_status.get(ComparisonStatus.MATCH, 0),
        "needs_a_person": counts["attention"],
        "leader_changes": counts["leader_changes"],
        "reading_irev": by_status.get(ComparisonStatus.READING_IREV, 0),
        "not_on_irev": by_status.get(ComparisonStatus.NOT_ON_IREV, 0),
        "no_agent_result": by_status.get(ComparisonStatus.NO_AGENT_RESULT, 0),
    }

    # Party totals: only units where both sides were read in full, each once.
    read = (
        _scoped(user, election.id, lga_id=lga_id, ward_id=ward_id)
        .where(InecComparison.status.in_(inec.READ_STATUSES)).subquery()
    )
    totals_units = db.scalar(select(func.count()).select_from(read)) or 0
    line = func.jsonb_array_elements(read.c.lines).table_valued(column("value", JSONB)).alias("line")
    sums = db.execute(
        select(
            line.c.value["key"].astext,
            func.sum(line.c.value["agent"].astext.cast(Numeric)),
            func.sum(line.c.value["irev"].astext.cast(Numeric)),
        )
        .select_from(read).join(line, true())
        .where(line.c.value["kind"].astext == "party")
        .group_by(literal_column("1"))  # the key (bound parameters differ per use)
    ).all()
    from app.services.results import result_parties

    order = result_parties(election)
    found = {k: (int(a or 0), int(i or 0)) for k, a, i in sums}
    totals = [{"code": code, "label": inec.party_label(code), "agent": found.get(code, (0, 0))[0],
               "irev": found.get(code, (0, 0))[1]} for code in order]

    listed = _scoped(user, election.id, lga_id=lga_id, ward_id=ward_id).where(_show_clause(show))
    total_rows = db.scalar(select(func.count()).select_from(listed.subquery())) or 0
    rank = case({s: r for s, r in inec.STATUS_RANK.items()}, value=InecComparison.status)
    rows = list(db.scalars(
        listed.options(selectinload(InecComparison.polling_unit).selectinload(PollingUnit.ward)
                       .selectinload(Ward.lga), selectinload(InecComparison.explanation))
        .order_by(rank, InecComparison.max_difference.desc(), PollingUnit.full_code)
        .offset((page - 1) * page_size).limit(page_size)
    ))
    escalations: dict[uuid.UUID, Escalation] = {}
    if rows:
        for esc in db.scalars(
            select(Escalation).where(Escalation.election_id == election.id,
                                     Escalation.polling_unit_id.in_([r.polling_unit_id for r in rows]),
                                     Escalation.status.in_(OPEN))
            .order_by(Escalation.case_number.desc())
        ):
            escalations.setdefault(esc.polling_unit_id, esc)
    test_data = bool(db.scalar(
        select(func.count()).select_from(
            _scoped(user, election.id).where(InecComparison.is_test_data.is_(True)).subquery())
    ))
    return ListView(counts, coverage, totals_units, totals, rows, total_rows, escalations, test_data)


def party_pairs(row: InecComparison) -> dict[str, dict[str, int | None]]:
    return {ln["key"]: {"agent": ln["agent"], "irev": ln["irev"]}
            for ln in row.lines if ln["kind"] == "party"}


# --- Timeline ------------------------------------------------------------------------


@dataclass(frozen=True)
class Event:
    at: datetime
    kind: str
    text: str


def _name(db: Session, user_id: uuid.UUID | None, cache: dict) -> str:
    if user_id is None:
        return "the system"
    if user_id not in cache:
        u = db.get(User, user_id)
        cache[user_id] = u.full_name if u else "someone"
    return cache[user_id]


REVIEW_TEXT = {
    ReviewAction.CHECKED: "Room: marked checked by {who}.",
    ReviewAction.REJECTED: "Room: rejected by {who}: {note}",
    ReviewAction.REOPEN: "Room: reopened by {who}: {note}",
    ReviewAction.FINDING_FINE: "Room: a flag looked at by {who}, fine.",
    ReviewAction.FINDING_ESCALATE: "Room: a flag escalated by {who}: {note}",
}


def timeline(db: Session, election_id: uuid.UUID, pu_id: uuid.UUID) -> list[Event]:
    names: dict = {}
    events: list[Event] = []
    result = db.scalar(select(Result).where(Result.election_id == election_id,
                                            Result.polling_unit_id == pu_id))
    if result is not None:
        for v in db.scalars(select(ResultVersion).where(ResultVersion.result_id == result.id)
                            .order_by(ResultVersion.version_number)):
            text = (f"Agent sent the result (version {v.version_number})"
                    + (" with photo." if v.photo_id else ", no photo."))
            if v.version_number > 1:
                text = f"Agent sent a correction (version {v.version_number}): {v.change_reason}"
            events.append(Event(v.received_at, "result", text))
        for r in db.scalars(select(ResultReview).where(ResultReview.result_id == result.id)):
            events.append(Event(r.created_at, "review", REVIEW_TEXT[r.action].format(
                who=_name(db, r.actor_id, names), note=r.note or "")))
    docs = list(db.scalars(select(IrevDocument).where(IrevDocument.election_id == election_id,
                                                      IrevDocument.polling_unit_id == pu_id)
                           .order_by(IrevDocument.found_at)))
    for i, d in enumerate(docs):
        text = "IReV image found for this unit and stored." if i == 0 else (
            "A different IReV image was found for this unit and stored; the earlier one is kept.")
        if d.is_test_data:
            text += " (Test data loaded from a file.)"
        events.append(Event(d.found_at, "irev", text))
    for r in db.scalars(select(IrevReading).where(IrevReading.election_id == election_id,
                                                  IrevReading.polling_unit_id == pu_id)):
        if r.source == IrevReadingSource.TYPED:
            text = f"{_name(db, r.typed_by_id, names)} typed the IReV figures by hand."
            if r.note:
                text += f" Note: {r.note}"
        else:
            unsure = len(r.unsure or [])
            text = f"System read the IReV image ({r.model}). " + (
                "Sure of every figure." if not unsure else
                f"Unsure of {unsure} value{'s' if unsure != 1 else ''}.")
        events.append(Event(r.created_at, "reading", text))
    key = inec.comparison_key(election_id, pu_id)
    for a in db.scalars(select(AuditLog).where(
            AuditLog.entity_type == "inec_comparison", AuditLog.entity_id == key,
            AuditLog.details["election_id"].astext == str(election_id),
            AuditLog.action.in_(["inec.comparison_changed", "inec.explanation_cleared"]))):
        if a.action == "inec.explanation_cleared":
            events.append(Event(a.created_at, "comparison",
                                "The explanation no longer applies: one side changed."))
            continue
        after = a.details.get("status_after")
        if after is None:
            events.append(Event(a.created_at, "comparison", "Nothing left to compare."))
        else:
            label = inec.STATUS_LABELS[ComparisonStatus(after)]
            events.append(Event(a.created_at, "comparison", f"Comparison: {label}."))
    for e in db.scalars(select(InecExplanation).where(InecExplanation.election_id == election_id,
                                                      InecExplanation.polling_unit_id == pu_id)):
        events.append(Event(e.created_at, "explained",
                            f"Explained by {_name(db, e.actor_id, names)}: {e.reason}"))
    for ev, esc in db.execute(
        select(EscalationEvent, Escalation).join(Escalation, Escalation.id == EscalationEvent.escalation_id)
        .where(Escalation.election_id == election_id, Escalation.polling_unit_id == pu_id)
    ).all():
        who = _name(db, ev.actor_id, names)
        if ev.from_status is None:
            text = (f"Escalated to the legal team as {esc.case_ref} "
                    f"({URGENCY_LABELS[esc.urgency]}) by {who}: {ev.note}")
        elif ev.to_status == "closed":
            text = f"{esc.case_ref} closed by {who}: {ev.note}"
        elif ev.from_status == "closed":
            text = f"{esc.case_ref} reopened by {who}: {ev.note}"
        elif ev.to_status == "handling":
            text = f"{esc.case_ref} being handled by {_name(db, ev.handled_by_id, names)}."
        else:
            from app.models.inec import EscalationStatus

            text = f"{esc.case_ref} marked {ESC_LABELS[EscalationStatus(ev.to_status)].lower()} by {who}."
        events.append(Event(ev.created_at, "escalation", text))
    return sorted(events, key=lambda e: e.at)


# --- Evidence pack -------------------------------------------------------------------


def _csv(lines: list[dict[str, Any]]) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["#", "Line", "Agent-reported", "INEC IReV (read)", "IReV - agent", "Check"])
    for ln in lines:
        check = ("Not read" if ln["missing"] else "Unsure" if ln["unsure"]
                 else "Differs" if ln["differs"] else "Match")
        w.writerow([ln["number"] or "", ln["label"], "" if ln["agent"] is None else ln["agent"],
                    "" if ln["irev"] is None else ln["irev"],
                    "" if ln["difference"] is None else ln["difference"], check])
    return out.getvalue()


@dataclass
class Pack:
    filename: str
    data: bytes
    files: list[dict[str, Any]]


def _incidents_text(rows) -> str:
    from app.models.incidents import SEVERITIES, STATUSES
    from app.services import incidents as incident_service

    out = ["Reported by our agents in the field; not verified facts.", ""]
    for inc in rows:
        out.append(f"{inc.ref}  {incident_service.title_of(inc)}  ({SEVERITIES[inc.severity]}, "
                   f"{STATUSES[inc.status]}){'  TEST' if inc.is_test else ''}")
        out.append(f"  Reported by {inc.reported_by.full_name}; phone clock {inc.client_at.isoformat()}, "
                   f"received {inc.received_at.isoformat()}; {incident_service.position_text(inc)}")
        if inc.description:
            out.append(f"  What the agent wrote: {inc.description}")
        for e in inc.events:
            out.append(f"  {e.created_at.isoformat()}  {incident_service.event_text(e, inc)}")
        out.append("")
    return "\n".join(out)


def evidence_pack(db: Session, storage, user: User, election: Election, pu: PollingUnit,
                  comparison: dict[str, Any]) -> Pack:
    """A zip for one polling unit: our agent's original photo(s), our copy of
    the IReV image(s), the comparison (JSON and CSV), the timeline, and a
    manifest with the SHA-256 of every file. Nothing is changed on the way."""
    files: list[tuple[str, bytes, dict[str, Any]]] = []
    result = db.scalar(select(Result).where(Result.election_id == election.id,
                                            Result.polling_unit_id == pu.id))
    if result is not None:
        seen: set[uuid.UUID] = set()
        for v in db.scalars(select(ResultVersion).where(ResultVersion.result_id == result.id)
                            .order_by(ResultVersion.version_number)):
            if v.photo_id is None or v.photo_id in seen:
                continue
            seen.add(v.photo_id)
            photo = db.get(EvidencePhoto, v.photo_id)
            try:
                data = storage.read(photo.storage_key)
            except OSError:
                continue
            files.append((f"agent-photo-version-{v.version_number}.jpg", data, {
                "what": f"Our agent's original EC8A photo, as sent with version {v.version_number}",
                "registered_sha256": photo.sha256, "captured_at": photo.captured_at.isoformat(),
                "received_at": photo.stored_at.isoformat() if photo.stored_at else None,
                "shrunk_on_phone": photo.shrunk,
            }))
    docs = list(db.scalars(select(IrevDocument).where(IrevDocument.election_id == election.id,
                                                      IrevDocument.polling_unit_id == pu.id)
                           .order_by(IrevDocument.found_at)))
    for i, d in enumerate(docs, 1):
        ext = "png" if d.content_type == "image/png" else "jpg"
        name = f"irev-image-{i}.{ext}" if len(docs) > 1 else f"irev-image.{ext}"
        try:
            data = storage.read(d.storage_key)
        except OSError:
            continue
        files.append((name, data, {
            "what": "Our stored copy of the image INEC published on IReV"
                    + (" (test data loaded from a file)" if d.is_test_data else ""),
            "registered_sha256": d.sha256, "source_url": d.source_url,
            "inec_uploaded_at": d.inec_uploaded_at.isoformat() if d.inec_uploaded_at else None,
            "found_at": d.found_at.isoformat(), "status": d.status.value,
        }))
    # The unit's incidents on the election's day, with their original photos.
    from app.services import incidents as incident_service

    reported = incident_service.for_polling_unit(db, pu.id, election.election_day_id)
    for inc in reported:
        for n, p in enumerate([p for p in inc.photos if p.status != "awaiting_upload"], 1):
            try:
                data = storage.read(p.storage_key)
            except OSError:
                continue
            files.append((f"incident-{inc.ref}-photo-{n}.jpg", data, {
                "what": f"Original photo sent by our agent with incident {inc.ref}",
                "registered_sha256": p.sha256, "captured_at": p.captured_at.isoformat(),
                "received_at": p.stored_at.isoformat() if p.stored_at else None, "shrunk_on_phone": p.shrunk,
            }))
    if reported:
        files.append(("incidents.txt", _incidents_text(reported).encode(),
                      {"what": "Incidents our agents reported at this polling unit, with what the room did"}))
    events = timeline(db, election.id, pu.id)
    files.append(("comparison.json", json.dumps(comparison, indent=2, default=str).encode(),
                  {"what": "The system's line-by-line comparison"}))
    files.append(("comparison.csv", _csv(comparison.get("lines") or []).encode("utf-8-sig"),
                  {"what": "The comparison as a table"}))
    files.append(("timeline.txt", "\n".join(
        f"{e.at.isoformat()}  {e.text}" for e in events).encode(), {"what": "What happened, in order"}))
    now = _now()
    readme = (
        (f"TEST ELECTION. {TEST_NOTICE}\n\n" if election.is_test else "")
        + f"Evidence pack: {pu.name} ({pu.full_code}), {election.name}\n"
        f"Made {now.isoformat()} by {user.full_name}.\n\n"
        f"{inec.NOTICE}\n"
        "Agent-reported figures are what our agent confirmed from the EC8A. INEC IReV figures are "
        "the system's reading of the image INEC published; it can misread.\n"
        + (f"\n{inec.TEST_DATA_NOTICE}\n" if any(d.is_test_data for d in docs) else "")
        + "\nmanifest.json lists every file with its SHA-256. A photo's SHA-256 should equal its "
        "registered_sha256: the file is exactly what was received.\n"
    )
    files.insert(0, ("README.txt", readme.encode(), {"what": "What this pack is"}))
    manifest = [{"file": n, "sha256": hashlib.sha256(b).hexdigest(), "bytes": len(b), **meta}
                for n, b, meta in files]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b, _meta in files:
            z.writestr(n, b)
        z.writestr("manifest.json", json.dumps(
            {"polling_unit": pu.full_code, "election": election.name, "is_test": election.is_test,
             "made_at": now.isoformat(),
             "made_by": user.full_name, "files": manifest}, indent=2))
    stamp = now.strftime("%Y%m%d-%H%M")
    return Pack(export_name(election, f"evidence-{pu.full_code}-{stamp}.zip"), buffer.getvalue(), manifest)
