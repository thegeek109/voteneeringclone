"""Election file and settings validation, EC8A fields, production guard (no database)."""

import json
from pathlib import Path

import pytest

from app.core import startup
from app.core.config import DEV_SECRET_KEY, Settings
from app.core.startup import (
    UnsafeProductionConfig,
    check_production_settings,
    production_problems,
)
from app.services.ec8a import EC8A_FIELDS, OTHERS_CODE
from app.services.elections import (
    ElectionFileError,
    ElectionSettings,
    parse_election_file,
)

SAMPLE = Path(__file__).parent / "sample-data" / "test-election.json"


def sample() -> dict:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


def problems_for(raw: dict) -> str:
    with pytest.raises(ElectionFileError) as exc:
        parse_election_file(raw)
    return "\n".join(exc.value.problems)


# --- EC8A ------------------------------------------------------------------


def test_ec8a_fields_are_the_eight_numbered_fields_in_form_order():
    assert [f.number for f in EC8A_FIELDS] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert [f.key for f in EC8A_FIELDS] == [
        "registered", "accredited", "issued", "unused",
        "spoiled", "rejected", "valid", "used",
    ]


# --- Settings --------------------------------------------------------------


def test_settings_defaults_match_the_agreed_values():
    s = ElectionSettings()
    assert (s.turnout_high_pct, s.turnout_low_pct, s.lopsided_pct) == (90, 10, 95)
    assert s.ocr_wait_seconds == 20
    assert s.allow_no_photo is False
    assert s.photo_max_long_edge_px == 4000
    assert s.photo_max_bytes == 20_000_000
    assert s.sheet_title_keywords == []


def test_photo_limit_can_be_raised_to_30_mb():
    assert ElectionSettings(photo_max_bytes=30_000_000).photo_max_bytes == 30_000_000


def test_settings_missing_keys_take_defaults():
    assert ElectionSettings.model_validate({"lopsided_pct": 97}).turnout_high_pct == 90


@pytest.mark.parametrize(
    "bad",
    [
        {"turnout_low_pct": 90, "turnout_high_pct": 90},
        {"turnout_high_pct": 101},
        {"lopsided_pct": 40},
        {"photo_max_bytes": 500},
        {"photo_max_bytes": 30_000_001},
        {"photo_max_long_edge_px": 20000},
        {"sheet_title_keywords": ["  "]},
        {"unknown_setting": 1},
        {"checkin_opens_at": "2027-02-06T05:00:00"},  # no offset
        {"checkin_opens_at": "2027-02-06T09:00:00+01:00",
         "checkin_late_at": "2027-02-06T08:00:00+01:00"},
        {"checkin_far_m": 10},
    ],
)
def test_bad_settings_are_refused(bad):
    raw = sample()
    raw["settings"] = bad
    assert "settings" in problems_for(raw)


def test_checkin_times_default_to_election_morning_in_lagos():
    from datetime import date, datetime, timezone

    from app.models.election import Election
    from app.services.elections import checkin_late_at, checkin_opens_at, lagos_text

    election = Election(election_date=date(2027, 2, 6), settings={})
    # Nigeria is UTC+1: 05:00 and 09:00 local are 04:00 and 08:00 UTC.
    assert checkin_opens_at(election) == datetime(2027, 2, 6, 4, 0, tzinfo=timezone.utc)
    assert checkin_late_at(election) == datetime(2027, 2, 6, 8, 0, tzinfo=timezone.utc)
    assert lagos_text(checkin_late_at(election), with_date=True) == (
        "09:00 on Saturday 6 February 2027"
    )
    assert ElectionSettings().checkin_far_m == 500

    election.settings = ElectionSettings(
        checkin_opens_at="2027-01-16T06:30:00+01:00"
    ).model_dump(mode="json")
    assert checkin_opens_at(election) == datetime(2027, 1, 16, 5, 30, tzinfo=timezone.utc)
    assert checkin_late_at(election) == datetime(2027, 2, 6, 8, 0, tzinfo=timezone.utc)


def test_sheet_title_keywords_are_normalised():
    s = ElectionSettings(sheet_title_keywords=["  governorship  election "])
    assert s.sheet_title_keywords == ["GOVERNORSHIP ELECTION"]


# --- Election file ----------------------------------------------------------


def test_sample_file_parses():
    spec = parse_election_file(sample())
    assert spec.make_current is True
    assert len(spec.parties) == 19
    assert spec.tracked == ["PDP", "APC", "ADC", "LP", "NDC"]
    assert spec.settings.sheet_title_keywords == ["GOVERNORSHIP"]


