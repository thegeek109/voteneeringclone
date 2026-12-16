"""Running an election's whole life from Admin > Elections (spec 8.18).

Built on the services the seed and the command line use (election_days:
create_day, set_day_parties, add_election, leave-out; seed-2027's areas from
the national areas); nothing here forks them. What this adds:

- create a day with its party list copied from another day (default: the
  latest real day that has one), and an election limited to chosen states
  (a test election: the test-election rule; a real Governorship or State House
  of Assembly election: every other state's areas left out, with the reason);
  a preview of what it would cover; both idempotent with a request id;
- rename an election, make an election current (its day too), counts per
  election, and locks: the party list cannot change once any election of the
  day has received a result or a photo (tracked parties: that election);
- delete an election or a day: only through the database's purge functions
  (migration f3b5d7e9a1c4), super admins only, never while a real day is live;
  then the stored files, after the commit, with what could not be removed kept
  on the tombstone for a retry.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import exists, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models.agents import AgentAssignment, AuditLog
from app.models.auth import User, UserRole
from app.models.collation import CoalitionAssignment, CollationPhoto, CollationResult
from app.models.election import (
    Election,
    ElectionConstituency,
    ElectionDay,
    ElectionDayParty,
    ElectionTombstone,
    ElectionType,
)
from app.models.evidence import EvidencePhoto
from app.models.geography import State, StateConstituency
from app.models.results import Result
from app.services import audit, coalition
from app.services import election_days as days
from app.services.storage import StorageAdapter

# A real election may be limited to chosen states by leaving the others out.
STATE_CHOICE = (ElectionType.GUBERNATORIAL, ElectionType.STATE_ASSEMBLY)
NOT_CHOSEN = "Not part of this election: its states were chosen when it was created."
LEFT_OUT_REASON_MAX = 200


class AdminError(Exception):
    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _request_seen(db: Session, action: str, request_id: uuid.UUID | None) -> str | None:
    """The id a repeated request (double click, retry) already created."""
    if request_id is None:
        return None
    return db.scalar(select(AuditLog.entity_id).where(AuditLog.action == action,
                                                      AuditLog.details["request_id"].astext == str(request_id))
                     .limit(1))


# --- Parties --------------------------------------------------------------------------------------


def copy_source(db: Session, exclude_id: uuid.UUID | None = None) -> ElectionDay | None:
    """The day to copy a party list from by default: the latest real day with one."""
    stmt = (select(ElectionDay).where(ElectionDay.is_test.is_(False),
                                      exists().where(ElectionDayParty.election_day_id == ElectionDay.id))
            .order_by(ElectionDay.day_date.desc()))
    if exclude_id is not None:
        stmt = stmt.where(ElectionDay.id != exclude_id)
    return db.scalar(stmt.limit(1))


def received(db: Session, election_id: uuid.UUID) -> bool:
    """A result, a photo or a collation sheet has arrived for the election."""
    return bool(db.scalar(select(
        exists().where(Result.election_id == election_id)
        | exists().where(EvidencePhoto.election_id == election_id)
        | exists().where(CollationResult.election_id == election_id)
        | exists().where(CollationPhoto.election_id == election_id))))


def party_lock(db: Session, day: ElectionDay) -> str | None:
    """Why the day's party list can no longer change, or None."""
    got = [e for e in days.ordered(day.elections) if received(db, e.id)]
    if not got:
        return None
    names = ", ".join(e.name for e in got)
    return (f"The party list is locked: {names} {'has' if len(got) == 1 else 'have'} received results or photos. "
            "The ballot the agents read from cannot change after that.")


def tracked_lock(db: Session, election: Election) -> str | None:
    if not received(db, election.id):
        return None
    return (f"The tracked parties are locked: {election.name} has received results or photos, and they were "
            "sent with this list.")


def set_day_parties(db: Session, day: ElectionDay, parties: list[tuple[str, str]], *, actor_id: uuid.UUID,
                    ip: str | None) -> None:
    lock = party_lock(db, day)
    if lock:
        raise AdminError(lock, 409)
    days.set_day_parties(db, day, parties, actor_id=actor_id, ip=ip)


def set_tracked(db: Session, election: Election, codes: list[str], *, actor_id: uuid.UUID, ip: str | None) -> None:
    lock = tracked_lock(db, election)
    if lock:
        raise AdminError(lock, 409)
    days.set_tracked(db, election, codes, actor_id=actor_id, ip=ip)


# --- Creating -------------------------------------------------------------------------------------


