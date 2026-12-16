"""Which database URL to use, and in which form SQLAlchemy wants it.

The app always connects with DATABASE_URL (app/db/session.py). Migrations
connect with MIGRATION_DATABASE_URL when it is set (the role that owns the
tables), else with DATABASE_URL, as before. In production and staging the app
role does not own the tables, so migrations need the owner's address.
"""


def sqlalchemy_url(url: str) -> str:
    """postgresql://... -> postgresql+psycopg://... (the psycopg 3 driver)."""
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def migration_url(database_url: str, migration_database_url: str | None) -> str:
    """The URL Alembic connects with: MIGRATION_DATABASE_URL if set (and not
    empty), else DATABASE_URL."""
    return sqlalchemy_url(migration_database_url or database_url)
