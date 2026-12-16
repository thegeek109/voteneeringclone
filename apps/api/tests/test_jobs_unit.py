"""The JPEG check, retry waits and the OCR mapping (no database)."""

from datetime import timedelta
from pathlib import Path

import pytest

from app.services.checks import suggest_readings
from app.services.jobs import backoff
from app.services.jpeg import NotJpeg, inspect_jpeg
from app.services.ocr import FakeOcrProvider, OcrError, OcrOutput, to_screen

TINY = (Path(__file__).parent / "sample-data" / "tiny-sheet.jpg").read_bytes()
BALLOT = ["A", "ADC", "APC", "LP", "NDC", "PDP", "YPP", "ZLP"]
TRACKED = ["PDP", "APC", "ADC", "LP", "NDC"]


# --- JPEG -------------------------------------------------------------------------


def test_a_real_jpeg_passes_with_its_size():
    info = inspect_jpeg(TINY)
    assert (info.width, info.height) == (32, 16)


def test_a_jpeg_with_trailing_data_passes():
    assert inspect_jpeg(TINY + b"\x00" * 50).width == 32


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"\x89PNG\r\n\x1a\n" + b"x" * 100, "does not start like a JPEG"),
        (b"\xff\xd8\xff\xe0" + b"EC8A test photo " * 100 + b"\xff\xd9", "cut off inside a header"),
        (b"\xff\xd8\xff\xe0\x00\x04ab" + b"junk", "Unexpected data"),
        (TINY[:-2], "no end-of-image marker"),
        (TINY[:40], "cut off"),
        (b"\xff\xd8\xff\xd9", "ends before any image data"),
    ],
)
def test_not_a_real_jpeg(data, reason):
    with pytest.raises(NotJpeg, match=reason):
        inspect_jpeg(data)


# --- Retry waits ------------------------------------------------------------------


def test_backoff_doubles_up_to_ten_minutes():
    assert [backoff(n).total_seconds() for n in (1, 2, 3, 4)] == [10, 20, 40, 80]
    assert backoff(30) == timedelta(minutes=10)


# --- Fake OCR ------------------------------------------------------------------------


def test_fake_default_reading_is_the_sample_sheet_and_adds_up():
    out = FakeOcrProvider().read(TINY, ballot=BALLOT)
    screen = to_screen(out, ballot=BALLOT, tracked=TRACKED)
    figures = screen.reading.figures
    # Tracked parties in ballot order, then OTHERS (the other rows added up).
    assert list(figures.parties) == ["ADC", "APC", "LP", "NDC", "PDP", "OTHERS"]
    assert figures.parties["OTHERS"] == 25
    assert sum(figures.parties.values()) == figures.fields["valid"] == 395
    assert screen.reading.table_total == 395


def test_fake_reading_is_configurable():
    fake = FakeOcrProvider({"fields": {"registered": 900}, "parties": {"PDP": 200, "YPP": 3},
                            "sn": "3606", "pu_code": "31-12-02-006"})
    out = fake.read(TINY, ballot=BALLOT)
    screen = to_screen(out, ballot=BALLOT, tracked=TRACKED)
    assert screen.reading.figures.fields["registered"] == 900
    assert screen.reading.figures.parties["PDP"] == 200
    assert screen.reading.figures.parties["OTHERS"] == 28
    assert (screen.sn, screen.reading.pu_code) == ("3606", "31-12-02-006")
    assert out.raw["parties"]["YPP"] == 3  # the raw output keeps every row


def test_fake_can_fail_then_succeed():
    fake = FakeOcrProvider(fail_times=2)
    for _ in range(2):
        with pytest.raises(OcrError) as exc:
            fake.read(TINY, ballot=BALLOT)
        assert exc.value.retryable
    assert fake.read(TINY, ballot=BALLOT).fields["valid"] == 395
    assert fake.calls == 3


# --- Mapping to the confirm screen -------------------------------------------------------


def _out(**kw) -> OcrOutput:
    base = FakeOcrProvider().read(TINY, ballot=BALLOT)
    return OcrOutput(**{**base.__dict__, **kw})


def test_unreadable_values_become_null_and_unsure():
    out = _out(fields={**_out().fields, "accredited": -4}, parties={**_out().parties, "LP": "20"})
    reading = to_screen(out, ballot=BALLOT, tracked=TRACKED).reading
    assert reading.figures.fields["accredited"] is None
    assert reading.figures.parties["LP"] is None
    assert {"accredited", "party:LP"} <= reading.unsure


def test_an_unsure_other_row_makes_others_unsure_and_shifts_its_alternatives():
    out = _out(
        parties={**_out().parties, "YPP": 7},  # A 25 + YPP 7 + ZLP 0
        unsure=frozenset({"party:YPP"}),
        alternatives={"party:YPP": [1]},
    )
    reading = to_screen(out, ballot=BALLOT, tracked=TRACKED).reading
    assert reading.figures.parties["OTHERS"] == 32
    assert "party:OTHERS" in reading.unsure and "party:YPP" not in reading.unsure
    assert reading.alternatives["party:OTHERS"] == (26,)


def test_an_unread_other_row_leaves_others_unread():
    out = _out(parties={**_out().parties, "ZLP": None})
    assert to_screen(out, ballot=BALLOT, tracked=TRACKED).reading.figures.parties["OTHERS"] is None


def test_unsure_digit_gets_a_suggestion_that_balances():
    out = _out(
        parties={**_out().parties, "PDP": 196},
        unsure=frozenset({"party:PDP"}),
        alternatives={"party:PDP": [190, 198]},
    )
    reading = to_screen(out, ballot=BALLOT, tracked=TRACKED).reading
    [s] = suggest_readings(reading)
    assert (s.key, s.read, s.suggested) == ("party:PDP", 196, 190)
    assert reading.figures.parties["PDP"] == 196  # the reading itself is not changed
