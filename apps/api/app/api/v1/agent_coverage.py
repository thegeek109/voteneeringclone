"""The Agents screen: coverage for one election along its Results path (e.g.
Senate: Nigeria > zone > senatorial district > LGA > ward), then the ward's
agent table. Staff (coordinators within their area)."""

import csv
import io
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_db, not_found, require_admin, require_staff
from app.api.v1.agents import election_chips
from app.api.v1.geography import resolve_election
from app.api.v1.schemas import AgentOut, PollingUnitRef
from app.models.agents import AgentAssignment
from app.models.auth import User
from app.models.election import Election
from app.models.geography import State
from app.services import agent_coverage as service
from app.services import calls as call_service
from app.services.election_days import day_label, short_label
from app.services.elections import election_type_key
from app.services.test_elections import export_heading, export_name

router = APIRouter(tags=["Agents and assignments"])


class ElectionOut(BaseModel):
    id: uuid.UUID
    name: str
    type: str
    short_label: str  # "Senate"
    day_id: uuid.UUID | None
    day_label: str | None
    # The day is being held now ("not reached" is counted only then).
    in_progress: bool


class CountsOut(BaseModel):
    polling_units: int
    with_agent: int
    without_agent: int
    pin_issued: int
    signed_in: int
    # Called at least once but no Reached call in the last 2 hours; null when
    # the day is not open. Agents nobody has called yet are in never_called.
    not_reached: int | None
    never_called: int | None = None


class CrumbOut(BaseModel):
    level: str
    id: uuid.UUID | None
    name: str


class ChildOut(BaseModel):
    level: str
    id: uuid.UUID
    code: str
    name: str
    counts: CountsOut
    below: int
    # Districts and constituencies: their state (cards are grouped by it).
    state_name: str | None = None
    # An LGA only partly inside the constituency in view ("part of LGA").
    partial: bool = False


class MutedOut(BaseModel):
    level: str
    id: uuid.UUID
    name: str
    reason: str
    state_name: str | None = None


class WardAgentOut(BaseModel):
    polling_unit: PollingUnitRef
    agent: AgentOut  # with every election they cover there that day (chips)
    notes: str | None


class CoverageOut(BaseModel):
    election: ElectionOut
    path: list[str]
    level: str
    child_level: str
    child_label: str
    crumbs: list[CrumbOut]
    area: CountsOut
    children: list[ChildOut]
    # Areas of the election here with no figures: left out (reason), and for
    # the governorship the states with no election on this day.
    left_out: list[MutedOut] = []
    not_contested: list[MutedOut] = []
    # Ward level: the election's agents; everyone on the day's lists at the
    # ward's polling units (each person once per polling unit, with their
    # elections); and its polling units with no agent for the election.
    agents: list[WardAgentOut] | None = None
    day_agents: list[WardAgentOut] | None = None
    no_agent: list[PollingUnitRef] | None = None
    home: list[CrumbOut] | None
    moved_home: bool


class StateOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    polling_units: int


class UncoveredPuOut(BaseModel):
    code: str
    name: str


class UncoveredWardOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    polling_units: list[UncoveredPuOut]


class UncoveredLgaOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    count: int
    wards: list[UncoveredWardOut]


class UncoveredOut(BaseModel):
    election: ElectionOut
    state: StateOut
    total: int
    lgas: list[UncoveredLgaOut]


def _election_out(e: Election) -> ElectionOut:
    day = e.election_day
    return ElectionOut(id=e.id, name=e.name, type=election_type_key(e), short_label=short_label(e),
                       day_id=day.id if day else None, day_label=day_label(day) if day else None,
                       in_progress=service.is_open(e))


def _counts(c: service.Counts) -> CountsOut:
    return CountsOut(polling_units=c.polling_units, with_agent=c.with_agent, without_agent=c.without_agent,
                     pin_issued=c.pin_issued, signed_in=c.signed_in, not_reached=c.not_reached,
                     never_called=c.never_called)


def _election(db: Session, election_id: uuid.UUID | None) -> Election:
    e = resolve_election(db, election_id)
    if e is None:
        raise not_found("There is no election yet.")
    return e


def _parents(within: list[str]) -> dict[str, uuid.UUID]:
    out = {}
    for item in within:
        name, _, value = item.partition(":")
        try:
            out[name] = uuid.UUID(value)
        except ValueError:
            raise HTTPException(422, f"within={item!r}: give level:id.") from None
    return out


def _crumb(c) -> CrumbOut:
    return CrumbOut(level=c.level, id=c.id, name=c.name)


def _muted(m) -> MutedOut:
    return MutedOut(level=m.level, id=m.id, name=m.name, reason=m.reason, state_name=m.state_name)


