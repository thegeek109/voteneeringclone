import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import client_ip, get_db, not_found, require_admin, require_staff
from app.api.v1.schemas import AgentRef, PollingUnitRef, RowErrorOut
from app.models.agents import AgentAssignment
from app.models.auth import User
from app.models.geography import LGA, PollingUnit, SenatorialDistrict, State, Ward
from app.services import scope
from app.services.pu_import import ImportFileError, import_polling_units

router = APIRouter(tags=["Polling units"])

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


class AreaOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    polling_units: int
    assigned: int
    # The LGA's state: LGA names repeat across states (Surulere, Ifelodun, Nasarawa).
    state_name: str | None = None


class PollingUnitRow(BaseModel):
    polling_unit: PollingUnitRef
    agent: AgentRef | None
    assignment_id: uuid.UUID | None


class CoverageOut(BaseModel):
    senatorial_districts: int
    lgas: int
    wards: int
    polling_units: int


class ImportOut(BaseModel):
    ok: bool
    dry_run: bool
    rows: int
    created: int
    updated: int
    unchanged: int
    lgas_created: int
    wards_created: int
    not_in_file: int
    rows_with_errors: int
    error_count: int
    errors: list[RowErrorOut]


def resolve_day(db: Session, day_id: uuid.UUID | None) -> uuid.UUID | None:
    """The election day whose agent list a staff screen shows: the one asked
    for, else the day in progress, else the current day; None (the day-less
    assignments) when there are no election days."""
    from app.models.election import ElectionDay
    from app.services.agents import room_day

    if day_id is not None:
        if db.get(ElectionDay, day_id) is None:
            raise not_found("Election day not found.")
        return day_id
    day = room_day(db)
    return day.id if day is not None else None


def resolve_election(db: Session, election_id: uuid.UUID | None):
    """The election whose agent list a staff screen shows: the one asked for,
    else the current election; None (the day-less assignments) when there
    is none."""
    from app.models.election import Election
    from app.services.elections import current_election

    if election_id is not None:
        election = db.get(Election, election_id)
        if election is None:
            raise not_found("Election not found.")
        return election
    return current_election(db)


def _day_people(day_id: uuid.UUID | None):
    """Everyone on the day's agent lists, one row per person and polling unit
    (an agent covering several elections there counts once)."""
    from app.services.agents import day_clause

    return (select(AgentAssignment.agent_id.label("agent_id"),
                   AgentAssignment.polling_unit_id.label("polling_unit_id"))
            .where(AgentAssignment.ended_at.is_(None), day_clause(day_id)).distinct().subquery())


def _counts(db: Session, group_col, where, day_id: uuid.UUID | None) -> dict[uuid.UUID, tuple[int, int]]:
    """Per area: active polling units, and people on the day's agent lists."""
    people = _day_people(day_id)
    rows = db.execute(
        select(
            group_col,
            func.count(func.distinct(PollingUnit.id)),
            func.count(func.distinct(people.c.agent_id)),
        )
        .select_from(PollingUnit)
        .join(Ward, Ward.id == PollingUnit.ward_id)
        .outerjoin(people, people.c.polling_unit_id == PollingUnit.id)
        .where(PollingUnit.is_active.is_(True), where)
        .group_by(group_col)
    )
    return {gid: (pus, assigned) for gid, pus, assigned in rows}


@router.get("/coverage", response_model=CoverageOut)
def coverage(response: Response, db: Session = Depends(get_db)):
    """Public, for the sign-in page: how many districts, LGAs, wards and
    polling units the room covers. Counts only, from the imported INEC list;
    nothing about the client, agents or results."""
    def count(model) -> int:
        stmt = select(func.count()).select_from(model)
        if hasattr(model, "is_active"):
            stmt = stmt.where(model.is_active.is_(True))
        return int(db.scalar(stmt) or 0)

    response.headers["Cache-Control"] = "public, max-age=300"
    return CoverageOut(
        senatorial_districts=count(SenatorialDistrict),
        lgas=count(LGA),
        wards=count(Ward),
        polling_units=count(PollingUnit),
    )


class StateOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str


