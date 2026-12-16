"""The situation picture: one answer for the Overview, a State page and the
Wall screen.

For one election and one area (Nigeria, or a state), in the user's scope:

- stages of every polling unit that votes in the election, each counted once:
  agent checked in, accreditation started, voting started (the agents' taps),
  result sent (a current result, not rejected), approved (checked), waiting
  for approval (awaiting check or flagged), flagged; and the tracked parties'
  agent-reported votes from approved results only (spec 8.21);
- the same per child area (states for Nigeria, LGAs for a state), for the map
  and the LGA table;
- seats leading (Senate, Reps, Governorship, Assembly): per constituency, the
  tracked party with the most agent-reported votes, each polling unit once;
- arrivals (morning) or first results (evening) per 15 minutes;
- "Needs attention": only from real sources (open "act now" escalations,
  flagged results waiting for a check, areas behind the national rate, units
  where voting has not started, agents not checked in, agents silent since
  voting closed).

Every figure is agent-reported, never official. Answers are cached for
``CACHE_SECONDS`` per election, area and scope, so many screens polling every
15 seconds cost one set of queries.
"""

from __future__ import annotations

import re
import threading
import time as _time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import Numeric, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.models.agents import AgentAssignment
from app.models.auth import User
from app.models.checkins import CheckIn, StatusKind, StatusUpdate
from app.models.election import Election, ElectionConstituency, ElectionType
from app.models.geography import LGA, GeopoliticalZone, PollingUnit, State, Ward
from app.models.inec import Escalation, EscalationUrgency
from app.models.results import Result, ResultStatus, ResultVersion
from app.services import elections as election_service
from app.services.agents import list_clause
from app.services.election_areas import path_of
from app.services.escalations import OPEN
from app.services.results_national import COUNTED, OTHERS, RECEIVED, WAITING, polling_units_in, tracked_parties

CACHE_SECONDS = 10.0
BUCKET_MINUTES = 15
BUCKETS = 12
# An area is "behind" when its rate is this many points under the national one.
BEHIND_POINTS = 10.0
# A constituency "leads" only once at least this share of its polling units have a result.
LEADING_SHARE = 0.5
# Agents who arrived but sent nothing this long after voting closed are "silent".
SILENT_AFTER = timedelta(hours=1)
VOTING_CLOSES_DEFAULT = time(14, 30)

# The election's own areas (constituencies), for seats leading.
SEAT_COLUMN = {
    ElectionType.SENATORIAL: ("senatorial_district", LGA.senatorial_district_id,
                              ElectionConstituency.senatorial_district_id),
    ElectionType.HOUSE_OF_REPRESENTATIVES: ("federal_constituency", Ward.federal_constituency_id,
                                            ElectionConstituency.federal_constituency_id),
    ElectionType.GUBERNATORIAL: ("state", LGA.state_id, ElectionConstituency.state_id),
    ElectionType.STATE_ASSEMBLY: ("state_constituency", Ward.state_constituency_id,
                                  ElectionConstituency.state_constituency_id),
}
SEAT_UNIT = {
    "senatorial_district": ("senatorial district", "senatorial districts"),
    "federal_constituency": ("federal constituency", "federal constituencies"),
    "state": ("state", "states"),
    "state_constituency": ("state constituency", "state constituencies"),
}


class SituationError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- The day's clock -------------------------------------------------------------------------


def voting_closes_at(election: Election) -> datetime:
    """When voting closes: the election's ``voting_closes_at`` setting, else
    14:30 Nigeria time on the election date."""
    at = election_service.settings_of(election).voting_closes_at
    if at is not None:
        return at.astimezone(timezone.utc)
    return election_service.on_election_day(election, VOTING_CLOSES_DEFAULT)


@dataclass
class Phase:
    key: str  # before | voting | results | closed | after
    label: str
    evening: bool  # results matter more than arrivals
    opens_at: datetime
    late_at: datetime
    closes_at: datetime
    results_close_at: datetime


