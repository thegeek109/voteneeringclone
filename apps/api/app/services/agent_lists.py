"""Agent lists, uploaded per election (one or more of a day's elections) and area.

An admin chooses the election day, ticks one or more of its elections, then
the area: a state, or for a single election its own kind of area too (Senate:
a senatorial district; House of Representatives: a federal constituency;
State House of Assembly: a state constituency). They upload a .xlsx or .csv
(name, phone, PU code; optional notes and "elections"). A background job reads
it and works out the review: new, unchanged, conflicts, problems. Nothing
touches assignments until the admin confirms; Confirm runs as a job too. Other
elections and areas are never touched, except that an agent who moves takes
their other elections of the day with them (below).

Each row covers the ticked elections, or the ones its "elections" column
names (within the ticked ones). The polling unit must be inside the area and
vote in each of the row's elections; otherwise the row is a problem.

Conflicts, each shown as "now" vs "in your file", with the election:

  pu_taken         the PU already has a different agent for that election:
                   Replace (that agent loses this PU's election, is never
                   deleted) or Cancel (keep them; that election of the row is
                   not applied). One per election.
  phone_elsewhere  the phone is already an agent at another PU that day (one
                   polling unit a day): Move here (they leave the other PU for
                   every election there and take those elections with them
                   where this PU votes in them and nobody else holds them) or
                   Cancel (the row is not applied).
  name_differs     the phone is registered with a different name:
                   Use the new name or Keep the current name (the row is
                   applied either way).

The same person on another day's list is not a conflict. Uploading the same
file again changes nothing (every row is "unchanged").

Coalition agents (three agent types): an optional "type" column says what a
row's person is: polling unit (the default, also when the column is absent),
"ward" (ward coalition agent) or "lga" (local government coalition agent).
A coalition row names a ward ("31-12-02") or LGA ("31-12") in an "area_code"
column (or in pu_code), inside the upload's area; it holds that area for the
day, for every ticked election with that level. Its conflicts:
  area_taken      the ward/LGA already has a different coalition agent that day
                  (Replace / Cancel)
  area_elsewhere  the phone already holds another ward/LGA that day (Move here /
                  Cancel)
  name_differs    as for polling units.
A person is one type: a phone that is already an agent of another type is a
problem, never changed silently.

Confirm works the plan out again against the database. A row whose "now"
changed since the review (someone else moved an agent meanwhile) is skipped
and counted, never applied blindly.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import insert, select, text, update
from sqlalchemy.orm import Session

from app.core.security import canonical_pu_code, normalize_phone
from app.models.agents import AgentAssignment, AgentListUpload
from app.models.auth import User, UserRole
from app.models.election import Election, ElectionDay, ElectionType
from app.models.geography import (
    LGA,
    FederalConstituency,
    PollingUnit,
    SenatorialDistrict,
    State,
    StateConstituency,
    Ward,
)
from app.services import audit, jobs
from app.services.pu_import import ImportFileError, decode_csv

READ = "agent_list.read"
CONFIRM = "agent_list.confirm"
KEEP_FOR = timedelta(hours=24)
MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 60_000
PROGRESS_EVERY = 500
NOTES_MAX = 500

PENDING = ("queued", "reading", "ready", "confirming")
CHOICES = {
    "pu_taken": ("replace", "cancel"),
    "phone_elsewhere": ("replace", "cancel"),
    "name_differs": ("replace", "cancel"),
    "area_taken": ("replace", "cancel"),
    "area_elsewhere": ("replace", "cancel"),
}

HEADER_ALIASES = {
    "name": "name", "full_name": "name", "agent_name": "name", "agent": "name", "full name": "name",
    "phone": "phone", "phone_number": "phone", "phone number": "phone", "mobile": "phone",
    "telephone": "phone", "agent_phone": "phone", "agent_phone_number": "phone", "phone_no": "phone",
    "gsm": "phone", "gsm_number": "phone",
    "pu_code": "pu_code", "pu code": "pu_code", "polling_unit_code": "pu_code",
    "polling unit code": "pu_code", "code": "pu_code", "pu": "pu_code",
    # The coordinators' sheets: "DELIMITATION CODE (STATE-LGA-WARD-PU)".
    "delimitation_code": "pu_code", "delim": "pu_code",
    "notes": "notes", "note": "notes", "comment": "notes", "comments": "notes",
    "elections": "elections", "election": "elections",
    "type": "type", "agent_type": "type", "agent type": "type", "kind": "type",
    "area_code": "area_code", "area code": "area_code", "ward_code": "area_code", "ward code": "area_code",
    "lga_code": "area_code", "lga code": "area_code", "area": "area_code",
}
# What people write in the "type" column.
TYPE_WORDS = {
    "": "polling_unit", "polling unit": "polling_unit", "polling_unit": "polling_unit", "pu": "polling_unit",
    "pu agent": "polling_unit", "polling unit agent": "polling_unit",
    "ward": "ward", "ward coalition": "ward", "ward agent": "ward", "ward coalition agent": "ward",
    "lga": "lga", "local government": "lga", "lga coalition": "lga", "lga agent": "lga",
    "lga coalition agent": "lga", "local government coalition": "lga", "local government coalition agent": "lga",
}
TEMPLATE_COLUMNS = ("name", "phone", "pu_code", "elections", "notes", "pu_name", "ward", "lga")

# The area each kind of single-election upload may also use (besides a state).
OWN_AREA = {
    ElectionType.SENATORIAL: "senatorial_district",
    ElectionType.HOUSE_OF_REPRESENTATIVES: "federal_constituency",
    ElectionType.STATE_ASSEMBLY: "state_constituency",
}
AREA_TABLE = {
    "state": State,
    "senatorial_district": SenatorialDistrict,
    "federal_constituency": FederalConstituency,
    "state_constituency": StateConstituency,
}
AREA_COLUMN = {
    "state": LGA.state_id,
    "senatorial_district": LGA.senatorial_district_id,
    "federal_constituency": Ward.federal_constituency_id,
    "state_constituency": Ward.state_constituency_id,
}
AREA_NOUN = {"state": "state", "senatorial_district": "senatorial district",
             "federal_constituency": "federal constituency", "state_constituency": "state constituency"}

# What people write in the "elections" column.
ELECTION_WORDS = {
    ElectionType.PRESIDENTIAL: ("presidential", "president", "pres"),
    ElectionType.SENATORIAL: ("senate", "senatorial", "senator"),
    ElectionType.HOUSE_OF_REPRESENTATIVES: ("house of reps", "house of representatives", "reps", "hor",
                                            "house of rep", "federal house", "house of representative"),
    ElectionType.GUBERNATORIAL: ("governorship", "governor", "gov", "gubernatorial"),
    ElectionType.STATE_ASSEMBLY: ("state house of assembly", "house of assembly", "state assembly", "sha",
                                  "assembly", "state house"),
}
_WORD_TYPE = {w: t for t, words in ELECTION_WORDS.items() for w in words}


class AgentListError(Exception):
    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def title(name: str) -> str:
    """"KANO MUNICIPAL" -> "Kano Municipal" (INEC's lists are in capitals)."""
    return " ".join(w if any(c.islower() for c in w) else w.capitalize() for w in (name or "").split())


def last4(phone: str | None) -> str:
    return f"…{phone[-4:]}" if phone else ""


def short(election: Election) -> str:
    from app.services.election_days import short_label

    return short_label(election)


def joined(elections: list[Election]) -> str:
    return ", ".join(short(e) for e in elections)


# --- Reading the file -------------------------------------------------------------------------


def _header(value: Any) -> str:
    """The column a header names. Bracketed text and full stops are ignored:
    "DELIMITATION CODE (STATE-LGA-WARD-PU)" is the PU code, "Phone No." the phone."""
    text = re.sub(r"\([^)]*\)", " ", str(value or "")).replace(".", " ")
    key = " ".join(text.strip().lower().replace("-", "_").split())
    return HEADER_ALIASES.get(key, HEADER_ALIASES.get(key.replace(" ", "_"), key))


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value).split())


