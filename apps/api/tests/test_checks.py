"""The EC8A checks engine (no database)."""

import copy
import json
from pathlib import Path

import pytest

from app.services.checks import (
    CheckContext,
    Figures,
    Kind,
    OcrReading,
    OtherResult,
    needs_human,
    own_checks,
    percent,
    run_checks,
    suggest_readings,
)
from app.services.elections import ElectionSettings
from app.services.number_words import parse_number_words

VECTORS = json.loads(
    (Path(__file__).resolve().parents[3] / "packages" / "ec8a-checks" / "vectors.json").read_text(
        encoding="utf-8"
    )
)
BASE = VECTORS["base"]


def figures(fields=None, parties=None) -> Figures:
    return Figures(
        fields={**BASE["fields"], **(fields or {})},
        parties={**BASE["parties"], **(parties or {})},
    )


def codes(findings) -> list[str]:
    return [f.code for f in findings]


# --- Shared cases (the phone runs the same) --------------------------------------


@pytest.mark.parametrize("case", VECTORS["cases"], ids=[c["name"] for c in VECTORS["cases"]])
def test_shared_case(case):
    fig = figures(case["fields"], case["parties"])
    context = case["context"]
    settings = ElectionSettings.model_validate(context.get("settings", {}))
    found = own_checks(fig, register_held=context.get("register_held"), settings=settings)
    assert [
        {"code": f.code, "kind": f.kind.value, "fields": list(f.fields), "message": f.message}
        for f in found
    ] == case["expect"]
    # With no photo reading and no other PUs, the full run finds the same.
    ctx = CheckContext(settings=settings, register_held=context.get("register_held"))
    assert run_checks(fig, ctx) == found


def test_percent_rounds_half_up_with_one_decimal():
    assert percent(760, 812) == "93.6"
    assert percent(720, 800) == "90"
    assert percent(1, 8) == "12.5"  # 12.5 exactly
    assert percent(1, 16) == "6.3"  # 6.25 rounds up


def test_figures_are_copied_and_read_only():
    fields = dict(BASE["fields"])
    parties = dict(BASE["parties"])
    before = (copy.deepcopy(fields), copy.deepcopy(parties))
    fig = Figures(fields=fields, parties=parties)
    fields["valid"] = 1
    assert fig.fields["valid"] == 395
    with pytest.raises(TypeError):
        fig.fields["valid"] = 2  # type: ignore[index]
    fields["valid"] = 395
    assert (fields, parties) == before


def test_figures_refuse_bad_values():
    with pytest.raises(ValueError, match="unknown keys"):
        Figures(fields={"colour": 1}, parties={})
    with pytest.raises(ValueError, match="whole number"):
        Figures(fields={"valid": -1}, parties={})
    with pytest.raises(ValueError, match="whole number"):
        Figures(fields={"valid": True}, parties={})


# --- Against the photo reading ----------------------------------------------------


def reading(fields=None, parties=None, **kw) -> OcrReading:
    return OcrReading(figures=figures(fields, parties), **kw)


def test_ocr_that_agrees_finds_nothing():
    ocr = reading(
        table_total=395,
        party_words={"PDP": "ONE HUNDRED AND NINETY", "APC": "ONE HUNDRED AND FOURTY"},
        pu_code="31-12-02-006",
        title="ELECTION TO THE OFFICE OF THE GOVERNOR - GOVERNORSHIP ELECTION",
    )
    ctx = CheckContext(
        ocr=ocr,
        assigned_pu_code="31-12-02-006",
        settings=ElectionSettings(sheet_title_keywords=["GOVERNORSHIP"]),
    )
    assert run_checks(figures(), ctx) == []


def test_total_under_the_table_must_match_valid_votes():
    found = run_checks(figures(), CheckContext(ocr=reading(table_total=359)))
    assert codes(found) == ["C2_TABLE_TOTAL"]
    assert found[0].message == (
        "Total valid votes (395) does not match the total under the party table (359)."
    )
    assert needs_human(found)


def test_words_must_match_the_agent_figure():
    ocr = reading(party_words={"PDP": "ONE HUNDRED AND NINTEEN"})
    found = run_checks(figures(), CheckContext(ocr=ocr))
    assert codes(found) == ["C7_WORDS"]
    assert found[0].kind == Kind.CHECK_FAILED
    assert found[0].message == (
        'PDP: the figure is 190, but the words on the sheet read "ONE HUNDRED AND NINTEEN" (119).'
    )


