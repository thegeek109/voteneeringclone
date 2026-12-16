"""Test setup.

Database tests drop and rebuild every table with the real Alembic
migrations, in one of two databases:

- ``uv run pytest`` (pre-push run): TEST_DATABASE_URL, the Neon test branch
  (from the environment or apps/api/.env).
- ``uv run pytest --local-db`` (fast run): the local Docker database from
  docker-compose.yml at the repo root. Its address defaults to
  LOCAL_TEST_DATABASE_URL below; set TEST_DATABASE_URL_LOCAL to override.
  It must be on this computer (localhost).

Without a database, database tests are skipped and the unit tests still run.
Only one run at a time may use a test database: a second one stops at once
(see ``_hold_run_lock``).
"""

import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from dotenv import dotenv_values
from sqlalchemy import text

API_ROOT = Path(__file__).resolve().parents[1]
# No password: the container only listens on 127.0.0.1 (docker-compose.yml).
LOCAL_TEST_DATABASE_URL = "postgresql://postgres@127.0.0.1:55432/ballot_test"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
# Any fixed number: the Postgres advisory lock that marks a test run.
RUN_LOCK_KEY = 0x7E57_DB_01

TEST_DATABASE_URL: str | None = None
TEST_APP_DATABASE_URL: str | None = None
TEST_DATABASE_NAME = "none"

_KEEP_TABLES = {"spatial_ref_sys", "alembic_version"}


def pytest_addoption(parser):
    parser.addoption(
        "--local-db",
        action="store_true",
        help="use the local Docker test database instead of TEST_DATABASE_URL",
    )


def pytest_configure(config):
    """Pick the test database before any app module reads its settings."""
    global TEST_DATABASE_URL, TEST_DATABASE_NAME
    env_file = dotenv_values(API_ROOT / ".env")

    def setting(name: str) -> str | None:
        return os.environ.get(name) or env_file.get(name)

    if config.getoption("--local-db"):
        url = setting("TEST_DATABASE_URL_LOCAL") or LOCAL_TEST_DATABASE_URL
        if (urlsplit(url).hostname or "") not in LOCAL_HOSTS:
            raise pytest.UsageError(
                "--local-db: TEST_DATABASE_URL_LOCAL must point at this computer "
                "(127.0.0.1 or localhost)."
            )
        TEST_DATABASE_NAME = "local Docker database"
    else:
        url = setting("TEST_DATABASE_URL")
        TEST_DATABASE_NAME = "TEST_DATABASE_URL"

    main_url = setting("DATABASE_URL")
    if url and main_url and url.strip() == main_url.strip():
        raise pytest.UsageError(
            "The test database must not be the same as DATABASE_URL: the tests "
            "drop every table in it."
        )
    TEST_DATABASE_URL = url
    os.environ["DATABASE_URL"] = url or "postgresql://unused:unused@127.0.0.1:1/unused"
    # Migrations in the tests always follow the test database: never a
    # MIGRATION_DATABASE_URL from the environment or .env (empty means unset).
    os.environ["MIGRATION_DATABASE_URL"] = ""

    # Optional rehearsal (local only): the app connects as a non-owner app
    # role (TEST_APP_DATABASE_URL_LOCAL) while the tests set up, migrate and
    # clean the database as the owner (TEST_DATABASE_URL_LOCAL).
    global TEST_APP_DATABASE_URL
    app_url = setting("TEST_APP_DATABASE_URL_LOCAL") if config.getoption("--local-db") else None
    if app_url:
        if (urlsplit(app_url).hostname or "") not in LOCAL_HOSTS:
            raise pytest.UsageError("TEST_APP_DATABASE_URL_LOCAL must point at this computer.")
        TEST_APP_DATABASE_URL = app_url
        TEST_DATABASE_NAME += " (app connects as the app role)"
        os.environ["DATABASE_URL"] = app_url
        os.environ["MIGRATION_DATABASE_URL"] = url
    os.environ["SECRET_KEY"] = "test-secret-key"
    os.environ["SMS_PROVIDER"] = "console"
    os.environ["COOKIE_SECURE"] = "false"


