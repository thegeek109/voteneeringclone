"""An election's areas at each level of its path, with polling-unit counts.

For the results screens: they drill through an election's path (e.g. Senate:
Nigeria > zone > senatorial district > LGA > ward > PU). At each level this
gives the areas under the chosen parents with how many polling units vote in
the election there, each polling unit counted once. A polling unit counts if
the election covers it (its area is in the election, not left out, and has an
election on this day). An election with no day (older rehearsals) covers the
states it was given as areas, or every polling unit if it has none.
Coordinators only see their LGA or ward.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import ColumnElement, and_, exists, func, literal, or_, select
from sqlalchemy.orm import Session

from app.models.auth import User
from app.models.election import Election, ElectionConstituency, ElectionConstituencyType, ElectionType
from app.models.geography import (
    LGA,
    FederalConstituency,
    GeopoliticalZone,
    PollingUnit,
    SenatorialDistrict,
    State,
    StateConstituency,
    Ward,
)
from app.services.election_days import AREA_PATH, LEVEL_LABEL
from app.services.scope import polling_unit_clause

# Older elections (no day) drill like the presidential one.
LEGACY_PATH = ("nigeria", "state", "lga", "ward", "polling_unit")

LEVELS = {
    "zone": (GeopoliticalZone.id, GeopoliticalZone.code, GeopoliticalZone.name),
    "state": (State.id, State.code, State.name),
    "senatorial_district": (SenatorialDistrict.id, SenatorialDistrict.code, SenatorialDistrict.name),
    "federal_constituency": (FederalConstituency.id, FederalConstituency.code, FederalConstituency.name),
    "state_constituency": (StateConstituency.id, StateConstituency.code, StateConstituency.name),
    "lga": (LGA.id, LGA.code, LGA.name),
    "ward": (Ward.id, Ward.code, Ward.name),
    "polling_unit": (PollingUnit.id, PollingUnit.full_code, PollingUnit.name),
}


class AreaLevelError(ValueError):
    pass


def path_of(election: Election) -> tuple[str, ...]:
    if election.election_day_id is None:
        return LEGACY_PATH
    return AREA_PATH.get(election.election_type, LEGACY_PATH)


def covered_clause(election: Election) -> ColumnElement[bool]:
    """SQL: the polling unit (joined with its ward and LGA) votes in this election."""
    if election.election_day_id is None:
        own = ElectionConstituency.election_id == election.id
        return or_(~exists().where(own), exists().where(
            own, ElectionConstituency.state_id == LGA.state_id,
            ElectionConstituency.left_out_at.is_(None), ElectionConstituency.not_contested_reason.is_(None),
        ))
    match = {
        # The whole country (an area with no state). A test election limited
        # to states has one area per state; a real presidential area never
        # has a state (database trigger), so real elections are unchanged.
        ElectionType.PRESIDENTIAL: and_(
            ElectionConstituency.constituency_type == ElectionConstituencyType.PRESIDENTIAL,
            or_(ElectionConstituency.state_id.is_(None), ElectionConstituency.state_id == LGA.state_id)),
        ElectionType.SENATORIAL: ElectionConstituency.senatorial_district_id == LGA.senatorial_district_id,
        ElectionType.HOUSE_OF_REPRESENTATIVES: ElectionConstituency.federal_constituency_id == Ward.federal_constituency_id,
        ElectionType.GUBERNATORIAL: ElectionConstituency.state_id == LGA.state_id,
        ElectionType.STATE_ASSEMBLY: ElectionConstituency.state_constituency_id == Ward.state_constituency_id,
    }.get(election.election_type)
    if match is None:
        return literal(False)
    return exists().where(and_(
        ElectionConstituency.election_id == election.id, match,
        ElectionConstituency.left_out_at.is_(None), ElectionConstituency.not_contested_reason.is_(None),
    ))


def _base(election: Election, user: User):
    return (
        select(PollingUnit.id)
        .select_from(PollingUnit)
        .join(Ward, Ward.id == PollingUnit.ward_id)
        .join(LGA, LGA.id == Ward.lga_id)
        .join(State, State.id == LGA.state_id)
        .outerjoin(GeopoliticalZone, GeopoliticalZone.id == State.zone_id)
        .outerjoin(SenatorialDistrict, SenatorialDistrict.id == LGA.senatorial_district_id)
        .outerjoin(FederalConstituency, FederalConstituency.id == Ward.federal_constituency_id)
        .outerjoin(StateConstituency, StateConstituency.id == Ward.state_constituency_id)
        .where(PollingUnit.is_active.is_(True), covered_clause(election), polling_unit_clause(user))
    )


@dataclass
class AreaCount:
    id: uuid.UUID | None
    code: str
    name: str
    polling_units: int


@dataclass
class LevelAreas:
    level: str
    label: str
    path: tuple[str, ...]
    parents: dict[str, uuid.UUID]
    areas: list[AreaCount]
    polling_units: int  # under the parents, each counted once


def areas_at(
    db: Session, election: Election, user: User, level: str, parents: dict[str, uuid.UUID] | None = None,
) -> LevelAreas:
    """The election's areas at ``level`` under ``parents`` (earlier levels of
    its path, by id), with polling-unit counts."""
    path = path_of(election)
    parents = parents or {}
    if level not in path:
        raise AreaLevelError(f"{level!r} is not on this election's path ({' > '.join(path)}).")
    for parent_level in parents:
        if parent_level not in path or path.index(parent_level) >= path.index(level) or parent_level == "nigeria":
            raise AreaLevelError(f"{parent_level!r} is not a level above {level!r} on this election's path.")
    base = _base(election, user)
    for parent_level, parent_id in parents.items():
        base = base.where(LEVELS[parent_level][0] == parent_id)
    total = db.scalar(select(func.count(func.distinct(base.subquery().c.id)))) or 0
    if level == "nigeria":
        return LevelAreas(level, LEVEL_LABEL[level], path, parents, [AreaCount(None, "NG", "Nigeria", total)], total)
    id_col, code_col, name_col = LEVELS[level]
    rows = db.execute(
        base.with_only_columns(id_col, code_col, name_col, func.count(func.distinct(PollingUnit.id)))
        .group_by(id_col, code_col, name_col).order_by(name_col)
    ).all()
    return LevelAreas(level, LEVEL_LABEL[level], path, parents,
                      [AreaCount(r[0], r[1], r[2], r[3]) for r in rows], total)


# --- The same area in another election (spec 8.22) ---------------------------------------------------

# How deep each level sits, for "the nearest level above".
DEPTH = {"nigeria": 0, "zone": 1, "state": 2, "senatorial_district": 3, "federal_constituency": 3,
         "state_constituency": 3, "lga": 4, "ward": 5, "polling_unit": 6}
# Each level's parents, nearest first: where to look when an area is not in an election.
UP = {
    "polling_unit": ("ward", "lga", "state", "zone"),
    "ward": ("lga", "state", "zone"),
    "lga": ("state", "zone"),
    "senatorial_district": ("state", "zone"),
    "federal_constituency": ("state", "zone"),
    "state_constituency": ("state", "zone"),
    "state": ("zone",),
    "zone": (),
}
# The column that says a polling unit is in an area at that level.
IN_AREA = {
    "zone": State.zone_id, "state": LGA.state_id, "senatorial_district": LGA.senatorial_district_id,
    "federal_constituency": Ward.federal_constituency_id, "state_constituency": Ward.state_constituency_id,
    "lga": Ward.lga_id, "ward": PollingUnit.ward_id, "polling_unit": PollingUnit.id,
}


@dataclass
class Located:
    """Where the same area is in the target election, or the nearest level above it that is."""
    level: str
    id: uuid.UUID | None
    code: str
    name: str
    same: bool  # the asked-for area itself is in the election
    within: list[str]  # the Results screen's ?within= chain ("lga:<id>", ...)
    pu_code: str | None  # set when the polling unit itself is in the election


def _pu_row(db: Session, base, area_filter=None):
    q = base.with_only_columns(
        PollingUnit.id, PollingUnit.full_code, PollingUnit.name,
        GeopoliticalZone.id, GeopoliticalZone.code, GeopoliticalZone.name,
        State.id, State.code, State.name,
        SenatorialDistrict.id, SenatorialDistrict.code, SenatorialDistrict.name,
        FederalConstituency.id, FederalConstituency.code, FederalConstituency.name,
        StateConstituency.id, StateConstituency.code, StateConstituency.name,
        LGA.id, LGA.code, LGA.name, Ward.id, Ward.code, Ward.name,
    )
    if area_filter is not None:
        q = q.where(area_filter)
    row = db.execute(q.order_by(PollingUnit.full_code).limit(1)).first()
    if row is None:
        return None
    names = ("polling_unit", "zone", "state", "senatorial_district", "federal_constituency",
             "state_constituency", "lga", "ward")
    return {lv: (row[i * 3], row[i * 3 + 1], row[i * 3 + 2]) for i, lv in enumerate(names)}


def locate(db: Session, election: Election, user: User, level: str, area_id: uuid.UUID) -> Located | None:
    """The area (any level, by id) in ``election``: itself when the election
    covers any of it, else the nearest level above that it covers, else the
    whole election. Within the user's scope. None if the area is unknown or
    outside the user's scope."""
    if level not in IN_AREA:
        raise AreaLevelError(f"{level!r} is not an area level.")
    # Any polling unit of the area (any election) gives its parents.
    anywhere = (
        select(PollingUnit.id).select_from(PollingUnit)
        .join(Ward, Ward.id == PollingUnit.ward_id).join(LGA, LGA.id == Ward.lga_id)
        .join(State, State.id == LGA.state_id)
        .outerjoin(GeopoliticalZone, GeopoliticalZone.id == State.zone_id)
        .outerjoin(SenatorialDistrict, SenatorialDistrict.id == LGA.senatorial_district_id)
        .outerjoin(FederalConstituency, FederalConstituency.id == Ward.federal_constituency_id)
        .outerjoin(StateConstituency, StateConstituency.id == Ward.state_constituency_id)
        .where(PollingUnit.is_active.is_(True), polling_unit_clause(user))
    )
    seed = _pu_row(db, anywhere, IN_AREA[level] == area_id)
    if seed is None:
        return None
    base = _base(election, user)
    path = path_of(election)
    for step in (level, *UP[level]):
        step_id = area_id if step == level else seed[step][0]
        if step_id is None:
            continue
        rep = _pu_row(db, base, IN_AREA[step] == step_id)
        if rep is not None:
            return _located(path, step, rep, same=step == level)
    rep = _pu_row(db, base)
    if rep is None:
        return Located("nigeria", None, "NG", "Nigeria", False, [], None)
    return _located(path, "nigeria", rep, same=False)


def _located(path: tuple[str, ...], level: str, rep: dict, *, same: bool) -> Located:
    deep = DEPTH[level]
    within = [f"{lv}:{rep[lv][0]}" for lv in path
              if lv not in ("nigeria", "polling_unit") and DEPTH[lv] <= deep and rep.get(lv, (None,))[0] is not None]
    if level == "polling_unit":
        area_id, code, name = rep[level]
        return Located(level, area_id, code, name, same, within, code)
    if level not in path:
        # Not a level of this election (an LGA in a State House of Assembly
        # election): the deepest level above it that is.
        if not within:
            return Located("nigeria", None, "NG", "Nigeria", False, [], None)
        level, same = within[-1].split(":", 1)[0], False
    if level == "nigeria":
        return Located("nigeria", None, "NG", "Nigeria", same, [], None)
    area_id, code, name = rep[level]
    return Located(level, area_id, code, name, same, within, None)
