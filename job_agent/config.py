from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values, load_dotenv


load_dotenv(Path(__file__).resolve().parent / ".env", override=True)
load_dotenv()


@dataclass(frozen=True)
class Settings:
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///job_agent.db")
    max_applications_per_day: int = int(os.getenv("MAX_APPLICATIONS_PER_DAY", "15"))
    min_match_score: int = int(os.getenv("MIN_MATCH_SCORE", "75"))
    profile_text: str = os.getenv("USER_PROFILE", "")
    run_headless: bool = os.getenv("PLAYWRIGHT_HEADLESS", "false").lower() == "true"
    search_keywords: str = os.getenv("SEARCH_KEYWORDS", "ITSM Manager")
    search_location: str = os.getenv("SEARCH_LOCATION", "")
    application_answers_json: str = os.getenv("APPLICATION_ANSWERS_JSON", "{}")
    resume_path: Path = Path(os.getenv("RESUME_PATH", "../resume.txt")).resolve()
    playwright_profile_dir: Path = Path(os.getenv("PLAYWRIGHT_PROFILE_DIR", "../playwright_profile")).resolve()


settings = Settings()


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
