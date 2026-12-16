"""National results drill-down: one election, one area, its child areas.

For the Results screen. An election drills through its own path (Senate:
Nigeria > zone > senatorial district > LGA > ward > polling unit). For the
area in view (Nigeria, or the deepest parent given) this gives:

- the area's own figures and those of each child area at the next level of
  the path: polling units that vote in the election here (each counted once),
  reported (results in: awaiting check, flagged or approved), approved (the
  only ones in the votes), waiting for approval (awaiting check or flagged),
  rejected (sent, but set aside), flagged, open "act now" escalations, and
  the tracked parties' votes plus "All other parties" (approved results only);
- the child areas the election holds but that have no figures: left out
  (e.g. INEC postponed it, with the reason) and, for the governorship, the
  states with no election on this day;
- the path bar, and for coordinators the area they start at.

Votes follow the Overview rules: each polling unit once, from its current
version, counted only when approved (Checked; never awaiting check, flagged,
rejected or not reported: spec 8.21). A polling unit counts for the election when the election
covers it (``covered_clause``). Scope is enforced here: a coordinator only
ever sees polling units in their LGA or ward, and an area above the one they
start at is answered with that area instead.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import Numeric, and_, case, cast, func, select
from sqlalchemy.orm import Session

from app.models.auth import User
from app.models.election import Election, ElectionConstituency, ElectionParty, ElectionType, PoliticalParty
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
from app.models.inec import Escalation, EscalationUrgency
from app.models.results import Result, ResultStatus, ResultVersion
from app.services.election_areas import covered_clause, path_of
from app.services.election_days import LEVEL_LABEL
from app.services.escalations import OPEN
from app.services.scope import polling_unit_clause

# Only approved (Checked) results count in any room total (spec 8.21,
# decided 14 Dec 2026; before, awaiting check and flagged counted too).
COUNTED = (ResultStatus.CHECKED,)
# Sent and not yet approved: shown beside every total as "Waiting for approval".
WAITING = (ResultStatus.AWAITING_CHECK, ResultStatus.FLAGGED)
# Sent and not set aside: "results in".
RECEIVED = COUNTED + WAITING
OTHERS = "OTHERS"

# The column that puts a polling unit (joined with its ward, LGA and state)
# in an area of each level.
AREA_COLUMN = {
    "zone": State.zone_id,
    "state": LGA.state_id,
    "senatorial_district": LGA.senatorial_district_id,
    "federal_constituency": Ward.federal_constituency_id,
    "state_constituency": Ward.state_constituency_id,
    "lga": Ward.lga_id,
    "ward": PollingUnit.ward_id,
    "polling_unit": PollingUnit.id,
}
AREA_TABLE = {
    "zone": GeopoliticalZone,
    "state": State,
    "senatorial_district": SenatorialDistrict,
    "federal_constituency": FederalConstituency,
    "state_constituency": StateConstituency,
    "lga": LGA,
    "ward": Ward,
}
# Where the election's own areas sit (election_constituencies), by type.
ELECTION_AREA = {
    ElectionType.SENATORIAL: ("senatorial_district", ElectionConstituency.senatorial_district_id),
    ElectionType.HOUSE_OF_REPRESENTATIVES: ("federal_constituency", ElectionConstituency.federal_constituency_id),
    ElectionType.GUBERNATORIAL: ("state", ElectionConstituency.state_id),
    ElectionType.STATE_ASSEMBLY: ("state_constituency", ElectionConstituency.state_constituency_id),
}


class ResultsAreaError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@dataclass
class Figures:
    polling_units: int = 0
    reported: int = 0  # results in: a current result, not rejected (approved or waiting)
    approved: int = 0  # approved (Checked): the only results in the votes
    waiting: int = 0  # awaiting check or flagged: waiting for approval, not in the votes
    rejected: int = 0  # sent, set aside by a reviewer: not reported, not in the votes
    flagged: int = 0
    act_now: int = 0
    totals: dict[str, int] = field(default_factory=dict)


@dataclass
class ChildArea:
    level: str
    id: uuid.UUID
    code: str
    name: str
    figures: Figures
    # How many areas of the next level down it holds ("9 LGAs"), and states
    # (for zones); None where it means nothing.
    below: int | None = None
    states: int | None = None
    # The state it is in, for district and constituency cards grouped by state.
    state_name: str | None = None
    # An LGA only partly inside the constituency in view.
    partial: bool = False
    # A polling unit's own result.
    status: str | None = None
    result_id: uuid.UUID | None = None
    version_number: int | None = None
    # On the public live site (approved and published, spec 8.21).
    published: bool = False


@dataclass
class MutedArea:
    level: str
    id: uuid.UUID
    name: str
    reason: str
    state_name: str | None = None


@dataclass
class Crumb:
    level: str
    id: uuid.UUID | None
    name: str


@dataclass
class ResultsView:
    election: Election
    path: tuple[str, ...]
    level: str  # the area in view
    child_level: str
    crumbs: list[Crumb]
    area: Figures
    below_area: int  # child areas holding polling units in the election here
    parties: list[tuple[str, str]]  # tracked (code, name) in order, then OTHERS
    children: list[ChildArea]
    left_out: list[MutedArea]
    not_contested: list[MutedArea]
    latest_result_at: datetime | None
    home: list[Crumb] | None  # where a coordinator starts (None: Nigeria)
    moved_home: bool = False


def tracked_parties(db: Session, election: Election) -> list[tuple[str, str]]:
    rows = db.execute(
        select(PoliticalParty.party_code, PoliticalParty.party_name)
        .join(ElectionParty, ElectionParty.party_id == PoliticalParty.id)
        .where(ElectionParty.election_id == election.id, ElectionParty.is_tracked.is_(True))
        .order_by(ElectionParty.ballot_order)
    ).all()
    return [(r[0], r[1]) for r in rows] + [(OTHERS, "All other parties")]


def _figure(element):
    # NUMERIC: a stored value can never make a total overflow (as Overview).
    return func.coalesce(cast(element.as_string(), Numeric), 0)


# How a polling unit (joined with its ward and LGA) meets the election's own
# area, by type. Each area is held once per election, so the join never
# repeats a polling unit; a join is much faster than EXISTS per polling unit.
COVER_JOIN = {
    ElectionType.SENATORIAL: lambda: ElectionConstituency.senatorial_district_id == LGA.senatorial_district_id,
    ElectionType.HOUSE_OF_REPRESENTATIVES: lambda: ElectionConstituency.federal_constituency_id == Ward.federal_constituency_id,
    ElectionType.GUBERNATORIAL: lambda: ElectionConstituency.state_id == LGA.state_id,
    ElectionType.STATE_ASSEMBLY: lambda: ElectionConstituency.state_constituency_id == Ward.state_constituency_id,
}


def polling_units_in(election: Election, user: User | None, parents: dict[str, uuid.UUID]):
    """Polling units that vote in the election, in scope, under the parents.
    ``user`` None: every unit (the system itself, e.g. the IReV fetcher)."""
    statement = (
        select()
        .select_from(PollingUnit)
        .join(Ward, Ward.id == PollingUnit.ward_id)
        .join(LGA, LGA.id == Ward.lga_id)
        .join(State, State.id == LGA.state_id)
        .where(PollingUnit.is_active.is_(True))
    )
    if user is not None:
        statement = statement.where(polling_unit_clause(user))
    match = COVER_JOIN.get(election.election_type) if election.election_day_id is not None else None
    if match is not None:
        statement = statement.join(ElectionConstituency, and_(
            ElectionConstituency.election_id == election.id, match(),
            ElectionConstituency.left_out_at.is_(None), ElectionConstituency.not_contested_reason.is_(None)))
    else:
        # Presidential (one area: the whole country; a test election limited
        # to states, one area per state) and older elections: an EXISTS, so
        # a polling unit is never counted twice.
        statement = statement.where(covered_clause(election))
    for level, area_id in parents.items():
        statement = statement.where(AREA_COLUMN[level] == area_id)
    return statement


def _base(election: Election, user: User, parents: dict[str, uuid.UUID]):
    """As ``_pus``, with each polling unit's current result version and its
    open act-now escalations."""
    act_now = (
        select(Escalation.polling_unit_id.label("pu_id"), func.count().label("n"))
        .where(Escalation.election_id == election.id, Escalation.status.in_(OPEN),
               Escalation.urgency == EscalationUrgency.ACT_NOW)
        .group_by(Escalation.polling_unit_id)
        .subquery()
    )
    statement = (
        polling_units_in(election, user, parents)
        .outerjoin(Result, and_(Result.polling_unit_id == PollingUnit.id, Result.election_id == election.id))
        .outerjoin(ResultVersion, ResultVersion.id == Result.current_version_id)
        .outerjoin(act_now, act_now.c.pu_id == PollingUnit.id)
    )
    return statement, act_now


def _figure_columns(codes: list[str], act_now):
    counted = ResultVersion.status.in_(COUNTED)
    return [
        func.count(PollingUnit.id).label("polling_units"),
        # Reported: in, not rejected. Only approved results count in the votes.
        func.sum(case((ResultVersion.status.in_(RECEIVED), 1), else_=0)).label("reported"),
        func.sum(case((counted, 1), else_=0)).label("approved"),
        func.sum(case((ResultVersion.status.in_(WAITING), 1), else_=0)).label("waiting"),
        func.sum(case((ResultVersion.status == ResultStatus.REJECTED, 1), else_=0)).label("rejected"),
        func.sum(case((ResultVersion.status == ResultStatus.FLAGGED, 1), else_=0)).label("flagged"),
        func.coalesce(func.sum(act_now.c.n), 0).label("act_now"),
        *[func.sum(case((counted, _figure(ResultVersion.figures["parties"][code])), else_=0)).label(f"p{i}")
          for i, code in enumerate(codes)],
    ]


def _figures(row, codes: list[str]) -> Figures:
    return Figures(
        polling_units=int(row["polling_units"] or 0), reported=int(row["reported"] or 0),
        approved=int(row["approved"] or 0), waiting=int(row["waiting"] or 0),
        rejected=int(row["rejected"] or 0), flagged=int(row["flagged"] or 0), act_now=int(row["act_now"] or 0),
        totals={code: int(row[f"p{i}"] or 0) for i, code in enumerate(codes)},
    )


def _names(db: Session, level: str, ids) -> dict[uuid.UUID, tuple[str, str]]:
    ids = [i for i in ids if i is not None]
    if not ids:
        return {}
    table = AREA_TABLE[level]
    return {r[0]: (r[1], r[2]) for r in db.execute(select(table.id, table.code, table.name).where(table.id.in_(ids)))}


def _check_parents(path: tuple[str, ...], parents: dict[str, uuid.UUID]) -> str:
    """The level in view: the deepest parent, or Nigeria."""
    for level in parents:
        if level not in path or level in ("nigeria", "polling_unit"):
            raise ResultsAreaError(422, f"{level!r} is not a level of this election ({' > '.join(path)}).")
    if not parents:
        return "nigeria"
    deepest = max(parents, key=path.index)
    # Every parent sits on the path above the deepest one; gaps are fine
    # (a coordinator's link may name only their LGA).
    return deepest


def _home(db: Session, election: Election, user: User, path: tuple[str, ...]) -> list[Crumb] | None:
    """For a coordinator: the deepest area of the path holding every polling
    unit they may see (their LGA, or the constituency their ward is in)."""
    if user.sees_whole_state:
        return None
    statement = polling_units_in(election, user, {})
    chain: list[Crumb] = []
    for level in path[1:]:
        if level == "polling_unit":
            break
        ids = db.scalars(statement.with_only_columns(AREA_COLUMN[level]).distinct().limit(2)).all()
        if len(ids) != 1 or ids[0] is None:
            break
        name = _names(db, level, ids)[ids[0]][1]
        chain.append(Crumb(level, ids[0], name))
    return chain


def results_view(db: Session, election: Election, user: User, parents: dict[str, uuid.UUID]) -> ResultsView:
    path = path_of(election)
    level = _check_parents(path, parents)
    home = _home(db, election, user, path)
    moved = False
    if home and any(parents.get(c.level) != c.id for c in home):
        # A coordinator starts at their own area and never sees one above it
        # (or beside it): answer with their area instead.
        parents = {c.level: c.id for c in home}
        level = home[-1].level
        moved = True
    child_level = path[path.index(level) + 1]
    parties = tracked_parties(db, election)
    codes = [c for c, _ in parties]

    base, act_now = _base(election, user, parents)
    cols = _figure_columns(codes, act_now)
    latest = func.max(case((ResultVersion.status.in_(RECEIVED), ResultVersion.received_at))).label("latest")

    # One pass, grouped by child area; the area's own figures are the sum of
    # its children's (each polling unit is in exactly one child).
    child_col = AREA_COLUMN[child_level]
    extra = [latest]
    if child_level != "polling_unit":
        below_level = path[path.index(child_level) + 1]
        extra.append(func.count(func.distinct(AREA_COLUMN[below_level])).label("below"))
        extra.append(func.count(func.distinct(LGA.state_id)).label("states"))
        extra.append(func.count(func.distinct(Ward.id)).label("wards"))
    else:
        published = and_(Result.published_version_id == Result.current_version_id,
                         ResultVersion.status == ResultStatus.CHECKED)
        extra += [Result.id.label("result_id"), ResultVersion.version_number.label("version_number"),
                  func.bool_or(func.coalesce(published, False)).label("published"),
                  ResultVersion.status.label("status")]
    group = [child_col] if child_level != "polling_unit" else [PollingUnit.id, Result.id,
                                                               ResultVersion.version_number, ResultVersion.status]
    rows = db.execute(base.with_only_columns(child_col.label("area_id"), *cols, *extra).group_by(*group)).mappings().all()
    area = Figures(totals={code: 0 for code in codes})
    for r in rows:
        f = _figures(r, codes)
        area.polling_units += f.polling_units
        area.reported += f.reported
        area.approved += f.approved
        area.waiting += f.waiting
        area.rejected += f.rejected
        area.flagged += f.flagged
        area.act_now += f.act_now
        for code in codes:
            area.totals[code] += f.totals[code]
    stamps = [r["latest"] for r in rows if r["latest"] is not None]
    left_out, not_contested = _muted(db, election, child_level, parents) if home is None else ([], [])
    if level != "nigeria" and area.polling_units == 0 and not left_out:
        raise ResultsAreaError(404, "Nothing here votes in this election, or it is outside your area.")

    children: list[ChildArea] = []
    if child_level == "polling_unit":
        pus = {r[0]: (r[1], r[2]) for r in db.execute(
            select(PollingUnit.id, PollingUnit.full_code, PollingUnit.name)
            .where(PollingUnit.id.in_([r["area_id"] for r in rows])))} if rows else {}
        for r in rows:
            code, name = pus[r["area_id"]]
            st = r["status"].value if r["status"] is not None else "not_reported"
            children.append(ChildArea("polling_unit", r["area_id"], code, name, _figures(r, codes), status=st,
                                      result_id=r["result_id"], version_number=r["version_number"],
                                      published=bool(r["published"])))
    else:
        names = _names(db, child_level, [r["area_id"] for r in rows])
        state_names: dict[uuid.UUID, str] = {}
        if child_level in ("senatorial_district", "federal_constituency", "state_constituency"):
            table = AREA_TABLE[child_level]
            state_names = dict(db.execute(
                select(table.id, State.name).join(State, State.id == table.state_id)
                .where(table.id.in_([r["area_id"] for r in rows if r["area_id"] is not None]))).all())
        partial_ids: set[uuid.UUID] = set()
        if child_level == "lga" and ("federal_constituency" in parents or "state_constituency" in parents):
            all_wards = dict(db.execute(
                select(Ward.lga_id, func.count()).where(Ward.lga_id.in_([r["area_id"] for r in rows]))
                .group_by(Ward.lga_id)).all())
            partial_ids = {r["area_id"] for r in rows if r["wards"] < all_wards.get(r["area_id"], 0)}
        for r in rows:
            if r["area_id"] is None:
                continue
            code, name = names[r["area_id"]]
            children.append(ChildArea(
                child_level, r["area_id"], code, name, _figures(r, codes),
                below=int(r["below"]), states=int(r["states"]),
                state_name=state_names.get(r["area_id"]),
                partial=r["area_id"] in partial_ids,
            ))
    children.sort(key=lambda c: (c.code if child_level == "polling_unit" else c.name))

    return ResultsView(
        election=election, path=path, level=level, child_level=child_level,
        crumbs=_crumbs(db, path, parents), area=area, below_area=len(children),
        parties=parties, children=children,
        left_out=left_out, not_contested=not_contested, latest_result_at=max(stamps) if stamps else None,
        home=home, moved_home=moved,
    )


def _crumbs(db: Session, path: tuple[str, ...], parents: dict[str, uuid.UUID]) -> list[Crumb]:
    out = [Crumb("nigeria", None, "Nigeria")]
    for level in sorted(parents, key=path.index):
        got = _names(db, level, [parents[level]]).get(parents[level])
        if got is None:
            raise ResultsAreaError(404, f"{LEVEL_LABEL[level]} not found.")
        out.append(Crumb(level, parents[level], got[1]))
    return out


def _muted(db: Session, election: Election, child_level: str, parents: dict[str, uuid.UUID]):
    """The election's areas at the child level that have no figures: left out,
    and (governorship) no election on this day; within the parents."""
    held = ELECTION_AREA.get(election.election_type)
    if election.election_day_id is None or held is None or held[0] != child_level:
        return [], []
    level, column = held
    table = AREA_TABLE[level]
    statement = select(table.id, table.name, ElectionConstituency.left_out_reason,
                       ElectionConstituency.not_contested_reason, State.name).select_from(ElectionConstituency)
    if level == "state":
        statement = statement.join(State, State.id == column)
    else:
        statement = statement.join(table, table.id == column).join(State, State.id == table.state_id)
    statement = (
        statement.where(ElectionConstituency.election_id == election.id,
               (ElectionConstituency.left_out_at.is_not(None)) | (ElectionConstituency.not_contested_reason.is_not(None)))
        .order_by(table.name)
    )
    for parent, area_id in parents.items():
        if parent == "zone":
            statement = statement.where(State.zone_id == area_id)
        elif parent == "state":
            statement = statement.where(State.id == area_id)
    left_out, not_contested = [], []
    for area_id, name, left_reason, none_reason, state_name in db.execute(statement):
        if none_reason:
            not_contested.append(MutedArea(level, area_id, name, none_reason, state_name))
        else:
            left_out.append(MutedArea(level, area_id, name, left_reason or "Left out", state_name))
    return left_out, not_contested


def now() -> datetime:
    return datetime.now(timezone.utc)
