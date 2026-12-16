"""INEC IReV comparison: our agents' results next to what was read from the
EC8A images INEC published on IReV.

The comparison is computed by the system and never set by hand. It is kept
up to date (``refresh``) whenever either side changes: an agent result or
correction, a review that rejects or reopens it, a new IReV document, or a
new reading of one. The only person input is an explanation, which counts
only while both sides are exactly what was explained, and escalations,
which sit alongside any status.

Nothing here ever changes an agent's figures, and IReV readings are never
copied into them. Figures are agent-reported or read from INEC's images;
neither is an official declared result.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.inec import (
    ComparisonStatus,
    InecComparison,
    InecExplanation,
    IrevDocument,
    IrevDocumentStatus,
    IrevReading,
    IrevReadingSource,
)
from app.models.results import Result, ResultStatus, ResultVersion
from app.services import audit
from app.services.checks import TABLE_TOTAL, normalise_sn, party_key
from app.services.ec8a import EC8A_FIELDS, OTHERS_CODE, OTHERS_LABEL

SN = "sn"
NOTICE = (
    "Figures are agent-reported or read from INEC's IReV images. "
    "Neither is an official declared result."
)
TEST_DATA_NOTICE = "Test data loaded from a file. The IReV import is not connected yet."

STATUS_LABELS = {
    ComparisonStatus.NOT_ON_IREV: "Not on IReV yet",
    ComparisonStatus.NO_AGENT_RESULT: "No agent result",
    ComparisonStatus.READING_IREV: "Reading INEC's image",
    ComparisonStatus.IREV_UNCLEAR: "IReV image unclear",
    ComparisonStatus.LEADER_CHANGES: "Leader changes",
    ComparisonStatus.DIFFERS: "Differs",
    ComparisonStatus.MATCH: "Match",
}
# List order: what most needs a person first.
STATUS_RANK = {
    ComparisonStatus.LEADER_CHANGES: 0,
    ComparisonStatus.DIFFERS: 1,
    ComparisonStatus.IREV_UNCLEAR: 2,
    ComparisonStatus.READING_IREV: 3,
    ComparisonStatus.NOT_ON_IREV: 4,
    ComparisonStatus.NO_AGENT_RESULT: 5,
    ComparisonStatus.MATCH: 6,
}
# Both sides present, so the unit counts as compared.
COMPARED_STATUSES = (
    ComparisonStatus.IREV_UNCLEAR, ComparisonStatus.LEADER_CHANGES,
    ComparisonStatus.DIFFERS, ComparisonStatus.MATCH,
)
# Both sides read in full: these units go into the party totals.
READ_STATUSES = (ComparisonStatus.LEADER_CHANGES, ComparisonStatus.DIFFERS, ComparisonStatus.MATCH)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- The comparison itself (pure) ------------------------------------------------------


@dataclass(frozen=True)
class AgentSide:
    version_id: uuid.UUID
    fields: dict[str, int]
    parties: dict[str, int]
    party_order: list[str]
    sn: str | None


@dataclass(frozen=True)
class IrevSide:
    reading_id: uuid.UUID | None  # None: the image has not been read yet
    fields: dict[str, int | None] = field(default_factory=dict)
    parties: dict[str, int | None] = field(default_factory=dict)
    table_total: int | None = None
    sn: str | None = None
    unsure: frozenset[str] = frozenset()
    typed: bool = False


@dataclass(frozen=True)
class Outcome:
    status: ComparisonStatus
    lines: list[dict[str, Any]]
    differing_lines: int
    max_difference: int
    leader_agent: list[str]
    leader_irev: list[str]
    summary: str


def party_label(code: str) -> str:
    return OTHERS_LABEL if code == OTHERS_CODE else code


def _leaders(parties: dict[str, int | None], order: list[str]) -> list[str]:
    """The party (or tied parties) with the most votes. "All other parties"
    is several parties added up, so it is never the leader."""
    values = {c: parties.get(c) for c in order if c != OTHERS_CODE}
    if not values or any(v is None for v in values.values()):
        return []
    top = max(values.values())
    return sorted(c for c, v in values.items() if v == top)


def _line(kind: str, key: str, label: str, number: int | None, agent, irev,
          unsure: bool) -> dict[str, Any]:
    if kind == SN:
        differs = irev is not None and normalise_sn(agent) != normalise_sn(irev)
        delta = None
    else:
        differs = irev is not None and agent != irev
        delta = irev - agent if irev is not None else None
    return {"kind": kind, "key": key, "label": label, "number": number, "agent": agent,
            "irev": irev, "differs": differs, "difference": delta,
            "missing": irev is None, "unsure": unsure}


def _signed(n: int) -> str:
    return "0" if n == 0 else ("+" if n > 0 else "−") + f"{abs(n):,}"


def _difference_text(lines: list[dict[str, Any]]) -> str:
    diff = [ln for ln in lines if ln["differs"]]
    parties = [ln for ln in diff if ln["kind"] == "party"]
    # Two party rows with equal and opposite changes: votes moved.
    if len(parties) == 2 and parties[0]["difference"] == -parties[1]["difference"]:
        a, b = parties
        loser, gainer = (a, b) if a["difference"] < 0 else (b, a)
        rest = [ln for ln in diff if ln not in parties]
        moved = abs(a["difference"])
        text = (f"{moved:,} vote{'s' if moved != 1 else ''} moved from {loser['label']} "
                f"to {gainer['label']} on INEC's copy.")
        if not rest:
            return text + " Every other figure and the S/N match."
        return text + " " + _list_text(rest)
    return _list_text(diff)


def _list_text(diff: list[dict[str, Any]]) -> str:
    parts = []
    for ln in sorted(diff, key=lambda ln: -abs(ln["difference"] or 0))[:3]:
        if ln["kind"] == SN:
            parts.append(f"S/N {ln['agent'] or '(none)'} vs {ln['irev']}: may be a different sheet")
        else:
            parts.append(f"{ln['label']} {ln['agent']:,} vs {ln['irev']:,} ({_signed(ln['difference'])})")
    more = len(diff) - len(parts)
    text = "; ".join(parts)
    if more > 0:
        text += f"; and {more} more line{'s' if more != 1 else ''}"
    return text + "."


def compare(agent: AgentSide | None, irev: IrevSide | None, *,
            party_order: list[str] | None = None) -> Outcome | None:
    """The comparison for one polling unit, or None when neither side exists.

    ``agent`` is the current, not rejected, version; ``irev`` the latest
    reading of the latest IReV document (``reading_id`` None: found, not read
    yet). Every line is compared: the S/N, the eight numbered fields, each
    party and the total written under the party table.
    """
    if agent is None and irev is None:
        return None
    if irev is None:
        return Outcome(ComparisonStatus.NOT_ON_IREV, [], 0, 0, _leaders(agent.parties, agent.party_order),
                       [], "Our agent has sent. INEC has not published this unit.")
    order = agent.party_order if agent is not None else (party_order or list(irev.parties))
    if agent is None:
        lines = _irev_only_lines(irev, order)
        return Outcome(ComparisonStatus.NO_AGENT_RESULT, lines, 0, 0, [],
                       _leaders(irev.parties, order) if irev.reading_id else [],
                       "On IReV. No current result from our agent.")
    if irev.reading_id is None:
        # Found and stored, not read yet: neither "not on IReV" nor a flag.
        return Outcome(ComparisonStatus.READING_IREV, [], 0, 0, _leaders(agent.parties, order), [],
                       "INEC's image is stored. The system is reading it.")

    def unsure(key: str) -> bool:
        return not irev.typed and key in irev.unsure

    lines = [_line(SN, SN, "S/N on the sheet", None, agent.sn, irev.sn, unsure(SN))]
    for f in EC8A_FIELDS:
        lines.append(_line("field", f.key, f.label, f.number, agent.fields[f.key],
                           irev.fields.get(f.key), unsure(f.key)))
    for code in order:
        lines.append(_line("party", code, party_label(code), None, agent.parties[code],
                           irev.parties.get(code), unsure(party_key(code))))
    # The agent confirms the sheet's total under the party table as line 7.
    lines.append(_line(TABLE_TOTAL, TABLE_TOTAL, "Total under the party table", None,
                       agent.fields["valid"], irev.table_total, unsure(TABLE_TOTAL)))

    leader_agent = _leaders(agent.parties, order)
    leader_irev = _leaders(irev.parties, order)
    differing = [ln for ln in lines if ln["differs"]]
    max_difference = max((abs(ln["difference"] or 0) for ln in differing), default=0)
    for ln in lines:
        # A person typed this reading and left the line blank: they could not read it.
        ln["cant_read"] = irev.typed and ln["missing"]
    unclear = [ln for ln in lines if (ln["missing"] or ln["unsure"]) and not irev.typed]
    # A person who typed the figures is taken at their word; a blank is still blank.
    unclear += [ln for ln in lines if irev.typed and ln["missing"] and ln not in unclear]

    if unclear:
        n = len(unclear)
        status = ComparisonStatus.IREV_UNCLEAR
        if irev.typed:
            summary = (f"Typed by hand; {n} line{'s' if n != 1 else ''} could not be read on INEC's "
                       "image.")
        else:
            summary = (f"The system could not read {n} figure{'s' if n != 1 else ''} on INEC's image "
                       "well enough. A person should read it.")
    elif leader_agent != leader_irev:
        status = ComparisonStatus.LEADER_CHANGES
        summary = (f"Leader: {' and '.join(leader_agent) or 'none'} on our sheet, "
                   f"{' and '.join(leader_irev) or 'none'} on IReV. " + _difference_text(lines))
    elif differing:
        status = ComparisonStatus.DIFFERS
        summary = _difference_text(lines)
    else:
        status = ComparisonStatus.MATCH
        summary = "Every figure and the S/N match."
    return Outcome(status, lines, len(differing), max_difference, leader_agent, leader_irev, summary)


# --- The INEC comparison pages' four statuses ---------------------------------------------

FIGURES_MATCH = "match"
FIGURES_DIFFERS = "differs"
FIGURES_WAITING = "waiting"
FIGURES_NO_AGENT = "no_agent"
FIGURES_STATUSES = (FIGURES_MATCH, FIGURES_DIFFERS, FIGURES_WAITING, FIGURES_NO_AGENT)


def compared_line(line: dict[str, Any]) -> bool:
    """The lines the comparison pages compare: every party and the total
    valid votes (line 7). The S/N and the other numbered lines are not."""
    return line.get("kind") == "party" or (line.get("kind") == "field" and line.get("key") == "valid")


def figures_status(has_agent: bool, has_reading: bool, lines: list[dict[str, Any]]) -> tuple[str, int]:
    """(status, largest gap) for the comparison pages. Exactly one of:

    - no_agent: no current agent result (also when INEC has posted the unit);
    - waiting: an agent result, and INEC's figures are not posted, not read
      yet, or not read in full (a compared line missing, or unsure from OCR);
    - differs: any party figure or the total valid votes differs;
    - match: every compared figure is the same.

    The same rule as the backfill in migration b4d6f8a0c2e4."""
    if not has_agent:
        return FIGURES_NO_AGENT, 0
    compared = [ln for ln in lines if compared_line(ln)]
    if not has_reading or not compared or any(ln.get("missing") or ln.get("unsure") for ln in compared):
        return FIGURES_WAITING, 0
    differing = [ln for ln in compared if ln.get("differs")]
    if differing:
        return FIGURES_DIFFERS, max(abs(ln.get("difference") or 0) for ln in differing)
    return FIGURES_MATCH, 0


def _irev_only_lines(irev: IrevSide, order: list[str]) -> list[dict[str, Any]]:
    if irev.reading_id is None:
        return []
    lines = [{"kind": SN, "key": SN, "label": "S/N on the sheet", "number": None, "agent": None,
              "irev": irev.sn, "differs": False, "difference": None, "missing": irev.sn is None,
              "unsure": SN in irev.unsure}]
    for f in EC8A_FIELDS:
        v = irev.fields.get(f.key)
        lines.append({"kind": "field", "key": f.key, "label": f.label, "number": f.number,
                      "agent": None, "irev": v, "differs": False, "difference": None,
                      "missing": v is None, "unsure": f.key in irev.unsure})
    for code in order:
        v = irev.parties.get(code)
        lines.append({"kind": "party", "key": code, "label": party_label(code), "number": None,
                      "agent": None, "irev": v, "differs": False, "difference": None,
                      "missing": v is None, "unsure": party_key(code) in irev.unsure})
    lines.append({"kind": TABLE_TOTAL, "key": TABLE_TOTAL, "label": "Total under the party table",
                  "number": None, "agent": None, "irev": irev.table_total, "differs": False,
                  "difference": None, "missing": irev.table_total is None,
                  "unsure": TABLE_TOTAL in irev.unsure})
    return lines


def form_lines(order: list[str]) -> list[dict[str, Any]]:
    """Every line of the sheet in EC8A order, with nothing read: the form for
    typing IReV figures by hand."""
    return _irev_only_lines(IrevSide(uuid.UUID(int=0)), order)


# --- The two sides, from the database ---------------------------------------------------


def current_version(db: Session, election_id: uuid.UUID, pu_id: uuid.UUID) -> ResultVersion | None:
    """The agent's current version, or None (no result, or it was rejected:
    there is no fallback to an earlier version)."""
    version = db.scalar(
        select(ResultVersion)
        .join(Result, Result.current_version_id == ResultVersion.id)
        .where(Result.election_id == election_id, Result.polling_unit_id == pu_id)
    )
    if version is None or version.status == ResultStatus.REJECTED:
        return None
    return version


def latest_document(db: Session, election_id: uuid.UUID, pu_id: uuid.UUID) -> IrevDocument | None:
    return db.scalar(
        select(IrevDocument)
        .where(IrevDocument.election_id == election_id, IrevDocument.polling_unit_id == pu_id,
               IrevDocument.status == IrevDocumentStatus.STORED)
        .order_by(IrevDocument.found_at.desc(), IrevDocument.created_at.desc())
        .limit(1)
    )


def latest_reading(db: Session, document_id: uuid.UUID) -> IrevReading | None:
    return db.scalar(
        select(IrevReading).where(IrevReading.document_id == document_id)
        .order_by(IrevReading.reading_number.desc()).limit(1)
    )


def agent_side(version: ResultVersion | None) -> AgentSide | None:
    if version is None:
        return None
    figures = version.figures
    return AgentSide(version.id, dict(figures["fields"]), dict(figures["parties"]),
                     list(figures["party_order"]), version.sn)


def irev_side(document: IrevDocument | None, reading: IrevReading | None) -> IrevSide | None:
    if document is None:
        return None
    if reading is None:
        return IrevSide(None)
    figures = reading.figures or {}
    return IrevSide(
        reading.id, dict(figures.get("fields") or {}), dict(figures.get("parties") or {}),
        reading.table_total, reading.sn, frozenset(reading.unsure or []),
        reading.source == IrevReadingSource.TYPED,
    )


# --- Keeping the comparison up to date -------------------------------------------------


def _election_parties(db: Session, election_id: uuid.UUID) -> list[str]:
    from app.models.election import Election
    from app.services.results import result_parties

    return result_parties(db.get(Election, election_id))


def refresh(db: Session, election_id: uuid.UUID, pu_id: uuid.UUID, *,
            because: str, actor_id: uuid.UUID | None = None) -> InecComparison | None:
    """Recompute one unit's comparison in the caller's transaction (the
    caller commits). Call it after writing the change, so a refresh running
    at the same time for the other side sees it: the comparison row is
    locked first, and whoever gets the lock second reads both sides as
    committed."""
    db.flush()
    now = _now()
    inserted = db.scalar(
        pg_insert(InecComparison)
        .values(id=uuid.uuid4(), election_id=election_id, polling_unit_id=pu_id,
                status=ComparisonStatus.NOT_ON_IREV, computed_at=now, status_changed_at=now)
        .on_conflict_do_nothing(constraint="uq_inec_comparisons_pu")
        .returning(InecComparison.id)
    )
    is_new = inserted is not None
    row = db.scalar(
        select(InecComparison)
        .where(InecComparison.election_id == election_id, InecComparison.polling_unit_id == pu_id)
        .with_for_update()
    )
    version = current_version(db, election_id, pu_id)
    document = latest_document(db, election_id, pu_id)
    reading = latest_reading(db, document.id) if document is not None else None
    order = None if version is not None else _election_parties(db, election_id)
    outcome = compare(agent_side(version), irev_side(document, reading), party_order=order)

    if outcome is None:
        # Neither side any more (the only result was rejected and nothing is
        # on IReV): no comparison. Its history stays in the audit log.
        if not is_new:
            audit_comparison(
                db, "inec.comparison_changed", election_id, pu_id, actor_id=actor_id,
                details={"because": because, "status_before": row.status.value,
                                        "status_after": None, "summary": ""},
            )
        db.delete(row)
        db.flush()
        return None

    version_id = version.id if version is not None else None
    reading_id = reading.id if reading is not None else None
    document_id = document.id if document is not None else None
    explanation = db.scalar(
        select(InecExplanation)
        .where(InecExplanation.election_id == election_id, InecExplanation.polling_unit_id == pu_id)
        .order_by(InecExplanation.created_at.desc()).limit(1)
    )
    still_explained = (
        explanation is not None
        and explanation.result_version_id == version_id
        and explanation.irev_reading_id == reading_id
        and explanation.irev_document_id == document_id
        and outcome.status != ComparisonStatus.MATCH
    )
    explanation_id = explanation.id if still_explained else None

    if not is_new and row.explanation_id is not None and explanation_id is None:
        audit_comparison(
            db, "inec.explanation_cleared", election_id, pu_id, actor_id=actor_id,
            details={"because": because, "explanation_id": str(row.explanation_id)},
        )
    if is_new or outcome.status != row.status:
        audit_comparison(
            db, "inec.comparison_changed", election_id, pu_id, actor_id=actor_id,
            details={"because": because, "status_before": None if is_new else row.status.value,
                     "status_after": outcome.status.value, "summary": outcome.summary},
        )
        row.status_changed_at = now
    row.status = outcome.status
    row.result_version_id = version_id
    row.irev_document_id = document_id
    row.irev_reading_id = reading_id
    row.lines = outcome.lines
    row.differing_lines = outcome.differing_lines
    row.max_difference = outcome.max_difference
    row.leader_agent = outcome.leader_agent
    row.leader_irev = outcome.leader_irev
    row.summary = outcome.summary
    row.figures_status, row.figures_gap = figures_status(version is not None, reading is not None, outcome.lines)
    row.explanation_id = explanation_id
    row.is_test_data = bool(document is not None and document.is_test_data)
    row.computed_at = now
    db.flush()
    return row


def comparison_key(election_id: uuid.UUID, pu_id: uuid.UUID) -> str:
    """The audit log's entity id for one unit's comparisons: the polling
    unit (the election is in the details). Stable, even if the row is
    removed and made again."""
    return str(pu_id)


def audit_comparison(db: Session, action: str, election_id: uuid.UUID, pu_id: uuid.UUID, *,
                     actor_id: uuid.UUID | None, details: dict[str, Any], ip: str | None = None) -> None:
    audit.record(db, action, actor_id=actor_id, entity_type="inec_comparison",
                 entity_id=comparison_key(election_id, pu_id), ip=ip,
                 details={"election_id": str(election_id), **details})


def status_label(row: InecComparison) -> str:
    return STATUS_LABELS[row.status]
