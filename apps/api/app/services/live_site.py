"""The public live results site (spec 8.20): live.voteneering.ng.

For each election a super admin has published, party agents' figures beside
INEC's (as read from its IReV images), from Nigeria down to one polling unit.
Visitors never reach a live query: the ``live.build`` job rebuilds each
published election's pages about every minute into ``live_pages`` (only the
pages whose content changed are written), and the public endpoints read only
those rows, through a few seconds' cache in this process.

What is shown:

- Party agents: the polling unit's current result version, only when a
  reviewer has marked it Checked. Awaiting check, flagged, rejected or
  reopened (a reopened result is awaiting check or flagged again) are not
  shown; there is no fallback to an earlier version. Each unit once.
- INEC: the latest reading of INEC's latest image for the unit, only when it
  is read in full (every tracked party, "All other parties" and the total
  valid votes present, and none of them unsure unless a person typed it).
  A partly read image counts as not in yet. Readings loaded from a test file
  are never shown.
- Each unit is in exactly one status: Match and Differs (both sides; the
  party figures and the total valid votes compared), Waiting for INEC (party
  agents only), INEC only, Not in yet. The five add up to the area's units.
- Totals "INEC beside party agents" add up only the units where both sides
  have a figure, and say how many.
- Never a photo, an agent's or reviewer's name, a phone number or any id.

Publishing: super admins only, audited, off by default, switched off at once
(the pages are deleted in the same transaction). A TEST election is refused
here and by the database (``ck_elections_live_not_test``).
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import logging
import re
import threading
import time as _time
import uuid
from collections import OrderedDict, defaultdict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import BigInteger, Text, and_, case, delete, func, not_, or_, select, text
from sqlalchemy.dialects.postgresql import array as pg_array
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.auth import User, UserRole
from app.models.election import Election, ElectionDay, ElectionType
from app.models.geography import (
    LGA, FederalConstituency, GeopoliticalZone, PollingUnit, SenatorialDistrict, State, StateConstituency, Ward,
)
from app.models.inec import InecComparison, IrevDocument, IrevPosting, IrevReading, IrevReadingSource
from app.models.live import LivePage, LiveSnapshot
from app.models.results import Result, ResultStatus, ResultVersion
from app.services import audit, jobs
from app.services.checks import party_key
from app.services.ec8a import EC8A_FIELDS, OTHERS_CODE
from app.services.election_areas import path_of
from app.services.election_days import TYPE_LABEL as LONG_LABEL
from app.services.election_days import day_label, ordered
from app.services.inec_comparison import area_name, constituency_code, state_display
from app.services.results_national import polling_units_in, tracked_parties
from app.services.situation import place_name

log = logging.getLogger(__name__)

BUILD = "live.build"
BUILD_EVERY_SECONDS = 60
INDEX_KEY = "index"
ROUTES_KEY = "routes"  # never served: which election a link names, and when it was built

TYPE_SLUG = {
    ElectionType.PRESIDENTIAL: "presidential",
    ElectionType.SENATORIAL: "senate",
    ElectionType.HOUSE_OF_REPRESENTATIVES: "house-of-reps",
    ElectionType.GUBERNATORIAL: "governorship",
    ElectionType.STATE_ASSEMBLY: "state-assembly",
}
TAB_LABEL = {
    ElectionType.PRESIDENTIAL: "Presidential",
    ElectionType.SENATORIAL: "Senate",
    ElectionType.HOUSE_OF_REPRESENTATIVES: "House of Reps",
    ElectionType.GUBERNATORIAL: "Governorship",
    ElectionType.STATE_ASSEMBLY: "State Assembly",
}
LEVEL_SLUG = {
    "zone": "zone", "state": "state", "senatorial_district": "senatorial-district",
    "federal_constituency": "federal-constituency", "state_constituency": "state-constituency",
    "lga": "lga", "ward": "ward",
}
LEVEL_NAME = {
    "nigeria": "Country", "zone": "Geopolitical zone", "state": "State",
    "senatorial_district": "Senatorial district", "federal_constituency": "Federal constituency",
    "state_constituency": "State constituency", "lga": "Local government", "ward": "Ward",
}
CHILD_TITLE = {
    "zone": "Geopolitical zones", "state": "States", "senatorial_district": "Senatorial districts",
    "federal_constituency": "Federal constituencies", "state_constituency": "State constituencies",
    "lga": "Local governments", "ward": "Wards", "polling_unit": "Polling units",
}
CHILD_NOUN = {
    "zone": ("geopolitical zone", "geopolitical zones"), "state": ("state", "states"),
    "senatorial_district": ("senatorial district", "senatorial districts"),
    "federal_constituency": ("federal constituency", "federal constituencies"),
    "state_constituency": ("state constituency", "state constituencies"),
    "lga": ("local government", "local governments"), "ward": ("ward", "wards"),
}

MATCH, DIFFERS, WAITING, INEC_ONLY, NOT_IN = "match", "differs", "waiting", "inec_only", "not_in"
STATUSES = (MATCH, DIFFERS, WAITING, INEC_ONLY, NOT_IN)
OTHERS_SHORT = "All others"
TOTAL_LABEL = "Total valid votes"

# A link's path below the election: "state/31", "federal-constituency/31-jos-north-bassa/lga/31-12", "pu/31-12-02-006".
REST_RE = re.compile(r"^(?:nigeria|[a-z-]{2,24}/[A-Za-z0-9-]{1,80}(?:/[a-z-]{2,24}/[A-Za-z0-9-]{1,80})?)$")


class LiveError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dumps(doc: Any) -> bytes:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"), default=_json_default).encode("utf-8")


def _json_default(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError(f"not JSON: {type(value).__name__}")


def _etag(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()[:32]


def election_slug(election: Election) -> str:
    """The election's link below the site: "2027-01-16/presidential"."""
    return f"{election.election_date.isoformat()}/{TYPE_SLUG[election.election_type]}"


