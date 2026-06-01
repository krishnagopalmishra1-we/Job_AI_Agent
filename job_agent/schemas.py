from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class JobRecord:
    source: str
    title: str
    company: str
    description: str
    link: str
    is_easy_apply: bool
    posted_time: str
    # audit #7. kw_only so the subclass ScoredJob's required fields still order
    # correctly (a positional default can't precede non-default subclass fields).
    location: str = field(default="", kw_only=True)


@dataclass
class ScoredJob(JobRecord):
    requirements: str
    match_score: float
    rationale: str
    tailored_resume: str
    recruiter_message: str
    created_at: datetime
