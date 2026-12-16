"""Migrations connect with MIGRATION_DATABASE_URL when it is set, else with
DATABASE_URL (unchanged behaviour). The app itself always uses DATABASE_URL."""

import os
import subprocess
import sys

import pytest
from dotenv import dotenv_values

from app.core.config import API_ROOT
from app.db.urls import migration_url, sqlalchemy_url


def test_the_url_rewrite_is_kept():
    assert sqlalchemy_url("postgresql://u@h/db") == "postgresql+psycopg://u@h/db"
    assert sqlalchemy_url("postgresql+psycopg://u@h/db") == "postgresql+psycopg://u@h/db"


def test_migration_url_prefers_the_migration_variable_when_set():
    assert migration_url("postgresql://app@h/db", "postgresql://owner@h/db") == "postgresql+psycopg://owner@h/db"


def test_migration_url_falls_back_to_database_url_when_not_set():
    assert migration_url("postgresql://app@h/db", None) == "postgresql+psycopg://app@h/db"
    assert migration_url("postgresql://app@h/db", "") == "postgresql+psycopg://app@h/db"


def _alembic_current(env_extra: dict[str, str], drop: tuple[str, ...] = ()) -> str:
    """Run `alembic current` with the given settings and return its output.
    Both hosts can never resolve (.invalid), so the error names the one used."""
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "MIGRATION_DATABASE_URL", *drop)}
    env.update(env_extra)
    done = subprocess.run([sys.executable, "-m", "alembic", "current"], cwd=API_ROOT, env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode != 0
    return done.stdout + done.stderr


APP = "postgresql://app_role@app-database.invalid/app_db"
OWNER = "postgresql://owner_role@owner-database.invalid/owner_db"


def test_alembic_connects_with_the_migration_url_when_it_is_set():
    out = _alembic_current({"DATABASE_URL": APP, "MIGRATION_DATABASE_URL": OWNER})
    assert "owner-database.invalid" in out and "app-database.invalid" not in out


def test_alembic_connects_with_database_url_when_the_migration_url_is_not_set():
    if dotenv_values(API_ROOT / ".env").get("MIGRATION_DATABASE_URL"):
        pytest.skip("this checkout's .env sets MIGRATION_DATABASE_URL")
    out = _alembic_current({"DATABASE_URL": APP})
    assert "app-database.invalid" in out and "owner-database.invalid" not in out