def page_key(election_id: uuid.UUID, rest: str) -> str:
    return f"e/{election_id}/{rest}"


# --- Publishing ---------------------------------------------------------------------------------


def live_status(election: Election, prepared: bool = True) -> str:
    """The election's live status in words, for the room (``prepared``: its
    pages have been built since it was published)."""
    if election.is_test:
        return "TEST election: never shown on the live site."
    if election.live_published_at is not None:
        from app.services.elections import lagos_text

        since = lagos_text(election.live_published_at, with_date=True)
        if not prepared:
            return f"Published on the live site since {since}. Preparing its pages: visitors see them within a minute or two."
        return f"Published on the live site since {since}."
    if election.archived_at is not None:
        return "Archived: not on the live site."
    return "Not published on the live site."


def set_published(db: Session, user: User, election: Election, publish: bool, *, ip: str | None = None) -> bool:
    """Publish the election on the live site, or take it off. Super admins
    only; audited. Publishing saves the flag and queues a build (never builds
    inside the request): the site says "Preparing" until the pages are
    written, usually within a minute. Taking it off hides it the moment this
    commits (the index and routes no longer name it) and deletes its pages.
    Returns False when nothing changed. The caller commits."""
    if user.role != UserRole.SUPER_ADMIN:
        raise LiveError(403, "Only super admins can publish an election on the live site.")
    db.refresh(election, with_for_update=True)
    if publish:
        if election.is_test or (election.election_day is not None and election.election_day.is_test):
            raise LiveError(409, "A TEST election can never be published on the live site.")
        if election.archived_at is not None:
            raise LiveError(409, "An archived election can't be published. Put it back first.")
        if election.election_day_id is None:
            raise LiveError(409, "Only an election on an election day can be published on the live site.")
        if election.live_published_at is not None:
            return False
        clash = db.scalar(select(Election.name).where(
            Election.id != election.id, Election.live_published_at.is_not(None),
            Election.election_date == election.election_date, Election.election_type == election.election_type))
        if clash:
            raise LiveError(409, f"{clash} is already published for this date. Take it off the live site first.")
        election.live_published_at = _now()
        election.live_published_by_id = user.id
        db.flush()
        audit.record(db, "live.published", actor_id=user.id, entity_type="election", entity_id=election.id, ip=ip,
                     details={"election": election.name, "date": election.election_date.isoformat(),
                              "link": election_slug(election)})
        queue_build(db)
    else:
        if election.live_published_at is None:
            return False
        _take_down(db, election, actor_id=user.id, ip=ip, because="switched off")
    write_index(db)
    clear_cache()
    return True


def _take_down(db: Session, election: Election, *, actor_id, ip: str | None, because: str) -> None:
    was = election.live_published_at
    election.live_published_at = None
    election.live_published_by_id = None
    # Pages a build is writing right now are skipped, never waited for (the
    # election is already hidden: the index and routes stop naming it); the
    # build deletes them when it finishes (build_all).
    locked_free = select(LivePage.key).where(LivePage.election_id == election.id).with_for_update(skip_locked=True)
    db.execute(delete(LivePage).where(LivePage.key.in_(locked_free.scalar_subquery())))
    db.execute(delete(LiveSnapshot).where(LiveSnapshot.election_id == election.id))
    db.flush()
    audit.record(db, "live.unpublished", actor_id=actor_id, entity_type="election", entity_id=election.id, ip=ip,
                 details={"election": election.name, "because": because,
                          "published_at": was.isoformat() if was else None})


def take_down_archived(db: Session, election: Election, *, actor_id, ip: str | None = None) -> None:
    """Archiving an election takes it off the live site (the caller commits)."""
    if election.live_published_at is None:
        return
    _take_down(db, election, actor_id=actor_id, ip=ip, because="archived")
    write_index(db)
    clear_cache()


# --- Building the snapshot ----------------------------------------------------------------------


@dataclass
class _Agg:
    """One area's figures while building."""
    name: str
    rest: str
    level: str
    units: int = 0
    counts: list[int] = field(default_factory=lambda: [0, 0, 0, 0, 0])
    both: int = 0
    inec: list[int] = field(default_factory=list)  # per party (tracked + others), then the total
    agent: list[int] = field(default_factory=list)
    partial: bool = False

    def add(self, other: _Agg) -> None:
        self.units += other.units
        self.both += other.both
        for k in range(5):
            self.counts[k] += other.counts[k]
        for k in range(len(self.inec)):
            self.inec[k] += other.inec[k]
            self.agent[k] += other.agent[k]


# Every figure a unit's page shows, in this order: the form's numbered
# fields, then the parties. The compared values are the parties and the
# total valid votes.
FIELD_KEYS = [f.key for f in EC8A_FIELDS]
VALID_AT = FIELD_KEYS.index("valid")


def _status(agent: list[int] | None, inec: list[int] | None) -> str:
    """The unit's status from the compared values (each party, then the
    total valid votes) of the two sides."""
    if agent is not None and inec is not None:
        return MATCH if agent == inec else DIFFERS
    if agent is not None:
        return WAITING
    if inec is not None:
        return INEC_ONLY
    return NOT_IN