def test_unsure_words_and_unreadable_words_are_information_only():
    ocr = reading(party_words={"PDP": "ONE HUNDRED AND NINTEEN", "APC": "BLURRED"},
                  unsure=frozenset({"words:PDP"}))
    found = run_checks(figures(), CheckContext(ocr=ocr))
    assert codes(found) == ["C7_WORDS_UNREADABLE", "C7_WORDS"]  # ballot order: APC, PDP
    assert all(f.kind == Kind.INFO for f in found)
    assert not needs_human(found)


def test_header_code_must_be_the_assigned_pu():
    ctx = CheckContext(ocr=reading(pu_code="31-12-2-6"), assigned_pu_code="31-12-02-006")
    assert run_checks(figures(), ctx) == []  # same code, leading zeros not read
    ctx = CheckContext(ocr=reading(pu_code="31-12-02-007"), assigned_pu_code="31-12-02-006")
    found = run_checks(figures(), ctx)
    assert codes(found) == ["C8_PU_CODE"]
    assert found[0].message == (
        "This sheet's polling unit code (31-12-02-007) differs from the agent's (31-12-02-006).")


def test_sheet_title_must_mention_the_election():
    settings = ElectionSettings(sheet_title_keywords=["GOVERNORSHIP"])
    ok = CheckContext(settings=settings, ocr=reading(title="GOVERNORSHlP ELECTION 2027"))
    assert run_checks(figures(), ok) == []  # one OCR slip tolerated
    wrong = CheckContext(settings=settings, ocr=reading(title="PRESIDENTIAL ELECTION"))
    found = run_checks(figures(), wrong)
    assert codes(found) == ["C8_SHEET_TITLE"]
    assert found[0].message == (
        'The sheet title reads "PRESIDENTIAL ELECTION", which does not mention GOVERNORSHIP. '
        "Check this is the right result sheet."
    )
    # No keywords configured: the title is not checked.
    assert run_checks(figures(), CheckContext(ocr=reading(title="PRESIDENTIAL"))) == []


def test_ocr_differences_flag_unless_ocr_was_unsure():
    ocr = reading(fields={"accredited": 421}, parties={"APC": 146},
                  unsure=frozenset({"party:APC"}))
    found = run_checks(figures(), CheckContext(ocr=ocr))
    assert [(f.code, f.kind, f.fields) for f in found] == [
        ("OCR_DIFF", Kind.OCR_DIFFERENCE, ("accredited",)),
        ("OCR_DIFF_UNSURE", Kind.INFO, ("party:APC",)),
    ]
    assert found[0].message == "Accredited voters: the photo reads 421, the agent sent 412."
    assert found[1].message == "APC: the photo may read 146 (not sure), the agent sent 140."


def test_implausible_result_is_not_added_when_ocr_already_flags_it():
    lopsided = {"ADC": 5, "APC": 5, "LP": 2, "NDC": 1, "PDP": 380, "OTHERS": 2}
    fig = figures(parties=lopsided)
    assert codes(run_checks(fig, CheckContext())) == ["RF10_LOPSIDED"]
    ocr = reading(parties={**lopsided, "PDP": 370, "ADC": 15})
    assert codes(run_checks(fig, CheckContext(ocr=ocr))) == ["OCR_DIFF", "OCR_DIFF"]
    # ...but an information-only finding does not hide it.
    ocr = reading(parties={**lopsided, "PDP": 370, "ADC": 15},
                  unsure=frozenset({"party:PDP", "party:ADC"}))
    assert codes(run_checks(fig, CheckContext(ocr=ocr)))[-1] == "RF10_LOPSIDED"


# --- Against other polling units ---------------------------------------------------


def test_same_serial_number_anywhere_in_the_election():
    ctx = CheckContext(
        sn="0012345",
        others=(OtherResult("31-05-01-001", same_ward=False, sn="12345"),),
    )
    found = run_checks(figures(), ctx)
    assert codes(found) == ["RF11_SAME_SN"]
    assert found[0].related_pu_code == "31-05-01-001"
    assert found[0].message == "Serial number 0012345 was also sent for polling unit 31-05-01-001."


def test_same_photo_anywhere_in_the_election():
    ctx = CheckContext(
        photo_sha256="ab" * 32,
        others=(OtherResult("31-05-01-001", same_ward=False, photo_sha256="ab" * 32),),
    )
    assert codes(run_checks(figures(), ctx)) == ["RF11_SAME_PHOTO"]