def read_file(content: bytes, no_agent: list[str] | None = None) -> list[tuple[int, dict[str, str]]]:
    """(line, {name, phone, pu_code, notes, elections}) for every non-blank
    row of an .xlsx (first sheet) or .csv. A row with a code but no name and
    no phone (a polling unit nobody covers yet) is left out; its code goes in
    ``no_agent`` when given."""
    if content[:2] == b"PK":
        from openpyxl import load_workbook

        try:
            book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception:  # noqa: BLE001 - any unreadable workbook
            raise ImportFileError("The file is not a readable Excel workbook (.xlsx).") from None
        sheet = book.worksheets[0]
        raw = ((i, [_cell(v) for v in row]) for i, row in enumerate(sheet.iter_rows(values_only=True), start=1))
    else:
        reader = csv.reader(io.StringIO(decode_csv(content)))
        raw = ((i, [_cell(v) for v in row]) for i, row in enumerate(reader, start=1))
    header: list[str] | None = None
    rows: list[tuple[int, dict[str, str]]] = []
    for line, values in raw:
        if not any(values):
            continue
        if header is None:
            header = [_header(v) for v in values]
            missing = [c for c in ("name", "phone", "pu_code") if c not in header
                       and not (c == "pu_code" and "area_code" in header)]
            if missing:
                raise ImportFileError(
                    "Missing column(s): " + ", ".join(missing)
                    + ". The first row must name the columns: name, phone, pu_code (notes and elections "
                    "optional). Download the template to start from.")
            continue
        row = {header[i]: values[i] for i in range(min(len(header), len(values)))
               if header[i] in ("name", "phone", "pu_code", "notes", "elections", "type", "area_code")}
        if not (row.get("name") or row.get("phone")):
            code = row.get("pu_code") or row.get("area_code")
            if code and no_agent is not None:
                no_agent.append(code)
            continue  # a polling unit with no agent yet, or a template row nobody filled in
        rows.append((line, row))
        if len(rows) > MAX_ROWS:
            raise ImportFileError(f"The file has more than {MAX_ROWS:,} rows.")
    if header is None:
        raise ImportFileError("The file is empty.")
    return rows


def parse_elections(cell: str, ticked: list[Election]) -> tuple[list[Election] | None, str | None]:
    """The row's elections from its "elections" cell: (elections, problem).
    Empty: every ticked election. Each named one must be ticked."""
    words = [w for w in (" ".join(re.sub(r"[^a-z ]", " ", part.lower()).replace("election", " ").split())
                         for part in re.split(r"[;,/+&|]| and ", cell or "")) if w]
    if not words:
        return list(ticked), None
    by_type = {e.election_type: e for e in ticked}
    out: list[Election] = []
    for w in words:
        kind = _WORD_TYPE.get(w)
        if kind is None:
            return None, (f'"{w}" is not an election (write Presidential, Senate, House of Reps, Governorship '
                          "or State House of Assembly).")
        if kind not in by_type:
            from app.services.election_days import SHORT_LABEL

            return None, f"{SHORT_LABEL[kind]} is not one of the elections chosen for this list."
        if by_type[kind] not in out:
            out.append(by_type[kind])
    order = {e.id: i for i, e in enumerate(ticked)}
    return sorted(out, key=lambda e: order[e.id]), None


# --- The target: day, elections, area ---------------------------------------------------------


def day_in_use(day: ElectionDay) -> bool:
    """A day with at least one election not archived."""
    return any(e.archived_at is None for e in day.elections)


def day_votes_clause(db: Session, day: ElectionDay):
    """SQL (PU joined with ward and LGA): the polling unit votes in one of
    the day's elections in use."""
    from sqlalchemy import or_

    from app.services.election_areas import covered_clause

    elections = [e for e in day.elections if e.archived_at is None]
    if not elections:
        return text("false")
    return or_(*(covered_clause(e) for e in elections))


def allowed_areas(elections: list[Election]) -> tuple[str, ...]:
    """The kinds of area an upload for these elections may use: a state, or
    for a single Senate / House of Reps / State House of Assembly election
    its own kind of area too."""
    if len(elections) == 1 and elections[0].election_type in OWN_AREA:
        return ("state", OWN_AREA[elections[0].election_type])
    return ("state",)


@dataclass
class Target:
    day: ElectionDay
    elections: list[Election]  # ticked, in the day's order
    area_level: str
    area_id: uuid.UUID
    area_name: str
    state: State

    @property
    def area_label(self) -> str:
        if self.area_level == "state":
            return title(self.area_name)
        return f"{title(self.area_name)} {AREA_NOUN[self.area_level]}"


def resolve_target(db: Session, day: ElectionDay, election_ids: list[uuid.UUID], area_level: str,
                   area_id: uuid.UUID) -> Target:
    """Check the choice: elections of this day, in use; an area allowed for
    them, that votes in each of them."""
    from app.services.election_days import ordered

    if not day_in_use(day):
        raise AgentListError("Every election of this day is archived. Choose another day.")
    if not election_ids:
        raise AgentListError("Tick at least one election.")
    by_id = {e.id: e for e in day.elections}
    chosen = []
    for eid in dict.fromkeys(election_ids):
        e = by_id.get(eid)
        if e is None:
            raise AgentListError("That election is not on this day.", 404)
        if e.archived_at is not None:
            raise AgentListError(f"{e.name} is archived.", 409)
        chosen.append(e)
    chosen = ordered(chosen)
    allowed = allowed_areas(chosen)
    if area_level not in allowed:
        if len(chosen) > 1:
            raise AgentListError("With more than one election ticked, choose a state.")
        nouns = " or ".join(f"a {AREA_NOUN[a]}" for a in allowed)
        raise AgentListError(f"For {short(chosen[0])}, choose {nouns}.")
    table = AREA_TABLE[area_level]
    area = db.get(table, area_id)
    if area is None:
        raise AgentListError(f"{AREA_NOUN[area_level].capitalize()} not found.", 404)
    state = area if area_level == "state" else db.get(State, area.state_id)
    target = Target(day, chosen, area_level, area.id, area.name, state)
    for e in chosen:
        if not _area_votes(db, target, e):
            raise AgentListError(f"{target.area_label} has no {short(e)} election on this day.")
    return target


def target_of(db: Session, upload: AgentListUpload) -> Target:
    """The upload's target as it was chosen (an older upload: every
    election of the day, the state)."""
    from app.services.election_days import ordered

    day = db.get(ElectionDay, upload.election_day_id)
    if upload.election_ids:
        wanted = {uuid.UUID(i) for i in upload.election_ids}
        elections = ordered([e for e in day.elections if e.id in wanted])
    else:
        elections = ordered([e for e in day.elections if e.archived_at is None])
    level = upload.area_level or "state"
    area_id = upload.area_id or upload.state_id
    area = db.get(AREA_TABLE[level], area_id)
    return Target(day, elections, level, area_id, area.name if area else "", db.get(State, upload.state_id))


def _area_votes(db: Session, target: Target, election: Election) -> bool:
    from app.services.election_areas import covered_clause

    return db.scalar(
        select(PollingUnit.id).join(Ward, Ward.id == PollingUnit.ward_id).join(LGA, LGA.id == Ward.lga_id)
        .where(PollingUnit.is_active.is_(True), AREA_COLUMN[target.area_level] == target.area_id,
               covered_clause(election)).limit(1)) is not None


