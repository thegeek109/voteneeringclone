"""Staff: the national Results screen (days and elections; one area's figures)."""

from __future__ import annotations

import uuid
from datetime import date as DateType
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_room, require_staff
from app.models.auth import User
from app.models.election import Election, ElectionConstituency, ElectionDay
from app.services import election_days as days_service
from app.services import results_national as service
from app.services.election_areas import path_of
from app.services.elections import election_type_key

router = APIRouter(tags=["Results"])


class TabOut(BaseModel):
    id: uuid.UUID
    name: str
    type: str
    type_label: str  # the tab: "Senate"
    seat_label: str  # "109 seats", "28 states", "National"
    is_current: bool
    archived: bool = False
    # A test election: the picker shows TEST and never opens on it by itself.
    is_test: bool = False


class ResultsDayOut(BaseModel):
    # A day's id, or None for an older election that belongs to no day (it
    # is listed on its own, with its date).
    id: uuid.UUID | None
    label: str  # "Presidential & National Assembly · Sat 16 Jan 2027"
    date: DateType
    is_current: bool
    elections: list[TabOut]
    # A test day: listed with TEST; never the picker's default.
    is_test: bool = False


def _date_text(d: DateType) -> str:
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b %Y')}"


@router.get("/results/days", response_model=list[ResultsDayOut])
def results_days(
    archived: bool = Query(False, description="true: archived elections too (marked archived)."),
    _: User = Depends(require_room), db: Session = Depends(get_db),
):
    """The room's election picker (day dropdown and election tabs): election
    days in date order, then older elections (no day), latest first.
    Archived elections are left out unless ``archived=true``; a day left with
    none is left out too. Staff and the legal team (read-only: names, dates
    and types only, which their INEC comparison and legal desk pickers need)."""
    def shown(e: Election) -> bool:
        return archived or e.archived_at is None

    days = db.scalars(select(ElectionDay).order_by(ElectionDay.day_date)).all()
    ids = [e.id for d in days for e in d.elections]
    set_up = dict(db.execute(
        select(ElectionConstituency.election_id, func.count())
        .where(ElectionConstituency.election_id.in_(ids), ElectionConstituency.not_contested_reason.is_(None))
        .group_by(ElectionConstituency.election_id)).all()) if ids else {}
    out = []
    for d in days:
        tabs = [TabOut(id=e.id, name=e.name, type=election_type_key(e),
                       type_label=days_service.TYPE_LABEL.get(e.election_type, e.name),
                       seat_label=days_service.seat_label(e, set_up.get(e.id, 0)), is_current=e.is_current,
                       archived=e.archived_at is not None, is_test=e.is_test)
                for e in days_service.ordered(d.elections) if shown(e)]
        if tabs:
            out.append(ResultsDayOut(id=d.id, label=days_service.day_label(d), date=d.day_date,
                                     is_current=d.is_current, elections=tabs, is_test=d.is_test))
    for e in db.scalars(select(Election).where(Election.election_day_id.is_(None))
                        .order_by(Election.election_date.desc(), Election.name)).all():
        if not shown(e):
            continue
        out.append(ResultsDayOut(
            id=None, label=f"{e.name} · {_date_text(e.election_date)}", date=e.election_date, is_current=e.is_current,
            elections=[TabOut(id=e.id, name=e.name, type=election_type_key(e),
                              type_label=days_service.TYPE_LABEL.get(e.election_type, e.name),
                              seat_label="Earlier election", is_current=e.is_current,
                              archived=e.archived_at is not None)],
        ))
    return out


class FiguresOut(BaseModel):
    polling_units: int  # vote in the election here, each counted once
    reported: int  # results in: a current result, not rejected (approved or waiting for approval)
    approved: int = 0  # approved (Checked): the only results in the votes and party totals
    waiting: int = 0  # awaiting check or flagged: "Waiting for approval", not in the votes
    rejected: int  # sent but set aside: neither reported nor in the votes
    flagged: int
    act_now: int  # open "act now" escalations at the legal desk
    totals: dict[str, int]  # tracked parties' codes, then OTHERS


class AreaRefOut(BaseModel):
    level: str
    id: uuid.UUID | None
    name: str


class ChildOut(BaseModel):
    level: str
    id: uuid.UUID
    code: str
    name: str
    figures: FiguresOut
    below: int | None = None  # areas of the next level down it holds
    states: int | None = None
    state_name: str | None = None
    partial: bool = False  # an LGA only partly inside the constituency
    status: str | None = None  # polling units: not_reported, awaiting_check, flagged, checked, rejected
    result_id: uuid.UUID | None = None
    version_number: int | None = None
    published: bool = False  # polling units: on the public live site


class MutedOut(BaseModel):
    level: str
    id: uuid.UUID
    name: str
    reason: str
    state_name: str | None = None


class PartyOut(BaseModel):
    code: str
    name: str


class LevelOut(BaseModel):
    level: str
    label: str


