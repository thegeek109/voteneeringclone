"""Election configuration: party list, tracked parties, thresholds.

An election is loaded from a JSON file (see tests/sample-data/test-election.json)
with ``python -m app.cli load-election --file ...``. Loading the same file again
(same name and date) updates it. One election at a time is "current": the one
agents submit results to.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy import case, func, select, update
from sqlalchemy.orm import Session, selectinload

from app.models.election import (
    Election,
    ElectionParty,
    ElectionPartyStatus,
    ElectionStatus,
    ElectionType,
    PoliticalParty,
)
from app.services import audit
from app.services.ec8a import OTHERS_CODE


class ElectionSettings(BaseModel):
    """Per-election options. Missing keys take these defaults."""

    model_config = ConfigDict(extra="forbid")

    # Red flag: accredited ÷ register above this, or below the low threshold.
    turnout_high_pct: int = Field(90, ge=1, le=100)
    turnout_low_pct: int = Field(10, ge=0, le=99)
    # Red flag: one party above this share of total valid votes.
    lopsided_pct: int = Field(95, ge=50, le=100)
    # How long the agent waits for OCR before typing the figures by hand.
    ocr_wait_seconds: int = Field(20, ge=5, le=120)
    # Allow a result with no photo (always Flagged "No photo").
    allow_no_photo: bool = False
    # The largest photo accepted. The camera's original bytes are stored
    # unchanged; only a photo over this size is shrunk on the phone, to
    # photo_max_long_edge_px, and recorded as shrunk (fallback not built yet).
    photo_max_long_edge_px: int = Field(4000, ge=1000, le=8000)
    photo_max_bytes: int = Field(20_000_000, ge=1_000_000, le=30_000_000)
    # Words the sheet's printed title must contain, e.g. ["GOVERNORSHIP"].
    # Empty means the title is not checked.
    sheet_title_keywords: list[str] = Field(default_factory=list)
    # Agent check-in (spec 8.1). Empty means the default on election day,
    # Africa/Lagos time: opens 05:00, "not arrived" list from 09:00. Set an
    # exact time (with its offset) to override, e.g. for a rehearsal.
    checkin_opens_at: AwareDatetime | None = None
    checkin_late_at: AwareDatetime | None = None
    # A check-in further than this from the PU location gets a note for
    # staff. Information only; nothing is refused.
    checkin_far_m: int = Field(500, ge=50, le=50_000)
    # Results and corrections received after this are still stored, with a
    # "sent after the deadline" finding for a person. Photos are accepted at
    # any time after the election date (an agent sends once they reach a
    # network). Empty means 23:59 Africa/Lagos on the day after the election.
    submissions_close_at: AwareDatetime | None = None
    # When voting closes (the Overview turns from arrivals to results). Empty
    # means 14:30 Africa/Lagos on the election date.
    voting_closes_at: AwareDatetime | None = None
    # Photos one agent may register for one PU in one election (retakes).
    photo_max_per_pu: int = Field(20, ge=1, le=200)
    # IReV: states (INEC codes, "31" Plateau) whose wards are read every few
    # minutes, with every unit's image fetched. All other states are read in
    # the slow pass, and only units with an agent result get their image.
    irev_watch_states: list[str] = Field(default_factory=lambda: ["31"], max_length=37)
    # "Our party" for this election (a tracked party's code, e.g. "PDP"): the
    # executive pages show its lead over the strongest other party. Empty:
    # CLIENT_PARTY; neither: party figures with no lead line.
    our_party: str | None = Field(None, max_length=20)

    @field_validator("our_party")
    @classmethod
    def _our_party(cls, value: str | None) -> str | None:
        value = (value or "").strip().upper()
        return value or None

    @field_validator("irev_watch_states")
    @classmethod
    def _watch_states(cls, value: list[str]) -> list[str]:
        codes = []
        for raw in value:
            code = str(raw).strip().zfill(2)
            if not code.isdigit() or not 1 <= int(code) <= 37:
                raise ValueError(f"{raw!r} is not a state code (01 to 37; Plateau is 31).")
            if code not in codes:
                codes.append(code)
        return codes

    @field_validator("sheet_title_keywords")
    @classmethod
    def _keywords(cls, value: list[str]) -> list[str]:
        cleaned = [" ".join(word.split()).upper() for word in value]
        if any(not word for word in cleaned):
            raise ValueError("sheet title keywords must not be empty")
        return cleaned

    @model_validator(mode="after")
    def _turnout(self) -> "ElectionSettings":
        if self.turnout_low_pct >= self.turnout_high_pct:
            raise ValueError("turnout_low_pct must be below turnout_high_pct")
        if (
            self.checkin_opens_at is not None
            and self.checkin_late_at is not None
            and self.checkin_opens_at >= self.checkin_late_at
        ):
            raise ValueError("checkin_opens_at must be before checkin_late_at")
        return self


class PartyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=200)

    @field_validator("code")
    @classmethod
    def _code(cls, value: str) -> str:
        value = value.strip().upper()
        if not value:
            raise ValueError("party code is empty")
        if value == OTHERS_CODE:
            raise ValueError(f"{OTHERS_CODE} is reserved for the combined figure")
        return value

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("party name is empty")
        return value


class ElectionFile(BaseModel):
    """The JSON file read by ``load-election``."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    election_type: ElectionType
    election_date: date
    status: ElectionStatus = ElectionStatus.SCHEDULED
    description: str | None = None
    make_current: bool = False
    # Optional: the election day it belongs to (by name, on election_date).
    # The day is created if missing (check-in 07:00, late 09:00, results
    # close next day 12:00 Lagos), the election's areas come from its type,
    # and the day's window replaces the check-in and close settings.
    election_day: str | None = Field(None, max_length=200)
    # In ballot order: the order of the rows on Form EC8A.
    parties: list[PartyIn] = Field(min_length=2)
    # Codes captured individually; the rest become "All other parties".
    tracked: list[str] = Field(min_length=1)
    settings: ElectionSettings = Field(default_factory=ElectionSettings)

    @field_validator("election_type", mode="before")
    @classmethod
    def _election_type(cls, value):
        aliases = {
            "presidential": ElectionType.PRESIDENTIAL,
            "senate": ElectionType.SENATORIAL,
            "house_of_reps": ElectionType.HOUSE_OF_REPRESENTATIVES,
            "governorship": ElectionType.GUBERNATORIAL,
            "state_assembly": ElectionType.STATE_ASSEMBLY,
        }
        if isinstance(value, str) and value.lower() in aliases:
            return aliases[value.lower()]
        return value

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("name is empty")
        return value

    @field_validator("tracked")
    @classmethod
    def _tracked(cls, value: list[str]) -> list[str]:
        return [code.strip().upper() for code in value]

    @model_validator(mode="after")
    def _consistent(self) -> "ElectionFile":
        codes = [p.code for p in self.parties]
        duplicates = sorted({c for c in codes if codes.count(c) > 1})
        if duplicates:
            raise ValueError(f"party codes appear twice: {', '.join(duplicates)}")
        if len(set(self.tracked)) != len(self.tracked):
            raise ValueError("a tracked party is listed twice")
        missing = [c for c in self.tracked if c not in codes]
        if missing:
            raise ValueError(
                f"tracked parties not in the party list: {', '.join(missing)}"
            )
        if len(self.tracked) == len(codes):
            raise ValueError(
                "every party is tracked; leave at least one for 'All other parties'"
            )
        if self.settings.our_party and self.settings.our_party not in self.tracked:
            raise ValueError(f"our_party {self.settings.our_party} is not one of the tracked parties")
        return self