def create_day(db: Session, *, name: str, day_date: date, is_test: bool, starts_at=None, late_at=None, ends_at=None,
               parties_from: ElectionDay | None, request_id: uuid.UUID | None, actor_id: uuid.UUID,
               ip: str | None) -> tuple[ElectionDay, bool]:
    """A new day with the party list of ``parties_from`` (default: the latest
    real day with one). A repeated request returns the first day (False)."""
    seen = _request_seen(db, "election_day.create_request", request_id)
    if seen is not None:
        day = db.get(ElectionDay, uuid.UUID(seen))
        if day is not None:
            return day, False
    source = parties_from or copy_source(db)
    day = days.create_day(db, name=name, day_date=day_date, starts_at=starts_at, late_at=late_at, ends_at=ends_at,
                          is_test=is_test, actor_id=actor_id, ip=ip)
    if source is not None and source.parties:
        days.set_day_parties(db, day, [(p.party.party_code, p.party.party_name) for p in source.parties],
                             actor_id=actor_id, ip=ip)
    audit.record(db, "election_day.create_request", actor_id=actor_id, entity_type="election_day", entity_id=day.id,
                 ip=ip, details={"request_id": str(request_id) if request_id else None,
                                 "parties_from": source.name if source is not None else None})
    return day, True


def resolve_states(db: Session, raw: list[str]) -> list[State]:
    out: list[State] = []
    for item in raw:
        key = (item or "").strip()
        if not key:
            continue
        found = db.scalar(select(State).where((State.code == key.zfill(2)) | (func.upper(State.name) == key.upper())))
        if found is None:
            raise AdminError(f"There is no state {key!r}.")
        if found not in out:
            out.append(found)
    return out


def _check_add(day: ElectionDay, election_type: ElectionType, election_date: date | None,
               states: list[State]) -> None:
    if election_type not in days.TYPE_LABEL:
        raise AdminError("Choose Presidential, Senate, House of Representatives, Governorship or "
                         "State House of Assembly.")
    if election_date is not None and election_date != day.day_date:
        raise AdminError(f"An election is held on its day's date ({days.day_label(day)}). To hold it on "
                         f"{election_date:%a %d %b %Y}, add it to a day with that date, or move this day.")
    if any(e.election_type == election_type for e in day.elections):
        raise AdminError(f"{days.day_label(day)} already has a {days.TYPE_LABEL[election_type]} election.", 409)
    # The states rule first, so a real election limited to states is refused
    # for that reason whatever else is missing (as before this screen).
    if states and not day.is_test and election_type not in STATE_CHOICE:
        raise AdminError(f"Only a test election, or a real Governorship or State House of Assembly election, can be "
                         f"limited to chosen states. A real {days.TYPE_LABEL[election_type]} election covers all "
                         "its areas.")
    if not day.parties:
        raise AdminError("This day has no party list yet. Set its parties first (or copy them from another day).")


def _state_of_area(db: Session, area: ElectionConstituency) -> uuid.UUID | None:
    if area.state_id is not None:
        return area.state_id
    if area.state_constituency_id is not None:
        return db.scalar(select(StateConstituency.state_id).where(StateConstituency.id == area.state_constituency_id))
    return None


def _add(db: Session, day: ElectionDay, election_type: ElectionType, name: str | None, states: list[State], *,
         actor_id: uuid.UUID, ip: str | None) -> Election:
    if day.is_test or not states:
        return days.add_election(db, day, election_type, name=name, states=states or None, actor_id=actor_id, ip=ip)
    election = days.add_election(db, day, election_type, name=name, actor_id=actor_id, ip=ip)
    keep = {s.id for s in states}
    now, gone = _now(), 0
    for area in db.scalars(select(ElectionConstituency).where(ElectionConstituency.election_id == election.id)):
        if area.not_contested_reason is None and _state_of_area(db, area) not in keep:
            area.left_out_at, area.left_out_reason, area.left_out_by_id = now, NOT_CHOSEN, actor_id
            gone += 1
    db.flush()
    audit.record(db, "election.areas_left_out", actor_id=actor_id, entity_type="election", entity_id=election.id,
                 ip=ip, details={"election": election.name, "reason": NOT_CHOSEN, "areas": gone,
                                 "states_kept": sorted(s.name for s in states)})
    return election


@dataclass
class Coverage:
    areas: int
    left_out: int
    not_contested: int
    polling_units: int
    name: str


