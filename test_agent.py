import asyncio
import os
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from job_agent.log_config import configure_logging
configure_logging()

import logging
from job_agent.orchestrator import discover_jobs, execute_application, get_pending_jobs

logger = logging.getLogger("test_agent")

# ─────────────────────────────────────────────────────────────────────────────
# Configurable flags. audit #17: this is a LIVE integration script, not a unit
# test — the apply steps SUBMIT REAL APPLICATIONS. They are OFF by default and
# must be opted into explicitly. Unit tests live in ./tests (run with pytest).
RUN_DISCOVERY = os.getenv("TEST_RUN_DISCOVERY", "false").lower() == "true"
MAX_DISPLAY_JOBS = 10         # Jobs to show in inbox preview
TEST_LINKEDIN_APPLY = os.getenv("TEST_LIVE_APPLY", "false").lower() == "true"
TEST_NAUKRI_APPLY = os.getenv("TEST_LIVE_APPLY", "false").lower() == "true"
TEST_MESSAGE = (
    "Hi, I came across this opportunity and believe my 10+ years of experience "
    "in IT Service Management / Incident Management makes me a strong fit. "
    "Please find my application attached."
)
# ─────────────────────────────────────────────────────────────────────────────


def _pick_candidates(jobs: list[dict], source: str, easy_apply: bool | None, limit: int = 5) -> list[dict]:
    """Return top pending jobs matching source/apply criteria."""
    out: list[dict] = []
    for j in jobs:
        if j.get("source", "").lower() != source:
            continue
        if easy_apply is not None and bool(j.get("is_easy_apply")) != easy_apply:
            continue
        out.append(j)
        if len(out) >= limit:
            break
    return out


async def _test_apply(label: str, job: dict) -> dict:
    logger.info(
        "[%s] Candidate: '%s' @ %s | link=%s | easy_apply=%s",
        label, job["title"], job["company"], job.get("link"), job.get("is_easy_apply"),
    )
    try:
        result = await execute_application(job["id"], TEST_MESSAGE)
        ok = result.get("ok", result.get("status") == "submitted")
        logger.info(
            "[%s] Result: ok=%s | status=%s | reason=%s | unanswered=%s",
            label, ok, result.get("status"), result.get("reason"), result.get("unanswered"),
        )
        return result
    except Exception as exc:
        logger.error("[%s] EXCEPTION: %s", label, exc)
        return {"ok": False, "status": "failed", "reason": f"exception: {exc}"}


async def main() -> None:
    # ── 1. Discovery ──────────────────────────────────────────────────────────
    if RUN_DISCOVERY:
        logger.info("=== PHASE 1: Discovery ===")
        try:
            count = await discover_jobs()
            logger.info("Discovery complete. New jobs added to DB: %d", count)
        except Exception as exc:
            logger.error("Discovery failed: %s", exc)
            return
    else:
        logger.info("=== Skipping discovery (RUN_DISCOVERY=False) ===")

    # ── 2. Inbox snapshot ────────────────────────────────────────────────────
    logger.info("=== PHASE 2: Inbox Snapshot ===")
    jobs = get_pending_jobs()
    logger.info("Total pending jobs in inbox: %d", len(jobs))

    linkedin_easy = [j for j in jobs if j.get("source") == "linkedin" and j.get("is_easy_apply")]
    linkedin_portal = [j for j in jobs if j.get("source") == "linkedin" and not j.get("is_easy_apply")]
    naukri_direct = [j for j in jobs if j.get("source") == "naukri" and j.get("is_easy_apply")]
    naukri_portal = [j for j in jobs if j.get("source") == "naukri" and not j.get("is_easy_apply")]

    logger.info(
        "Split → LinkedIn Easy Apply: %d | LinkedIn Portal: %d | Naukri Direct: %d | Naukri Portal: %d",
        len(linkedin_easy), len(linkedin_portal), len(naukri_direct), len(naukri_portal),
    )

    for j in jobs[:MAX_DISPLAY_JOBS]:
        logger.info(
            "  [%s/%s] %-45s @ %-30s | score=%s | posted=%s | easy=%s",
            j.get("source", "?"), "ea" if j.get("is_easy_apply") else "cp",
            j["title"][:45], j["company"][:30],
            j.get("match_score", "?"), j.get("posted_time", "?"),
            j.get("is_easy_apply"),
        )

    # ── 3. Apply test: LinkedIn Easy Apply ────────────────────────────────────
    if TEST_LINKEDIN_APPLY:
        logger.info("=== PHASE 3: LinkedIn Easy Apply Test ===")
        candidates = _pick_candidates(jobs, source="linkedin", easy_apply=True, limit=6)
        if candidates:
            linked_ok = False
            for idx, candidate in enumerate(candidates, start=1):
                result = await _test_apply(f"LinkedIn-EasyApply #{idx}", candidate)
                if result.get("ok") or result.get("status") == "submitted":
                    linked_ok = True
                    break
            if not linked_ok:
                logger.error("LinkedIn Easy Apply failed for all tested candidates.")
        else:
            logger.warning("No LinkedIn Easy Apply job found in inbox. Skipping.")

    # ── 4. Apply test: Naukri Direct Apply ────────────────────────────────────
    if TEST_NAUKRI_APPLY:
        logger.info("=== PHASE 4: Naukri Direct Apply Test ===")
        candidates = _pick_candidates(jobs, source="naukri", easy_apply=True, limit=6)
        if candidates:
            naukri_ok = False
            for idx, candidate in enumerate(candidates, start=1):
                result = await _test_apply(f"Naukri-DirectApply #{idx}", candidate)
                if result.get("ok") or result.get("status") == "submitted":
                    naukri_ok = True
                    break
            if not naukri_ok:
                logger.error("Naukri Direct Apply failed for all tested candidates.")
        else:
            logger.warning("No Naukri Direct Apply job found in inbox. Skipping.")

    logger.info("=== TEST RUN COMPLETE ===")


if __name__ == "__main__":
    asyncio.run(main())
