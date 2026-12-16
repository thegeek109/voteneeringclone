"""CSV validation for the polling-unit import (no database needed)."""

import pytest

from app.services.pu_import import ImportFileError, validate

HEADER = "lga_code,lga_name,ward_code,ward_name,pu_code,pu_name,registered_voters,latitude,longitude\n"


def csv(*lines: str, header: str = HEADER) -> bytes:
    return (header + "\n".join(lines) + "\n").encode("utf-8")


def test_valid_rows_keep_codes_as_text():
    rows, errors, total = validate(
        csv(
            "12,Mikang,02,Garkawa Central,031-12-02-006,Garkawa Pri. Sch.,812,9.0,9.6",
            "12,Mikang,02,Garkawa Central,031-12-02-007,Market Square,,,",
        )
    )
    assert errors == []
    assert total == 2
    first = rows[0]
    # The file's 031-... is stored in the canonical form.
    assert (first.full_code, first.lga_code, first.ward_code, first.pu_code) == (
        "31-12-02-006", "12", "02", "006",
    )
    assert first.registered_voters == 812
    assert (first.lat, first.lon) == (9.0, 9.6)
    assert rows[1].registered_voters is None
    assert rows[1].lat is None


def test_excel_bom_and_header_case_are_accepted():
    content = "PU Code,PU Name,Ward Name,LGA Name\n031-12-02-006,A,B,C\n".encode(
        "utf-8-sig"  # Excel's "CSV UTF-8" adds a byte-order mark
    )
    rows, errors, _ = validate(content)
    assert errors == []
    assert rows[0].full_code == "31-12-02-006"


def test_both_code_forms_are_accepted_and_stored_canonically():
    rows, errors, _ = validate(csv("12,Mikang,02,Garkawa Central,31-12-02-006,A,,,",
                                   "12,Mikang,02,Garkawa Central,031-12-02-007,B,,,"))
    assert errors == []
    assert [r.full_code for r in rows] == ["31-12-02-006", "31-12-02-007"]


def test_the_same_code_in_both_forms_is_a_duplicate():
    _, errors, _ = validate(csv("12,Mikang,02,Garkawa Central,31-12-02-006,A,,,",
                                "12,Mikang,02,Garkawa Central,031-12-02-006,B,,,"))
    assert any("appears twice" in e.message for e in errors)


def test_spreadsheet_stripped_leading_zeros_in_pu_code_are_refused():
    _, errors, _ = validate(csv("12,Mikang,2,Garkawa Central,31-12-2-6,X,,,"))
    assert len(errors) == 1
    assert "leading zeros" in errors[0].message


def test_short_lga_and_ward_code_columns_are_compared_padded():
    # The redundant code columns may lose zeros in Excel; pu_code decides.
    _, errors, _ = validate(csv("12,Mikang,2,Garkawa Central,031-12-02-006,X,,,"))
    assert errors == []


def test_mismatched_code_columns_are_refused():
    _, errors, _ = validate(csv("13,Mikang,02,Garkawa Central,031-12-02-006,X,,,"))
    assert "does not match" in errors[0].message


def test_other_state_is_refused():
    _, errors, _ = validate(csv("12,Mikang,02,Garkawa Central,030-12-02-006,X,,,"))
    assert "does not start with 31" in errors[0].message


def test_duplicate_pu_codes_are_refused():
    _, errors, _ = validate(
        csv(
            "12,Mikang,02,Garkawa Central,031-12-02-006,A,,,",
            "12,Mikang,02,Garkawa Central,031-12-02-006,B,,,",
        )
    )
    assert any("appears twice" in e.message and e.line == 3 for e in errors)


def test_inconsistent_names_are_refused():
    _, errors, _ = validate(
        csv(
            "12,Mikang,02,Garkawa Central,031-12-02-006,A,,,",
            "12,Mikang LGA,02,Garkawa North,031-12-02-007,B,,,",
        )
    )
    messages = " ".join(e.message for e in errors)
    assert "LGA 12 is called" in messages
    assert "Ward 12-02 is called" in messages


def test_bad_numbers_and_coordinates_are_refused():
    _, errors, _ = validate(
        csv(
            "12,Mikang,02,Garkawa Central,031-12-02-006,A,lots,,",
            "12,Mikang,02,Garkawa Central,031-12-02-007,B,,9.1,",
            "12,Mikang,02,Garkawa Central,031-12-02-008,C,,95,9",
        )
    )
    assert [e.line for e in errors] == [2, 3, 4]


def test_thousands_separator_in_registered_voters_is_accepted():
    rows, errors, _ = validate(
        csv('12,Mikang,02,Garkawa Central,031-12-02-006,A,"1,204",,')
    )
    assert errors == []
    assert rows[0].registered_voters == 1204


def test_empty_names_are_refused():
    _, errors, _ = validate(csv("12,,02,Garkawa Central,031-12-02-006,,,,"))
    messages = [e.message for e in errors]
    assert "pu_name is empty." in messages
    assert "lga_name is empty." in messages


def test_blank_lines_are_skipped():
    rows, errors, total = validate(
        csv("12,Mikang,02,Garkawa Central,031-12-02-006,A,,,", ",,,,,,,,", "")
    )
    assert errors == [] and total == 1 and len(rows) == 1


def test_missing_required_columns_fail_the_whole_file():
    with pytest.raises(ImportFileError, match="pu_code"):
        validate(b"lga_name,ward_name,pu_name\nA,B,C\n")


def test_empty_file_fails():
    with pytest.raises(ImportFileError):
        validate(b"")


def test_windows_1252_file_is_read():
    content = "pu_code,pu_name,ward_name,lga_name\n031-12-02-006,Caf\xe9,B,C\n".encode(
        "cp1252"
    )
    rows, errors, _ = validate(content)
    assert errors == [] and rows[0].pu_name == "Café"


def test_design_column_names_are_accepted():
    content = (
        "lga_name,ward_name,pu_code,pu_name,reg_voters,lat,lng\n"
        "Mikang,Garkawa Central,031-12-02-006,A,812,9.05,9.61\n"
    ).encode()
    rows, errors, _ = validate(content)
    assert errors == []
    assert rows[0].registered_voters == 812
    assert (rows[0].lat, rows[0].lon) == (9.05, 9.61)
