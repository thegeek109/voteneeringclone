"""Races and their approved figures, for the executive pages (spec 8.24).

A race is one election in one of its own areas: a Senate district, a House of
Reps or State House of Assembly constituency, a state for the governorship
(and older elections with no day), and for the presidential election the
deployment's state (STATE_CODE; "Plateau State"), so leadership follows the
presidential count where it works.

Figures follow the room's rule (spec 8.21): a polling unit's result counts
only when its current version is approved (Checked), each polling unit once;
every total says how many units it covers. "INEC differs" counts units whose
comparison with INEC's IReV image differs; ``inec_running`` says whether any
comparison exists for the election at all.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.election import Election, ElectionConstituency, ElectionType
from app.models.geography import PollingUnit, State
from app.models.inec import InecComparison
from app.models.results import Result, ResultStatus, ResultVersion
from app.services import inec
from app.services.results_national import (
    AREA_COLUMN,
    AREA_TABLE,
    ELECTION_AREA,
    OTHERS,
    _figure,
    polling_units_in,
    tracked_parties,
)

# The levels a race's area may be, and what each is called on screen.
LEVEL_NOUN = {
    "state": "State",
    "senatorial_district": "Senatorial district",
    "federal_constituency": "Federal constituency",
    "state_constituency": "State constituency",
    "lga": "LGA",
    "ward": "Ward",
    "polling_unit": "Polling unit",
}
CHILD_TITLE = {"lga": "Local governments", "ward": "Wards", "polling_unit": "Polling units"}


def race_level(election: Election) -> str:
    if election.election_day_id is not None and election.election_type in ELECTION_AREA:
        return ELECTION_AREA[election.election_type][0]
    return "state"


def home_state(db: Session) -> State | None:
    return db.scalar(select(State).where(State.code == settings.state_code))


@dataclass(frozen=True)
class Race:
    election: Election
    level: str
    area_id: uuid.UUID
    name: str
    # The trend's key: the race's election area; None for the presidential race.
    constituency_id: uuid.UUID | None

    @property
    def key(self) -> str:
        return f"{self.election.id}:{self.area_id}"


def _area_names(db: Session, level: str, ids) -> dict[uuid.UUID, str]:
    ids = [i for i in ids if i is not None]
    if not ids:
        return {}
    if level == "polling_unit":
        return {r[0]: f"{r[1]} {r[2]}" for r in db.execute(
            select(PollingUnit.id, PollingUnit.full_code, PollingUnit.name).where(PollingUnit.id.in_(ids)))}
    table = AREA_TABLE[level]
    return {r[0]: r[1] for r in db.execute(select(table.id, table.name).where(table.id.in_(ids)))}


def area_label(db: Session, level: str, area_id: uuid.UUID) -> str | None:
    name = _area_names(db, level, [area_id]).get(area_id)
    if name is None:
        return None
    if level == "state":
        return f"{name.title()} State" if name.isupper() else f"{name} State"
    return name.title() if name.isupper() else name


def _pretty(name: str) -> str:
    return name.title() if name.isupper() else name


def races_of(db: Session, election: Election, within: dict[str, uuid.UUID]) -> list[Race]:
    """The election's races that have polling units under ``within``, by name."""
    level = race_level(election)
    column = AREA_COLUMN[level]
    ids = [r[0] for r in db.execute(
        polling_units_in(election, None, within).with_only_columns(column).group_by(column)) if r[0] is not None]
    if not ids:
        return []
    names = _area_names(db, level, ids)
    constituencies: dict[uuid.UUID, uuid.UUID] = {}
    if election.election_type in ELECTION_AREA and election.election_type != ElectionType.PRESIDENTIAL:
        area_col = ELECTION_AREA[election.election_type][1]
        constituencies = {r[0]: r[1] for r in db.execute(
            select(area_col, ElectionConstituency.id).where(
                ElectionConstituency.election_id == election.id, area_col.in_(ids),
                ElectionConstituency.left_out_at.is_(None), ElectionConstituency.not_contested_reason.is_(None)))}
    races = []
    for area_id in ids:
        name = _pretty(names.get(area_id, "Unknown area"))
        if level == "state":
            name = f"{name} State"
        races.append(Race(election, level, area_id, name, constituencies.get(area_id)))
    return sorted(races, key=lambda r: r.name)


def trend_key(db: Session, race: Race) -> tuple[uuid.UUID, uuid.UUID | None] | None:
    """(election, constituency) of the race's trend rows; None when the race
    has none (a presidential race outside the deployment's state)."""
    if race.constituency_id is not None:
        return race.election.id, race.constituency_id
    home = home_state(db)
    if race.level == "state" and home is not None and race.area_id == home.id:
        return race.election.id, None
    return None


