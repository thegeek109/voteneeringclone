"""The sheet's header against the result it was sent with (no database):
the polling unit code in the four boxes and the election the title names.
A difference is a flag for a person; a header that could not be read is a
note ("Sheet not verified"). Neither ever changes a figure or stops a result.
"""

import copy
from types import SimpleNamespace

import pytest

from app.services.checks import (
    ELECTION_TYPE_UNREAD,
    PHOTO_NONE,
    PHOTO_NOT_UPLOADED,
    PHOTO_NOT_VERIFIED,
    PHOTO_OK,
    PU_CODE_UNREAD,
    SHEET_NOT_READ,
    SHEET_NOT_VERIFIED_CODES,
    CheckContext,
    Figures,
    Kind,
    OcrReading,
    needs_human,
    run_checks,
)
from app.services.elections import ElectionSettings
from app.services.ocr_vision import parse_reading
from app.services.results import _ocr_reading
from app.services.sheet_header import (
    election_types_named,
    header_from_raw,
    pu_code_from_boxes,
    read_header,
)

FIELDS = {"registered": 812, "accredited": 412, "issued": 450, "unused": 45,
          "spoiled": 3, "rejected": 7, "valid": 395, "used": 405}
PARTIES = {"ADC": 12, "APC": 140, "LP": 20, "NDC": 8, "PDP": 190, "OTHERS": 25}
PRES, SEN, REPS, GOV, SHA = (
    "PRESIDENTIAL", "SENATORIAL", "HOUSE_OF_REPRESENTATIVES", "GUBERNATORIAL", "STATE_ASSEMBLY")


def figures() -> Figures:
    return Figures(fields=FIELDS, parties=PARTIES)


def reading(**kw) -> OcrReading:
    return OcrReading(figures=figures(), table_total=395, **kw)


def ctx(ocr=None, **kw) -> CheckContext:
    base = {"assigned_pu_code": "31-03-01-001", "assigned_pu_name": "Shukur I",
            "election_type": PRES, "photo_state": PHOTO_OK}
    return CheckContext(ocr=ocr, **{**base, **kw})


def codes(found) -> list[str]:
    return [f.code for f in found]


def box(code, name=None, unsure=False):
    return {"name": {"value": name, "unsure": False}, "code": {"value": code, "unsure": unsure}}


# --- The four code boxes ------------------------------------------------------------------


@pytest.mark.parametrize(("boxes", "expected"), [
    (("031", "014", "01", "001"), "31-14-01-001"),  # three-digit LGA, two-digit ward
    (("031", "006", "001", "001"), "31-06-01-001"),  # three-digit LGA and ward
    (("31", "03", "01", "001"), "31-03-01-001"),  # the canonical form itself
    (("031", "17", "001", "12"), "31-17-01-012"),  # mixed widths
    (("0 3 1", "0 1 4", "0 1", "0 0 1"), "31-14-01-001"),  # boxes read with spaces
])
def test_code_boxes_are_read_as_numbers(boxes, expected):
    assert pu_code_from_boxes(boxes) == expected


@pytest.mark.parametrize("boxes", [
    ("031", None, "01", "001"),  # a box not read
    ("031", "", "01", "001"),
    ("031", "O14", "01", "001"),  # a letter
    ("031", "000", "01", "001"),  # zero is no code
    ("031", "123", "01", "001"),  # too long for an LGA
    ("031", "14", "01", "1001"),  # too long for a polling unit
    ("031", "14", "01"),  # a box missing
])
def test_code_boxes_that_are_not_a_code_give_none(boxes):
    assert pu_code_from_boxes(boxes) is None


def test_the_header_keeps_names_and_says_when_a_digit_was_unsure():
    header = read_header({"header": {
        "state": box("031", "PLATEAU"), "lga": box("014", "QUA'AN PAN"),
        "ward": box("01", "BWALL"), "polling_unit": box("001", "BWALL CENTRAL TANBA", unsure=True),
    }, "election_type": {"value": "SENATORIAL", "unsure": True}})
    assert (header.has_boxes, header.pu_code, header.pu_code_unsure) == (True, "31-14-01-001", True)
    assert header.names == {"state": "Plateau", "lga": "Qua'an Pan", "ward": "Bwall",
                            "polling_unit": "Bwall Central Tanba"}
    assert (header.election_type, header.election_type_unsure) == ("SENATORIAL", True)
    assert header_from_raw({"provider": "anthropic", "reading": {"header": {}}}).has_boxes
    assert not header_from_raw({"fields": {}}).has_boxes  # the fake provider without a header