def _area_names(db: Session) -> dict[str, dict[uuid.UUID, tuple[str, str]]]:
    """(link code, display name) of every zone and constituency."""
    out: dict[str, dict[uuid.UUID, tuple[str, str]]] = {}
    out["zone"] = {i: (c, area_name(n)) for i, c, n in db.execute(
        select(GeopoliticalZone.id, GeopoliticalZone.code, GeopoliticalZone.name))}
    for level, table in (("senatorial_district", SenatorialDistrict), ("federal_constituency", FederalConstituency),
                         ("state_constituency", StateConstituency)):
        out[level] = {i: (constituency_code(sc, n), area_name(n)) for i, n, sc in db.execute(
            select(table.id, table.name, State.code).join(State, State.id == table.state_id))}
    return out


def _values(figures, codes: list[str]):
    """Every shown figure as one integer array in SQL (null where missing):
    the form's fields, then the parties. Reading them in the database keeps
    the build from parsing 176,844 JSON documents in Python."""
    fields = [figures["fields"][k].astext.cast(BigInteger) for k in FIELD_KEYS]
    parties = [figures["parties"][c].astext.cast(BigInteger) for c in codes]
    return pg_array(fields + parties, type_=BigInteger)


def _unit_statement(election: Election, codes: list[str]):
    # A reading counts only if read in full: checked below for missing
    # values, and here for values the reader was unsure of (unless typed).
    doubtful = [party_key(c) for c in codes] + ["valid"]
    sure = or_(IrevReading.source == IrevReadingSource.TYPED,
               not_(IrevReading.unsure.has_any(pg_array(doubtful, type_=Text))))
    statement = (
        polling_units_in(election, None, {})
        .outerjoin(Result, and_(Result.polling_unit_id == PollingUnit.id, Result.election_id == election.id))
        # Party agents' side: only an approved (Checked) current version the
        # room has published (spec 8.21); anything else is "Not in yet".
        .outerjoin(ResultVersion, and_(ResultVersion.id == Result.current_version_id,
                                       ResultVersion.id == Result.published_version_id,
                                       ResultVersion.status == ResultStatus.CHECKED))
        .outerjoin(InecComparison, and_(InecComparison.election_id == election.id,
                                        InecComparison.polling_unit_id == PollingUnit.id,
                                        InecComparison.is_test_data.is_(False)))
        .outerjoin(IrevReading, and_(IrevReading.id == InecComparison.irev_reading_id, sure))
        .outerjoin(IrevDocument, IrevDocument.id == InecComparison.irev_document_id)
        .outerjoin(IrevPosting, and_(IrevPosting.election_id == election.id,
                                     IrevPosting.polling_unit_id == PollingUnit.id))
        .with_only_columns(
            PollingUnit.full_code, PollingUnit.name, PollingUnit.ward_id, Ward.code, Ward.name,
            Ward.lga_id, LGA.code, LGA.name, LGA.state_id, State.code, State.name, State.zone_id,
            LGA.senatorial_district_id, Ward.federal_constituency_id, Ward.state_constituency_id,
            case((ResultVersion.id.is_not(None), _values(ResultVersion.figures, codes))), ResultVersion.reviewed_at,
            case((IrevReading.id.is_not(None), _values(IrevReading.figures, codes))), IrevReading.created_at,
            # INEC's address for the unit's form: the latest posting, else the image we hold.
            func.coalesce(IrevPosting.source_url, IrevDocument.source_url),
        )
        .order_by(PollingUnit.full_code)  # a ward's units come together
    )
    return statement


def _versus(agg: _Agg, parties: list[tuple[str, str]]) -> dict[str, Any]:
    rows = []
    for i, (code, _name) in enumerate(parties):
        a, b = agg.agent[i], agg.inec[i]
        rows.append({"code": code, "label": OTHERS_SHORT if code == OTHERS_CODE else code,
                     "inec": b, "agent": a, "difference": a - b})
    a, b = agg.agent[-1], agg.inec[-1]
    return {"units": agg.both, "parties": rows, "total": {"inec": b, "agent": a, "difference": a - b}}


def _counts(agg: _Agg) -> dict[str, int]:
    return dict(zip(STATUSES, agg.counts))


def units_key(election_id: uuid.UUID | str, ward_rest: str) -> str:
    """The key of a ward's units' full figures (never served as it is: a
    unit's page is made from it)."""
    return f"u/{election_id}/{ward_rest}"


STREAM_ROWS = 2_000  # units read at a time
WRITE_BATCH = 500  # pages written at a time


class _PageWriter:
    """Writes an election's pages as they are made, a batch at a time, and
    only those that changed; at the end deletes the ones that went. Holds
    the existing pages' ETags (a short string each), never their bodies."""

    def __init__(self, db: Session, election_id: uuid.UUID):
        self.db = db
        self.election_id = election_id
        self.existing = dict(db.execute(select(LivePage.key, LivePage.etag)
                                        .where(LivePage.election_id == election_id)).all())
        self.seen: set[str] = set()
        self.batch: list[dict[str, Any]] = []
        self.pages = 0
        self.written = 0
        self.now = _now()

    def add(self, key: str, body: bytes) -> None:
        self.pages += 1
        self.seen.add(key)
        tag = _etag(body)
        if self.existing.get(key) != tag:
            self.batch.append({"key": key, "election_id": self.election_id, "body": body, "etag": tag,
                               "updated_at": self.now})
            if len(self.batch) >= WRITE_BATCH:
                self.flush()

    def flush(self) -> None:
        if not self.batch:
            return
        self.batch.sort(key=lambda r: r["key"])
        stmt = pg_insert(LivePage).values(self.batch)
        self.db.execute(stmt.on_conflict_do_update(index_elements=[LivePage.key], set_={
            "body": stmt.excluded.body, "etag": stmt.excluded.etag, "updated_at": stmt.excluded.updated_at,
            "election_id": stmt.excluded.election_id}))
        self.written += len(self.batch)
        self.batch = []

    def finish(self) -> None:
        self.flush()
        gone = sorted(set(self.existing) - self.seen)
        for start in range(0, len(gone), 1000):
            self.db.execute(delete(LivePage).where(LivePage.key.in_(gone[start:start + 1000])))


