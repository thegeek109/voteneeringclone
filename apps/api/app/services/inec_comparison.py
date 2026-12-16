"""The INEC comparison pages: agent-confirmed figures next to INEC's (IReV),
for every polling unit, from Nigeria down to one unit.

Each polling unit is in exactly one status (``inec.figures_status``):

- Match: both sources have it and every party figure and the total valid
  votes are the same;
- Differs: both have it and any of those differs;
- Waiting for INEC: an agent result, and INEC has not posted the unit (or
  its image is not read in full yet);
- No agent result: everything else, including units INEC has posted that no
  agent has confirmed.

The four add up to the area's polling units. The agent side is the current
version (a rejected one is no agent result); the INEC side the latest reading
of INEC's latest image. Nothing here changes a figure: a difference is shown,
never fixed. "Send to the review queue" adds a finding to the agent's version
so a reviewer looks at it; "Check INEC now" queues a fetcher pass (part 1,
``irev_fetch``) for the area.

Roll-ups are one grouped query over the units the election covers, each once,
in the reader's scope; answers are cached ``CACHE_SECONDS`` per election, area
and scope.
"""

from __future__ import annotations

import logging
import re
import threading
import time as _time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Numeric, and_, case, cast, func, literal, or_, select
from sqlalchemy.orm import Session

from app.models.agents import AuditLog
from app.models.auth import User, UserRole
from app.models.election import Election
from app.models.geography import (
    LGA, FederalConstituency, GeopoliticalZone, PollingUnit, SenatorialDistrict, State, StateConstituency, Ward,
)
from app.models.inec import (
    InecComparison, IrevDocument, IrevPosting, IrevReading, IrevReadingSource, IrevSource, IrevWard,
)
from app.models.jobs import Job, JobStatus
from app.models.results import Result, ResultStatus, ResultVersion
from app.services import audit, inec, jobs
from app.services.agents import find_pu
from app.services.election_areas import path_of
from app.services.irev_fetch import FETCH, election_wards
from app.services.results import INEC_DIFFERS
from app.services.results_national import AREA_COLUMN, polling_units_in, tracked_parties
from app.services.results_national import _home as results_home
from app.services.results_national import _muted as results_muted
from app.services.scope import can_see_polling_unit, ward_clause
from app.services.situation import place_name

# Each election drills through its own path, the same as the result pages
# (``path_of``: e.g. Senate: Nigeria > zone > senatorial district > LGA > ward
# > polling unit), grouped by the same columns (``AREA_COLUMN``).
CONSTITUENCY = {"senatorial_district": SenatorialDistrict, "federal_constituency": FederalConstituency,
                "state_constituency": StateConstituency}
AREA_LEVELS = ("zone", "state", *CONSTITUENCY, "lga", "ward")
LEVEL_LABEL = {"nigeria": "Nigeria", "zone": "Geopolitical zone", "state": "State",
               "senatorial_district": "Senatorial district", "federal_constituency": "Federal constituency",
               "state_constituency": "State constituency", "lga": "Local government", "ward": "Ward",
               "polling_unit": "Polling unit"}
CHILD_TITLE = {"zone": "Geopolitical zones", "state": "States", "senatorial_district": "Senatorial districts",
               "federal_constituency": "Federal constituencies (House of Reps)",
               "state_constituency": "State constituencies (House of Assembly)", "lga": "Local governments",
               "ward": "Wards", "polling_unit": "Polling units"}
NOUN = {"zone": ("geopolitical zone", "geopolitical zones"), "state": ("state", "states"),
        "senatorial_district": ("senatorial district", "senatorial districts"),
        "federal_constituency": ("federal constituency", "federal constituencies"),
        "state_constituency": ("state constituency", "state constituencies"),
        "lga": ("local government", "local governments"), "ward": ("ward", "wards"),
        "polling_unit": ("polling unit", "polling units")}

# Who may press "Check INEC now" (coordinators only inside their own area).
CHECK_ROLES = frozenset({UserRole.COORDINATOR, UserRole.ADMIN, UserRole.SUPER_ADMIN})
CHECK_COOLDOWN = timedelta(minutes=2)
CACHE_SECONDS = 10.0
GAPS = 4

STATUSES = (inec.FIGURES_MATCH, inec.FIGURES_DIFFERS, inec.FIGURES_WAITING, inec.FIGURES_NO_AGENT)
STATUS_LABELS = {
    inec.FIGURES_MATCH: "Match",
    inec.FIGURES_DIFFERS: "Differs",
    inec.FIGURES_WAITING: "Waiting for INEC",
    inec.FIGURES_NO_AGENT: "No agent result",
}
NOTICE = ("Agent figures are agent-reported. INEC figures are read from INEC's IReV copy. Neither is an "
          "official result. Comparing them never changes either one.")


UNAVAILABLE_PHOTO = "The agent's photo is not available from storage right now. The figures are shown."
UNAVAILABLE_COPY = "INEC's image is not available from storage right now. The figures are shown."
log = logging.getLogger(__name__)


class ComparisonError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- Areas: codes in, crumbs out ---------------------------------------------------------------


@dataclass
class Area:
    level: str
    id: uuid.UUID | None
    # NC, 31, 31-plateau-north, 31-jos-north-bassa, 31-12, 31-12-02
    code: str | None
    name: str
    parents: dict[str, uuid.UUID]  # the area and every area above it on the path, by level
    crumbs: list[dict[str, Any]]
    path: tuple[str, ...]
    zone: str | None = None
    state: str | None = None  # the state's name (every area below a zone is in one state)
    # An LGA under a federal constituency (House of Reps): that constituency's
    # code, since such an LGA may be split between two.
    within: str | None = None


def _part(code: str) -> str:
    return code.strip().zfill(2)


def _crumb(level: str, code: str | None, name: str, within: str | None = None) -> dict[str, Any]:
    return {"level": level, "code": code, "name": name, "within": within}


def state_display(name: str) -> str:
    upper = name.upper()
    return "FCT" if upper.startswith("FCT") or "CAPITAL" in upper else area_name(name)


def area_name(name: str) -> str:
    """A place name as people write it, with the FCT kept in capitals."""
    return re.sub(r"\bFct\b", "FCT", place_name(name))


