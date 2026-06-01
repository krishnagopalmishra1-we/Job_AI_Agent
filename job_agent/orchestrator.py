from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta

from playwright.async_api import async_playwright
from sqlalchemy import select

from .ai_service import AIService
from .config import settings
from .db import get_session, run_migrations
from .decision import decide
from .executor import ApplicationExecutor
from .models import Application, Base, Job, JobStatus, LearningSignal
from .portals import is_external_portal
from .processing import canonicalize_job_link, deduplicate_jobs
from .resume_export import save_tailored_resume_files
from .scrapers.linkedin import LinkedInScraper
from .scrapers.naukri import NaukriScraper
from .stealth import apply_stealth, random_user_agent, random_viewport

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Concurrent AI scoring: max simultaneous OpenAI calls
AI_CONCURRENCY = 6
# ─────────────────────────────────────────────────────────────────────────────


async def discover_jobs() -> int:
    from .db import engine
    Base.metadata.create_all(bind=engine)
    run_migrations()  # adds any missing columns to existing DB
    ai_service = AIService()

    resume_content = ""
    if settings.resume_path.exists():
        resume_content = settings.resume_path.read_text(encoding="utf-8").strip()
    if not resume_content:
        logger.warning(
            "Resume file %s is empty/missing — tailored resumes will be limited.",
            settings.resume_path,
        )

    # Scrapers run sequentially; each uses its own per-platform session profile.
    logger.info("Discovery: scraping LinkedIn…")
    jobs = []
    try:
        jobs.extend(await LinkedInScraper().scrape())
        logger.info("LinkedIn returned %d jobs", len(jobs))
    except Exception as exc:
        logger.error("LinkedIn scraper error: %s", exc)

    naukri_start = len(jobs)
    try:
        jobs.extend(await NaukriScraper().scrape())
        logger.info("Naukri returned %d jobs", len(jobs) - naukri_start)
    except Exception as exc:
        logger.error("Naukri scraper error: %s", exc)

    jobs = deduplicate_jobs(jobs)
    logger.info("After dedup: %d unique jobs scraped", len(jobs))

    # Filter against DB – skip already-seen links
    with get_session() as session:
        unseen_jobs = [j for j in jobs if not _already_seen(session, j.link)]
    logger.info("Unseen (new) jobs to score: %d", len(unseen_jobs))

    if not unseen_jobs:
        return 0

    # Concurrent AI scoring with a semaphore to avoid API rate-limit
    semaphore = asyncio.Semaphore(AI_CONCURRENCY)

    async def _score_and_process(job):
        async with semaphore:
            try:
                scored = await ai_service.analyze_job(job, settings.profile_text, resume_content)
                decision = decide(scored, settings.profile_text)
                low_conf = False
                # Bug 2: generate a COMPLETE tailored resume only for jobs we will
                # pursue (auto-apply or manual handoff), via the dedicated engine.
                if decision.should_apply and resume_content:
                    scored.tailored_resume, low_conf = await ai_service.generate_tailored_resume(
                        resume_content, job.description
                    )
                    if not scored.tailored_resume:
                        # Never store an empty/skeleton resume — fall back to the
                        # developer's full original content.
                        scored.tailored_resume = resume_content
                logger.info(
                    "Scored '%s' @ %s → %.0f%% match | apply=%s | resume_words=%d",
                    scored.title, scored.company, scored.match_score, decision.should_apply,
                    len((scored.tailored_resume or "").split()),
                )
                return scored, decision, low_conf
            except Exception as exc:
                logger.error("Scoring failed for '%s': %s", job.title, exc)
                return None, None, False

    results = await asyncio.gather(*(_score_and_process(j) for j in unseen_jobs))

    discovered = 0
    with get_session() as session:
        for scored, decision, low_conf in results:
            if scored is None:
                continue
            should_apply = bool(decision.should_apply) if decision else False
            link = canonicalize_job_link(scored.link)

            # Bug 3: assign an explicit lifecycle status at insert time.
            if not should_apply:
                status = JobStatus.SKIPPED
                application_url = ""
            elif is_external_portal(link) or not scored.is_easy_apply:
                # Offsite/company-portal application → human Manual Application Queue.
                status = JobStatus.REQUIRES_MANUAL_APPLICATION
                application_url = link
            else:
                status = JobStatus.APPROVED
                application_url = ""

            db_job = Job(
                source=scored.source,
                title=scored.title,
                company=scored.company,
                description=scored.description,
                link=link,
                requirements=scored.requirements,
                match_score=scored.match_score,
                rationale=scored.rationale,
                is_relevant=should_apply,
                tailored_resume=scored.tailored_resume,
                recruiter_message=scored.recruiter_message,
                is_easy_apply=scored.is_easy_apply,
                posted_time=scored.posted_time,
                approved_by_human=False,
                status=status,
                application_url=application_url,
            )
            session.add(db_job)

            # Bug 2: persist the tailored resume to ./resumes and record its path.
            if should_apply and scored.tailored_resume:
                session.flush()  # assign db_job.id
                paths = save_tailored_resume_files(
                    db_job.id,
                    scored.company,
                    scored.tailored_resume,
                    original_resume=resume_content,
                    low_confidence=low_conf,
                )
                db_job.tailored_resume_path = paths.get("txt", "")

            discovered += 1
        session.commit()

    logger.info("Discovery complete. Saved %d jobs to DB", discovered)
    return discovered