def test_party_codes_are_trimmed_and_upper_cased():
    raw = sample()
    raw["parties"][0]["code"] = " a "
    raw["tracked"] = ["pdp"]
    spec = parse_election_file(raw)
    assert spec.parties[0].code == "A"
    assert spec.tracked == ["PDP"]


def test_others_is_reserved():
    raw = sample()
    raw["parties"].append({"code": "others", "name": "Someone"})
    assert OTHERS_CODE in problems_for(raw)


def test_duplicate_party_codes_are_refused():
    raw = sample()
    raw["parties"].append({"code": "PDP", "name": "Again"})
    assert "appear twice: PDP" in problems_for(raw)


def test_tracked_party_must_be_on_the_ballot():
    raw = sample()
    raw["tracked"] = ["PDP", "XYZ"]
    assert "not in the party list: XYZ" in problems_for(raw)


def test_at_least_one_party_must_be_left_for_all_other_parties():
    raw = sample()
    raw["parties"] = [{"code": "PDP", "name": "P"}, {"code": "APC", "name": "A"}]
    raw["tracked"] = ["PDP", "APC"]
    assert "All other parties" in problems_for(raw)


def test_unknown_keys_and_bad_values_are_reported_with_where():
    raw = sample()
    raw["election_type"] = "MAYORAL"
    raw["colour"] = "green"
    text = problems_for(raw)
    assert "election_type" in text
    assert "colour" in text


# --- Production startup guard ----------------------------------------------


@pytest.fixture(autouse=True)
def _no_mount_table(monkeypatch):
    # These tests must not depend on the machine running them: no mount table,
    # as on a laptop. The volume tests below pass their own.
    monkeypatch.setattr(startup, "read_mountinfo", lambda: None)


def _settings(**kw) -> Settings:
    base = dict(
        database_url="postgresql://x",
        environment="production",
        secret_key="s" * 48,
        sms_provider="ebulksms",
        ebulksms_username="sms@example.org",
        ebulksms_api_key="test-sms-key",
        storage_provider="r2",
        r2_account_id="test-account",
        r2_access_key_id="test-key-id",
        r2_secret_access_key="test-secret",
        r2_bucket="test-bucket",
        # A real provider needs its key (app/core/startup.py).
        ocr_provider="anthropic",
        anthropic_api_key="test-key",
        cookie_secure=True,
    )
    base.update(kw)
    return Settings(_env_file=None, **base)


def test_safe_production_settings_start():
    assert production_problems(_settings()) == []
    check_production_settings(_settings())


@pytest.mark.parametrize(
    ("override", "expected"),
    [
        ({"sms_provider": "console"}, "SMS_PROVIDER"),
        ({"storage_provider": "local"}, "STORAGE_PROVIDER"),
        ({"ocr_provider": "fake"}, "OCR_PROVIDER"),
        ({"cookie_secure": False}, "COOKIE_SECURE"),
        ({"secret_key": DEV_SECRET_KEY}, "development default"),
        ({"secret_key": "short"}, "shorter than 32"),
    ],
)
def test_each_development_setting_blocks_production(override, expected):
    problems = production_problems(_settings(**override))
    assert len(problems) == 1
    assert expected in problems[0]
    with pytest.raises(UnsafeProductionConfig):
        check_production_settings(_settings(**override))


def test_r2_storage_needs_its_settings():
    problems = production_problems(_settings(r2_bucket=None, r2_secret_access_key=None))
    assert problems == ["STORAGE_PROVIDER is 'r2' but R2_SECRET_ACCESS_KEY, R2_BUCKET is not set."]
    assert "not known" in production_problems(_settings(storage_provider="s3"))[0]


def test_all_problems_are_listed_at_once():
    s = _settings(
        sms_provider="console", storage_provider="local", ocr_provider="fake",
        cookie_secure=False, secret_key=DEV_SECRET_KEY,
    )
    assert len(production_problems(s)) == 5


def test_development_is_not_checked():
    s = _settings(environment="development", sms_provider="console", cookie_secure=False)
    assert production_problems(s) == []


def test_api_refuses_to_start_in_production(monkeypatch):
    from fastapi.testclient import TestClient

    from app.core import config
    from app.main import app

    monkeypatch.setattr(config.settings, "environment", "production")
    monkeypatch.setattr(config.settings, "sms_provider", "console")
    with pytest.raises(UnsafeProductionConfig):
        with TestClient(app):
            pass


def test_demo_allows_stand_ins_but_not_insecure_cookies_or_default_secret():
    demo = dict(environment="demo", sms_provider="console", storage_provider="local", ocr_provider="fake")
    assert production_problems(_settings(**demo)) == []
    problems = production_problems(_settings(**demo, cookie_secure=False, secret_key=DEV_SECRET_KEY))
    assert len(problems) == 2
    with pytest.raises(UnsafeProductionConfig, match="ENVIRONMENT=demo"):
        check_production_settings(_settings(**demo, cookie_secure=False))