def area_pus(db: Session, target: Target) -> dict[str, dict[str, Any]]:
    """Every active PU of the area's state: code -> {id, name, ward, lga,
    inside (the area), votes: {election id: bool} for every election of the
    day in use (moves carry elections that were not ticked)}."""
    from app.services.election_areas import covered_clause

    elections = [e for e in target.day.elections if e.archived_at is None]
    rows = db.execute(
        select(PollingUnit.id, PollingUnit.full_code, PollingUnit.name, Ward.name, LGA.name,
               AREA_COLUMN[target.area_level] == target.area_id, *(covered_clause(e) for e in elections))
        .join(Ward, Ward.id == PollingUnit.ward_id).join(LGA, LGA.id == Ward.lga_id)
        .where(LGA.state_id == target.state.id, PollingUnit.is_active.is_(True))
    ).all()
    return {r[1]: {"id": r[0], "name": r[2], "ward": r[3], "lga": r[4], "inside": bool(r[5]),
                   "votes": {str(e.id): bool(v) for e, v in zip(elections, r[6:])}} for r in rows}


# --- The plan ---------------------------------------------------------------------------------


@dataclass
class _Now:
    """What the database holds for the rows' phones and PUs on this day."""
    users: dict[str, User]
    by_slot: dict[tuple[uuid.UUID, str], AgentAssignment]  # (PU, election id) -> its agent's assignment
    by_agent: dict[uuid.UUID, list[AgentAssignment]]  # agent -> their assignments that day (one PU)
    names: dict[uuid.UUID, str]  # agent id -> name, for holders
    codes: dict[uuid.UUID, tuple[str, str]]  # PU id -> (code, name)
    labels: dict[str, str]  # election id -> short label


def _load_now(db: Session, day: ElectionDay, phones: list[str], pu_ids: list[uuid.UUID]) -> _Now:
    users: dict[str, User] = {}
    for i in range(0, len(phones), 5000):
        for u in db.scalars(select(User).where(User.phone.in_(phones[i:i + 5000]))):
            users[u.phone] = u
    agent_ids = [u.id for u in users.values()]
    seen: dict[uuid.UUID, AgentAssignment] = {}
    base = select(AgentAssignment).where(AgentAssignment.election_day_id == day.id,
                                         AgentAssignment.election_id.is_not(None),
                                         AgentAssignment.ended_at.is_(None))
    for i in range(0, len(pu_ids), 5000):
        for a in db.scalars(base.where(AgentAssignment.polling_unit_id.in_(pu_ids[i:i + 5000]))):
            seen[a.id] = a
    for i in range(0, len(agent_ids), 5000):
        for a in db.scalars(base.where(AgentAssignment.agent_id.in_(agent_ids[i:i + 5000]))):
            seen[a.id] = a
    by_slot: dict[tuple[uuid.UUID, str], AgentAssignment] = {}
    by_agent: dict[uuid.UUID, list[AgentAssignment]] = {}
    for a in seen.values():
        by_slot[(a.polling_unit_id, str(a.election_id))] = a
        by_agent.setdefault(a.agent_id, []).append(a)
    holder_ids = {a.agent_id for a in seen.values()}
    names = {i: n for i, n in db.execute(select(User.id, User.full_name).where(User.id.in_(holder_ids)))} \
        if holder_ids else {}
    pus = {a.polling_unit_id for a in seen.values()}
    codes = {i: (c, n) for i, c, n in db.execute(
        select(PollingUnit.id, PollingUnit.full_code, PollingUnit.name).where(PollingUnit.id.in_(pus)))} \
        if pus else {}
    from app.services.election_days import ordered

    labels = {str(e.id): short(e) for e in ordered(day.elections)}
    return _Now(users, by_slot, by_agent, names, codes, labels)


def _labels(now: _Now, ids: list[str]) -> str:
    order = list(now.labels)
    return ", ".join(now.labels.get(i, "?") for i in sorted(ids, key=lambda i: order.index(i) if i in order else 99))


def _plan_row(row: dict[str, Any], now: _Now, claimed: dict[tuple[str, str], int]) -> dict[str, Any]:
    """Fill in what this row would do: action (new | unchanged | conflict),
    its conflicts, the elections a move would carry, and a signature of the
    "now" it was worked out against. ``claimed``: (PU id, election id) ->
    line, for every slot some row of the file asks for."""
    pu_id = uuid.UUID(row["pu_id"])
    user = now.users.get(row["phone"])
    mine = now.by_agent.get(user.id, []) if user is not None else []
    conflicts = []
    line = row["line"]
    in_file = f'{row["name"]} ({last4(row["phone"])})'
    elections = row["elections"]
    holders = {}
    for eid in elections:
        holder = now.by_slot.get((pu_id, eid))
        holders[eid] = holder
        if holder is not None and (user is None or holder.agent_id != user.id):
            conflicts.append({
                "id": f"{line}:pu_taken:{eid}", "type": "pu_taken", "line": line, "pu_code": row["pu_code"],
                "election_ids": [eid], "elections": now.labels.get(eid, ""),
                "now": f'{now.names.get(holder.agent_id, "Another agent")} has {row["pu_code"]}',
                "in_file": f'{in_file} for {row["pu_code"]}',
            })
    carried: list[str] = []
    dropped: list[str] = []
    if mine and mine[0].polling_unit_id != pu_id:
        old = mine[0].polling_unit_id
        code, pu_name = now.codes.get(old, ("another polling unit", ""))
        held = [str(a.election_id) for a in mine]
        for eid in held:
            if eid in elections:
                continue
            free = now.by_slot.get((pu_id, eid)) is None and (row["pu_id"], eid) not in claimed
            (carried if free and row["votes"].get(eid) else dropped).append(eid)
        note = f"Move here: they leave {code} for every election there ({_labels(now, held)})"
        if carried:
            note += f"; {_labels(now, carried)} come{'s' if len(carried) == 1 else ''} with them"
        no_vote = [d for d in dropped if not row["votes"].get(d)]
        taken = [d for d in dropped if row["votes"].get(d)]
        if no_vote:
            note += f"; {_labels(now, no_vote)} end{'s' if len(no_vote) == 1 else ''} (no such election here)"
        if taken:
            note += f"; {_labels(now, taken)} end{'s' if len(taken) == 1 else ''} (another agent has it here)"
        conflicts.append({
            "id": f"{line}:phone_elsewhere", "type": "phone_elsewhere", "line": line, "pu_code": row["pu_code"],
            "election_ids": elections, "elections": _labels(now, elections),
            "now": f"{user.full_name} ({last4(user.phone)}) is the agent at {code}" + (f" {pu_name}" if pu_name else "")
                   + f" for {_labels(now, held)}",
            "in_file": f'{in_file} at {row["pu_code"]} {row["pu_name"]}',
            "note": note + ".",
        })
    if user is not None and user.full_name != row["name"]:
        conflicts.append({
            "id": f"{line}:name_differs", "type": "name_differs", "line": line, "pu_code": row["pu_code"],
            "election_ids": elections, "elections": _labels(now, elections),
            "now": f"{last4(user.phone)} is registered as {user.full_name}",
            "in_file": f'{last4(user.phone)} is {row["name"]}',
        })
    held_here = user is not None and all(
        holders[eid] is not None and holders[eid].agent_id == user.id for eid in elections)
    if conflicts:
        action = "conflict"
    elif held_here:
        action = "unchanged"
    else:
        action = "new"
    signature = json.dumps([
        str(user.id) if user else None, user.full_name if user else None,
        sorted(str(h.id) for h in holders.values() if h is not None), sorted(str(a.id) for a in mine),
        sorted(carried),
    ])
    return {**row, "action": action, "conflicts": conflicts, "carried": carried,
            "sig": hashlib.sha1(signature.encode()).hexdigest(), "agent_id": str(user.id) if user else None}