class ResultsAreaOut(BaseModel):
    election: TabOut
    election_date: DateType
    # The election's own areas that hold an election (left-out ones included):
    # "109 senatorial districts", "28 states".
    areas_set_up: int
    path: list[LevelOut]
    level: str  # the area in view
    child_level: str
    crumbs: list[AreaRefOut]  # Nigeria first, the area in view last
    area: FiguresOut
    parties: list[PartyOut]
    children: list[ChildOut]
    left_out: list[MutedOut]
    not_contested: list[MutedOut]
    latest_result_at: datetime | None
    # Coordinators: the area they start at (Nigeria for everyone else) and
    # whether this answer was moved there.
    home: list[AreaRefOut] | None
    moved_home: bool


def _figures(f: service.Figures) -> FiguresOut:
    return FiguresOut(polling_units=f.polling_units, reported=f.reported, approved=f.approved,
                      waiting=f.waiting, rejected=f.rejected,
                      flagged=f.flagged, act_now=f.act_now, totals=f.totals)


@router.get("/elections/{election_id}/results", response_model=ResultsAreaOut)
def results_area(
    election_id: uuid.UUID,
    within: list[str] = Query(default_factory=list, description="The area as level:id, with its parents"),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """One area of an election's results path and its child areas, with
    agent-reported figures (each polling unit once). Staff, within scope."""
    e = db.get(Election, election_id)
    if e is None:
        raise HTTPException(404, "Election not found.")
    parents: dict[str, uuid.UUID] = {}
    for item in within:
        name, _, value = item.partition(":")
        try:
            parents[name] = uuid.UUID(value)
        except ValueError:
            raise HTTPException(422, f"within={item!r}: give level:id.") from None
    try:
        v = service.results_view(db, e, user, parents)
    except service.ResultsAreaError as exc:
        raise HTTPException(exc.status_code, exc.message) from None
    set_up = db.scalar(select(func.count()).select_from(ElectionConstituency).where(
        ElectionConstituency.election_id == e.id, ElectionConstituency.not_contested_reason.is_(None))) or 0
    return ResultsAreaOut(
        election=TabOut(id=e.id, name=e.name, type=election_type_key(e),
                        type_label=days_service.TYPE_LABEL.get(e.election_type, e.name),
                        seat_label=days_service.seat_label(e, set_up) if e.election_day_id else "Earlier election",
                        is_current=e.is_current, archived=e.archived_at is not None, is_test=e.is_test),
        election_date=e.election_date, areas_set_up=set_up,
        path=[LevelOut(level=lv, label=days_service.LEVEL_LABEL[lv]) for lv in path_of(e)],
        level=v.level, child_level=v.child_level,
        crumbs=[AreaRefOut(level=c.level, id=c.id, name=c.name) for c in v.crumbs],
        area=_figures(v.area),
        parties=[PartyOut(code=c, name=n) for c, n in v.parties],
        children=[ChildOut(level=c.level, id=c.id, code=c.code, name=c.name, figures=_figures(c.figures),
                           below=c.below, states=c.states, state_name=c.state_name, partial=c.partial,
                           status=c.status, result_id=c.result_id, version_number=c.version_number,
                           published=c.published)
                  for c in v.children],
        left_out=[MutedOut(level=m.level, id=m.id, name=m.name, reason=m.reason, state_name=m.state_name)
                  for m in v.left_out],
        not_contested=[MutedOut(level=m.level, id=m.id, name=m.name, reason=m.reason, state_name=m.state_name)
                       for m in v.not_contested],
        latest_result_at=v.latest_result_at,
        home=[AreaRefOut(level=c.level, id=c.id, name=c.name) for c in v.home] if v.home is not None else None,
        moved_home=v.moved_home,
    )


class LocatedOut(BaseModel):
    election_id: uuid.UUID
    level: str
    level_label: str
    id: uuid.UUID | None
    code: str
    name: str
    # The asked-for area is in this election. Otherwise this is the nearest
    # level above it that is ("Not in this election").
    same: bool
    within: list[str]
    pu_code: str | None


@router.get("/elections/{election_id}/locate", response_model=LocatedOut)
def locate_area(
    election_id: uuid.UUID,
    level: str = Query(description="zone, state, senatorial_district, federal_constituency, state_constituency, "
                                   "lga, ward or polling_unit"),
    area: str = Query(description="The area's id, or a polling unit's code"),
    user: User = Depends(require_staff), db: Session = Depends(get_db),
):
    """The same area in another election (election tabs keep the area, spec
    8.22): the area itself if the election covers it, else the nearest level
    above it that it does. Staff, within scope."""
    from app.services import election_areas
    from app.services.agents import find_pu

    e = db.get(Election, election_id)
    if e is None:
        raise HTTPException(404, "Election not found.")
    if level == "polling_unit" and "-" in area:
        pu = find_pu(db, area)
        area_id = pu.id if pu is not None else None
    else:
        try:
            area_id = uuid.UUID(area)
        except ValueError:
            raise HTTPException(422, "area: give an id (or a polling unit code).") from None
    try:
        got = election_areas.locate(db, e, user, level, area_id) if area_id is not None else None
    except election_areas.AreaLevelError as exc:
        raise HTTPException(422, str(exc)) from None
    if got is None:
        raise HTTPException(404, "Area not found.")
    return LocatedOut(election_id=e.id, level=got.level, level_label=days_service.LEVEL_LABEL[got.level],
                      id=got.id, code=got.code, name=got.name, same=got.same, within=got.within,
                      pu_code=got.pu_code)
