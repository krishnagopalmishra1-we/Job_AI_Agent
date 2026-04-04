from __future__ import annotations

from dataclasses import dataclass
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


@dataclass
class ScoredJob(JobRecord):
    requirements: str
    match_score: float
    rationale: str
    tailored_resume: str
    recruiter_message: str
    created_at: datetime