def build_election(db: Session, election: Election, now: datetime | None = None) -> dict[str, Any]:
    """Rebuild one published election's pages; write only those that changed.
    One page per area and ward, plus each ward's units' full figures (a
    unit's page is made from those when asked for). Returns timing and
    counts. The caller commits.

    Memory stays small whatever the size of the map: the units are read a
    few thousand at a time in code order (a ward's units together), each
    ward's pages are written as soon as the ward is done, and only the
    areas' totals are kept for the pages above the wards."""
    started = _time.perf_counter()
    path = path_of(election)
    levels = [lv for lv in path if lv not in ("nigeria", "polling_unit")]
    parties = tracked_parties(db, election)
    codes = [c for c, _ in parties]
    n_values = len(codes) + 1
    names = _area_names(db)
    writer = _PageWriter(db, election.id)

    def blank(name: str, rest: str, level: str) -> _Agg:
        return _Agg(name, rest, level, inec=[0] * n_values, agent=[0] * n_values)

    nigeria = blank("Nigeria", "nigeria", "nigeria")
    areas: dict[str, dict[tuple, _Agg]] = {lv: {} for lv in levels}
    lga_has_fc = "federal_constituency" in path
    compared = slice(len(FIELD_KEYS), None)
    unit_name = functools.lru_cache(maxsize=4096)(place_name)  # names repeat within a ward or LGA

    def crumbs_for(key: tuple) -> list[dict[str, str]]:
        return [{"name": areas[levels[d - 1]][key[:d]].name, "rest": areas[levels[d - 1]][key[:d]].rest}
                for d in range(1, len(key) + 1)]

    # One area at the top (a one-state election): the breadcrumbs start
    # there, not at "Nigeria". Counted first, so each ward's page can be
    # written as soon as its units are read.
    single_top = _top_areas(db, election, levels[0]) == 1 if levels else False

    # The ward being read: its key, units and full figures (let go once written).
    current: dict[str, Any] = {"key": None, "units": [], "detail": {}}

    def ward_done() -> None:
        key = current["key"]
        if key is None:
            return
        agg = areas[levels[-1]][key]
        doc = _area_doc(agg, "ward", crumbs_for(key), parties, single_top)
        doc["polling_units"] = current["units"]
        writer.add(units_key(election.id, agg.rest), _dumps({"parties": codes, "units": current["detail"]}))
        writer.add(page_key(election.id, agg.rest), _dumps(doc))
        current["key"], current["units"], current["detail"] = None, [], {}

    # Never in parallel: many units share one empty INEC link, and Postgres's
    # parallel hash join then keeps splitting batches until it runs out of
    # memory (over 3 GB for the State House of Assembly, 176,844 units),
    # which would take the database down with the room on it. Serial: ~10 s,
    # bounded by work_mem. Only for this transaction.
    db.execute(text("SET LOCAL max_parallel_workers_per_gather = 0"))
    result = db.execute(_unit_statement(election, codes).execution_options(yield_per=STREAM_ROWS))
    query_ms = None
    for row in result:
        if query_ms is None:
            query_ms = round((_time.perf_counter() - started) * 1000)
        (pu_code, pu_name, ward_id, ward_code, ward_name, lga_id, lga_code, lga_name, state_id, state_code,
         state_name, zone_id, sd_id, fc_id, sc_id, a_all, checked_at, i_all, read_at, irev_url) = row
        ids = {"zone": zone_id, "state": state_id, "senatorial_district": sd_id, "federal_constituency": fc_id,
               "state_constituency": sc_id, "lga": lga_id, "ward": ward_id}
        key = tuple(ids[lv] for lv in levels)
        if key != current["key"]:
            ward_done()
            if key not in areas[levels[-1]]:
                for depth in range(1, len(levels) + 1):
                    lv = levels[depth - 1]
                    if key[:depth] not in areas[lv]:
                        areas[lv][key[:depth]] = blank(*_area_label(
                            lv, ids[lv], names, state_code, state_name, lga_code, lga_name, ward_code, ward_name,
                            ids, lga_has_fc), lv)
            current["key"] = key
        ward = areas[levels[-1]][key]

        av = iv = None
        if a_all is not None:
            av = a_all[compared] + [a_all[VALID_AT]]
            if any(v is None for v in av):
                av = a_all = None
        if i_all is not None:
            iv = i_all[compared] + [i_all[VALID_AT]]
            if any(v is None for v in iv):
                iv = i_all = None  # not read in full: counts as not in yet
        status = _status(av, iv)
        si = STATUSES.index(status)
        ward.units += 1
        ward.counts[si] += 1
        if si < 2:
            ward.both += 1
            for k in range(n_values):
                ward.inec[k] += iv[k]
                ward.agent[k] += av[k]

        current["units"].append({"code": pu_code, "name": unit_name(pu_name), "status": status,
                                 "inec_valid": iv[-1] if iv is not None else None,
                                 "agent_valid": av[-1] if av is not None else None})
        url = irev_url if isinstance(irev_url, str) and irev_url.startswith("https://") else None
        if a_all is not None or i_all is not None or url:
            current["detail"][pu_code] = [a_all, i_all, checked_at if a_all is not None else None,
                                          read_at if i_all is not None else None, url]
    ward_done()
    db.execute(text("SET LOCAL max_parallel_workers_per_gather TO DEFAULT"))
    if query_ms is None:
        query_ms = round((_time.perf_counter() - started) * 1000)

    # Add the wards up into every area above them.
    for key, ward in areas[levels[-1]].items():
        nigeria.add(ward)
        for depth in range(1, len(levels)):
            areas[levels[depth - 1]][key[:depth]].add(ward)

    if lga_has_fc:
        # An LGA split between federal constituencies is only partly in each.
        seen: dict[uuid.UUID, int] = defaultdict(int)
        for k in areas["lga"]:
            seen[k[-1]] += 1
        for k, a in areas["lga"].items():
            a.partial = seen[k[-1]] > 1

    children: dict[tuple, list[_Agg]] = defaultdict(list)
    for lv in levels:
        for k, a in areas[lv].items():
            children[k[:-1]].append(a)
    # An election in one state only (governorship, ...) opens on the state;
    # its breadcrumbs start there.
    only_child = children[()][0].rest if len(children.get((), [])) == 1 else None
    above_wards = [((), nigeria, "nigeria")] + [(k, a, lv) for lv in levels[:-1] for k, a in areas[lv].items()]
    for key, agg, lv in above_wards:
        doc = _area_doc(agg, "area", crumbs_for(key), parties, single_top)
        child_level = path[path.index(lv) + 1]
        kids = [{"name": ca.name, "rest": ca.rest, "units": ca.units, "counts": _counts(ca),
                 "inec_in": ca.counts[0] + ca.counts[1] + ca.counts[3],
                 "agents_in": ca.counts[0] + ca.counts[1] + ca.counts[2], "partial": ca.partial}
                for ca in children.get(key, [])]
        kids.sort(key=lambda c: c["name"])
        doc["child_level"] = child_level
        doc["child_title"] = CHILD_TITLE[child_level]
        doc["child_noun"] = CHILD_NOUN[child_level]
        doc["children"] = kids
        if lv == "nigeria" and only_child:
            doc["skip_to"] = only_child
        writer.add(page_key(election.id, agg.rest), _dumps(doc))
    writer.finish()

    build_ms = round((_time.perf_counter() - started) * 1000)
    now = now or _now()
    stmt = pg_insert(LiveSnapshot).values(election_id=election.id, built_at=now, build_ms=build_ms,
                                          units=nigeria.units, pages=writer.pages, pages_written=writer.written)
    db.execute(stmt.on_conflict_do_update(index_elements=[LiveSnapshot.election_id], set_={
        "built_at": now, "build_ms": build_ms, "units": nigeria.units, "pages": writer.pages,
        "pages_written": writer.written}))
    db.flush()
    return {"election_id": str(election.id), "units": nigeria.units, "pages": writer.pages,
            "written": writer.written, "query_ms": query_ms, "build_ms": build_ms}


