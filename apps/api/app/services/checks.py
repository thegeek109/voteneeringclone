"""The automatic checks on a Form EC8A result (spec section 4).

Pure functions: they read figures and context and return findings. They never
change a figure; a failed check only flags the result for a human.

Keys used in findings (``Finding.fields``) and readings:
- the eight EC8A field keys: registered, accredited, issued, unused, spoiled,
  rejected, valid, used;
- ``party:<CODE>`` for each tracked party and ``party:OTHERS`` for the
  combined "All other parties" figure;
- ``table_total`` for the total written under the party table (OCR only).

The checks that need only the agent's own figures (``own_checks``) also run
on the phone while the agent types; apps/web/src/lib/ec8a/checks.ts is the
TypeScript copy. Both are tested against packages/ec8a-checks/vectors.json,
so their codes and messages stay identical. Change both together.
"""

import hashlib
import itertools
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from app.services.ec8a import EC8A_FIELDS, OTHERS_CODE, OTHERS_LABEL
from app.services.elections import ElectionSettings
from app.services.number_words import parse_number_words
from app.services.sheet_header import (
    TYPE_LABELS,
    display_name,
    election_types_named,
    word_matches,
)

FIELD_KEYS: tuple[str, ...] = tuple(f.key for f in EC8A_FIELDS)
FIELD_LABELS: dict[str, str] = {f.key: f.label for f in EC8A_FIELDS}
TABLE_TOTAL = "table_total"


class Kind(StrEnum):
    CHECK_FAILED = "check_failed"  # spec items 1-8
    RED_FLAG = "red_flag"  # spec items 9-11
    OCR_DIFFERENCE = "ocr_difference"  # OCR and agent differ where OCR was sure
    INFO = "info"  # shown to reviewers; does not flag the result


@dataclass(frozen=True)
class Finding:
    code: str
    kind: Kind
    fields: tuple[str, ...]
    message: str
    details: Mapping[str, Any] = field(default_factory=dict, hash=False)
    related_pu_code: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "kind": self.kind.value,
            "fields": list(self.fields),
            "message": self.message,
            "details": dict(self.details),
            "related_pu_code": self.related_pu_code,
        }


def party_key(code: str) -> str:
    return f"party:{code}"


def _readonly(values: Mapping[str, int | None], allowed: Sequence[str] | None) -> Mapping:
    copied = dict(values)
    if allowed is not None:
        unknown = sorted(set(copied) - set(allowed))
        if unknown:
            raise ValueError(f"unknown keys: {', '.join(unknown)}")
        copied = {key: copied.get(key) for key in allowed}
    for key, value in copied.items():
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
            raise ValueError(f"{key} must be a whole number, 0 or more")
    return MappingProxyType(copied)


@dataclass(frozen=True)
class Figures:
    """One set of EC8A figures. None means not entered (or not read) yet.

    ``parties`` is in screen order: tracked parties in ballot order, then
    OTHERS. Inputs are copied and made read-only, so a check cannot change
    the caller's figures.
    """

    fields: Mapping[str, int | None]
    parties: Mapping[str, int | None]

    def __post_init__(self) -> None:
        object.__setattr__(self, "fields", _readonly(self.fields, FIELD_KEYS))
        object.__setattr__(self, "parties", _readonly(self.parties, None))

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Figures":
        return cls(fields=raw.get("fields", {}), parties=raw.get("parties", {}))

    def flat(self) -> dict[str, int | None]:
        values = dict(self.fields)
        values.update({party_key(code): v for code, v in self.parties.items()})
        return values

    def is_complete(self) -> bool:
        return all(v is not None for v in self.flat().values())


