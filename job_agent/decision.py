from __future__ import annotations

import re
from dataclasses import dataclass

from .config import settings
from .schemas import ScoredJob


@dataclass
class Decision:
    should_apply: bool
    priority: int
    reason: str


# Common words that carry no domain signal — excluded from overlap scoring (#4).
_STOPWORDS = {
    "with", "this", "that", "from", "your", "have", "will", "team", "work", "role",
    "years", "year", "experience", "must", "should", "skills", "ability", "strong",
    "across", "into", "their", "they", "them", "able", "good", "plus", "etc", "and",
    "for", "the", "you", "our", "are", "job", "per", "who", "all", "any",
}

# Require at least this many distinct meaningful profile keywords to appear before
# a job is considered profile-relevant (overridable via env).
import os as _os
_MIN_KEYWORD_OVERLAP = int(_os.getenv("MIN_KEYWORD_OVERLAP", "2"))


def _meaningful_tokens(text: str) -> set[str]:
    tokens = {t for t in re.findall(r"[a-z0-9+#]{4,}", (text or "").lower())}
    return {t for t in tokens if t not in _STOPWORDS}


def keyword_overlap(scored_job: ScoredJob, profile_text: str) -> int:
    """Count distinct meaningful profile keywords present in the job text (#4)."""
    profile_tokens = _meaningful_tokens(profile_text)
    if not profile_tokens:
        return _MIN_KEYWORD_OVERLAP  # no profile configured → don't block
    haystack = _meaningful_tokens(f"{scored_job.title} {scored_job.requirements} {scored_job.description}")
    return len(profile_tokens & haystack)


def is_job_relevant(scored_job: ScoredJob, profile_text: str) -> bool:
    # audit #4: require several keyword matches, not just one, so generic single-word
    # hits (e.g. "management") no longer pass everything through.
    return keyword_overlap(scored_job, profile_text) >= _MIN_KEYWORD_OVERLAP


def decide(scored_job: ScoredJob, profile_text: str) -> Decision:
    overlap = keyword_overlap(scored_job, profile_text)
    if scored_job.match_score < settings.min_match_score:
        return Decision(False, 0, f"score {scored_job.match_score:.0f} below threshold {settings.min_match_score}")
    if overlap < _MIN_KEYWORD_OVERLAP:
        return Decision(False, 0, f"only {overlap} profile keyword(s) matched the job")

    priority = int(scored_job.match_score) + overlap
    if any(x in scored_job.title.lower() for x in ("senior", "lead", "staff", "principal", "manager")):
        priority += 5
    return Decision(True, priority, f"score {scored_job.match_score:.0f}, {overlap} profile keywords matched")
