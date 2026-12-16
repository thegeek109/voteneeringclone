"""A test election filled with synthetic data, for running the whole system
end to end on a local database. LOCAL DATABASES ONLY: refuses any database
that is not on this computer (127.0.0.1 / localhost) and any production
environment.

    uv run python -m app.cli seed-test-election [--date YYYY-MM-DD] [--actor-email ...]

What it makes (running it again adds only what is missing):
  - a test day "TEST Rehearsal" (today by default, open now, voting closed an
    hour ago so the screens show results), never current;
  - "TEST Presidential", limited to Plateau;
  - 80 synthetic agents "TEST Agent 001" … "TEST Agent 080" with numbers
    +234 700 000 0001 … 0080 (not a mobile range; never sent an SMS), no
    PINs, on 80 polling units in four LGAs (Jos North, Jos South, Mikang,
    Barkin Ladi), from INEC's list as imported;
  - check-ins (most on time, some late, some missing) and status taps;
  - 60 results through the real services (photo registered, stored,
    confirmed, then the result): mostly clean, four whose arithmetic fails,
    one over-voting, one identical pair, one corrected, two misread by the
    seed's OCR; 20 polling units never send;
  - a load-irev file for 20 of the units (matches, differences, one leader
    change, one unclear line), loaded as test data;
  - the agent file for Setup > Agent lists (apps/api/data/, git-ignored).

The polling units come from the national CSV shipped with the API
(seed/national/polling-units.csv), so the agent file uploads on staging too.
"""

from __future__ import annotations

import csv
import hashlib
import json
import random
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import API_ROOT, settings
from app.models.auth import User, UserRole
from app.models.election import Election, ElectionDay, ElectionType
from app.models.geography import State
from app.models.results import Result, ResultVersion
from app.services import agents as agent_service
from app.services import checkins as checkin_service
from app.services import election_days as days
from app.services import photos as photo_service
from app.services import results as result_service
from app.services.ec8a import OTHERS_CODE
from app.services.elections import lagos_today
from app.services.ocr import FakeOcrProvider

NATIONAL_CSV = API_ROOT / "seed" / "national" / "polling-units.csv"
SAMPLE_JPEG = API_ROOT / "tests" / "sample-data" / "tiny-sheet.jpg"
SAMPLE_ELECTION = API_ROOT / "tests" / "sample-data" / "test-election.json"
DATA_DIR = API_ROOT / "data"
AGENTS_FILE = DATA_DIR / "test-election-agents.csv"
IREV_DIR = DATA_DIR / "test-election-irev"
LAGOS = timezone(timedelta(hours=1), "WAT")
# Fixed namespace: ids and idempotency keys are the same on every run.
NS = uuid.UUID("7a51e0c2-9d3b-4f6e-8c21-5e0d9b3a7f44")

DAY_NAME = "TEST Rehearsal"
ELECTION_NAME = "TEST Presidential (Plateau)"
STATE = "PLATEAU"
LGAS = ("JOS NORTH", "JOS SOUTH", "MIKANG", "BARIKIN LADI")
PER_LGA = 20
AGENT_COUNT = len(LGAS) * PER_LGA
PHONE_FORMAT = "+234700000{:04d}"  # +234 700 000 0001 …
NOTE = "TEST: synthetic agent, not a real person. Never call or text."
SHARES = {"PDP": 0.42, "APC": 0.35, "ADC": 0.08, "LP": 0.07, "NDC": 0.03, OTHERS_CODE: 0.05}

