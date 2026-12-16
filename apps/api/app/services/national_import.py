"""National areas from the INEC-based workbook (sheet "ALL POLLING UNITS"), or
from the same columns exported to CSV (apps/api/seed/national/polling-units.csv,
which ships in the API image; the TOTALS VS INEC tab is read only from .xlsx).

Run it as a command (`python -m app.cli import-national --file ... [--dry-run]`),
never inside a web request: it reads ~177,000 rows and writes polling units in
batches, committing each batch and printing progress. Running it again changes
nothing that is already right (everything is matched by its key):

    state                   two-digit code (from the polling-unit code)
    zone                    code (NC, NE, NW, SE, SS, SW)
    senatorial district,    name, within the state
    federal / state
    constituency
    LGA                     state + two-digit LGA code
    ward                    LGA + two-digit ward code
    polling unit            full code "SS-LL-WW-PPP" (text, leading zeros kept)

Existing polling units (Plateau, with agents and results) keep their id and
everything attached; only names and links that differ are updated, and each
such change is listed in the report. Rows the CHECK column marks "Code shared"
or "Lettered code" are handled so: the first row with a shared code is
imported and listed for confirmation, a later row with the same code is held;
lettered codes are held. The Ebonyi rows whose state constituency says
Abakaliki North are imported and listed for confirmation.

A constituency may cross LGAs and senatorial districts, so a ward carries its
federal and state constituency; an LGA carries its senatorial district.
"""

from __future__ import annotations

import csv
import re
import time
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import insert, select, update
from sqlalchemy.orm import Session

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
from app.services import audit

SHEET = "ALL POLLING UNITS"
TOTALS_SHEET = "TOTALS VS INEC"
COLUMNS = ("STATE", "SENATORIAL DISTRICT", "FEDERAL CONSTITUENCY", "STATE CONSTITUENCY",
           "LGA", "Ward", "PU", "Delim", "ZONE", "CHECK")
ZONE_CODES = {
    "NORTH CENTRAL": "NC", "NORTH EAST": "NE", "NORTH WEST": "NW",
    "SOUTH EAST": "SE", "SOUTH SOUTH": "SS", "SOUTH WEST": "SW",
}
FCT = "FCT"
# INEC's name wins where the sheet differs, keyed by (state, name in the sheet):
# other states have councils with "Municipal" in the name, which stay as they are.
LGA_NAMES = {
    ("PLATEAU", "BARIKIN LADI"): ("BARKIN LADI", "INEC's spelling"),
    ("FCT", "MUNICIPAL"): ("ABUJA MUNICIPAL AREA COUNCIL", "INEC's name"),
}
HELD_SHARED = "Code shared with another polling unit (the first row with this code was imported)"
CONFIRM_SHARED = "code shared: confirm with INEC"
HELD_LETTERED = "Lettered code (not in INEC's 2021 list)"
CONFIRM_ABAKALIKI = "state constituency says Abakaliki North for a ward in Ebonyi LGA: confirm with INEC"
CODE = re.compile(r"^(\d{2})-(\d{2})-(\d{2})-(\d{3})$")
# INEC's national totals (polling units: June 2021 distribution).
INEC_TOTALS = {"polling_units": 176_846, "senatorial_districts": 109, "federal_constituencies": 360,
               "lgas": 774, "wards": 8_809, "state_constituencies": 1_019}
DEFAULT_BATCH = 5_000


# Curly quotes are the same name as straight ones ("QUA’AN" is "QUA'AN").
_QUOTES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "`": "'"})


def _clean(value) -> str:
    return " ".join(str(value).translate(_QUOTES).split()) if value is not None else ""


@dataclass
class Row:
    line: int  # spreadsheet line number
    state: str
    district: str
    federal: str
    assembly: str  # "" in the FCT
    lga: str
    ward: str
    pu: str
    code: str
    zone: str
    check: str
    state_code: str = ""
    lga_code: str = ""
    ward_code: str = ""
    pu_code: str = ""


@dataclass
class Held:
    row: Row
    reason: str


@dataclass
class Change:
    kind: str  # state, lga, ward, polling_unit, ...
    key: str
    field: str
    was: str
    now: str
    why: str = ""


@dataclass
class Plan:
    rows: list[Row]
    held: list[Held]
    confirm: list[Held]  # imported, but to confirm (row and reason)
    problems: list[tuple[Row | None, str]]
    spelling: list[Change]
    # Filled by planning against the database.
    creates: Counter = field(default_factory=Counter)
    changes: list[Change] = field(default_factory=list)
    unchanged_pus: int = 0
    case_only: Counter = field(default_factory=Counter)
    # A link that was empty and is now set (not a change to what was there).
    filled: Counter = field(default_factory=Counter)