def plan(db: Session, upload: AgentListUpload, *, progress: Callable[[str, int, int], None]) -> dict[str, Any]:
    """Read the file and work out the review (counts, rows, conflicts, problems)."""
    target = target_of(db, upload)
    progress("Reading the file", 0, 0)
    no_agent: list[str] = []
    lines = read_file(upload.content, no_agent)
    total = len(lines)
    progress("Checking polling units", 0, total)
    pus = area_pus(db, target)
    staff_or_inactive: dict[str, str] = {}
    problems: list[dict[str, Any]] = []
    good: list[dict[str, Any]] = []
    seen_phone_pu: dict[str, tuple[str, int]] = {}  # phone -> (PU code, line): one PU a day
    seen_slot: dict[tuple[str, str], int] = {}  # (phone or PU code, election id) -> line

    # Codes that are not in the state: on INEC's list elsewhere, or not at all (one query).
    elsewhere = {c for c in (canonical_pu_code(r.get("pu_code", "")) for _, r in lines) if c and c not in pus}
    known_elsewhere = set()
    listed = list(elsewhere)
    for i in range(0, len(listed), 5000):
        known_elsewhere |= set(db.scalars(select(PollingUnit.full_code).where(
            PollingUnit.full_code.in_(listed[i:i + 5000]))))
    phones = list({p for p in (normalize_phone(r.get("phone", "")) for _, r in lines) if p})
    types: dict[str, str] = {}  # phone -> agent type of an existing agent
    for i in range(0, len(phones), 5000):
        for u in db.scalars(select(User).where(User.phone.in_(phones[i:i + 5000]))):
            if u.role != UserRole.AGENT:
                staff_or_inactive[u.phone] = f"{last4(u.phone)} belongs to a staff account."
            elif not u.is_active:
                staff_or_inactive[u.phone] = f"{last4(u.phone)} belongs to a deactivated agent; reactivate them first."
            else:
                types[u.phone] = u.agent_type or "polling_unit"
    coalition_lines: list[tuple[int, dict[str, str], str]] = []

    for n, (line, raw) in enumerate(lines, start=1):
        kind = row_type(raw.get("type", ""))
        if kind is None:
            problems.append({"line": line, "name": " ".join(raw.get("name", "").split()), "phone": raw.get("phone", ""),
                             "pu_code": raw.get("pu_code", "") or raw.get("area_code", ""),
                             "problem": f'"{raw.get("type", "")}" is not an agent type (write polling unit, ward or '
                                        "lga, or leave it empty for a polling-unit agent)."})
            continue
        if kind != "polling_unit":
            coalition_lines.append((line, raw, kind))
            continue
        issues = []
        name = " ".join(raw.get("name", "").split())
        phone = normalize_phone(raw.get("phone", ""))
        code_raw = raw.get("pu_code", "").strip()
        notes = " ".join(raw.get("notes", "").split())[:NOTES_MAX] or None
        row_elections, election_problem = parse_elections(raw.get("elections", ""), target.elections)
        if not name:
            issues.append("The name is empty.")
        if phone is None:
            issues.append("The phone is not a valid Nigerian mobile number." if raw.get("phone")
                          else "The phone is empty.")
        elif phone in staff_or_inactive:
            issues.append(staff_or_inactive[phone])
        elif types.get(phone, "polling_unit") != "polling_unit":
            issues.append(f"{last4(phone)} is a {TYPE_NOUN[types[phone]]}; a person is one type of agent. "
                          "Change their type on the Agents screen first.")
        if election_problem:
            issues.append(election_problem)
        code = canonical_pu_code(code_raw) if code_raw else None
        pu = pus.get(code) if code else None
        if not code_raw:
            issues.append("The PU code is empty.")
        elif code is None:
            issues.append(f"{code_raw} is not a PU code (e.g. 31-06-01-001).")
        elif pu is None:
            issues.append(f"{code} is not in {target.area_label}." if code in known_elsewhere
                          else f"{code} is not on INEC's polling-unit list.")
        elif not pu["inside"]:
            issues.append(f"{code} is not in {target.area_label}.")
        elif row_elections:
            missing = [e for e in row_elections if not pu["votes"].get(str(e.id))]
            if missing:
                issues.append(f"{code} has no {joined(missing)} election on this day.")
        if not issues and phone is not None and code is not None:
            # Duplicates, per election, and one polling unit a day per phone.
            first = seen_phone_pu.get(phone)
            if first is not None and first[0] != code:
                issues.append(f"This phone is at {first[0]} on line {first[1]} (one polling unit a day).")
            for e in (row_elections or []) if not issues else []:
                eid = str(e.id)
                if (phone, eid) in seen_slot:
                    issues.append(f"This phone is also on line {seen_slot[(phone, eid)]} for {short(e)}.")
                elif (code, eid) in seen_slot:
                    issues.append(f"{code} is also on line {seen_slot[(code, eid)]} for {short(e)}.")
        if not issues:
            # Only a good row claims its phone and PU: a later row with the
            # same one is the duplicate.
            seen_phone_pu.setdefault(phone, (code, line))
            for e in row_elections:
                seen_slot[(phone, str(e.id))] = line
                seen_slot[(code, str(e.id))] = line
        if issues:
            problems.append({"line": line, "name": name, "phone": raw.get("phone", ""), "pu_code": code_raw,
                             "problem": " ".join(issues)})
        else:
            good.append({"line": line, "name": name, "phone": phone, "pu_code": code, "pu_id": str(pu["id"]),
                         "pu_name": pu["name"], "ward": pu["ward"], "lga": pu["lga"], "notes": notes,
                         "elections": [str(e.id) for e in row_elections], "votes": pu["votes"]})
        if n % PROGRESS_EVERY == 0:
            progress("Checking polling units", n, total)

    c_good, c_problems = coalition_rows(db, target, coalition_lines, staff_or_inactive, types,
                                        {r["phone"]: r["line"] for r in good})
    problems.extend(c_problems)
    problems.sort(key=lambda p: p["line"])
    progress("Comparing with the current list", total, total)
    rows = sorted(work_out(db, target.day, good) + work_out_coalition(db, target.day, c_good),
                  key=lambda r: r["line"])
    counts = {
        "rows": total,
        "new": sum(1 for r in rows if r["action"] == "new"),
        "new_people": sum(1 for r in rows if r["action"] == "new" and r["agent_id"] is None),
        "unchanged": sum(1 for r in rows if r["action"] == "unchanged"),
        "conflicts": sum(1 for r in rows if r["action"] == "conflict"),
        "problems": len(problems),
        "assignments": sum(len(r["elections"]) for r in rows),
        "area_pus": sum(1 for v in pus.values() if v["inside"]
                        and any(v["votes"].get(str(e.id)) for e in target.elections)),
        "coalition": sum(1 for r in rows if r.get("kind", "polling_unit") != "polling_unit"),
        # Polling units the file lists with no name and no phone: not problems,
        # just not covered by this file.
        "no_agent": len({canonical_pu_code(c) or c for c in no_agent}),
    }
    for kind in CHOICES:
        counts[kind] = sum(1 for r in rows for c in r["conflicts"] if c["type"] == kind)
    return {"counts": counts, "rows": rows, "problems": problems}