async def execute_application(job_id: int, api_recruiter_message: str) -> dict:
    logger.info("Executing application for job_id=%d", job_id)
    job_link = ""
    with get_session() as session:
        job = session.get(Job, job_id)
        if not job:
            logger.error("Job %d not found in DB", job_id)
            return {
                "ok": False, "status": "failed", "reason": "job_not_found",
                "message": "Job not found.", "unanswered_questions": [], "redirect_url": None,
            }

        today_count = _applications_today(session)
        remaining_slots = max(settings.max_applications_per_day - today_count, 0)
        if remaining_slots <= 0:
            logger.warning("Daily application limit reached (%d)", settings.max_applications_per_day)
            return {
                "ok": False, "status": "failed", "reason": "daily_limit",
                "message": "Daily application limit reached.", "unanswered_questions": [], "redirect_url": None,
            }

        answer_book = _build_answer_book(session)
        # Prefer AI-generated per-job message; fall back to whatever the API caller sent
        effective_message = getattr(job, 'recruiter_message', '').strip() or api_recruiter_message
        tailored_resume = getattr(job, 'tailored_resume', '') or ''
        job_link = job.link
        platform = (job.source or "").strip().lower() or (
            "naukri" if "naukri.com" in job_link.lower() else "linkedin"
        )
        prev_status = job.status
        job.status = JobStatus.APPLYING  # Bug 3: reflect in-progress state
        logger.debug("Answer book has %d entries", len(answer_book))

    executor = ApplicationExecutor()
    await executor.start(platform)
    try:
        result = await executor.apply(
            job_link,
            effective_message,
            answer_book=answer_book,
            tailored_resume=tailored_resume,
            job_id=job_id,
        )
        ok = bool(result.get("ok", False))
        status = result.get("status", "unknown")
        logger.info("Application result for job %d: ok=%s status=%s", job_id, ok, status)

        with get_session() as session:
            job = session.get(Job, job_id)

            if status == "submitted" and ok:
                # Bug 3: APPLIED only when the executor confirmed submission.
                job.status = JobStatus.APPLIED
                job.approved_by_human = True
                session.add(Application(
                    job_id=job.id,
                    status="submitted",
                    recruiter_message=effective_message,
                    tailored_resume=tailored_resume,
                    outcome="submitted",
                ))
            elif status == "requires_manual":
                # Bug 3: external portal → human Manual Application Queue.
                job.status = JobStatus.REQUIRES_MANUAL_APPLICATION
                job.application_url = (
                    result.get("application_url")
                    or result.get("redirect_url")
                    or job.application_url
                    or job.link
                )
            elif status == "needs_answers":
                # Stays in the inbox; user supplies answers and retries.
                job.status = JobStatus.APPROVED
            elif status == "session_expired":
                # Bug 1: do not mark applied/failed; keep it actionable for retry
                # after the developer refreshes the login. Alert already recorded.
                job.status = prev_status if prev_status in JobStatus.INBOX else JobStatus.APPROVED
            else:
                # Bug 3: real automation failure — record error detail + screenshot.
                job.status = JobStatus.FAILED
                session.add(Application(
                    job_id=job.id,
                    status="failed",
                    recruiter_message=effective_message,
                    tailored_resume=tailored_resume,
                    outcome=result.get("reason", "failed"),
                    error_detail=result.get("error_detail") or result.get("message", ""),
                    screenshot_path=result.get("screenshot_path", ""),
                ))

            for question in result.get("unanswered_questions", []):
                session.add(LearningSignal(
                    application_id=0,
                    signal_type="form_question",
                    signal_value=json.dumps({"question": question, "source": job.source}),
                ))

            for question, answer in (result.get("learned_answers") or {}).items():
                q = str(question or "").strip()
                a = str(answer or "").strip()
                if q and a:
                    session.add(LearningSignal(
                        application_id=0,
                        signal_type="form_answer",
                        signal_value=json.dumps({"question": q, "answer": a}),
                    ))
            session.commit()

        return result

    except Exception as exc:
        logger.exception("execute_application raised for job %d: %s", job_id, exc)
        with get_session() as session:
            job = session.get(Job, job_id)
            if job:
                job.status = JobStatus.FAILED
            session.add(Application(
                job_id=job_id,
                status="failed",
                recruiter_message=f"Error: {exc}",
                tailored_resume="",
                outcome="exception",
                error_detail=str(exc),
            ))
            session.commit()
        return {
            "ok": False, "status": "failed", "reason": "exception",
            "message": f"Execution failed: {exc}", "unanswered_questions": [], "redirect_url": job_link,
        }
    finally:
        await executor.stop()