def _ward_agents(db: Session, assignments: list[AgentAssignment]) -> list[WardAgentOut]:
    ids = [a.id for a in assignments]
    loaded = {a.id: a for a in db.query(AgentAssignment).filter(AgentAssignment.id.in_(ids)).options(
        joinedload(AgentAssignment.agent), joinedload(AgentAssignment.polling_unit))} if ids else {}
    last = call_service.last_calls(db, [a.agent_id for a in loaded.values()])
    chips = election_chips(db, [(a.agent, a) for a in loaded.values()])
    return [WardAgentOut(polling_unit=PollingUnitRef.of(loaded[i].polling_unit),
                         agent=AgentOut.of(loaded[i].agent, loaded[i], last.get(loaded[i].agent_id),
                                           chips.get(loaded[i].agent_id)),
                         notes=loaded[i].notes) for i in ids]


@router.get("/agent-coverage", response_model=CoverageOut)
def coverage(
    election: uuid.UUID | None = Query(None, description="The election (default: the current one)."),
    within: list[str] = Query(default_factory=list, description="The area as level:id, with its parents"),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """One area of the election's coverage and its child areas; at a ward, the
    agent tables and the polling units with no agent for the election."""
    e = _election(db, election)
    parents = _parents(within)
    try:
        v = service.view(db, e, user, parents)
    except service.CoverageError as exc:
        raise HTTPException(exc.status_code, exc.message) from None
    out = CoverageOut(
        election=_election_out(e), path=list(v.path), level=v.level, child_level=v.child_level,
        child_label=service.LABEL[v.child_level], crumbs=[_crumb(c) for c in v.crumbs], area=_counts(v.area),
        children=[ChildOut(level=c.level, id=c.id, code=c.code, name=c.name, counts=_counts(c.counts),
                           below=c.below, state_name=c.state_name, partial=c.partial) for c in v.children],
        left_out=[_muted(m) for m in v.left_out], not_contested=[_muted(m) for m in v.not_contested],
        home=[_crumb(c) for c in v.home] if v.home is not None else None, moved_home=v.moved_home,
    )
    if v.child_level == "polling_unit":
        here = {c.level: c.id for c in v.crumbs if c.id is not None}
        rows = service.ward_rows(db, e, user, here)
        out.no_agent = [PollingUnitRef.of(pu) for pu, a in rows if a is None]
        out.agents = _ward_agents(db, [a for _, a in rows if a is not None])
        out.day_agents = _ward_agents(db, service.ward_day_rows(db, e, user, here))
    return out


@router.get("/agent-coverage/uncovered", response_model=UncoveredOut)
def coverage_uncovered(election: uuid.UUID, state: uuid.UUID, user: User = Depends(require_admin),
                       db: Session = Depends(get_db)):
    """Setup > Agent lists: the state's polling units with no agent for the
    election, by LGA and ward."""
    e = _election(db, election)
    s = db.get(State, state)
    if s is None:
        raise not_found("State not found.")
    lgas: dict[uuid.UUID, UncoveredLgaOut] = {}
    wards: dict[uuid.UUID, UncoveredWardOut] = {}
    total = 0
    for lga_id, lga_code, lga_name, ward_id, ward_code, ward_name, code, name in service.uncovered(db, e, user, s.id):
        total += 1
        lga = lgas.setdefault(lga_id, UncoveredLgaOut(id=lga_id, code=lga_code, name=lga_name, count=0, wards=[]))
        lga.count += 1
        if ward_id not in wards:
            wards[ward_id] = UncoveredWardOut(id=ward_id, code=ward_code, name=ward_name, polling_units=[])
            lga.wards.append(wards[ward_id])
        wards[ward_id].polling_units.append(UncoveredPuOut(code=code, name=name))
    return UncoveredOut(election=_election_out(e),
                        state=StateOut(id=s.id, code=s.code, name=s.name,
                                       polling_units=service.state_count(db, e, user, s.id)),
                        total=total, lgas=list(lgas.values()))


@router.get("/agent-coverage/download.csv")
def coverage_download(
    election: uuid.UUID | None = None,
    within: list[str] = Query(default_factory=list),
    only: str = Query("agents", pattern="^(agents|uncovered|all)$"),
    user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    """The area's agents for the election (or its polling units with no agent,
    or both) as CSV. Admins only: the file holds phone numbers."""
    e = _election(db, election)
    out = io.StringIO()
    w = csv.writer(out)
    heading = export_heading(e)
    if heading:
        w.writerow(heading)
    w.writerow(["state", "lga", "ward", "pu_code", "pu_name", "election", "name", "phone", "pin_issued",
                "signed_in", "notes"])
    label = short_label(e)
    try:
        rows = service.rows_for_download(db, e, user, _parents(within))
    except KeyError as exc:
        raise HTTPException(422, f"{exc.args[0]!r} is not a level.") from None
    for state, lga, ward, code, pu_name, name, phone, pin, signed, notes in rows:
        if (only == "agents" and name is None) or (only == "uncovered" and name is not None):
            continue
        w.writerow([state, lga, ward, code, pu_name, label, name or "", phone or "",
                    "" if name is None else ("yes" if pin else "no"),
                    "" if name is None else ("yes" if signed else "no"), notes or ""])
    slug = label.lower().replace(" ", "-")
    filename = export_name(e, f"{only}-{slug}-{e.election_date.isoformat()}.csv")
    return Response(out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})
