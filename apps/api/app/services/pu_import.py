"""Import the polling-unit master list from CSV.

Columns (header names are case-insensitive):
  required: pu_code, pu_name, ward_name, lga_name
  optional: lga_code, ward_code, registered_voters, latitude, longitude

pu_code ("031-12-02-006") is the key and the source of the LGA, ward and PU
codes. Every value is read as text; codes are never converted to numbers.
Good rows are upserted; rows with problems are left out and reported with
their line number so they can be fixed and imported again. Nothing is ever
deleted. A dry run reports exactly what an import would do.
"""

import csv
import io
import uuid
from dataclasses import dataclass, field

from geoalchemy2 import Geometry
from geoalchemy2.elements import WKTElement
from sqlalchemy import cast, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import parse_pu_code
from app.models.geography import LGA, PollingUnit, State, Ward
from app.services import audit

REQUIRED_COLUMNS = ("pu_code", "pu_name", "ward_name", "lga_name")
OPTIONAL_COLUMNS = (
    "lga_code",
    "ward_code",
    "registered_voters",
    "latitude",
    "longitude",
)
MAX_ERRORS_REPORTED = 200


class ImportFileError(ValueError):
    """The file as a whole cannot be read (encoding, missing columns)."""


@dataclass
class RowError:
    line: int
    pu_code: str
    message: str


@dataclass
class ImportResult:
    dry_run: bool
    rows: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    lgas_created: int = 0
    wards_created: int = 0
    not_in_file: int = 0
    rows_with_errors: int = 0
    errors: list[RowError] = field(default_factory=list)
    error_count: int = 0

    @property
    def ok(self) -> bool:
        return self.error_count == 0


@dataclass
class _Row:
    line: int
    full_code: str
    lga_code: str
    ward_code: str
    pu_code: str
    pu_name: str
    ward_name: str
    lga_name: str
    registered_voters: int | None
    lat: float | None
    lon: float | None


