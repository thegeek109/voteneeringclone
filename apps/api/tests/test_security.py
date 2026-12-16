"""Pure unit tests: no database needed."""

import pyotp
import pytest

from app.core.security import (
    decrypt_mfa_secret,
    encrypt_mfa_secret,
    hash_secret,
    is_valid_password,
    is_valid_pin,
    new_mfa_secret,
    normalize_phone,
    canonical_pu_code,
    canonical_state_code,
    parse_pu_code,
    pu_code_search_term,
    token_digest,
    verify_secret,
    verify_totp,
)


@pytest.mark.parametrize(
    "raw",
    ["08031234567", "8031234567", "2348031234567", "+2348031234567",
     "+234 803 123 4567", "0803-123-4567"],
)
def test_phone_numbers_normalise_to_e164(raw):
    assert normalize_phone(raw) == "+2348031234567"


@pytest.mark.parametrize(
    "raw", ["", "0803123456", "080312345678", "05031234567", "abc", "+44 7700 900123"]
)
def test_invalid_phone_numbers_are_refused(raw):
    assert normalize_phone(raw) is None


@pytest.mark.parametrize("pin", ["2580", "19736", "802413"])
def test_valid_pins(pin):
    assert is_valid_pin(pin)


@pytest.mark.parametrize(
    "pin", ["", "123", "1234567", "12a4", "0000", "1111", "1234", "123456", "9876", "4321"]
)
def test_weak_or_malformed_pins_are_refused(pin):
    assert not is_valid_pin(pin)


def test_password_minimum_length():
    assert not is_valid_password("short-pass1")
    assert is_valid_password("a-long-enough-password")


def test_pu_codes_stay_text_with_leading_zeros():
    assert parse_pu_code("31-12-02-006") == ("31", "12", "02", "006")
    assert parse_pu_code(" 31-01-01-001 ") == ("31", "01", "01", "001")


def test_the_three_digit_state_form_gives_the_canonical_code():
    assert parse_pu_code("031-12-02-006") == ("31", "12", "02", "006")
    assert canonical_pu_code(" 031-05-01-001 ") == "31-05-01-001"
    assert canonical_pu_code("31-05-01-001") == "31-05-01-001"
    assert canonical_state_code("031") == "31"
    assert canonical_state_code("31") == "31"
    assert pu_code_search_term("031-05") == "31-05"
    assert pu_code_search_term("Jos") == "Jos"


@pytest.mark.parametrize(
    "raw", ["31-12-2-6", "031-12-02-06", "031120200 6", "03112020006", "031/12/02/006", "",
            "131-12-02-006", "0031-12-02-006", "1-12-02-006", "x31-12-02-006"]
)
def test_malformed_pu_codes_are_refused_not_padded(raw):
    assert parse_pu_code(raw) is None


def test_hash_and_verify():
    stored = hash_secret("2580")
    assert stored != "2580"
    assert verify_secret(stored, "2580")
    assert not verify_secret(stored, "2581")
    assert not verify_secret(None, "2580")
    assert not verify_secret("not-a-hash", "2580")


def test_token_digest_is_stable_sha256():
    assert token_digest("abc") == token_digest("abc")
    assert len(token_digest("abc")) == 64


def test_mfa_secret_round_trip():
    secret = new_mfa_secret()
    encrypted = encrypt_mfa_secret(secret)
    assert secret not in encrypted
    assert decrypt_mfa_secret(encrypted) == secret
    assert decrypt_mfa_secret("garbage") is None


def test_totp_accepts_current_code_once():
    secret = new_mfa_secret()
    now = 1_800_000_000.0
    code = pyotp.TOTP(secret).at(now)
    step = verify_totp(secret, code, None, now=now)
    assert step == int(now // 30)
    # The same code cannot be used again.
    assert verify_totp(secret, code, step, now=now) is None


def test_totp_allows_one_step_of_drift_only():
    secret = new_mfa_secret()
    now = 1_800_000_000.0
    totp = pyotp.TOTP(secret)
    assert verify_totp(secret, totp.at(now - 30), None, now=now) is not None
    assert verify_totp(secret, totp.at(now + 30), None, now=now) is not None
    assert verify_totp(secret, totp.at(now - 90), None, now=now) is None


def test_totp_rejects_non_digits():
    assert verify_totp(new_mfa_secret(), "12ab56", None) is None