# --- Figures ---------------------------------------------------------------------------------------


@dataclass
class Tally:
    units: int = 0
    approved: int = 0  # approved results: the only ones in the votes
    waiting: int = 0  # awaiting check or flagged: not in the votes yet
    differs: int = 0  # units whose INEC comparison differs
    totals: dict[str, int] = field(default_factory=dict)


def _statement(election: Election, parents: dict[str, uuid.UUID]):
    return (
        polling_units_in(election, None, parents)
        .outerjoin(Result, and_(Result.polling_unit_id == PollingUnit.id, Result.election_id == election.id))
        .outerjoin(ResultVersion, ResultVersion.id == Result.current_version_id)
        .outerjoin(InecComparison, and_(InecComparison.election_id == election.id,
                                        InecComparison.polling_unit_id == PollingUnit.id))
    )


def _columns(codes: list[str]):
    counted = ResultVersion.status == ResultStatus.CHECKED
    return [
        func.count(PollingUnit.id).label("units"),
        func.count().filter(counted).label("approved"),
        func.count().filter(ResultVersion.status.in_((ResultStatus.AWAITING_CHECK, ResultStatus.FLAGGED)))
        .label("waiting"),
        func.count().filter(InecComparison.figures_status == inec.FIGURES_DIFFERS).label("differs"),
        *[func.sum(case((counted, _figure(ResultVersion.figures["parties"][code])), else_=0)).label(f"p{i}")
          for i, code in enumerate(codes)],
    ]


def _tally(row, codes: list[str]) -> Tally:
    return Tally(units=int(row["units"] or 0), approved=int(row["approved"] or 0),
                 waiting=int(row["waiting"] or 0), differs=int(row["differs"] or 0),
                 totals={code: int(row[f"p{i}"] or 0) for i, code in enumerate(codes)})


def codes_of(db: Session, election: Election) -> list[str]:
    """Tracked party codes in ballot order, then OTHERS."""
    return [c for c, _ in tracked_parties(db, election)]


def tally(db: Session, election: Election, parents: dict[str, uuid.UUID], codes: list[str]) -> Tally:
    row = db.execute(_statement(election, parents).with_only_columns(*_columns(codes))).mappings().one()
    return _tally(row, codes)


def tally_by(db: Session, election: Election, parents: dict[str, uuid.UUID], codes: list[str],
             level: str) -> dict[uuid.UUID, Tally]:
    """One tally per area of ``level`` under ``parents``."""
    column = AREA_COLUMN[level].label("area_id")
    rows = db.execute(_statement(election, parents).with_only_columns(column, *_columns(codes))
                      .group_by(AREA_COLUMN[level])).mappings()
    return {r["area_id"]: _tally(r, codes) for r in rows if r["area_id"] is not None}


def inec_running(db: Session, election: Election) -> bool:
    """Whether any unit of the election has been compared with INEC's figures
    yet. A comparison row exists as soon as an agent sends a result (waiting
    for INEC); only one that matched or differed means the check is running."""
    return db.scalar(select(InecComparison.id).where(
        InecComparison.election_id == election.id,
        InecComparison.figures_status.in_((inec.FIGURES_MATCH, inec.FIGURES_DIFFERS))).limit(1)) is not None


# --- The area list ---------------------------------------------------------------------------------

# The next level down from a view's area.
CHILD_LEVEL = {
    "state": "lga", "senatorial_district": "lga", "federal_constituency": "lga", "state_constituency": "lga",
    "lga": "ward", "ward": "polling_unit",
}


@dataclass
class Child:
    id: uuid.UUID
    name: str
    tally: Tally


def children(db: Session, election: Election, parents: dict[str, uuid.UUID], view_level: str,
             codes: list[str]) -> tuple[str, list[Child]]:
    """The view's next level down (LGAs, wards or units); a view with a
    single LGA lists its wards instead."""
    level = CHILD_LEVEL.get(view_level, "lga")
    by = tally_by(db, election, parents, codes, level)
    if level == "lga" and len(by) == 1:
        level = "ward"
        by = tally_by(db, election, parents, codes, level)
    names = _area_names(db, level, list(by))
    rows = [Child(area_id, _pretty(names.get(area_id, "Unknown area")) if level != "polling_unit"
                  else names.get(area_id, "Unknown unit"), t) for area_id, t in by.items()]
    return level, rows