@dataclass(frozen=True)
class OcrReading:
    """What OCR read from the photo, already mapped to the election's parties.

    ``unsure`` holds keys OCR was not sure about (figure keys, ``table_total``,
    ``words:<CODE>``, ``pu_code``, ``title``, ``election_type``);
    ``alternatives`` the other readings it considered for unsure figures.
    ``header_names`` holds the names written beside the code boxes (lga,
    ward, polling_unit); ``election_type`` the election the sheet says it is
    for, as read on its own (besides the title).
    """

    figures: Figures
    table_total: int | None = None
    party_words: Mapping[str, str] = field(default_factory=dict, hash=False)
    pu_code: str | None = None
    title: str | None = None
    unsure: frozenset[str] = frozenset()
    alternatives: Mapping[str, tuple[int, ...]] = field(default_factory=dict, hash=False)
    header_names: Mapping[str, str] = field(default_factory=dict, hash=False)
    election_type: str | None = None

    def flat(self) -> dict[str, int | None]:
        values = self.figures.flat()
        values[TABLE_TOTAL] = self.table_total
        return values


@dataclass(frozen=True)
class OtherResult:
    """Another polling unit's latest result in the same election."""

    pu_code: str
    same_ward: bool
    sn: str | None = None
    figures: Figures | None = None
    photo_sha256: str | None = None


@dataclass(frozen=True)
class CheckContext:
    settings: ElectionSettings = field(default_factory=ElectionSettings)
    # The register figure we hold for this PU (from the PU import).
    register_held: int | None = None
    assigned_pu_code: str | None = None
    assigned_pu_name: str | None = None
    # The election's type (ElectionType value): the sheet's title must name it.
    election_type: str | None = None
    sn: str | None = None
    photo_sha256: str | None = None
    ocr: OcrReading | None = None
    others: tuple[OtherResult, ...] = ()
    # One of the PHOTO_* states below; None skips the photo check.
    photo_state: str | None = None


# --- Wording -----------------------------------------------------------------


def label(key: str) -> str:
    if key in FIELD_LABELS:
        return FIELD_LABELS[key]
    if key == TABLE_TOTAL:
        return "Total under the party table"
    code = key.removeprefix("party:")
    return OTHERS_LABEL if code == OTHERS_CODE else code


def percent(part: int, whole: int) -> str:
    """part/whole as a percentage to one decimal, half rounded up, "93.6" or "90".

    Integer arithmetic so Python and TypeScript print exactly the same text.
    """
    tenths = (part * 2000 + whole) // (2 * whole)
    whole_part, decimal = divmod(tenths, 10)
    return str(whole_part) if decimal == 0 else f"{whole_part}.{decimal}"


# --- The agent's own figures (also run on the phone) ---------------------------


def _have(values: Mapping[str, int | None], *keys: str) -> bool:
    return all(values.get(k) is not None for k in keys)


def _arithmetic(values: Mapping[str, int | None], party_keys: Sequence[str]) -> list[Finding]:
    """Spec items 1, 3 and 4. Each runs only once all its figures are in."""
    found = []
    v = values
    if party_keys and _have(v, *party_keys, "valid"):
        total = sum(v[k] for k in party_keys)
        if total != v["valid"]:
            found.append(Finding(
                "C1_PARTY_SUM", Kind.CHECK_FAILED, (*party_keys, "valid"),
                f"The party figures add up to {total}, but total valid votes is {v['valid']}.",
                {"party_sum": total, "valid": v["valid"]},
            ))
    if _have(v, "spoiled", "rejected", "valid", "used"):
        total = v["spoiled"] + v["rejected"] + v["valid"]
        if total != v["used"]:
            found.append(Finding(
                "C3_USED_SUM", Kind.CHECK_FAILED, ("spoiled", "rejected", "valid", "used"),
                f"Spoiled ({v['spoiled']}) + rejected ({v['rejected']}) + valid ({v['valid']}) "
                f"= {total}, but total used ballot papers is {v['used']}.",
                {"sum": total, "used": v["used"]},
            ))
    if _have(v, "used", "unused", "issued"):
        total = v["used"] + v["unused"]
        if total != v["issued"]:
            found.append(Finding(
                "C4_ISSUED_BALANCE", Kind.CHECK_FAILED, ("used", "unused", "issued"),
                f"Used ({v['used']}) + unused ({v['unused']}) = {total}, "
                f"but ballot papers issued is {v['issued']}.",
                {"sum": total, "issued": v["issued"]},
            ))
    return found


