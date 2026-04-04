# AI Job Application Agent

This project implements a production-grade AI job application agent with:

- Playwright-based scraping for LinkedIn and Naukri
- AI requirement extraction, scoring, resume tailoring, and recruiter messaging
- Human approval gate before application submission
- Safety controls (max 15/day, duplicate prevention, conservative execution)
- Persistent tracking and learning loop from outcomes

## Architecture

- `job_agent/scrapers`: scrape job listings
- `job_agent/processing.py`: deduplication and cleaning
- `job_agent/ai_service.py`: OpenAI-powered intelligence
- `job_agent/decision.py`: policy and ranking engine
- `job_agent/resume_engine.py`: modular ATS-focused resume generation
- `job_agent/approval.py`: human-in-the-loop approvals
- `job_agent/executor.py`: Playwright application runner
- `job_agent/db.py` + `job_agent/models.py`: tracking store
- `job_agent/learning.py`: historical feedback loop
- `job_agent/orchestrator.py`: end-to-end workflow

## Quick Start

1. Install dependencies:

```bash
pip install -e .
playwright install chromium
```

2. Configure `.env`:

```env
OPENAI_API_KEY=your_key
DATABASE_URL=sqlite:///job_agent.db
MAX_APPLICATIONS_PER_DAY=15
MIN_MATCH_SCORE=75
APPLICATION_ANSWERS_JSON={"notice period":"30 days","current ctc":"18 LPA","expected ctc":"24 LPA"}
```

3. Run:

```bash
job-agent
```

## Notes

- LinkedIn/Naukri selectors may need tuning when site UIs change.
- Keep automation conservative and respectful of platform policies.
- Always verify generated application content before approval.
