"""The lead over the evening (spec 8.24): the ``exec.trend`` job.

While an election's day is in progress (``live_site.day_in_progress``), the
worker queues this job about every 5 minutes. For each race it writes one
row in ``exec_trend_points`` (our votes, the strongest other party and its
votes, approved and total units), only when those changed since the race's
last row, and nothing before the race's first approved result. Races: those
in the deployment's state (STATE_CODE), and those of executives limited to
one election elsewhere. A race with no "our party" has no lead to follow.

A light job of its own, never inside ``live.build``; it reads without
parallel query, like the build. Rows are append-only (trigger).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.auth import User, UserRole
from app.models.election import Election
from app.models.exec_trend import ExecTrendPoint
from app.services import elections as election_service
from app.services import jobs, races
from app.services.lead import own_lead

log = logging.getLogger(__name__)

TREND = "exec.trend"
EVERY_SECONDS = 300


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _races(db: Session, election: Election) -> list[races.Race]:
    found: dict[str, races.Race] = {}
    home = races.home_state(db)
    if home is not None:
        for r in races.races_of(db, election, {"state": home.id}):
            found[r.key] = r
    scoped = db.execute(select(User.exec_area_level, User.exec_area_id).where(
        User.role == UserRole.EXECUTIVE, User.is_active.is_(True), User.exec_election_id == election.id)).all()
    for level, area_id in scoped:
        if level in races.CHILD_LEVEL and area_id is not None:
            for r in races.races_of(db, election, {level: area_id}):
                found.setdefault(r.key, r)
    return list(found.values())


def _last(db: Session, election_id, constituency_id) -> ExecTrendPoint | None:
    where = ExecTrendPoint.election_constituency_id.is_(None) if constituency_id is None else \
        ExecTrendPoint.election_constituency_id == constituency_id
    return db.scalar(select(ExecTrendPoint).where(ExecTrendPoint.election_id == election_id, where)
                     .order_by(ExecTrendPoint.taken_at.desc()).limit(1))


def record(db: Session, now: datetime | None = None) -> int:
    """Write this round's points; returns how many. The caller commits."""
    from app.services.executive import elections_in_progress

    now = now or _now()
    written = 0
    for election in elections_in_progress(db, now):
        own = election_service.our_party(db, election)
        if own is None:
            continue
        codes = races.codes_of(db, election)
        seen: set = set()
        for race in _races(db, election):
            key = races.trend_key(db, race)
            if key is None or key in seen:
                continue
            seen.add(key)
            t = races.tally(db, election, {race.level: race.area_id}, codes)
            lead = own_lead(codes, t.totals, own)
            if lead is None:
                continue
            values = (lead.own, lead.own_votes, lead.rival, lead.rival_votes, t.approved, t.units)
            last = _last(db, *key)
            if last is None and t.approved == 0:
                continue  # nothing approved yet: the chart starts with the first approved results
            if last is not None and (last.our_party_code, last.our_votes, last.rival_party_code, last.rival_votes,
                                     last.approved_units, last.total_units) == values:
                continue
            db.add(ExecTrendPoint(election_id=key[0], election_constituency_id=key[1], taken_at=now,
                                  our_party_code=lead.own, our_votes=lead.own_votes, rival_party_code=lead.rival,
                                  rival_votes=lead.rival_votes, approved_units=t.approved, total_units=t.units))
            written += 1
    db.flush()
    return written


def trend_job(db: Session, payload: dict[str, Any], ctx: Any) -> None:
    """Job exec.trend. Reads without parallel query (as the live build)."""
    db.execute(text("SET LOCAL max_parallel_workers_per_gather = 0"))
    written = record(db)
    log.info("exec trend: %d points written", written)


def schedule(db: Session, now: datetime | None = None) -> None:
    """Queue this 5-minute round (once, however many workers ask), only while
    an election day is in progress. The caller commits."""
    from app.services.executive import elections_in_progress

    now = now or _now()
    if not elections_in_progress(db, now):
        return
    jobs.enqueue(db, TREND, {}, dedupe_key=f"{TREND}:{int(now.timestamp()) // EVERY_SECONDS}", max_attempts=1)


def points(db: Session, election_id, constituency_id) -> list[ExecTrendPoint]:
    where = ExecTrendPoint.election_constituency_id.is_(None) if constituency_id is None else \
        ExecTrendPoint.election_constituency_id == constituency_id
    return list(db.scalars(select(ExecTrendPoint).where(ExecTrendPoint.election_id == election_id, where)
                           .order_by(ExecTrendPoint.taken_at)))


HANDLERS = {TREND: trend_job}