def _over_voting(figures: Figures) -> list[Finding]:
    """Spec items 5 and 9."""
    v = figures.fields
    found = []
    if _have(v, "accredited", "registered") and v["accredited"] > v["registered"]:
        found.append(Finding(
            "RF9_ACCREDITED_OVER_REGISTER", Kind.RED_FLAG, ("accredited", "registered"),
            f"Accredited voters ({v['accredited']}) are more than voters on the register "
            f"({v['registered']}).",
        ))
    if _have(v, "used", "accredited") and v["used"] > v["accredited"]:
        found.append(Finding(
            "RF9_USED_OVER_ACCREDITED", Kind.RED_FLAG, ("used", "accredited"),
            f"Total used ballot papers ({v['used']}) are more than accredited voters "
            f"({v['accredited']}).",
        ))
    if v["accredited"] is not None:
        for code, votes in figures.parties.items():
            if code != OTHERS_CODE and votes is not None and votes > v["accredited"]:
                found.append(Finding(
                    "RF9_PARTY_OVER_ACCREDITED", Kind.RED_FLAG, (party_key(code), "accredited"),
                    f"{code} votes ({votes}) are more than accredited voters ({v['accredited']}).",
                ))
    return found


def _register_held(figures: Figures, register_held: int | None) -> list[Finding]:
    """Spec item 6, second half."""
    registered = figures.fields["registered"]
    if register_held is None or registered is None or registered == register_held:
        return []
    return [Finding(
        "C6_REGISTER_HELD", Kind.CHECK_FAILED, ("registered",),
        f"Voters on the register ({registered}) does not match the {register_held} we hold "
        f"for this polling unit.",
        {"held": register_held},
    )]


def _implausible(figures: Figures, settings: ElectionSettings) -> list[Finding]:
    """Spec item 10. The caller adds these only when nothing else is flagged."""
    v = figures.fields
    found = []
    registered, accredited, valid = v["registered"], v["accredited"], v["valid"]
    if registered and accredited is not None:
        turnout = percent(accredited, registered)
        if accredited * 100 > settings.turnout_high_pct * registered:
            found.append(Finding(
                "RF10_TURNOUT_HIGH", Kind.RED_FLAG, ("accredited", "registered"),
                f"Turnout is {turnout}% ({accredited} accredited of {registered} on the "
                f"register), above the {settings.turnout_high_pct}% alert level.",
            ))
        elif accredited * 100 < settings.turnout_low_pct * registered:
            found.append(Finding(
                "RF10_TURNOUT_LOW", Kind.RED_FLAG, ("accredited", "registered"),
                f"Turnout is {turnout}% ({accredited} accredited of {registered} on the "
                f"register), below the {settings.turnout_low_pct}% alert level.",
            ))
    if valid:
        for code, votes in figures.parties.items():
            if code != OTHERS_CODE and votes is not None and votes * 100 > settings.lopsided_pct * valid:
                found.append(Finding(
                    "RF10_LOPSIDED", Kind.RED_FLAG, (party_key(code), "valid"),
                    f"{code} has {percent(votes, valid)}% of total valid votes ({votes} of "
                    f"{valid}), above the {settings.lopsided_pct}% alert level.",
                ))
    return found


def party_sum_check(parties: Mapping[str, int | None], valid: int | None) -> list[Finding]:
    """Spec item 1 on its own, for the collation sheets (EC8B / EC8C), which
    carry only the party totals and total valid votes: the party figures
    (tracked parties + all other parties) must add up to total valid votes.
    The same code and message as on EC8A, so the phone shows the same words."""
    return _arithmetic({**{party_key(c): v for c, v in parties.items()}, "valid": valid},
                       [party_key(c) for c in parties])


def needs_human(findings: Sequence[Finding]) -> bool:
    """Any finding other than information makes the result Flagged."""
    return any(f.kind != Kind.INFO for f in findings)


