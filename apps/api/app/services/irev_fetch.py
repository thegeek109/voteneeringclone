"""The IReV fetcher: INEC's published EC8A forms, fetched as a polite visitor.

IReV (inecelectionresults.ng) needs no sign-in. Its pages read JSON from
``settings.irev_api_base``:

  /elections/{irev election}/lga               the election's LGAs (with codes)
  /elections/{irev election}/lga/{lga}         an LGA's wards (with codes)
  /elections/{irev election}/pus?ward={ward}   a ward's polling units, each with
                                               pu_code "31/12/02/006" and its
                                               current document (url, updated_at)

An admin maps one of our elections to one IReV election (``IrevSource``;
never guessed). Fetching does not wait for our agents: each cycle (every
``irev_fetch_every_minutes``) reads every ward of the election's watch states
(setting ``irev_watch_states``, default Plateau) that is due, then fetches
forms already seen that we now want, then a share of every other ward so the
whole country comes round once per ``irev_slow_pass_minutes`` (wards with
agent results first). One request per ward's list. Every posted form is noted
(``irev_postings``); its image is downloaded only for watch-state units and
units with an agent result, and only if new or changed (a new address, or a
newer upload time), stored with ``irev.add_document`` (our copy unchanged,
SHA-256, source address, older images superseded); OCR is queued and the
comparison refreshed. IReV's lists carry only the form's address, not its
figures, so a unit whose image is not fetched has no INEC figures. An admin
can pause all of it (``set_admin_pause``), separately from IReV's own
block-pause below. Nothing here ever touches an agent's figures.

Polite: at most ``irev_max_requests_per_second``; a few retries with back-off
on network errors and 5xx; on a 429, a 403 or a challenge page it stops,
records what the site asked for, and waits ``irev_pause_minutes`` (or the
site's Retry-After, if longer). It never works around a block. It names
itself in the User-Agent. Safe to run twice: the same image is the same
document (by SHA-256); a cycle stops well inside the job lease and commits
each ward as it goes.
"""

from __future__ import annotations

import math
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import httpx
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.election import Election
from app.models.geography import LGA, PollingUnit, State, Ward
from app.models.inec import IrevDocument, IrevPosting, IrevSource, IrevWard
from app.models.results import Result
from app.services import audit, irev, jobs