# Which of the 80 polling units do what (index in the list).
NEVER_SENT = {i for i in range(AGENT_COUNT) if i % 4 == 3}  # 20 never send
ARITHMETIC = {1, 9, 22, 41}  # party figures do not add up to total valid votes
OVER_VOTING = 5  # accredited above the register
IDENTICAL = (12, 13)  # the same figures on two sheets in one ward
CORRECTED = 6  # the agent sends a correction (version 2)
MISREAD = {17, 30}  # the seed's OCR reads APC 3 higher: flagged for a person
NOT_ARRIVED = {i for i in range(AGENT_COUNT) if i % 9 == 4}  # never checked in
IREV_UNITS = [i for i in range(AGENT_COUNT) if i not in NEVER_SENT][:20]
IREV_DIFFERS = {IREV_UNITS[3], IREV_UNITS[8], IREV_UNITS[14]}
IREV_LEADER = IREV_UNITS[11]
IREV_UNCLEAR = IREV_UNITS[17]


class SeedRefused(Exception):
    pass


def key(*parts: object) -> uuid.UUID:
    return uuid.uuid5(NS, "/".join(str(p) for p in parts))


def refuse_unless_local(database_url: str | None = None, environment: str | None = None) -> None:
    """Only a database on this computer, never production."""
    env = (environment if environment is not None else settings.environment).lower()
    if env == "production":
        raise SeedRefused("Refusing: ENVIRONMENT is production. The test-election seed runs on a local database only.")
    host = make_url(database_url or settings.database_url).host
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise SeedRefused(f"Refusing: the database is not on this computer ({host!r}). "
                          "The test-election seed runs on a local database only.")


@dataclass(frozen=True)
class Unit:
    index: int
    lga: str
    ward: str
    code: str
    name: str

    @property
    def agent_name(self) -> str:
        return f"TEST Agent {self.index + 1:03d}"

    @property
    def phone(self) -> str:
        return PHONE_FORMAT.format(self.index + 1)


def units(csv_path: Path = NATIONAL_CSV) -> list[Unit]:
    """The first 20 polling units (by code) of each of the four LGAs, from
    INEC's list as shipped with the API."""
    by_lga: dict[str, list[tuple[str, str, str]]] = {lga: [] for lga in LGAS}
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if row["STATE"].strip().upper() == STATE and row["LGA"].strip().upper() in by_lga:
                by_lga[row["LGA"].strip().upper()].append((row["Delim"].strip(), row["Ward"].strip(), row["PU"].strip()))
    out: list[Unit] = []
    for lga in LGAS:
        rows = sorted(by_lga[lga])[:PER_LGA]
        if len(rows) < PER_LGA:
            raise SeedRefused(f"{lga} has only {len(rows)} polling units in {csv_path.name}.")
        for code, ward, name in rows:
            out.append(Unit(len(out), lga, ward, code, name))
    return out


def write_agents_file(path: Path = AGENTS_FILE, csv_path: Path = NATIONAL_CSV) -> Path:
    """The synthetic agent list for Setup > Agent lists: name, phone, PU code,
    notes. Clearly labelled; numbers in the +234 700 000 00xx block."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["name", "phone", "pu_code", "notes"])
        for u in units(csv_path):
            w.writerow([u.agent_name, u.phone, u.code, NOTE])
    return path


# --- Figures --------------------------------------------------------------------------------------


def figures(registered: int, rnd: random.Random) -> tuple[dict, dict]:
    """A sheet whose arithmetic holds: used = spoiled + rejected + valid;
    issued = used + unused; used <= accredited <= register."""
    target = int(registered * rnd.uniform(0.35, 0.65))
    rejected, spoiled = rnd.randint(2, 9), rnd.randint(0, 5)
    parties = {code: int(target * share * rnd.uniform(0.75, 1.25)) for code, share in SHARES.items()}
    valid = sum(parties.values())
    used = spoiled + rejected + valid
    accredited = min(registered, used + rnd.randint(0, 8))
    fields = {"registered": registered, "accredited": accredited, "issued": registered,
              "unused": registered - used, "spoiled": spoiled, "rejected": rejected, "valid": valid, "used": used}
    return fields, parties


def unique_jpeg(label: str) -> bytes:
    """The sample sheet with a comment naming the unit, so each photo has its
    own SHA-256 and the seed's OCR knows whose figures to read back."""
    data = SAMPLE_JPEG.read_bytes()
    text = f"TEST seed photo {label}".encode()
    return data[:2] + b"\xff\xfe" + (len(text) + 2).to_bytes(2, "big") + text + data[2:]


