"""Hashing, tokens, TOTP and input normalisation for sign-in."""

import base64
import hashlib
import hmac
import re
import secrets
import time

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings
from app.core.phone import normalize_phone  # noqa: F401 - used as security.normalize_phone

_hasher = PasswordHasher()


def hash_secret(value: str) -> str:
    """Argon2 hash for PINs, passwords and one-time codes."""
    return _hasher.hash(value)


def verify_secret(stored_hash: str | None, value: str) -> bool:
    if not stored_hash:
        # Still spend the time so a missing account is not faster to reject.
        _hasher.hash(value)
        return False
    try:
        return _hasher.verify(stored_hash, value)
    except (VerificationError, InvalidHashError):
        return False


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_numeric_code(digits: int = 6) -> str:
    return "".join(secrets.choice("0123456789") for _ in range(digits))


# --- Device cookie ----------------------------------------------------------
# Set on each successful sign-in: "v1.<user id>.<device id>.<issued unix
# time>.<HMAC>". It proves this browser signed in to that account before, so
# its wrong attempts are counted apart from strangers'. Holds no secret of the
# account and grants no access by itself.


def _device_signature(payload: str) -> str:
    key = hashlib.sha256(f"device-cookie:{settings.secret_key}".encode("utf-8")).digest()
    mac = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode("ascii")


def new_device_token(user_id, now: float | None = None) -> str:
    issued = int(time.time() if now is None else now)
    payload = f"v1.{user_id}.{secrets.token_urlsafe(16)}.{issued}"
    return f"{payload}.{_device_signature(payload)}"


def device_token_user(token: str | None, now: float | None = None) -> str | None:
    """The user id a valid, unexpired device token was issued for, else None."""
    parts = (token or "").split(".")
    if len(parts) != 5 or parts[0] != "v1" or not parts[3].isdigit():
        return None
    payload = ".".join(parts[:4])
    if not secrets.compare_digest(_device_signature(payload), parts[4]):
        return None
    age = (time.time() if now is None else now) - int(parts[3])
    if age < 0 or age > settings.device_cookie_days * 86400:
        return None
    return parts[1]


# --- MFA (TOTP) -----------------------------------------------------------

def _fernet() -> Fernet:
    key = hashlib.sha256(settings.secret_key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_mfa_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode("utf-8")).decode("ascii")


def decrypt_mfa_secret(encrypted: str) -> str | None:
    try:
        return _fernet().decrypt(encrypted.encode("ascii")).decode("utf-8")
    except InvalidToken:
        return None


def encrypt_text(text: str) -> str:
    """Encrypted at rest with a key from SECRET_KEY (queued SMS texts)."""
    return _fernet().encrypt(text.encode("utf-8")).decode("ascii")


def decrypt_text(encrypted: str) -> str | None:
    """None if it cannot be read (e.g. SECRET_KEY changed)."""
    try:
        return _fernet().decrypt(encrypted.encode("ascii")).decode("utf-8")
    except InvalidToken:
        return None


def new_mfa_secret() -> str:
    return pyotp.random_base32()


def mfa_provisioning_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(
        name=email, issuer_name="Voteneering Situation Room"
    )


def verify_totp(
    secret: str, code: str, last_step: int | None, now: float | None = None
) -> int | None:
    """Return the accepted time-step, or None.

    Allows one step of clock drift either way and refuses any step at or
    before ``last_step`` so a code cannot be used twice.
    """
    code = code.strip().replace(" ", "")
    if not re.fullmatch(r"\d{6}", code):
        return None
    now = time.time() if now is None else now
    totp = pyotp.TOTP(secret)
    current = int(now // totp.interval)
    for step in (current - 1, current, current + 1):
        if last_step is not None and step <= last_step:
            continue
        if secrets.compare_digest(totp.generate_otp(step), code):
            return step
    return None


# --- Input normalisation ---------------------------------------------------

# Agent PINs: always six digits, always made by the system (generate_pin).
PIN_LENGTH = 6


def generate_pin() -> str:
    """A random 6-digit PIN from the OS's secure generator, never a weak one."""
    while True:
        pin = new_numeric_code(PIN_LENGTH)
        if is_valid_pin(pin):
            return pin


def is_agent_pin_shaped(pin: str) -> bool:
    return bool(re.fullmatch(rf"\d{{{PIN_LENGTH}}}", pin or ""))


def is_valid_pin(pin: str) -> bool:
    if not re.fullmatch(r"\d{4,6}", pin or ""):
        return False
    # Refuse the PINs anyone would try first.
    if len(set(pin)) == 1:
        return False
    if pin in "0123456789" or pin in "9876543210":
        return False
    return True


MIN_PASSWORD_LENGTH = 12


def is_valid_password(password: str) -> bool:
    return len(password or "") >= MIN_PASSWORD_LENGTH


# Temporary staff passwords: no 0/O, 1/I/L, so they can be read out loud.
TEMP_PASSWORD_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def generate_temporary_password() -> str:
    """Four groups of four from the OS's secure generator, e.g.
    "K7QM-2WXR-H9TD-PB4N" (about 79 bits). Shown once, stored only as a hash."""
    return "-".join(
        "".join(secrets.choice(TEMP_PASSWORD_ALPHABET) for _ in range(4))
        for _ in range(4)
    )


# State, LGA, ward, PU. The state part is two digits ("31", as INEC's
# polling-unit list writes it) or the same with one leading zero ("031").
PU_CODE_PATTERN = re.compile(r"^0?(\d{2})-(\d{2})-(\d{2})-(\d{3})$")


def parse_pu_code(raw: str) -> tuple[str, str, str, str] | None:
    """Split a PU code into its four text parts, in the canonical form, or None.

    Canonical form: "31-12-02-006" (two-digit state). "031-12-02-006" is
    accepted too and gives the same parts. Codes are text with leading zeros
    kept; a value like "31-12-2-6" (what a spreadsheet does to codes) is
    refused, not padded, because we cannot be sure which digits were lost.
    """
    match = PU_CODE_PATTERN.fullmatch((raw or "").strip())
    if not match:
        return None
    return match.group(1), match.group(2), match.group(3), match.group(4)


def canonical_pu_code(raw: str) -> str | None:
    """"031-12-02-006" or "31-12-02-006" -> "31-12-02-006"; None if malformed."""
    parts = parse_pu_code(raw)
    return "-".join(parts) if parts else None


def canonical_state_code(code: str) -> str:
    """"031" -> "31": state codes compare in their two-digit form."""
    code = (code or "").strip()
    return code[1:] if len(code) == 3 and code.startswith("0") else code


def pu_code_search_term(q: str) -> str:
    """A search box value as it would appear in a canonical code: "031-05" -> "31-05"."""
    q = (q or "").strip()
    return q[1:] if re.match(r"^0\d{2}-", q) else q
