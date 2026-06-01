from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class JobStatus:
    """Canonical job lifecycle states (Bug 3). Stored on Job.status."""

    DISCOVERED = "DISCOVERED"                          # found, not yet evaluated
    SCORED = "SCORED"                                  # AI evaluated, score assigned
    APPROVED = "APPROVED"                              # passed threshold, queued to apply
    APPLYING = "APPLYING"                              # automation in progress
    APPLIED = "APPLIED"                                # confirmed submission detected
    REQUIRES_MANUAL_APPLICATION = "REQUIRES_MANUAL_APPLICATION"  # external portal handoff
    FAILED = "FAILED"                                  # automation attempted and failed
    SKIPPED = "SKIPPED"                                # below threshold / duplicate / rejected

    ALL = (
        DISCOVERED,
        SCORED,
        APPROVED,
        APPLYING,
        APPLIED,
        REQUIRES_MANUAL_APPLICATION,
        FAILED,
        SKIPPED,
    )
    # States still actionable from the human approval inbox.
    INBOX = (APPROVED, FAILED)


class SessionStatus:
    """Per-platform login session health (Bug 1). Stored on SessionEvent.status."""

    HEALTHY = "HEALTHY"
    EXPIRED = "EXPIRED"
    REAUTHENTICATED = "REAUTHENTICATED"


class Outcome:
    """Post-application outcomes for the learning loop (audit #3).

    Stored on Application.outcome for submitted applications once the developer
    records what happened. POSITIVE outcomes feed back into scoring context.
    """

    PENDING = "pending"        # applied, awaiting response
    INTERVIEW = "interview"
    OFFER = "offer"
    REJECTED = "rejected"
    NO_RESPONSE = "no_response"

    SELECTABLE = (PENDING, INTERVIEW, OFFER, REJECTED, NO_RESPONSE)
    POSITIVE = (INTERVIEW, OFFER)


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    company: Mapped[str] = mapped_column(String(255), nullable=False)
    location: Mapped[str] = mapped_column(String(255), default="")  # audit #7
    description: Mapped[str] = mapped_column(Text, nullable=False)
    link: Mapped[str] = mapped_column(String(1024), nullable=False, unique=True)
    # Tracking-param-stripped link, indexed for O(1) duplicate lookups (audit #16).
    canonical_link: Mapped[str] = mapped_column(String(1024), default="", index=True)
    requirements: Mapped[str] = mapped_column(Text, default="")
    match_score: Mapped[float] = mapped_column(Float, default=0)
    rationale: Mapped[str] = mapped_column(Text, default="")
    is_relevant: Mapped[bool] = mapped_column(Boolean, default=False)
    tailored_resume: Mapped[str] = mapped_column(Text, default="")
    recruiter_message: Mapped[str] = mapped_column(Text, default="")
    is_easy_apply: Mapped[bool] = mapped_column(Boolean, default=True)
    posted_time: Mapped[str] = mapped_column(String(100), default="Unknown")
    approved_by_human: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    # Bug 3: explicit lifecycle status (source of truth for the dashboard),
    # the resolved external apply URL, and the on-disk tailored resume path.
    status: Mapped[str] = mapped_column(String(40), default=JobStatus.DISCOVERED)
    application_url: Mapped[str] = mapped_column(String(1024), default="")
    tailored_resume_path: Mapped[str] = mapped_column(String(1024), default="")


class Application(Base):
    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(50), default="pending")
    recruiter_message: Mapped[str] = mapped_column(Text, default="")
    tailored_resume: Mapped[str] = mapped_column(Text, default="")
    outcome: Mapped[str] = mapped_column(String(100), default="unknown")
    # Bug 3: persisted failure context for developer debugging.
    error_detail: Mapped[str] = mapped_column(Text, default="")
    screenshot_path: Mapped[str] = mapped_column(String(1024), default="")
    applied_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class LearningSignal(Base):
    __tablename__ = "learning_signals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(Integer, nullable=False)
    signal_type: Mapped[str] = mapped_column(String(50), nullable=False)
    signal_value: Mapped[str] = mapped_column(String(1000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class SessionEvent(Base):
    """Per-platform login session health events (Bug 1).

    Recorded whenever a session health check runs so the dashboard can surface a
    clear "session expired" alert and the developer has a timestamped audit trail.
    """

    __tablename__ = "session_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    platform: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