SENT: dict[str, tuple[dict, dict]] = {}


class SeedOcr:
    """Reads back what the agent sent for the photo's polling unit; misreads
    APC (+3) on a few, as a real model sometimes does."""

    model = "fake-test-election-seed"
    model_version = "1"

    def __init__(self, misread_codes: set[str]):
        self.misread = misread_codes

    def read(self, image: bytes, *, ballot):
        m = re.search(rb"TEST seed photo ([0-9]{2}-[0-9]{2}-[0-9]{2}-[0-9]{3})", image)
        code = m.group(1).decode() if m else None
        if code not in SENT:
            return FakeOcrProvider().read(image, ballot=ballot)
        fields, parties = SENT[code]
        read: dict[str, int] = {}
        first_other = True
        for party in ballot:
            if party in parties and party != OTHERS_CODE:
                read[party] = parties[party]
            else:
                read[party] = parties.get(OTHERS_CODE, 0) if first_other else 0
                first_other = False
        if code in self.misread:
            read["APC"] = read.get("APC", 0) + 3
        return FakeOcrProvider({"fields": fields, "parties": read}).read(image, ballot=ballot)


# --- The seed -------------------------------------------------------------------------------------


@dataclass
class SeedReport:
    day: str = ""
    election: str = ""
    election_id: str = ""
    made: dict[str, int] = field(default_factory=lambda: {
        "agents": 0, "assignments": 0, "check_ins": 0, "status_taps": 0, "results": 0, "corrections": 0})
    jobs_run: int = 0
    irev: str = ""
    agents_file: str = ""


def _party_list() -> list[tuple[str, str]]:
    raw = json.loads(SAMPLE_ELECTION.read_text(encoding="utf-8"))
    return [(p["code"], p["name"]) for p in raw["parties"]]


def _day_and_election(db: Session, actor: User, when: date, now: datetime) -> tuple[ElectionDay, Election]:
    day = db.scalar(select(ElectionDay).where(ElectionDay.is_test.is_(True), ElectionDay.day_date == when,
                                              ElectionDay.name == DAY_NAME))
    if day is None:
        today = when == lagos_today(now)
        starts = now - timedelta(hours=8) if today else None
        late = now - timedelta(hours=6) if today else None
        day = days.create_day(db, name=DAY_NAME, day_date=when, starts_at=starts, late_at=late, is_test=True,
                              actor_id=actor.id)
        days.set_day_parties(db, day, _party_list(), actor_id=actor.id)
        db.commit()
    election = next((e for e in day.elections if e.election_type == ElectionType.PRESIDENTIAL), None)
    if election is None:
        plateau = db.scalar(select(State).where(State.name.ilike(STATE)))
        if plateau is None:
            raise SeedRefused("Plateau is not in this database. Import the national areas first: "
                              "uv run python -m app.cli import-national --file seed/national/polling-units.csv")
        election = days.add_election(db, day, ElectionType.PRESIDENTIAL, name=ELECTION_NAME, states=[plateau],
                                     actor_id=actor.id)
        # Voting closed an hour ago: the room shows results, not arrivals.
        election.settings = {**(election.settings or {}),
                             "voting_closes_at": (now - timedelta(hours=1)).isoformat()}
        db.commit()
    return day, election