def _top_areas(db: Session, election: Election, level: str) -> int:
    """How many areas the election has at its top level (zones or states)."""
    column = {"zone": State.zone_id, "state": LGA.state_id}.get(level)
    if column is None:
        return 0
    return db.scalar(polling_units_in(election, None, {}).with_only_columns(func.count(func.distinct(column)))) or 0


def _area_doc(agg: _Agg, kind: str, crumbs: list[dict[str, str]], parties, single_top: bool) -> dict[str, Any]:
    """The part of an area's or ward's page every level has. With one area
    at the top, the breadcrumb starts there (no "Nigeria")."""
    return {
        "kind": kind, "level": agg.level, "level_name": LEVEL_NAME[agg.level], "name": agg.name,
        "rest": agg.rest, "partial": agg.partial,
        "crumbs": ([] if single_top else [{"name": "Nigeria", "rest": "nigeria"}]) + crumbs,
        "units": agg.units, "counts": _counts(agg),
        "inec_in": agg.counts[0] + agg.counts[1] + agg.counts[3],
        "agents_in": agg.counts[0] + agg.counts[1] + agg.counts[2],
        "versus": _versus(agg, parties),
    }


def _area_label(level, area_id, names, state_code, state_name, lga_code, lga_name, ward_code, ward_name, ids,
                lga_has_fc) -> tuple[str, str]:
    """(display name, link path) of a polling unit's area at a level."""
    if area_id is None:
        return "Not set", f"{LEVEL_SLUG[level]}/none"
    if level == "state":
        return state_display(state_name), f"state/{state_code}"
    if level == "lga":
        rest = f"lga/{state_code}-{lga_code}"
        if lga_has_fc and ids.get("federal_constituency") is not None:
            fc_code = names["federal_constituency"][ids["federal_constituency"]][0]
            rest = f"federal-constituency/{fc_code}/{rest}"
        return area_name(lga_name), rest
    if level == "ward":
        return area_name(ward_name), f"ward/{state_code}-{lga_code}-{ward_code}"
    code, name = names[level][area_id]
    return (place_name(name) if level == "zone" else name), f"{LEVEL_SLUG[level]}/{code}"


def _unit_doc(unit: dict[str, Any], codes: list[str], detail: list | None, crumbs) -> dict[str, Any]:
    """A polling unit's page, from its line on the ward's page and its full
    figures (None: nothing in yet)."""
    a_all, i_all, checked_at, read_at, url = detail if detail is not None else (None, None, None, None, None)
    lines = []
    for n, f in enumerate(EC8A_FIELDS):
        if f.key == "valid":
            continue
        lines.append(_line("field", f.key, f.label, a_all[n] if a_all else None, i_all[n] if i_all else None))
    base = len(FIELD_KEYS)
    for n, code in enumerate(codes):
        lines.append(_line("party", code, OTHERS_SHORT if code == OTHERS_CODE else code,
                           a_all[base + n] if a_all else None, i_all[base + n] if i_all else None))
    lines.append(_line("total", "valid", TOTAL_LABEL, a_all[VALID_AT] if a_all else None,
                       i_all[VALID_AT] if i_all else None))
    return {
        "kind": "unit", **unit, "lines": lines,
        "differs_on": [ln["label"] for ln in lines if ln["differs"]],
        "agent_checked_at": checked_at, "inec_read_at": read_at, "irev_url": url, "crumbs": crumbs,
    }


