"""Finding an agent to call from what was said or typed (spec 8.22).

The browser's speech recognition mishears Nigerian names ("Gang" for Gyang,
"Doda" for Dauda), so nothing here needs every word to match. Each candidate
(an agent on the day's lists in the caller's scope) gets a score from 0 to
100: spelling similarity (rapidfuzz) or a sound-alike key that treats common
Nigerian-name sound pairs as equal, on the agent's name, their other names
(agent_aliases), their polling unit's name, or a ward agent's ward. A
polling-unit code can be spoken digit by digit or as words ("zero zero six").
The best of up to 5 alternatives counts. Matches in the area on screen
(``near``) get a small lift, so they rank first.

Pure functions only (no database); app/api/v1/agents.py loads the candidates.
"""

import re
import uuid
from dataclasses import dataclass, field
from functools import lru_cache

from rapidfuzz import fuzz, process

# Below this nothing is offered ("No agent found ... Type the name instead").
FLOOR = 60
# The best few are returned.
LIMIT = 3
# A match in the area on screen: names +10, a polling-unit number +30.
NEAR_LIFT = 10
NEAR_LIFT_NUMBER = 30
# Each later alternative from the browser counts a little less.
ALTERNATIVE_STEP = 3
# Polling-unit and ward names count a little less than people's names.
PLACE_PENALTY = 10

# Sound pairs heard as one (spec 8.22), applied in this order, then doubled
# letters become one: gy/g, dh/d, ph/f, ch/c, kw/qu, au/o, plus ck/k and the
# common vowel spellings (ay/ey/ai -> e, ie/ee/ea -> i, a final y -> i).
SOUND_PAIRS: tuple[tuple[str, str], ...] = (
    ("ck", "k"), ("gy", "g"), ("dh", "d"), ("ph", "f"), ("ch", "c"), ("qu", "kw"),
    ("au", "o"), ("ay", "e"), ("ey", "e"), ("ai", "e"), ("ie", "i"), ("ee", "i"), ("ea", "i"),
)

SPOKEN_DIGITS = {
    "zero": "0", "oh": "0", "o": "0", "one": "1", "two": "2", "to": "2", "too": "2", "three": "3",
    "four": "4", "for": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}

_FILLER = re.compile(r"^(?:please\s+)?(?:call|ring|phone|dial)(?:\s+the)?(?:\s+|$)")
_WARD = re.compile(r"^ward\s+(?:agent|coordinator)(?:\s+(?:for|of|in))?(?:\s+(.*))?$")
_PU = re.compile(r"^(?:polling\s+unit|pu|p\s+u|unit)(?:\s+number)?(?:\s+(.*))?$")


@lru_cache(maxsize=65536)
def sound_key(word: str) -> str:
    """"Gyang" -> "gang", "Dauda" -> "doda", "Nanlay" -> "nanle"."""
    w = re.sub(r"[^a-z]", "", word.lower())
    for a, b in SOUND_PAIRS:
        w = w.replace(a, b)
    if w.endswith("y") and len(w) > 1:
        w = w[:-1] + "i"
    return re.sub(r"(.)\1+", r"\1", w)


def words_of(text: str) -> list[str]:
    """Lower-case words, punctuation dropped ("Pri. Sch." -> pri, sch)."""
    return [w for w in re.sub(r"[^a-z0-9]+", " ", text.lower()).split() if w]


@dataclass(frozen=True)
class Query:
    # "agent" (anything), "polling_unit" or "ward": what the words were said about.
    kind: str
    words: tuple[str, ...]
    # Set when everything said is digits ("006", "31 12 02 006", "zero zero six").
    digits: str | None
    # What was heard, as said (for "Save '<heard>' as another name").
    text: str


def parse(said: str, kind: str | None = None) -> Query | None:
    """"call Gyang" -> agent ("gyang"); "call polling unit zero zero six" ->
    polling_unit, digits "006"; "call ward agent Garkawa" -> ward. None when
    nothing is left to search for."""
    t = " ".join(re.sub(r"[.,!?;:'\"()]", " ", said.lower()).split())
    t = _FILLER.sub("", t).strip()
    k = kind or "agent"
    m = _WARD.match(t)
    if m:
        k, t = "ward", (m.group(1) or "").strip()
    else:
        m = _PU.match(t)
        if m:
            k, t = "polling_unit", (m.group(1) or "").strip()
        elif t.startswith("agent "):
            t = t[len("agent "):]
    words = tuple(words_of(t))
    if not words:
        return None
    digits = ""
    for w in words:
        if w.isdigit():
            digits += w
        elif w in SPOKEN_DIGITS:
            digits += SPOKEN_DIGITS[w]
        else:
            digits = ""
            break
    # A lone "o" or "to" is not a code.
    if digits and not any(ch.isdigit() for ch in t) and len(words) < 2:
        digits = ""
    if not digits and len("".join(words)) < 2:
        return None
    return Query(kind=k, words=words, digits=digits or None, text=" ".join(t.split()))


@dataclass
class Candidate:
    """An agent who could be called, with what they are known by."""
    agent_id: uuid.UUID
    name: str
    kind: str  # "polling_unit" or "ward"
    pu_id: uuid.UUID | None = None
    pu_code: str | None = None
    pu_name: str | None = None
    ward_id: uuid.UUID | None = None
    ward_name: str | None = None
    lga_id: uuid.UUID | None = None
    aliases: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Near:
    level: str  # "polling_unit", "ward" or "lga"
    id: str  # a uuid, or a polling-unit code