# --- Constituency codes ---------------------------------------------------------------------------
# A senatorial district or constituency is stored with its name as its code
# ("JOS NORTH/BASSA"), unique only within its state. Its link code joins the
# state's code and the name in lower case, every run of other characters one
# hyphen: 31-jos-north-bassa. These two functions are the only place codes
# are made and read; a test checks every code is unique within its state
# across the full national sheet.


def name_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def constituency_code(state_code: str, name: str) -> str:
    return f"{state_code}-{name_slug(name)}"


def find_constituency(db: Session, level: str, code: str):
    """The senatorial district or constituency a link code names, or 404."""
    table = CONSTITUENCY[level]
    m = re.fullmatch(r"\s*(\d{1,2})-([a-z0-9]+(?:-[a-z0-9]+)*)\s*", (code or "").lower())
    state = db.scalar(select(State).where(State.code == _part(m.group(1)))) if m else None
    if state is not None:
        for area in db.scalars(select(table).where(table.state_id == state.id)):
            if name_slug(area.name) == m.group(2):
                return area
    raise ComparisonError(404, f"{LEVEL_LABEL[level]} not found.")


# --- Areas along the election's path --------------------------------------------------------------


def _labels(db: Session, level: str, ids) -> dict[uuid.UUID, tuple[str, str, str | None]]:
    """(link code, name, state name) of each area of a level."""
    ids = [i for i in ids if i is not None]
    if not ids:
        return {}
    if level == "zone":
        return {i: (c, area_name(n), None) for i, c, n in db.execute(
            select(GeopoliticalZone.id, GeopoliticalZone.code, GeopoliticalZone.name)
            .where(GeopoliticalZone.id.in_(ids)))}
    if level == "state":
        return {i: (c, state_display(n), None) for i, c, n in db.execute(
            select(State.id, State.code, State.name).where(State.id.in_(ids)))}
    if level in CONSTITUENCY:
        table = CONSTITUENCY[level]
        return {i: (constituency_code(sc, n), area_name(n), state_display(sn)) for i, n, sc, sn in db.execute(
            select(table.id, table.name, State.code, State.name).join(State, State.id == table.state_id)
            .where(table.id.in_(ids)))}
    if level == "lga":
        return {i: (f"{sc}-{c}", area_name(n), state_display(sn)) for i, c, n, sc, sn in db.execute(
            select(LGA.id, LGA.code, LGA.name, State.code, State.name).join(State, State.id == LGA.state_id)
            .where(LGA.id.in_(ids)))}
    return {i: (f"{sc}-{lc}-{c}", area_name(n), state_display(sn)) for i, c, n, lc, sc, sn in db.execute(
        select(Ward.id, Ward.code, Ward.name, LGA.code, State.code, State.name)
        .join(LGA, LGA.id == Ward.lga_id).join(State, State.id == LGA.state_id).where(Ward.id.in_(ids)))}


def _not_on_path(level: str, path: tuple[str, ...]) -> ComparisonError:
    levels = " > ".join(LEVEL_LABEL[lv] for lv in path)
    return ComparisonError(422, f"{LEVEL_LABEL.get(level, level)} is not a level of this election ({levels}).")


def _area(db: Session, path: tuple[str, ...], parents: dict[str, uuid.UUID]) -> Area:
    """The deepest of the parents, with the crumbs from Nigeria down to it."""
    crumbs = [_crumb("nigeria", None, "Nigeria")]
    if not parents:
        return Area("nigeria", None, None, "Nigeria", {}, crumbs, path)
    levels = sorted(parents, key=path.index)
    fc_code = None
    for level in levels:
        got = _labels(db, level, [parents[level]]).get(parents[level])
        if got is None:
            raise ComparisonError(404, f"{LEVEL_LABEL[level]} not found.")
        code, name, _ = got
        crumbs.append(_crumb(level, code, name, fc_code if level == "lga" else None))
        if level == "federal_constituency":
            fc_code = code
    deepest = levels[-1]
    last = crumbs[-1]
    zone_name = state_name = None
    if deepest == "zone":
        zone_name = last["name"]
    else:
        # Every area below a zone is inside one state.
        state = db.get(State, _state_id(db, deepest, parents[deepest]))
        state_name = state_display(state.name)
        zone = db.get(GeopoliticalZone, state.zone_id) if state.zone_id else None
        zone_name = place_name(zone.name) if zone else None
    return Area(deepest, parents[deepest], last["code"], last["name"], dict(parents), crumbs, path,
                zone=zone_name, state=state_name, within=last["within"])


def _state_id(db: Session, level: str, area_id: uuid.UUID) -> uuid.UUID:
    if level == "state":
        return area_id
    if level in CONSTITUENCY:
        return db.get(CONSTITUENCY[level], area_id).state_id
    if level == "lga":
        return db.get(LGA, area_id).state_id
    return db.scalar(select(LGA.state_id).join(Ward, Ward.lga_id == LGA.id).where(Ward.id == area_id))


def _anchor(db: Session, level: str, code: str) -> dict[str, uuid.UUID | None]:
    """The area a code names, and every area it sits in, by level."""
    code = code.strip()
    if level == "zone":
        zone = db.scalar(select(GeopoliticalZone).where(GeopoliticalZone.code == code.upper()))
        if zone is None:
            raise ComparisonError(404, "Geopolitical zone not found.")
        return {"zone": zone.id}
    if level in CONSTITUENCY:
        area = find_constituency(db, level, code)
        state = db.get(State, area.state_id)
        return {level: area.id, "state": state.id, "zone": state.zone_id}
    parts = code.split("-")
    want = {"state": 1, "lga": 2, "ward": 3}[level]
    if len(parts) != want or not all(p.strip().isalnum() for p in parts):
        raise ComparisonError(404, f"{LEVEL_LABEL[level]} not found.")
    parts = [_part(p) for p in parts]
    state = db.scalar(select(State).where(State.code == parts[0]))
    if state is None:
        raise ComparisonError(404, f"{LEVEL_LABEL[level]} not found.")
    out: dict[str, uuid.UUID | None] = {"state": state.id, "zone": state.zone_id}
    if level == "state":
        return out
    lga = db.scalar(select(LGA).where(LGA.state_id == state.id, LGA.code == parts[1]))
    if lga is None:
        raise ComparisonError(404, "Local government not found.")
    out.update(lga=lga.id, senatorial_district=lga.senatorial_district_id)
    if level == "lga":
        return out
    ward = db.scalar(select(Ward).where(Ward.lga_id == lga.id, Ward.code == parts[2]))
    if ward is None:
        raise ComparisonError(404, "Ward not found.")
    out.update(ward=ward.id, federal_constituency=ward.federal_constituency_id,
               state_constituency=ward.state_constituency_id)
    return out