def phase_of(election: Election, now: datetime) -> Phase:
    opens = election_service.checkin_opens_at(election)
    late = election_service.checkin_late_at(election)
    closes = voting_closes_at(election)
    results_close = election_service.submissions_close_at(election)
    if now < opens:
        key, label = "before", "Before check-in opens"
    elif now < closes:
        key, label = "voting", "Accreditation & voting"
    elif now < results_close:
        key, label = "results", "Results coming in"
    else:
        key, label = "closed", "Results closed"
    return Phase(key, label, now >= closes, opens, late, closes, results_close)


# --- Counting ---------------------------------------------------------------------------------


@dataclass
class Counts:
    polling_units: int = 0
    with_agent: int = 0
    arrived: int = 0
    accreditation: int = 0  # accreditation or voting started
    voting: int = 0
    reported: int = 0  # results in: a current result, not rejected
    checked: int = 0  # approved: the only results in the votes (spec 8.21)
    waiting: int = 0  # awaiting check or flagged: waiting for approval
    flagged: int = 0
    rejected: int = 0
    silent: int = 0  # arrived, nothing counted
    votes: dict[str, int] = field(default_factory=dict)

    def add(self, other: "Counts") -> None:
        for name in ("polling_units", "with_agent", "arrived", "accreditation", "voting", "reported",
                     "checked", "waiting", "flagged", "rejected", "silent"):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        for code, n in other.votes.items():
            self.votes[code] = self.votes.get(code, 0) + n


def _figure(element):
    return func.coalesce(cast(element.as_string(), Numeric), 0)


def _rows(db: Session, election: Election, user: User, parents: dict[str, uuid.UUID], group_col, codes):
    # The two taps by their unique (check-in, kind): plain joins, no grouping.
    acc = aliased(StatusUpdate)
    vot = aliased(StatusUpdate)
    counted = ResultVersion.status.in_(COUNTED)  # approved: in the votes
    received = ResultVersion.status.in_(RECEIVED)  # results in
    arrived = CheckIn.id.is_not(None)
    statement = (
        polling_units_in(election, user, parents)
        .outerjoin(AgentAssignment, and_(AgentAssignment.polling_unit_id == PollingUnit.id,
                                         AgentAssignment.ended_at.is_(None), list_clause(election)))
        .outerjoin(CheckIn, and_(CheckIn.agent_id == AgentAssignment.agent_id,
                                 CheckIn.election_date == election.election_date))
        .outerjoin(acc, and_(acc.check_in_id == CheckIn.id, acc.kind == StatusKind.ACCREDITATION_STARTED))
        .outerjoin(vot, and_(vot.check_in_id == CheckIn.id, vot.kind == StatusKind.VOTING_STARTED))
        .outerjoin(Result, and_(Result.polling_unit_id == PollingUnit.id, Result.election_id == election.id))
        .outerjoin(ResultVersion, ResultVersion.id == Result.current_version_id)
    )
    cols = [
        group_col.label("area_id"),
        func.count(PollingUnit.id).label("polling_units"),
        func.count(AgentAssignment.id).label("with_agent"),
        func.count(CheckIn.id).label("arrived"),
        func.sum(case((and_(arrived, or_(acc.id.is_not(None), vot.id.is_not(None))), 1), else_=0)).label("acc"),
        func.sum(case((and_(arrived, vot.id.is_not(None)), 1), else_=0)).label("vot"),
        func.sum(case((received, 1), else_=0)).label("reported"),
        func.sum(case((ResultVersion.status == ResultStatus.CHECKED, 1), else_=0)).label("checked"),
        func.sum(case((ResultVersion.status.in_(WAITING), 1), else_=0)).label("waiting"),
        func.sum(case((ResultVersion.status == ResultStatus.FLAGGED, 1), else_=0)).label("flagged"),
        func.sum(case((ResultVersion.status == ResultStatus.REJECTED, 1), else_=0)).label("rejected"),
        func.sum(case((and_(arrived, func.coalesce(received, False).is_(False)), 1), else_=0)).label("silent"),
        *[func.sum(case((counted, _figure(ResultVersion.figures["parties"][code])), else_=0)).label(f"p{i}")
          for i, code in enumerate(codes)],
    ]
    return db.execute(statement.with_only_columns(*cols).group_by(group_col)).mappings().all()


