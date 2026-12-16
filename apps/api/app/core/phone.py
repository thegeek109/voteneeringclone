"""Nigerian mobile numbers. No imports from the app: config uses it too."""

import re

_PHONE_DIGITS = re.compile(r"[\s\-().]")


def normalize_phone(raw: str) -> str | None:
    """Nigerian mobile number to E.164 (+234XXXXXXXXXX), or None if invalid.

    Accepts 08031234567, 8031234567, 2348031234567, +2348031234567.
    """
    value = _PHONE_DIGITS.sub("", raw or "")
    if value.startswith("+"):
        value = value[1:]
    if not value.isdigit():
        return None
    if value.startswith("234") and len(value) == 13:
        national = value[3:]
    elif value.startswith("0") and len(value) == 11:
        national = value[1:]
    elif len(value) == 10:
        national = value
    else:
        return None
    if national[0] not in "789":
        return None
    return "+234" + national