def pytest_report_header(config):
    return f"test database: {TEST_DATABASE_NAME}"


def _hold_run_lock(engine):
    """Stop at once if another test run is using this database.

    Two runs at once drop each other's tables and deadlock. The lock is a
    session-level Postgres advisory lock on its own connection, held for the
    whole run, so it works across terminals and machines and is released when
    the run ends or dies. The transaction that takes it is committed at once:
    a connection left idle inside a transaction is cut off by Neon's
    idle-in-transaction timeout, which would silently drop the lock.
    """
    try:
        conn = engine.connect()
        got_it = conn.execute(
            text("SELECT pg_try_advisory_lock(:k)"), {"k": RUN_LOCK_KEY}
        ).scalar()
        conn.commit()  # the lock outlives the transaction; the connection is not left idle in one
    except Exception as exc:  # noqa: BLE001 - e.g. Docker is not running
        pytest.exit(
            f"Cannot reach the {TEST_DATABASE_NAME} ({type(exc).__name__}). "
            + ("Start it with: docker compose up -d --wait test-db"
               if TEST_DATABASE_NAME.startswith("local") else "Check the network."),
            returncode=3,
        )
    if not got_it:
        _release_run_lock(conn, held=False)
        pytest.exit(
            f"Another test run is already using the {TEST_DATABASE_NAME}. "
            "Wait for it to finish (or stop it), then run the tests again.",
            returncode=3,
        )
    return conn


def _release_run_lock(conn, *, held: bool = True) -> None:
    """Release the lock and discard the connection (never back to the pool,
    where it would keep the lock). A connection that already died is fine:
    its lock went with it."""
    try:
        if held:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": RUN_LOCK_KEY})
            conn.commit()
    except Exception:  # noqa: BLE001 - e.g. the server already closed it
        pass
    finally:
        conn.invalidate()
        conn.close()