def resolve(db: Session, election: Election, level: str, code: str | None, within: str | None = None) -> Area:
    """The area named by its level and code, with every area above it on the
    election's path. ``within``: for an LGA in a House of Reps election, the
    federal constituency it is opened from (needed when the LGA is split)."""
    path = path_of(election)
    if level == "nigeria":
        return _area(db, path, {})
    if level not in AREA_LEVELS:
        raise ComparisonError(422, "Give a level (zone, state, senatorial_district, federal_constituency, "
                                   "state_constituency, lga or ward) and its code.")
    if level not in path:
        raise _not_on_path(level, path)
    if not code:
        raise ComparisonError(422, f"Give the {LEVEL_LABEL[level].lower()}'s code.")
    ids = _anchor(db, level, code)
    if level == "lga" and "federal_constituency" in path:
        held = set(db.scalars(select(Ward.federal_constituency_id).where(Ward.lga_id == ids["lga"]).distinct()))
        if within:
            fc = find_constituency(db, "federal_constituency", within)
            if fc.id not in held:
                raise ComparisonError(404, "This local government is not in that federal constituency.")
            ids["federal_constituency"] = fc.id
        elif len(held) == 1:
            ids["federal_constituency"] = next(iter(held))
        else:
            raise ComparisonError(422, "This local government is split between federal constituencies: "
                                       "open it from one of them.")
    parents = {}
    for lv in path[1:path.index(level) + 1]:
        if ids.get(lv) is None:
            raise ComparisonError(404, "Nothing here votes in this election.")
        parents[lv] = ids[lv]
    return _area(db, path, parents)


def area_of_pu(db: Session, election: Election, pu: PollingUnit) -> Area:
    """The unit's ward, with the crumbs along the election's path."""
    ward = pu.ward
    lga = ward.lga
    path = path_of(election)
    ids = {"zone": lga.state.zone_id, "state": lga.state_id, "senatorial_district": lga.senatorial_district_id,
           "federal_constituency": ward.federal_constituency_id, "state_constituency": ward.state_constituency_id,
           "lga": lga.id, "ward": ward.id}
    area = _area(db, path, {lv: ids[lv] for lv in path[1:-1] if ids.get(lv) is not None})
    area.crumbs.append(_crumb("polling_unit", pu.full_code, pu.full_code))
    return area


def home_of(db: Session, election: Election, user: User) -> Area | None:
    """A coordinator's own area, found as the result pages find it: the
    deepest area of the path holding every unit they may see. None for
    whole-state staff (they start at Nigeria)."""
    if user.sees_whole_state:
        return None
    if user.scope_lga_id is None and user.scope_ward_id is None:
        raise ComparisonError(403, "Not allowed.")
    path = path_of(election)
    chain = results_home(db, election, user, path) or []
    return _area(db, path, {c.level: c.id for c in chain})


def _scope_key(user: User) -> str:
    if user.sees_whole_state:
        return "all"
    return f"{user.role.value}:{user.scope_lga_id}:{user.scope_ward_id}"


# --- The status of each unit, in SQL -------------------------------------------------------------


def _with_status(election: Election, user: User, parents: dict[str, uuid.UUID]):
    """Units the election covers, in scope, under the parents, with their
    comparison, current agent version and INEC reading joined. A unit with an
    agent result and no comparison row is waiting for INEC."""
    statement = (
        polling_units_in(election, user, parents)
        .outerjoin(InecComparison, and_(InecComparison.election_id == election.id,
                                        InecComparison.polling_unit_id == PollingUnit.id))
        .outerjoin(Result, and_(Result.polling_unit_id == PollingUnit.id, Result.election_id == election.id))
        .outerjoin(ResultVersion, and_(ResultVersion.id == Result.current_version_id,
                                       ResultVersion.status != ResultStatus.REJECTED))
    )
    status = case(
        (InecComparison.id.is_not(None), InecComparison.figures_status),
        (ResultVersion.id.is_not(None), literal(inec.FIGURES_WAITING)),
        else_=literal(inec.FIGURES_NO_AGENT),
    )
    return statement, status


def _count_cols(status):
    return [
        func.count(PollingUnit.id).label("units"),
        *[func.count().filter(status == s).label(s) for s in STATUSES[:3]],
    ]


def _counts(row) -> dict[str, int]:
    units = int(row["units"] or 0)
    out = {s: int(row[s] or 0) for s in STATUSES[:3]}
    out[inec.FIGURES_NO_AGENT] = units - sum(out.values())
    out["units"] = units
    out["compared"] = out[inec.FIGURES_MATCH] + out[inec.FIGURES_DIFFERS]
    return out


def _empty_counts() -> dict[str, int]:
    return {**{s: 0 for s in STATUSES}, "units": 0, "compared": 0}


def _figure(element):
    return func.coalesce(cast(element.as_string(), Numeric), 0)


# --- One area -----------------------------------------------------------------------------------


_cache: dict[tuple, tuple[float, dict]] = {}
_locks: dict[tuple, threading.Lock] = {}
_guard = threading.Lock()


def clear_cache() -> None:
    with _guard:
        _cache.clear()


def comparison(db: Session, user: User, election: Election, level: str, code: str | None, *,
               within: str | None = None, use_cache: bool = True) -> dict[str, Any]:
    """The area's answer, cached per election, area and scope. While one
    rebuild runs, others get the last answer at once."""
    key = (election.id, level, (code or "").upper(), (within or "").upper(), _scope_key(user))
    if not use_cache:
        return build(db, user, election, level, code, within)
    hit = _cache.get(key)
    if hit and _time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    with _guard:
        lock = _locks.setdefault(key, threading.Lock())
    if not lock.acquire(blocking=hit is None):
        return hit[1]
    try:
        hit = _cache.get(key)
        if hit and _time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
        answer = build(db, user, election, level, code, within)
        _cache[key] = (_time.monotonic(), answer)
        return answer
    finally:
        lock.release()