@router.get("/states", response_model=list[StateOut])
def list_states(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Every state, for the Staff screen's executive area picker."""
    return [StateOut(id=s.id, code=s.code, name=s.name)
            for s in db.scalars(select(State).order_by(State.code))]


@router.get("/lgas", response_model=list[AreaOut])
def list_lgas(
    q: str | None = Query(None, max_length=100, description="Type to find: part of the LGA's or its state's name."),
    limit: int | None = Query(None, ge=1, le=50, description="At most this many (with q: 20 if left out)."),
    day: uuid.UUID | None = Query(None, description="Election day whose agent list to use (default: the day in progress, else the current day)."),
    user: User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """LGAs in the reader's scope with their polling units and agents. With
    ``q``, the LGAs whose name or state's name holds it (nationally there are
    774, so pickers search rather than list)."""
    stmt = (select(LGA, State.name).join(State, State.id == LGA.state_id)
            .where(scope.lga_clause(db, user)).order_by(State.code, LGA.code))
    where = scope.polling_unit_clause(user)
    if q and q.strip():
        term = f"%{q.strip()}%"
        stmt = stmt.where(or_(LGA.name.ilike(term), State.name.ilike(term))).order_by(None).order_by(LGA.name, State.name)
        limit = limit or 20
    if limit:
        stmt = stmt.limit(limit)
    lgas = db.execute(stmt).all()
    if q and q.strip():
        where = and_(where, Ward.lga_id.in_([lga.id for lga, _ in lgas]))
    counts = _counts(db, Ward.lga_id, where, resolve_day(db, day))
    return [
        AreaOut(
            id=lga.id, code=lga.code, name=lga.name,
            polling_units=counts.get(lga.id, (0, 0))[0],
            assigned=counts.get(lga.id, (0, 0))[1],
            state_name=state,
        )
        for lga, state in lgas
    ]


@router.get("/lgas/{lga_id}/wards", response_model=list[AreaOut])
def list_wards(
    lga_id: uuid.UUID,
    day: uuid.UUID | None = Query(None, description="Election day whose agent list to use (default: the day in progress, else the current day)."),
    user: User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    lga = db.scalar(select(LGA).where(LGA.id == lga_id, scope.lga_clause(db, user)))
    if lga is None:
        raise not_found("LGA not found.")
    wards = db.scalars(
        select(Ward)
        .where(Ward.lga_id == lga.id, scope.ward_clause(user))
        .order_by(Ward.code)
    ).all()
    counts = _counts(
        db, Ward.id,
        and_(Ward.lga_id == lga.id, scope.polling_unit_clause(user)), resolve_day(db, day),
    )
    return [
        AreaOut(
            id=w.id, code=w.code, name=w.name,
            polling_units=counts.get(w.id, (0, 0))[0],
            assigned=counts.get(w.id, (0, 0))[1],
        )
        for w in wards
    ]


@router.get("/wards/{ward_id}/polling-units", response_model=list[PollingUnitRow])
def list_ward_polling_units(
    ward_id: uuid.UUID,
    day: uuid.UUID | None = Query(None, description="Election day whose agent list to use (default: the day in progress, else the current day)."),
    user: User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """The ward's polling units with the people on the day's agent lists:
    one row per person at a polling unit (several when its elections have
    different agents), one row with no agent when it has none."""
    from app.services.agents import day_clause

    ward = db.scalar(select(Ward).where(Ward.id == ward_id, scope.ward_clause(user)))
    if ward is None:
        raise not_found("Ward not found.")
    first = (select(AgentAssignment.agent_id, AgentAssignment.polling_unit_id,
                    func.min(cast(AgentAssignment.id, String)).label("assignment_id"))
             .where(AgentAssignment.ended_at.is_(None), day_clause(resolve_day(db, day)))
             .group_by(AgentAssignment.agent_id, AgentAssignment.polling_unit_id).subquery())
    rows = db.execute(
        select(PollingUnit, AgentAssignment)
        .join(Ward, Ward.id == PollingUnit.ward_id)
        .outerjoin(first, first.c.polling_unit_id == PollingUnit.id)
        .outerjoin(AgentAssignment, cast(AgentAssignment.id, String) == first.c.assignment_id)
        .options(joinedload(PollingUnit.ward).joinedload(Ward.lga))
        .where(
            PollingUnit.ward_id == ward.id,
            PollingUnit.is_active.is_(True),
            scope.polling_unit_clause(user),
        )
        .order_by(PollingUnit.full_code)
    ).all()
    return [
        PollingUnitRow(
            polling_unit=PollingUnitRef.of(pu),
            agent=AgentRef.of(a.agent) if a else None,
            assignment_id=a.id if a else None,
        )
        for pu, a in rows
    ]


@router.post("/polling-units/import", response_model=ImportOut)
def import_pus(
    request: Request,
    file: UploadFile = File(...),
    dry_run: bool = Query(True),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    content = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The file is larger than 10 MB.")
    try:
        result = import_polling_units(
            db, content, actor_id=user.id, dry_run=dry_run,
            filename=file.filename, ip=client_ip(request),
        )
    except ImportFileError as exc:
        raise HTTPException(422, str(exc))
    return ImportOut(
        ok=result.ok,
        dry_run=result.dry_run,
        rows=result.rows,
        created=result.created,
        updated=result.updated,
        unchanged=result.unchanged,
        lgas_created=result.lgas_created,
        wards_created=result.wards_created,
        not_in_file=result.not_in_file,
        rows_with_errors=result.rows_with_errors,
        error_count=result.error_count,
        errors=[RowErrorOut.of(e) for e in result.errors],
    )