FETCH = "irev.fetch"
# A cycle stops after this long (well inside the job lease); the rest of the
# wards come first in the next cycle.
CYCLE_BUDGET_SECONDS = 240
RETRIES = 3
MAX_DOCUMENT_BYTES = irev.MAX_IMAGE_BYTES
IREV_ID = re.compile(r"^[0-9a-f]{24}$")
CHALLENGE_WORDS = ("just a moment", "cf-chl", "challenge-platform", "captcha", "attention required",
                   "access denied", "verify you are human")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Blocked(Exception):
    """The site said stop: a 429, a 403 or a challenge page. ``reason`` says
    what it asked for; ``retry_after`` (seconds) if it said."""

    def __init__(self, reason: str, retry_after: int | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


class Unreachable(Exception):
    """No usable answer after the retries (network error, 5xx, an unexpected reply)."""


def _shape(url: str) -> str:
    """An address for logs and the panel: host and path, query names only."""
    u = httpx.URL(url)
    names = "&".join(dict.fromkeys(k for k, _ in u.params.multi_items()))
    return f"{u.host}{u.path}" + (f"?{names}" if names else "")


def _title(text: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
    return " ".join(m.group(1).split())[:120] if m else ""


class IrevClient:
    """HTTP for IReV: one request at a time, at most ``max_rps`` a second,
    with our name in the User-Agent. Never sends cookies or credentials."""

    def __init__(self, *, base: str | None = None, user_agent: str | None = None,
                 max_rps: float | None = None, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> None:
        self.base = (base or settings.irev_api_base).rstrip("/")
        self.http = httpx.Client(
            headers={"User-Agent": user_agent or settings.irev_user_agent, "Accept": "application/json, image/*, */*"},
            timeout=httpx.Timeout(60.0, connect=15.0), transport=transport, follow_redirects=True,
        )
        self.min_gap = 1.0 / max(0.1, max_rps or settings.irev_max_requests_per_second)
        self.sleep, self.clock = sleep, clock
        self._last: float | None = None
        self.requests = 0
        self.bytes = 0

    def close(self) -> None:
        self.http.close()

    def _pace(self) -> None:
        if self._last is not None:
            wait = self.min_gap - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)
        self._last = self.clock()

    @staticmethod
    def _blocked(r: httpx.Response, expect: str) -> Blocked | None:
        retry = r.headers.get("retry-after")
        retry_after = int(retry) if retry and retry.isdigit() else None
        kind = r.headers.get("content-type", "").split(";")[0].strip().lower()
        if r.status_code in (429, 403):
            what = "too many requests" if r.status_code == 429 else "access refused"
            title = _title(r.text) if kind == "text/html" else ""
            return Blocked(f"HTTP {r.status_code} ({what})" + (f": page \"{title}\"" if title else "")
                           + (f"; Retry-After {retry_after}s" if retry_after else ""), retry_after)
        if r.headers.get("cf-mitigated", "").lower() == "challenge":
            return Blocked(f"challenge page (HTTP {r.status_code}): \"{_title(r.text)}\"", retry_after)
        if kind == "text/html" and expect != "html":
            body = r.text[:4000].lower()
            if any(w in body for w in CHALLENGE_WORDS):
                return Blocked(f"challenge page (HTTP {r.status_code}): \"{_title(r.text)}\"", retry_after)
        return None

    def _get(self, url: str, *, expect: str) -> httpx.Response:
        last = "no answer"
        for attempt in range(RETRIES + 1):
            if attempt:
                self.sleep(2 ** attempt)  # 2, 4, 8 seconds
            self._pace()
            try:
                r = self.http.get(url)
            except httpx.HTTPError as exc:
                last = f"no answer from {_shape(url)} ({type(exc).__name__})"
                continue
            self.requests += 1
            if (blocked := self._blocked(r, expect)) is not None:
                raise blocked
            if r.status_code >= 500:
                last = f"HTTP {r.status_code} from {_shape(url)}"
                continue
            if r.status_code >= 400:
                raise Unreachable(f"HTTP {r.status_code} from {_shape(url)}")
            return r
        raise Unreachable(last)

    def json(self, path: str) -> Any:
        url = f"{self.base}{path}"
        r = self._get(url, expect="json")
        try:
            body = r.json()
        except ValueError:
            raise Unreachable(f"{_shape(url)} did not answer with JSON") from None
        if isinstance(body, dict) and body.get("success") is False:
            raise Unreachable(f"{_shape(url)} answered success=false")
        return body

    def document(self, url: str) -> bytes:
        r = self._get(url, expect="file")
        data = r.content
        if len(data) > MAX_DOCUMENT_BYTES:
            raise Unreachable(f"{_shape(url)} is larger than {MAX_DOCUMENT_BYTES:,} bytes")
        self.bytes += len(data)
        return data


# --- The admin's mapping ------------------------------------------------------------------------


class IrevFetchError(Exception):
    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def set_source(db: Session, election: Election, irev_election_id: str | None, *, enabled: bool = True,
               actor_id: uuid.UUID | None, ip: str | None = None) -> IrevSource | None:
    """Map our election to IReV's (or remove the mapping with None). Audited.
    A different IReV election forgets the ward matches. Does not commit."""
    source = db.get(IrevSource, election.id)
    if irev_election_id is None:
        if source is not None:
            source.enabled = False
            audit.record(db, "irev.source_disabled", actor_id=actor_id, entity_type="election",
                         entity_id=election.id, ip=ip, details={"irev_election_id": source.irev_election_id})
        return source
    value = irev_election_id.strip().lower()
    if not IREV_ID.match(value):
        raise IrevFetchError("Give IReV's election id: the 24 letters and digits in the IReV address after "
                             "/elections/ (e.g. 6a7f788adcbc755a763f082a).")
    before = source.irev_election_id if source else None
    if source is None:
        source = IrevSource(election_id=election.id, irev_election_id=value)
        db.add(source)
    elif before != value:
        source.irev_election_id = value
        source.irev_election_name = None
        source.paused_until = source.pause_reason = None
        for row in db.scalars(select(IrevWard).where(IrevWard.election_id == election.id)):
            db.delete(row)
    source.enabled = enabled
    source.set_by_id = actor_id
    source.set_at = _now()
    db.flush()
    audit.record(db, "irev.source_set", actor_id=actor_id, entity_type="election", entity_id=election.id, ip=ip,
                 details={"irev_election_id": value, "previous": before, "enabled": enabled,
                          "election": election.name})
    return source


# --- One cycle ----------------------------------------------------------------------------------


@dataclass
class CycleReport:
    wards_checked: int = 0
    wards_left: int = 0
    pus_listed: int = 0
    documents_fetched: int = 0
    documents_unchanged: int = 0
    not_our_pu: int = 0
    requests: int = 0
    bytes: int = 0
    seconds: float = 0.0
    blocked: str | None = None
    retry_after: int | None = None
    error: str | None = None
    skipped: str | None = None
    fetched_ms: list[int] = field(default_factory=list)
    mode: str = "cycle"  # or "check" (Check INEC now)
    watch_due: int = 0
    slow_due: int = 0
    watch_checked: int = 0
    slow_checked: int = 0
    pending_fetched: int = 0
    images_not_fetched: int = 0
    stopped_by_admin: bool = False


def wards_with_results(db: Session, election: Election) -> list[uuid.UUID]:
    """Wards where our agents have reported for the election."""
    return list(db.scalars(
        select(PollingUnit.ward_id).join(Result, Result.polling_unit_id == PollingUnit.id)
        .where(Result.election_id == election.id, Result.current_version_id.is_not(None)).distinct()))


def _int(code: Any) -> int | None:
    try:
        return int(str(code).strip())
    except (TypeError, ValueError):
        return None


def match_wards(db: Session, election: Election, source: IrevSource, client: IrevClient,
                ward_ids: list[uuid.UUID], *, deadline: float | None = None) -> None:
    """Find IReV's ward for each of our wards not matched yet (by state, LGA
    and ward code). One request for the LGAs, one per LGA needed. Does not commit."""
    known = set(db.scalars(select(IrevWard.ward_id).where(IrevWard.election_id == election.id,
                                                         IrevWard.ward_id.in_(ward_ids))))
    missing = [w for w in ward_ids if w not in known]
    if not missing:
        return
    ours = db.execute(
        select(Ward.id, Ward.code, LGA.code, State.code).join(LGA, LGA.id == Ward.lga_id)
        .join(State, State.id == LGA.state_id).where(Ward.id.in_(missing))).all()
    body = client.json(f"/elections/{source.irev_election_id}/lga")
    lgas: dict[tuple[int | None, int | None], str] = {}
    for item in body.get("data") or []:
        lga, state = item.get("lga") or {}, item.get("state") or {}
        if lga.get("_id"):
            lgas[(_int(state.get("code")), _int(lga.get("code")))] = lga["_id"]
        if not source.irev_election_name and isinstance(item.get("election"), dict):
            e = item["election"]
            source.irev_election_name = " · ".join(str(x) for x in (e.get("full_name") or e.get("domain"),
                                                                    e.get("election_date"), e.get("state"))
                                                   if x)[:300] or None
    by_lga: dict[str | None, list[tuple]] = {}
    for ward_id, ward_code, lga_code, state_code in ours:
        by_lga.setdefault(lgas.get((_int(state_code), _int(lga_code))), []).append((ward_id, ward_code))
    for irev_lga, wards in by_lga.items():
        if deadline is not None and time.monotonic() > deadline:
            break  # the rest next cycle
        irev_wards: dict[int | None, str] = {}
        if irev_lga is not None:
            data = client.json(f"/elections/{source.irev_election_id}/lga/{irev_lga}").get("data") or {}
            for w in data.get("wards") or []:
                w = w.get("ward", w) if isinstance(w, dict) else {}
                if w.get("_id"):
                    irev_wards[_int(w.get("code"))] = w["_id"]
        for ward_id, ward_code in wards:
            db.add(IrevWard(election_id=election.id, ward_id=ward_id, irev_lga_id=irev_lga,
                            irev_ward_id=irev_wards.get(_int(ward_code))))
    db.flush()


def _when(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def check_ward(db: Session, storage, election: Election, source: IrevSource, client: IrevClient,
               row: IrevWard, report: CycleReport, *, test_data: bool,
               fetch_image: Callable[[PollingUnit], bool]) -> None:
    """Read one ward's list (one request). Every posted form is noted
    (irev_postings); the image is downloaded only where ``fetch_image`` says
    (watch states, units with an agent result) and only if new or changed.
    Commits."""
    from app.services.agents import find_pu

    body = client.json(f"/elections/{source.irev_election_id}/pus?ward={row.irev_ward_id}")
    for entry in body.get("data") or []:
        report.pus_listed += 1
        doc = entry.get("document") if isinstance(entry.get("document"), dict) else {}
        url = (doc.get("url") or "").strip()
        code = str(entry.get("pu_code") or (entry.get("polling_unit") or {}).get("pu_code") or "").replace("/", "-")
        pu = find_pu(db, code) if code else None
        if pu is None:
            report.not_our_pu += 1
            continue
        if not url:
            continue
        uploaded = _when(doc.get("updated_at"))
        _note_posting(db, election, pu, url, uploaded)
        if not fetch_image(pu):
            # INEC has it; its image waits until the unit is watched or an agent reports.
            report.images_not_fetched += 1
            continue
        if _fetch_document(db, storage, election, client, pu, url, uploaded, report, test_data=test_data):
            _fetched(db, election, pu, url)
    row.checked_at = _now()
    db.commit()


def _note_posting(db: Session, election: Election, pu: PollingUnit, url: str, uploaded: datetime | None) -> None:
    now = _now()
    db.execute(
        pg_insert(IrevPosting)
        .values(election_id=election.id, polling_unit_id=pu.id, source_url=url, inec_uploaded_at=uploaded,
                first_seen_at=now, last_seen_at=now)
        .on_conflict_do_update(index_elements=["election_id", "polling_unit_id"],
                               set_={"source_url": url, "inec_uploaded_at": uploaded, "last_seen_at": now})
    )


def _fetched(db: Session, election: Election, pu: PollingUnit, url: str) -> None:
    db.execute(update(IrevPosting).where(IrevPosting.election_id == election.id,
                                         IrevPosting.polling_unit_id == pu.id).values(fetched_url=url))


def _fetch_document(db: Session, storage, election: Election, client: IrevClient, pu: PollingUnit, url: str,
                    uploaded: datetime | None, report: CycleReport, *, test_data: bool) -> bool:
    """Download one form unless we already hold it (same address, not newer).
    True when we now hold that address's image (new, unchanged or the same bytes)."""
    have = db.scalar(select(IrevDocument).where(
        IrevDocument.election_id == election.id, IrevDocument.polling_unit_id == pu.id,
        IrevDocument.source_url == url).order_by(IrevDocument.found_at.desc()).limit(1))
    if have is not None and (uploaded is None or have.inec_uploaded_at is None
                             or have.inec_uploaded_at >= uploaded):
        report.documents_unchanged += 1
        return True
    started = time.monotonic()
    data = client.document(url)
    try:
        document, created = irev.add_document(
            db, storage, election=election, pu=pu, image=data, source_url=url,
            inec_uploaded_at=uploaded, is_test_data=test_data, refresh=True)
    except irev.IrevError as exc:
        report.error = f"{pu.full_code}: {exc.message}"
        return False
    if created:
        irev.queue_read(db, document, actor_id=None)
        report.documents_fetched += 1
        report.fetched_ms.append(round((time.monotonic() - started) * 1000))
    else:
        report.documents_unchanged += 1
    return True


# --- What to read, and when --------------------------------------------------------------------


def watch_states(election: Election) -> list[str]:
    """The election's watch states (INEC codes; default Plateau, "31")."""
    from app.services.elections import settings_of

    return list(settings_of(election).irev_watch_states)


def election_wards(db: Session, election: Election) -> dict[uuid.UUID, str]:
    """Every ward with a unit the election covers -> its state's code."""
    from app.services.results_national import polling_units_in

    return dict(db.execute(
        polling_units_in(election, None, {}).with_only_columns(PollingUnit.ward_id, State.code).distinct()).all())


@dataclass
class Plan:
    watch: list[uuid.UUID]  # watch-state wards due now, oldest first
    slow: list[uuid.UUID]  # this cycle's share of the other wards
    watch_total: int
    other_total: int


def plan(db: Session, election: Election, now: datetime) -> Plan:
    """This cycle's wards. Watch states: every ward not read in the last
    ``irev_fetch_every_minutes``. Every other ward: once per
    ``irev_slow_pass_minutes``, a share each cycle so the whole country comes
    round in that time; wards with agent results first, then the oldest."""
    every = timedelta(minutes=max(1, settings.irev_fetch_every_minutes))
    slow_every = timedelta(minutes=max(1, settings.irev_slow_pass_minutes))
    wards = election_wards(db, election)
    watched = set(watch_states(election))
    known = {w: (checked, irev_id) for w, checked, irev_id in db.execute(
        select(IrevWard.ward_id, IrevWard.checked_at, IrevWard.irev_ward_id)
        .where(IrevWard.election_id == election.id))}
    # A ward IReV does not list (matched, no id) is left alone.
    usable = {w: s for w, s in wards.items() if w not in known or known[w][1] is not None}
    oldest = datetime.min.replace(tzinfo=timezone.utc)

    def last(w):
        return (known.get(w) or (None,))[0] or oldest

    watch = sorted((w for w, s in usable.items() if s in watched and last(w) <= now - every), key=last)
    others = [w for w, s in usable.items() if s not in watched]
    share = math.ceil(len(others) * every / slow_every) if others else 0
    with_results = set(wards_with_results(db, election))
    slow = sorted((w for w in others if last(w) <= now - slow_every),
                  key=lambda w: (w not in with_results, last(w)))[:share]
    return Plan(watch, slow, sum(1 for s in wards.values() if s in watched), len(others))


def fetch_rule(db: Session, election: Election, ward_id: uuid.UUID, watched: set[str],
               *, everything: bool = False) -> Callable[[PollingUnit], bool]:
    """Whether to fetch a unit's image: every unit in a watch state, else
    only units with an agent result."""
    state = db.scalar(select(State.code).join(LGA, LGA.state_id == State.id).join(Ward, Ward.lga_id == LGA.id)
                      .where(Ward.id == ward_id))
    if everything or state in watched:
        return lambda pu: True
    reported = set(db.scalars(
        select(Result.polling_unit_id).join(PollingUnit, PollingUnit.id == Result.polling_unit_id)
        .where(Result.election_id == election.id, Result.current_version_id.is_not(None),
               PollingUnit.ward_id == ward_id)))
    return lambda pu: pu.id in reported


def pending_images(db: Session, election: Election, watched: set[str], *, ward_ids=None, limit: int = 500):
    """Forms INEC posted that we now want and do not hold yet (a unit got an
    agent result, or its state became a watch state): fetched straight from
    the address already seen, without reading the ward's list again."""
    reported = select(Result.id).where(Result.election_id == election.id,
                                       Result.polling_unit_id == IrevPosting.polling_unit_id,
                                       Result.current_version_id.is_not(None))
    wanted = exists(reported)
    if watched:
        wanted = or_(State.code.in_(sorted(watched)), wanted)
    q = (select(IrevPosting, PollingUnit).join(PollingUnit, PollingUnit.id == IrevPosting.polling_unit_id)
         .join(Ward, Ward.id == PollingUnit.ward_id).join(LGA, LGA.id == Ward.lga_id)
         .join(State, State.id == LGA.state_id)
         .where(IrevPosting.election_id == election.id,
                or_(IrevPosting.fetched_url.is_(None), IrevPosting.fetched_url != IrevPosting.source_url), wanted)
         .order_by(IrevPosting.first_seen_at).limit(limit))
    if ward_ids is not None:
        q = q.where(PollingUnit.ward_id.in_(ward_ids))
    return db.execute(q).all()


def stopped(source: IrevSource, now: datetime, *, need_enabled: bool = True) -> str | None:
    """Why nothing may be fetched now: off, the admin's pause, or IReV's
    block-pause. (A development test run fetches a mapping kept off.)"""
    if need_enabled and not source.enabled:
        return "Fetching is switched off for this election."
    if source.paused_by_admin:
        return "Paused by an admin."
    if source.paused_until is not None and source.paused_until > now:
        return f"Paused until {source.paused_until.isoformat()}: {source.pause_reason}"
    return None


def run_cycle(db: Session, storage, election: Election, *, client: IrevClient, test_data: bool = False,
              wards: list[uuid.UUID] | None = None, budget_seconds: float = CYCLE_BUDGET_SECONDS,
              now: datetime | None = None, every_image: bool = False) -> CycleReport:
    """One pass for the election, recorded on its IrevSource; commits.

    Scheduled (``wards`` None): the watch-state wards due, then forms already
    seen that we now want, then this cycle's share of the slow pass.
    ``wards`` ("Check INEC now", test runs): those wards, whether due or not.
    Stops at the budget, at a block (429, 403, a challenge page) and as soon
    as an admin pauses fetching. ``every_image`` (test runs only): every image."""
    report = CycleReport()
    started = time.monotonic()
    now = now or _now()
    source = db.get(IrevSource, election.id)
    if source is None:
        report.skipped = "This election is not mapped to an IReV election."
        return report
    if (why := stopped(source, now, need_enabled=False)) is not None:
        report.skipped = why
        return report
    source.last_attempt_at = now
    watched = set(watch_states(election))
    if wards is not None:
        report.mode = "check"
        first, then = list(dict.fromkeys(wards)), []
    else:
        p = plan(db, election, now)
        first, then = p.watch, p.slow
    report.watch_due, report.slow_due = len(first), len(then)

    def out_of_time() -> bool:
        return time.monotonic() - started > budget_seconds

    def paused_now() -> bool:
        db.refresh(source)
        if source.paused_by_admin:
            report.stopped_by_admin = True
        return source.paused_by_admin

    def read(ward_ids: list[uuid.UUID], rows: dict, slow: bool) -> bool:
        for i, wid in enumerate(ward_ids):
            if out_of_time() or paused_now():
                report.wards_left += len(ward_ids) - i
                return False
            row = rows.get(wid)
            if row is None:
                continue
            check_ward(db, storage, election, source, client, row, report, test_data=test_data,
                       fetch_image=fetch_rule(db, election, wid, watched, everything=every_image))
            report.wards_checked += 1
            if slow:
                report.slow_checked += 1
            else:
                report.watch_checked += 1
        return True

    try:
        match_wards(db, election, source, client, first + then, deadline=started + budget_seconds)
        db.commit()
        rows = {r.ward_id: r for r in db.scalars(
            select(IrevWard).where(IrevWard.election_id == election.id, IrevWard.ward_id.in_(first + then),
                                   IrevWard.irev_ward_id.is_not(None)))}
        going = read(first, rows, slow=False)
        if going:
            for posting, pu in pending_images(db, election, watched,
                                              ward_ids=first if wards is not None else None):
                if out_of_time() or paused_now():
                    going = False
                    break
                if _fetch_document(db, storage, election, client, pu, posting.source_url,
                                   posting.inec_uploaded_at, report, test_data=test_data):
                    _fetched(db, election, pu, posting.source_url)
                db.commit()
                report.pending_fetched += 1
        if going:
            read(then, rows, slow=True)
        else:
            report.wards_left += len(then)
    except Blocked as exc:
        db.rollback()
        report.blocked, report.retry_after = exc.reason, exc.retry_after
    except Unreachable as exc:
        db.rollback()
        report.error = str(exc)
    report.requests, report.bytes = client.requests, client.bytes
    report.seconds = time.monotonic() - started
    _record(db, election, report)
    return report


def _record(db: Session, election: Election, report: CycleReport) -> None:
    source = db.get(IrevSource, election.id)
    now = _now()
    source.last_cycle_ms = round(report.seconds * 1000)
    source.requests_made = report.requests
    source.wards_checked = report.wards_checked
    source.documents_fetched = report.documents_fetched
    with_result = select(Result.polling_unit_id).where(
        Result.election_id == election.id, Result.current_version_id.is_not(None))
    source.pus_with_result = db.scalar(select(func.count()).select_from(with_result.subquery())) or 0
    source.pus_published = db.scalar(
        select(func.count(func.distinct(IrevPosting.polling_unit_id))).where(
            IrevPosting.election_id == election.id, IrevPosting.polling_unit_id.in_(with_result))) or 0
    if report.blocked:
        pause = max(settings.irev_pause_minutes * 60, report.retry_after or 0, 0)
        source.reachable = True
        source.paused_until = now + timedelta(seconds=pause)
        source.pause_reason = report.blocked
        source.last_error, source.last_error_at = f"Stopped: {report.blocked}", now
        audit.record(db, "irev.fetch_paused", actor_id=None, entity_type="election", entity_id=election.id,
                     details={"reason": report.blocked, "paused_until": source.paused_until.isoformat()})
    elif report.error:
        source.reachable = report.requests > 0 and "no answer" not in report.error
        source.last_error, source.last_error_at = report.error, now
    else:
        source.reachable = True
        source.last_success_at = now
        source.paused_until = source.pause_reason = None
    db.commit()


# --- The admin's pause switch --------------------------------------------------------------------


def set_admin_pause(db: Session, election: Election, paused: bool, *, note: str | None,
                    actor_id: uuid.UUID, ip: str | None = None) -> IrevSource:
    """Pause or resume all fetching for the election (separate from IReV's
    own block-pause, which only time lifts). Audited. Does not commit."""
    source = db.scalar(select(IrevSource).where(IrevSource.election_id == election.id).with_for_update())
    if source is None:
        raise IrevFetchError("Set the IReV election first.", 409)
    if source.paused_by_admin == paused:
        return source
    source.paused_by_admin = paused
    source.admin_paused_at = _now() if paused else None
    source.admin_paused_by_id = actor_id if paused else None
    source.admin_pause_note = ((note or "").strip()[:500] or None) if paused else None
    audit.record(db, "irev.fetch_admin_paused" if paused else "irev.fetch_admin_resumed", actor_id=actor_id,
                 entity_type="election", entity_id=election.id, ip=ip,
                 details={"note": source.admin_pause_note, "election": election.name})
    db.flush()
    return source


# --- The job and its schedule ------------------------------------------------------------------


def _client() -> IrevClient:
    return IrevClient()


def fetch_job(db: Session, payload: dict[str, Any], ctx: Any) -> None:
    """Job irev.fetch: one pass for one mapped election. Never raises for a
    block or an unreachable site (that is recorded; the next cycle comes on
    schedule), so the job is not retried at the site's expense.

    ``wards`` (a "Check INEC now" press for a state, a polling unit, or a
    coordinator's area): only these wards. Otherwise the scheduled cycle."""
    try:
        election_id = uuid.UUID(str(payload["election_id"]))
        wards = [uuid.UUID(str(w)) for w in payload["wards"]] if payload.get("wards") is not None else None
    except (KeyError, ValueError, TypeError):
        raise jobs.PermanentJobError("The job has no valid election_id or wards.") from None
    election = db.get(Election, election_id)
    source = db.get(IrevSource, election_id)
    if election is None or source is None or election.archived_at is not None \
            or stopped(source, _now()) is not None:
        return
    client = _client()
    try:
        run_cycle(db, ctx.storage, election, client=client, wards=wards)
    finally:
        client.close()


def cycle_key(election_id: uuid.UUID, now: datetime) -> str:
    every = max(1, settings.irev_fetch_every_minutes) * 60
    return f"{FETCH}:{election_id}:{int(now.timestamp()) // every}"


def schedule_due(db: Session, now: datetime | None = None) -> int:
    """Queue this period's cycle for every mapping that may fetch (once,
    however many workers ask). The caller commits."""
    now = now or _now()
    count = 0
    for source in db.scalars(
            select(IrevSource).join(Election, Election.id == IrevSource.election_id)
            .where(Election.archived_at.is_(None))):
        if stopped(source, now) is not None:
            continue
        jobs.enqueue(db, FETCH, {"election_id": str(source.election_id), "mode": "cycle"},
                     dedupe_key=cycle_key(source.election_id, now), max_attempts=1)
        count += 1
    return count


HANDLERS = {FETCH: fetch_job}


# --- A test run against a past election (development only) ----------------------------------------


def test_run(db: Session, storage, election: Election, irev_election_id: str, *, client: IrevClient,
             max_wards: int = 3, lga_code: str | None = None) -> CycleReport:
    """Fetch a few wards of a past IReV election into one of our elections,
    everything marked test data. Our agents' results are never touched. The
    mapping is kept disabled, so the worker never fetches it on its own.
    Refused outside development (no test IReV data on staging or production)."""
    if settings.environment in ("production", "demo"):
        raise IrevFetchError("Test IReV runs are for development only, never on staging or production.", 403)
    source = set_source(db, election, irev_election_id, enabled=False, actor_id=None)
    db.commit()
    try:
        body = client.json(f"/elections/{source.irev_election_id}/lga")
    except (Blocked, Unreachable) as exc:
        raise IrevFetchError(f"IReV did not list the LGAs: {getattr(exc, 'reason', exc)}", 503) from None
    lgas = sorted({(_int((i.get("state") or {}).get("code")), _int((i.get("lga") or {}).get("code")))
                   for i in body.get("data") or [] if i.get("lga")}, key=lambda x: (x[0] or 0, x[1] or 0))
    if lga_code is not None:
        lgas = [x for x in lgas if x[1] == _int(lga_code)]
    if not lgas:
        raise IrevFetchError("IReV lists no such LGA for this election.")
    state_code, lga = lgas[0]
    rows = db.execute(select(Ward.id, Ward.code, LGA.code, State.code).join(LGA, LGA.id == Ward.lga_id)
                      .join(State, State.id == LGA.state_id)).all()
    ours = sorted((_int(w_code) or 0, w_id) for w_id, w_code, l_code, s_code in rows
                  if _int(s_code) == state_code and _int(l_code) == lga)
    wards = [w_id for _, w_id in ours[:max(1, max_wards)]]
    if not wards:
        raise IrevFetchError(f"We have no wards for IReV's state {state_code}, LGA {lga}.")
    return run_cycle(db, storage, election, client=client, test_data=True, wards=wards, budget_seconds=3600,
                     every_image=True)