def build(db: Session, user: User, election: Election, level: str, code: str | None,
          within: str | None = None) -> dict[str, Any]:
    started = _time.perf_counter()
    path = path_of(election)
    home = home_of(db, election, user)
    moved = False
    try:
        area = resolve(db, election, level, code, within)
    except ComparisonError:
        if home is None:
            raise
        # A coordinator asking for somewhere that is not on this path lands on their own area.
        area, moved = home, True
    if home is not None and not moved and any(area.parents.get(lv) != home.parents[lv] for lv in home.parents):
        # A coordinator starts at their own area and never sees one above or beside it.
        area, moved = home, True
    child_level = path[path.index(area.level) + 1]
    parties = tracked_parties(db, election)
    statement, status = _with_status(election, user, area.parents)

    if child_level == "polling_unit":
        children = _unit_rows(db, statement, status)
        totals = _empty_counts()
        for r in children:
            totals[r["status"]] += 1
            totals["units"] += 1
        totals["compared"] = totals[inec.FIGURES_MATCH] + totals[inec.FIGURES_DIFFERS]
    else:
        children, totals = _area_rows(db, statement, status, area, child_level)
    # Areas the election holds here with nothing to count: left out (e.g.
    # INEC postponed it) or no election on this day. Shown, never counted.
    left_out, not_contested = results_muted(db, election, child_level, area.parents) if home is None else ([], [])
    if area.level != "nigeria" and totals["units"] == 0 and not left_out:
        raise ComparisonError(404, "Nothing here votes in this election, or it is outside your area.")

    votes = _votes(db, statement, status, parties)
    gaps = _gaps(db, statement, status, area, children, child_level)
    return {
        "election": {"id": election.id, "name": election.name, "type": election.election_type.value,
                     "date": election.election_date, "day_id": election.election_day_id},
        "path": list(path),
        "area": {"level": area.level, "code": area.code, "name": area.name, "zone": area.zone,
                 "state": area.state, "within": area.within},
        "crumbs": area.crumbs,
        "moved_home": moved,
        "child_level": child_level,
        "child_title": CHILD_TITLE[child_level],
        "counts": totals,
        "children": children,
        "left_out": [_muted_out(m) for m in left_out],
        "not_contested": [_muted_out(m) for m in not_contested],
        "parties": [{"code": c, "name": n} for c, n in parties],
        "votes": votes,
        "gaps": gaps,
        "gaps_kind": "areas" if child_level != "polling_unit" and area.level in ("nigeria", "zone") else "units",
        "notice": NOTICE,
        "generated_at": _now(),
        "build_ms": round((_time.perf_counter() - started) * 1000),
    }


def _muted_out(m) -> dict[str, Any]:
    return {"level": m.level, "name": state_display(m.name) if m.level == "state" else area_name(m.name),
            "reason": m.reason, "state_name": state_display(m.state_name) if m.state_name else None}


def _area_rows(db: Session, statement, status, area: Area, child_level: str):
    path = area.path
    child_col = AREA_COLUMN[child_level]
    below = path[path.index(child_level) + 1]
    below_col = PollingUnit.id if below == "polling_unit" else AREA_COLUMN[below]
    rows = db.execute(statement.with_only_columns(
        child_col.label("area_id"), *_count_cols(status),
        func.count(func.distinct(below_col)).label("below"),
    ).group_by(child_col)).mappings().all()
    ids = [r["area_id"] for r in rows if r["area_id"] is not None]
    names = _labels(db, child_level, ids)
    # Under a federal constituency: an LGA with any ward in another
    # constituency is only partly here ("part of LGA").
    partial: set[uuid.UUID] = set()
    fc = area.parents.get("federal_constituency")
    if child_level == "lga" and fc is not None and ids:
        partial = set(db.scalars(select(Ward.lga_id).where(
            Ward.lga_id.in_(ids),
            or_(Ward.federal_constituency_id != fc, Ward.federal_constituency_id.is_(None))).distinct()))
    totals = _empty_counts()
    children = []
    one, many = NOUN[below]
    for r in rows:
        c = _counts(r)
        for k in totals:
            totals[k] += c[k]
        if r["area_id"] is None:
            continue
        code, name, state_name = names[r["area_id"]]
        n = int(r["below"] or 0)
        children.append({
            "level": child_level, "code": code, "name": name, "sub": f"{n:,} {one if n == 1 else many}",
            "counts": c,
            # The state it is in, for district and constituency cards grouped by state.
            "state_name": state_name if child_level in CONSTITUENCY else None,
            "partial": r["area_id"] in partial,
            "within": area.code if child_level == "lga" and fc is not None else None,
        })
    children.sort(key=lambda ch: ch["name"])
    return children, totals


def _unit_rows(db: Session, statement, status) -> list[dict[str, Any]]:
    """A ward's polling units, each with both totals of valid votes."""
    agent_valid = ResultVersion.figures["fields"]["valid"].as_integer()
    inec_valid = IrevReading.figures["fields"]["valid"].as_integer()
    rows = db.execute(
        statement.outerjoin(IrevReading, IrevReading.id == InecComparison.irev_reading_id)
        .with_only_columns(PollingUnit.full_code, PollingUnit.name, status.label("status"),
                           agent_valid.label("agent"), inec_valid.label("inec"),
                           func.coalesce(InecComparison.figures_gap, 0).label("gap"))
        .order_by(PollingUnit.full_code)
    ).mappings().all()
    return [{"level": "polling_unit", "code": r["full_code"], "name": place_name(r["name"]),
             "status": r["status"], "status_label": STATUS_LABELS[r["status"]],
             "agent_valid": r["agent"], "inec_valid": r["inec"] if r["status"] != inec.FIGURES_WAITING else None,
             "gap": int(r["gap"] or 0)} for r in rows]


