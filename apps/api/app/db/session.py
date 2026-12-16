
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings

database_url = settings.database_url

if database_url.startswith("postgresql://"):
    database_url = database_url.replace(
        "postgresql://",
        "postgresql+psycopg://",
        1,
    )


def make_engine(*, pool_size: int = 5, max_overflow: int = 10) -> Engine:
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        connect_args={"connect_timeout": 15},
    )


# The API's engine. The worker (app.worker) runs in its own process with its
# own pool, sized to its concurrency, so it never takes the API's connections.
engine = make_engine()

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)


def worker_sessions(concurrency: int) -> sessionmaker:
    """Sessions for a worker running ``concurrency`` jobs at once: each job
    uses at most two connections at a time (its work, and a lease renewal),
    plus one for the scheduler."""
    return sessionmaker(
        bind=make_engine(pool_size=concurrency + 1, max_overflow=concurrency + 1),
        autoflush=False,
        autocommit=False,
    )