def test_the_vision_reader_reads_three_digit_boxes():
    out = parse_reading({
        "is_ec8a": True, "title": {"value": "2027 GENERAL ELECTION", "unsure": False},
        "election_type": {"value": None, "unsure": True},
        "header": {"state": box("031"), "lga": box("014"), "ward": box("01"), "polling_unit": box("001")},
        "fields": {}, "parties": [],
    }, ballot=["APC", "PDP"])
    assert out.pu_code == "31-14-01-001"
    assert "pu_code" not in out.unsure
    assert out.raw["reading"]["election_type"] == {"value": None, "unsure": True}


# --- The polling unit code ----------------------------------------------------------------


def test_a_different_code_is_a_flag_naming_both_polling_units():
    ocr = reading(pu_code="31-14-01-001",
                  header_names={"lga": "Qua'an Pan", "ward": "Bwall", "polling_unit": "Bwall Central Tanba"},
                  title="2027 GENERAL ELECTION - PRESIDENTIAL ELECTION")
    found = run_checks(figures(), ctx(ocr))
    assert codes(found) == ["C8_PU_CODE"]
    assert found[0].kind == Kind.CHECK_FAILED
    assert found[0].message == (
        "This sheet's polling unit code (31-14-01-001, Qua'an Pan / Bwall Central Tanba) "
        "differs from the agent's (31-03-01-001, Shukur I)."
    )
    assert needs_human(found)


def test_a_different_code_flags_even_when_ocr_was_unsure_of_a_digit():
    ocr = reading(pu_code="31-08-01-001", unsure=frozenset({"pu_code"}), title="PRESIDENTIAL")
    found = run_checks(figures(), ctx(ocr))
    assert codes(found) == ["C8_PU_CODE"]
    assert found[0].kind == Kind.CHECK_FAILED
    assert found[0].message == (
        "This sheet's polling unit code (31-08-01-001) differs from the agent's "
        "(31-03-01-001, Shukur I) (not sure of the reading)."
    )


def test_the_same_code_passes_however_its_boxes_were_written():
    for code in ("31-03-01-001", "031-003-001-001", "31-3-1-1"):
        assert run_checks(figures(), ctx(reading(pu_code=code, title="PRESIDENTIAL"))) == []


def test_an_unreadable_code_is_a_note_not_a_flag():
    found = run_checks(figures(), ctx(reading(pu_code=None, title="PRESIDENTIAL ELECTION")))
    assert codes(found) == [PU_CODE_UNREAD]
    assert found[0].kind == Kind.INFO
    assert found[0].message == "The polling unit code on the sheet could not be read."
    assert not needs_human(found)


# --- The election the sheet is for ----------------------------------------------------------


@pytest.mark.parametrize(("title", "expected"), [
    ("2027 GENERAL ELECTION - PRESIDENTIAL ELECTION", [PRES]),
    ("PRESIDENTAL ELECTION", [PRES]),  # a letter missing
    ("ELECTION OF THE PRESIDENT", [PRES]),
    ("SENATORIAL ELECTION", [SEN]),
    ("SENATORLAL ELECTION", [SEN]),  # a letter wrong
    ("SENATE", [SEN]),
    ("HOUSE OF REPRESENTATIVES ELECTION", [REPS]),
    ("HOUSE OF REPRESENTATIVE", [REPS]),
    ("HOUSE OF REPRESENTATlVES", [REPS]),
    ("HOUSE OF REPS", [REPS]),
    ("GOVERNORSHIP ELECTION", [GOV]),
    ("GOVERNORSHlP ELECTION", [GOV]),
    ("GUBERNATORIAL", [GOV]),
    ("STATE HOUSE OF ASSEMBLY ELECTION", [SHA]),
    ("STATE HOUSE OF ASSEMBLLY", [SHA]),  # a letter extra
    ("HOUSE OF ASSEMBLY", [SHA]),
    ("PRESIDENTIAL AND NATIONAL ASSEMBLY ELECTIONS", [PRES, SEN, REPS]),
    ("2027 GENERAL ELECTION", []),
    ("", []),
    (None, []),
])
def test_each_title_names_its_election(title, expected):
    assert election_types_named(title) == expected