def in_area(c: Candidate, near: Near | None) -> bool:
    if near is None:
        return False
    if near.level == "polling_unit":
        return c.pu_id is not None and (str(c.pu_id) == near.id or c.pu_code == near.id)
    if near.level == "ward":
        return c.ward_id is not None and str(c.ward_id) == near.id
    return c.lga_id is not None and str(c.lga_id) == near.id


@dataclass
class Match:
    candidate: Candidate
    score: int
    in_area: bool
    # "name", "alias", "pu_code", "pu_name" or "ward".
    matched: str
    alias: str | None = None


def _code_digits(code: str | None) -> str:
    return "".join(ch for ch in (code or "") if ch.isdigit())


def code_score(digits: str, code: str | None) -> tuple[int, bool]:
    """(score, short): a whole code 100; part of one (4-8 digits, its start
    or end) 90; a polling-unit number alone ("006", "6") 70."""
    have = _code_digits(code)
    if not have:
        return 0, False
    d = digits
    if len(d) == 10 and d.startswith("0"):
        d = d[1:]
    if len(d) >= 9:
        return (100 if d == have else 0), False
    if len(d) >= 4:
        return (90 if have.endswith(d) or have.startswith(d) else 0), False
    return (70 if int(have[-3:]) == int(d) else 0), True


class _TokenScores:
    """Each query word against every distinct word of the candidates, once."""

    def __init__(self, vocab: list[str]) -> None:
        self.vocab = vocab
        self.keys = [sound_key(v) for v in vocab]
        self._cache: dict[str, dict[str, float]] = {}

    def of(self, q: str) -> dict[str, float]:
        if q in self._cache:
            return self._cache[q]
        out: dict[str, float] = {}
        for _, s, i in process.extract(q, self.vocab, scorer=fuzz.ratio, limit=None, score_cutoff=40):
            out[self.vocab[i]] = s
        qk = sound_key(q)
        if qk:
            for _, s, i in process.extract(qk, self.keys, scorer=fuzz.ratio, limit=None, score_cutoff=40):
                v = self.vocab[i]
                if s > out.get(v, 0):
                    out[v] = s
        # Typing the start of a name ("dau") finds it.
        if len(q) >= 2:
            floor = 85.0 if len(q) >= 3 else 75.0
            for v, k in zip(self.vocab, self.keys):
                if v.startswith(q) or (qk and len(qk) >= 2 and k.startswith(qk)):
                    if out.get(v, 0) < floor:
                        out[v] = floor
        self._cache[q] = out
        return out


def _field_score(scores: _TokenScores, q: Query, tokens: list[str]) -> float:
    if not tokens:
        return 0.0
    per = [max((scores.of(w).get(t, 0.0) for t in tokens), default=0.0) for w in q.words]
    best = sum(per) / len(per)
    if len(q.words) > 1:
        # "pwa jock" for Pwajok: the words said run together.
        joined = "".join(q.words)
        jk = sound_key(joined)
        for t in [*tokens, "".join(tokens)]:
            best = max(best, fuzz.ratio(joined, t), fuzz.ratio(jk, sound_key(t)) if jk else 0)
    return best


def rank(candidates: list[Candidate], alternatives: list[Query], near: Near | None = None,
         limit: int = LIMIT) -> list[Match]:
    """The best `limit` matches at or above FLOOR, best first (a tie goes to
    the area on screen, then the name)."""
    if not alternatives or not candidates:
        return []
    vocab: set[str] = set()
    fields: list[list[tuple[str, list[str], str | None]]] = []
    for c in candidates:
        f: list[tuple[str, list[str], str | None]] = [("name", words_of(c.name), None)]
        f += [("alias", words_of(a), a) for a in c.aliases]
        if c.pu_name:
            f.append(("pu_name", words_of(c.pu_name), None))
        if c.kind == "ward" and c.ward_name:
            f.append(("ward", words_of(c.ward_name), None))
        for _, toks, _ in f:
            vocab.update(toks)
        fields.append(f)
    scores = _TokenScores(sorted(vocab))

    best: dict[uuid.UUID, Match] = {}
    for i, q in enumerate(alternatives):
        step = ALTERNATIVE_STEP * i
        for c, f in zip(candidates, fields):
            here = in_area(c, near)
            top, how, alias = 0.0, "name", None
            if q.digits is not None:
                if c.kind == "polling_unit":
                    s, short = code_score(q.digits, c.pu_code)
                    if s and here:
                        s += NEAR_LIFT_NUMBER if short else NEAR_LIFT
                    top, how = float(s), "pu_code"
            else:
                for what, toks, a in f:
                    if q.kind == "polling_unit" and what != "pu_name":
                        continue
                    if q.kind == "ward" and what != "ward":
                        continue
                    s = _field_score(scores, q, toks)
                    if q.kind == "agent" and what in ("pu_name", "ward"):
                        s -= PLACE_PENALTY
                    if s > top:
                        top, how, alias = s, what, a
                if top and here:
                    top += NEAR_LIFT
            score = int(round(min(100.0, top) - step))
            if score < FLOOR:
                continue
            old = best.get(c.agent_id)
            if old is None or score > old.score:
                best[c.agent_id] = Match(c, score, here, how, alias)
    ordered = sorted(best.values(), key=lambda m: (-m.score, not m.in_area, m.candidate.name.lower()))
    return ordered[:limit]