def _counts(row, codes) -> Counts:
    return Counts(
        polling_units=int(row["polling_units"] or 0), with_agent=int(row["with_agent"] or 0),
        arrived=int(row["arrived"] or 0), accreditation=int(row["acc"] or 0), voting=int(row["vot"] or 0),
        reported=int(row["reported"] or 0), checked=int(row["checked"] or 0), waiting=int(row["waiting"] or 0),
        flagged=int(row["flagged"] or 0),
        rejected=int(row["rejected"] or 0), silent=int(row["silent"] or 0),
        votes={code: int(row[f"p{i}"] or 0) for i, code in enumerate(codes)},
    )


def _pct(part: int, whole: int) -> float:
    return round(100.0 * part / whole, 1) if whole else 0.0


def _counts_out(c: Counts) -> dict[str, Any]:
    return {
        "polling_units": c.polling_units, "with_agent": c.with_agent, "no_agent": c.polling_units - c.with_agent,
        "arrived": c.arrived, "accreditation": c.accreditation, "voting": c.voting,
        "reported": c.reported, "checked": c.checked, "approved": c.checked, "waiting": c.waiting,
        "flagged": c.flagged, "rejected": c.rejected,
        "arrived_pct": _pct(c.arrived, c.polling_units), "reported_pct": _pct(c.reported, c.polling_units),
        "checked_pct": _pct(c.checked, c.polling_units), "voting_pct": _pct(c.voting, c.polling_units),
        "votes": c.votes,
    }


def stages(c: Counts, evening: bool) -> list[dict[str, Any]]:
    """Every polling unit in exactly one stage (the dot chart), most complete first."""
    if not evening:
        acc_only = max(0, c.accreditation - c.voting)
        waiting = max(0, c.arrived - c.accreditation)
        return [
            {"key": "voting", "label": "Voting has started", "count": c.voting},
            {"key": "accreditation", "label": "Accreditation in progress", "count": acc_only},
            {"key": "arrived", "label": "Arrived, waiting to open", "count": waiting},
            {"key": "none", "label": "No agent checked in", "count": max(0, c.polling_units - c.arrived)},
        ]
    waiting = max(0, c.reported - c.checked)
    arrived_no_result = c.silent
    return [
        {"key": "checked", "label": "Result approved", "count": c.checked},
        {"key": "waiting", "label": "Result in, waiting for approval", "count": waiting},
        {"key": "arrived", "label": "Arrived, no result yet", "count": arrived_no_result},
        {"key": "none", "label": "No agent checked in, no result",
         "count": max(0, c.polling_units - c.reported - arrived_no_result)},
    ]


# --- Seats leading -------------------------------------------------------------------------------