def work_out(db: Session, day: ElectionDay, good: list[dict[str, Any]]) -> list[dict[str, Any]]:
    now = _load_now(db, day, [r["phone"] for r in good], [uuid.UUID(r["pu_id"]) for r in good])
    claimed = {(r["pu_id"], eid): r["line"] for r in good for eid in r["elections"]}
    return [_plan_row(r, now, claimed) for r in good]


# --- Uploads ----------------------------------------------------------------------------------


def _progress_writer(db: Session, upload_id: uuid.UUID) -> Callable[[str, int, int], None]:
    """Progress is written on its own connection so the screen sees it while
    the job's transaction is still open."""
    engine = db.get_bind()

    def write(phase: str, done: int, total: int) -> None:
        with engine.begin() as conn:
            conn.execute(update(AgentListUpload).where(AgentListUpload.id == upload_id)
                         .values(phase=phase, progress_done=done, progress_total=total))
    return write


def start(db: Session, *, target: Target, content: bytes, filename: str,
          actor: User, ip: str | None) -> AgentListUpload:
    """Keep the file and queue the job that reads it. The same file for the
    same elections and area, still waiting for review, is returned as it is.
    Commits."""
    if not content:
        raise AgentListError("The file is empty.")
    if len(content) > MAX_BYTES:
        raise AgentListError("The file is larger than 10 MB.", 413)
    sha = hashlib.sha256(content).hexdigest()
    election_ids = [str(e.id) for e in target.elections]
    same = db.scalar(select(AgentListUpload).where(
        AgentListUpload.election_day_id == target.day.id, AgentListUpload.area_level == target.area_level,
        AgentListUpload.area_id == target.area_id, AgentListUpload.election_ids == election_ids,
        AgentListUpload.file_sha256 == sha, AgentListUpload.status.in_(("queued", "reading", "ready")),
        AgentListUpload.expires_at > _now()))
    if same is not None:
        return same
    upload = AgentListUpload(
        election_day_id=target.day.id, state_id=target.state.id, election_ids=election_ids,
        area_level=target.area_level, area_id=target.area_id, uploaded_by_id=actor.id,
        filename=(filename or "agents")[:255], file_sha256=sha, content=content, status="queued",
        phase="Waiting to start", expires_at=_now() + KEEP_FOR,
    )
    db.add(upload)
    db.flush()
    jobs.enqueue(db, READ, {"upload_id": str(upload.id)}, dedupe_key=f"{READ}:{upload.id}", max_attempts=3)
    audit.record(db, "agent_list.uploaded", actor_id=actor.id, entity_type="agent_list",
                 entity_id=upload.id, ip=ip, details={
                     "election_day_id": str(target.day.id), "elections": [e.name for e in target.elections],
                     "election_ids": election_ids, "area_level": target.area_level, "area": target.area_name,
                     "state": target.state.name, "filename": upload.filename, "sha256": sha,
                     "bytes": len(content)})
    db.commit()
    return upload


def _locked(db: Session, upload_id: uuid.UUID) -> AgentListUpload | None:
    return db.scalar(select(AgentListUpload).where(AgentListUpload.id == upload_id).with_for_update())


def read_job(db: Session, payload: dict[str, Any], ctx: Any) -> None:
    """Job: read the file and keep the review."""
    upload_id = uuid.UUID(payload["upload_id"])
    upload = db.get(AgentListUpload, upload_id)
    if upload is None or upload.status not in ("queued", "reading"):
        return
    write = _progress_writer(db, upload_id)
    write("Reading the file", 0, 0)
    with db.get_bind().begin() as conn:
        conn.execute(update(AgentListUpload).where(AgentListUpload.id == upload_id).values(status="reading"))
    try:
        review = plan(db, upload, progress=write)
    except ImportFileError as exc:
        upload = _locked(db, upload_id)
        upload.status, upload.error, upload.finished_at = "failed", str(exc), _now()
        upload.phase = None
        return
    upload = _locked(db, upload_id)
    upload.review = review
    upload.status = "ready"
    upload.phase = None
    upload.progress_done = upload.progress_total = review["counts"]["rows"]
    upload.finished_at = _now()


def expire_if_due(db: Session, upload: AgentListUpload) -> AgentListUpload:
    if upload.status in ("queued", "reading", "ready") and upload.expires_at <= _now():
        upload.status, upload.error, upload.content, upload.finished_at = (
            "abandoned", "Not confirmed within 24 hours.", b"", _now())
        db.commit()
    return upload


def conflict_ids(review: dict[str, Any]) -> dict[str, str]:
    return {c["id"]: c["type"] for r in review["rows"] for c in r["conflicts"]}


def decide(db: Session, upload: AgentListUpload, *, decisions: dict[str, str] | None,
           all_choice: str | None) -> dict[str, str]:
    """Record Replace / Cancel choices (one by one, or for every conflict).
    Commits."""
    if upload.status != "ready":
        raise AgentListError("This list is no longer waiting for review.", 409)
    known = conflict_ids(upload.review or {"rows": []})
    chosen = dict(upload.decisions or {})
    if all_choice is not None:
        if all_choice not in ("replace", "cancel"):
            raise AgentListError("Choose replace or cancel.")
        chosen = {cid: all_choice for cid in known}
    for cid, choice in (decisions or {}).items():
        if cid not in known:
            raise AgentListError(f"There is no conflict {cid}.", 404)
        if choice not in CHOICES[known[cid]]:
            raise AgentListError("Choose replace or cancel.")
        chosen[cid] = choice
    upload.decisions = chosen
    db.commit()
    return chosen


def abandon(db: Session, upload: AgentListUpload, *, actor: User, ip: str | None) -> None:
    if upload.status not in ("queued", "reading", "ready"):
        raise AgentListError("This list can no longer be abandoned.", 409)
    upload.status, upload.content, upload.finished_at = "abandoned", b"", _now()
    audit.record(db, "agent_list.abandoned", actor_id=actor.id, entity_type="agent_list",
                 entity_id=upload.id, ip=ip, details={"filename": upload.filename})
    db.commit()


def request_confirm(db: Session, upload: AgentListUpload, *, actor: User, ip: str | None) -> None:
    """Queue Confirm. Every conflict needs a choice first. Commits."""
    if upload.status != "ready":
        raise AgentListError("This list is no longer waiting for review.", 409)
    if upload.expires_at <= _now():
        raise AgentListError("This review is more than 24 hours old. Upload the file again.", 409)
    undecided = [c for c in conflict_ids(upload.review) if c not in (upload.decisions or {})]
    if undecided:
        raise AgentListError(f"Choose Replace or Cancel for every conflict first ({len(undecided):,} left).", 409)
    upload.status = "confirming"
    upload.confirmed_by_id = actor.id
    upload.phase = "Waiting to start"
    upload.progress_done = 0
    jobs.enqueue(db, CONFIRM, {"upload_id": str(upload.id), "ip": ip},
                 dedupe_key=f"{CONFIRM}:{upload.id}", max_attempts=3)
    db.commit()


# --- Confirm ----------------------------------------------------------------------------------


