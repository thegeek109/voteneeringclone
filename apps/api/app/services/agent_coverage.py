"""Agent coverage for one election, along that election's Results path.

The Agents screen drills down exactly like Results (Presidential: zone >
state > LGA > ward; Senate: zone > senatorial district > LGA > ward; House of
Representatives: zone > state > federal constituency > LGA > ward;
Governorship: state > LGA > ward; State House of Assembly: state > state
constituency > ward), but shows coverage, not votes: how many polling units
that vote in the election have an agent on its list, how many of those
agents have a PIN and have signed in, and (while the day is open) how many
nobody has reached by phone in the last 2 hours. The polling units, the
path bar, a coordinator's home area, partial LGAs and the areas left out or
with no election come from the Results drill-down, so the two always agree.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import String, and_, case, cast, func, select
from sqlalchemy.orm import Session

from app.models.agents import AgentAssignment
from app.models.auth import User
from app.models.calls import AgentCall, CallOutcome
from app.models.election import Election
from app.models.geography import LGA, PollingUnit, State, Ward
from app.services import calls as call_service
from app.services import results_national as drill
from app.services.agents import list_clause
from app.services.election_areas import path_of
from app.services.election_days import LEVEL_LABEL

LABEL = {"nigeria": "Nigeria", "zone": "Geopolitical zones", "state": "States",
         "senatorial_district": "Senatorial districts", "federal_constituency": "Federal constituencies",
         "state_constituency": "State constituencies", "lga": "LGAs", "ward": "Wards",
         "polling_unit": "Polling units"}


class CoverageError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@dataclass
class Counts:
    polling_units: int = 0
    with_agent: int = 0
    pin_issued: int = 0
    signed_in: int = 0
    not_reached: int | None = None  # called, no answer in 2 hours; None: the day is not open
    never_called: int | None = None  # nobody has called them yet; None: the day is not open

    @property
    def without_agent(self) -> int:
        return self.polling_units - self.with_agent


@dataclass
class Child:
    level: str
    id: uuid.UUID
    code: str
    name: str
    counts: Counts
    below: int = 0  # areas of the next level down that vote in the election
    state_name: str | None = None  # districts and constituencies: their state
    partial: bool = False  # an LGA only partly inside the constituency in view


@dataclass
class View:
    election: Election
    open: bool
    path: tuple[str, ...]
    level: str
    child_level: str
    crumbs: list[drill.Crumb]
    area: Counts
    children: list[Child] = field(default_factory=list)
    left_out: list[drill.MutedArea] = field(default_factory=list)
    not_contested: list[drill.MutedArea] = field(default_factory=list)
    home: list[drill.Crumb] | None = None
    moved_home: bool = False


def _now() -> datetime:
    return datetime.now(timezone.utc)


def is_open(election: Election, now: datetime | None = None) -> bool:
    """The election is being held now: its day's window (an election with no
    day: its date, Lagos)."""
    now = now or _now()
    day = election.election_day
    if day is not None:
        return day.starts_at <= now < day.ends_at
    from app.services.elections import lagos_today

    return election.election_date == lagos_today(now)


def pus_in(election: Election, user: User, parents: dict[str, uuid.UUID]):
    """Polling units that vote in the election, in scope, under the parents
    (as on Results)."""
    return drill.polling_units_in(election, user, parents)


def _with_agents(statement, election: Election):
    return (statement
            .outerjoin(AgentAssignment, and_(AgentAssignment.polling_unit_id == PollingUnit.id,
                                             AgentAssignment.ended_at.is_(None), list_clause(election)))
            .outerjoin(User, User.id == AgentAssignment.agent_id))


def _reached(now: datetime):
    """Agents with a Reached call in the last 2 hours (one row each)."""
    since = now - call_service.NOT_REACHED_WINDOW
    return (select(AgentCall.agent_id.label("agent_id"))
            .where(AgentCall.outcome == CallOutcome.REACHED.value, AgentCall.started_at >= since)
            .group_by(AgentCall.agent_id).subquery())


def _called():
    """Agents anyone has called at least once (one row each)."""
    return select(AgentCall.agent_id.label("agent_id")).group_by(AgentCall.agent_id).subquery()


def _counted(statement, open_: bool, now: datetime):
    """The statement with the count columns (and the Reached join while the day is open)."""
    has = AgentAssignment.id.is_not(None)
    cols = [
        func.count(PollingUnit.id).label("pus"),
        func.count(AgentAssignment.id).label("agents"),
        func.sum(case((and_(has, User.pin_hash.is_not(None)), 1), else_=0)).label("pin"),
        func.sum(case((and_(has, User.last_login_at.is_not(None)), 1), else_=0)).label("signed"),
    ]
    if open_:
        # A join on the few agents reached lately, not a lookup per agent.
        reached, called = _reached(now), _called()
        statement = (statement.outerjoin(reached, reached.c.agent_id == User.id)
                     .outerjoin(called, called.c.agent_id == User.id))
        # Not reached: called, but no answer in 2 hours. Never called: nobody has called them yet.
        cols.append(func.sum(case((and_(has, called.c.agent_id.is_not(None), reached.c.agent_id.is_(None)), 1),
                                  else_=0)).label("not_reached"))
        cols.append(func.sum(case((and_(has, called.c.agent_id.is_(None)), 1), else_=0)).label("never_called"))
    return statement, cols


def _counts(row, open_: bool) -> Counts:
    return Counts(int(row["pus"] or 0), int(row["agents"] or 0), int(row["pin"] or 0), int(row["signed"] or 0),
                  int(row["not_reached"] or 0) if open_ else None,
                  int(row["never_called"] or 0) if open_ else None)


def view(db: Session, election: Election, user: User, parents: dict[str, uuid.UUID], *,
         now: datetime | None = None) -> View:
    now = now or _now()
    path = path_of(election)
    try:
        level = drill._check_parents(path, parents)
    except drill.ResultsAreaError as exc:
        raise CoverageError(exc.status_code, exc.message) from None
    home = drill._home(db, election, user, path)
    moved = False
    if home and any(parents.get(c.level) != c.id for c in home):
        # A coordinator starts at their own area and never sees one above it.
        parents = {c.level: c.id for c in home}
        level = home[-1].level
        moved = True
    child_level = path[path.index(level) + 1]
    open_ = is_open(election, now)
    base, cols = _counted(_with_agents(pus_in(election, user, parents), election), open_, now)
    try:
        crumbs = drill._crumbs(db, path, parents)
    except drill.ResultsAreaError as exc:
        raise CoverageError(exc.status_code, exc.message) from None
    v = View(election=election, open=open_, path=path, level=level, child_level=child_level, crumbs=crumbs,
             area=Counts(not_reached=0 if open_ else None, never_called=0 if open_ else None), home=home, moved_home=moved)
    if child_level == "polling_unit":
        v.area = _counts(db.execute(base.with_only_columns(*cols)).mappings().one(), open_)
        if level != "nigeria" and v.area.polling_units == 0:
            raise CoverageError(404, "Nothing here votes in this election, or it is outside your area.")
        return v
    col = drill.AREA_COLUMN[child_level]
    below_level = path[path.index(child_level) + 1]
    extra = [func.count(func.distinct(drill.AREA_COLUMN[below_level])).label("below"),
             func.count(func.distinct(Ward.id)).label("wards")]
    rows = db.execute(base.with_only_columns(col.label("area_id"), *cols, *extra).group_by(col)).mappings().all()
    names = drill._names(db, child_level, [r["area_id"] for r in rows])
    state_names: dict[uuid.UUID, str] = {}
    if child_level in ("senatorial_district", "federal_constituency", "state_constituency"):
        table = drill.AREA_TABLE[child_level]
        state_names = dict(db.execute(
            select(table.id, State.name).join(State, State.id == table.state_id)
            .where(table.id.in_([r["area_id"] for r in rows if r["area_id"] is not None]))).all())
    partial: set[uuid.UUID] = set()
    if child_level == "lga" and ("federal_constituency" in parents or "state_constituency" in parents):
        all_wards = dict(db.execute(
            select(Ward.lga_id, func.count()).where(Ward.lga_id.in_([r["area_id"] for r in rows]))
            .group_by(Ward.lga_id)).all())
        partial = {r["area_id"] for r in rows if r["wards"] < all_wards.get(r["area_id"], 0)}
    for r in rows:
        if r["area_id"] is None:
            continue
        code, name = names.get(r["area_id"], ("", ""))
        c = _counts(r, open_)
        v.children.append(Child(child_level, r["area_id"], code, name, c, below=int(r["below"]),
                                state_name=state_names.get(r["area_id"]), partial=r["area_id"] in partial))
        # The area's totals: its children's, each polling unit counted once.
        v.area.polling_units += c.polling_units
        v.area.with_agent += c.with_agent
        v.area.pin_issued += c.pin_issued
        v.area.signed_in += c.signed_in
        if open_:
            v.area.not_reached += c.not_reached or 0
            if v.area.never_called is not None:
                v.area.never_called += c.never_called or 0
    v.children.sort(key=lambda c: (c.name, c.code))
    if home is None:
        v.left_out, v.not_contested = drill._muted(db, election, child_level, parents)
    if level != "nigeria" and v.area.polling_units == 0 and not v.left_out:
        raise CoverageError(404, "Nothing here votes in this election, or it is outside your area.")
    return v


# --- Ward level: the table ---------------------------------------------------------------------


def ward_rows(db: Session, election: Election, user: User, parents: dict[str, uuid.UUID]):
    """(polling unit, its assignment for the election or None), in code order."""
    statement = (pus_in(election, user, parents)
                 .outerjoin(AgentAssignment, and_(AgentAssignment.polling_unit_id == PollingUnit.id,
                                                  AgentAssignment.ended_at.is_(None), list_clause(election)))
                 .with_only_columns(PollingUnit, AgentAssignment)
                 .order_by(PollingUnit.full_code))
    return db.execute(statement).all()


def ward_day_rows(db: Session, election: Election, user: User, parents: dict[str, uuid.UUID]):
    """Everyone on the day's lists at the ward's polling units (that vote in
    this election), one row per person and polling unit (their first
    election's assignment), in code order. An election with no day: none."""
    if election.election_day_id is None:
        return []
    pus = pus_in(election, user, parents).with_only_columns(PollingUnit.id).subquery()
    first = (select(func.min(cast(AgentAssignment.id, String)).label("id"))
             .where(AgentAssignment.ended_at.is_(None), AgentAssignment.election_day_id == election.election_day_id,
                    AgentAssignment.election_id.is_not(None), AgentAssignment.polling_unit_id.in_(select(pus.c.id)))
             .group_by(AgentAssignment.agent_id, AgentAssignment.polling_unit_id).subquery())
    return list(db.scalars(
        select(AgentAssignment).join(first, first.c.id == cast(AgentAssignment.id, String))
        .join(PollingUnit, PollingUnit.id == AgentAssignment.polling_unit_id)
        .order_by(PollingUnit.full_code)))


# --- Downloads and the Setup coverage view ------------------------------------------------------


def rows_for_download(db: Session, election: Election, user: User, parents: dict[str, uuid.UUID]):
    """Every polling unit of the area that votes in the election, with its agent for it."""
    statement = _with_agents(pus_in(election, user, parents), election).with_only_columns(
        State.name, LGA.name, Ward.name, PollingUnit.full_code, PollingUnit.name,
        User.full_name, User.phone, User.pin_hash.is_not(None), User.last_login_at.is_not(None),
        AgentAssignment.notes,
    ).order_by(PollingUnit.full_code)
    return db.execute(statement).all()


def uncovered(db: Session, election: Election, user: User, state_id: uuid.UUID):
    """The state's polling units with no agent for the election, by LGA and ward."""
    statement = _with_agents(pus_in(election, user, {"state": state_id}), election).where(
        AgentAssignment.id.is_(None)).with_only_columns(
        LGA.id, LGA.code, LGA.name, Ward.id, Ward.code, Ward.name, PollingUnit.full_code, PollingUnit.name,
    ).order_by(LGA.code, Ward.code, PollingUnit.full_code)
    return db.execute(statement).all()


def state_count(db: Session, election: Election, user: User, state_id: uuid.UUID) -> int:
    """Polling units of the state that vote in the election, in scope."""
    return db.scalar(pus_in(election, user, {"state": state_id}).with_only_columns(func.count(PollingUnit.id))) or 0


__all__ = ["view", "ward_rows", "ward_day_rows", "uncovered", "rows_for_download", "LEVEL_LABEL"]
