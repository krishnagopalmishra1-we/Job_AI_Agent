from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Application


def success_rate(session: Session) -> float:
    total = session.scalar(select(func.count()).select_from(Application)) or 0
    positive = session.scalar(
        select(func.count()).select_from(Application).where(Application.outcome.in_(["interview", "offer"]))
    ) or 0
    if total == 0:
        return 0.0
    return (positive / total) * 100