def confirm_job(db: Session, payload: dict[str, Any], ctx: Any) -> None:
    """Job: apply the reviewed list with the admin's choices."""
    upload_id = uuid.UUID(payload["upload_id"])
    upload = db.get(AgentListUpload, upload_id)
    if upload is None or upload.status != "confirming":
        return
    target = target_of(db, upload)
    day = target.day
    # One confirm at a time for a day (moves cross areas and elections).
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"agent_list:{day.id}"})
    write = _progress_writer(db, upload_id)
    reviewed = upload.review["rows"]
    total = len(reviewed)
    write("Checking nothing changed since the review", 0, total)
    pu_rows = [r for r in reviewed if r.get("kind", "polling_unit") == "polling_unit"]
    co_rows = [r for r in reviewed if r.get("kind", "polling_unit") != "polling_unit"]
    fresh = {r["line"]: r for r in work_out(db, day, [_base(r) for r in pu_rows])}
    fresh.update({r["line"]: r for r in work_out_coalition(db, day, [_base_coalition(r) for r in co_rows])})
    choices = upload.decisions or {}
    actor_id = upload.confirmed_by_id
    ip = payload.get("ip")
    now = _now()

    outcome = {"added": 0, "unchanged": 0, "replaced": 0, "moved": 0, "carried": 0, "renamed": 0,
               "kept_name": 0, "cancelled": 0, "changed_since_review": 0, "new_people": 0,
               "coalition_added": 0, "coalition_replaced": 0, "coalition_moved": 0}
    decisions_log: list[dict[str, Any]] = []
    apply: list[dict[str, Any]] = []
    coalition_apply: list[dict[str, Any]] = []
    for r in reviewed:
        f = fresh[r["line"]]
        if f["sig"] != r["sig"]:
            outcome["changed_since_review"] += 1
            continue
        if r["action"] == "unchanged":
            outcome["unchanged"] += 1
            continue
        if r.get("kind", "polling_unit") != "polling_unit":
            coalition_apply.append(r)
            continue
        for c in r["conflicts"]:
            decisions_log.append({"line": r["line"], "type": c["type"], "choice": choices.get(c["id"]),
                                  "pu_code": r["pu_code"], "elections": c["elections"],
                                  "now": c["now"], "in_file": c["in_file"]})
        if any(choices.get(c["id"]) == "cancel" for c in r["conflicts"] if c["type"] == "phone_elsewhere"):
            outcome["cancelled"] += 1
            continue
        # Cancel on a PU's election keeps its current agent: only that election is left out.
        kept = {c["election_ids"][0] for c in r["conflicts"]
                if c["type"] == "pu_taken" and choices.get(c["id"]) == "cancel"}
        slots = [eid for eid in r["elections"] if eid not in kept]
        if not slots:
            outcome["cancelled"] += 1
            continue
        name_pick = next((choices.get(c["id"]) for c in r["conflicts"] if c["type"] == "name_differs"), None)
        apply.append({**r, "slots": slots, "name_pick": name_pick})

    # 1. End what Replace and Move take away.
    write("Saving", 0, total)
    to_end: dict[uuid.UUID, str] = {}
    now_rows = _load_now(db, day, [r["phone"] for r in apply], [uuid.UUID(r["pu_id"]) for r in apply])
    for r in apply:
        pu_id = uuid.UUID(r["pu_id"])
        user = now_rows.users.get(r["phone"])
        for eid in r["slots"]:
            holder = now_rows.by_slot.get((pu_id, eid))
            if holder is not None and (user is None or holder.agent_id != user.id) and holder.id not in to_end:
                to_end[holder.id] = "replaced by agent list"
                outcome["replaced"] += 1
        mine = now_rows.by_agent.get(user.id, []) if user is not None else []
        if mine and mine[0].polling_unit_id != pu_id:
            for a in mine:
                to_end[a.id] = "moved by agent list"
            outcome["moved"] += 1
        held_here = {str(a.election_id) for a in mine if a.polling_unit_id == pu_id}
        # Elections a move brings along (worked out in the review, still free).
        r["insert"] = [eid for eid in [*r["slots"], *r["carried"]] if eid not in held_here]
        outcome["carried"] += len(r["carried"])
    if to_end:
        db.execute(update(AgentAssignment).where(AgentAssignment.id.in_(list(to_end)))
                   .values(ended_at=now, ended_by_id=actor_id))
        for aid, reason in to_end.items():
            audit.record(db, "assignment.end", actor_id=actor_id, entity_type="assignment", entity_id=aid,
                         ip=ip, details={"reason": reason, "agent_list_id": str(upload_id),
                                         "election_day_id": str(day.id)})
    db.flush()

    # 2. New people.
    new_people = [r for r in apply if r["phone"] not in now_rows.users]
    seen_new: set[str] = set()
    for i in range(0, len(new_people), 1000):
        chunk = [r for r in new_people[i:i + 1000] if r["phone"] not in seen_new]
        seen_new |= {r["phone"] for r in chunk}
        if not chunk:
            continue
        ids = [uid for (uid,) in db.execute(insert(User).returning(User.id), [
            {"id": uuid.uuid4(), "role": UserRole.AGENT, "full_name": r["name"], "phone": r["phone"]}
            for r in chunk])]
        # One query per batch (not one per agent): a Core insert does not
        # put the new users in the session, so load them together.
        for user in db.scalars(select(User).where(User.id.in_(ids))):
            now_rows.users[user.phone] = user
    outcome["new_people"] = len(seen_new)

    # 3. Names.
    renamed: set[str] = set()
    for r in apply:
        user = now_rows.users[r["phone"]]
        if r["name_pick"] == "replace" and user.full_name != r["name"] and r["phone"] not in renamed:
            user.full_name = r["name"]
            renamed.add(r["phone"])
            outcome["renamed"] += 1
        elif r["name_pick"] == "cancel":
            outcome["kept_name"] += 1

    # 4. The elections' assignments.
    db.flush()
    values = [{"id": uuid.uuid4(), "agent_id": now_rows.users[r["phone"]].id, "polling_unit_id": uuid.UUID(r["pu_id"]),
               "election_day_id": day.id, "election_id": uuid.UUID(eid), "assigned_by_id": actor_id,
               "assigned_at": now, "notes": r["notes"]}
              for r in apply for eid in r["insert"]]
    for i in range(0, len(values), 1000):
        db.execute(insert(AgentAssignment), values[i:i + 1000])
        write("Saving", min(i + 1000, len(values)), len(values))
    outcome["added"] = len(values)

    # 5. Coalition agents (ward and LGA): one area each for the day.
    write("Saving coalition agents", 0, len(coalition_apply))
    confirm_coalition(db, day, coalition_apply, choices, actor_id=actor_id, ip=ip, upload_id=upload_id, now=now,
                      outcome=outcome, decisions_log=decisions_log)

    upload = _locked(db, upload_id)
    upload.status, upload.outcome, upload.confirmed_at, upload.finished_at = "confirmed", outcome, now, now
    upload.phase, upload.content = None, b""
    upload.progress_done = upload.progress_total = total
    audit.record(db, "agent_list.confirmed", actor_id=actor_id, entity_type="agent_list", entity_id=upload_id,
                 ip=ip, details={"election_day": day.name, "elections": [e.name for e in target.elections],
                                 "area_level": target.area_level, "area": target.area_name,
                                 "state": target.state.name if target.state else None,
                                 "filename": upload.filename, "sha256": upload.file_sha256,
                                 "counts": upload.review["counts"], "outcome": outcome,
                                 "decisions": decisions_log})


def _base(r: dict[str, Any]) -> dict[str, Any]:
    return {k: r[k] for k in ("line", "name", "phone", "pu_code", "pu_id", "pu_name", "ward", "lga", "notes",
                              "elections", "votes")}


# --- Coalition agents (ward and LGA) in an agent list ------------------------------------------

TYPE_NOUN = {"polling_unit": "polling-unit agent", "ward": "ward coalition agent",
             "lga": "local government coalition agent"}
_TYPE_KEYS = {" ".join(k.replace("_", " ").split()): v for k, v in TYPE_WORDS.items()}


def row_type(cell: str) -> str | None:
    """polling_unit (also for an empty cell), ward or lga; None if unknown."""
    return _TYPE_KEYS.get(" ".join((cell or "").lower().replace("_", " ").replace("-", " ").split()))


