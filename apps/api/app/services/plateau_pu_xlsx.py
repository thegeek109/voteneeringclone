"""Validated, idempotent importer for Plateau's INEC Excel workbook."""

from collections import Counter
from pathlib import Path
import re

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import canonical_state_code
from app.models.geography import FederalConstituency, LGA, PollingUnit, SenatorialDistrict, State, Ward

DELIM = re.compile(r"^(\d{2})-(\d{2})-(\d{2})-(\d{3})$")
HEADERS = ("STATE", "SENATORIAL DISTRICT", "FEDERAL CONSTITUENCY", "LGA", "Ward", "PU", "Delim")


def clean(value) -> str:
    if value is None:
        return ""
    return " ".join(str(value).replace("’", "'").replace("‘", "'").split())


def read_xlsx(path: str | Path):
    workbook = load_workbook(path, read_only=True, data_only=True)
    records, problems, seen, mappings = [], [], set(), {}
    try:
        sheet = workbook.active
        rows = sheet.iter_rows(values_only=True)
        headers = [clean(value) for value in next(rows, ())]
        missing = [header for header in HEADERS if header not in headers]
        if missing:
            return [], ["Missing column(s): " + ", ".join(missing)], {}
        positions = {header: headers.index(header) for header in HEADERS}
        for line, cells in enumerate(rows, start=2):
            if not any(clean(value) for value in cells):
                continue
            row = {key: clean(cells[pos]) if pos < len(cells) else "" for key, pos in positions.items()}
            match = DELIM.fullmatch(row["Delim"])
            if not match:
                problems.append(f"Row {line}: malformed Delim {row['Delim']!r}")
                continue
            if row["Delim"] in seen:
                problems.append(f"Row {line}: duplicate Delim {row['Delim']}")
            seen.add(row["Delim"])
            state, lga, ward, pu = match.groups()
            if not all(row[k] for k in ("STATE", "SENATORIAL DISTRICT", "FEDERAL CONSTITUENCY", "LGA", "Ward", "PU")):
                problems.append(f"Row {line}: a required name is blank")
                continue
            mapping = (row["SENATORIAL DISTRICT"], row["FEDERAL CONSTITUENCY"])
            if row["LGA"] in mappings and mappings[row["LGA"]] != mapping:
                problems.append(f"Row {line}: LGA {row['LGA']} maps to multiple districts or constituencies")
            mappings[row["LGA"]] = mapping
            records.append((row, state, lga, ward, pu))
    finally:
        workbook.close()
    return records, problems, mappings


def import_xlsx(db: Session, path: str | Path, *, dry_run: bool = True):
    records, problems, _ = read_xlsx(path)
    counts = {
        "polling_units": len(records),
        "wards": len({(r["LGA"], ward) for r, _, _, ward, _ in records}),
        "lgas": len({r["LGA"] for r, *_ in records}),
        "districts": len({r["SENATORIAL DISTRICT"] for r, *_ in records}),
        "constituencies": len({r["FEDERAL CONSTITUENCY"] for r, *_ in records}),
        "per_lga": dict(sorted(Counter(r["LGA"] for r, *_ in records).items())),
    }
    # One state row whichever importer runs first: both use the canonical code.
    state_codes = sorted({canonical_state_code(state) for _, state, *_ in records})
    if state_codes and state_codes != [settings.state_code]:
        problems.append(
            f"The workbook is for state code(s) {', '.join(state_codes)}; "
            f"this system is set up for {settings.state_code} ({settings.state_name})."
        )
    if problems:
        db.rollback()
        return counts, problems
    if dry_run:
        db.rollback()
        return counts, []

    state_code = settings.state_code
    state = db.scalar(select(State).where(State.code == state_code))
    if state is None:
        state = State(code=state_code, name=records[0][0]["STATE"])
        db.add(state)
        db.flush()
    district_cache, constituency_cache, lga_cache, ward_cache = {}, {}, {}, {}
    for row, _, lga_code, ward_code, pu_code in records:
        district_name, constituency_name = row["SENATORIAL DISTRICT"], row["FEDERAL CONSTITUENCY"]
        district = district_cache.get(district_name)
        if district is None:
            district = db.scalar(select(SenatorialDistrict).where(SenatorialDistrict.state_id == state.id, SenatorialDistrict.name == district_name))
            if district is None:
                district = SenatorialDistrict(state_id=state.id, code=district_name, name=district_name)
                db.add(district)
                db.flush()
            district_cache[district_name] = district
        constituency = constituency_cache.get(constituency_name)
        if constituency is None:
            constituency = db.scalar(select(FederalConstituency).where(FederalConstituency.state_id == state.id, FederalConstituency.name == constituency_name))
            if constituency is None:
                constituency = FederalConstituency(state_id=state.id, code=constituency_name, name=constituency_name)
                db.add(constituency)
                db.flush()
            constituency_cache[constituency_name] = constituency
        lga = lga_cache.get(lga_code)
        if lga is None:
            lga = db.scalar(select(LGA).where(LGA.state_id == state.id, LGA.code == lga_code))
            if lga is None:
                lga = LGA(state_id=state.id, code=lga_code, name=row["LGA"])
                db.add(lga)
                db.flush()
            lga_cache[lga_code] = lga
        lga.name = row["LGA"]
        lga.senatorial_district_id = district.id
        lga.federal_constituency_id = constituency.id
        key = (lga.id, ward_code)
        ward = ward_cache.get(key)
        if ward is None:
            ward = db.scalar(select(Ward).where(Ward.lga_id == lga.id, Ward.code == ward_code))
            if ward is None:
                ward = Ward(lga_id=lga.id, code=ward_code, name=row["Ward"])
                db.add(ward)
                db.flush()
            ward_cache[key] = ward
        ward.name = row["Ward"]
        pu = db.scalar(select(PollingUnit).where(PollingUnit.full_code == row["Delim"]))
        if pu is None:
            db.add(PollingUnit(ward_id=ward.id, code=pu_code, full_code=row["Delim"], name=row["PU"], registered_voters=None, location=None))
        else:
            pu.ward_id, pu.code, pu.name = ward.id, pu_code, row["PU"]
            pu.registered_voters = None
            pu.location = None
    db.commit()
    return counts, []