def _votes(db: Session, statement, status, parties) -> dict[str, Any]:
    """Agent-reported against INEC (IReV), per party and the total valid
    votes, over the units both sources have (Match and Differs)."""
    both = status.in_((inec.FIGURES_MATCH, inec.FIGURES_DIFFERS))
    agent_fig = ResultVersion.figures
    irev_fig = IrevReading.figures
    cols = [func.count().label("units"),
            func.sum(_figure(agent_fig["fields"]["valid"])).label("a_valid"),
            func.sum(_figure(irev_fig["fields"]["valid"])).label("i_valid")]
    for i, (code, _) in enumerate(parties):
        cols.append(func.sum(_figure(agent_fig["parties"][code])).label(f"a{i}"))
        cols.append(func.sum(_figure(irev_fig["parties"][code])).label(f"i{i}"))
    row = db.execute(
        statement.join(IrevReading, IrevReading.id == InecComparison.irev_reading_id)
        .where(both).with_only_columns(*cols)
    ).mappings().one()
    out = []
    for i, (code, name) in enumerate(parties):
        a, b = int(row[f"a{i}"] or 0), int(row[f"i{i}"] or 0)
        out.append({"code": code, "name": name, "agent": a, "inec": b, "difference": b - a})
    a, b = int(row["a_valid"] or 0), int(row["i_valid"] or 0)
    return {"units": int(row["units"] or 0), "parties": out,
            "total": {"agent": a, "inec": b, "difference": b - a}}


def _signed(n: int) -> str:
    return "0" if n == 0 else ("+" if n > 0 else "−") + f"{abs(n):,}"


def _biggest_line(lines: list[dict[str, Any]]) -> dict[str, Any] | None:
    diff = [ln for ln in lines if inec.compared_line(ln) and ln.get("differs")]
    if not diff:
        return None
    # The largest; on a tie a party, which says more than the total.
    return max(diff, key=lambda ln: (abs(ln.get("difference") or 0), ln.get("kind") == "party"))


def _gaps(db: Session, statement, status, area: Area, children, child_level: str) -> list[dict[str, Any]]:
    """Nigeria and zones: the four child areas with the largest share of
    compared units that differ. Below: the four differing units with the
    largest difference."""
    if area.level in ("nigeria", "zone"):
        ranked = [ch for ch in children if ch["counts"][inec.FIGURES_DIFFERS] > 0]
        ranked.sort(key=lambda ch: (-ch["counts"][inec.FIGURES_DIFFERS] / ch["counts"]["compared"], ch["name"]))
        return [{"level": ch["level"], "code": ch["code"], "name": ch["name"],
                 "differ": ch["counts"][inec.FIGURES_DIFFERS], "compared": ch["counts"]["compared"],
                 "text": f"{ch['counts'][inec.FIGURES_DIFFERS]:,} of {ch['counts']['compared']:,} compared units differ"}
                for ch in ranked[:GAPS]]
    rows = db.execute(
        statement.where(status == inec.FIGURES_DIFFERS)
        .with_only_columns(PollingUnit.full_code, PollingUnit.name, InecComparison.lines, InecComparison.figures_gap)
        .order_by(InecComparison.figures_gap.desc(), PollingUnit.full_code).limit(GAPS)
    ).all()
    out = []
    for code, name, lines, gap in rows:
        line = _biggest_line(lines or [])
        what = f"{line['label']} {_signed(line['difference'])} at INEC" if line else ""
        out.append({"level": "polling_unit", "code": code, "name": place_name(name), "gap": gap,
                    "text": f"{place_name(name)}. {what}".strip()})
    return out


# --- One polling unit ----------------------------------------------------------------------------


def unit_status(db: Session, election: Election, pu: PollingUnit):
    """(status, comparison row or None, agent version or None)."""
    row = db.scalar(select(InecComparison).where(InecComparison.election_id == election.id,
                                                 InecComparison.polling_unit_id == pu.id))
    version = inec.current_version(db, election.id, pu.id)
    if row is not None:
        status = row.figures_status
    else:
        status = inec.FIGURES_WAITING if version is not None else inec.FIGURES_NO_AGENT
    return status, row, version


def find_unit(db: Session, user: User, election: Election, code: str) -> PollingUnit:
    pu = find_pu(db, code)
    if pu is None or not can_see_polling_unit(user, pu):
        raise ComparisonError(404, "Polling unit not found.")
    covered = db.scalar(polling_units_in(election, user, {"polling_unit": pu.id})
                        .with_only_columns(func.count(PollingUnit.id)))
    if not covered:
        raise ComparisonError(404, "This polling unit does not vote in this election.")
    return pu


