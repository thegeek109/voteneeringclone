"""Wrong sheet at upload (spec 8.23).

Before Send, the agent's phone asks whether the photo's sheet looks like the
right one: the same two header checks the server runs on every result
(C8_ELECTION_TYPE, C8_PU_CODE), on the photo's latest reading. If either
fails, the phone warns, and records the warning and what the agent did
(retook / sent anyway / left) here. A result sent anyway carries the warning's
id and arrives Flagged (``SENT_DESPITE_WARNING``).

Never blocks: no reading yet, an unreadable header, or a header that matches
means no warning, and the phone sends as before.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, joinedload

from app.models.auth import User
from app.models.election import Election
from app.models.evidence import EvidencePhoto
from app.models.geography import LGA, PollingUnit, Ward
from app.models.sheet_warnings import SheetWarning, SheetWarningOutcome
from app.services import audit
from app.services.checks import WRONG_SHEET_CODES, CheckContext, Kind, sheet_header_findings
from app.services.elections import settings_of
from app.services.scope import polling_unit_clause
from app.services.sheet_header import TYPE_LABELS, display_name

MAX_MESSAGE = 1000

OUTCOME_LABELS = {
    SheetWarningOutcome.RETOOK.value: "Retook the photo",
    SheetWarningOutcome.SENT_ANYWAY.value: "Sent anyway",
    SheetWarningOutcome.LEFT.value: "Left the screen",
    None: "No answer yet",
}


class SheetWarningError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class SheetLook:
    """What the photo's sheet looks like, when it is not the sheet it is being sent as."""

    codes: tuple[str, ...]
    # Election type labels the sheet names ("Senate"), when it names another one.
    looks_like: tuple[str, ...]
    sent_as: str | None  # label, "Presidential"
    sheet_pu_code: str | None  # the code read from the sheet's boxes, when it differs
    unsure: bool
    message: str  # for the agent, before Send

    def as_json(self) -> dict:
        return {"codes": list(self.codes), "looks_like": list(self.looks_like), "sent_as": self.sent_as,
                "sheet_pu_code": self.sheet_pu_code, "unsure": self.unsure}

    @property
    def summary(self) -> str:
        """For the room: "Senate sheet", "PU 31-12-02-007", or both."""
        return summary_of(self.as_json())


def summary_of(sheet: dict) -> str:
    parts = []
    if sheet.get("looks_like"):
        parts.append(" or ".join(sheet["looks_like"]) + " sheet")
    if sheet.get("sheet_pu_code"):
        parts.append(f"polling unit {sheet['sheet_pu_code']}")
    text = ", ".join(parts) if parts else "Not known"
    return text + (" (reading not sure)" if parts and sheet.get("unsure") else "")


def _reading(db: Session, photo: EvidencePhoto):
    # Imported here: results imports this module for the arrival finding.
    from app.services import results

    er = results._latest_reading(db, photo)
    return results._ocr_reading(er) if er is not None else None


def sheet_look(db: Session, photo: EvidencePhoto) -> SheetLook | None:
    """None unless the photo has been read and its header names another
    election or another polling unit than the one it is being sent for."""
    ocr = _reading(db, photo)
    if ocr is None:
        return None
    election: Election = photo.election
    pu: PollingUnit = photo.polling_unit
    sent = election.election_type.value if election.election_type else None
    ctx = CheckContext(settings=settings_of(election), assigned_pu_code=pu.full_code, assigned_pu_name=pu.name,
                       election_type=sent)
    found = [f for f in sheet_header_findings(ocr, ctx)
             if f.code in WRONG_SHEET_CODES and f.kind == Kind.CHECK_FAILED]
    if not found:
        return None
    by = {f.code: f for f in found}
    sent_label = TYPE_LABELS.get(sent or "")
    where = f"{pu.full_code} {display_name(pu.name)}"
    looks = tuple(TYPE_LABELS[t] for t in by["C8_ELECTION_TYPE"].details["named"]) if "C8_ELECTION_TYPE" in by else ()
    sheet_code = by["C8_PU_CODE"].details["read"] if "C8_PU_CODE" in by else None
    unsure = any(f.details.get("unsure") for f in found)
    lines = []
    if looks:
        lines.append(f"This looks like a {' or '.join(looks).upper()} result sheet. "
                     f"You are sending the {(sent_label or 'this election').upper()} result for {where}.")
    if sheet_code:
        lines.append(f"The polling unit code on this sheet reads {sheet_code}. "
                     f"You are sending the result for {where}.")
    if unsure:
        lines.append("The reading of the sheet may be wrong.")
    lines.append("Check the sheet. If it is the wrong one, take the photo of the right sheet.")
    return SheetLook(codes=tuple(by), looks_like=looks, sent_as=sent_label, sheet_pu_code=sheet_code,
                     unsure=unsure, message=" ".join(lines))


# --- Recording (the phone's outbox) ------------------------------------------------------------


@dataclass
class Recorded:
    warning: SheetWarning
    created: bool