def seed(db: Session, *, when: date | None = None, actor_email: str = "staging.check@example.org",
         storage=None, now: datetime | None = None, write_files: bool = True) -> SeedReport:
    from app.services.photo_jobs import JobContext
    from app.services.storage import get_storage
    from app.worker import Worker

    refuse_unless_local()
    now = now or datetime.now(timezone.utc)
    when = when or lagos_today(now)
    storage = storage or get_storage()
    actor = db.scalar(select(User).where(User.email == actor_email))
    if actor is None or actor.role not in (UserRole.ADMIN, UserRole.SUPER_ADMIN):
        raise SeedRefused(f"No admin account {actor_email!r} in this database. Create it first.")
    rnd = random.Random(2027)
    report = SeedReport()
    day, election = _day_and_election(db, actor, when, now)
    report.day, report.election, report.election_id = days.day_label(day), election.name, str(election.id)
    plan = units()
    missing = [u.code for u in plan if agent_service.find_pu(db, u.code) is None]
    if missing:
        raise SeedRefused(f"{len(missing)} of the {len(plan)} polling units are not in this database "
                          f"(e.g. {missing[0]}). Import the national areas first.")

    window_start = day.starts_at
    registered = {u.code: rnd.randrange(450, 1250, 5) for u in plan}
    for u in plan:
        pu = agent_service.find_pu(db, u.code)
        agent = db.scalar(select(User).where(User.phone == u.phone))
        if agent is None:
            agent = agent_service.create_agent(db, full_name=u.agent_name, phone=u.phone, actor_id=actor.id)
            report.made["agents"] += 1
        if agent_service.active_assignment_for_agent(db, agent.id, election) is None:
            agent_service.assign(db, agent, pu, elections=[election], actor_id=actor.id, notes=NOTE,
                                 source="seed-test-election")
            report.made["assignments"] += 1
        db.commit()

        # Arrival: most on time, every seventh late, some never.
        if u.index not in NOT_ARRIVED:
            minutes = rnd.randint(130, 170) if u.index % 7 == 2 else rnd.randint(5, 110)
            at = window_start + timedelta(minutes=minutes)
            _, created = checkin_service.check_in(
                db, agent, election,
                checkin_service.Arrival(idempotency_key=key("checkin", u.code), pu_code=u.code, client_at=at,
                                        latitude=None, longitude=None, gps_accuracy_m=None),
                ip=None, now=at + timedelta(seconds=20))
            report.made["check_ins"] += int(created)
            for n, kind in enumerate(checkin_service.StatusKind):
                if u.index % 5 == 1 and n == 1:
                    continue  # a few never tap "Voting started"
                tap_at = at + timedelta(minutes=20 + 10 * n)
                _, created = checkin_service.status_tap(
                    db, agent, election,
                    checkin_service.StatusTap(idempotency_key=key("tap", u.code, kind.value), pu_code=u.code,
                                              kind=kind, client_at=tap_at),
                    ip=None, now=tap_at + timedelta(seconds=20))
                report.made["status_taps"] += int(created)

        if u.index in NEVER_SENT:
            continue
        fields, parties = figures(registered[u.code], rnd)
        if u.index == IDENTICAL[1]:
            fields, parties = (dict(x) for x in SENT[plan[IDENTICAL[0]].code])
        if u.index in ARITHMETIC:
            fields = dict(fields, valid=fields["valid"] + 15)  # the party figures no longer add up
        if u.index == OVER_VOTING:
            fields = dict(fields, accredited=fields["registered"] + 23)  # accredited above the register
        SENT[u.code] = (fields, parties)
        existing = db.scalar(select(Result).where(Result.election_id == election.id,
                                                  Result.polling_unit_id == pu.id))
        if existing is not None:
            # Run again: what was sent (a correction included) is what counts.
            current = db.get(ResultVersion, existing.current_version_id)
            SENT[u.code] = (dict(current.figures["fields"]), dict(current.figures["parties"]))
            continue
        sent_at = datetime.now(timezone.utc)
        data = unique_jpeg(u.code)
        reg = photo_service.register_photo(
            db, agent, election,
            photo_service.PhotoRegistration(
                client_id=key("photo", u.code), pu_code=u.code, sha256=hashlib.sha256(data).hexdigest(),
                size=len(data), content_type="image/jpeg", captured_at=sent_at - timedelta(seconds=40)),
            storage, ip=None)
        db.commit()
        if reg.upload is not None:
            token = parse_qs(urlparse(reg.upload.url).query)["token"][0]
            storage.accept_upload(storage.verify(token, "put"), "image/jpeg", data)
            photo_service.confirm_uploaded(db, agent, reg.photo.id, storage, ip=None)
            db.commit()
        sn = f"{7300 + u.index:04d}" if u.index != IDENTICAL[1] else f"{7300 + IDENTICAL[0]:04d}"
        done = result_service.submit(
            db, agent, election,
            result_service.Submission(idempotency_key=key("result", u.code), fields=fields, parties=parties,
                                      submitted_at=sent_at - timedelta(seconds=10), pu_code=u.code, sn=sn,
                                      photo_id=reg.photo.id),
            ip=None)
        report.made["results"] += 1
        if u.index == CORRECTED:  # the agent misread APC and corrects it
            parties2 = dict(parties, APC=parties["APC"] + 6)
            fields2 = dict(fields, valid=fields["valid"] + 6, used=fields["used"] + 6,
                           accredited=min(fields["registered"], max(fields["accredited"], fields["used"] + 6)),
                           unused=fields["unused"] - 6)
            result_service.correct(
                db, agent, election, done.version.result_id,
                result_service.Submission(idempotency_key=key("correction", u.code), fields=fields2,
                                          parties=parties2, submitted_at=sent_at, sn=sn, photo_id=reg.photo.id,
                                          reason="TEST: APC figure misread, corrected from the sheet."),
                ip=None)
            SENT[u.code] = (fields2, parties2)
            report.made["corrections"] += 1

    # Verify the photos, read them, re-check the results: the real job handlers.
    ocr = SeedOcr({plan[i].code for i in MISREAD})
    report.jobs_run = Worker(context=JobContext(storage=storage, ocr=ocr)).drain()

    if write_files:
        report.agents_file = str(write_agents_file())
        irev_file = write_irev_file(election, plan)
        from app.services import irev

        summary = irev.load_file(db, storage, json.loads(irev_file.read_text(encoding="utf-8")),
                                 base_dir=irev_file.parent, dry_run=False)
        report.jobs_run += Worker(context=JobContext(storage=storage, ocr=ocr)).drain()
        report.irev = (f"{irev_file}: {summary.documents_added} image(s) stored, "
                       f"{summary.readings_added} reading(s), marked as test data")
    return report