def unit(db: Session, user: User, election: Election, pu: PollingUnit, *, storage, ip: str | None) -> dict[str, Any]:
    """Both sets of figures, the status, the two copies (short-lived links,
    audited), what happened, and the other differing units in the ward."""
    from app.services import photos as photo_service

    status, row, version = unit_status(db, election, pu)
    parties = tracked_parties(db, election)
    reading = db.get(IrevReading, row.irev_reading_id) if row is not None and row.irev_reading_id else None
    document = db.get(IrevDocument, row.irev_document_id) if row is not None and row.irev_document_id else None
    posting = db.get(IrevPosting, (election.id, pu.id))
    agent_fig = version.figures if version is not None else None
    irev_fig = reading.figures if reading is not None else None

    def value(fig, kind, key):
        if fig is None:
            return None
        return (fig.get(kind) or {}).get(key)

    lines = []
    for code, _ in parties:
        a, b = value(agent_fig, "parties", code), value(irev_fig, "parties", code)
        lines.append({"code": code, "name": inec.party_label(code), "agent": a, "inec": b,
                      "difference": (b - a) if a is not None and b is not None else None})
    a, b = value(agent_fig, "fields", "valid"), value(irev_fig, "fields", "valid")
    total = {"code": "TOTAL", "name": "Total valid votes", "agent": a, "inec": b,
             "difference": (b - a) if a is not None and b is not None else None}

    photo = None
    if version is not None and version.photo_id is not None:
        try:
            link = photo_service.view_link(db, user, version.photo_id, storage, ip=ip)
            photo = {"url": link.url, "expires_at": link.expires_at, "error": None}
        except photo_service.PhotoError as exc:
            photo = {"url": None, "expires_at": None, "error": exc.message}
        except Exception:  # noqa: BLE001 - storage not reachable or not set up: say so, never crash the page
            log.exception("agent photo link failed for %s", pu.full_code)
            photo = {"url": None, "expires_at": None, "error": UNAVAILABLE_PHOTO}
    copy = None
    if document is not None:
        copy = {"url": None, "expires_at": None, "content_type": document.content_type,
                "found_at": document.found_at, "inec_uploaded_at": document.inec_uploaded_at, "error": None}
        try:
            # Never hand out a link to nothing: the copy must be in storage.
            if storage.head(document.storage_key) is None:
                copy["error"] = UNAVAILABLE_COPY
            else:
                link = storage.presign_get(document.storage_key)
                copy.update(url=link.url, expires_at=link.expires_at)
                audit.record(db, "irev.document_viewed", actor_id=user.id, entity_type="irev_document",
                             entity_id=document.id, ip=ip, details={"pu_code": pu.full_code})
        except Exception:  # noqa: BLE001 - storage not reachable or not set up
            log.exception("INEC copy link failed for %s", pu.full_code)
            copy["error"] = UNAVAILABLE_COPY

    ward_diffs = list(db.scalars(
        polling_units_in(election, user, {"ward": pu.ward_id})
        .join(InecComparison, and_(InecComparison.election_id == election.id,
                                   InecComparison.polling_unit_id == PollingUnit.id))
        .where(InecComparison.figures_status == inec.FIGURES_DIFFERS)
        .with_only_columns(PollingUnit.full_code).order_by(PollingUnit.full_code)))
    others = [c for c in ward_diffs if c != pu.full_code]
    before = [c for c in ward_diffs if c < pu.full_code]
    after = [c for c in ward_diffs if c > pu.full_code]
    prev_code = before[-1] if before else (others[-1] if others else None)
    next_code = after[0] if after else (others[0] if others else None)

    area = area_of_pu(db, election, pu)
    sent = _sent(version)
    audit.record(db, "inec.comparison_viewed", actor_id=user.id, entity_type="inec_comparison",
                 entity_id=str(pu.id), ip=ip, details={"election_id": str(election.id), "pu_code": pu.full_code,
                                                      "page": "inec-comparison"})
    db.commit()
    return {
        "election": {"id": election.id, "name": election.name, "type": election.election_type.value,
                     "date": election.election_date},
        # Named directly: not every path has an LGA or state level (Senate, State Assembly).
        "polling_unit": {"code": pu.full_code, "name": place_name(pu.name), "ward": place_name(pu.ward.name),
                         "ward_code": "-".join(pu.full_code.split("-")[:3]),
                         "lga": place_name(pu.ward.lga.name), "state": state_display(pu.ward.lga.state.name),
                         "zone": area.zone},
        "crumbs": area.crumbs,
        "status": status,
        "status_label": STATUS_LABELS[status],
        "message": _message(status, lines, total, document is not None, reading, posting is not None),
        "inec_posted": None if posting is None else {
            "at": posting.inec_uploaded_at or posting.first_seen_at, "image_fetched": document is not None},
        "lines": lines,
        "total": total,
        "agent": None if version is None else {
            "result_id": version.result_id, "version_number": version.version_number,
            "received_at": version.received_at, "status": version.status.value, "photo": photo},
        "inec": None if document is None else {
            "found_at": document.found_at, "inec_uploaded_at": document.inec_uploaded_at,
            "read_at": reading.created_at if reading is not None else None,
            "read_by": None if reading is None else ("typed" if reading.source == IrevReadingSource.TYPED else "ocr"),
            "copy": copy},
        "history": history(db, election, pu),
        "ward_differences": {"count": len(others), "previous": prev_code, "next": next_code},
        "review": {"can_send": status == inec.FIGURES_DIFFERS and sent is None and _may_send(user, pu),
                   "sent": sent},
        "notice": NOTICE,
    }


def _message(status: str, lines, total, has_document: bool, reading, posted: bool = False) -> str:
    if status == inec.FIGURES_MATCH:
        return "Every party figure and the total valid votes are the same on both."
    if status == inec.FIGURES_DIFFERS:
        diff = [ln for ln in lines if ln["difference"]]
        parts = ", ".join(f"{ln['name']} {_signed(ln['difference'])}" for ln in diff)
        text = f"INEC's figures differ: {parts}." if parts else "INEC's figures differ."
        if total["difference"]:
            text += f" Total valid votes differ by {_signed(total['difference'])} at INEC."
        return text + " Neither figure is changed; a reviewer decides."
    if status == inec.FIGURES_WAITING:
        if has_document and reading is None:
            return "The agent has confirmed this result. INEC's copy is stored and is being read."
        if has_document:
            return ("The agent has confirmed this result. INEC's copy is stored, but some of its figures "
                    "could not be read clearly yet.")
        if posted:
            return "The agent has confirmed this result. INEC has posted this unit; its image is being fetched."
        return "The agent has confirmed this result. INEC has not posted this unit yet."
    if has_document:
        return "INEC has posted this unit. No agent has confirmed a result for it yet."
    if posted:
        return ("INEC has posted this unit. Its image was not fetched (images are fetched for watch states and for "
                "units with an agent result), so INEC's figures are not shown. No agent has confirmed a result yet.")
    return "Neither an agent nor INEC has a result for this unit yet."


HISTORY_TEXT = {
    "result.submitted": "Agent confirmed the figures (version {version}).",
    "result.corrected": "Agent sent a correction (version {version}).",
    "result.checked": "A reviewer marked the result Checked.",
    "result.rejected": "A reviewer rejected the result.",
    "result.reopened": "A reviewer reopened the result.",
    "result.finding_fine": "A reviewer looked at a flag: fine.",
    "result.finding_escalate": "A reviewer escalated a flag.",
    "result.new_findings_since_check": "New findings after the check.",
    "inec.sent_to_review": "Sent to the review queue from the INEC comparison. No figure was changed.",
    "irev.document_stored": "INEC copy found on IReV and stored.",
    "irev.reading_added": "INEC copy read.",
    "inec.check_requested": "Checked INEC now.",
}


def _history_text(action: str, details: dict[str, Any]) -> str | None:
    if action == "inec.comparison_changed":
        after = details.get("status_after")
        return {"match": "Comparison: the sheets match.", "differs": "Comparison found a difference. No figure was changed.",
                "leader_changes": "Comparison found a difference. No figure was changed.",
                "not_on_irev": "INEC has not posted this unit yet.", "reading_irev": "INEC's copy is being read.",
                "irev_unclear": "INEC's copy could not be read in full.",
                "no_agent_result": "On IReV; no agent result."}.get(after or "", "Comparison updated.")
    if action == "inec.check_requested":
        return None if details.get("outcome") != "queued" else "Checked INEC now."
    text = HISTORY_TEXT.get(action)
    if text is None:
        return None
    return text.format(version=details.get("version") or details.get("version_number") or "")