def decode_csv(content: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ImportFileError("The file is not a readable CSV (unknown encoding).")


# Other names people use for the same columns.
HEADER_ALIASES = {
    "reg_voters": "registered_voters",
    "registered": "registered_voters",
    "voters": "registered_voters",
    "lat": "latitude",
    "lng": "longitude",
    "lon": "longitude",
    "long": "longitude",
    "polling_unit_code": "pu_code",
    "polling_unit_name": "pu_name",
    "lga": "lga_name",
    "ward": "ward_name",
}


def normalise_header(name: str | None) -> str:
    key = (name or "").strip().lower().replace(" ", "_").replace("-", "_")
    return HEADER_ALIASES.get(key, key)


def read_rows(text: str) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    """CSV to (line number, {column: text}) with blank lines dropped."""
    reader = csv.reader(io.StringIO(text))
    try:
        header = [normalise_header(h) for h in next(reader)]
    except StopIteration:
        raise ImportFileError("The file is empty.")
    rows = []
    for index, values in enumerate(reader, start=2):
        if not any(v.strip() for v in values):
            continue
        rows.append(
            (
                index,
                {
                    header[i]: values[i].strip()
                    for i in range(min(len(header), len(values)))
                    if header[i]
                },
            )
        )
    return header, rows


def _clean_int(value: str) -> int | None:
    value = value.replace(",", "").strip()
    if value == "":
        return None
    if not value.isdigit():
        raise ValueError
    return int(value)


def _parse(line: int, raw: dict[str, str]) -> tuple[_Row | None, list[str]]:
    problems: list[str] = []
    code = raw.get("pu_code", "")
    parts = parse_pu_code(code)
    if parts is None:
        problems.append(
            f"PU code {code!r} is not in the form 31-12-02-006 "
            "(check that a spreadsheet has not removed leading zeros)."
        )
        return None, problems
    state_code, lga_code, ward_code, pu_code = parts
    if state_code != settings.state_code:
        problems.append(
            f"PU code {code} does not start with {settings.state_code} "
            f"({settings.state_name})."
        )

    for column, part in (("lga_code", lga_code), ("ward_code", ward_code)):
        given = raw.get(column, "")
        # These columns repeat what the PU code already says. A spreadsheet
        # may have dropped their leading zeros, so compare them padded.
        if given and (not given.isdigit() or given.zfill(2) != part):
            problems.append(
                f"{column} {given!r} does not match PU code {code}."
            )

    names = {}
    for column in ("pu_name", "ward_name", "lga_name"):
        names[column] = " ".join(raw.get(column, "").split())
        if not names[column]:
            problems.append(f"{column} is empty.")

    try:
        voters = _clean_int(raw.get("registered_voters", ""))
    except ValueError:
        voters = None
        problems.append(
            f"registered_voters {raw.get('registered_voters')!r} is not a "
            "whole number."
        )

    lat = lon = None
    lat_raw, lon_raw = raw.get("latitude", ""), raw.get("longitude", "")
    if lat_raw or lon_raw:
        try:
            lat, lon = float(lat_raw), float(lon_raw)
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError
        except ValueError:
            lat = lon = None
            problems.append(
                "latitude/longitude must both be given as decimal degrees."
            )

    if problems:
        return None, problems
    return (
        _Row(
            line=line,
            # Stored in the canonical form whichever form the file used.
            full_code="-".join(parts),
            lga_code=lga_code,
            ward_code=ward_code,
            pu_code=pu_code,
            pu_name=names["pu_name"],
            ward_name=names["ward_name"],
            lga_name=names["lga_name"],
            registered_voters=voters,
            lat=lat,
            lon=lon,
        ),
        [],
    )


def validate(content: bytes) -> tuple[list[_Row], list[RowError], int]:
    header, raw_rows = read_rows(decode_csv(content))
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise ImportFileError(
            "Missing column(s): " + ", ".join(missing)
            + ". Required: " + ", ".join(REQUIRED_COLUMNS) + "."
        )
    rows: list[_Row] = []
    errors: list[RowError] = []
    seen_codes: dict[str, int] = {}
    lga_names: dict[str, tuple[str, int]] = {}
    ward_names: dict[tuple[str, str], tuple[str, int]] = {}

    for line, raw in raw_rows:
        row, problems = _parse(line, raw)
        code = raw.get("pu_code", "")
        if row is not None:
            if row.full_code in seen_codes:
                problems.append(
                    f"PU code {row.full_code} appears twice (also line "
                    f"{seen_codes[row.full_code]})."
                )
            else:
                seen_codes[row.full_code] = line
            first = lga_names.setdefault(row.lga_code, (row.lga_name, line))
            if first[0].lower() != row.lga_name.lower():
                problems.append(
                    f"LGA {row.lga_code} is called {row.lga_name!r} here but "
                    f"{first[0]!r} on line {first[1]}."
                )
            key = (row.lga_code, row.ward_code)
            first = ward_names.setdefault(key, (row.ward_name, line))
            if first[0].lower() != row.ward_name.lower():
                problems.append(
                    f"Ward {row.lga_code}-{row.ward_code} is called "
                    f"{row.ward_name!r} here but {first[0]!r} on line "
                    f"{first[1]}."
                )
        if problems:
            errors.extend(RowError(line, code, p) for p in problems)
        elif row is not None:
            rows.append(row)
    return rows, errors, len(raw_rows)


def import_polling_units(
    db: Session,
    content: bytes,
    *,
    actor_id: uuid.UUID,
    dry_run: bool,
    filename: str | None = None,
    ip: str | None = None,
) -> ImportResult:
    rows, errors, total = validate(content)
    result = ImportResult(dry_run=dry_run, rows=total)
    result.error_count = len(errors)
    result.errors = errors[:MAX_ERRORS_REPORTED]
    result.rows_with_errors = len({e.line for e in errors})

    state = db.scalar(select(State).where(State.code == settings.state_code))
    if state is None:
        state = State(code=settings.state_code, name=settings.state_name)
        db.add(state)
        db.flush()

    lgas = {
        lga.code: lga
        for lga in db.scalars(select(LGA).where(LGA.state_id == state.id))
    }
    wards = {
        (lga_code, ward.code): ward
        for lga_code, lga in lgas.items()
        for ward in lga.wards
    }
    existing: dict[str, PollingUnit] = {
        pu.full_code: pu for pu in db.scalars(select(PollingUnit))
    }
    coords = {
        code: (lat, lon)
        for code, lat, lon in db.execute(
            select(
                PollingUnit.full_code,
                func.ST_Y(cast(PollingUnit.location, Geometry)),
                func.ST_X(cast(PollingUnit.location, Geometry)),
            ).where(PollingUnit.location.is_not(None))
        )
    }

    for row in rows:
        lga = lgas.get(row.lga_code)
        if lga is None:
            lga = LGA(state_id=state.id, code=row.lga_code, name=row.lga_name)
            db.add(lga)
            db.flush()
            lgas[row.lga_code] = lga
            result.lgas_created += 1
        elif lga.name != row.lga_name:
            lga.name = row.lga_name

        ward = wards.get((row.lga_code, row.ward_code))
        if ward is None:
            ward = Ward(lga_id=lga.id, code=row.ward_code, name=row.ward_name)
            db.add(ward)
            db.flush()
            wards[(row.lga_code, row.ward_code)] = ward
            result.wards_created += 1
        elif ward.name != row.ward_name:
            ward.name = row.ward_name

        location = (
            WKTElement(f"POINT({row.lon} {row.lat})", srid=4326)
            if row.lat is not None
            else None
        )
        pu = existing.pop(row.full_code, None)
        if pu is None:
            db.add(
                PollingUnit(
                    ward_id=ward.id,
                    code=row.pu_code,
                    full_code=row.full_code,
                    name=row.pu_name,
                    registered_voters=row.registered_voters,
                    location=location,
                )
            )
            result.created += 1
            continue

        changed = False
        if pu.name != row.pu_name:
            pu.name, changed = row.pu_name, True
        if (
            row.registered_voters is not None
            and pu.registered_voters != row.registered_voters
        ):
            pu.registered_voters, changed = row.registered_voters, True
        if location is not None:
            old = coords.get(row.full_code)
            if old is None or (
                abs(old[0] - row.lat) > 1e-7 or abs(old[1] - row.lon) > 1e-7
            ):
                pu.location, changed = location, True
        if not pu.is_active:
            pu.is_active, changed = True, True
        if changed:
            result.updated += 1
        else:
            result.unchanged += 1

    result.not_in_file = len(existing)

    if dry_run:
        db.rollback()
        return result

    audit.record(
        db,
        "polling_units.import",
        actor_id=actor_id,
        entity_type="polling_units",
        details={
            "filename": filename,
            "rows": result.rows,
            "created": result.created,
            "updated": result.updated,
            "unchanged": result.unchanged,
            "lgas_created": result.lgas_created,
            "wards_created": result.wards_created,
            "not_in_file": result.not_in_file,
            "rows_with_errors": result.rows_with_errors,
        },
        ip=ip,
    )
    db.commit()
    return result