def _line(kind: str, key: str, label: str, agent: int | None, inec: int | None) -> dict[str, Any]:
    both = agent is not None and inec is not None
    return {"kind": kind, "key": key, "label": label, "inec": inec, "agent": agent,
            "difference": agent - inec if both else None, "differs": both and agent != inec}


def _write_pages(db: Session, election_id: uuid.UUID | None, pages: dict[str, bytes]) -> int:
    """Write the pages that changed, delete the ones that went; returns how
    many were written. Keys are written in order, so two builds at once never
    deadlock."""
    where = LivePage.election_id == election_id if election_id is not None else LivePage.key.in_(list(pages))
    existing = dict(db.execute(select(LivePage.key, LivePage.etag).where(where)).all())
    now = _now()
    changed = []
    for key in sorted(pages):
        tag = _etag(pages[key])
        if existing.get(key) != tag:
            changed.append({"key": key, "election_id": election_id, "body": pages[key], "etag": tag,
                            "updated_at": now})
    for start in range(0, len(changed), 500):
        stmt = pg_insert(LivePage).values(changed[start:start + 500])
        db.execute(stmt.on_conflict_do_update(index_elements=[LivePage.key], set_={
            "body": stmt.excluded.body, "etag": stmt.excluded.etag, "updated_at": stmt.excluded.updated_at,
            "election_id": stmt.excluded.election_id}))
    if election_id is not None:
        gone = sorted(set(existing) - set(pages))
        for start in range(0, len(gone), 1000):
            db.execute(delete(LivePage).where(LivePage.key.in_(gone[start:start + 1000])))
    return len(changed)


def _published(db: Session) -> list[Election]:
    return list(db.scalars(select(Election).where(
        Election.live_published_at.is_not(None), Election.archived_at.is_(None), Election.is_test.is_(False))))


def write_index(db: Session) -> None:
    """The site's index (public: days and their elections, published or not,
    and where the site opens) and its routes (never served: which election
    each link names). Every real day that has a published election, and the
    current real day."""
    days = list(db.scalars(select(ElectionDay).where(ElectionDay.is_test.is_(False))))
    published_days = {e.election_day_id for e in _published(db)}
    shown = [d for d in days if d.is_current or d.id in published_days]
    if not shown and days:
        # Nothing current or published: the next real day, else the latest,
        # so "Not published yet" can say which elections are coming.
        from app.services.elections import lagos_today

        today = lagos_today()
        coming = [d for d in days if d.day_date >= today]
        shown = [min(coming, key=lambda d: d.day_date) if coming else max(days, key=lambda d: d.day_date)]
    shown.sort(key=lambda d: (not d.is_current, -d.day_date.toordinal()))
    built = dict(db.execute(select(LiveSnapshot.election_id, LiveSnapshot.built_at)).all())
    index_days, routes, default = [], {}, None
    for day in shown:
        tabs = []
        for e in ordered([e for e in day.elections if e.archived_at is None and not e.is_test]):
            slug = election_slug(e)
            published = e.live_published_at is not None
            tabs.append({"link": slug, "type": TYPE_SLUG[e.election_type], "label": TAB_LABEL[e.election_type],
                         "long_label": LONG_LABEL[e.election_type], "name": e.name, "published": published})
            if published:
                routes[slug] = {"election_id": str(e.id), "built_at": built.get(e.id)}
                default = default or slug
        index_days.append({"name": day.name, "label": day_label(day), "date": day.day_date,
                           "is_current": day.is_current, "elections": tabs})
    _write_pages(db, None, {INDEX_KEY: _dumps({"days": index_days, "default": default}),
                            ROUTES_KEY: _dumps(routes)})


OTHER_DAYS_EVERY_SECONDS = 600


def day_in_progress(day: ElectionDay | None, now: datetime) -> bool:
    """The day whose figures are still coming in fast: the current day, a day
    whose date is today in Lagos, or one whose agents' window is open now."""
    if day is None:
        return False
    from app.services.elections import lagos_today

    return day.is_current or day.day_date == lagos_today(now) or day.starts_at <= now <= day.ends_at


BUILD_LOCK = 820_2027  # pg advisory lock: one live build at a time, across workers


def build_all(db: Session, now: datetime | None = None, *, commit_each: bool = False) -> list[dict[str, Any]]:
    """Every published election of the day in progress (each run, every
    minute), and other days' published elections when their pages are
    OTHER_DAYS_EVERY_SECONDS old; then the index. Publishing builds an
    election at once and switching off removes it at once (set_published),
    whatever this schedule. With ``commit_each`` (the job) each election is
    committed as soon as it is built, so its page rows are locked only
    briefly and a switch-off never waits for the whole run; otherwise the
    caller commits."""
    now = now or _now()
    built = dict(db.execute(select(LiveSnapshot.election_id, LiveSnapshot.built_at)).all())
    due = []
    for election in _published(db):
        last = built.get(election.id)
        if (not day_in_progress(election.election_day, now) and last is not None
                and (now - last).total_seconds() < OTHER_DAYS_EVERY_SECONDS):
            continue
        due.append(election.id)
    out = []
    for election_id in due:
        # Still published? (It may have been switched off while another was being built.)
        election = db.scalar(select(Election).where(
            Election.id == election_id, Election.live_published_at.is_not(None), Election.archived_at.is_(None),
            Election.is_test.is_(False)))
        if election is None:
            continue
        out.append(build_election(db, election, now=now))
        if commit_each:
            db.commit()
            if not jobs.renew_lease():
                return out
    # Pages left by an election that is no longer published (switched off
    # while it was being built, or archived by hand).
    still = select(Election.id).where(Election.live_published_at.is_not(None), Election.archived_at.is_(None))
    db.execute(delete(LivePage).where(LivePage.election_id.is_not(None), LivePage.election_id.not_in(still)))
    db.execute(delete(LiveSnapshot).where(LiveSnapshot.election_id.not_in(still)))
    write_index(db)
    return out