def history(db: Session, election: Election, pu: PollingUnit) -> list[dict[str, Any]]:
    """What happened to this unit in this election, oldest first, from the audit log."""
    result_id = db.scalar(select(Result.id).where(Result.election_id == election.id, Result.polling_unit_id == pu.id))
    doc_ids = [str(d) for d in db.scalars(select(IrevDocument.id).where(
        IrevDocument.election_id == election.id, IrevDocument.polling_unit_id == pu.id))]
    where = [and_(AuditLog.entity_type == "inec_comparison", AuditLog.entity_id == str(pu.id),
                  AuditLog.details["election_id"].as_string() == str(election.id))]
    if result_id is not None:
        where.append(and_(AuditLog.entity_type == "result", AuditLog.entity_id == str(result_id)))
    if doc_ids:
        where.append(and_(AuditLog.entity_type == "irev_document", AuditLog.entity_id.in_(doc_ids)))
    rows = db.execute(select(AuditLog.created_at, AuditLog.action, AuditLog.details)
                      .where(or_(*where)).order_by(AuditLog.created_at, AuditLog.id).limit(200)).all()
    out = []
    for at, action, details in rows:
        text = _history_text(action, details or {})
        if text:
            out.append({"at": at, "action": action, "text": text})
    return out[-30:]


# --- Send to the review queue ----------------------------------------------------------------


def _may_send(user: User, pu: PollingUnit) -> bool:
    return user.role in CHECK_ROLES and can_see_polling_unit(user, pu)


def _sent(version: ResultVersion | None) -> dict[str, Any] | None:
    if version is None:
        return None
    for f in version.findings or []:
        if f.get("code") == INEC_DIFFERS:
            d = f.get("details") or {}
            return {"at": d.get("sent_at"), "by": d.get("sent_by_name")}
    return None


def send_to_review(db: Session, user: User, election: Election, pu: PollingUnit, *, ip: str | None) -> dict[str, Any]:
    """Put a differing unit in the review queue: a finding on the agent's
    current version (status Flagged unless a reviewer already acted; then it
    is listed as new since the check). No figure changes, on either side.
    Pressing again returns the first answer."""
    if not _may_send(user, pu):
        raise ComparisonError(403, "Only coordinators in their area, admins and super admins can send to the review queue.")
    row = db.scalar(select(InecComparison).where(InecComparison.election_id == election.id,
                                                 InecComparison.polling_unit_id == pu.id).with_for_update())
    result = db.scalar(select(Result).where(Result.election_id == election.id, Result.polling_unit_id == pu.id))
    version = (db.scalar(select(ResultVersion).where(ResultVersion.id == result.current_version_id).with_for_update())
               if result is not None and result.current_version_id else None)
    if version is not None and (sent := _sent(version)) is not None:
        return {"sent": sent, "already": True, "result_id": result.id}
    if row is None or row.figures_status != inec.FIGURES_DIFFERS or version is None \
            or version.status == ResultStatus.REJECTED or row.result_version_id != version.id:
        raise ComparisonError(409, "Only a unit whose figures differ from INEC's can be sent to the review queue.")
    diff = [ln for ln in row.lines if inec.compared_line(ln) and ln.get("differs")]
    parts = "; ".join(f"{ln['label']} {ln['agent']:,} vs {ln['irev']:,} ({_signed(ln['difference'])} at INEC)"
                      for ln in diff)
    now = _now()
    finding = {
        "code": INEC_DIFFERS, "kind": "check_failed",
        "fields": [("party:" + ln["key"]) if ln["kind"] == "party" else ln["key"] for ln in diff],
        "message": f"Differs from INEC (IReV): {parts}. Check the photo against INEC's copy.",
        "details": {"irev_reading_id": str(row.irev_reading_id), "sent_at": now.isoformat(),
                    "sent_by": str(user.id), "sent_by_name": user.full_name},
        "related_pu_code": None,
    }
    status_before = version.status
    version.findings = [*(version.findings or []), finding]
    if version.reviewed_at is None and version.status in (ResultStatus.AWAITING_CHECK, ResultStatus.FLAGGED):
        version.status = ResultStatus.FLAGGED
    elif INEC_DIFFERS not in (version.new_findings_since_review or []):
        version.new_findings_since_review = [*(version.new_findings_since_review or []), INEC_DIFFERS]
        audit.record(db, "result.new_findings_since_check", actor_id=user.id, entity_type="result",
                     entity_id=result.id, ip=ip,
                     details={"version_id": str(version.id), "version": version.version_number,
                              "status": version.status.value, "added": [INEC_DIFFERS],
                              "reviewed_at": version.reviewed_at.isoformat() if version.reviewed_at else None})
    audit.record(db, "inec.sent_to_review", actor_id=user.id, entity_type="result", entity_id=result.id, ip=ip,
                 details={"election_id": str(election.id), "pu_code": pu.full_code, "version_id": str(version.id),
                          "version": version.version_number, "status_before": status_before.value,
                          "status_after": version.status.value, "differences": parts})
    db.commit()
    return {"sent": {"at": now.isoformat(), "by": user.full_name}, "already": False, "result_id": result.id}


# --- Check INEC now --------------------------------------------------------------------------


def _check_scope(db: Session, user: User, election: Election, level: str, code: str | None):
    """(scope key, label, ward ids or None for "every ward with a result",
    ward filter for the last-checked time). Election: Nigeria and zones;
    state: a state, LGA or ward page; polling unit: one unit."""
    if level in ("nigeria", "zone"):
        scope, key, label = "election", "election", _type_label(election)
        wards_q = None
    elif level in ("state", *CONSTITUENCY, "lga", "ward"):
        # No scope of its own below a state: a district, constituency, LGA or
        # ward page checks its state (each code starts with the state's).
        state = db.scalar(select(State).where(State.code == _part((code or "").split("-")[0]))) if code else None
        if state is None:
            raise ComparisonError(404, "State not found.")
        scope, key, label = "state", f"state:{state.code}", state_display(state.name)
        wards_q = select(Ward.id).join(LGA, LGA.id == Ward.lga_id).where(LGA.state_id == state.id)
    elif level == "polling_unit":
        pu = find_unit(db, user, election, code or "")
        scope, key, label = "polling_unit", f"pu:{pu.full_code}", "this unit"
        wards_q = select(Ward.id).where(Ward.id == pu.ward_id)
    else:
        raise ComparisonError(422, "Unknown scope.")
    if not user.sees_whole_state:
        key += f"|{user.scope_lga_id or ''}:{user.scope_ward_id or ''}"
        base = wards_q if wards_q is not None else select(Ward.id)
        wards_q = base.where(ward_clause(user)) if level != "polling_unit" else base
    return scope, key, label, wards_q