def _area_inside(target: Target, area) -> bool:
    """The ward or LGA is inside the upload's area (its state is checked first)."""
    if target.area_level == "state":
        return True
    if target.area_level == "senatorial_district":
        return area.lga.senatorial_district_id == target.area_id
    if area.ward is None:
        return False  # an LGA can cross constituencies: upload LGA agents for a state
    column = {"federal_constituency": area.ward.federal_constituency_id,
              "state_constituency": area.ward.state_constituency_id}.get(target.area_level)
    return column == target.area_id


def coalition_rows(db: Session, target: Target, lines: list[tuple[int, dict[str, str], str]],
                   blocked: dict[str, str], types: dict[str, str],
                   pu_phones: dict[str, int]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Check each coalition row: its ward or LGA exists, is inside the area and
    sends a sheet for at least one ticked election; the phone is valid and not
    an agent of another type; no phone or area twice."""
    from app.services import coalition

    good: list[dict[str, Any]] = []
    problems: list[dict[str, Any]] = []
    seen_phone: dict[str, int] = {}
    seen_area: dict[str, int] = {}
    for line, raw, kind in lines:
        issues: list[str] = []
        name = " ".join(raw.get("name", "").split())
        phone = normalize_phone(raw.get("phone", ""))
        code_raw = (raw.get("area_code") or raw.get("pu_code") or "").strip()
        notes = " ".join(raw.get("notes", "").split())[:NOTES_MAX] or None
        noun = coalition.LEVEL_NOUN[kind]
        if not name:
            issues.append("The name is empty.")
        if phone is None:
            issues.append("The phone is not a valid Nigerian mobile number." if raw.get("phone")
                          else "The phone is empty.")
        elif phone in blocked:
            issues.append(blocked[phone])
        elif types.get(phone, kind) != kind:
            issues.append(f"{last4(phone)} is a {TYPE_NOUN[types[phone]]}; a person is one type of agent. "
                          "Change their type on the Agents screen first.")
        elif phone in pu_phones:
            issues.append(f"This phone is a polling-unit agent on line {pu_phones[phone]} (one type per person).")
        area = None
        elections: list[Election] = []
        if not code_raw:
            issues.append(f"The {noun} code is empty.")
        else:
            parsed = coalition.parse_area_code(code_raw)
            example = "31-12-02" if kind == "ward" else "31-12"
            if parsed is None or parsed[0] != kind:
                issues.append(f"{code_raw} is not a {noun} code (e.g. {example}).")
            else:
                area = coalition.find_area(db, parsed[1], kind)
                if area is None:
                    issues.append(f"{parsed[1]} is not on INEC's list of {noun}s.")
                elif area.lga.state_id != target.state.id or not _area_inside(target, area):
                    issues.append(f"{area.code} is not in {target.area_label}."
                                  + (" Upload local government agents for a whole state."
                                     if kind == "lga" and target.area_level != "state" else ""))
                    area = None
                else:
                    elections = [e for e in target.elections if coalition.has_level(e, kind)
                                 and coalition.covers_area(db, e, kind, area.id)]
                    if not elections:
                        issues.append(f"{area.code} has no {coalition.form_of(kind)} to send for "
                                      f"{joined(target.elections)}"
                                      + (" (State House of Assembly has no local government level)."
                                         if kind == "lga" else "."))
        if not issues and phone is not None and area is not None:
            if phone in seen_phone:
                issues.append(f"This phone is also on line {seen_phone[phone]} (one {noun} a day).")
            elif area.code in seen_area:
                issues.append(f"{area.code} is also on line {seen_area[area.code]}.")
        if issues:
            problems.append({"line": line, "name": name, "phone": raw.get("phone", ""), "pu_code": code_raw,
                             "problem": " ".join(issues)})
            continue
        seen_phone[phone] = line
        seen_area[area.code] = line
        good.append({"line": line, "kind": kind, "name": name, "phone": phone, "pu_code": area.code,
                     "area_id": str(area.id), "pu_name": title(area.name), "ward": title(area.ward.name) if area.ward
                     else "", "lga": title(area.lga.name), "notes": notes,
                     "elections": [str(e.id) for e in elections], "votes": {}})
    return good, problems


def _base_coalition(r: dict[str, Any]) -> dict[str, Any]:
    return {k: r[k] for k in ("line", "kind", "name", "phone", "pu_code", "area_id", "pu_name", "ward", "lga",
                              "notes", "elections", "votes")}


def work_out_coalition(db: Session, day: ElectionDay, good: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each coalition row against the day's coalition list: new, unchanged or
    conflict (area_taken, area_elsewhere, name_differs)."""
    from app.models.collation import CoalitionAssignment
    from app.services import coalition

    if not good:
        return []
    users = {u.phone: u for u in db.scalars(select(User).where(User.phone.in_([r["phone"] for r in good])))}
    active = list(db.scalars(select(CoalitionAssignment).where(
        CoalitionAssignment.election_day_id == day.id, CoalitionAssignment.ended_at.is_(None))))
    by_area = {(a.level, str(a.ward_id or a.lga_id)): a for a in active}
    by_agent = {a.agent_id: a for a in active}
    names = {i: n for i, n in db.execute(select(User.id, User.full_name).where(
        User.id.in_({a.agent_id for a in active})))} if active else {}
    out = []
    for r in good:
        user = users.get(r["phone"])
        line, kind, code = r["line"], r["kind"], r["pu_code"]
        in_file = f'{r["name"]} ({last4(r["phone"])})'
        noun = coalition.LEVEL_NOUN[kind]
        conflicts = []
        holder = by_area.get((kind, r["area_id"]))
        if holder is not None and (user is None or holder.agent_id != user.id):
            conflicts.append({"id": f"{line}:area_taken", "type": "area_taken", "line": line, "pu_code": code,
                              "election_ids": r["elections"], "elections": "",
                              "now": f'{names.get(holder.agent_id, "Another agent")} is the {noun} agent for {code}',
                              "in_file": f"{in_file} for {code}"})
        mine = by_agent.get(user.id) if user is not None else None
        if mine is not None and (mine.level, str(mine.ward_id or mine.lga_id)) != (kind, r["area_id"]):
            old = coalition.area_of(db, mine)
            conflicts.append({"id": f"{line}:area_elsewhere", "type": "area_elsewhere", "line": line, "pu_code": code,
                              "election_ids": r["elections"], "elections": "",
                              "now": f"{user.full_name} ({last4(user.phone)}) holds {old.code} {title(old.name)} that day",
                              "in_file": f'{in_file} at {code} {r["pu_name"]}',
                              "note": f"Move here: they leave {old.code} for this day."})
        if user is not None and user.full_name != r["name"]:
            conflicts.append({"id": f"{line}:name_differs", "type": "name_differs", "line": line, "pu_code": code,
                              "election_ids": r["elections"], "elections": "",
                              "now": f"{last4(user.phone)} is registered as {user.full_name}",
                              "in_file": f'{last4(user.phone)} is {r["name"]}'})
        held_here = mine is not None and (mine.level, str(mine.ward_id or mine.lga_id)) == (kind, r["area_id"])
        action = "conflict" if conflicts else "unchanged" if held_here else "new"
        signature = json.dumps([str(user.id) if user else None, user.full_name if user else None,
                                str(holder.id) if holder else None, str(mine.id) if mine else None])
        out.append({**r, "action": action, "conflicts": conflicts, "carried": [],
                    "sig": hashlib.sha1(signature.encode()).hexdigest(), "agent_id": str(user.id) if user else None})
    return out


def confirm_coalition(db: Session, day: ElectionDay, rows: list[dict[str, Any]], choices: dict[str, str], *,
                      actor_id: uuid.UUID, ip: str | None, upload_id: uuid.UUID, now: datetime,
                      outcome: dict[str, int], decisions_log: list[dict[str, Any]]) -> None:
    """Apply the reviewed coalition rows (already checked unchanged since the
    review). Replace ends the area's other agent; Move here ends the
    person's other area that day; nothing is deleted. Audited."""
    from app.models.collation import CoalitionAssignment
    from app.services import coalition

    for r in rows:
        for c in r["conflicts"]:
            decisions_log.append({"line": r["line"], "type": c["type"], "choice": choices.get(c["id"]),
                                  "pu_code": r["pu_code"], "elections": "", "now": c["now"], "in_file": c["in_file"]})
        if any(choices.get(c["id"]) == "cancel" for c in r["conflicts"] if c["type"] in ("area_taken", "area_elsewhere")):
            outcome["cancelled"] += 1
            continue
        user = db.scalar(select(User).where(User.phone == r["phone"]))
        if user is None:
            user = User(role=UserRole.AGENT, full_name=r["name"], phone=r["phone"], agent_type=r["kind"])
            db.add(user)
            db.flush()
            outcome["new_people"] += 1
            audit.record(db, "agent.create", actor_id=actor_id, entity_type="user", entity_id=user.id, ip=ip,
                         details={"full_name": r["name"], "phone": r["phone"], "agent_type": r["kind"],
                                  "agent_list_id": str(upload_id)})
        name_pick = next((choices.get(c["id"]) for c in r["conflicts"] if c["type"] == "name_differs"), None)
        if name_pick == "replace" and user.full_name != r["name"]:
            user.full_name = r["name"]
            outcome["renamed"] += 1
        elif name_pick == "cancel":
            outcome["kept_name"] += 1
        column = CoalitionAssignment.ward_id if r["kind"] == "ward" else CoalitionAssignment.lga_id
        area_id = uuid.UUID(r["area_id"])
        holder = db.scalar(select(CoalitionAssignment).where(
            CoalitionAssignment.election_day_id == day.id, CoalitionAssignment.level == r["kind"], column == area_id,
            CoalitionAssignment.ended_at.is_(None)))
        mine = coalition.active_assignment(db, user.id, day.id)
        ends = []
        if holder is not None and holder.agent_id != user.id:
            ends.append((holder, "replaced by agent list", "coalition_replaced"))
        if mine is not None and (mine.level, mine.ward_id or mine.lga_id) != (r["kind"], area_id):
            ends.append((mine, "moved by agent list", "coalition_moved"))
            mine = None
        for a, reason, key in ends:
            a.ended_at, a.ended_by_id = now, actor_id
            audit.record(db, "coalition_assignment.end", actor_id=actor_id, entity_type="coalition_assignment",
                         entity_id=a.id, ip=ip, details={"reason": reason, "agent_list_id": str(upload_id),
                                                         "election_day_id": str(day.id)})
            outcome[key] += 1
        db.flush()
        if mine is not None:
            outcome["unchanged"] += 1
            continue
        lga_id = area_id if r["kind"] == "lga" else db.scalar(select(Ward.lga_id).where(Ward.id == area_id))
        row = CoalitionAssignment(agent_id=user.id, election_day_id=day.id, level=r["kind"],
                                  ward_id=area_id if r["kind"] == "ward" else None, lga_id=lga_id, notes=r["notes"],
                                  assigned_by_id=actor_id, assigned_at=now)
        db.add(row)
        db.flush()
        audit.record(db, "coalition_assignment.set", actor_id=actor_id, entity_type="coalition_assignment",
                     entity_id=row.id, ip=ip, details={"agent_id": str(user.id), "level": r["kind"],
                                                       "area_code": r["pu_code"], "election_day_id": str(day.id),
                                                       "source": "agent_list", "agent_list_id": str(upload_id)})
        outcome["coalition_added"] += 1


HANDLERS = {READ: read_job, CONFIRM: confirm_job}


# --- Downloads --------------------------------------------------------------------------------


def problems_csv(upload: AgentListUpload) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["line", "name", "phone", "pu_code", "problem"])
    for p in (upload.review or {}).get("problems", []):
        w.writerow([p["line"], p["name"], p["phone"], p["pu_code"], p["problem"]])
    return out.getvalue()


