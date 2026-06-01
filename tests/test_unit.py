"""Offline unit tests for pure logic (audit #17).

Run with `pytest` OR directly: `python tests/test_unit.py` (no pytest needed).
None of these touch the network, a browser, or OpenAI.
"""
from datetime import datetime

from job_agent.portals import is_external_portal, matched_portal
from job_agent.processing import clean_description, canonicalize_job_link, deduplicate_jobs
from job_agent.decision import decide, keyword_overlap, is_job_relevant
from job_agent.ai_service import _count_words, _safe_score
from job_agent.config import candidate_resume_basename
from job_agent.selectors import looks_like_challenge
from job_agent.schemas import JobRecord, ScoredJob


def _scored(title="IT Service Manager", reqs="ITIL incident management ServiceNow", desc="Lead incident management with ITIL and ServiceNow", score=90.0):
    return ScoredJob(
        source="linkedin", title=title, company="Acme", description=desc,
        link="https://x/1", is_easy_apply=True, posted_time="1d",
        requirements=reqs, match_score=score, rationale="", tailored_resume="",
        recruiter_message="", created_at=datetime.utcnow(),
    )


def test_external_portal_detection():
    for u in [
        "https://acme.wd1.myworkdayjobs.com/job/1", "https://boards.greenhouse.io/x",
        "https://jobs.lever.co/x", "https://acme.icims.com/jobs", "https://x.taleo.net/y",
        "https://acme.smartrecruiters.com/x", "https://recruiting.ultipro.com/X",
    ]:
        assert is_external_portal(u), u
    for u in ["https://www.linkedin.com/jobs/view/1", "https://www.naukri.com/x", "", None]:
        assert not is_external_portal(u), u
    assert matched_portal("https://x.greenhouse.io/y") == "greenhouse.io"


def test_clean_description_keeps_unicode_strips_control():
    out = clean_description("Salary ₹25L  café  \x00\x07ok")
    assert "₹25L" in out and "café" in out
    assert "\x00" not in out and "\x07" not in out


def test_canonicalize_strips_tracking():
    a = canonicalize_job_link("https://www.linkedin.com/jobs/view/123/?trk=abc&refId=z")
    b = canonicalize_job_link("https://www.linkedin.com/jobs/view/123?utm_source=x")
    assert a == b == "https://www.linkedin.com/jobs/view/123"


def test_deduplicate_jobs_carries_location():
    jobs = [
        JobRecord("linkedin", "A", "C", "d", "https://x/1?trk=1", True, "1d", location="Pune"),
        JobRecord("linkedin", "A", "C", "d", "https://x/1?utm_source=y", True, "1d", location="Pune"),
        JobRecord("linkedin", "B", "C", "d", "https://x/2", True, "1d", location="Noida"),
    ]
    out = deduplicate_jobs(jobs)
    assert len(out) == 2
    assert out[0].location == "Pune"


def test_decision_threshold_and_overlap():
    profile = "incident management itil servicenow problem change"
    # high score + overlap -> apply
    assert decide(_scored(score=90.0), profile).should_apply is True
    # below threshold -> no
    assert decide(_scored(score=50.0), profile).should_apply is False
    # high score but no keyword overlap -> not relevant
    irrelevant = _scored(title="Pastry Chef", reqs="baking pastry", desc="bake croissants", score=95.0)
    assert decide(irrelevant, profile).should_apply is False
    assert keyword_overlap(_scored(), profile) >= 2
    assert is_job_relevant(_scored(), profile) is True


def test_safe_score_parsing():
    assert _safe_score(85) == 85.0
    assert _safe_score("85%") == 85.0
    assert _safe_score("not a number") == 0.0
    assert _safe_score(150) == 100.0
    assert _safe_score(-5) == 0.0


def test_count_words():
    assert _count_words("a b   c\nd") == 4
    assert _count_words("") == 0


def test_challenge_detection():
    assert looks_like_challenge("https://x/checkpoint/challenge", "")
    assert looks_like_challenge("https://x", "Please verify you are human")
    assert not looks_like_challenge("https://x/jobs", "Senior ITSM Manager")


def test_candidate_basename_nonempty():
    assert candidate_resume_basename().endswith("_Resume")


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print(f"[PASS] {fn.__name__}")
        except Exception as exc:  # noqa
            failed += 1
            print(f"[FAIL] {fn.__name__}: {exc}")
    print(f"\n{len(fns) - failed}/{len(fns)} passed")
    raise SystemExit(1 if failed else 0)
