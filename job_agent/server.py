import uvicorn
from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from datetime import datetime
from sqlalchemy import select
import asyncio
import sys

if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from job_agent.log_config import configure_logging
configure_logging()

from job_agent.db import engine, get_session, run_migrations
from job_agent.models import Application, Base, Job, JobStatus
from job_agent.resume_export import build_upload_resume_files
from job_agent.session_manager import get_latest_session_status

from job_agent.orchestrator import (
    discover_jobs,
    execute_application,
    get_pending_jobs,
    get_manual_application_queue,
    get_applied_jobs,
    record_outcome,
    get_success_rate,
    reject_job,
    mark_external_apply,
    get_unanswered_form_questions,
    save_form_answers,
    refresh_pending_job_metadata,
    reset_stale_applying,
)
from job_agent.config import settings, load_runtime_search_config, candidate_resume_basename

import logging
logger = logging.getLogger(__name__)

app = FastAPI(title="Job Agent API")

# Ensure DB schema is up to date before serving any endpoints.
Base.metadata.create_all(bind=engine)
run_migrations()

# Recover any jobs left stuck mid-apply by a previous crash/restart (Phase 2).
_recovered = reset_stale_applying()
if _recovered:
    logger.warning("Reset %d job(s) stuck in APPLYING back to APPROVED on startup.", _recovered)

import os
static_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")
app.mount("/static", StaticFiles(directory=static_dir), name="static")

@app.get("/")
def serve_index():
    return FileResponse(os.path.join(static_dir, "index.html"))