def _own(figures: Figures, register_held: int | None) -> list[Finding]:
    party_keys = [party_key(code) for code in figures.parties]
    return [
        *_arithmetic(figures.flat(), party_keys),
        *_over_voting(figures),
        *_register_held(figures, register_held),
    ]


def own_checks(
    figures: Figures,
    *,
    register_held: int | None = None,
    settings: ElectionSettings | None = None,
) -> list[Finding]:
    """The checks that need only the agent's figures. The phone runs the same."""
    settings = settings or ElectionSettings()
    found = _own(figures, register_held)
    if not needs_human(found):
        found += _implausible(figures, settings)
    return found


# --- Checks against the photo reading and other polling units (server) --------


def _segments(code: str) -> list[int]:
    return [int(part) for part in re.findall(r"\d+", code)]


def _ocr_kind(key: str, unsure: frozenset[str], kind: Kind = Kind.CHECK_FAILED) -> Kind:
    return Kind.INFO if key in unsure else kind


def _title_mentions(title: str, keyword: str) -> bool:
    words = re.findall(r"[A-Z0-9]+", title.upper())
    return all(any(word_matches(word, wanted) for word in words) for wanted in keyword.split())


# Notes that the sheet's header could not be checked ("Sheet not verified"):
# shown to reviewers, never a flag on their own.
PU_CODE_UNREAD = "C8_PU_CODE_UNREAD"
ELECTION_TYPE_UNREAD = "C8_ELECTION_TYPE_UNREAD"
SHEET_NOT_READ = "SHEET_NOT_READ"
SHEET_NOT_VERIFIED_CODES: tuple[str, ...] = (PU_CODE_UNREAD, ELECTION_TYPE_UNREAD, SHEET_NOT_READ)
NOT_SURE = " (not sure of the reading)"


def _sheet_pu_code(ocr: OcrReading, ctx: CheckContext) -> list[Finding]:
    """The code in the sheet's four boxes against the polling unit the result
    was sent for (the agent's). A difference is always a flag, even when OCR
    was unsure of a digit: a person looks at the photo."""
    if not ctx.assigned_pu_code:
        return []
    if not ocr.pu_code:
        return [Finding(PU_CODE_UNREAD, Kind.INFO, (),
                        "The polling unit code on the sheet could not be read.")]
    if _segments(ocr.pu_code) == _segments(ctx.assigned_pu_code):
        return []
    unsure = "pu_code" in ocr.unsure
    names = " / ".join(n for n in (ocr.header_names.get("lga"), ocr.header_names.get("polling_unit")) if n)
    sheet = f"{ocr.pu_code}, {names}" if names else ocr.pu_code
    mine = (f"{ctx.assigned_pu_code}, {display_name(ctx.assigned_pu_name)}"
            if ctx.assigned_pu_name else ctx.assigned_pu_code)
    return [Finding(
        "C8_PU_CODE", Kind.CHECK_FAILED, (),
        f"This sheet's polling unit code ({sheet}) differs from the agent's ({mine})"
        f"{NOT_SURE if unsure else ''}.",
        {"read": ocr.pu_code, "assigned": ctx.assigned_pu_code, "unsure": unsure,
         "names": dict(ocr.header_names)},
    )]


def _sheet_election_type(ocr: OcrReading, ctx: CheckContext) -> list[Finding]:
    """The election the sheet names (title, and the type read on its own)
    against the election it was sent for. Needs no settings."""
    sent = ctx.election_type
    if sent not in TYPE_LABELS:
        return []
    from_title = election_types_named(ocr.title)
    from_type = election_types_named(ocr.election_type)
    named = [t for t in TYPE_LABELS if t in from_title or t in from_type]
    if not named:
        return [Finding(ELECTION_TYPE_UNREAD, Kind.INFO, (),
                        "The sheet's title does not say which election it is.",
                        {"title": ocr.title, "election_type": ocr.election_type})]
    if sent in named:
        return []
    # Unsure only if every source that named a type was unsure of it.
    sources = [key for key, types in (("title", from_title), ("election_type", from_type)) if types]
    unsure = all(key in ocr.unsure for key in sources)
    looks = " or ".join(TYPE_LABELS[t] for t in named)
    return [Finding(
        "C8_ELECTION_TYPE", Kind.CHECK_FAILED, (),
        f"This sheet looks like {looks} but was sent as {TYPE_LABELS[sent]}{NOT_SURE if unsure else ''}.",
        {"title": ocr.title, "election_type": ocr.election_type, "named": named, "sent": sent,
         "unsure": unsure},
    )]


