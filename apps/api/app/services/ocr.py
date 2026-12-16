"""Reading an EC8A photo: the OcrProvider adapter and the fake provider.

A provider returns every party row on the sheet by party code. ``to_screen``
maps that to the confirm screen: tracked parties in ballot order, then OTHERS,
the other rows added up. OCR values are stored on their own
(``extracted_results``); they never overwrite agent figures, never approve
and never publish.
"""

import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.core.config import settings
from app.services.checks import TABLE_TOTAL, Figures, OcrReading, party_key
from app.services.ec8a import EC8A_FIELDS, OTHERS_CODE

FIELD_KEYS = tuple(f.key for f in EC8A_FIELDS)


class OcrError(Exception):
    """The provider could not read the photo. ``retryable`` False means trying
    again will not help (e.g. it is not an EC8A). ``rate_limited``: the
    provider asked us to slow down (HTTP 429, or 529 overloaded), optionally
    saying how long to wait (``retry_after``, seconds)."""

    def __init__(self, message: str, *, retryable: bool = True, rate_limited: bool = False,
                 retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.rate_limited = rate_limited
        self.retry_after = retry_after


@dataclass(frozen=True)
class OcrOutput:
    """What a provider read, by party code for every row on the sheet.

    ``unsure`` uses the checks' keys: field keys, ``party:<CODE>``,
    ``table_total``, ``words:<CODE>``, ``pu_code``, ``title``.
    """

    raw: dict[str, Any]
    fields: Mapping[str, int | None]
    parties: Mapping[str, int | None]
    party_words: Mapping[str, str] = field(default_factory=dict)
    table_total: int | None = None
    pu_code: str | None = None
    sn: str | None = None
    title: str | None = None
    unsure: frozenset[str] = frozenset()
    alternatives: Mapping[str, Sequence[int]] = field(default_factory=dict)


class OcrProvider(Protocol):
    model: str
    model_version: str

    def read(self, image: bytes, *, ballot: Sequence[str]) -> OcrOutput:
        """Read the sheet. ``ballot`` is every party code in ballot order."""
        ...


def _figure(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


@dataclass(frozen=True)
class ScreenReading:
    """An OcrOutput mapped to the election's confirm screen."""

    reading: OcrReading
    sn: str | None


def to_screen(out: OcrOutput, *, ballot: Sequence[str], tracked: Sequence[str]) -> ScreenReading:
    """Map a provider's output to tracked parties + OTHERS.

    A value that is not a whole number of 0 or more becomes "not read" and
    unsure. OTHERS is null if any other row was not read, and unsure if any
    of them was unsure.
    """
    unsure = set(out.unsure)
    fields = {}
    for key in FIELD_KEYS:
        value = _figure(out.fields.get(key))
        if value is None and out.fields.get(key) is not None:
            unsure.add(key)
        fields[key] = value

    rows = {}
    for code in ballot:
        raw_value = out.parties.get(code)
        value = _figure(raw_value)
        if value is None and raw_value is not None:
            unsure.add(party_key(code))
        rows[code] = value

    tracked_in_order = [c for c in ballot if c in tracked]
    others = [c for c in ballot if c not in tracked]
    parties: dict[str, int | None] = {c: rows[c] for c in tracked_in_order}
    other_values = [rows[c] for c in others]
    parties[OTHERS_CODE] = (
        sum(other_values) if others and all(v is not None for v in other_values) else None
    )
    unsure_others = [c for c in others if party_key(c) in unsure]
    for c in others:
        unsure.discard(party_key(c))
    if unsure_others:
        unsure.add(party_key(OTHERS_CODE))

    alternatives: dict[str, tuple[int, ...]] = {}
    for key, alts in out.alternatives.items():
        clean = tuple(a for a in (_figure(x) for x in alts) if a is not None)
        if not clean:
            continue
        if key in FIELD_KEYS or key == TABLE_TOTAL or key in {party_key(c) for c in tracked_in_order}:
            alternatives[key] = clean
    # One unsure other-party row with alternatives: shift OTHERS by the same amount.
    if len(unsure_others) == 1 and parties[OTHERS_CODE] is not None:
        code = unsure_others[0]
        alts = [a for a in (_figure(x) for x in out.alternatives.get(party_key(code), ())) if a is not None]
        if alts:
            base = parties[OTHERS_CODE] - rows[code]
            alternatives[party_key(OTHERS_CODE)] = tuple(base + a for a in alts)

    words = {c: str(w) for c, w in out.party_words.items() if c in tracked_in_order}
    unsure = {k for k in unsure if not (k.startswith("words:") and k[6:] not in tracked_in_order)}

    reading = OcrReading(
        figures=Figures(fields=fields, parties=parties),
        table_total=_figure(out.table_total),
        party_words=words,
        pu_code=out.pu_code,
        title=out.title,
        unsure=frozenset(unsure),
        alternatives=alternatives,
    )
    return ScreenReading(reading, out.sn)


# --- The fake provider (development and tests) ---------------------------------

# The sample sheet used by the checks' test cases (packages/ec8a-checks).
DEFAULT_FIELDS = {
    "registered": 812, "accredited": 412, "issued": 450, "unused": 45,
    "spoiled": 3, "rejected": 7, "valid": 395, "used": 405,
}
DEFAULT_PARTIES = {"ADC": 12, "APC": 140, "LP": 20, "NDC": 8, "PDP": 190}
DEFAULT_OTHERS_TOTAL = 25


class FakeOcrProvider:
    """Returns a configured reading instead of reading the photo.

    ``reading`` may set any of: fields, parties (by code), party_words,
    table_total, pu_code, sn, title, unsure, alternatives. Unset fields and
    parties come from the sample sheet; every other party on the ballot reads
    0, except the first, which carries the sample's 25 "other" votes.
    ``fail_times`` makes the first N calls fail; ``delay_seconds`` makes each
    call slow.
    """

    model = "fake"
    model_version = "1"

    def __init__(
        self,
        reading: Mapping[str, Any] | None = None,
        *,
        fail_times: int = 0,
        retryable: bool = True,
        delay_seconds: float = 0.0,
    ) -> None:
        self.reading = dict(reading or {})
        self.fail_times = fail_times
        self.retryable = retryable
        self.delay_seconds = delay_seconds
        self.calls = 0

    def read(self, image: bytes, *, ballot: Sequence[str]) -> OcrOutput:
        self.calls += 1
        if self.delay_seconds:
            time.sleep(self.delay_seconds)
        if self.calls <= self.fail_times:
            raise OcrError(f"Fake OCR failure {self.calls} of {self.fail_times}.", retryable=self.retryable)
        r = self.reading
        fields = {**DEFAULT_FIELDS, **r.get("fields", {})}
        parties: dict[str, Any] = {}
        first_other = True
        for code in ballot:
            if code in DEFAULT_PARTIES:
                parties[code] = DEFAULT_PARTIES[code]
            else:
                parties[code] = DEFAULT_OTHERS_TOTAL if first_other else 0
                first_other = False
        parties.update(r.get("parties", {}))
        table_total = r.get("table_total", fields.get("valid"))
        raw = {
            "fields": fields, "parties": parties, "party_words": r.get("party_words", {}),
            "table_total": table_total, "pu_code": r.get("pu_code"), "sn": r.get("sn"),
            "title": r.get("title"), "unsure": list(r.get("unsure", [])),
            "alternatives": r.get("alternatives", {}),
        }
        # The header boxes and names, and the election type, as the vision model sends them.
        for key in ("header", "election_type"):
            if key in r:
                raw[key] = r[key]
        pu_code = raw["pu_code"]
        if pu_code is None and "header" in r:
            from app.services.sheet_header import read_header

            pu_code = read_header(r).pu_code
        return OcrOutput(
            raw=raw,
            fields=fields,
            parties=parties,
            party_words=raw["party_words"],
            table_total=table_total,
            pu_code=pu_code,
            sn=raw["sn"],
            title=raw["title"],
            unsure=frozenset(raw["unsure"]),
            alternatives=raw["alternatives"],
        )


def get_ocr_provider() -> OcrProvider:
    if settings.ocr_provider == "fake":
        reading = None
        if settings.ocr_fake_file:
            reading = json.loads(settings.ocr_fake_file.read_text(encoding="utf-8"))
        return FakeOcrProvider(reading)
    from app.services.ocr_vision import PROVIDER_NAMES, build_provider

    if settings.ocr_provider in PROVIDER_NAMES:
        return build_provider(settings.ocr_provider)
    raise RuntimeError(
        f"OCR_PROVIDER={settings.ocr_provider!r} is not known; use fake, "
        + ", ".join(PROVIDER_NAMES) + "."
    )


# --- Collation sheets (EC8B ward, EC8C local government) ------------------------------------
#
# There is no EC8B or EC8C sample photo or layout yet, so no reader is built:
# inventing one would guess at a form nobody has checked. The provider below
# answers "not read" with the reason, every reading is still recorded
# (collation_readings), and the agent's typed figures are what counts. A real
# reader plugs in here once sample sheets have been collected and tested,
# like the EC8A accuracy gate (spec section 5).


@dataclass(frozen=True)
class CollationOcrOutput:
    """``figures`` is {"fields": {"valid": n}, "parties": {code: n}} when
    read; ``read`` False means nothing was read (``reason`` says why)."""

    read: bool
    reason: str | None = None
    figures: dict[str, Any] | None = None
    raw: dict[str, Any] | None = None


class CollationOcrProvider(Protocol):
    model: str
    model_version: str

    def read_collation(self, image: bytes, *, form: str, ballot: Sequence[str]) -> CollationOcrOutput: ...


class NoCollationLayout:
    """Records every collation photo as not read: there is no layout yet."""

    model = "none"
    model_version = "no-layout-1"

    def read_collation(self, image: bytes, *, form: str, ballot: Sequence[str]) -> CollationOcrOutput:
        return CollationOcrOutput(
            read=False,
            reason=f"There is no {form} reading layout yet, so this sheet is not read. "
                   "The agent's typed figures are used.",
            raw={"form": form, "bytes": len(image)},
        )


def get_collation_ocr_provider() -> CollationOcrProvider:
    return NoCollationLayout()