@pytest.fixture(scope="session")
def pg_engine():
    if not TEST_DATABASE_URL:
        pytest.skip(
            "No test database: set TEST_DATABASE_URL, or start Docker and use "
            "--local-db. Skipping database tests."
        )
    from alembic import command
    from alembic.config import Config

    from app.db.session import engine

    if TEST_APP_DATABASE_URL:
        # Set-up, migrations and clean-up as the owner; the app keeps its own engine.
        from sqlalchemy import create_engine

        from app.db.urls import sqlalchemy_url

        engine = create_engine(sqlalchemy_url(TEST_DATABASE_URL), pool_pre_ping=True)

    lock = _hold_run_lock(engine)

    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        tables = conn.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                "AND tablename <> 'spatial_ref_sys'"
            )
        ).scalars()
        for table in tables:
            conn.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))

    config = Config(str(API_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(API_ROOT / "alembic"))
    command.upgrade(config, "head")
    try:
        yield engine
    finally:
        _release_run_lock(lock)


@pytest.fixture(autouse=True)
def _no_job_pauses():
    """A test that makes the OCR provider say "slow down" pauses that job kind
    for this process; never let it leak into the next test."""
    from app.services import jobs

    jobs.clear_pauses()
    yield
    jobs.clear_pauses()


@pytest.fixture
def db(pg_engine):
    from app.db.session import SessionLocal

    if TEST_APP_DATABASE_URL:
        # Tests that take the migrations down and up again re-create the purge
        # functions without the app role's grant; give it back, as
        # infrastructure/db-roles/01-create-app-role.sql does.
        app_role = urlsplit(TEST_APP_DATABASE_URL).username
        with pg_engine.begin() as owner:
            for fn in ("purge_election", "purge_election_day"):
                owner.execute(text(f'GRANT EXECUTE ON FUNCTION {fn}(uuid, uuid, text, text, text) TO "{app_role}"'))

    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
        with pg_engine.begin() as conn:
            tables = [
                t
                for t in conn.execute(
                    text(
                        "SELECT tablename FROM pg_tables "
                        "WHERE schemaname = 'public'"
                    )
                ).scalars()
                if t not in _KEEP_TABLES
            ]
            if tables:
                conn.execute(
                    text(
                        "TRUNCATE "
                        + ", ".join(f'"{t}"' for t in tables)
                        + " RESTART IDENTITY CASCADE"
                    )
                )


def current_election_id() -> str | None:
    """The current election's id, for request bodies (agents must name it)."""
    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models.election import Election

    with SessionLocal() as s:
        eid = s.scalar(select(Election.id).where(Election.is_current.is_(True)))
    return str(eid) if eid else None


@pytest.fixture
def on_current_election_day(monkeypatch):
    """Today (Lagos) is the current election's date, so agents may send for it."""
    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models.election import Election
    from app.services import elections as election_service

    real = election_service.lagos_today

    def today(now=None):
        with SessionLocal() as s:
            day = s.scalar(select(Election.election_date).where(Election.is_current.is_(True)))
        return day or real(now)

    monkeypatch.setattr(election_service, "lagos_today", today)


@pytest.fixture
def sms():
    from app.services.sms import get_sms_sender

    sender = get_sms_sender()
    sender.sent.clear()
    return sender


# --- Helpers ---------------------------------------------------------------

GEO_CSV = (
    "lga_code,lga_name,ward_code,ward_name,pu_code,pu_name,registered_voters\n"
    "12,Mikang,01,Garkawa North,31-12-01-001,Garkawa North Pri. Sch.,640\n"
    "12,Mikang,01,Garkawa North,31-12-01-002,Garkawa Market,512\n"
    "12,Mikang,02,Garkawa Central,31-12-02-006,Garkawa Central Pri. Sch.,812\n"
    "12,Mikang,02,Garkawa Central,31-12-02-007,Garkawa Central Market,455\n"
    "05,Jos North,01,Jenta Adamu,31-05-01-001,Jenta Adamu Pri. Sch.,1204\n"
    "05,Jos North,01,Jenta Adamu,31-05-01-002,Jenta Mangoro,980\n"
)


@pytest.fixture
def geo(db):
    """Two LGAs, three wards, six PUs. Returns {pu_code: PollingUnit}."""
    from sqlalchemy import select

    from app.models.geography import PollingUnit

    from app.services.pu_import import import_polling_units

    actor = _make_user(db, "super_admin", email="seed@example.com")
    result = import_polling_units(
        db, GEO_CSV.encode(), actor_id=actor.id, dry_run=False
    )
    assert result.ok, result.errors
    return {pu.full_code: pu for pu in db.scalars(select(PollingUnit))}


def _make_user(db, role: str, **kw):
    from app.core.security import hash_secret
    from app.models.auth import User, UserRole

    role_enum = UserRole(role)
    if role_enum == UserRole.AGENT:
        kw.setdefault("phone", "+2348030000001")
    else:
        kw.setdefault("email", f"{role}@example.com")
        kw["password_hash"] = hash_secret(kw.pop("password", "correct-horse-battery"))
    if "pin" in kw:
        kw["pin_hash"] = hash_secret(kw.pop("pin"))
    user = User(role=role_enum, full_name=kw.pop("full_name", f"Test {role}"), **kw)
    db.add(user)
    db.commit()
    return user


@pytest.fixture
def make_user(db):
    def factory(role: str, **kw):
        return _make_user(db, role, **kw)

    return factory


@pytest.fixture
def client(pg_engine):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def client_as(db, pg_engine):
    """A signed-in TestClient for ``user`` (session created directly)."""
    from fastapi.testclient import TestClient

    from app.core.config import settings
    from app.main import app
    from app.services.auth import create_session

    clients = []

    def factory(user):
        new = create_session(db, user, ip=None, user_agent="pytest")
        db.commit()
        c = TestClient(app)
        c.cookies.set(settings.session_cookie_name, new.token)
        clients.append(c)
        return c

    yield factory
    for c in clients:
        c.close()