def _type_label(election: Election) -> str:
    return {"presidential": "Presidential", "senatorial": "Senate", "house_of_representatives":
            "House of Representatives", "gubernatorial": "Governorship",
            "state_assembly": "State Assembly"}.get(election.election_type.value.lower(), election.name)


def _lagos(at: datetime | None) -> str:
    from app.services.elections import lagos_text

    return lagos_text(at) if at is not None else ""


def check_state(db: Session, user: User, election: Election, level: str, code: str | None, *,
                now: datetime | None = None) -> dict[str, Any]:
    """What "Check INEC now" shows for this page: its scope, when INEC was last
    checked there, whether it can be pressed now and, if not, why."""
    now = now or _now()
    scope, key, label, wards_q = _check_scope(db, user, election, level, code)
    source = db.get(IrevSource, election.id)
    last_checked = None
    if source is not None:
        q = select(func.max(IrevWard.checked_at)).where(IrevWard.election_id == election.id)
        if wards_q is not None:
            q = q.where(IrevWard.ward_id.in_(wards_q))
        last_checked = db.scalar(q)
    pressed = _pressed_at(source, key)
    next_at = pressed + CHECK_COOLDOWN if pressed is not None else None
    blocked, reason = None, None
    if user.role not in CHECK_ROLES:
        blocked, reason = "role", "Only coordinators in their area, admins and super admins can check INEC."
    elif source is None:
        blocked, reason = "not_linked", "This election is not linked to IReV yet, so INEC cannot be checked."
    elif not source.enabled:
        blocked, reason = "off", "Fetching from IReV is switched off for this election."
    elif source.paused_by_admin:
        blocked, reason = "admin_paused", "An admin has paused fetching from IReV for this election."
    elif source.paused_until is not None and source.paused_until > now:
        blocked, reason = "paused", f"IReV asked us to wait. Checking resumes at {_lagos(source.paused_until)}."
    elif next_at is not None and next_at > now:
        blocked, reason = "cooldown", f"Checked at {_lagos(pressed)}. You can check again at {_lagos(next_at)}."
    elif _running(db, election):
        blocked, reason = "running", "A check of INEC is already running. Its results appear here when it ends."
    code_out = None if scope == "election" else (code if scope == "polling_unit" else key.split("|")[0].split(":")[1])
    return {"scope": scope, "code": code_out, "label": label, "key": key, "can_press": reason is None,
            "blocked": blocked, "reason": reason,
            "last_checked_at": last_checked, "pressed_at": pressed, "next_allowed_at": next_at,
            "cooldown_seconds": int(CHECK_COOLDOWN.total_seconds())}


def _pressed_at(source: IrevSource | None, key: str) -> datetime | None:
    if source is None:
        return None
    raw = (source.manual_checks or {}).get(key)
    try:
        return datetime.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def _running(db: Session, election: Election) -> bool:
    return bool(db.scalar(select(func.count()).select_from(Job).where(
        Job.kind == FETCH, Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
        Job.payload["election_id"].as_string() == str(election.id))))


def press_check(db: Session, user: User, election: Election, level: str, code: str | None, *,
                ip: str | None, now: datetime | None = None) -> dict[str, Any]:
    """A press of "Check INEC now". Queues one fetcher pass (part 1) for the
    scope's wards, unless the scope was checked in the last two minutes, a
    pass is already running, or fetching is paused or switched off: then it
    does nothing. Every press is in the audit log with who pressed it."""
    now = now or _now()
    if user.role not in CHECK_ROLES:
        raise ComparisonError(403, "Only coordinators in their area, admins and super admins can check INEC.")
    scope, key, label, wards_q = _check_scope(db, user, election, level, code)
    # One press at a time per election: the source row is the lock.
    source = db.scalar(select(IrevSource).where(IrevSource.election_id == election.id).with_for_update())
    state = check_state(db, user, election, level, code, now=now)
    outcome = "queued" if state["can_press"] else state["blocked"]
    wards: list[uuid.UUID] | None = None
    if outcome == "queued":
        if wards_q is None and user.sees_whole_state:
            wards = None  # the scheduled cycle, now: watch states, then the slow pass's share
        else:
            # Every ward of the scope the election covers, agent results or not.
            covered = set(election_wards(db, election))
            in_scope = set(db.scalars(wards_q if wards_q is not None else select(Ward.id)))
            wards = sorted(in_scope & covered, key=str)
            if not wards:
                outcome = "nothing"
    details = {"election_id": str(election.id), "scope": scope, "key": key, "label": label, "outcome": outcome,
               "wards": None if wards is None else len(wards)}
    if outcome == "queued":
        checks = dict(source.manual_checks or {})
        checks[key] = now.isoformat()
        source.manual_checks = checks
        jobs.enqueue(db, FETCH, {"election_id": str(election.id),
                                 "wards": None if wards is None else [str(w) for w in wards],
                                 "requested_by": str(user.id), "scope": key},
                     dedupe_key=f"irev.check:{election.id}:{key}:{now.isoformat()}", max_attempts=1)
    if scope == "polling_unit":
        pu = find_pu(db, code or "")
        audit.record(db, "inec.check_requested", actor_id=user.id, entity_type="inec_comparison",
                     entity_id=str(pu.id), ip=ip, details=details)
    else:
        audit.record(db, "inec.check_requested", actor_id=user.id, entity_type="election",
                     entity_id=election.id, ip=ip, details=details)
    db.commit()
    message = {
        "queued": f"Checking INEC for {label} now.",
        "nothing": "Nothing in this area votes in this election, so there is nothing to look up on IReV.",
    }.get(outcome, state["reason"])
    return {"outcome": outcome, "message": message,
            "check": check_state(db, user, election, level, code, now=now)}