def get_pending_jobs() -> list[dict]:
    with get_session() as session:
        # Inbox = APPROVED (queued) + FAILED (retryable). Manual-application and
        # applied/skipped jobs are excluded (manual ones have their own queue).
        stmt = select(Job).where(
            Job.status.in_(JobStatus.INBOX)
        ).order_by(Job.created_at.desc())

        jobs = session.scalars(stmt).all()
        jobs = sorted(
            jobs,
            key=lambda j: (_posted_time_priority(getattr(j, "posted_time", "Unknown")), float(getattr(j, "match_score", 0.0))),
            reverse=True,
        )
        return [
            {
                "id": j.id,
                "source": j.source,
                "title": j.title,
                "company": j.company,
                "description": j.description,
                "requirements": j.requirements,
                "rationale": j.rationale,
                "match_score": j.match_score,
                "link": j.link,
                "status": getattr(j, 'status', JobStatus.APPROVED),
                "application_url": getattr(j, 'application_url', ''),
                "tailored_resume": getattr(j, 'tailored_resume', ''),
                "tailored_resume_path": getattr(j, 'tailored_resume_path', ''),
                "recruiter_message": getattr(j, 'recruiter_message', ''),
                "is_easy_apply": getattr(j, 'is_easy_apply', False),
                "posted_time": getattr(j, 'posted_time', 'Unknown'),
                "apply_type": _derive_apply_type(j.source, getattr(j, 'is_easy_apply', False), j.link),
                "apply_tag": _derive_apply_tag(j.source, getattr(j, 'is_easy_apply', False), j.link),
                "redirect_url": _derive_redirect_url(j.source, getattr(j, 'is_easy_apply', False), j.link),
            } for j in jobs
        ]


def get_manual_application_queue() -> list[dict]:
    """Jobs that require manual application via an external company portal (Bug 3)."""
    with get_session() as session:
        stmt = select(Job).where(
            Job.status == JobStatus.REQUIRES_MANUAL_APPLICATION
        ).order_by(Job.created_at.desc())
        jobs = session.scalars(stmt).all()
        return [
            {
                "id": j.id,
                "source": j.source,
                "title": j.title,
                "company": j.company,
                "match_score": j.match_score,
                "link": j.link,
                "application_url": getattr(j, 'application_url', '') or j.link,
                "tailored_resume": getattr(j, 'tailored_resume', ''),
                "tailored_resume_path": getattr(j, 'tailored_resume_path', ''),
                "posted_time": getattr(j, 'posted_time', 'Unknown'),
            } for j in jobs
        ]

