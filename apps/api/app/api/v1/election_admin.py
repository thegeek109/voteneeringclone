"""Admin > Elections: managing an election's whole life (spec 8.18).

Admins and super admins manage (counts, rename, make current); only super
admins see and use delete (403 for everyone else, and the plan is not shown
to them either). Coordinators and the legal team get 403 on all of it.

  GET    /elections/{id}/counts
  PATCH  /elections/{id}                      rename
  POST   /elections/{id}/current
  GET    /elections/{id}/delete-plan          super admin
  POST   /elections/{id}/delete               super admin
  GET    /election-days/{id}/delete-plan      super admin
  POST   /election-days/{id}/delete           super admin
  GET    /election-tombstones                 super admin
  POST   /election-tombstones/{id}/retry-files  super admin
"""

import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_db, require_admin, require_super_admin
from app.models.auth import User
from app.models.election import Election, ElectionDay, ElectionTombstone
from app.services import election_admin as service
from app.services.storage import StorageAdapter, get_storage

router = APIRouter(tags=["Election management"])


def storage() -> StorageAdapter:
    return get_storage()


def _fail(exc: service.AdminError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


def _election(db: Session, election_id: uuid.UUID) -> Election:
    e = db.get(Election, election_id)
    if e is None:
        raise HTTPException(404, "Election not found.")
    return e


def _day(db: Session, day_id: uuid.UUID) -> ElectionDay:
    d = db.get(ElectionDay, day_id)
    if d is None:
        raise HTTPException(404, "Election day not found.")
    return d


class CountsOut(BaseModel):
    election_id: uuid.UUID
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
    # Why the day's party list / this election's tracked parties can no
    # longer change (None: they can).
    party_lock: str | None
    tracked_lock: str | None


@router.get("/elections/{election_id}/counts", response_model=CountsOut)
def election_counts(election_id: uuid.UUID, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    c = service.counts(db, _election(db, election_id))
    return CountsOut(election_id=election_id, **c.__dict__)


class RenameIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


@router.patch("/elections/{election_id}", response_model=CountsOut)
def rename_election(election_id: uuid.UUID, body: RenameIn, request: Request, user: User = Depends(require_admin),
                    db: Session = Depends(get_db)):
    e = _election(db, election_id)
    try:
        service.rename(db, e, body.name, actor_id=user.id, ip=client_ip(request))
    except service.AdminError as exc:
        db.rollback()
        raise _fail(exc) from None
    db.commit()
    return CountsOut(election_id=election_id, **service.counts(db, e).__dict__)


@router.post("/elections/{election_id}/current", response_model=CountsOut)
def make_election_current(election_id: uuid.UUID, request: Request, user: User = Depends(require_admin),
                          db: Session = Depends(get_db)):
    e = _election(db, election_id)
    try:
        service.make_current(db, e, actor_id=user.id, ip=client_ip(request))
    except service.AdminError as exc:
        db.rollback()
        raise _fail(exc) from None
    db.commit()
    return CountsOut(election_id=election_id, **service.counts(db, e).__dict__)


# --- Deleting (super admins only) -------------------------------------------------------------------


class PlanLineOut(BaseModel):
    key: str
    label: str
    count: int


class PlanElectionOut(BaseModel):
    id: uuid.UUID
    name: str
    blocker: str | None


class DeletePlanOut(BaseModel):
    kind: str
    id: uuid.UUID
    name: str  # what must be typed, exactly
    is_test: bool
    # Why it cannot be deleted now, in words (None: it can).
    blocker: str | None
    lines: list[PlanLineOut]  # what will be removed (only the non-zero counts)
    elections: list[PlanElectionOut]
    files: int  # stored photo and INEC image files removed after the deletion
    kept: list[str]  # what is never removed


KEPT = ["Polling units, wards, local governments and every other national area", "Users (agents and staff)",
        "Political parties", "Other elections and days", "The audit log (a new entry records the deletion)",
        "A permanent record of this deletion (who, when, why, what was removed)"]


def _plan_out(p: service.DeletePlan) -> DeletePlanOut:
    lines = [PlanLineOut(key=k, label=label, count=p.counts.get(k, 0))
             for k, label in service.COUNT_LABELS.items() if p.counts.get(k, 0)]
    return DeletePlanOut(kind=p.kind, id=p.id, name=p.name, is_test=p.is_test, blocker=p.blocker, lines=lines,
                         elections=[PlanElectionOut(**e) for e in p.elections], files=p.files, kept=KEPT)


@router.get("/elections/{election_id}/delete-plan", response_model=DeletePlanOut)
def election_delete_plan(election_id: uuid.UUID, user: User = Depends(require_super_admin),
                         db: Session = Depends(get_db)):
    return _plan_out(service.election_plan(db, _election(db, election_id)))


@router.get("/election-days/{day_id}/delete-plan", response_model=DeletePlanOut)
def day_delete_plan(day_id: uuid.UUID, user: User = Depends(require_super_admin), db: Session = Depends(get_db)):
    return _plan_out(service.day_plan(db, _day(db, day_id)))


class DeleteIn(BaseModel):
    confirm_name: str = Field(min_length=1, max_length=300)
    reason: str = Field(min_length=3, max_length=500)


class TombstoneOut(BaseModel):
    id: uuid.UUID
    kind: str
    name: str
    election_type: str | None
    election_date: date
    is_test: bool
    elections: list[dict]
    counts: dict[str, int]
    reason: str
    deleted_by: str
    deleted_at: datetime
    files: int
    files_removed: int
    files_failed: int
    # In words: all files removed, or how many could not be (retry).
    files_note: str


def _tomb_out(db: Session, t: ElectionTombstone) -> TombstoneOut:
    who = db.get(User, t.deleted_by_id)
    failed = len(t.files_failed or [])
    total = len(t.storage_keys or [])
    note = ("No stored files." if total == 0 else
            f"All {total} stored files removed." if failed == 0 else
            f"{failed} of {total} stored files could not be removed. Retry to try them again.")
    return TombstoneOut(id=t.id, kind=t.kind, name=t.name, election_type=t.election_type,
                        election_date=t.election_date, is_test=t.is_test, elections=t.elections, counts=t.counts,
                        reason=t.reason, deleted_by=who.full_name if who else "?", deleted_at=t.deleted_at,
                        files=total, files_removed=t.files_removed, files_failed=failed, files_note=note)


@router.post("/elections/{election_id}/delete", response_model=TombstoneOut)
def delete_election(election_id: uuid.UUID, body: DeleteIn, request: Request,
                    user: User = Depends(require_super_admin), db: Session = Depends(get_db),
                    store: StorageAdapter = Depends(storage)):
    """Delete an election through the database's purge function: all or nothing,
    tombstone and audit entry first, then the stored files."""
    _election(db, election_id)
    try:
        done = service.delete_election(db, user, election_id, confirm_name=body.confirm_name, reason=body.reason,
                                       storage=store, ip=client_ip(request))
    except service.AdminError as exc:
        raise _fail(exc) from None
    return _tomb_out(db, done.tombstone)


@router.post("/election-days/{day_id}/delete", response_model=TombstoneOut)
def delete_day(day_id: uuid.UUID, body: DeleteIn, request: Request, user: User = Depends(require_super_admin),
               db: Session = Depends(get_db), store: StorageAdapter = Depends(storage)):
    _day(db, day_id)
    try:
        done = service.delete_day(db, user, day_id, confirm_name=body.confirm_name, reason=body.reason,
                                  storage=store, ip=client_ip(request))
    except service.AdminError as exc:
        raise _fail(exc) from None
    return _tomb_out(db, done.tombstone)


@router.get("/election-tombstones", response_model=list[TombstoneOut])
def tombstones(user: User = Depends(require_super_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(ElectionTombstone).order_by(ElectionTombstone.deleted_at.desc()).limit(200))
    return [_tomb_out(db, t) for t in rows]


@router.post("/election-tombstones/{tombstone_id}/retry-files", response_model=TombstoneOut)
def retry_files(tombstone_id: uuid.UUID, request: Request, user: User = Depends(require_super_admin),
                db: Session = Depends(get_db), store: StorageAdapter = Depends(storage)):
    t = db.get(ElectionTombstone, tombstone_id)
    if t is None:
        raise HTTPException(404, "Deletion record not found.")
    done = service.retry_files(db, user, t, store, client_ip(request))
    return _tomb_out(db, done.tombstone)
