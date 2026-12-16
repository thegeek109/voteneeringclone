"""SMS adapter: the console sender (development) and eBulkSMS (real).

``can_deliver`` says whether a sender really reaches phones. Only a real
provider says yes; with the console sender anything that must reach the agent
(a new PIN) is refused rather than written to the log.

eBulkSMS (``SMS_PROVIDER=ebulksms``), JSON API only:
  - send: POST {base}/sendsms.json, one recipient per request (each PIN
    differs), our ``msgid`` the same on every retry. Never their HTTP GET
    send (the key would be in the URL) and never their getapikey method.
  - delivery reports: GET {base}/getdlr.json (key in the query string).
  - balance: GET {base}/balance/{username}/{apikey} (key in the path).
The key is in those two URLs, so they are never logged: httpx's request
lines naming them are dropped (``_HideSecrets``) and every error message is
masked before it is raised.

Messages to agents are queued and sent by the worker
(``app.services.sms_messages``); ``send_to_agent`` keeps the test-agent guard
for anything sent directly.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from app.core.config import Settings, settings

logger = logging.getLogger("app.sms")

EBULKSMS_BASE_URL = "https://api.ebulksms.com"

# The approved OTP template. Only the PIN changes; nothing else may.
PIN_MESSAGE_TEMPLATE = (
    "Kefiano: Your agent PIN is {pin}. Do not share it with anyone. "
    "Use it to sign in to the Situation Room app."
)


def pin_message(pin: str) -> str:
    """The one SMS text the app sends: the approved template with the PIN."""
    if not re.fullmatch(r"\d{6}", pin):
        raise ValueError("A PIN is six digits.")
    return PIN_MESSAGE_TEMPLATE.format(pin=pin)


# GSM 03.38 basic character set (one septet each) and its extension table
# (two septets each). Anything else makes the message UCS-2 (70 a page).
_GSM7_BASIC = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
_GSM7_EXTENDED = set("^{}\\[~]|€\f")


def gsm7_length(text: str) -> int | None:
    """Septets the text takes in GSM-7, or None if it needs UCS-2."""
    n = 0
    for ch in text:
        if ch in _GSM7_BASIC:
            n += 1
        elif ch in _GSM7_EXTENDED:
            n += 2
        else:
            return None
    return n


def sms_segments(text: str) -> int:
    """How many SMS pages the text costs (GSM-7: 160, then 153 a page;
    UCS-2: 70, then 67)."""
    septets = gsm7_length(text)
    if septets is not None:
        return 1 if septets <= 160 else -(-septets // 153)
    return 1 if len(text) <= 70 else -(-len(text) // 67)


def msisdn(phone: str) -> str:
    """+2348031234567 -> 2348031234567: full international form, no "+"."""
    digits = phone[1:] if phone.startswith("+") else phone
    if not re.fullmatch(r"234[789]\d{9}", digits):
        raise ValueError("Not a Nigerian mobile number in international form.")
    return digits


def last4(phone: str | None) -> str | None:
    return phone[-4:] if phone else None


_LONG_DIGITS = re.compile(r"\+?\d{7,}")


def mask_numbers(value: Any) -> Any:
    """Phone numbers (7+ digits) anywhere in a report, reduced to the last 4."""
    if isinstance(value, str):
        return _LONG_DIGITS.sub(lambda m: "…" + m.group(0)[-4:], value)
    if isinstance(value, dict):
        return {k: mask_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_numbers(v) for v in value]
    return value


# --- What a provider answers ----------------------------------------------------------------

SUCCESS = "SUCCESS"
# The number is wrong: never sent again by the system (a person may resend).
PERMANENT = frozenset({"INVALID_RECIPIENT", "MISSING_RECIPIENT"})
# Out of credit: pause all sending and tell the super admins.
PAUSE = frozenset({"INSUFFICIENT_CREDIT"})
# Our account or set-up is wrong (every message would fail the same way):
# stop all sending and tell the super admins.
STOP = frozenset({
    "AUTH_FAILURE", "INVALID_SENDER", "INVALID_MESSAGE", "MISSING_USERNAME", "MISSING_APIKEY",
    "MISSING_SENDER", "MISSING_MESSAGE", "INVALID_JSON", "UNKNOWN_CONTENTTYPE",
})

PROVIDER_REASONS = {
    "INVALID_RECIPIENT": "The phone number is not valid for SMS.",
    "MISSING_RECIPIENT": "No phone number reached eBulkSMS.",
    "INSUFFICIENT_CREDIT": "The eBulkSMS account is out of credit.",
    "AUTH_FAILURE": "eBulkSMS refused the username or API key.",
    "INVALID_SENDER": "eBulkSMS refused the sender name.",
    "INVALID_MESSAGE": "eBulkSMS refused the message text.",
    "UNKNOWN_ERROR": "eBulkSMS reported an unknown error.",
}


def provider_reason(status: str) -> str:
    return PROVIDER_REASONS.get(status, f"eBulkSMS answered {status}.")


@dataclass(frozen=True)
class SendResult:
    status: str  # the provider's status word (SUCCESS, INVALID_RECIPIENT, ...)
    units: Decimal | None = None  # units charged ("cost")
    total_sent: int | None = None


class SmsTransientError(Exception):
    """No answer, or a 5xx: send again later with the same msgid."""


class SmsProviderError(Exception):
    """An answer that cannot be read (never contains the key)."""


@dataclass(frozen=True)
class DeliveryReport:
    msgid: str | None
    status: str | None
    raw: dict[str, Any] = field(default_factory=dict)


class SmsSender(Protocol):
    # True only for a provider that really delivers messages to phones.
    can_deliver: bool

    def send(self, phone: str, message: str, msgid: str | None = None) -> SendResult: ...


class ConsoleSmsSender:
    """Development only: writes the message to the server log (number masked).
    Never used for a PIN: it does not deliver, and the log must not hold PINs."""

    can_deliver = False

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send(self, phone: str, message: str, msgid: str | None = None) -> SendResult:
        self.sent.append((phone, message))
        logger.warning("SMS to …%s: %s", last4(phone), message)
        return SendResult(SUCCESS)


class _HideSecrets(logging.Filter):
    """Drops httpx/httpcore log lines that carry the eBulkSMS key or username
    (the balance and delivery-report URLs hold them)."""

    def __init__(self, secrets: list[str]) -> None:
        super().__init__()
        self.secrets = [s for s in secrets if s]

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            text = record.getMessage()
        except Exception:  # noqa: BLE001 - an unformattable record: drop it to be safe
            return False
        return not any(s in text or quote(s, safe="") in text for s in self.secrets)


class EbulkSmsSender:
    can_deliver = True

    def __init__(self, cfg: Settings | None = None, transport: httpx.BaseTransport | None = None,
                 timeout: float = 20.0) -> None:
        cfg = cfg or settings
        if not cfg.ebulksms_username or not cfg.ebulksms_api_key:
            raise RuntimeError("EBULKSMS_USERNAME and EBULKSMS_API_KEY must be set.")
        self.username = cfg.ebulksms_username
        self.api_key = cfg.ebulksms_api_key
        self.sender = cfg.ebulksms_sender
        self.dnd = "1" if cfg.ebulksms_dnd else "0"
        self.base = cfg.ebulksms_base_url.rstrip("/")
        self._client = httpx.Client(timeout=timeout, transport=transport, follow_redirects=False)
        self._hide = _HideSecrets([self.api_key, self.username])
        for name in ("httpx", "httpcore"):
            logging.getLogger(name).addFilter(self._hide)

    def close(self) -> None:
        self._client.close()
        for name in ("httpx", "httpcore"):
            logging.getLogger(name).removeFilter(self._hide)

    def _mask(self, text: str) -> str:
        for s in (self.api_key, quote(self.api_key, safe=""), self.username, quote(self.username, safe="")):
            if s:
                text = text.replace(s, "***")
        return text

    def _get(self, url: str, **kw) -> httpx.Response:
        try:
            r = self._client.get(url, **kw)
        except httpx.HTTPError as exc:
            # The exception text may hold the URL (and so the key): only its type.
            raise SmsTransientError(f"eBulkSMS could not be reached ({type(exc).__name__}).") from None
        if r.status_code >= 500:
            raise SmsTransientError(f"eBulkSMS answered HTTP {r.status_code}.")
        if r.status_code >= 400:
            raise SmsProviderError(f"eBulkSMS answered HTTP {r.status_code}.")
        return r

    def send(self, phone: str, message: str, msgid: str | None = None) -> SendResult:
        body = {"SMS": {
            "auth": {"username": self.username, "apikey": self.api_key},
            "message": {"sender": self.sender, "messagetext": message, "flash": "0"},
            "recipients": {"gsm": [{"msidn": msisdn(phone), "msgid": msgid or ""}]},
            "dndsender": self.dnd,
        }}
        try:
            r = self._client.post(f"{self.base}/sendsms.json", json=body,
                                  headers={"Content-Type": "application/json"})
        except httpx.HTTPError as exc:
            # A timeout may mean it was sent: the retry uses the same msgid.
            raise SmsTransientError(f"eBulkSMS could not be reached ({type(exc).__name__}).") from None
        if r.status_code >= 500:
            raise SmsTransientError(f"eBulkSMS answered HTTP {r.status_code}.")
        try:
            answer = r.json()["response"]
            status = str(answer["status"]).strip().upper()
        except Exception:  # noqa: BLE001 - anything unreadable
            if r.status_code >= 400:
                raise SmsProviderError(f"eBulkSMS answered HTTP {r.status_code}.") from None
            raise SmsTransientError("eBulkSMS's answer could not be read.") from None
        return SendResult(status=status, units=_decimal(answer.get("cost")),
                          total_sent=_int(answer.get("totalsent")))

    def delivery_reports(self, msgid: str | None = None) -> list[DeliveryReport]:
        """Reports not yet collected (eBulkSMS gives each only once: the
        caller saves them at once). Up to 1,000 a call without ``msgid``."""
        params = {"username": self.username, "apikey": self.api_key}
        if msgid:
            params["uniqueid"] = msgid
        r = self._get(f"{self.base}/getdlr.json", params=params)
        try:
            data = r.json()
        except Exception:  # noqa: BLE001
            raise SmsProviderError("eBulkSMS's delivery reports could not be read.") from None
        return parse_reports(data)

    def balance(self) -> Decimal:
        """Units left on the account (eBulkSMS answers plain text)."""
        url = f"{self.base}/balance/{quote(self.username, safe='')}/{quote(self.api_key, safe='')}"
        r = self._get(url)
        return parse_balance(self._mask(r.text))


def parse_balance(text: str) -> Decimal:
    value = (text or "").strip().replace(",", "")
    try:
        units = Decimal(value)
    except InvalidOperation:
        word = re.sub(r"[^A-Z_]", "", value.upper())[:40]
        raise SmsProviderError(f"eBulkSMS did not give a balance ({word or 'no number'}).") from None
    if not units.is_finite():
        raise SmsProviderError("eBulkSMS did not give a balance.")
    return units


# The delivery-report format is not in eBulkSMS's public documentation, so
# it is read loosely: a list of reports, or one under a key such as "dlr";
# each report's id and status under any of the usual names.
_ID_KEYS = ("uniqueid", "msgid", "messageid", "message_id", "id")
_STATUS_KEYS = ("status", "dlrstatus", "dlr_status", "deliverystatus", "delivery_status", "state")


def parse_reports(data: Any) -> list[DeliveryReport]:
    items: Any = data
    if isinstance(data, dict):
        for key in ("dlr", "dlrs", "data", "reports", "report", "response", "messages"):
            if key in data:
                items = data[key]
                break
        else:
            items = [data] if any(k in data for k in _ID_KEYS) else []
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        return []
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        low = {str(k).lower(): v for k, v in item.items()}
        msgid = next((str(low[k]) for k in _ID_KEYS if low.get(k) not in (None, "")), None)
        status = next((str(low[k]) for k in _STATUS_KEYS if low.get(k) not in (None, "")), None)
        out.append(DeliveryReport(msgid=msgid, status=status, raw=mask_numbers(item)))
    return out


_DELIVERED = ("DELIVRD", "DELIVERED", "SUCCESS")
_FAILED = ("UNDELIV", "FAIL", "REJECT", "EXPIRED", "DELETED", "BLACKLIST", "DND", "INVALID")


def report_outcome(status: str | None) -> str | None:
    """"delivered", "failed", or None (not final yet, or not understood)."""
    s = (status or "").upper()
    if any(w in s for w in _FAILED):
        return "failed"
    if any(w in s for w in _DELIVERED):
        return "delivered"
    return None


def _decimal(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value).replace(",", "")) if value not in (None, "") else None
    except InvalidOperation:
        return None


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def ebulksms_problems(cfg: Settings) -> list[str]:
    """Settings that would stop eBulkSMS working (checked at start-up)."""
    problems = []
    missing = [n for n, v in (("EBULKSMS_USERNAME", cfg.ebulksms_username),
                              ("EBULKSMS_API_KEY", cfg.ebulksms_api_key)) if not v]
    if missing:
        problems.append(f"SMS_PROVIDER is 'ebulksms' but {', '.join(missing)} is not set.")
    if not re.fullmatch(r"[A-Za-z0-9 ]{1,11}", cfg.ebulksms_sender or ""):
        problems.append("EBULKSMS_SENDER must be 1 to 11 letters or digits.")
    return problems


def allowlisted_numbers(cfg: Settings | None = None) -> set[str]:
    """SMS_TEST_ALLOWLIST as +234 numbers (anything unreadable is ignored)."""
    from app.core.phone import normalize_phone

    raw = (cfg or settings).sms_test_allowlist or ""
    return {p for p in (normalize_phone(x) for x in re.split(r"[,;\s]+", raw) if x) if p}


class SmsRefused(Exception):
    """The message must not go to this person (a test agent)."""


def send_to_agent(db, agent, message: str, sender: SmsSender | None = None) -> SendResult:
    """Send an agent a message at once (no queue). The test-agent guard holds:
    a test agent (synthetic number, or only on test elections' lists) never
    receives one. PINs go through the queue (``sms_messages``) instead."""
    from app.services.test_elections import NO_SMS_FOR_TEST_AGENTS, is_test_agent

    if is_test_agent(db, agent):
        logger.info("SMS not sent: test agent %s", agent.id)
        raise SmsRefused(NO_SMS_FOR_TEST_AGENTS)
    return (sender or get_sms_sender()).send(agent.phone, message)


_sender: SmsSender | None = None


def get_sms_sender() -> SmsSender:
    global _sender
    if _sender is None:
        if settings.sms_provider == "console":
            _sender = ConsoleSmsSender()
        elif settings.sms_provider == "ebulksms":
            _sender = EbulkSmsSender()
        else:
            raise RuntimeError(f"Unknown SMS_PROVIDER {settings.sms_provider!r}")
    return _sender