def seats(db: Session, election: Election, user: User, parents: dict[str, uuid.UUID], codes, parties):
    """Per constituency: the tracked party with the most agent-reported votes
    (each polling unit once; "All other parties" never leads; a tie leads for
    nobody). A constituency counts as leading only when at least
    ``LEADING_SHARE`` of its polling units have a result; below that it is
    "leading on partial results", counted apart. Presidential: None (the
    share of valid votes is shown instead)."""
    held = SEAT_COLUMN.get(election.election_type)
    if held is None or election.election_day_id is None:
        return None
    level, pu_column, ec_column = held
    counted = ResultVersion.status.in_(COUNTED)
    tracked = [c for c in codes if c != OTHERS]
    statement = (
        polling_units_in(election, user, parents)
        .outerjoin(Result, and_(Result.polling_unit_id == PollingUnit.id, Result.election_id == election.id))
        .outerjoin(ResultVersion, ResultVersion.id == Result.current_version_id)
        .with_only_columns(pu_column.label("seat"), func.count(PollingUnit.id).label("units"),
                           func.sum(case((counted, 1), else_=0)).label("reported"),
                           *[func.sum(case((counted, _figure(ResultVersion.figures["parties"][code])), else_=0)).label(f"p{i}")
                             for i, code in enumerate(tracked)])
        .group_by(pu_column)
    )
    leading = {code: 0 for code in tracked}
    partial = {code: 0 for code in tracked}
    tied = with_result = partial_tied = on_partial = 0
    for row in db.execute(statement).mappings():
        votes = [int(row[f"p{i}"] or 0) for i in range(len(tracked))]
        top = max(votes) if votes else 0
        if not row["reported"] or top <= 0:
            continue
        full = 2 * int(row["reported"]) >= int(row["units"])  # at least half its units
        winners = [tracked[i] for i, v in enumerate(votes) if v == top]
        if full:
            with_result += 1
            if len(winners) == 1:
                leading[winners[0]] += 1
            else:
                tied += 1
        else:
            on_partial += 1
            if len(winners) == 1:
                partial[winners[0]] += 1
            else:
                partial_tied += 1
    # Constituencies the election holds here: nationally, its own list (not
    # left out, contested); within an area or a coordinator's scope, those its
    # polling units are in.
    if parents or not user.sees_whole_state:
        total = db.scalar(polling_units_in(election, user, parents)
                          .with_only_columns(func.count(func.distinct(pu_column)))) or 0
    else:
        total = db.scalar(
            select(func.count(func.distinct(ec_column))).select_from(ElectionConstituency)
            .where(ElectionConstituency.election_id == election.id, ElectionConstituency.left_out_at.is_(None),
                   ElectionConstituency.not_contested_reason.is_(None))) or 0
    names = dict(parties)
    one, many = SEAT_UNIT[level]
    return {
        "level": level, "unit": one, "units": many, "total": int(total),
        "leading_share": LEADING_SHARE,
        "with_result": with_result, "tied": tied,
        "on_partial": on_partial, "partial_tied": partial_tied,
        "parties": [{"code": c, "name": names.get(c, c), "leading": leading[c], "partial": partial[c]}
                    for c in tracked],
    }


# --- Over time ---------------------------------------------------------------------------------------


def _bucket_start(at: datetime) -> datetime:
    at = at.astimezone(timezone.utc).replace(second=0, microsecond=0)
    return at - timedelta(minutes=at.minute % BUCKET_MINUTES)