def reset_stale_applying() -> int:
    """Recover jobs left in APPLYING by a crash/restart mid-application (Phase 2).

    Without this, an interrupted apply would strand a job in APPLYING — invisible
    in both the inbox and the manual queue. Reset them to APPROVED so they remain
    actionable. Returns the number of jobs reset.
    """
    with get_session() as session:
        stale = session.scalars(select(Job).where(Job.status == JobStatus.APPLYING)).all()
        for job in stale:
            job.status = JobStatus.APPROVED
        return len(stale)


def reject_job(job_id: int) -> bool:
    with get_session() as session:
        job = session.get(Job, job_id)
        if not job:
            return False
        job.status = JobStatus.SKIPPED  # human chose to skip
        app = Application(
            job_id=job.id,
            status="rejected",
            recruiter_message="",
            tailored_resume="",
            outcome="none"
        )
        session.add(app)
        session.commit()
        return True

def mark_external_apply(job_id: int) -> bool:
    with get_session() as session:
        job = session.get(Job, job_id)
        if not job:
            return False
        # Human confirmed they applied via the external portal.
        job.status = JobStatus.APPLIED
        app = Application(
            job_id=job.id,
            status="submitted",
            outcome="portal",
            recruiter_message="",
            tailored_resume=""
        )
        job.approved_by_human = True
        session.add(app)
        session.commit()
        return True

def _applications_today(session) -> int:
    start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    stmt = select(Application).where(Application.applied_at >= start, Application.applied_at < end)
    return len(session.scalars(stmt).all())

def _already_seen(session, link: str) -> bool:
    canonical = canonicalize_job_link(link)
    for existing in session.scalars(select(Job.link)).all():
        if canonicalize_job_link(existing) == canonical:
            return True
    return False


def save_form_answers(answers: dict[str, str]) -> int:
    cleaned = {k.strip(): v.strip() for k, v in answers.items() if k and v and v.strip()}
    if not cleaned:
        return 0

    with get_session() as session:
        for question, answer in cleaned.items():
            session.add(LearningSignal(
                application_id=0,
                signal_type="form_answer",
                signal_value=json.dumps({"question": question, "answer": answer}),
            ))
        session.commit()
    return len(cleaned)


def get_unanswered_form_questions() -> list[str]:
    with get_session() as session:
        question_stmt = select(LearningSignal).where(LearningSignal.signal_type == "form_question").order_by(LearningSignal.created_at.desc())
        answer_map = _load_learned_answers(session)
        unresolved: list[str] = []
        for signal in session.scalars(question_stmt).all():
            try:
                payload = json.loads(signal.signal_value)
            except Exception:
                continue
            question = str(payload.get("question", "")).strip()
            if not question:
                continue
            if _normalize_question(question) not in answer_map:
                unresolved.append(question)
        return list(dict.fromkeys(unresolved))


def _build_answer_book(session) -> dict[str, str]:
    answers: dict[str, str] = {}
    answers.update(_extract_resume_answers())
    answers.update(_load_env_answers())
    answers.update(_load_learned_answers(session))
    if settings.search_location:
        answers.setdefault(_normalize_question("current location"), settings.search_location)
        answers.setdefault(_normalize_question("location city"), settings.search_location)
        answers.setdefault(_normalize_question("location"), settings.search_location)
    return answers


def _extract_resume_answers() -> dict[str, str]:
    out: dict[str, str] = {}
    if not settings.resume_path.exists():
        return out
    resume_text = settings.resume_path.read_text(encoding="utf-8", errors="ignore")
    lower = resume_text.lower()

    email = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", resume_text)
    if email:
        out["email"] = email.group(0)

    phone = re.search(r"(?:\+?\d[\d\-\s]{8,}\d)", resume_text)
    if phone:
        out["phone"] = phone.group(0).strip()

    years = re.search(r"(\d{1,2})\+?\s+years", lower)
    if years:
        out["years of experience"] = years.group(1)
        out["experience"] = years.group(1)

    return {_normalize_question(k): v for k, v in out.items()}


