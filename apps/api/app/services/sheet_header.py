"""What the header of a result sheet says: the polling unit code in its four
digit boxes, the names written beside them, and which election the sheet is
for (from its title).

Used by the OCR reader for new readings, and by the checks for stored ones,
so a reading made before three-digit boxes were understood ("031-014-01-001")
is understood the same way when its result is checked again. Pure functions:
nothing here changes a figure.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from string import capwords
from typing import Any

from app.models.election import ElectionType

PLACES = ("state", "lga", "ward", "polling_unit")
# Digits in the canonical code "31-12-02-006": state, LGA, ward, polling unit.
_WIDTHS = (2, 2, 2, 3)


def pu_code_from_boxes(codes: Sequence[str | None]) -> str | None:
    """The four boxed codes as numbers, in the canonical form.

    ("031", "014", "01", "001") -> "31-14-01-001". Sheets print three-digit
    boxes for the LGA and ward too; leading zeros carry no meaning there.
    None if a box is empty, is not digits, is zero, or is too long to be a
    code of that kind.
    """
    if len(codes) != 4:
        return None
    parts = []
    for code, width in zip(codes, _WIDTHS, strict=True):
        digits = re.sub(r"\s", "", code or "")
        if not digits.isdigit():
            return None
        number = int(digits)
        if number == 0 or len(str(number)) > width:
            return None
        parts.append(f"{number:0{width}d}")
    return "-".join(parts)


def _value(item: Any) -> tuple[str | None, bool]:
    """(text, unsure) from {"value": ..., "unsure": ...} or a bare value."""
    if isinstance(item, Mapping):
        raw, unsure = item.get("value"), item.get("unsure") is True
    else:
        raw, unsure = item, False
    if raw is None or isinstance(raw, bool) or not isinstance(raw, str | int):
        return None, True
    text = str(raw).strip()
    return (text or None), unsure or not text


def display_name(name: str) -> str:
    """"QUA'AN PAN" -> "Qua'an Pan", "SHUKUR II" -> "Shukur II"; a name written
    in mixed case is kept. Roman numerals and words with no vowel ("PRY",
    "SCH") stay in capitals."""
    name = " ".join((name or "").split())
    if not name.isupper():
        return name
    return " ".join(
        word if re.fullmatch(r"[IVXL]+|[^AEIOU]+", word) else capwords(word.lower())
        for word in name.split(" ")
    )


@dataclass(frozen=True)
class SheetHeader:
    """The header as read. ``has_boxes`` is False when the reading carries no
    header at all (then the stored ``pu_code`` column is used as it is)."""

    has_boxes: bool = False
    pu_code: str | None = None
    pu_code_unsure: bool = True
    names: Mapping[str, str] = field(default_factory=dict, hash=False)
    election_type: str | None = None
    election_type_unsure: bool = False


def read_header(reading: Any) -> SheetHeader:
    """The header from a reading in the vision model's shape:
    {"header": {"state": {"name": ..., "code": ...}, "lga": ..., "ward": ...,
    "polling_unit": ...}, "election_type": {"value": ..., "unsure": ...}}."""
    if not isinstance(reading, Mapping):
        return SheetHeader()
    election_type, type_unsure = _value(reading.get("election_type"))
    header = reading.get("header")
    if not isinstance(header, Mapping):
        return SheetHeader(election_type=election_type, election_type_unsure=type_unsure)
    codes, names, unsure = [], {}, False
    for place in PLACES:
        part = header.get(place)
        part = part if isinstance(part, Mapping) else {}
        code, code_unsure = _value(part.get("code"))
        codes.append(code)
        unsure = unsure or code_unsure
        name, _ = _value(part.get("name"))
        if name:
            names[place] = display_name(name)
    pu_code = pu_code_from_boxes(codes)
    return SheetHeader(
        has_boxes=True, pu_code=pu_code, pu_code_unsure=unsure or pu_code is None, names=names,
        election_type=election_type, election_type_unsure=type_unsure,
    )


def header_from_raw(raw: Any) -> SheetHeader:
    """The header from a stored reading's ``raw``: the vision providers keep
    the model's JSON under "reading"; the fake provider keeps it at the top."""
    if not isinstance(raw, Mapping):
        return SheetHeader()
    reading = raw.get("reading")
    return read_header(reading if isinstance(reading, Mapping) else raw)


# --- Which election a title names ---------------------------------------------------------

# What the room calls each election type in a finding.
TYPE_LABELS: dict[str, str] = {
    ElectionType.PRESIDENTIAL.value: "Presidential",
    ElectionType.SENATORIAL.value: "Senate",
    ElectionType.HOUSE_OF_REPRESENTATIVES.value: "House of Reps",
    ElectionType.GUBERNATORIAL.value: "Governorship",
    ElectionType.STATE_ASSEMBLY.value: "State House of Assembly",
}

# Words on a sheet that name each type. A phrase matches only as whole
# consecutive words, so "HOUSE OF ASSEMBLY" (state) is never read as
# "HOUSE OF REPRESENTATIVES" (federal), nor "NATIONAL ASSEMBLY" as the state one.
_PHRASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (ElectionType.PRESIDENTIAL.value, ("PRESIDENTIAL", "PRESIDENT")),
    # "National Assembly" covers both chambers: a combined heading such as
    # "PRESIDENTIAL AND NATIONAL ASSEMBLY ELECTIONS" names all three.
    (ElectionType.SENATORIAL.value, ("SENATORIAL", "SENATE", "NATIONAL ASSEMBLY")),
    (ElectionType.HOUSE_OF_REPRESENTATIVES.value, (
        "HOUSE OF REPRESENTATIVES", "HOUSE OF REPRESENTATIVE", "HOUSE OF REPS",
        "FEDERAL CONSTITUENCY", "NATIONAL ASSEMBLY")),
    (ElectionType.GUBERNATORIAL.value, ("GOVERNORSHIP", "GUBERNATORIAL", "GOVERNOR")),
    (ElectionType.STATE_ASSEMBLY.value, (
        "STATE HOUSE OF ASSEMBLY", "HOUSE OF ASSEMBLY", "STATE ASSEMBLY", "STATE CONSTITUENCY")),
)


def edit_distance_at_most_one(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1:]


def word_matches(word: str, wanted: str) -> bool:
    """Exact, or one letter wrong, missing or extra for words of 5+ letters."""
    return word == wanted or (len(wanted) >= 5 and edit_distance_at_most_one(word, wanted))


def title_words(text: str) -> list[str]:
    return re.findall(r"[A-Z0-9]+", (text or "").upper())


def _has_phrase(words: Sequence[str], phrase: str) -> bool:
    wanted = phrase.split()
    return any(
        all(word_matches(words[i + j], w) for j, w in enumerate(wanted))
        for i in range(len(words) - len(wanted) + 1)
    )


def election_types_named(text: str | None) -> list[str]:
    """The election types a title names, in TYPE_LABELS order (may be several,
    e.g. a heading for a combined day; none if it names no type)."""
    words = title_words(text or "")
    return [kind for kind, phrases in _PHRASES if any(_has_phrase(words, p) for p in phrases)]
