from __future__ import annotations

from dataclasses import dataclass

from .config import settings
from .schemas import ScoredJob


@dataclass
class Decision:
    should_apply: bool
    priority: int
    reason: str


def is_job_relevant(scored_job: ScoredJob, profile_text: str) -> bool:
    profile_tokens = {token.strip().lower() for token in profile_text.split() if len(token.strip()) > 3}
    haystack = f"{scored_job.title} {scored_job.description}".lower()
    if not profile_tokens:
        return True
    return any(token in haystack for token in profile_tokens)


def decide(scored_job: ScoredJob, profile_text: str) -> Decision:
    relevant = is_job_relevant(scored_job, profile_text)
    if scored_job.match_score < settings.min_match_score:
        return Decision(False, 0, "score below threshold")
    if not relevant:
        return Decision(False, 0, "job not relevant to profile")

    priority = int(scored_job.match_score)
    if any(x in scored_job.title.lower() for x in ("senior", "lead", "staff", "principal")):
        priority += 5
    return Decision(True, priority, "high-quality role based on score and relevance")