# The two header checks the phone warns about before Send (spec 8.23).
WRONG_SHEET_CODES: tuple[str, ...] = ("C8_ELECTION_TYPE", "C8_PU_CODE")


def sheet_header_findings(ocr: OcrReading, ctx: CheckContext) -> list[Finding]:
    """The sheet's polling unit code and election type against what it is
    being sent for, exactly as the full checks run them."""
    return _sheet_pu_code(ocr, ctx) + _sheet_election_type(ocr, ctx)


def _against_ocr(figures: Figures, ctx: CheckContext) -> list[Finding]:
    ocr = ctx.ocr
    if ocr is None:
        return []
    found = []
    agent = figures.flat()

    # Spec item 2: total valid votes vs the total under the party table.
    valid = agent["valid"]
    if ocr.table_total is not None and valid is not None and ocr.table_total != valid:
        found.append(Finding(
            "C2_TABLE_TOTAL", _ocr_kind(TABLE_TOTAL, ocr.unsure), ("valid", TABLE_TOTAL),
            f"Total valid votes ({valid}) does not match the total under the party table "
            f"({ocr.table_total}).",
            {"table_total": ocr.table_total, "unsure": TABLE_TOTAL in ocr.unsure},
        ))

    # Spec item 7: tracked party figures vs the words written beside them.
    for code, votes in figures.parties.items():
        words = ocr.party_words.get(code)
        if code == OTHERS_CODE or not words or votes is None:
            continue
        read = parse_number_words(words)
        key = f"words:{code}"
        if read is None:
            found.append(Finding(
                "C7_WORDS_UNREADABLE", Kind.INFO, (party_key(code),),
                f'{code}: the words on the sheet ("{words}") could not be read as a number.',
                {"words": words},
            ))
        elif read != votes:
            found.append(Finding(
                "C7_WORDS", _ocr_kind(key, ocr.unsure), (party_key(code),),
                f'{code}: the figure is {votes}, but the words on the sheet read "{words}" '
                f"({read}).",
                {"words": words, "words_value": read, "unsure": key in ocr.unsure},
            ))

    # Spec item 8: the sheet is for this PU and this election.
    found += _sheet_pu_code(ocr, ctx)
    election_type = _sheet_election_type(ocr, ctx)
    found += election_type
    # The per-election keywords are an extra check; one reason is enough when
    # the sheet already names another election.
    if ocr.title and not any(f.code == "C8_ELECTION_TYPE" for f in election_type):
        missing = [k for k in ctx.settings.sheet_title_keywords if not _title_mentions(ocr.title, k)]
        if missing:
            found.append(Finding(
                "C8_SHEET_TITLE", _ocr_kind("title", ocr.unsure), (),
                f'The sheet title reads "{ocr.title}", which does not mention '
                f"{' or '.join(missing)}. Check this is the right result sheet.",
                {"title": ocr.title, "missing": missing},
            ))

    # OCR and agent figures differ.
    read = ocr.figures.flat()
    for key, value in agent.items():
        ocr_value = read.get(key)
        if value is None or ocr_value is None or value == ocr_value:
            continue
        if key in ocr.unsure:
            found.append(Finding(
                "OCR_DIFF_UNSURE", Kind.INFO, (key,),
                f"{label(key)}: the photo may read {ocr_value} (not sure), the agent sent {value}.",
                {"ocr": ocr_value, "agent": value},
            ))
        else:
            found.append(Finding(
                "OCR_DIFF", Kind.OCR_DIFFERENCE, (key,),
                f"{label(key)}: the photo reads {ocr_value}, the agent sent {value}.",
                {"ocr": ocr_value, "agent": value},
            ))
    return found