# A container's mount table (/proc/self/mountinfo): its own filesystem is "/",
# the usual bind mounts for /etc files, and (when attached) a volume at /data.
CONTAINER_MOUNTS = """\
612 540 0:52 / / rw,relatime master:301 - overlay overlay rw,lowerdir=/l,upperdir=/u,workdir=/w
613 612 0:55 / /proc rw,nosuid,nodev,noexec,relatime - proc proc rw
614 612 0:56 / /dev rw,nosuid - tmpfs tmpfs rw,size=65536k,mode=755
620 612 254:1 /docker/containers/x/resolv.conf /etc/resolv.conf rw,relatime - ext4 /dev/vda1 rw
621 612 254:1 /docker/containers/x/hostname /etc/hostname rw,relatime - ext4 /dev/vda1 rw
"""
WITH_VOLUME = CONTAINER_MOUNTS + "622 612 253:7 / /data rw,relatime - ext4 /dev/mapper/vol rw\n"
DEMO_LOCAL = dict(environment="demo", sms_provider="console", storage_provider="local", ocr_provider="fake")


@pytest.mark.parametrize("environment", ["demo", "production"])
@pytest.mark.parametrize("directory", ["/app/var/uploads", "/datastore/uploads", "/etc/uploads"])
def test_local_storage_off_a_volume_refuses_to_start(environment, directory):
    # The Dockerfile's default (/app/var/uploads) is inside the container: a
    # redeploy replaces it and every photo with it. /datastore is not /data.
    s = _settings(**{**DEMO_LOCAL, "environment": environment}, storage_local_dir=Path(directory))
    problems = production_problems(s, mountinfo=lambda: WITH_VOLUME)
    assert any("STORAGE_LOCAL_DIR" in p and "not on a mounted volume" in p for p in problems)
    with pytest.raises(UnsafeProductionConfig, match="/data/uploads"):
        check_production_settings(s, mountinfo=lambda: WITH_VOLUME)


def test_local_storage_on_the_volume_starts():
    for directory in ("/data", "/data/uploads", "/data/uploads/../uploads"):
        s = _settings(**DEMO_LOCAL, storage_local_dir=Path(directory))
        assert production_problems(s, mountinfo=lambda: WITH_VOLUME) == []


def test_storage_directory_named_but_no_volume_attached_refuses():
    # STORAGE_LOCAL_DIR=/data/uploads but the volume is not mounted: still the container's disk.
    s = _settings(**DEMO_LOCAL, storage_local_dir=Path("/data/uploads"))
    assert len(production_problems(s, mountinfo=lambda: CONTAINER_MOUNTS)) == 1


def test_volume_check_reads_escaped_mount_points():
    mounts = CONTAINER_MOUNTS + "623 612 253:8 / /mnt/photo\\040store rw - ext4 /dev/v rw\n"
    s = _settings(**DEMO_LOCAL, storage_local_dir=Path("/mnt/photo store/uploads"))
    assert production_problems(s, mountinfo=lambda: mounts) == []


def test_volume_check_skipped_without_a_mount_table_or_local_storage():
    # Not Linux (a laptop): nothing is wiped. R2: nothing is on this disk.
    assert production_problems(_settings(**DEMO_LOCAL), mountinfo=lambda: None) == []
    demo_r2 = {**DEMO_LOCAL, "storage_provider": "r2"}
    assert production_problems(_settings(**demo_r2), mountinfo=lambda: CONTAINER_MOUNTS) == []


def test_development_does_not_check_the_volume():
    s = _settings(**{**DEMO_LOCAL, "environment": "development"}, storage_local_dir=Path("/app/var/uploads"))
    assert production_problems(s, mountinfo=lambda: CONTAINER_MOUNTS) == []


def test_api_refuses_to_start_in_demo_without_a_volume(monkeypatch):
    from fastapi.testclient import TestClient

    from app.core import config
    from app.main import app

    for key, value in {**DEMO_LOCAL, "cookie_secure": True, "secret_key": "s" * 48,
                       "storage_local_dir": Path("/app/var/uploads")}.items():
        monkeypatch.setattr(config.settings, key, value)
    monkeypatch.setattr(startup, "read_mountinfo", lambda: CONTAINER_MOUNTS)
    with pytest.raises(UnsafeProductionConfig, match="not on a mounted volume"):
        with TestClient(app):
            pass


def test_health_answers_get_and_head_without_a_database():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        response = client.get("/api/v1/health")
        assert response.status_code == 200
        assert response.json()["status"] == "healthy"
        assert client.head("/api/v1/health").status_code == 200