def template_xlsx(db: Session, target: Target) -> bytes:
    """Every polling unit of the area that votes in the ticked elections, in
    code order, with its current agent per election: one row per agent (an
    agent covering several of the elections is one row, the elections column
    naming them), one row for the elections with no agent yet. Fill in,
    upload back; uploaded as it is, nothing changes."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    ids = [e.id for e in target.elections]
    holders: dict[tuple[uuid.UUID, uuid.UUID], tuple[uuid.UUID, str, str, str | None]] = {}
    for pu_id, eid, agent_id, name, phone, notes in db.execute(
            select(AgentAssignment.polling_unit_id, AgentAssignment.election_id, User.id, User.full_name, User.phone,
                   AgentAssignment.notes)
            .join(User, User.id == AgentAssignment.agent_id)
            .join(PollingUnit, PollingUnit.id == AgentAssignment.polling_unit_id)
            .join(Ward, Ward.id == PollingUnit.ward_id).join(LGA, LGA.id == Ward.lga_id)
            .where(AgentAssignment.election_id.in_(ids), AgentAssignment.ended_at.is_(None),
                   AREA_COLUMN[target.area_level] == target.area_id)):
        holders[(pu_id, eid)] = (agent_id, name, phone, notes)
    book = Workbook(write_only=False)
    sheet = book.active
    sheet.title = "Agents"
    sheet.append(list(TEMPLATE_COLUMNS))
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    pus = area_pus(db, target)
    for code in sorted(c for c, v in pus.items() if v["inside"]):
        v = pus[code]
        votes = [e for e in target.elections if v["votes"].get(str(e.id))]
        if not votes:
            continue
        groups: dict[uuid.UUID | None, list[Election]] = {}
        for e in votes:
            h = holders.get((v["id"], e.id))
            groups.setdefault(h[0] if h else None, []).append(e)
        for agent_id, es in groups.items():
            h = holders.get((v["id"], es[0].id)) if agent_id else None
            name, phone, notes = (h[1], h[2], h[3]) if h else ("", "", "")
            label = "; ".join(short(e) for e in es) if len(target.elections) > 1 else ""
            sheet.append([name, (phone or "").replace("+234", "0", 1), code, label, notes or "", v["name"],
                          v["ward"], v["lga"]])
    for col, width in zip("ABCDEFGH", (28, 16, 16, 30, 24, 40, 24, 20)):
        sheet.column_dimensions[col].width = width
        for cell in sheet[col][1:]:
            cell.number_format = "@"  # text: keeps the phone's leading 0 and the code as written
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def area_choices(db: Session, day: ElectionDay, elections: list[Election], level: str) -> list[tuple]:
    """(id, name, state name, state id) of the areas of a kind that vote in
    every one of the elections, for the upload form's area picker."""
    from app.services.election_areas import covered_clause

    table = AREA_TABLE[level]
    stmt = (select(table.id, table.name, State.name, State.id).select_from(PollingUnit)
            .join(Ward, Ward.id == PollingUnit.ward_id).join(LGA, LGA.id == Ward.lga_id)
            .join(State, State.id == LGA.state_id))
    if level != "state":
        stmt = stmt.join(table, table.id == AREA_COLUMN[level])
    stmt = (stmt
            .where(PollingUnit.is_active.is_(True), *(covered_clause(e) for e in elections))
            .group_by(table.id, table.name, State.name, State.id))
    return sorted(db.execute(stmt).all(), key=lambda r: (r[2], r[1]))