# --- Reading ---------------------------------------------------------------------------------


def read_source(path: str | Path) -> tuple[list[Row], list[dict]]:
    """The rows from a .csv (no TOTALS VS INEC rows) or a .xlsx workbook."""
    if Path(path).suffix.lower() == ".csv":
        return read_csv(path), []
    return read_workbook(path)


def _rows(it, where: str) -> list[Row]:
    header = [_clean(h) for h in next(it, ())]
    missing = [c for c in COLUMNS if c not in header]
    if missing:
        raise ValueError(f"{where} is missing column(s): {', '.join(missing)}")
    at = {c: header.index(c) for c in COLUMNS}
    rows = []
    for line, raw in enumerate(it, start=2):
        get = lambda c: _clean(raw[at[c]]) if at[c] < len(raw) else ""  # noqa: E731
        if not any(_clean(v) for v in raw):
            continue
        rows.append(Row(line=line, state=get("STATE").upper(), district=get("SENATORIAL DISTRICT").upper(),
                        federal=get("FEDERAL CONSTITUENCY").upper(), assembly=get("STATE CONSTITUENCY").upper(),
                        lga=get("LGA").upper(), ward=get("Ward").upper(), pu=get("PU"), code=get("Delim"),
                        zone=get("ZONE").upper(), check=get("CHECK")))
    return rows