def coverage(db: Session, election: Election) -> Coverage:
    from app.services.results_national import polling_units_in

    left_col = ElectionConstituency.left_out_at.is_not(None)
    nc_col = ElectionConstituency.not_contested_reason.is_not(None)
    rows = db.execute(select(left_col, nc_col, func.count())
                      .where(ElectionConstituency.election_id == election.id).group_by(left_col, nc_col)).all()
    areas = sum(n for left, nc, n in rows if not left and not nc)
    left = sum(n for left, nc, n in rows if left)
    nc = sum(n for left, ncs, n in rows if ncs and not left)
    from app.models.geography import PollingUnit

    pus = db.scalar(polling_units_in(election, None, {}).with_only_columns(func.count(PollingUnit.id))) or 0
    return Coverage(areas=areas, left_out=left, not_contested=nc, polling_units=int(pus), name=election.name)


def preview(db: Session, day: ElectionDay, election_type: ElectionType, name: str | None,
            states: list[State]) -> Coverage:
    """What adding the election would cover: done for real inside a savepoint,
    measured, and rolled back, so the numbers come from the very services
    that create it."""
    _check_add(day, election_type, None, states)
    nested = db.begin_nested()
    try:
        election = _add(db, day, election_type, name, states, actor_id=None, ip=None)  # type: ignore[arg-type]
        return coverage(db, election)
    except days.ElectionDayError as exc:
        raise AdminError(exc.message, exc.status_code) from None
    finally:
        nested.rollback()
        db.expire(day)


def add_election(db: Session, day: ElectionDay, election_type: ElectionType, *, name: str | None,
                 election_date: date | None, states: list[State], request_id: uuid.UUID | None,
                 actor_id: uuid.UUID, ip: str | None) -> tuple[Election, bool]:
    seen = _request_seen(db, "election.create_request", request_id)
    if seen is not None:
        election = db.get(Election, uuid.UUID(seen))
        if election is not None:
            return election, False
    _check_add(day, election_type, election_date, states)
    try:
        election = _add(db, day, election_type, name, states, actor_id=actor_id, ip=ip)
    except days.ElectionDayError as exc:
        raise AdminError(exc.message, exc.status_code) from None
    audit.record(db, "election.create_request", actor_id=actor_id, entity_type="election", entity_id=election.id,
                 ip=ip, details={"request_id": str(request_id) if request_id else None,
                                 "states": sorted(s.name for s in states)})
    return election, True


# --- Managing -------------------------------------------------------------------------------------


def rename(db: Session, election: Election, name: str, *, actor_id: uuid.UUID, ip: str | None) -> None:
    clean = " ".join((name or "").split())
    if not clean:
        raise AdminError("Give the election a name.")
    if len(clean) > 200:
        raise AdminError("Keep the name to 200 characters.")
    if election.is_test:
        clean = days.test_name(clean)
    if clean == election.name:
        return
    clash = select(Election.id).where(func.lower(Election.name) == clean.lower(), Election.id != election.id)
    if election.election_day_id is not None:
        clash = clash.where(Election.election_day_id == election.election_day_id)
    if db.scalar(clash.limit(1)):
        raise AdminError("Another election of this day already has that name.", 409)
    before = election.name
    election.name = clean
    db.flush()
    audit.record(db, "election.renamed", actor_id=actor_id, entity_type="election", entity_id=election.id, ip=ip,
                 details={"before": before, "after": clean})


def make_current(db: Session, election: Election, *, actor_id: uuid.UUID, ip: str | None) -> None:
    """The room's default election. Its day becomes the current day (the
    existing rule), then this election, not the day's first, is the current
    one. Never a test election or an archived one."""
    if election.is_test:
        raise AdminError("A test election cannot be current: the room never opens on a test election.", 409)
    if election.archived_at is not None:
        raise AdminError("An archived election cannot be current. Put it back first.", 409)
    if election.election_day_id is not None:
        day = db.get(ElectionDay, election.election_day_id)
        try:
            days.make_current(db, day, actor_id=actor_id, ip=ip)
        except days.ElectionDayError as exc:
            raise AdminError(exc.message, exc.status_code) from None
    db.execute(update(Election).where(Election.id != election.id, Election.is_current.is_(True))
               .values(is_current=False))
    db.flush()
    election.is_current = True
    db.flush()
    audit.record(db, "election.made_current", actor_id=actor_id, entity_type="election", entity_id=election.id,
                 ip=ip, details={"election": election.name})


@dataclass
class Counts:
    areas: int
    left_out: int
    not_contested: int
    polling_units: int
    polling_unit_agents: int
    ward_agents: int
    lga_agents: int
    results: int
    collation_results: int
    photos: int
    received: bool
    party_lock: str | None
    tracked_lock: str | None


