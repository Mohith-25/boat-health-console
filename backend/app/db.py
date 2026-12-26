"""Database engine, session factory and a small circuit breaker."""
import time
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool

from .config import settings


class Base(DeclarativeBase):
    pass


def make_engine(url: str):
    if url.startswith("sqlite"):
        # Tests only: one shared in-memory database across threads.
        return create_engine(
            url, connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5,
                         pool_timeout=5, connect_args={"connect_timeout": 3})


class DbHealth:
    """Circuit breaker. After a connection failure, ingest stops touching the database
    (`healthy` is False) and the alert loop probes it again every RETRY_AFTER_S (`down`
    is False once that time has passed); a successful probe closes the breaker."""

    RETRY_AFTER_S = 2.0

    def __init__(self):
        self._failed_at: float | None = None

    def failed(self) -> None:
        self._failed_at = time.monotonic()

    def ok(self) -> None:
        self._failed_at = None

    @property
    def down(self) -> bool:
        return self._failed_at is not None and time.monotonic() - self._failed_at < self.RETRY_AFTER_S

    @property
    def healthy(self) -> bool:
        return self._failed_at is None


health = DbHealth()
engine = make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)



@contextmanager
def session_scope():
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db():
    """FastAPI dependency: one session per request."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
