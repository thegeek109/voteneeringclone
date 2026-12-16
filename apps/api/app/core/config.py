from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.phone import normalize_phone

API_ROOT = Path(__file__).resolve().parents[2]

DEV_SECRET_KEY = "dev-only-insecure-secret-key-change-me"


class Settings(BaseSettings):
    app_name: str = "Voteneering Situation Room API"
    app_version: str = "0.1.0"
    database_url: str
    # Migrations only (alembic/env.py): the table owner's address when the app
    # role does not own the tables. Unset: migrations use DATABASE_URL.
    migration_database_url: str | None = None
    test_database_url: str | None = None

    # "production" turns on the startup guard (app/core/startup.py), which
    # refuses to start with any development-only setting below. "demo" (the
    # free public demo) allows the stand-ins but still needs secure cookies
    # and a real SECRET_KEY.
    environment: Literal["development", "test", "demo", "production"] = "development"

    # Used to encrypt MFA secrets at rest. Must be set in production.
    secret_key: str = DEV_SECRET_KEY

    # Development stand-ins: "console" SMS writes codes to the log, "local"
    # storage keeps photos on disk, "fake" OCR returns a canned reading.
    sms_provider: str = "console"
    # eBulkSMS (SMS_PROVIDER=ebulksms). The key is a secret: never logged.
    ebulksms_username: str | None = None  # the account's email address
    ebulksms_api_key: str | None = None
    ebulksms_sender: str = "Kefiano"  # the approved sender name (11 characters at most)
    ebulksms_dnd: bool = True  # route to numbers on the Do-Not-Disturb list too
    ebulksms_low_balance: float = 500  # warn super admins below this many units
    # Only for tests and the e2e walk's fake server; production refuses any other.
    ebulksms_base_url: str = "https://api.ebulksms.com"
    # Staff numbers (comma-separated) that may receive SMS although they are on
    # a TEST day's list; each such message is audited. Synthetic numbers never.
    sms_test_allowlist: str = ""
    # At most one message per this many milliseconds (all workers together).
    sms_min_interval_ms: int = 250
    storage_provider: str = "local"
    ocr_provider: str = "fake"

    # OCR_PROVIDER=fake: a JSON file with the reading to return (format in
    # app/services/ocr.py, FakeOcrProvider). Unset: the built-in sample sheet.
    ocr_fake_file: Path | None = None

    # Real OCR (OCR_PROVIDER=anthropic | qwen | deepseek): a vision model
    # reads the sheet (app/services/ocr_vision.py). Keys are secrets: set
    # them in .env only. The model gets a copy scaled so its long side is
    # ocr_image_long_edge px; the stored original is never touched.
    anthropic_api_key: str | None = None
    ocr_anthropic_model: str = "claude-sonnet-5-5"
    ocr_anthropic_effort: Literal["low", "medium", "high"] = "medium"
    # OpenAI-compatible providers. Qwen (Alibaba Model Studio) in Frankfurt
    # needs the workspace's own address from the console, e.g.
    # https://<WorkspaceId>.eu-central-1.maas.aliyuncs.com/compatible-mode/v1
    ocr_qwen_api_key: str | None = None
    ocr_qwen_base_url: str | None = None
    ocr_qwen_model: str | None = None
    ocr_deepseek_api_key: str | None = None
    ocr_deepseek_base_url: str = "https://api.deepseek.com"
    ocr_deepseek_model: str = "deepseek-flash"
    # US dollars per million input / output tokens, for the cost per form.
    # Built in for Claude models; set these for Qwen and DeepSeek.
    ocr_qwen_price_in: float | None = None
    ocr_qwen_price_out: float | None = None
    ocr_deepseek_price_in: float | None = None
    ocr_deepseek_price_out: float | None = None
    ocr_image_long_edge: int = 2000
    # One model call; must stay well under job_lease_seconds.
    # About 30 s; a slower answer is tried again later with back-off.
    ocr_timeout_seconds: float = 30.0

    # Background worker (python -m app.worker): how often it looks for jobs
    # when idle, and how long it holds a job before another worker may take
    # it over (longer than the slowest OCR call).
    worker_poll_seconds: float = 1.0
    # Jobs one worker process runs at once (threads; each claims with SKIP
    # LOCKED, so no job runs twice). Its database pool is sized to match.
    worker_concurrency: int = Field(8, ge=1, le=32)
    job_lease_seconds: int = 300

    # Local photo storage (STORAGE_PROVIDER=local): a folder git ignores.
    storage_local_dir: Path = API_ROOT / "var" / "uploads"
    # How long a signed upload link and a signed view link stay valid.
    upload_link_minutes: int = 30
    view_link_seconds: int = 300

    # Cloudflare R2 (STORAGE_PROVIDER=r2): a private bucket, never public;
    # phones upload and staff view through short-lived presigned links. The
    # keys are secrets: set them in the host's settings, never in a file.
    r2_account_id: str | None = None
    r2_access_key_id: str | None = None
    r2_secret_access_key: str | None = None
    r2_bucket: str | None = None
    # Only for tests or another S3-compatible store; default: the account's R2 address.
    r2_endpoint: str | None = None

    # INEC IReV fetcher (app/services/irev_fetch.py). It reads the JSON the
    # public IReV site reads, at a person's pace, and stops on any block.
    irev_api_base: str = "https://dolphin-app-sleqh.ondigitalocean.app/api/v1"
    irev_max_requests_per_second: float = 2.0
    # How often a cycle runs for each election mapped to IReV.
    irev_fetch_every_minutes: int = 5
    # Wards outside the election's watch states are read in a slow pass
    # spread over this long (the whole country once, oldest first).
    irev_slow_pass_minutes: int = 60
    # How long the fetcher stays stopped after a 429, a 403 or a challenge page.
    irev_pause_minutes: int = 30
    irev_user_agent: str = "Voteneering-SituationRoom/1.0 (INEC IReV comparison; polite fetcher)"

    # Addresses of our own reverse proxies (comma-separated IPs or CIDRs).
    # X-Forwarded-For is trusted only from these, so the audit log records
    # the phone's address rather than the proxy's. Loopback covers the Next
    # dev server forwarding /api/v1 on the same machine.
    trusted_proxies: str = "127.0.0.1/32,::1/128"
    # A header our edge proxy sets to the caller's address, overwriting
    # anything the caller sent (Railway's edge sets X-Real-IP). Read only
    # from TRUSTED_PROXIES, and before X-Forwarded-For: behind Railway the
    # web app's proxy adds the edge's own address to X-Forwarded-For, so the
    # right-most outside address there is the edge, not the phone. Empty: off.
    client_ip_header: str = ""

    session_cookie_name: str = "bi_session"
    cookie_secure: bool = False
    # Agent sessions slide: each use extends one to agent_session_days from
    # then, never past agent_session_max_days after sign-in.
    agent_session_days: int = 7
    agent_session_max_days: int = 30
    staff_session_hours: int = 12
    mfa_pending_minutes: int = 10

    # A signed cookie set on each successful sign-in, so the owner's own
    # device is counted apart from strangers' devices (app/services/auth.py).
    device_cookie_name: str = "bi_device"
    device_cookie_days: int = 365

    max_failed_logins: int = 5
    # Lock for the owner's device. Unknown devices get 15 min, 1 h, then 24 h.
    lockout_minutes: int = 15


    # INEC state code for Plateau, two digits as in INEC's polling-unit list
    # ("31"); every imported PU code must start with it. "031" is read as "31".
    state_code: str = "31"
    state_name: str = "Plateau"

    # The client this deployment serves (e.g. "PDP Plateau"). Shown small in
    # the room and agent headers, and only to signed-in users: nothing before
    # sign-in names the client. Unset: no client name is shown.
    client_name: str | None = None
    # The client's party code on the ballot (e.g. "PDP"): the room shows its
    # lead over the strongest other party and highlights its column. Given
    # only to signed-in users. Unset: no lead line, no highlighted party.
    client_party: str | None = None
    # The situation room's phone number, shown to signed-in agents as a
    # tappable link wherever they are told to call the room. A Nigerian
    # mobile number in any usual form; stored as +234... Unset: "Call the
    # situation room." with no number (never a placeholder).
    situation_room_phone: str | None = None

    @field_validator(
        "anthropic_api_key", "ocr_qwen_api_key", "ocr_qwen_base_url", "ocr_qwen_model",
        "ocr_deepseek_api_key", "ocr_qwen_price_in", "ocr_qwen_price_out",
        "r2_account_id", "r2_access_key_id", "r2_secret_access_key", "r2_bucket", "r2_endpoint",
        "ocr_deepseek_price_in", "ocr_deepseek_price_out", "client_name", "client_party",
        "situation_room_phone", mode="before",
    )
    @classmethod
    def _empty_is_unset(cls, value):
        # ".env.example" lists these empty: an empty value means "not set".
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("client_party")
    @classmethod
    def _party_code(cls, value: str | None) -> str | None:
        # Party codes are upper case on the ballot ("pdp " means PDP).
        return value.strip().upper() if value else None

    @field_validator("situation_room_phone")
    @classmethod
    def _room_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        phone = normalize_phone(value)
        if phone is None:
            raise ValueError("SITUATION_ROOM_PHONE must be a Nigerian mobile number (e.g. 0803 123 4567).")
        return phone

    @field_validator("state_code")
    @classmethod
    def _two_digit_state_code(cls, value: str) -> str:
        value = (value or "").strip()
        return value[1:] if len(value) == 3 and value.startswith("0") else value

    model_config = SettingsConfigDict(
        env_file=API_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
