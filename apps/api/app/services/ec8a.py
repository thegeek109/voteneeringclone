"""Form EC8A: the fixed parts of the polling-unit result sheet.

The eight numbered fields are the same on every EC8A we capture (assumed for
the presidential variant too, until a sample confirms it). Party lists are
per-election configuration, never listed here.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Ec8aField:
    number: int
    key: str
    label: str


# In form order. The agent confirm screen shows them in exactly this order.
EC8A_FIELDS: tuple[Ec8aField, ...] = (
    Ec8aField(1, "registered", "Voters on the register"),
    Ec8aField(2, "accredited", "Accredited voters"),
    Ec8aField(3, "issued", "Ballot papers issued"),
    Ec8aField(4, "unused", "Unused ballot papers"),
    Ec8aField(5, "spoiled", "Spoiled ballot papers"),
    Ec8aField(6, "rejected", "Rejected ballots"),
    Ec8aField(7, "valid", "Total valid votes"),
    Ec8aField(8, "used", "Total used ballot papers"),
)

# The combined figure for every party that is not tracked on its own.
OTHERS_CODE = "OTHERS"
OTHERS_LABEL = "All other parties"

# The only photo type accepted. Phone cameras save JPEG; anything else is
# refused before upload and checked again (magic bytes) when stored.
PHOTO_CONTENT_TYPES: tuple[str, ...] = ("image/jpeg",)