def read_csv(path: str | Path) -> list[Row]:
    """The ALL POLLING UNITS columns exported to CSV (UTF-8; codes as text).
    Line numbers are the sheet's (header on line 1), as in the workbook."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        return _rows(iter(csv.reader(f)), Path(path).name)


def read_workbook(path: str | Path) -> tuple[list[Row], list[dict]]:
    """The polling-unit rows and the TOTALS VS INEC rows (as dicts)."""
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = _rows(wb[SHEET].iter_rows(values_only=True), f"Sheet {SHEET!r}")
        totals = []
        if TOTALS_SHEET in wb.sheetnames:
            trs = list(wb[TOTALS_SHEET].iter_rows(values_only=True))
            head_at = next((i for i, r in enumerate(trs) if r and _clean(r[0]) == "STATE"), None)
            if head_at is not None:
                head = [_clean(h) for h in trs[head_at]]
                for r in trs[head_at + 1:]:
                    if r and _clean(r[0]) and _clean(r[0]) != "TOTAL":
                        totals.append({h: r[i] for i, h in enumerate(head) if h and i < len(r)})
        return rows, totals
    finally:
        wb.close()


def plan_rows(rows: list[Row]) -> Plan:
    """Hold, fix spelling and check the hierarchy. No database."""
    held, confirm, keep, problems, spelling = [], [], [], [], []
    renamed = set()
    shared_seen: set[str] = set()
    for r in rows:
        shared = "code shared" in r.check.lower()
        if shared:
            # The first row with a shared code is imported (to confirm with
            # INEC); any later row with the same code is held.
            if r.code in shared_seen:
                held.append(Held(r, HELD_SHARED))
                continue
            shared_seen.add(r.code)
        if "lettered code" in r.check.lower() or re.search(r"[A-Za-z]$", r.code):
            held.append(Held(r, HELD_LETTERED))
            continue
        m = CODE.match(r.code)
        if not m:
            held.append(Held(r, f"Polling-unit code {r.code!r} is not SS-LL-WW-PPP"))
            continue
        r.state_code, r.lga_code, r.ward_code, r.pu_code = m.groups()
        if (r.state, r.lga) in LGA_NAMES:
            name, why = LGA_NAMES[(r.state, r.lga)]
            if (r.state, r.lga) not in renamed:
                renamed.add((r.state, r.lga))
                spelling.append(Change("lga", f"{r.state} / {r.state_code}-{r.lga_code}", "name", r.lga, name, why))
            r.lga = name
        if shared:
            confirm.append(Held(r, CONFIRM_SHARED))
        if "abakaliki north" in r.check.lower():
            confirm.append(Held(r, CONFIRM_ABAKALIKI))
        keep.append(r)

    # Codes must be unique among the rows we import.
    by_code = defaultdict(list)
    for r in keep:
        by_code[r.code].append(r)
    dupes = {c for c, rs in by_code.items() if len(rs) > 1}
    if dupes:
        for c in sorted(dupes):
            for r in by_code[c]:
                held.append(Held(r, "Code repeated in the sheet (no CHECK note)"))
        keep = [r for r in keep if r.code not in dupes]

    # The hierarchy: one value per key, or the row breaks it.
    def one(key_fn, value_fn, what):
        seen: dict = {}
        for r in keep:
            k, v = key_fn(r), value_fn(r)
            if k in seen and seen[k][0] != v:
                problems.append((r, f"{what}: {v!r} here, {seen[k][0]!r} on line {seen[k][1]}"))
            else:
                seen.setdefault(k, (v, r.line))

    one(lambda r: r.state, lambda r: r.state_code, "State has more than one code")
    one(lambda r: r.state_code, lambda r: r.state, "State code used for more than one state")
    one(lambda r: r.state, lambda r: r.zone, "State in more than one zone")
    one(lambda r: (r.state, r.lga_code), lambda r: r.lga, "LGA code with more than one name")
    one(lambda r: (r.state, r.lga), lambda r: r.lga_code, "LGA name with more than one code")
    one(lambda r: (r.state, r.lga_code), lambda r: r.district, "LGA in more than one senatorial district")
    one(lambda r: (r.state, r.lga_code, r.ward_code), lambda r: r.ward, "Ward code with more than one name")
    one(lambda r: (r.state, r.lga_code, r.ward_code), lambda r: r.federal, "Ward in more than one federal constituency")
    one(lambda r: (r.state, r.lga_code, r.ward_code), lambda r: r.assembly, "Ward in more than one state constituency")
    for r in keep:
        if r.zone not in ZONE_CODES:
            problems.append((r, f"Unknown zone {r.zone!r}"))
        if r.state == FCT and r.assembly:
            problems.append((r, "The FCT has no state constituency"))
        if r.state != FCT and not r.assembly:
            problems.append((r, "State constituency missing"))
        if not (r.district and r.federal and r.lga and r.ward and r.pu):
            problems.append((r, "A name is missing"))
    return Plan(rows=keep, held=held, confirm=confirm, problems=problems, spelling=spelling)


# --- Planning against the database and importing -----------------------------------------------


def _same(a: str | None, b: str | None) -> bool:
    """The same name, whatever the quote style ("QUA’AN" = "QUA'AN" = "QUA`AN")."""
    return _clean(a) == _clean(b)


def _case_only(a: str | None, b: str | None) -> bool:
    return not _same(a, b) and _clean(a).casefold() == _clean(b).casefold()


def import_national(
    db: Session, plan: Plan, *, dry_run: bool, batch_size: int = DEFAULT_BATCH,
    progress: Callable[[str], None] = print, source: str | None = None,
) -> Plan:
    """Plan against the database; unless dry_run, write it in batches (each
    batch committed). Refuses to write while the hierarchy has problems."""
    rows = plan.rows
    _name_cache.clear()
    t0 = time.monotonic()
    say = lambda msg: progress(f"[{time.monotonic() - t0:6.1f}s] {msg}")  # noqa: E731

    # What is there now.
    zones = {z.code: z for z in db.scalars(select(GeopoliticalZone))}
    states = {s.code: s for s in db.scalars(select(State))}
    districts = {(d.state_id, d.code): d for d in db.scalars(select(SenatorialDistrict))}
    federals = {(f.state_id, f.code): f for f in db.scalars(select(FederalConstituency))}
    assemblies = {(a.state_id, a.code): a for a in db.scalars(select(StateConstituency))}
    lgas = {(l.state_id, l.code): l for l in db.scalars(select(LGA))}
    wards = {(w.lga_id, w.code): w for w in db.scalars(select(Ward))}
    pus = {code: (pid, wid, pcode, name) for pid, wid, pcode, name, code in db.execute(
        select(PollingUnit.id, PollingUnit.ward_id, PollingUnit.code, PollingUnit.name, PollingUnit.full_code))}
    say(f"read the database: {len(states)} states, {len(lgas)} LGAs, {len(wards)} wards, {len(pus):,} polling units")

    changes: list[Change] = []
    spelled = {(c.key.split(" / ")[0], c.now): c.why for c in plan.spelling}
    creates: Counter = Counter()
    case_only: Counter = Counter()
    filled: Counter = Counter()
    new_rows: dict[str, list[dict]] = defaultdict(list)

    def note(kind, key, fld, was, now, why=""):
        if _case_only(was, now):
            case_only[kind] += 1
            return False
        changes.append(Change(kind, key, fld, str(was or ""), str(now or ""), why))
        return True

    # Zones.
    for name, code in ZONE_CODES.items():
        if code not in zones:
            z = GeopoliticalZone(id=uuid.uuid4(), code=code, name=name)
            zones[code] = z
            new_rows["zones"].append({"id": z.id, "code": code, "name": name})
            creates["zones"] += 1

    # States (two-digit code from the polling-unit code).
    first = {}
    for r in rows:
        first.setdefault(r.state_code, r)
    state_updates = []
    for code, r in sorted(first.items()):
        zone = zones[ZONE_CODES[r.zone]]
        s = states.get(code)
        if s is None:
            s = State(id=uuid.uuid4(), code=code, name=r.state, zone_id=zone.id)
            states[code] = s
            new_rows["states"].append({"id": s.id, "code": code, "name": r.state, "zone_id": zone.id})
            creates["states"] += 1
        else:
            fields = {}
            if not _same(s.name, r.state) and note("state", code, "name", s.name, r.state):
                fields["name"] = r.state
            if s.zone_id != zone.id:
                if s.zone_id is not None:
                    note("state", code, "zone", s.zone_id, zone.code)
                else:
                    filled["state: zone"] += 1
                fields["zone_id"] = zone.id
            if fields:
                state_updates.append((s.id, fields))

    def area(cache, table_key, model, state_id, name):
        obj = cache.get((state_id, name))
        if obj is None:
            obj = model(id=uuid.uuid4(), state_id=state_id, code=name, name=name)
            cache[(state_id, name)] = obj
            new_rows[table_key].append({"id": obj.id, "state_id": state_id, "code": name, "name": name})
            creates[table_key] += 1
        return obj

    # Areas, LGAs and wards.
    lga_rows: dict[tuple, Row] = {}
    lga_federals: dict[tuple, set] = defaultdict(set)
    ward_rows: dict[tuple, Row] = {}
    for r in rows:
        lga_rows.setdefault((r.state_code, r.lga_code), r)
        ward_rows.setdefault((r.state_code, r.lga_code, r.ward_code), r)
        lga_federals[(r.state_code, r.lga_code)].add(r.federal)
    lga_updates, ward_updates = [], []
    for (sc, lc), r in sorted(lga_rows.items()):
        s = states[sc]
        d = area(districts, "senatorial_districts", SenatorialDistrict, s.id, r.district)
        feds = lga_federals[(sc, lc)]
        whole = area(federals, "federal_constituencies", FederalConstituency, s.id, next(iter(feds))) if len(feds) == 1 else None
        lga = lgas.get((s.id, lc))
        key = f"{r.state} / {sc}-{lc}"
        if lga is None:
            lga = LGA(id=uuid.uuid4(), state_id=s.id, code=lc, name=r.lga)
            lgas[(s.id, lc)] = lga
            new_rows["lgas"].append({"id": lga.id, "state_id": s.id, "code": lc, "name": r.lga,
                                     "senatorial_district_id": d.id,
                                     "federal_constituency_id": whole.id if whole else None})
            creates["lgas"] += 1
        else:
            fields = {}
            why = spelled.get((r.state, r.lga), "")
            if not _same(lga.name, r.lga) and note("lga", key, "name", lga.name, r.lga, why):
                fields["name"] = r.lga
            if lga.senatorial_district_id != d.id:
                if lga.senatorial_district_id is not None:
                    note("lga", key, "senatorial district", _name_of(db, SenatorialDistrict, lga.senatorial_district_id), d.name)
                else:
                    filled["LGA: senatorial district"] += 1
                fields["senatorial_district_id"] = d.id
            want = whole.id if whole else None
            if lga.federal_constituency_id != want:
                if lga.federal_constituency_id is None:
                    filled["LGA: federal constituency"] += 1
                else:
                    note("lga", key, "federal constituency (whole LGA)",
                         _name_of(db, FederalConstituency, lga.federal_constituency_id),
                         whole.name if whole else "(none: the LGA is in more than one)")
                fields["federal_constituency_id"] = want
            if fields:
                lga_updates.append((lga.id, fields))
    for (sc, lc, wc), r in sorted(ward_rows.items()):
        s = states[sc]
        lga = lgas[(s.id, lc)]
        f = area(federals, "federal_constituencies", FederalConstituency, s.id, r.federal)
        a = area(assemblies, "state_constituencies", StateConstituency, s.id, r.assembly) if r.assembly else None
        w = wards.get((lga.id, wc))
        key = f"{r.state} / {sc}-{lc}-{wc}"
        if w is None:
            w = Ward(id=uuid.uuid4(), lga_id=lga.id, code=wc, name=r.ward)
            wards[(lga.id, wc)] = w
            new_rows["wards"].append({"id": w.id, "lga_id": lga.id, "code": wc, "name": r.ward,
                                      "federal_constituency_id": f.id, "state_constituency_id": a.id if a else None})
            creates["wards"] += 1
        else:
            fields = {}
            if not _same(w.name, r.ward) and note("ward", key, "name", w.name, r.ward):
                fields["name"] = r.ward
            if w.federal_constituency_id != f.id:
                if w.federal_constituency_id is not None:
                    note("ward", key, "federal constituency", _name_of(db, FederalConstituency, w.federal_constituency_id), f.name)
                else:
                    filled["ward: federal constituency"] += 1
                fields["federal_constituency_id"] = f.id
            want = a.id if a else None
            if w.state_constituency_id != want:
                if w.state_constituency_id is None:
                    filled["ward: state constituency"] += 1
                else:
                    note("ward", key, "state constituency", _name_of(db, StateConstituency, w.state_constituency_id),
                         a.name if a else "(none)")
                fields["state_constituency_id"] = want
            if fields:
                ward_updates.append((w.id, fields))

    # Polling units.
    new_pus, pu_updates, unchanged = [], [], 0
    for r in rows:
        w = wards[(lgas[(states[r.state_code].id, r.lga_code)].id, r.ward_code)]
        have = pus.get(r.code)
        if have is None:
            new_pus.append({"id": uuid.uuid4(), "ward_id": w.id, "code": r.pu_code, "full_code": r.code, "name": r.pu})
            continue
        pid, wid, pcode, name = have
        fields = {}
        if wid != w.id:
            note("polling_unit", r.code, "ward", _ward_label(db, wid), f"{r.ward} ({r.state_code}-{r.lga_code}-{r.ward_code})")
            fields["ward_id"] = w.id
        if pcode != r.pu_code:
            fields["code"] = r.pu_code
        if not _same(name, r.pu) and note("polling_unit", r.code, "name", name, r.pu):
            fields["name"] = r.pu
        if fields:
            pu_updates.append((pid, fields))
        else:
            unchanged += 1
    creates["polling_units"] = len(new_pus)
    plan.creates, plan.changes, plan.unchanged_pus, plan.case_only = creates, changes, unchanged, case_only
    plan.filled = filled
    say(f"planned: new {dict(creates)}; {len(pu_updates)} polling units to update, {unchanged:,} unchanged; "
        f"{len(state_updates)} states, {len(lga_updates)} LGAs, {len(ward_updates)} wards to update")

    if dry_run:
        db.rollback()
        return plan
    if plan.problems:
        db.rollback()
        raise ValueError(f"{len(plan.problems)} row(s) break the hierarchy; nothing was written. See the report.")

    def bulk(model, items, label):
        for i in range(0, len(items), batch_size):
            db.execute(insert(model), items[i:i + batch_size])
            db.commit()
            say(f"{label}: {min(i + batch_size, len(items)):,} / {len(items):,}")

    def updates(model, items, label):
        for i in range(0, len(items), batch_size):
            for oid, fields in items[i:i + batch_size]:
                db.execute(update(model).where(model.id == oid).values(**fields))
            db.commit()
            say(f"{label} updated: {min(i + batch_size, len(items)):,} / {len(items):,}")

    bulk(GeopoliticalZone, new_rows["zones"], "zones")
    bulk(State, new_rows["states"], "states")
    updates(State, state_updates, "states")
    bulk(SenatorialDistrict, new_rows["senatorial_districts"], "senatorial districts")
    bulk(FederalConstituency, new_rows["federal_constituencies"], "federal constituencies")
    bulk(StateConstituency, new_rows["state_constituencies"], "state constituencies")
    bulk(LGA, new_rows["lgas"], "LGAs")
    updates(LGA, lga_updates, "LGAs")
    bulk(Ward, new_rows["wards"], "wards")
    updates(Ward, ward_updates, "wards")
    bulk(PollingUnit, new_pus, "polling units")
    updates(PollingUnit, pu_updates, "polling units")
    audit.record(db, "geography.national_import", actor_id=None, entity_type="geography", details={
        "source": source, "rows": len(rows), "held": len(plan.held), "needs_confirmation": len(plan.confirm),
        "created": dict(creates), "changes": len(changes), "filled": dict(filled), "polling_units_unchanged": unchanged,
    })
    db.commit()
    say("done")
    return plan


_name_cache: dict = {}


def _name_of(db: Session, model, oid) -> str:
    if (model, oid) not in _name_cache:
        obj = db.get(model, oid)
        _name_cache[(model, oid)] = obj.name if obj else str(oid)
    return _name_cache[(model, oid)]


def _ward_label(db: Session, ward_id) -> str:
    w = db.get(Ward, ward_id)
    return f"{w.name} ({w.lga.state.code}-{w.lga.code}-{w.code})" if w else str(ward_id)


# --- Validation from the database --------------------------------------------------------------


def validation(db: Session, totals: list[dict]) -> dict:
    """Counts per state from the database, compared with the TOTALS VS INEC tab,
    the national totals against INEC, and the hierarchy checks."""
    from sqlalchemy import text

    q = lambda sql: db.execute(text(sql)).all()  # noqa: E731
    keys = ("code", "name", "zone", "pus", "lgas", "wards", "districts", "federal", "assembly")
    per_state = {r[0]: dict(zip(keys, r)) for r in q("""
        SELECT s.code, s.name, z.code,
          (SELECT count(*) FROM polling_units p JOIN wards w ON w.id = p.ward_id JOIN lgas l ON l.id = w.lga_id WHERE l.state_id = s.id),
          (SELECT count(*) FROM lgas l WHERE l.state_id = s.id),
          (SELECT count(*) FROM wards w JOIN lgas l ON l.id = w.lga_id WHERE l.state_id = s.id),
          (SELECT count(*) FROM senatorial_districts d WHERE d.state_id = s.id),
          (SELECT count(*) FROM federal_constituencies f WHERE f.state_id = s.id),
          (SELECT count(*) FROM state_constituencies a WHERE a.state_id = s.id)
        FROM states s LEFT JOIN geopolitical_zones z ON z.id = s.zone_id ORDER BY s.name""")}
    by_name = {t.get("STATE", "").strip().upper(): t for t in totals}
    states = []
    for row in per_state.values():
        t = by_name.get(str(row["name"]).upper(), {})
        row |= {"inec_pus": t.get("PUs INEC 2021"), "inec_districts": t.get("SEN. DISTRICTS"),
                "inec_federal": t.get("FED. CONST."), "inec_assembly": t.get("ASSEMBLY SEATS NOW (INEC)"),
                "note": t.get("NOTE") or ""}
        states.append(row)
    national = {k: sum(int(s[k] or 0) for s in states) for k in ("pus", "lgas", "wards", "districts", "federal", "assembly")}
    checks = {
        "Ward's federal constituency is in another state": q("""
            SELECT w.id FROM wards w JOIN lgas l ON l.id = w.lga_id JOIN federal_constituencies f ON f.id = w.federal_constituency_id
            WHERE f.state_id <> l.state_id"""),
        "Ward's state constituency is in another state": q("""
            SELECT w.id FROM wards w JOIN lgas l ON l.id = w.lga_id JOIN state_constituencies a ON a.id = w.state_constituency_id
            WHERE a.state_id <> l.state_id"""),
        "LGA's senatorial district is in another state": q("""
            SELECT l.id FROM lgas l JOIN senatorial_districts d ON d.id = l.senatorial_district_id WHERE d.state_id <> l.state_id"""),
        "LGA without a senatorial district": q("SELECT id FROM lgas WHERE senatorial_district_id IS NULL"),
        "Ward without a federal constituency": q("SELECT id FROM wards WHERE federal_constituency_id IS NULL"),
        "Ward outside the FCT without a state constituency": q("""
            SELECT w.id FROM wards w JOIN lgas l ON l.id = w.lga_id JOIN states s ON s.id = l.state_id
            WHERE s.name <> 'FCT' AND w.state_constituency_id IS NULL"""),
        "FCT ward with a state constituency": q("""
            SELECT w.id FROM wards w JOIN lgas l ON l.id = w.lga_id JOIN states s ON s.id = l.state_id
            WHERE s.name = 'FCT' AND w.state_constituency_id IS NOT NULL"""),
        "State without a zone": q("SELECT id FROM states WHERE zone_id IS NULL"),
        "Polling-unit code not SS-LL-WW-PPP": q(r"SELECT id FROM polling_units WHERE full_code !~ '^[0-9]{2}-[0-9]{2}-[0-9]{2}-[0-9]{3}$'"),
    }
    crossing = {
        "federal constituencies in more than one senatorial district": q("""
            SELECT f.name, s.name, count(DISTINCT l.senatorial_district_id) FROM wards w JOIN lgas l ON l.id = w.lga_id
            JOIN federal_constituencies f ON f.id = w.federal_constituency_id JOIN states s ON s.id = f.state_id
            GROUP BY f.name, s.name HAVING count(DISTINCT l.senatorial_district_id) > 1 ORDER BY s.name, f.name"""),
        "state constituencies in more than one LGA": q("""
            SELECT a.name, s.name, count(DISTINCT w.lga_id) FROM wards w JOIN state_constituencies a ON a.id = w.state_constituency_id
            JOIN states s ON s.id = a.state_id GROUP BY a.name, s.name HAVING count(DISTINCT w.lga_id) > 1 ORDER BY s.name, a.name"""),
        "LGAs split between federal constituencies": q("""
            SELECT l.name, s.name, count(DISTINCT w.federal_constituency_id) FROM wards w JOIN lgas l ON l.id = w.lga_id
            JOIN states s ON s.id = l.state_id GROUP BY l.name, s.name HAVING count(DISTINCT w.federal_constituency_id) > 1
            ORDER BY s.name, l.name"""),
    }
    return {"states": states, "national": national, "checks": {k: len(v) for k, v in checks.items()},
            "check_ids": {k: [str(r[0]) for r in v[:50]] for k, v in checks.items()},
            "crossing": {k: [tuple(r) for r in v] for k, v in crossing.items()}}


# --- Report files ---------------------------------------------------------------------------------


def write_reports(out: Path, plan: Plan, valid: dict | None, *, dry_run: bool, seconds: float,
                  source: str | None = None) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    files = []

    def write(name, header, rows):
        p = out / name
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(rows)
        files.append(p)

    write("held-rows.csv", ["sheet_line", "state", "lga", "ward", "polling_unit", "code", "reason", "check_note"],
          [[h.row.line, h.row.state, h.row.lga, h.row.ward, h.row.pu, h.row.code, h.reason, h.row.check] for h in plan.held])
    write("needs-confirmation.csv", ["sheet_line", "state", "lga", "ward", "polling_unit", "code", "state_constituency",
                                     "reason", "check_note"],
          [[c.row.line, c.row.state, c.row.lga, c.row.ward, c.row.pu, c.row.code, c.row.assembly, c.reason, c.row.check]
           for c in plan.confirm])
    write("changes.csv", ["kind", "key", "field", "was", "now", "why"],
          [[c.kind, c.key, c.field, c.was, c.now, c.why] for c in plan.changes])
    write("hierarchy-problems.csv", ["sheet_line", "code", "problem"],
          [[r.line if r else "", r.code if r else "", why] for r, why in plan.problems])
    if valid:
        write("validation-by-state.csv",
              ["state", "code", "zone", "pus", "inec_pus_2021", "lgas", "wards", "senatorial_districts", "inec_districts",
               "federal_constituencies", "inec_federal", "state_constituencies", "inec_assembly_now", "note"],
              [[s["name"], s["code"], s["zone"], s["pus"], s["inec_pus"], s["lgas"], s["wards"], s["districts"],
                s["inec_districts"], s["federal"], s["inec_federal"], s["assembly"], s["inec_assembly"], s["note"]]
               for s in valid["states"]])
        write("crossing-boundaries.csv", ["kind", "name", "state", "count"],
              [[k, *r] for k, rows in valid["crossing"].items() for r in rows])
    held_by = Counter((h.row.state, h.reason) for h in plan.held)
    lines = [f"# National areas import ({'dry run' if dry_run else 'imported'})", "",
             *([f"Source: {source}", ""] if source else []),
             f"Time: {seconds:.1f} s. Rows read: {len(plan.rows) + len(plan.held):,}; imported: {len(plan.rows):,}; "
             f"held: {len(plan.held)}; needs confirmation: {len(plan.confirm)}.", "",
             "## Names: INEC's wins", "",
             *(f"- {c.key}: the sheet says {c.was!r}; imported as {c.now!r} ({c.why})" for c in plan.spelling), "",
             "## Created", "", *(f"- {k}: {v:,}" for k, v in plan.creates.items()), "",
             f"## Changes to existing records ({len(plan.changes)}; full list in changes.csv)", "",
             *(f"- {c.kind} {c.key}: {c.field} {c.was!r} -> {c.now!r} {c.why}".rstrip() for c in plan.changes[:40]),
             "", f"Polling units already right: {plan.unchanged_pus:,}. Case-only name differences left as they are: "
             f"{dict(plan.case_only) or 0}.", "",
             "## Filled in where empty (not changes)", "",
             *(f"- {k}: {v:,}" for k, v in sorted(plan.filled.items())), *([] if plan.filled else ["- none"]), "",
             "## Held rows by state and reason", "", *(f"- {s}: {n} x {why}" for (s, why), n in sorted(held_by.items())), "",
             "## Imported, to confirm with INEC (by state and reason)", "",
             *(f"- {s}: {n} x {why}" for (s, why), n in sorted(Counter((c.row.state, c.reason) for c in plan.confirm).items())), "",
             f"## Hierarchy problems in the sheet: {len(plan.problems)}", ""]
    if valid:
        n = valid["national"]
        lines += ["## National totals (database) against INEC", "",
                  "| | Imported | INEC |", "|---|---|---|",
                  f"| Polling units | {n['pus']:,} | {INEC_TOTALS['polling_units']:,} |",
                  f"| Senatorial districts | {n['districts']} | {INEC_TOTALS['senatorial_districts']} |",
                  f"| Federal constituencies | {n['federal']} | {INEC_TOTALS['federal_constituencies']} |",
                  f"| LGAs | {n['lgas']} | {INEC_TOTALS['lgas']} |",
                  f"| Wards | {n['wards']:,} | {INEC_TOTALS['wards']:,} |",
                  f"| State constituencies | {n['assembly']:,} | {INEC_TOTALS['state_constituencies']:,} (sheet has 1,010) |", "",
                  *([] if any(s["inec_pus"] for s in valid["states"]) else
                    ["Per state against INEC: not checked (the source has no TOTALS VS INEC tab; the national "
                     "totals above are checked). validation-by-state.csv has the database counts.", ""]),
                  "## Hierarchy checks (database)", "", *(f"- {k}: {v}" for k, v in valid["checks"].items()), "",
                  "## Crossing boundaries (allowed; listed for information)", "",
                  *(f"- {k}: {len(v)}" for k, v in valid["crossing"].items()), ""]
    p = out / "report.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    files.append(p)
    return files


# --- Assembly seats: a new state constituency, and wards moved into it --------------------------


@dataclass
class MovePlan:
    state: State
    name: str
    created: bool
    moves: list[tuple[Ward, str]]  # ward, from constituency name


def move_wards_to_new_constituency(
    db: Session, *, state_code: str, name: str, ward_codes: list[str], dry_run: bool,
    actor_id: uuid.UUID | None = None,
) -> MovePlan:
    """Create a state constituency (if it is not there) and move the named
    wards ("SS-LL-WW") into it. Audited. Nothing is written on a dry run."""
    name = " ".join(name.split()).upper()
    if not name:
        raise ValueError("Give the constituency a name.")
    state = db.scalar(select(State).where(State.code == state_code))
    if state is None:
        raise ValueError(f"No state with code {state_code!r}.")
    if state.name == FCT:
        raise ValueError("The FCT has no state constituencies.")
    moves = []
    for code in ward_codes:
        m = re.fullmatch(r"(\d{2})-(\d{2})-(\d{2})", code.strip())
        if not m or m.group(1) != state_code:
            raise ValueError(f"Ward code {code!r} is not {state_code}-LL-WW.")
        ward = db.scalar(select(Ward).join(LGA).where(LGA.state_id == state.id, LGA.code == m.group(2), Ward.code == m.group(3)))
        if ward is None:
            raise ValueError(f"No ward {code} in {state.name}.")
        moves.append((ward, ward.state_constituency.name if ward.state_constituency else "(none)"))
    if not moves:
        raise ValueError("Name at least one ward to move.")
    sc = db.scalar(select(StateConstituency).where(StateConstituency.state_id == state.id, StateConstituency.code == name))
    created = sc is None
    if dry_run:
        db.rollback()
        return MovePlan(state, name, created, moves)
    if created:
        sc = StateConstituency(id=uuid.uuid4(), state_id=state.id, code=name, name=name)
        db.add(sc)
        db.flush()
        audit.record(db, "geography.state_constituency_created", actor_id=actor_id, entity_type="state_constituency",
                     entity_id=sc.id, details={"state": state.name, "name": name})
    for ward, _ in moves:
        ward.state_constituency_id = sc.id
    audit.record(db, "geography.wards_moved", actor_id=actor_id, entity_type="state_constituency", entity_id=sc.id,
                 details={"state": state.name, "to": name,
                          "wards": [{"code": f"{state_code}-{w.lga.code}-{w.code}", "name": w.name, "from": was}
                                    for w, was in moves]})
    db.commit()
    return MovePlan(state, name, created, moves)
