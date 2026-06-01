from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values, load_dotenv


load_dotenv(Path(__file__).resolve().parent / ".env", override=True)
load_dotenv()


# Repository root (parent of the job_agent package). Anchoring runtime data dirs
# here makes them deterministic regardless of the process working directory.
PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    # Chat model used for scoring + resume tailoring. NOTE: the project brief
    # references "Claude Haiku" but the implemented/configured provider is
    # OpenAI (see .env OPENAI_API_KEY and pyproject `openai` dep). Override with
    # OPENAI_MODEL if needed.
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///job_agent.db")
    max_applications_per_day: int = int(os.getenv("MAX_APPLICATIONS_PER_DAY", "15"))
    min_match_score: int = int(os.getenv("MIN_MATCH_SCORE", "75"))
    profile_text: str = os.getenv("USER_PROFILE", "")
    run_headless: bool = os.getenv("PLAYWRIGHT_HEADLESS", "false").lower() == "true"
    search_keywords: str = os.getenv("SEARCH_KEYWORDS", "ITSM Manager")
    search_location: str = os.getenv("SEARCH_LOCATION", "")
    application_answers_json: str = os.getenv("APPLICATION_ANSWERS_JSON", "{}")
    resume_path: Path = Path(os.getenv("RESUME_PATH", "../resume.txt")).resolve()
    # Legacy single shared profile (kept for one-time migration into per-platform dirs).
    playwright_profile_dir: Path = Path(os.getenv("PLAYWRIGHT_PROFILE_DIR", "../playwright_profile")).resolve()

    # Per-platform persistent session storage (Bug 1). Each platform gets its
    # own Chromium user_data_dir so cookies/localStorage survive between runs.
    sessions_dir: Path = PROJECT_ROOT / "sessions"
    # Generated tailored resume artifacts (Bug 2).
    resumes_dir: Path = PROJECT_ROOT / "resumes"
    # Failure screenshots for application debugging (Bug 3).
    debug_screenshots_dir: Path = PROJECT_ROOT / "debug_screenshots"

    # Optional credentials for automatic headless re-login (Bug 1). Absent by
    # default; the agent degrades gracefully to a manual-login alert when unset.
    linkedin_email: str = os.getenv("LINKEDIN_EMAIL", "")
    linkedin_password: str = os.getenv("LINKEDIN_PASSWORD", "")
    naukri_email: str = os.getenv("NAUKRI_EMAIL", "")
    naukri_password: str = os.getenv("NAUKRI_PASSWORD", "")


settings = Settings()


SUPPORTED_PLATFORMS = ("linkedin", "naukri")


def platform_profile_dir(platform: str) -> Path:
    """Return the dedicated persistent Chromium profile dir for a platform."""
    p = (platform or "").strip().lower()
    if p not in SUPPORTED_PLATFORMS:
        p = p or "default"
    return settings.sessions_dir / p


def platform_credentials(platform: str) -> tuple[str, str]:
    """Return (email, password) for a platform, or ('', '') when not configured."""
    p = (platform or "").strip().lower()
    if p == "linkedin":
        return settings.linkedin_email, settings.linkedin_password
    if p == "naukri":
        return settings.naukri_email, settings.naukri_password
    return "", ""


def load_runtime_search_config() -> tuple[str, str]:
    env_path = Path(__file__).resolve().parent / ".env"
    values = dotenv_values(env_path)

    keywords = (
        values.get("SEARCH_KEYWORDS")
        or values.get("JOB_PROFILE_KEYWORDS")
        or values.get("JOB_SEARCH_KEYWORDS")
        or os.getenv("SEARCH_KEYWORDS")
        or os.getenv("JOB_PROFILE_KEYWORDS")
        or settings.search_keywords
    )
    location = (
        values.get("SEARCH_LOCATION")
        or values.get("JOB_SEARCH_LOCATION")
        or os.getenv("SEARCH_LOCATION")
        or settings.search_location
    )
    return str(keywords or "").strip(), str(location or "").strip()