class ElectionFileError(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


ELECTION_TYPE_KEYS = {
    ElectionType.PRESIDENTIAL: "presidential",
    ElectionType.SENATORIAL: "senate",
    ElectionType.HOUSE_OF_REPRESENTATIVES: "house_of_reps",
    ElectionType.GUBERNATORIAL: "governorship",
    ElectionType.STATE_ASSEMBLY: "state_assembly",
}


def election_type_key(election: Election) -> str:
    return ELECTION_TYPE_KEYS.get(election.election_type, election.election_type.value.lower())


def parse_election_file(raw: dict[str, Any]) -> ElectionFile:
    try:
        return ElectionFile.model_validate(raw)
    except ValidationError as exc:
        problems = []
        for error in exc.errors():
            where = ".".join(str(part) for part in error["loc"])
            message = error["msg"].removeprefix("Value error, ")
            problems.append(f"{where}: {message}" if where else message)
        raise ElectionFileError(problems) from exc


@dataclass
class LoadResult:
    election_id: uuid.UUID
    created: bool
    dry_run: bool
    is_current: bool
    parties: int
    tracked: list[str]
    parties_added: list[str] = field(default_factory=list)
    parties_removed: list[str] = field(default_factory=list)


def load_election(
    db: Session,
    raw: dict[str, Any],
    *,
    actor_id: uuid.UUID | None,
    dry_run: bool = False,
) -> LoadResult:
    """Create or update an election from its file. A dry run changes nothing."""
    spec = parse_election_file(raw)

    election = db.scalar(
        select(Election)
        .where(
            func.lower(Election.name) == spec.name.lower(),
            Election.election_date == spec.election_date,
        )
        .options(selectinload(Election.election_parties).selectinload(ElectionParty.party))
    )
    created = election is None
    if election is None:
        election = Election(name=spec.name, election_date=spec.election_date)
        db.add(election)
    election.election_type = spec.election_type
    election.status = spec.status
    election.description = spec.description
    election.settings = spec.settings.model_dump(mode="json")
    db.flush()

    # Parties are shared between elections, keyed by code.
    codes = [p.code for p in spec.parties]
    known = {
        p.party_code: p
        for p in db.scalars(select(PoliticalParty).where(PoliticalParty.party_code.in_(codes)))
    }
    for p in spec.parties:
        party = known.get(p.code)
        if party is None:
            party = PoliticalParty(party_code=p.code, party_name=p.name, abbreviation=p.code)
            db.add(party)
            known[p.code] = party
        elif party.party_name != p.name:
            party.party_name = p.name
    db.flush()

    existing = {ep.party.party_code: ep for ep in election.election_parties}
    removed = [code for code in existing if code not in codes]
    for code in removed:
        election.election_parties.remove(existing.pop(code))
    # Move the remaining rows out of the way so new positions never clash.
    for ep in existing.values():
        ep.ballot_order += 1000
    db.flush()

    added = []
    for position, p in enumerate(spec.parties, start=1):
        ep = existing.get(p.code)
        if ep is None:
            ep = ElectionParty(party=known[p.code], ballot_order=position)
            election.election_parties.append(ep)
            added.append(p.code)
        ep.ballot_order = position
        ep.is_tracked = p.code in spec.tracked
        ep.status = ElectionPartyStatus.ACTIVE

    if spec.election_day:
        from app.models.election import ElectionConstituency, ElectionDay
        from app.services import election_days

        day = db.scalar(select(ElectionDay).where(func.lower(ElectionDay.name) == spec.election_day.strip().lower(),
                                                  ElectionDay.day_date == spec.election_date))
        if day is None:
            day = election_days.create_day(db, name=spec.election_day, day_date=spec.election_date, actor_id=actor_id)
        clash = db.scalar(select(Election.id).where(Election.election_day_id == day.id,
                                                    Election.election_type == spec.election_type,
                                                    Election.id != election.id))
        if clash is not None:
            db.rollback()
            raise ElectionFileError([f"election_day: {day.name} already has an election of this type"])
        election.election_day_id = day.id
        db.flush()
        if not db.scalar(select(ElectionConstituency.id).where(ElectionConstituency.election_id == election.id).limit(1)):
            election_days.create_areas(db, election)
        if not day.parties:
            from app.models.election import ElectionDayParty

            for order, p in enumerate(spec.parties, start=1):
                db.add(ElectionDayParty(election_day_id=day.id, party_id=known[p.code].id, ballot_order=order))
            db.flush()

    if spec.make_current and not election.is_current:
        db.execute(
            update(Election)
            .where(Election.id != election.id, Election.is_current.is_(True))
            .values(is_current=False)
        )
        db.flush()
        election.is_current = True
    db.flush()

    result = LoadResult(
        election_id=election.id,
        created=created,
        dry_run=dry_run,
        is_current=election.is_current,
        parties=len(codes),
        tracked=[c for c in codes if c in spec.tracked],
        parties_added=added if not created else [],
        parties_removed=removed,
    )
    audit.record(
        db,
        "election.loaded",
        actor_id=actor_id,
        entity_type="election",
        entity_id=election.id,
        details={
            "name": spec.name,
            "created": created,
            "parties": codes,
            "tracked": result.tracked,
            "is_current": election.is_current,
            "settings": election.settings,
        },
    )
    if dry_run:
        db.rollback()
    else:
        db.commit()
    return result


class ArchiveError(ValueError):
    pass


def archive_election(db: Session, election: Election, *, actor_id, ip: str | None = None) -> bool:
    """Hide the election from the room's pickers and give agents no forms for
    it; its results, photos, versions and audit stay. False if already
    archived. The current election cannot be archived. Audited."""
    from app.services import audit

    if election.is_current:
        raise ArchiveError("The current election can't be archived. Make another election day current first.")
    if election.archived_at is not None:
        return False
    election.archived_at = datetime.now(timezone.utc)
    election.archived_by_id = actor_id
    db.flush()
    # An archived election is never on the public live site.
    from app.services import live_site

    live_site.take_down_archived(db, election, actor_id=actor_id, ip=ip)
    audit.record(db, "election.archived", actor_id=actor_id, entity_type="election", entity_id=election.id, ip=ip,
                 details={"election": election.name, "date": election.election_date.isoformat()})
    return True


def unarchive_election(db: Session, election: Election, *, actor_id, ip: str | None = None) -> bool:
    """Put an archived election back. False if it was not archived. Audited."""
    from app.services import audit

    if election.archived_at is None:
        return False
    was = election.archived_at
    election.archived_at = None
    election.archived_by_id = None
    db.flush()
    audit.record(db, "election.unarchived", actor_id=actor_id, entity_type="election", entity_id=election.id, ip=ip,
                 details={"election": election.name, "archived_at": was.isoformat()})
    return True


def current_election(db: Session) -> Election | None:
    return db.scalar(
        select(Election)
        .where(Election.is_current.is_(True))
        .options(selectinload(Election.election_parties).selectinload(ElectionParty.party))
    )


def settings_of(election: Election) -> ElectionSettings:
    """Stored settings with defaults filled in for any key added later."""
    return ElectionSettings.model_validate(election.settings or {})


def tracked_codes(db: Session, election: Election) -> list[str]:
    """The election's tracked party codes, in ballot order."""
    return list(db.scalars(
        select(PoliticalParty.party_code)
        .join(ElectionParty, ElectionParty.party_id == PoliticalParty.id)
        .where(ElectionParty.election_id == election.id, ElectionParty.is_tracked.is_(True))
        .order_by(ElectionParty.ballot_order)))


def our_party(db: Session, election: Election) -> str | None:
    """The election's own "our party" setting, else CLIENT_PARTY; None when
    neither is set or the party is not one of the election's tracked parties."""
    from app.core.config import settings as app_settings

    tracked = tracked_codes(db, election)
    for code in (settings_of(election).our_party, app_settings.client_party):
        if code and code in tracked:
            return code
    return None


def set_our_party(db: Session, election: Election, code: str | None, *, actor_id: uuid.UUID,
                  ip: str | None = None) -> None:
    """Set (or clear, None) the election's "our party". It must be one of the
    election's tracked parties. Audited; commits."""
    code = (code or "").strip().upper() or None
    if code is not None and code not in tracked_codes(db, election):
        raise ValueError(f"{code} is not one of this election's tracked parties.")
    before = settings_of(election).our_party
    data = dict(election.settings or {})
    data["our_party"] = code
    election.settings = ElectionSettings.model_validate(data).model_dump(mode="json")
    audit.record(db, "election.our_party_changed", actor_id=actor_id, entity_type="election",
                 entity_id=election.id, ip=ip, details={"before": before, "after": code})
    db.commit()


# --- Local time (Nigeria) ------------------------------------------------------

def _lagos() -> timezone | ZoneInfo:
    try:
        return ZoneInfo("Africa/Lagos")
    except ZoneInfoNotFoundError:  # no time zone database on this machine
        # Nigeria is UTC+1 all year (no daylight saving).
        return timezone(timedelta(hours=1), "WAT")


LAGOS = _lagos()
CHECKIN_OPENS_DEFAULT = time(5, 0)
CHECKIN_LATE_DEFAULT = time(9, 0)


def lagos_today(now: datetime | None = None) -> date:
    """Today's date in Nigeria (Africa/Lagos).

    This is the agent's election day: the forms an agent sees and may send are
    the elections whose ``election_date`` is this date. The "current election"
    flag does not decide the day; it is the default election for staff
    screens, for /me/election without ?election=, for submissions that name no
    election, and for check-in when no election falls on today.
    """
    return (now or datetime.now(timezone.utc)).astimezone(LAGOS).date()


# Usual order of the forms on a day (and in lists): ballot papers are handed
# out in this order on INEC election days.
ELECTION_TYPE_ORDER = (
    ElectionType.PRESIDENTIAL,
    ElectionType.SENATORIAL,
    ElectionType.HOUSE_OF_REPRESENTATIVES,
    ElectionType.GUBERNATORIAL,
    ElectionType.STATE_ASSEMBLY,
)


def election_type_rank():
    """SQL expression for ordering by ELECTION_TYPE_ORDER (other types last)."""
    return case(
        {t: i for i, t in enumerate(ELECTION_TYPE_ORDER)},
        value=Election.election_type,
        else_=len(ELECTION_TYPE_ORDER),
    )


def elections_on(db: Session, day: date) -> list[Election]:
    """The elections held on ``day``, in the usual order."""
    return list(db.scalars(
        select(Election)
        .where(Election.election_date == day)
        .order_by(election_type_rank(), Election.name)
        .options(selectinload(Election.election_parties).selectinload(ElectionParty.party))
    ))


def todays_election(db: Session, now: datetime | None = None, *,
                    agent_id: uuid.UUID | None = None) -> Election | None:
    """The election held now: within an election day's window (check-in start
    to results close, across midnight), the current election if it is on that
    day, else the day's first; otherwise an older election (no day) held
    today (Lagos date). None when nothing is held now.

    Check-ins and status taps belong to it (one check-in covers every
    election of the day), and staff arrival screens default to it. With
    ``agent_id``: that agent's day when two days' windows overlap
    (``election_days.agent_active_day``).
    """
    from app.services import election_days

    day = election_days.agent_active_day(db, agent_id, now)
    current = current_election(db)
    if day is not None:
        if current is not None and current.election_day_id == day.id:
            return current
        listed = [e for e in election_days.day_elections(day) if e.archived_at is None]
        return listed[0] if listed else None
    today = lagos_today(now)
    if current is not None and current.election_day_id is None and current.election_date == today:
        return current
    todays = [e for e in elections_on(db, today) if e.election_day_id is None and e.archived_at is None]
    return todays[0] if todays else None


def agent_elections_now(db: Session, pu_id, now: datetime | None = None, *,
                        archived: bool = False, agent_id: uuid.UUID | None = None) -> list[Election]:
    """The forms an agent at this polling unit has now: the elections of the
    day whose window holds ``now`` that cover the polling unit; otherwise the
    older elections (no day) held today (Lagos date) that cover it. Archived
    elections give no forms (``archived=True`` lists only those, to say why).
    With ``agent_id``: that agent's day when two days' windows overlap."""
    from app.services import election_days

    keep = (lambda e: e.archived_at is not None) if archived else (lambda e: e.archived_at is None)
    day = election_days.agent_active_day(db, agent_id, now)
    if day is not None:
        return election_days.covering(db, [e for e in election_days.day_elections(day) if keep(e)], pu_id)
    return election_days.covering(
        db, [e for e in elections_on(db, lagos_today(now)) if e.election_day_id is None and keep(e)], pu_id)


def agent_day_election(db: Session, now: datetime | None = None, *,
                       agent_id: uuid.UUID | None = None) -> Election | None:
    """The election held now; otherwise the next election day's first
    election, then the current election, so the agent's phone can show when
    check-in opens. Pressing check-in still needs one held now."""
    from app.services import election_days

    held = todays_election(db, now, agent_id=agent_id)
    if held is not None:
        return held
    upcoming = election_days.next_day(db, now)
    if upcoming is not None and upcoming.elections:
        return election_days.day_elections(upcoming)[0]
    return current_election(db)


def submissions_close_at(election: Election) -> datetime:
    """After this, results and corrections are stored with a "sent after the
    deadline" finding. An election on a day: the day's results close.
    Otherwise default 23:59 Lagos on the day after the election."""
    if election.election_day is not None:
        return election.election_day.ends_at.astimezone(timezone.utc)
    s = settings_of(election)
    if s.submissions_close_at is not None:
        return s.submissions_close_at.astimezone(timezone.utc)
    return datetime.combine(
        election.election_date + timedelta(days=1), time(23, 59), LAGOS
    ).astimezone(timezone.utc)


def set_submissions_close_at(
    db: Session, election: Election, at: datetime | None, *, actor_id: uuid.UUID,
    ip: str | None = None,
) -> None:
    """Change the deadline (None: back to the default). Audited; commits.
    An election on a day follows the day's results close (set on the day)."""
    if election.election_day_id is not None:
        raise ValueError("This election follows its day's results close. Change it on the election day.")
    before = submissions_close_at(election)
    data = dict(election.settings or {})
    if at is None:
        data.pop("submissions_close_at", None)
    else:
        data["submissions_close_at"] = at.isoformat()
    election.settings = ElectionSettings.model_validate(data).model_dump(mode="json")
    audit.record(
        db, "election.submissions_close_changed", actor_id=actor_id, entity_type="election",
        entity_id=election.id, ip=ip,
        details={"before": before.isoformat(), "after": submissions_close_at(election).isoformat(),
                 "default": at is None},
    )
    db.commit()


def on_election_day(election: Election, at: time) -> datetime:
    """``at`` on the election date, Nigeria time, as UTC."""
    return datetime.combine(election.election_date, at, LAGOS).astimezone(timezone.utc)


def checkin_opens_at(election: Election) -> datetime:
    if election.election_day is not None:
        return election.election_day.starts_at.astimezone(timezone.utc)
    s = settings_of(election)
    if s.checkin_opens_at is not None:
        return s.checkin_opens_at.astimezone(timezone.utc)
    return on_election_day(election, CHECKIN_OPENS_DEFAULT)


def checkin_late_at(election: Election) -> datetime:
    if election.election_day is not None:
        return election.election_day.late_at.astimezone(timezone.utc)
    s = settings_of(election)
    if s.checkin_late_at is not None:
        return s.checkin_late_at.astimezone(timezone.utc)
    return on_election_day(election, CHECKIN_LATE_DEFAULT)


def lagos_text(at: datetime, *, with_date: bool = False) -> str:
    """A time for people to read, in Nigeria time: "07:42" or
    "07:42 on Saturday 6 February 2027"."""
    local = at.astimezone(LAGOS)
    clock = local.strftime("%H:%M")
    if not with_date:
        return clock
    return f"{clock} on {local.strftime('%A')} {local.day} {local.strftime('%B %Y')}"