def test_identical_figures_in_the_same_ward():
    twin = figures(fields={"registered": 640})  # registers differ; everything else equal
    ward = OtherResult("31-12-02-007", same_ward=True, figures=twin)
    found = run_checks(figures(), CheckContext(others=(ward,)))
    assert codes(found) == ["RF11_SAME_FIGURES"]
    assert found[0].related_pu_code == "31-12-02-007"
    # Another ward, a different figure, or an empty PU is not a match.
    elsewhere = OtherResult("31-05-01-001", same_ward=False, figures=twin)
    assert run_checks(figures(), CheckContext(others=(elsewhere,))) == []
    differs = OtherResult("31-12-02-007", same_ward=True, figures=figures(parties={"LP": 21, "NDC": 7}))
    assert run_checks(figures(), CheckContext(others=(differs,))) == []
    zeros = {k: 0 for k in BASE["fields"]}
    empty = Figures(fields=zeros, parties={k: 0 for k in BASE["parties"]})
    same_empty = OtherResult("31-12-02-007", same_ward=True, figures=empty)
    assert run_checks(empty, CheckContext(others=(same_empty,))) == []


def test_checks_never_change_the_figures():
    fields = {**BASE["fields"], "accredited": 900}
    parties = {**BASE["parties"], "PDP": 191}
    fig = Figures(fields=fields, parties=parties)
    snapshot = (fig.flat(), dict(fields), dict(parties))
    ocr = reading(fields={"accredited": 901}, table_total=1, party_words={"PDP": "TEN"})
    ctx = CheckContext(
        register_held=1, ocr=ocr, sn="1", photo_sha256="x",
        others=(OtherResult("31-12-02-007", True, "1", fig, "x"),),
    )
    found = run_checks(fig, ctx)
    assert len(found) > 5
    assert (fig.flat(), fields, parties) == snapshot


# --- Suggestions for unsure digits ----------------------------------------------------


def test_suggests_the_reading_that_makes_the_totals_add_up():
    ocr = reading(
        parties={"PDP": 181},
        table_total=395,
        unsure=frozenset({"party:PDP"}),
        alternatives={"party:PDP": (190, 187)},
    )
    [suggestion] = suggest_readings(ocr)
    assert (suggestion.key, suggestion.read, suggestion.suggested) == ("party:PDP", 181, 190)
    assert suggestion.message == "PDP: 181 or 190? With 190 the totals add up."


def test_tries_combinations_of_unsure_figures():
    ocr = reading(
        fields={"valid": 359, "used": 401},
        table_total=395,
        alternatives={"valid": (395,), "used": (405, 407)},
    )
    assert [(s.key, s.suggested) for s in suggest_readings(ocr)] == [("valid", 395), ("used", 405)]


def test_no_suggestion_when_it_already_adds_up_or_it_is_ambiguous():
    assert suggest_readings(reading(alternatives={"party:PDP": (180,)})) == []
    # Two different readings would both balance: say nothing.
    ambiguous = reading(
        parties={"PDP": 181},
        alternatives={"party:PDP": (190,), "party:APC": (149,)},
    )
    assert suggest_readings(ambiguous) == []
    # Nothing balances.
    assert suggest_readings(reading(parties={"PDP": 181}, alternatives={"party:PDP": (182,)})) == []


# --- Number words ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "value"),
    [
        ("ONE HUNDRED AND NINETY", 190),
        ("one hundred and ninety only", 190),
        ("FOURTY EIGHT", 48),
        ("NINTY-NINE", 99),
        ("TWO HUNDERD AND TWELF", 212),
        ("ONE THOUSAND TWO HUNDRED AND FIVE", 1205),
        ("TWELVE", 12),
        ("SEVENTEEN", 17),
        ("TEN", 10),
        ("NIL", 0),
        ("ZERO", 0),
        ("HUNDRED", 100),
        ("230", 230),
        ("TWENTY FIVE HUNDRED", 2500),
    ],
)
def test_number_words(words, value):
    assert parse_number_words(words) == value


@pytest.mark.parametrize(
    "words", ["", None, "BLURRED", "AND ONLY", "FIVE SIX", "TWENTY TWELVE", "XYZ HUNDRED"]
)
def test_unreadable_number_words(words):
    assert parse_number_words(words) is None
