"""Refuse to start in production with a development-only setting.

Run when the API starts (app.main) and when the worker starts (app.worker).

ENVIRONMENT=demo is the free public demo (and staging): it may keep the
development stand-ins (console SMS, local storage, fake OCR) but, being on the
internet, still needs HTTPS-only cookies and a real secret, and local photo
storage must be on a mounted volume so evidence survives every redeploy.
"""

import os
import posixpath
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from app.core.config import DEV_SECRET_KEY, Settings

MIN_SECRET_LENGTH = 32
MOUNTINFO = Path("/proc/self/mountinfo")


def read_mountinfo() -> str | None:
    """The kernel's mount table on Linux; None elsewhere (not a container)."""
    try:
        return MOUNTINFO.read_text()
    except OSError:
        return None


def _unescape(field: str) -> str:
    # mountinfo writes space, tab, newline and backslash as \040, \011, \012, \134.
    for code, char in (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", "\\")):
        field = field.replace(code, char)
    return field


def mount_point_of(path: str, mountinfo: str) -> str:
    """The mount point holding the absolute POSIX `path`: the longest one containing it."""
    target = PurePosixPath(path)
    best = "/"
    for line in mountinfo.splitlines():
        fields = line.split()
        if len(fields) < 5:
            continue
        point = _unescape(fields[4])
        if point != "/" and target.is_relative_to(point) and len(point) > len(best):
            best = point
    return best


def _absolute(path: Path) -> str:
    # On Linux, resolve() also follows symlinks to where the files really go.
    if os.name == "posix" or not path.as_posix().startswith("/"):
        return path.resolve().as_posix()
    return posixpath.normpath(path.as_posix())  # a Linux path checked elsewhere (tests)


def storage_problem(settings: Settings, mountinfo: str | None) -> str | None:
    """Local photo storage must sit on a mounted volume, or a redeploy wipes it.

    A container's own filesystem is its "/" mount and is replaced on every
    deploy; a volume is a mount of its own. With no mount table (not Linux,
    so not a container: e.g. a laptop) there is nothing to check.
    """
    if settings.storage_provider != "local" or mountinfo is None:
        return None
    directory = _absolute(settings.storage_local_dir)
    if mount_point_of(directory, mountinfo) != "/":
        return None
    return (
        f"STORAGE_LOCAL_DIR ({directory}) is not on a mounted volume: evidence photos "
        "would be lost on the next redeploy. Mount a volume (on Railway: at /data) and set "
        "STORAGE_LOCAL_DIR to a folder on it (/data/uploads)."
    )


def production_problems(
    settings: Settings, *, mountinfo: Callable[[], str | None] | None = None
) -> list[str]:
    """Every development-only setting still on, or [] if safe to start."""
    if settings.environment not in ("production", "demo"):
        return []
    problems = []
    if settings.environment == "production":
        if settings.sms_provider == "console":
            problems.append("SMS_PROVIDER is 'console': codes would only go to the log.")
        if settings.storage_provider == "local":
            problems.append(
                "STORAGE_PROVIDER is 'local': photos would stay on this server's disk."
            )
        if settings.ocr_provider == "fake":
            problems.append(
                "OCR_PROVIDER is 'fake': every sheet would get the same canned reading."
            )
    if settings.sms_provider == "ebulksms":
        from app.services.sms import EBULKSMS_BASE_URL, ebulksms_problems

        problems.extend(ebulksms_problems(settings))
        if settings.environment == "production" and settings.ebulksms_base_url.rstrip("/") != EBULKSMS_BASE_URL:
            problems.append("EBULKSMS_BASE_URL is not eBulkSMS's own address (a test server?).")
    elif settings.sms_provider != "console":
        problems.append(f"SMS_PROVIDER {settings.sms_provider!r} is not known (console or ebulksms).")
    if problem := storage_problem(settings, (mountinfo or read_mountinfo)()):
        problems.append(problem)
    if settings.storage_provider == "r2":
        missing = [name for name, value in (
            ("R2_ACCOUNT_ID", settings.r2_account_id or settings.r2_endpoint),
            ("R2_ACCESS_KEY_ID", settings.r2_access_key_id),
            ("R2_SECRET_ACCESS_KEY", settings.r2_secret_access_key),
            ("R2_BUCKET", settings.r2_bucket)) if not value]
        if missing:
            problems.append(f"STORAGE_PROVIDER is 'r2' but {', '.join(missing)} is not set.")
    elif settings.storage_provider != "local":
        problems.append(f"STORAGE_PROVIDER {settings.storage_provider!r} is not known (local or r2).")
    if settings.ocr_provider != "fake":
        from app.services.ocr_vision import PROVIDER_NAMES, missing_settings

        if settings.ocr_provider not in PROVIDER_NAMES:
            problems.append(f"OCR_PROVIDER {settings.ocr_provider!r} is not known.")
        elif missing := missing_settings(settings.ocr_provider, settings):
            problems.append(
                f"OCR_PROVIDER is {settings.ocr_provider!r} but {', '.join(missing)} "
                "is not set."
            )
    if not settings.cookie_secure:
        problems.append("COOKIE_SECURE is false: session cookies would be sent without HTTPS.")
    if settings.secret_key == DEV_SECRET_KEY:
        problems.append("SECRET_KEY is the development default.")
    elif len(settings.secret_key) < MIN_SECRET_LENGTH:
        problems.append(f"SECRET_KEY is shorter than {MIN_SECRET_LENGTH} characters.")
    return problems


class UnsafeProductionConfig(RuntimeError):
    pass


def check_production_settings(
    settings: Settings, *, mountinfo: Callable[[], str | None] | None = None
) -> None:
    problems = production_problems(settings, mountinfo=mountinfo)
    if problems:
        raise UnsafeProductionConfig(
            f"Refusing to start with ENVIRONMENT={settings.environment}:\n- "
            + "\n- ".join(problems)
        )
