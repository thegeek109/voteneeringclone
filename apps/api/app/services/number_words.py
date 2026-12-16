"""Read a number written in English words, as on the EC8A party table.

Tolerant of the misspellings seen on hand-filled sheets ("FOURTY", "NINTY",
"HUNDERD", "TWELF") and of filler words ("AND", "ONLY", "VOTES"). Returns None
when the words cannot be read with confidence; a wrong guess is worse than
none, because the result is compared with the agent's figure.
"""

import re

UNITS = {
    "ZERO": 0, "NIL": 0, "NONE": 0, "ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4,
    "FIVE": 5, "SIX": 6, "SEVEN": 7, "EIGHT": 8, "NINE": 9, "TEN": 10,
    "ELEVEN": 11, "TWELVE": 12, "THIRTEEN": 13, "FOURTEEN": 14, "FIFTEEN": 15,
    "SIXTEEN": 16, "SEVENTEEN": 17, "EIGHTEEN": 18, "NINETEEN": 19,
}
TENS = {
    "TWENTY": 20, "THIRTY": 30, "FORTY": 40, "FIFTY": 50,
    "SIXTY": 60, "SEVENTY": 70, "EIGHTY": 80, "NINETY": 90,
}
SCALES = {"HUNDRED": 100, "THOUSAND": 1000}
FILLER = {"AND", "ONLY", "VOTE", "VOTES", "OF"}

VOCABULARY = {**UNITS, **TENS, **SCALES}


def _distance(a: str, b: str) -> int:
    """Levenshtein edit distance."""
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            current.append(
                min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb))
            )
        previous = current
    return previous[-1]


def _allowed_typos(word: str) -> int:
    if len(word) <= 3:
        return 0
    if len(word) <= 5:
        return 1
    return 2


def _match(token: str) -> str | None:
    """The vocabulary word this token most likely is, or None if unsure."""
    if token in VOCABULARY or token in FILLER:
        return token
    best: list[str] = []
    best_distance = None
    for word in VOCABULARY:
        d = _distance(token, word)
        if d > _allowed_typos(word):
            continue
        if best_distance is None or d < best_distance:
            best, best_distance = [word], d
        elif d == best_distance:
            best.append(word)
    if len(best) == 1:
        return best[0]
    return None


def parse_number_words(text: str | None) -> int | None:
    if not text:
        return None
    tokens = re.findall(r"[A-Z0-9]+", text.upper())
    if not tokens:
        return None
    if len(tokens) == 1 and tokens[0].isdigit():
        return int(tokens[0])

    total = 0
    current = 0
    seen_number = False
    last: str | None = None  # "unit", "tens", "hundred", "thousand"
    for token in tokens:
        word = _match(token)
        if word is None:
            return None
        if word in FILLER:
            continue
        seen_number = True
        if word in UNITS:
            value = UNITS[word]
            if last == "unit" or (last == "tens" and value >= 10):
                return None  # "FIVE SIX", "TWENTY TWELVE"
            current += value
            last = "unit"
        elif word in TENS:
            if last in ("unit", "tens"):
                return None
            current += TENS[word]
            last = "tens"
        elif word == "HUNDRED":
            if last == "hundred" or current >= 100:
                return None
            current = (current or 1) * 100
            last = "hundred"
        else:  # THOUSAND
            if last == "thousand":
                return None
            total += (current or 1) * 1000
            current = 0
            last = "thousand"
    if not seen_number:
        return None
    return total + current
