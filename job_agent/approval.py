from __future__ import annotations

from .schemas import ScoredJob


def request_human_approval(job: ScoredJob) -> bool:
    print("\n=== Approval Required ===")
    print(f"Title: {job.title}")
    print(f"Company: {job.company}")
    print(f"Score: {job.match_score}")
    print(f"Link: {job.link}")
    print("Message preview:")
    print(job.recruiter_message[:400])
    response = input("Approve this application? (y/N): ").strip().lower()
    return response == "y"
