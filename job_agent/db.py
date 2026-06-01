from __future__ import annotations

from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from .config import settings


engine = create_engine(settings.database_url, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def run_migrations() -> None:
    """Safely add any missing columns to existing tables (SQLite-safe)."""
    _safe_add_column("jobs", "recruiter_message", "TEXT DEFAULT ''")
    # Bug 3: explicit lifecycle status + manual-application handoff fields.
    _safe_add_column("jobs", "status", "VARCHAR(40) DEFAULT 'DISCOVERED'")
    _safe_add_column("jobs", "application_url", "VARCHAR(1024) DEFAULT ''")
    _safe_add_column("jobs", "tailored_resume_path", "VARCHAR(1024) DEFAULT ''")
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
    except Exception:
        pass  # Table may not exist yet; create_all will handle it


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
