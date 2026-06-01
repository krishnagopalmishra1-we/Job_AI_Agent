from __future__ import annotations

import logging
from contextlib import contextmanager

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from .config import settings

logger = logging.getLogger(__name__)

# Audit #2: allow the server and a discovery run to touch SQLite concurrently
# without immediate "database is locked" errors. WAL permits one writer + many
# readers; busy_timeout makes writers wait instead of failing instantly.
_connect_args = {"timeout": 30} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, future=True, connect_args=_connect_args)


if settings.database_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _record):  # pragma: no cover
        cur = dbapi_connection.cursor()
        try:
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.execute("PRAGMA synchronous=NORMAL")
        finally:
            cur.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def run_migrations() -> None:
    """Safely add any missing columns to existing tables (SQLite-safe)."""
    _safe_add_column("jobs", "recruiter_message", "TEXT DEFAULT ''")
    # Bug 3: explicit lifecycle status + manual-application handoff fields.
    _safe_add_column("jobs", "status", "VARCHAR(40) DEFAULT 'DISCOVERED'")
    _safe_add_column("jobs", "application_url", "VARCHAR(1024) DEFAULT ''")
    _safe_add_column("jobs", "tailored_resume_path", "VARCHAR(1024) DEFAULT ''")
    # Audit #7 / #16: job location + indexed canonical link.
    _safe_add_column("jobs", "location", "VARCHAR(255) DEFAULT ''")
    _safe_add_column("jobs", "canonical_link", "VARCHAR(1024) DEFAULT ''")
    _safe_create_index("ix_jobs_canonical_link", "jobs", "canonical_link")
    # Bug 3: persisted application failure context.
    _safe_add_column("applications", "error_detail", "TEXT DEFAULT ''")
    _safe_add_column("applications", "screenshot_path", "VARCHAR(1024) DEFAULT ''")


def _safe_add_column(table: str, column: str, col_def: str) -> None:
    try:
        with engine.connect() as conn:
            existing = [row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))]
            if column not in existing:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}"))
                conn.commit()
    except Exception as exc:  # audit #14: log instead of swallowing silently
        logger.warning("Migration: could not add %s.%s (%s)", table, column, exc)


def _safe_create_index(name: str, table: str, column: str) -> None:
    try:
        with engine.connect() as conn:
            conn.execute(text(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({column})"))
            conn.commit()
    except Exception as exc:  # audit #14
        logger.warning("Migration: could not create index %s (%s)", name, exc)


@contextmanager
def get_session() -> Session:
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