def build_job(db: Session, payload: dict[str, Any], ctx: Any) -> None:
    """Job live.build: rebuild the published elections that are due
    (build_all), one build at a time: if another worker is still building
    (a run with every election due takes over a minute), this one stops at
    once and the next minute's job carries on. The lock is held on its own
    connection, so it is released however this ends."""
    with db.get_bind().connect() as lock:
        if not lock.execute(select(func.pg_try_advisory_lock(BUILD_LOCK))).scalar():
            log.info("live site build skipped: another build is running")
            return
        try:
            reports = build_all(db, commit_each=True)
        finally:
            lock.execute(select(func.pg_advisory_unlock(BUILD_LOCK)))
    for report in reports:
        log.info("live site built %s: %d units, %d pages (%d written) in %d ms", report["election_id"],
                 report["units"], report["pages"], report["written"], report["build_ms"])


def queue_build(db: Session) -> None:
    """Queue a build now (after publishing). If a build is already running,
    this one stops at once and the next minute's carries on. The caller commits."""
    now = _now()
    jobs.enqueue(db, BUILD, {}, dedupe_key=f"{BUILD}:now:{now.timestamp():.3f}", max_attempts=1)


def is_prepared(db: Session, election_ids) -> set[uuid.UUID]:
    """Which of these elections have their pages built (a snapshot)."""
    ids = list(election_ids)
    if not ids:
        return set()
    return set(db.scalars(select(LiveSnapshot.election_id).where(LiveSnapshot.election_id.in_(ids))))


def schedule_build(db: Session, now: datetime | None = None) -> None:
    """Queue this minute's build (once, however many workers ask), only while
    something is published. The caller commits."""
    if not db.scalar(select(Election.id).where(Election.live_published_at.is_not(None)).limit(1)):
        return
    now = now or _now()
    jobs.enqueue(db, BUILD, {}, dedupe_key=f"{BUILD}:{int(now.timestamp()) // BUILD_EVERY_SECONDS}",
                 max_attempts=1)


HANDLERS = {BUILD: build_job}


# --- Reading the snapshot (the public endpoints) ---------------------------------------------------
#
# A crowd of visitors must never slow the room. The public endpoints are
# async and answer from memory: each API process reads which elections are
# published (the index and routes rows) at most every STATE_SECONDS, however
# many visitors there are, and keeps each answer until the snapshot changes
# (a build, publishing or switching off). Anything not in memory is read by
# this module's own few threads (MISS_THREADS), never the room's thread pool,
# so at most that many database connections ever serve visitors. Switching
# off clears this process's memory at once (``clear_cache``); another API
# process, if there is one, sees it within STATE_SECONDS.

STATE_SECONDS = 1.0
MISS_THREADS = 4
CACHE_BYTES = 32 * 1024 * 1024  # answers kept in memory per API process; the rest are read again

_executor = ThreadPoolExecutor(max_workers=MISS_THREADS, thread_name_prefix="live-read")
_lock = threading.Lock()


@dataclass
class _State:
    checked: float  # monotonic time it was read
    generation: int  # clear_cache() count when it was read
    fingerprint: str  # changes with the index or any route (every build)
    index: bytes
    index_etag: str
    entries: dict[str, tuple[dict[str, Any], dict[str, Any]]]  # link -> (public description, route)


_state: _State | None = None
_state_future: Future | None = None
_generation = 0
_answers: OrderedDict[tuple[str, str, str], tuple[int, bytes, str]] = OrderedDict()  # most recent last
_answer_bytes = 0
_pending: dict[tuple[str, str, str], Future] = {}


def _forget_answers() -> None:
    """Call with _lock held."""
    global _answer_bytes
    _answers.clear()
    _answer_bytes = 0


def _keep_answer(key: tuple[str, str, str], answer: tuple[int, bytes, str]) -> None:
    """Keep an answer, letting the least recently asked go once the answers
    pass CACHE_BYTES (they are read from live_pages again if asked). Call
    with _lock held."""
    global _answer_bytes
    size = len(answer[1]) + 200
    old = _answers.pop(key, None)
    if old is not None:
        _answer_bytes -= len(old[1]) + 200
    if size > CACHE_BYTES:
        return
    _answers[key] = answer
    _answer_bytes += size
    while _answer_bytes > CACHE_BYTES and _answers:
        _, dropped = _answers.popitem(last=False)
        _answer_bytes -= len(dropped[1]) + 200


def clear_cache() -> None:
    """Forget everything in this process (after publishing or switching off)."""
    global _state, _state_future, _generation
    with _lock:
        _generation += 1
        _state = None
        _state_future = None
        _forget_answers()