def write_irev_file(election: Election, plan: list[Unit]) -> Path:
    """A load-irev file for 20 units: most match the agent, three differ by a
    few votes, one has the leader changed, one has an unclear line."""
    images = IREV_DIR / "images"
    images.mkdir(parents=True, exist_ok=True)
    out = []
    for i in IREV_UNITS:
        u = plan[i]
        fields, parties = (dict(x) for x in SENT[u.code])
        (images / f"{u.code}.jpg").write_bytes(unique_jpeg(f"irev-{u.code}"))
        unsure: list[str] = []
        if i in IREV_DIFFERS:
            parties["APC"] += 4
            fields["valid"] += 4
            fields["used"] += 4
        elif i == IREV_LEADER:
            parties["PDP"], parties["APC"] = parties["APC"], parties["PDP"]
        elif i == IREV_UNCLEAR:
            unsure = ["party:APC"]
        out.append({
            "pu_code": u.code, "image": f"images/{u.code}.jpg",
            "source_url": "https://irev.inec.gov.ng/ (TEST data, not from INEC)",
            "reading": {"fields": fields, "parties": parties, "table_total": fields["valid"],
                        "sn": f"{7300 + i:04d}", "unsure": unsure},
        })
    path = IREV_DIR / "irev.json"
    path.write_text(json.dumps({
        "_about": "TEST DATA for the test election only. Synthetic IReV readings; not from INEC.",
        "election_id": str(election.id), "units": out}, indent=2), encoding="utf-8")
    return path
