# AI Job Application Agent

This project implements an AI job application agent with:

- Playwright-based scraping for LinkedIn and Naukri (per-platform persistent login sessions)
- AI requirement extraction, scoring, resume tailoring, and recruiter messaging (OpenAI)
- A web dashboard as the human approval gate before any application is submitted
- Safety controls (configurable daily cap, duplicate prevention, confirmation-gated "Applied")
- A Manual Application Queue for external company portals (Workday, Greenhouse, etc.)
- Persistent tracking and an outcome learning loop

> **AI provider:** this agent uses the **OpenAI** API (`OPENAI_API_KEY`, default model
> `gpt-4o-mini`, override with `OPENAI_MODEL`) — not Claude/Anthropic.

## Architecture

- `job_agent/scrapers/`: scrape job listings (LinkedIn, Naukri)
- `job_agent/selectors.py`: centralized DOM selectors with documented stability + fallbacks
- `job_agent/processing.py`: deduplication and cleaning
- `job_agent/ai_service.py`: OpenAI-powered scoring + tailored resume generation
- `job_agent/decision.py`: policy, keyword-overlap relevance, and ranking
- `job_agent/executor.py`: Playwright application runner (confirmation-gated)
- `job_agent/session_manager.py`: per-platform login session health + recovery
- `job_agent/portals.py`: external ATS / company-portal detection
- `job_agent/db.py` + `job_agent/models.py`: tracking store (SQLite, WAL mode)
- `job_agent/learning.py` + outcome recording: historical feedback into scoring
- `job_agent/orchestrator.py`: end-to-end workflow
- `job_agent/server.py` + `static/`: FastAPI dashboard (the approval UI)

## Quick Start

1. Install dependencies:

```bash
pip install -e .
playwright install chromium
```

2. Create `job_agent/.env` (this file is git-ignored — never commit it):

```env
OPENAI_API_KEY=your_key
DATABASE_URL=sqlite:///job_agent.db
MAX_APPLICATIONS_PER_DAY=15
MIN_MATCH_SCORE=75
SEARCH_KEYWORDS=IT Service Manager, Major Incident Manager
SEARCH_LOCATION=India
CANDIDATE_NAME=Your Name           # used for the uploaded resume filename
SCRAPE_MAX_PAGES=2                 # pages per keyword batch
APPLICATION_ANSWERS_JSON={"notice period":"30 days","current ctc":"18 LPA","expected ctc":"24 LPA"}
# Optional: enables automatic headless re-login if a session expires
# LINKEDIN_EMAIL=...  LINKEDIN_PASSWORD=...  NAUKRI_EMAIL=...  NAUKRI_PASSWORD=...
```

3. Put your real resume in `resume.txt` (copy from `resume.txt.example`). It is
   git-ignored so your personal details are never committed.

4. Log in once per platform (persists under `./sessions/<platform>/`):

```bash
python login_setup.py --platform all      # or: --platform linkedin | naukri
```

5. Start the dashboard (canonical entrypoint, localhost only):

```bash
python web.py        # serves http://127.0.0.1:8001
```

Then use **Scan & Discover**, review the inbox, and approve applications.

## Notes

- The dashboard has **no authentication** and can submit applications — keep it bound to
  `127.0.0.1` (the default). For remote access use an SSH tunnel or an auth proxy.
- LinkedIn/Naukri selectors live in `job_agent/selectors.py`; update there when site UIs change.
- "Applied" is only recorded after a real on-page confirmation; external-portal jobs go to
  the Manual Application Queue instead.
- Run unit tests with `python tests/test_unit.py` (or `pytest`). The live integration
  script `test_agent.py` submits **real** applications and is gated behind
  `TEST_LIVE_APPLY=true` / `TEST_RUN_DISCOVERY=true`.
- Keep automation conservative and respectful of platform policies; always review generated
  content before approving.