def _normalise_sn(sn: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (sn or "").upper()).lstrip("0")


def _against_others(figures: Figures, ctx: CheckContext) -> list[Finding]:
    """Spec item 11 (and the S/N half of item 8)."""
    found = []
    sn = _normalise_sn(ctx.sn)
    mine = figures.flat()
    mine.pop("registered")
    comparable = figures.is_complete() and bool(figures.fields["valid"])
    for other in ctx.others:
        if sn and _normalise_sn(other.sn) == sn:
            found.append(Finding(
                "RF11_SAME_SN", Kind.RED_FLAG, (),
                f"Serial number {ctx.sn} was also sent for polling unit {other.pu_code}.",
                related_pu_code=other.pu_code,
            ))
        if ctx.photo_sha256 and other.photo_sha256 == ctx.photo_sha256:
            found.append(Finding(
                "RF11_SAME_PHOTO", Kind.RED_FLAG, (),
                f"The same photo was also sent for polling unit {other.pu_code}.",
                related_pu_code=other.pu_code,
            ))
        if comparable and other.same_ward and other.figures is not None:
            theirs = other.figures.flat()
            theirs.pop("registered")
            if theirs == mine:
                found.append(Finding(
                    "RF11_SAME_FIGURES", Kind.RED_FLAG, (),
                    f"Every figure except the register matches polling unit {other.pu_code} "
                    f"in the same ward.",
                    related_pu_code=other.pu_code,
                ))
    return found


def normalise_sn(sn: str | None) -> str:
    """The S/N as compared between submissions ("" when there is none)."""
    return _normalise_sn(sn)


def figures_fingerprint(figures: Figures) -> str | None:
    """A hash of every figure except the register, for finding identical
    results (RF11_SAME_FIGURES) without reading every other result. None when
    the result is not comparable (incomplete, or no valid votes)."""
    if not (figures.is_complete() and figures.fields["valid"]):
        return None
    values = figures.flat()
    values.pop("registered")
    canonical = ",".join(f"{k}={values[k]}" for k in sorted(values))
    return hashlib.sha256(canonical.encode()).hexdigest()


# --- The photo behind a result (server) ------------------------------------------

# What the server knows about the photo a result was sent with.
PHOTO_OK = "ok"  # stored, SHA-256 re-checked, a real JPEG
PHOTO_NONE = "none"
PHOTO_NOT_UPLOADED = "not_uploaded"
PHOTO_NOT_VERIFIED = "not_verified"  # stored, not yet re-checked by the worker
PHOTO_HASH_MISMATCH = "hash_mismatch"
PHOTO_NOT_JPEG = "not_jpeg"
PHOTO_MISSING = "missing"  # was stored; the file is no longer in storage

_PHOTO_PROBLEMS = {
    PHOTO_NONE: ("PHOTO_NONE", "No photo of the result sheet was sent with this result."),
    PHOTO_NOT_UPLOADED: (
        "PHOTO_NOT_UPLOADED",
        "The photo of the result sheet has not arrived, so there is no valid photo yet.",
    ),
    PHOTO_NOT_VERIFIED: (
        "PHOTO_NOT_VERIFIED",
        "The photo of the result sheet has not been checked yet, so there is no valid "
        "photo yet.",
    ),
    PHOTO_HASH_MISMATCH: (
        "PHOTO_HASH_MISMATCH",
        "The stored photo does not match the one taken on the phone (it was damaged or "
        "changed), so there is no valid photo.",
    ),
    PHOTO_NOT_JPEG: (
        "PHOTO_NOT_JPEG",
        "The photo file is not a readable picture, so there is no valid photo.",
    ),
    PHOTO_MISSING: (
        "PHOTO_FILE_MISSING",
        "Photo file missing from storage: the EC8A photo arrived and was stored, but the "
        "file is no longer there, so this result has no evidence.",
    ),
}