def timeline(db: Session, election: Election, user: User, parents: dict[str, uuid.UUID], phase: Phase,
             now: datetime) -> dict[str, Any]:
    """Arrivals (before voting closes) or first results (after), per 15 minutes,
    the last 12 buckets up to now."""
    end = _bucket_start(min(now, phase.results_close_at))
    start = end - timedelta(minutes=BUCKET_MINUTES * (BUCKETS - 1))
    if phase.evening:
        start = max(start, _bucket_start(phase.closes_at))
        stamp = ResultVersion.received_at
        statement = (polling_units_in(election, user, parents)
                     .join(Result, and_(Result.polling_unit_id == PollingUnit.id, Result.election_id == election.id))
                     .join(ResultVersion, and_(ResultVersion.result_id == Result.id, ResultVersion.version_number == 1)))
        title, what = "Results arriving, per 15 minutes", "first results"
    else:
        start = max(start, _bucket_start(phase.opens_at))
        stamp = CheckIn.received_at
        statement = (polling_units_in(election, user, parents)
                     .join(AgentAssignment, and_(AgentAssignment.polling_unit_id == PollingUnit.id,
                                                 AgentAssignment.ended_at.is_(None), list_clause(election)))
                     .join(CheckIn, and_(CheckIn.agent_id == AgentAssignment.agent_id,
                                         CheckIn.election_date == election.election_date)))
        title, what = "Agents checking in, per 15 minutes", "check-ins"
    if end < start:
        end = start
    minute = func.floor(func.extract("epoch", stamp) / (BUCKET_MINUTES * 60))
    rows = dict(db.execute(
        statement.where(stamp >= start, stamp < end + timedelta(minutes=BUCKET_MINUTES))
        .with_only_columns(minute.label("b"), func.count().label("n")).group_by(minute)).all())
    buckets = []
    at = start
    while at <= end:
        key = int(at.timestamp() // (BUCKET_MINUTES * 60))
        buckets.append({"at": at, "count": int(rows.get(key, 0)),
                        "filling": at <= now < at + timedelta(minutes=BUCKET_MINUTES)})
        at += timedelta(minutes=BUCKET_MINUTES)
    peak = max(buckets, key=lambda b: b["count"]) if buckets and any(b["count"] for b in buckets) else None
    return {"title": title, "what": what, "buckets": buckets, "peak_at": peak["at"] if peak else None}


# --- Needs attention -------------------------------------------------------------------------------


def _age(since: datetime | None, now: datetime) -> int | None:
    return max(0, int((now - since).total_seconds() // 60)) if since else None


def attention(db: Session, election: Election, user: User, parents: dict[str, uuid.UUID], *, phase: Phase,
              now: datetime, total: Counts, children: list[dict[str, Any]], child_level: str,
              national: Counts | None) -> list[dict[str, Any]]:
    """Ranked: act now, flagged, behind, voting not started, not checked in, silent."""
    items: list[dict[str, Any]] = []
    in_scope = polling_units_in(election, user, parents).with_only_columns(PollingUnit.id)

    # 1. Open "act now" escalations (most recent first; the rest counted).
    esc_q = (select(Escalation, PollingUnit.full_code, PollingUnit.name, LGA.name, State.name)
             .join(PollingUnit, PollingUnit.id == Escalation.polling_unit_id)
             .join(Ward, Ward.id == PollingUnit.ward_id).join(LGA, LGA.id == Ward.lga_id)
             .join(State, State.id == LGA.state_id)
             .where(Escalation.election_id == election.id, Escalation.status.in_(OPEN),
                    Escalation.urgency == EscalationUrgency.ACT_NOW, Escalation.polling_unit_id.in_(in_scope))
             .order_by(Escalation.created_at.desc()))
    escalations = db.execute(esc_q.limit(3)).all()
    esc_total = db.scalar(select(func.count()).select_from(esc_q.with_only_columns(Escalation.id).subquery())) or 0
    for esc, code, pu_name, lga_name, state_name in escalations:
        items.append({
            "kind": "act_now", "tag": "Act now", "tone": "danger",
            "title": esc.reason if len(esc.reason) <= 120 else esc.reason[:117] + "…",
            "where": f"{pu_name}, {place_name(lga_name)}, {_state_name(state_name)} · PU {code}",
            "pu_code": code, "case": f"ESC-{esc.case_number:04d}", "minutes": _age(esc.created_at, now),
            "action": "Open escalation",
            "href": f"/room/inec/pu?code={code}&election={election.id}",
        })
    if esc_total > len(escalations):
        items.append({"kind": "act_now", "tag": "Act now", "tone": "danger",
                      "title": f"{esc_total - len(escalations):,} more open “act now” escalations",
                      "where": "Most recent shown above", "minutes": None,
                      "action": "See all escalations", "href": f"/room/legal?show=act_now&election={election.id}"})

    # 2. Flagged results waiting for a check.
    if total.flagged:
        oldest = db.execute(
            select(ResultVersion.received_at, PollingUnit.full_code, PollingUnit.name, LGA.name)
            .join(Result, Result.current_version_id == ResultVersion.id)
            .join(PollingUnit, PollingUnit.id == Result.polling_unit_id)
            .join(Ward, Ward.id == PollingUnit.ward_id).join(LGA, LGA.id == Ward.lga_id)
            .where(Result.election_id == election.id, ResultVersion.status == ResultStatus.FLAGGED,
                   PollingUnit.id.in_(in_scope))
            .order_by(ResultVersion.received_at).limit(1)).first()
        items.append({
            "kind": "flagged", "tag": "Flagged", "tone": "warn",
            "title": f"{total.flagged:,} result{'s' if total.flagged != 1 else ''} waiting for a check",
            "where": f"Oldest: {place_name(oldest[3])} · PU {oldest[1]}" if oldest else "",
            "pu_code": oldest[1] if oldest else None, "minutes": _age(oldest[0], now) if oldest else None,
            "action": "Open review queue", "href": f"/room/flags?election={election.id}",
        })

    # 3. Areas behind the national rate (only once the measure is due).
    measure = "reported" if phase.evening else "arrived"
    due = now >= (phase.closes_at if phase.evening else phase.late_at)
    reference = national or total
    ref_rate = _pct(getattr(reference, measure), reference.polling_units)
    if due and ref_rate > 0:
        behind = []
        for ch in children:
            rate = ch["counts"][f"{measure}_pct"]
            if ch["counts"]["polling_units"] and ref_rate - rate >= BEHIND_POINTS:
                behind.append((ref_rate - rate, ch, rate))
        behind.sort(key=lambda x: -x[0])
        for gap, ch, rate in behind[:3]:
            ch["behind"] = True
            what = "of results in" if phase.evening else "of agents arrived"
            items.append({
                "kind": "behind", "tag": "Behind", "tone": "warn",
                "title": f"{ch['name']}: {rate:.0f}% {what}",
                "where": f"Nigeria is at {ref_rate:.0f}%",
                "minutes": _age(phase.closes_at if phase.evening else phase.late_at, now),
                "action": f"Open {ch['name']}", "href": ch.get("href"), "area_id": str(ch["id"]),
                "level": child_level,
            })
        for _, ch, _ in behind[3:]:
            ch["behind"] = True

    # 4. Voting not started where the agent has arrived (after the late time, before close).
    if not phase.evening and now >= phase.late_at:
        late = total.arrived - total.voting
        if late > 0:
            items.append({
                "kind": "late_start", "tag": "Late start", "tone": "warn",
                "title": f"Voting not started at {late:,} polling unit{'s' if late != 1 else ''}",
                "where": "The agent has arrived but has not tapped “Voting started”",
                "minutes": _age(phase.late_at, now), "action": "See the units",
                "href": f"/room/agents?election={election.id}",
            })
        missing = total.with_agent - total.arrived
        if missing > 0:
            items.append({
                "kind": "not_arrived", "tag": "Not checked in", "tone": "muted",
                "title": f"{missing:,} agent{'s have' if missing != 1 else ' has'} not checked in",
                "where": f"Check-in was due by {election_service.lagos_text(phase.late_at)}",
                "minutes": _age(phase.late_at, now), "action": "See agents",
                "href": f"/room/agents?election={election.id}",
            })

    # 5. Agents silent since voting closed.
    if phase.evening and now >= phase.closes_at + SILENT_AFTER and total.silent:
        items.append({
            "kind": "silent", "tag": "Silent", "tone": "muted",
            "title": f"{total.silent:,} agent{'s' if total.silent != 1 else ''} silent since voting closed",
            "where": "Arrived this morning, no result sent", "minutes": _age(phase.closes_at, now),
            "action": "See agents", "href": f"/room/agents?election={election.id}",
        })
    return items


def _incident_items(db: Session, election: Election, user: User, state_id: uuid.UUID | None,
                    items: list[dict[str, Any]]) -> dict[str, int]:
    """Danger alerts nobody has taken, and open critical incidents, go first
    in "Needs attention" (incidents are the day's, not one election's)."""
    from app.services import incidents

    counts = incidents.counts_for(db, user, election.election_day_id, state_id=state_id)
    href = f"/room/incidents?election={election.id}"
    first: list[dict[str, Any]] = []
    if counts["danger"]:
        n = counts["danger"]
        first.append({"kind": "danger", "tag": "Danger alert", "tone": "danger",
                      "title": f"{n:,} agent{'s' if n != 1 else ''} pressed “I am in danger” and nobody has taken "
                               f"{'them' if n != 1 else 'it'} yet",
                      "where": "Press “I am handling this” on the alert", "minutes": None,
                      "action": "Open incidents", "href": f"{href}&show=critical"})
    other = counts["critical"] - counts["danger"]
    if other > 0:
        first.append({"kind": "incident", "tag": "Critical incident", "tone": "danger",
                      "title": f"{other:,} open critical incident{'s' if other != 1 else ''}",
                      "where": "Reported by agents in the field", "minutes": None,
                      "action": "Open incidents", "href": f"{href}&show=critical"})
    items[:0] = first
    return counts


# --- The answer ------------------------------------------------------------------------------------


def _scope_key(user: User) -> str:
    if user.sees_whole_state:
        return "all"
    return f"{user.role.value}:{user.scope_lga_id}:{user.scope_ward_id}"


_cache: dict[tuple, tuple[float, dict]] = {}
_locks: dict[tuple, threading.Lock] = {}
_guard = threading.Lock()


def clear_cache() -> None:
    with _guard:
        _cache.clear()


def situation(db: Session, user: User, election: Election, *, state_id: uuid.UUID | None = None,
              now: datetime | None = None, use_cache: bool = True) -> dict[str, Any]:
    key = (election.id, state_id, _scope_key(user))
    if use_cache and now is None:
        hit = _cache.get(key)
        if hit and _time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
        with _guard:
            lock = _locks.setdefault(key, threading.Lock())
        # One rebuild at a time per key. While it runs, others get the last
        # answer at once (it says when it was made); only the very first waits.
        if not lock.acquire(blocking=hit is None):
            return hit[1]
        try:
            hit = _cache.get(key)
            if hit and _time.monotonic() - hit[0] < CACHE_SECONDS:
                return hit[1]
            answer = build(db, user, election, state_id=state_id)
            _cache[key] = (_time.monotonic(), answer)
            return answer
        finally:
            lock.release()
    return build(db, user, election, state_id=state_id, now=now)


def build(db: Session, user: User, election: Election, *, state_id: uuid.UUID | None = None,
          now: datetime | None = None) -> dict[str, Any]:
    started = _time.perf_counter()
    now_given = now
    now = now or _now()
    phase = phase_of(election, now)
    parties = tracked_parties(db, election)
    codes = [c for c, _ in parties]
    path = path_of(election)

    state = None
    parents: dict[str, uuid.UUID] = {}
    if state_id is not None:
        state = db.get(State, state_id)
        if state is None:
            raise SituationError(404, "State not found.")
        parents = {"state": state_id}
    group_col, child_level = (Ward.lga_id, "lga") if state is not None else (LGA.state_id, "state")

    rows = _rows(db, election, user, parents, group_col, codes)
    total = Counts(votes={c: 0 for c in codes})
    by_id: dict[uuid.UUID, Counts] = {}
    for r in rows:
        c = _counts(r, codes)
        by_id[r["area_id"]] = c
        total.add(c)
    if state is not None and total.polling_units == 0:
        raise SituationError(404, "Nothing in this state votes in this election, or it is outside your area.")

    # The national rate, for "behind" on a state page: the Nigeria answer
    # (cached, so a State page costs no national count of its own).
    national = None
    if state is not None:
        nat = (situation(db, user, election) if now_given is None else build(db, user, election, now=now))["totals"]
        national = Counts(polling_units=nat["polling_units"], with_agent=nat["with_agent"], arrived=nat["arrived"],
                          accreditation=nat["accreditation"], voting=nat["voting"], reported=nat["reported"],
                          checked=nat["checked"], flagged=nat["flagged"], rejected=nat["rejected"],
                          votes=dict(nat["votes"]))

    children: list[dict[str, Any]] = []
    if child_level == "state":
        meta = db.execute(select(State.id, State.code, State.name, GeopoliticalZone.name)
                          .outerjoin(GeopoliticalZone, GeopoliticalZone.id == State.zone_id)).all()
        for sid, code, name, zone in sorted(meta, key=lambda m: m[1]):
            c = by_id.get(sid)
            children.append({
                "id": sid, "code": code, "name": _state_name(name), "zone": place_name(zone) if zone else None, "votes_here": c is not None,
                "counts": _counts_out(c or Counts(votes={x: 0 for x in codes})),
                "href": f"/room/states/{code}?election={election.id}", "behind": False,
            })
    else:
        meta = db.execute(select(LGA.id, LGA.code, LGA.name).where(LGA.state_id == state_id)).all()
        for lid, code, name in meta:
            c = by_id.get(lid)
            if c is None:
                continue
            within = ["lga:" + str(lid)] if "lga" in path else ["state:" + str(state_id)]
            children.append({
                "id": lid, "code": code, "name": place_name(name), "votes_here": True,
                "counts": _counts_out(c), "results_within": within, "href": None, "behind": False,
            })

    items = attention(db, election, user, parents, phase=phase, now=now, total=total, children=children,
                      child_level=child_level, national=national)
    incident_counts = _incident_items(db, election, user, state_id, items)
    seat = seats(db, election, user, parents, codes, parties)
    times = timeline(db, election, user, parents, phase, now)
    if child_level == "lga":
        measure = "reported_pct" if phase.evening else "arrived_pct"
        children.sort(key=lambda ch: (ch["counts"][measure], ch["name"]))

    latest = db.scalar(
        select(func.max(ResultVersion.received_at)).join(Result, Result.id == ResultVersion.result_id)
        .where(Result.election_id == election.id))
    return {
        "election": {"id": election.id, "name": election.name, "type": election.election_type.value,
                     "date": election.election_date, "day_id": election.election_day_id,
                     "is_test": election.is_test},
        "area": ({"level": "state", "id": state.id, "code": state.code, "name": _state_name(state.name),
                  "zone": place_name(state.zone.name) if state.zone is not None else None}
                 if state is not None else {"level": "nigeria", "id": None, "code": None, "name": "Nigeria", "zone": None}),
        "phase": {"key": phase.key, "label": phase.label, "evening": phase.evening,
                  "opens_at": phase.opens_at, "late_at": phase.late_at, "closes_at": phase.closes_at,
                  "results_close_at": phase.results_close_at},
        "now": now,
        "generated_at": _now(),
        "build_ms": round((_time.perf_counter() - started) * 1000),
        "parties": [{"code": c, "name": n} for c, n in parties],
        "totals": _counts_out(total),
        "national": _counts_out(national) if national is not None else None,
        "stages": {"morning": stages(total, False), "evening": stages(total, True)},
        "child_level": child_level,
        "children": children,
        "seats": seat,
        "timeline": times,
        "attention": items,
        # Open incidents and open critical ones on the election's day, in scope.
        "incidents": incident_counts,
        "latest_result_at": latest,
        "notice": "Every figure is reported by Voteneering agents at the polling unit. None is an official INEC result.",
    }


def _state_name(name: str) -> str:
    """"AKWA IBOM" -> "Akwa Ibom"; the FCT stays FCT."""
    return "FCT" if name.upper() in ("FCT", "FEDERAL CAPITAL TERRITORY") else place_name(name)


_ROMAN = {"I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"}


def place_name(name: str | None) -> str:
    """A place name as people write it: "QUA'AN PAN" -> "Qua'an Pan",
    "OBIO/AKPOR" -> "Obio/Akpor", "GANYE II" -> "Ganye II"."""
    if not name:
        return ""
    out = []
    for word in name.split():
        if word.upper() in _ROMAN:
            out.append(word.upper())
            continue
        parts = re.split(r"([/-])", word.lower())
        out.append("".join(part[:1].upper() + part[1:] if part not in "/-" else part for part in parts))
    return " ".join(out)
