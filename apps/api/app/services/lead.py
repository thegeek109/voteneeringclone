"""Our party's lead over the strongest other party (spec 8.24).

The one rule, shared by the room (``ownLead`` in apps/web/src/lib/results/
summary.ts) and the executive pages; both run packages/lead/vectors.json.

- The rival is the tracked party with the most votes after ours; a tie goes
  to the earlier party on the ballot. "All other parties" (OTHERS) is never
  the rival: it is many parties, not one.
- No own party, or one not on the list: no lead (None).
- "Too close to call": the margin is under 1 percentage point of ours plus
  the rival's votes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

OTHERS = "OTHERS"
TOO_CLOSE_PCT = 1.0


@dataclass(frozen=True)
class Lead:
    own: str
    own_votes: int
    rival: str | None
    rival_votes: int

    @property
    def margin(self) -> int:
        return self.own_votes - self.rival_votes

    @property
    def two_party(self) -> int:
        return self.own_votes + self.rival_votes


def own_lead(parties: Sequence[str], totals: Mapping[str, int], own: str | None) -> Lead | None:
    """``parties`` in ballot order (OTHERS may be among them)."""
    if not own or own not in parties or own == OTHERS:
        return None
    rival: str | None = None
    for code in parties:
        if code in (own, OTHERS):
            continue
        if rival is None or totals.get(code, 0) > totals.get(rival, 0):
            rival = code
    return Lead(own=own, own_votes=int(totals.get(own, 0)), rival=rival,
                rival_votes=int(totals.get(rival, 0)) if rival else 0)


def standing(lead: Lead | None, approved_units: int) -> str:
    """ahead | close | behind | none (no results yet) | unset (no own party)."""
    if lead is None:
        return "unset"
    if approved_units == 0 or lead.two_party == 0:
        return "none"
    if abs(lead.margin) * 100 < TOO_CLOSE_PCT * lead.two_party:
        return "close"
    return "ahead" if lead.margin > 0 else "behind"


STANDING_LABELS = {"ahead": "Ahead", "close": "Too close", "behind": "Behind", "none": "No results yet",
                  "unset": "No party set"}