def test_house_of_reps_and_state_house_of_assembly_are_never_confused():
    assert election_types_named("HOUSE OF REPRESENTATIVES") == [REPS]
    assert election_types_named("STATE HOUSE OF ASSEMBLY") == [SHA]
    reps_sheet = reading(pu_code="31-03-01-001", title="HOUSE OF REPRESENTATIVES ELECTION")
    found = run_checks(figures(), ctx(reps_sheet, election_type=SHA))
    assert [f.message for f in found] == [
        "This sheet looks like House of Reps but was sent as State House of Assembly."]
    assembly_sheet = reading(pu_code="31-03-01-001", title="STATE HOUSE OF ASSEMBLY ELECTION")
    found = run_checks(figures(), ctx(assembly_sheet, election_type=REPS))
    assert [f.message for f in found] == [
        "This sheet looks like State House of Assembly but was sent as House of Reps."]


def test_a_sheet_for_another_election_is_a_flag():
    ocr = reading(pu_code="31-03-01-001", title="2027 GENERAL ELECTION - SENATORIAL ELECTION")
    found = run_checks(figures(), ctx(ocr, election_type=PRES))
    assert codes(found) == ["C8_ELECTION_TYPE"]
    assert found[0].kind == Kind.CHECK_FAILED
    assert found[0].message == "This sheet looks like Senate but was sent as Presidential."
    assert run_checks(figures(), ctx(ocr, election_type=SEN)) == []


def test_the_election_type_read_on_its_own_counts_when_the_title_is_short():
    ocr = reading(pu_code="31-03-01-001", title="2027 GENERAL ELECTION", election_type="SENATORIAL")
    assert codes(run_checks(figures(), ctx(ocr, election_type=PRES))) == ["C8_ELECTION_TYPE"]
    assert run_checks(figures(), ctx(ocr, election_type=SEN)) == []


def test_an_unsure_title_still_flags_and_says_so():
    ocr = reading(pu_code="31-03-01-001", title="SENATORIAL ELECTION", unsure=frozenset({"title"}))
    found = run_checks(figures(), ctx(ocr))
    assert found[0].kind == Kind.CHECK_FAILED
    assert found[0].message == (
        "This sheet looks like Senate but was sent as Presidential (not sure of the reading).")


def test_a_title_that_names_no_election_is_a_note():
    found = run_checks(figures(), ctx(reading(pu_code="31-03-01-001", title="2027 GENERAL ELECTION")))
    assert codes(found) == [ELECTION_TYPE_UNREAD]
    assert found[0].kind == Kind.INFO
    assert found[0].message == "The sheet's title does not say which election it is."
    found = run_checks(figures(), ctx(reading(pu_code="31-03-01-001", title=None)))
    assert codes(found) == [ELECTION_TYPE_UNREAD]


def test_elections_with_no_sheet_wording_are_not_checked_for_type():
    for kind in (None, "LOCAL_GOVERNMENT", "OTHER"):
        assert run_checks(figures(), ctx(reading(pu_code="31-03-01-001", title="X"), election_type=kind)) == []


def test_the_keyword_setting_still_applies_as_well():
    settings = ElectionSettings(sheet_title_keywords=["2027"])
    ocr = reading(pu_code="31-03-01-001", title="2023 PRESIDENTIAL ELECTION")
    assert codes(run_checks(figures(), ctx(ocr, settings=settings))) == ["C8_SHEET_TITLE"]
    # A sheet for another election gives one reason, not two.
    settings = ElectionSettings(sheet_title_keywords=["PRESIDENTIAL"])
    ocr = reading(pu_code="31-03-01-001", title="2027 SENATORIAL ELECTION")
    assert codes(run_checks(figures(), ctx(ocr, settings=settings))) == ["C8_ELECTION_TYPE"]