def _read_state(generation: int) -> _State:
    from app.db.session import SessionLocal

    with SessionLocal() as db:
        rows = dict(db.execute(select(LivePage.key, LivePage.body)
                               .where(LivePage.key.in_([INDEX_KEY, ROUTES_KEY]))).all())
    index_body = rows.get(INDEX_KEY) or _dumps({"days": [], "default": None})
    routes_body = rows.get(ROUTES_KEY) or b"{}"
    routes = json.loads(routes_body)
    entries: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    days = json.loads(index_body)["days"]
    # Each day's way to the other days that have something published (the band's "Also: ..." link).
    first_published = {day["date"]: next((t["link"] for t in day["elections"] if t["link"] in routes), None)
                       for day in days}
    for day in days:
        also = [{"name": other["name"], "date": other["date"], "link": first_published[other["date"]]}
                for other in days if other is not day and first_published[other["date"]]]
        for tab in day["elections"]:
            if tab["link"] in routes:
                entry = {**tab, "day": {k: day[k] for k in ("name", "label", "date")}, "tabs": day["elections"],
                         "also": also}
                entries[tab["link"]] = (entry, routes[tab["link"]])
    return _State(_time.monotonic(), generation, _etag(index_body + b"|" + routes_body), index_body,
                  _etag(index_body), entries)


def _refresh_state(generation: int) -> _State:
    global _state, _state_future
    try:
        state = _read_state(generation)
        with _lock:
            if generation == _generation:  # not cleared meanwhile: keep it
                if _state is None or _state.fingerprint != state.fingerprint:
                    _forget_answers()
                _state = state
        return state
    finally:
        with _lock:
            if _state_future is not None and _state_future.done():
                _state_future = None


async def _current_state() -> _State:
    global _state_future
    state = _state
    if state is not None and _time.monotonic() - state.checked < STATE_SECONDS:
        return state
    with _lock:
        future = _state_future
        if future is None or future.done():
            future = _state_future = _executor.submit(_refresh_state, _generation)
    return await asyncio.wrap_future(future)


async def index_answer() -> tuple[int, bytes, str]:
    """(status, body, ETag) of the site's index."""
    state = await _current_state()
    return 200, state.index, state.index_etag


async def page_answer(day: str, type_slug: str, rest: str) -> tuple[int, bytes, str]:
    """(status, body, ETag) of a public page."""
    link = f"{day}/{type_slug}"
    if not REST_RE.match(rest):
        body = _dumps({"detail": "Not found."})
        return 404, body, _etag(body)
    state = await _current_state()
    found = state.entries.get(link)
    if found is None:
        body = _dumps({"detail": "This election is not published on the live site.", "published": False})
        return 404, body, _etag(body)
    key = (state.fingerprint, link, rest)
    with _lock:
        hit = _answers.get(key)
        if hit is not None:
            _answers.move_to_end(key)
    if hit is not None:
        return hit
    with _lock:
        future = _pending.get(key)
        if future is None:
            future = _pending[key] = _executor.submit(_answer, key, found, state.generation)
    return await asyncio.wrap_future(future)


def _answer(key: tuple[str, str, str], found, generation: int) -> tuple[int, bytes, str]:
    from app.db.session import SessionLocal

    try:
        entry, route = found
        with SessionLocal() as db:
            status, body = _page_body(db, entry, route, key[2])
        answer = (status, body, _etag(body))
        with _lock:
            if generation == _generation and _state is not None and _state.fingerprint == key[0]:
                _keep_answer(key, answer)
        return answer
    finally:
        with _lock:
            _pending.pop(key, None)


def _body(db: Session, key: str) -> bytes | None:
    return db.scalar(select(LivePage.body).where(LivePage.key == key))


def _page_body(db: Session, entry: dict[str, Any], route: dict[str, Any], rest: str) -> tuple[int, bytes]:
    election_id = route["election_id"]
    if rest.startswith("pu/"):
        body = _unit_page(db, election_id, rest[3:])
    else:
        body = _body(db, f"e/{election_id}/{rest}")
    if body is None:
        if _body(db, f"e/{election_id}/nigeria") is None:
            return 404, _dumps({"detail": "Figures are being prepared. Try again in a minute.", "preparing": True})
        return 404, _dumps({"detail": "Not found."})
    head = _dumps({"built_at": route.get("built_at"), "election": entry})
    return 200, head[:-1] + b',"page":' + body + b"}"


def _unit_page(db: Session, election_id: str, code: str) -> bytes | None:
    """A polling unit's page, made from its ward's page (its line and the
    breadcrumb) and the ward's units' full figures."""
    parts = code.split("-")
    if len(parts) != 4:
        return None
    ward_rest = f"ward/{'-'.join(parts[:3])}"
    ward = _body(db, f"e/{election_id}/{ward_rest}")
    if ward is None:
        return None
    doc = json.loads(ward)
    unit = next((u for u in doc.get("polling_units", []) if u["code"] == code), None)
    if unit is None:
        return None
    detail = json.loads(_body(db, units_key(election_id, ward_rest)) or b'{"parties":[],"units":{}}')
    return _dumps(_unit_doc(unit, detail["parties"], detail["units"].get(code), doc["crumbs"]))


# --- A simple rate limit for the public endpoints ------------------------------------------------


class RateLimit:
    """At most ``limit`` requests per ``window`` seconds per address (a fixed
    window). Generous: many phones share one address behind a mobile carrier."""

    def __init__(self, limit: int = 600, window: float = 60.0):
        self.limit = limit
        self.window = window
        self._hits: dict[str, tuple[int, int]] = {}
        self._lock = threading.Lock()

    def allow(self, address: str | None, now: float | None = None) -> bool:
        slot = int((now if now is not None else _time.monotonic()) // self.window)
        key = address or "unknown"
        with self._lock:
            seen_slot, count = self._hits.get(key, (slot, 0))
            if seen_slot != slot:
                count = 0
            if count >= self.limit:
                return False
            self._hits[key] = (slot, count + 1)
            if len(self._hits) > 100_000:
                self._hits = {k: v for k, v in self._hits.items() if v[0] == slot}
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


rate_limit = RateLimit()