def record(
    db: Session, agent: User, *, warning_id: uuid.UUID, photo_id: uuid.UUID, election_id: uuid.UUID,
    shown_at: datetime, message: str, outcome: str | None, outcome_at: datetime | None, ip: str | None,
) -> Recorded:
    """The warning the phone showed, and (in the same or a later call) what the
    agent did. Repeats find the same row; the first outcome stays. Commits."""
    photo = db.get(EvidencePhoto, photo_id)
    if photo is None or photo.uploaded_by_id != agent.id:
        raise SheetWarningError("Photo not found.", 404)
    if photo.election_id != election_id:
        raise SheetWarningError("This photo was taken for another election.", 422)
    if outcome is not None and outcome not in OUTCOME_LABELS:
        raise SheetWarningError("Unknown outcome.", 422)
    message = " ".join(message.split())[:MAX_MESSAGE]
    if not message:
        raise SheetWarningError("The warning's message is missing.", 422)

    warning = db.scalar(select(SheetWarning).where(SheetWarning.id == warning_id).with_for_update())
    created = False
    if warning is None:
        look = sheet_look(db, photo)
        election = photo.election
        warning = SheetWarning(
            id=warning_id, election_id=photo.election_id, polling_unit_id=photo.polling_unit_id,
            agent_id=agent.id, photo_id=photo.id, shown_at=shown_at,
            sent_as=election.election_type.value if election.election_type else None,
            sheet=look.as_json() if look else {}, message=message,
        )
        db.add(warning)
        db.flush()
        created = True
        audit.record(db, "sheet_warning.shown", actor_id=agent.id, entity_type="sheet_warning",
                     entity_id=warning.id, ip=ip,
                     details={"photo_id": str(photo.id), "pu_code": photo.polling_unit.full_code,
                              "codes": list(look.codes) if look else []})
    elif warning.agent_id != agent.id or warning.photo_id != photo.id:
        raise SheetWarningError("This warning id was already used for another photo.", 409)
    if outcome is not None and warning.outcome is None:
        warning.outcome = outcome
        warning.outcome_at = datetime.now(timezone.utc)
        audit.record(db, "sheet_warning.outcome", actor_id=agent.id, entity_type="sheet_warning",
                     entity_id=warning.id, ip=ip,
                     details={"outcome": outcome, "phone_at": outcome_at.isoformat() if outcome_at else None})
    db.commit()
    return Recorded(warning, created)


def check_for_result(db: Session, agent: User, warning_id: uuid.UUID | None, photo: EvidencePhoto | None) -> bool:
    """A result names the warning it was sent despite: it must be the agent's own
    warning for this photo, if the warning has arrived (the outbox may send the
    result first; the finding stands either way)."""
    if warning_id is None:
        return False
    warning = db.get(SheetWarning, warning_id)
    if warning is not None and (warning.agent_id != agent.id or (photo is not None and warning.photo_id != photo.id)):
        raise SheetWarningError("That warning is not for this photo.", 422)
    return True


# --- The room's list ------------------------------------------------------------------------


@dataclass
class Page:
    counts: dict[str, int]
    total: int
    rows: list[SheetWarning]


def listing(
    db: Session, user: User, election: Election, *, lga_id: uuid.UUID | None, outcome: str | None,
    page: int, page_size: int,
) -> Page:
    """Every warning shown for this election in the reader's scope, newest first."""
    base = (
        select(SheetWarning)
        .join(PollingUnit, PollingUnit.id == SheetWarning.polling_unit_id)
        .join(Ward, Ward.id == PollingUnit.ward_id)
        .where(SheetWarning.election_id == election.id, polling_unit_clause(user))
    )
    if lga_id is not None:
        base = base.where(Ward.lga_id == lga_id)
    counts = {key or "none": 0 for key in OUTCOME_LABELS}
    for key, n in db.execute(_counts(base)).all():
        counts[key or "none"] = n
    filtered = base
    if outcome == "none":
        filtered = filtered.where(SheetWarning.outcome.is_(None))
    elif outcome:
        filtered = filtered.where(SheetWarning.outcome == outcome)
    rows = db.scalars(
        filtered.options(joinedload(SheetWarning.agent),
                         joinedload(SheetWarning.polling_unit).joinedload(PollingUnit.ward).joinedload(Ward.lga))
        .order_by(SheetWarning.received_at.desc(), SheetWarning.id)
        .offset((page - 1) * page_size).limit(page_size)
    ).unique().all()
    return Page(counts=counts, total=sum(counts.values()), rows=list(rows))


def _counts(base):
    sub = base.with_only_columns(SheetWarning.outcome).subquery()
    return select(sub.c.outcome, func.count()).group_by(sub.c.outcome)


def lgas_in_scope(db: Session, user: User, election: Election) -> list[LGA]:
    """The LGAs that have warnings for this election, for the filter."""
    return list(db.scalars(
        select(LGA).join(Ward, Ward.lga_id == LGA.id).join(PollingUnit, PollingUnit.ward_id == Ward.id)
        .join(SheetWarning, and_(SheetWarning.polling_unit_id == PollingUnit.id,
                                 SheetWarning.election_id == election.id))
        .where(polling_unit_clause(user)).distinct().order_by(LGA.name)
    ).all())
