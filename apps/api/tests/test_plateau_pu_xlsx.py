import pytest
from openpyxl import Workbook
from sqlalchemy import func, select

from app.core.config import Settings
from app.models.geography import LGA, PollingUnit, SenatorialDistrict, State, Ward
from app.services.pu_import import import_polling_units
from app.services.plateau_pu_xlsx import import_xlsx, read_xlsx

HEADERS = ["STATE", "SENATORIAL DISTRICT", "FEDERAL CONSTITUENCY", "LGA", "Ward", "PU", "Delim"]


def workbook(path, rows):
    book = Workbook()
    sheet = book.active
    sheet.append(HEADERS)
    for row in rows:
        sheet.append(row)
    sheet.append([None] * len(HEADERS))
    book.save(path)
    return path


def row(lga="ALPHA", district="NORTH", federal="NORTH CENTRAL", ward="WARD A", pu="SCHOOL", delim="31-01-01-001"):
    return [" Plateau ", f" {district}  Zone ", federal, lga, ward, pu, delim]


def test_workbook_text_normalisation_and_leading_zeroes(tmp_path):
    path = workbook(tmp_path / "fixture.xlsx", [row(pu="  St. John’s   School  ")])
    records, problems, _ = read_xlsx(path)
    assert not problems
    assert records[0][0]["PU"] == "St. John's School"
    assert records[0][1:] == ("31", "01", "01", "001")


def test_duplicate_delim_and_lga_split_abort_import(db, tmp_path):
    duplicate = workbook(tmp_path / "duplicate.xlsx", [row(), row(pu="Other")])
    _, problems, _ = read_xlsx(duplicate)
    assert any("duplicate Delim" in problem for problem in problems)
    split = workbook(tmp_path / "split.xlsx", [row(), row(district="SOUTH", delim="31-01-01-002")])
    _, problems, _ = read_xlsx(split)
    assert any("multiple districts" in problem for problem in problems)
    counts, problems = import_xlsx(db, split, dry_run=False)
    assert problems and counts["polling_units"] == 2
    assert db.scalar(select(func.count()).select_from(PollingUnit)) == 0


def test_import_rerun_is_idempotent_and_values_are_null(db, tmp_path):
    path = workbook(tmp_path / "valid.xlsx", [row()])
    assert import_xlsx(db, path, dry_run=False)[1] == []
    first = db.scalar(select(PollingUnit))
    first_id = first.id
    assert first.full_code == "31-01-01-001"
    assert first.registered_voters is None and first.location is None
    assert import_xlsx(db, path, dry_run=False)[1] == []
    assert db.scalar(select(func.count()).select_from(PollingUnit)) == 1
    assert db.scalar(select(PollingUnit)).id == first_id
    assert db.scalar(select(func.count()).select_from(LGA)) == 1
    assert db.scalar(select(func.count()).select_from(Ward)) == 1
    assert db.scalar(select(func.count()).select_from(SenatorialDistrict)) == 1



CSV = (
    "lga_code,lga_name,ward_code,ward_name,pu_code,pu_name,registered_voters\n"
    "01,ALPHA,01,WARD A,031-01-01-001,SCHOOL,640\n"   # the CSV uses the 3-digit form
    "01,ALPHA,01,WARD A,031-01-01-002,MARKET,512\n"
)


@pytest.mark.parametrize("order", ["csv_then_excel", "excel_then_csv"])
def test_csv_and_excel_imports_share_one_state_row(db, tmp_path, make_user, order):
    actor = make_user("super_admin", email=f"state-{order}@example.com")
    path = workbook(tmp_path / "state.xlsx", [row(), row(pu="CLINIC", delim="31-01-01-003")])

    def by_csv():
        result = import_polling_units(db, CSV.encode(), actor_id=actor.id, dry_run=False)
        assert result.ok, result.errors
        db.commit()

    def by_excel():
        assert import_xlsx(db, path, dry_run=False)[1] == []

    for step in ((by_csv, by_excel) if order == "csv_then_excel" else (by_excel, by_csv)):
        step()
    assert db.scalars(select(State.code)).all() == ["31"]
    assert db.scalar(select(func.count()).select_from(LGA)) == 1
    codes = sorted(db.scalars(select(PollingUnit.full_code)))
    assert codes == ["31-01-01-001", "31-01-01-002", "31-01-01-003"]


def test_a_workbook_for_another_state_is_refused(db, tmp_path):
    path = workbook(tmp_path / "other.xlsx", [row(delim="30-01-01-001")])
    counts, problems = import_xlsx(db, path, dry_run=False)
    assert any("state code(s) 30" in p for p in problems)
    assert db.scalar(select(func.count()).select_from(State)) == 0


def test_state_code_setting_is_two_digits_even_if_written_with_a_zero():
    assert Settings(state_code="031").state_code == "31"
    assert Settings(state_code="31").state_code == "31"
    assert Settings().state_code == "31"