def counts(db: Session, election: Election) -> Counts:
    c = coverage(db, election)
    pu_agents = db.scalar(select(func.count()).select_from(AgentAssignment).where(
        AgentAssignment.election_id == election.id, AgentAssignment.ended_at.is_(None))) or 0
    by_level = {"ward": 0, "lga": 0}
    if election.election_day_id is not None:
        for level, n in db.execute(select(CoalitionAssignment.level, func.count()).where(
                CoalitionAssignment.election_day_id == election.election_day_id,
                CoalitionAssignment.ended_at.is_(None)).group_by(CoalitionAssignment.level)):
            if coalition.has_level(election, level):
                by_level[level] = n
    results = db.scalar(select(func.count()).select_from(Result).where(Result.election_id == election.id)) or 0
    sheets = db.scalar(select(func.count()).select_from(CollationResult)
                       .where(CollationResult.election_id == election.id)) or 0
    photos = (db.scalar(select(func.count()).select_from(EvidencePhoto).where(EvidencePhoto.election_id == election.id))
              or 0) + (db.scalar(select(func.count()).select_from(CollationPhoto)
                                 .where(CollationPhoto.election_id == election.id)) or 0)
    day = db.get(ElectionDay, election.election_day_id) if election.election_day_id else None
    return Counts(areas=c.areas, left_out=c.left_out, not_contested=c.not_contested, polling_units=c.polling_units,
                  polling_unit_agents=pu_agents, ward_agents=by_level["ward"], lga_agents=by_level["lga"],
                  results=results, collation_results=sheets, photos=photos,
                  received=bool(results or sheets or photos),
                  party_lock=party_lock(db, day) if day else None, tracked_lock=tracked_lock(db, election))


# --- Deleting -------------------------------------------------------------------------------------

# What each count is called in the dialog, in the order shown.
COUNT_LABELS = {
    "elections": "elections",
    "areas": "areas (constituencies, states)",
    "agent_assignments": "polling-unit agent assignments",
    "coalition_assignments": "ward and local government agent assignments",
    "day_list_assignments": "older per-day list rows",
    "results": "polling-unit results",
    "result_versions": "result versions",
    "result_reviews": "review actions",
    "photos": "result-sheet photos",
    "ocr_readings": "photo readings",
    "collation_results": "ward and local government sheets",
    "collation_result_versions": "sheet versions",
    "collation_photos": "collation sheet photos",
    "collation_readings": "collation sheet readings",
    "check_ins": "check-ins",
    "status_updates": "accreditation and voting taps",
    "calls": "recorded calls to agents",
    "sheet_warnings": "wrong-sheet warnings shown to agents",
    "exec_trend_points": "executive lead-over-time points",
    "irev_documents": "INEC (IReV) images",
    "irev_readings": "readings of INEC images",
    "irev_postings": "IReV postings seen",
    "irev_wards": "IReV ward links",
    "irev_sources": "IReV link",
    "inec_comparisons": "INEC comparisons",
    "inec_explanations": "INEC difference explanations",
    "escalations": "escalations",
    "escalation_events": "escalation history entries",
    "agent_list_uploads": "agent list uploads",
}


@dataclass
class DeletePlan:
    kind: str  # election | day
    id: uuid.UUID
    name: str
    is_test: bool
    blocker: str | None
    counts: dict[str, int]
    elections: list[dict[str, Any]] = field(default_factory=list)
    files: int = 0


def _require_super_admin(user: User) -> None:
    if user.role != UserRole.SUPER_ADMIN:
        raise AdminError("Only a super admin can delete an election.", 403)


def election_plan(db: Session, election: Election) -> DeletePlan:
    got = db.execute(text("SELECT election_purge_counts(:e), election_purge_blocker(:e, false), "
                          "jsonb_array_length(_purge_storage_keys(:e))"), {"e": election.id}).one()
    return DeletePlan(kind="election", id=election.id, name=election.name, is_test=election.is_test,
                      blocker=got[1], counts={k: int(v) for k, v in got[0].items()},
                      elections=[{"id": str(election.id), "name": election.name, "blocker": got[1]}], files=got[2])