app.add_middleware(
    CORSMiddleware,
    # Local-only UI: restrict to localhost origins instead of "*". A wildcard with
    # credentials is both invalid per the CORS spec and a security risk (Phase 2).
    allow_origins=[
        "http://127.0.0.1:8001", "http://localhost:8001",
        "http://127.0.0.1:8000", "http://localhost:8000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class ExecuteRequest(BaseModel):
    message: str


class FormAnswersRequest(BaseModel):
    answers: dict[str, str]


# ── In-process agent state (lightweight; single-process uvicorn) ──────────────
_agent_status: dict = {
    "phase": "idle",        # idle | discovering | applying
    "message": "Ready.",
    "last_discover_count": None,
    "current_job": None,
}


@app.get("/api/status")
def get_agent_status():
    """Poll this for real-time dashboard status updates."""
    return {"status": "success", "data": dict(_agent_status)}

@app.get("/api/pending")
def get_pending():
    """Retrieve all jobs waiting for human approval."""
    jobs = get_pending_jobs()
    return {"status": "success", "data": jobs}


@app.get("/api/manual_queue")
def get_manual_queue():
    """Jobs that require manual application via an external company portal (Bug 3)."""
    jobs = get_manual_application_queue()
    return {"status": "success", "data": jobs}


@app.get("/api/session_status")
def session_status():
    """Per-platform login session health for the dashboard alert banner (Bug 1)."""
    data = get_latest_session_status()
    expired = [p for p, info in data.items() if info.get("status") == "EXPIRED"]
    return {"status": "success", "data": data, "expired": expired}


@app.get("/api/applied")
def applied_jobs():
    """Applied jobs + their recorded outcome, for the learning loop (audit #3)."""
    return {"status": "success", "data": get_applied_jobs(), "success_rate": get_success_rate()}


class OutcomeRequest(BaseModel):
    outcome: str


@app.post("/api/outcome/{job_id}")
def set_outcome(job_id: int, req: OutcomeRequest):
    """Record an applied job's outcome (interview/offer/rejected/...) (audit #3)."""
    if record_outcome(job_id, req.outcome):
        return {"status": "success", "message": "Outcome recorded"}
    raise HTTPException(status_code=400, detail="Could not record outcome (no submitted application or invalid value).")

async def _run_discovery_bg() -> None:
    """Run discovery in-process and update agent status (audit #2)."""
    _agent_status.update(phase="discovering", message="Scraping LinkedIn & Naukri…", current_job=None)
    try:
        count = await discover_jobs()
        _agent_status.update(
            phase="idle",
            message=f"Discovery done. {count} new jobs added.",
            last_discover_count=count,
        )
    except Exception as exc:
        logger.exception("Background discovery failed: %s", exc)
        _agent_status.update(phase="idle", message=f"Discovery error: {exc}")


@app.post("/api/discover")
async def trigger_discovery():
    """Start discovery as an in-process background task.

    audit #2: previously spawned a SEPARATE process (subprocess) that wrote the
    same SQLite file as the server, risking 'database is locked'. Now it runs in
    this event loop, so there is a single writer.
    """
    if _agent_status.get("phase") == "discovering":
        return {"status": "success", "message": "Discovery already running"}
    asyncio.create_task(_run_discovery_bg())
    return {"status": "success", "message": "Discovery started in background"}


@app.post("/api/discover_now")
async def run_discovery_now():
    """Run discovery now using current .env values and return discovered count."""
    _agent_status.update(phase="discovering", message="Scraping LinkedIn & Naukri…", current_job=None)
    try:
        count = await discover_jobs()
        _agent_status.update(
            phase="idle",
            message=f"Discovery done. {count} new jobs added.",
            last_discover_count=count,
        )
    except Exception as exc:
        _agent_status.update(phase="idle", message=f"Discovery error: {exc}")
        raise
    return {"status": "success", "discovered": count, "message": f"Discovery completed. Found {count} new jobs."}


@app.post("/api/refresh_inbox_metadata")
async def refresh_inbox_metadata():
    """Backfill pending job metadata (posted date/apply type) from live pages."""
    result = await refresh_pending_job_metadata(limit=120)
    return {"status": "success", "data": result}

@app.post("/api/execute/{job_id}")
async def approve_and_execute(job_id: int, req: ExecuteRequest):
    """Approve a job and execute the application process."""
    # Discovery and apply share the per-platform browser session profile; running
    # both at once locks the profile and the apply fails. Block until discovery ends.
    if _agent_status.get("phase") == "discovering":
        return {
            "status": "failed",
            "message": "Discovery is still running — wait for it to finish, then apply.",
            "details": {"status": "busy", "reason": "discovery_running"},
        }
    _agent_status.update(phase="applying", message=f"Applying to job #{job_id}…", current_job=job_id)
    try:
        result = await execute_application(job_id, req.message)
        label = "submitted" if result.get("ok") else result.get("status", "failed")
        _agent_status.update(
            phase="idle",
            message=f"Job #{job_id}: {label} — {result.get('reason', result.get('message', ''))}",
            current_job=None,
        )
    except Exception as exc:
        _agent_status.update(phase="idle", message=f"Apply error: {exc}", current_job=None)
        raise
    return {
        "status": "success" if result.get("ok") else "failed",
        "message": result.get("message", "Execution completed."),
        "details": result,
    }

@app.post("/api/reject/{job_id}")
def reject_application(job_id: int):
    """Reject a job so it moves out of the pending queue."""
    if reject_job(job_id):
        return {"status": "success", "message": "Job rejected"}
    raise HTTPException(status_code=400, detail="Failed to reject job")

@app.post("/api/external_apply/{job_id}")
def portal_apply(job_id: int):
    """Mark a job as submitted natively via Portal redirect."""
    if mark_external_apply(job_id):
        return {"status": "success", "message": "Marked as Portal applied"}
    raise HTTPException(status_code=400, detail="Failed to mark job")


@app.get("/api/jobs/{job_id}/resume/{fmt}")
def download_tailored_resume(job_id: int, fmt: str, background_tasks: BackgroundTasks):
    """
    Download a job-specific tailored resume file for manual company-portal applications.
    Formats: pdf, docx. Falls back to default resume text when tailored text is absent.
    """
    requested = (fmt or "").strip().lower()
    if requested not in {"pdf", "docx"}:
        raise HTTPException(status_code=400, detail="Format must be 'pdf' or 'docx'.")

    with get_session() as session:
        job = session.get(Job, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        resume_text = (getattr(job, "tailored_resume", "") or "").strip()

    if not resume_text:
        resume_text = _load_default_resume_text()

    if not resume_text:
        raise HTTPException(status_code=404, detail="No resume text available for export.")

    files = build_upload_resume_files(candidate_resume_basename(), resume_text)
    if not files:
        raise HTTPException(status_code=500, detail="Could not generate resume files.")

    target = next((p for p in files if p.suffix.lower() == f".{requested}"), None)
    if not target:
        _cleanup_generated_resume_files(files)
        raise HTTPException(status_code=500, detail=f"Could not generate {requested} resume.")

    background_tasks.add_task(_cleanup_generated_resume_files, files)
    media_type = (
        "application/pdf"
        if requested == "pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return FileResponse(path=str(target), filename=target.name, media_type=media_type)


@app.get("/api/form_questions")
def list_form_questions():
    questions = get_unanswered_form_questions()
    return {"status": "success", "data": questions}


@app.post("/api/form_answers")
def upsert_form_answers(req: FormAnswersRequest):
    saved = save_form_answers(req.answers)
    return {"status": "success", "saved": saved}

@app.get("/api/config")
def get_config():
    """Retrieve current search configuration dynamically from disk."""
    try:
        keywords, location = load_runtime_search_config()
    except Exception:
        keywords = settings.search_keywords
        location = settings.search_location
        
    return {
        "keywords": keywords,
        "location": location,
        "headless": settings.run_headless
    }

@app.get("/api/stats")
def get_stats():
    """Retrieve runtime job processing metrics for the dashboard."""
    with get_session() as session:
        start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)

        scraped_stmt = select(Job).where(Job.created_at >= start)
        scraped_today = len(session.scalars(scraped_stmt).all())

        filtered_stmt = select(Job).where(Job.created_at >= start, Job.status == JobStatus.SKIPPED)
        filtered_today = len(session.scalars(filtered_stmt).all())

        inbox_stmt = select(Job).where(Job.status.in_(JobStatus.INBOX))
        inbox_count = len(session.scalars(inbox_stmt).all())

        manual_stmt = select(Job).where(Job.status == JobStatus.REQUIRES_MANUAL_APPLICATION)
        manual_count = len(session.scalars(manual_stmt).all())

        app_stmt = select(Application).where(Application.applied_at >= start, Application.status == 'submitted')
        applied_today = len(session.scalars(app_stmt).all())

        return {
            "scraped_today": scraped_today,
            "filtered_today": filtered_today,
            "inbox_count": inbox_count,
            "manual_count": manual_count,
            "applied_today": applied_today,
            "success_rate": round(get_success_rate(), 1),  # audit #3
        }

if __name__ == "__main__":
    # Bind to localhost only. This dashboard has NO authentication and can submit
    # job applications, so it must never listen on 0.0.0.0 (Phase 2). For remote
    # access use an SSH tunnel or put an authenticating reverse proxy in front.
    uvicorn.run(app, host="127.0.0.1", port=8000)


def _load_default_resume_text() -> str:
    """Fallback text source from RESUME_PATH (commonly resume.txt)."""
    try:
        if settings.resume_path.exists():
            return settings.resume_path.read_text(encoding="utf-8", errors="ignore").strip()
    except Exception:
        return ""
    return ""


def _cleanup_generated_resume_files(paths: list) -> None:
    parents = set()
    for p in paths:
        try:
            if p.exists():
                parents.add(p.parent)
                p.unlink()
        except Exception:
            pass
    for parent in parents:
        try:
            if parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
        except Exception:
            pass