def photo_check(state: str, sheet: str = "EC8A") -> list[Finding]:
    """A result with no valid photo is flagged for a human. Evidence that was
    stored and then lost is a red flag: it must never go unnoticed.
    ``sheet`` names the form in the message (EC8A, or EC8B / EC8C)."""
    if state == PHOTO_OK:
        return []
    code, message = _PHOTO_PROBLEMS[state]
    if sheet != "EC8A":
        message = message.replace("EC8A", sheet)
    kind = Kind.RED_FLAG if state == PHOTO_MISSING else Kind.CHECK_FAILED
    return [Finding(code, kind, (), message, {"photo": state})]


def _sheet_not_read(ctx: CheckContext) -> list[Finding]:
    """A photo that is (or may yet be) there but has no reading: say the
    header was not checked, rather than passing in silence."""
    if ctx.ocr is not None or ctx.photo_state not in (PHOTO_OK, PHOTO_NOT_VERIFIED, PHOTO_NOT_UPLOADED):
        return []
    return [Finding(SHEET_NOT_READ, Kind.INFO, (),
                    "The photo has not been read yet, so the header was not checked.")]


def run_checks(figures: Figures, ctx: CheckContext) -> list[Finding]:
    """Every check, in spec order. Implausible-result flags (item 10) are added
    only when nothing else needs a human, as the spec asks."""
    found = [
        *(photo_check(ctx.photo_state) if ctx.photo_state is not None else []),
        *_sheet_not_read(ctx),
        *_own(figures, ctx.register_held),
        *_against_ocr(figures, ctx),
        *_against_others(figures, ctx),
    ]
    if not needs_human(found):
        found += _implausible(figures, ctx.settings)
    return found


# --- Suggestions for unsure digits ----------------------------------------------


@dataclass(frozen=True)
class Suggestion:
    key: str
    read: int
    suggested: int
    message: str


MAX_COMBINATIONS = 4096


def _balances(values: Mapping[str, int | None], party_keys: Sequence[str]) -> bool | None:
    """True if every arithmetic check that can run passes; None if none can."""
    results = []
    v = values
    if party_keys and _have(v, *party_keys, "valid"):
        results.append(sum(v[k] for k in party_keys) == v["valid"])
    if _have(v, "valid", TABLE_TOTAL):
        results.append(v["valid"] == v[TABLE_TOTAL])
    if _have(v, "spoiled", "rejected", "valid", "used"):
        results.append(v["spoiled"] + v["rejected"] + v["valid"] == v["used"])
    if _have(v, "used", "unused", "issued"):
        results.append(v["used"] + v["unused"] == v["issued"])
    return all(results) if results else None


def suggest_readings(reading: OcrReading) -> list[Suggestion]:
    """Where OCR was unsure of a figure, find the reading that makes the totals add up.

    Tries every combination of the unsure figures' alternatives. Suggests only
    when the reading as read does not balance and exactly one combination
    does. A suggestion is shown to the agent; it never changes a figure.
    """
    values = reading.flat()
    party_keys = [party_key(code) for code in reading.figures.parties]
    if _balances(values, party_keys) is not False:
        return []
    options = {
        key: [values[key], *(a for a in alts if a != values[key])]
        for key, alts in reading.alternatives.items()
        if key in values and values[key] is not None and alts
    }
    if not options:
        return []
    count = 1
    for choices in options.values():
        count *= len(choices)
    if count > MAX_COMBINATIONS:
        return []

    keys = list(options)
    balancing = []
    for combination in itertools.product(*(options[k] for k in keys)):
        trial = {**values, **dict(zip(keys, combination))}
        if _balances(trial, party_keys):
            balancing.append(dict(zip(keys, combination)))
            if len(balancing) > 1:
                return []
    if not balancing:
        return []
    return [
        Suggestion(
            key, values[key], value,
            f"{label(key)}: {values[key]} or {value}? With {value} the totals add up.",
        )
        for key, value in balancing[0].items()
        if value != values[key]
    ]