# --- No reading at all --------------------------------------------------------------------------


@pytest.mark.parametrize("state", [PHOTO_OK, PHOTO_NOT_VERIFIED, PHOTO_NOT_UPLOADED])
def test_a_photo_not_read_yet_is_a_note(state):
    found = run_checks(figures(), ctx(None, photo_state=state))
    notes = [f for f in found if f.code == SHEET_NOT_READ]
    assert [(f.kind, f.message) for f in notes] == [
        (Kind.INFO, "The photo has not been read yet, so the header was not checked.")]


def test_no_photo_gives_no_reading_note():
    assert SHEET_NOT_READ not in codes(run_checks(figures(), ctx(None, photo_state=PHOTO_NONE)))
    assert SHEET_NOT_READ not in codes(run_checks(figures(), ctx(None, photo_state=None)))


def test_the_notes_are_the_sheet_not_verified_codes():
    assert set(SHEET_NOT_VERIFIED_CODES) == {PU_CODE_UNREAD, ELECTION_TYPE_UNREAD, SHEET_NOT_READ}


# --- Figures never change -----------------------------------------------------------------------


def test_header_checks_never_change_a_figure():
    fields, parties = copy.deepcopy(FIELDS), copy.deepcopy(PARTIES)
    fig = Figures(fields=fields, parties=parties)
    for ocr in (reading(pu_code="31-14-01-001", title="SENATORIAL"), reading(), None):
        run_checks(fig, ctx(ocr))
    assert (dict(fig.fields), dict(fig.parties)) == (FIELDS, PARTIES)
    assert (fields, parties) == (FIELDS, PARTIES)
    with pytest.raises(TypeError):
        fig.fields["valid"] = 0  # read-only


# --- Stored readings are understood again ---------------------------------------------------


def stored(raw, *, pu_code=None, title=None, unsure=()):
    return SimpleNamespace(
        figures={"fields": FIELDS, "parties": PARTIES, "party_order": list(PARTIES)},
        table_total=395, party_words={}, pu_code=pu_code, title=title, unsure=list(unsure),
        alternatives={}, raw=raw,
    )


def test_a_stored_reading_with_three_digit_boxes_is_checked_again():
    # Read before three-digit boxes were understood: pu_code empty, marked unsure.
    er = stored({"provider": "anthropic", "prompt_version": "ec8a-vision-1", "reading": {"header": {
        "state": box("031"), "lga": box("014", "QUA'AN PAN"), "ward": box("01", "BWALL"),
        "polling_unit": box("001", "BWALL CENTRAL TANBA"),
    }}}, title="2027 GENERAL ELECTION - PRESIDENTIAL ELECTION", unsure=["pu_code"])
    ocr = _ocr_reading(er)
    assert (ocr.pu_code, "pu_code" in ocr.unsure) == ("31-14-01-001", False)
    assert ocr.header_names["polling_unit"] == "Bwall Central Tanba"
    found = run_checks(figures(), ctx(ocr))
    assert codes(found) == ["C8_PU_CODE"]
    assert "(31-14-01-001, Qua'an Pan / Bwall Central Tanba)" in found[0].message


def test_a_stored_fake_reading_keeps_its_own_code():
    er = stored({"fields": FIELDS, "pu_code": "31-03-01-001"}, pu_code="31-03-01-001", title="PRESIDENTIAL")
    assert run_checks(figures(), ctx(_ocr_reading(er))) == []


@pytest.mark.parametrize(("raw", "shown"), [
    ("QUA'AN PAN", "Qua'an Pan"),
    ("SHUKUR II", "Shukur II"),
    ("PRY SCH GIDAN", "PRY SCH Gidan"),
    ("  BWALL   CENTRAL ", "Bwall Central"),
    ("Jos North", "Jos North"),  # mixed case kept
])
def test_names_are_shown_in_title_case(raw, shown):
    from app.services.sheet_header import display_name

    assert display_name(raw) == shown