def day_plan(db: Session, day: ElectionDay) -> DeletePlan:
    total: dict[str, int] = {}
    listed, blockers, files = [], [], 0
    for e in days.ordered(day.elections):
        got = db.execute(text("SELECT election_purge_counts(:e), election_purge_blocker(:e, true), "
                              "jsonb_array_length(_purge_storage_keys(:e))"), {"e": e.id}).one()
        for k, v in got[0].items():
            total[k] = total.get(k, 0) + int(v)
        listed.append({"id": str(e.id), "name": e.name, "blocker": got[1]})
        files += got[2]
        if got[1]:
            blockers.append(f"{e.name}: {got[1]}")
    total["elections"] = len(listed)
    total["coalition_assignments"] = db.scalar(select(func.count()).select_from(CoalitionAssignment)
                                               .where(CoalitionAssignment.election_day_id == day.id)) or 0
    total["day_list_assignments"] = db.scalar(select(func.count()).select_from(AgentAssignment).where(
        AgentAssignment.election_day_id == day.id, AgentAssignment.election_id.is_(None))) or 0
    from app.models.agents import AgentListUpload

    total["agent_list_uploads"] = db.scalar(select(func.count()).select_from(AgentListUpload)
                                            .where(AgentListUpload.election_day_id == day.id)) or 0
    blocker = None
    if day.is_current:
        blocker = "This is the current day. Make another day current first."
    elif not day.is_test and day.starts_at <= _now() < day.ends_at:
        blocker = "This election day is in progress. A real day cannot be deleted while it is live."
    elif blockers:
        blocker = " ".join(blockers)
    return DeletePlan(kind="day", id=day.id, name=day.name, is_test=day.is_test, blocker=blocker, counts=total,
                      elections=listed, files=files)


@dataclass
class Deleted:
    tombstone: ElectionTombstone
    files_removed: int
    files_failed: list[str]


def _purge(db: Session, sql: str, params: dict[str, Any]) -> uuid.UUID:
    try:
        out = db.execute(text(sql), params).scalar_one()
        db.commit()
    except DBAPIError as exc:
        db.rollback()
        message = str(getattr(exc.orig, "diag", None) and exc.orig.diag.message_primary or exc.orig)
        if message.startswith("purge: "):
            text_ = message.removeprefix("purge: ")
            raise AdminError(text_[0].upper() + text_[1:], 403 if "super admin" in text_ else 409) from None
        raise
    return uuid.UUID(out["tombstone_id"])


def remove_files(db: Session, tombstone: ElectionTombstone, storage: StorageAdapter, keys: list[str] | None = None,
                 *, actor_id: uuid.UUID | None, ip: str | None) -> Deleted:
    """Remove the stored files of a deleted election (after its database
    commit). What fails stays on the tombstone, said in words, for a retry."""
    keys = list(tombstone.storage_keys if keys is None else keys)
    failed: list[str] = []
    removed = 0
    for key in keys:
        try:
            storage.remove(key)
            removed += 1
        except Exception:  # noqa: BLE001 - every failure is kept for a retry
            failed.append(key)
    tombstone.files_removed = tombstone.files_removed + removed
    tombstone.files_failed = failed
    tombstone.files_checked_at = _now()
    audit.record(db, "election.files_removed", actor_id=actor_id, entity_type="election_tombstone",
                 entity_id=tombstone.id, ip=ip, details={"removed": removed, "failed": len(failed)})
    db.commit()
    return Deleted(tombstone, removed, failed)


def delete_election(db: Session, user: User, election_id: uuid.UUID, *, confirm_name: str, reason: str,
                    storage: StorageAdapter, ip: str | None) -> Deleted:
    _require_super_admin(user)
    tomb_id = _purge(db, "SELECT purge_election(:e, :a, :r, :c, :ip)",
                     {"e": election_id, "a": user.id, "r": reason, "c": confirm_name, "ip": ip})
    return remove_files(db, db.get(ElectionTombstone, tomb_id), storage, actor_id=user.id, ip=ip)


def delete_day(db: Session, user: User, day_id: uuid.UUID, *, confirm_name: str, reason: str,
               storage: StorageAdapter, ip: str | None) -> Deleted:
    _require_super_admin(user)
    tomb_id = _purge(db, "SELECT purge_election_day(:d, :a, :r, :c, :ip)",
                     {"d": day_id, "a": user.id, "r": reason, "c": confirm_name, "ip": ip})
    return remove_files(db, db.get(ElectionTombstone, tomb_id), storage, actor_id=user.id, ip=ip)


def retry_files(db: Session, user: User, tombstone: ElectionTombstone, storage: StorageAdapter,
                ip: str | None) -> Deleted:
    _require_super_admin(user)
    return remove_files(db, tombstone, storage, keys=list(tombstone.files_failed), actor_id=user.id, ip=ip)