def _load_env_answers() -> dict[str, str]:
    raw = settings.application_answers_json.strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except Exception:
        return {}
    if not isinstance(parsed, dict):
        return {}
    normalized: dict[str, str] = {}
    for key, value in parsed.items():
        k = str(key).strip()
        v = str(value).strip()
        if k and v:
            normalized[_normalize_question(k)] = v
    return normalized


def _load_learned_answers(session) -> dict[str, str]:
    stmt = select(LearningSignal).where(LearningSignal.signal_type == "form_answer").order_by(LearningSignal.created_at)
    learned: dict[str, str] = {}
    for signal in session.scalars(stmt).all():
        try:
            payload = json.loads(signal.signal_value)
        except Exception:
            continue
        question = str(payload.get("question", "")).strip()
        answer = str(payload.get("answer", "")).strip()
        if question and answer:
            learned[_normalize_question(question)] = answer
    return learned


def _normalize_question(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", (text or "").lower())).strip()


def _derive_apply_type(source: str, is_easy_apply: bool, link: str) -> str:
    if source == "linkedin":
        return "easy_apply" if is_easy_apply else "company_portal"
    if source == "naukri":
        return "direct_apply" if is_easy_apply else "company_portal"
    return "company_portal"


def _derive_apply_tag(source: str, is_easy_apply: bool, link: str) -> str:
    apply_type = _derive_apply_type(source, is_easy_apply, link)
    mapping = {
        "easy_apply": "Easy Apply",
        "direct_apply": "Direct Apply",
        "company_portal": "Company Portal Apply",
    }
    return mapping.get(apply_type, "Company Portal Apply")


def _derive_redirect_url(source: str, is_easy_apply: bool, link: str) -> str | None:
    apply_type = _derive_apply_type(source, is_easy_apply, link)
    if apply_type == "company_portal":
        return link
    return None


def _posted_time_priority(posted_time: str) -> float:
    raw = (posted_time or "").strip()
    if not raw or raw.lower() == "unknown":
        return 0.0

    exact_date = _parse_exact_date(raw)
    if exact_date is not None:
        return exact_date.timestamp()

    relative = _parse_relative_age(raw)
    if relative is not None:
        return relative.timestamp()

    return 0.0


def _parse_relative_age(text: str) -> datetime | None:
    lower = text.lower()
    now = datetime.utcnow()

    match = re.search(r"(\d+)\s*(minute|min|hour|hr|day|week|month|year)s?", lower)
    if not match:
        if "just now" in lower or "today" in lower:
            return now
        if "yesterday" in lower:
            return now - timedelta(days=1)
        return None

    value = int(match.group(1))
    unit = match.group(2)
    if unit.startswith("min"):
        return now - timedelta(minutes=value)
    if unit.startswith("hour") or unit.startswith("hr"):
        return now - timedelta(hours=value)
    if unit.startswith("day"):
        return now - timedelta(days=value)
    if unit.startswith("week"):
        return now - timedelta(days=7 * value)
    if unit.startswith("month"):
        return now - timedelta(days=30 * value)
    if unit.startswith("year"):
        return now - timedelta(days=365 * value)
    return None


def _parse_exact_date(text: str) -> datetime | None:
    cleaned = text.strip().replace("Posted", "").replace("on", "").strip()
    patterns = [
        "%Y-%m-%d",
        "%d %b %Y",
        "%d %B %Y",
        "%b %d, %Y",
        "%B %d, %Y",
        "%d/%m/%Y",
        "%m/%d/%Y",
    ]
    for fmt in patterns:
        try:
            return datetime.strptime(cleaned, fmt)
        except Exception:
            continue
    return None


async def refresh_pending_job_metadata(limit: int = 120) -> dict:
    with get_session() as session:
        stmt = select(Job).where(Job.status.in_(JobStatus.INBOX)).order_by(Job.created_at.desc())
        pending_jobs = session.scalars(stmt).all()
        target_ids = [
            j.id for j in pending_jobs
            if _needs_metadata_refresh(getattr(j, "posted_time", None)) or getattr(j, "source", "") == "naukri"
        ][:limit]
    if not target_ids:
        return {"checked": 0, "updated": 0, "message": "No pending jobs require metadata refresh."}

    checked = 0
    updated = 0

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=settings.run_headless,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        context = await browser.new_context(
            user_agent=random_user_agent(),
            viewport=random_viewport(),
            locale="en-US",
            timezone_id="Asia/Kolkata",
        )
        await apply_stealth(context)
        page = context.pages[0] if context.pages else await context.new_page()

        with get_session() as session:
            for target_id in target_ids:
                checked += 1
                db_job = session.get(Job, target_id)
                if not db_job:
                    continue

                try:
                    await page.goto(db_job.link, timeout=90000, wait_until="domcontentloaded")
                    await page.wait_for_timeout(1500)
                except Exception:
                    if page.is_closed():
                        page = await context.new_page()
                    continue

                prev_posted = db_job.posted_time
                prev_easy = db_job.is_easy_apply

                posted = await _extract_posted_time_from_page(page, db_job.source)
                if posted and posted != "Unknown":
                    db_job.posted_time = posted

                try:
                    if db_job.source == "linkedin":
                        db_job.is_easy_apply = await _linkedin_easy_apply_from_page(page)
                    elif db_job.source == "naukri":
                        db_job.is_easy_apply = await _naukri_direct_apply_from_page(page, db_job.link)
                except Exception:
                    if page.is_closed():
                        page = await context.new_page()
                    continue

                if db_job.posted_time != prev_posted or db_job.is_easy_apply != prev_easy:
                    updated += 1

            session.commit()

        await context.close()
        await browser.close()

    return {
        "checked": checked,
        "updated": updated,
        "message": "Metadata refresh completed.",
    }


def _needs_metadata_refresh(posted_time: str | None) -> bool:
    raw = (posted_time or "").strip().lower()
    return raw in ("", "unknown", "undefined", "none", "null")


async def _extract_posted_time_from_page(page, source: str) -> str:
    if source == "linkedin":
        candidates = [
            "time",
            ".jobs-unified-top-card__posted-date",
            ".jobs-unified-top-card__subtitle-primary-grouping",
            ".job-details-jobs-unified-top-card__primary-description-container",
        ]
    elif source == "naukri":
        candidates = [
            ".styles_jhc__post-time__jrcjZ",
            "span.job-post-day",
            ".job-post-day",
            ".styles_job-desc-container__txpYf span",
            ".jd-header-comp-name + div span",
        ]
    else:
        candidates = ["time"]

    for selector in candidates:
        text = await _safe_page_text(page, selector)
        if text and _looks_like_posted_time(text):
            return _clean_posted_time(text)
    return "Unknown"


async def _linkedin_easy_apply_from_page(page) -> bool:
    btn = page.locator(".jobs-apply-button--top-card button, .jobs-unified-top-card__apply-button, .job-view-layout .jobs-apply-button").first
    if await btn.count() == 0:
        return False
    try:
        text = (await btn.inner_text()).lower()
    except Exception:
        return False
    return "easy apply" in text


async def _naukri_direct_apply_from_page(page, link: str) -> bool:
    page_text = (await _safe_page_text(page, "body")).lower()
    portal_markers = ["apply on company site", "company website", "external site", "apply externally"]
    if any(m in page_text for m in portal_markers):
        return False
    if "naukri.com" not in (link or "").lower():
        return False
    return "apply on naukri" in page_text or "apply" in page_text


async def _safe_page_text(page, selector: str) -> str:
    try:
        return (await page.locator(selector).first.inner_text()).strip()
    except Exception:
        return ""


def _looks_like_posted_time(text: str) -> bool:
    lower = (text or "").lower()
    markers = ["ago", "today", "yesterday", "posted", "day", "week", "month", "year"]
    if any(m in lower for m in markers):
        return True
    return _parse_exact_date(text) is not None


def _clean_posted_time(text: str) -> str:
    normalized = re.sub(r"\s+", " ", (text or "").strip())
    return normalized[:120]
