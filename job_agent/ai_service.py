from __future__ import annotations
import json
from datetime import datetime
from openai import AsyncOpenAI
from tenacity import retry, stop_after_attempt, wait_exponential
from .config import settings
from .schemas import JobRecord, ScoredJob

class AIService:
    def __init__(self) -> None:
        if not settings.openai_api_key:
            raise ValueError("OPENAI_API_KEY is required.")
        self.client = AsyncOpenAI(api_key=settings.openai_api_key)

    @retry(wait=wait_exponential(multiplier=1, min=1, max=20), stop=stop_after_attempt(3))
    async def _chat_json(self, prompt: str) -> dict:
        response = await self.client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=2500,
            response_format={ "type": "json_object" }
        )
        text = response.choices[0].message.content
        return json.loads(text)

    async def analyze_job(self, job: JobRecord, profile_text: str, resume_text: str) -> ScoredJob:
        prompt = f"""
You are a top-tier job application intelligence engine.
Return ONLY strict JSON with keys:
requirements (string), match_score (number 0-100), rationale (string),
tailored_resume (string), recruiter_message (string), is_relevant (boolean).

Candidate Profile Highlights:
{profile_text}

Candidate Raw Resume:
{resume_text[:4000]}

Job title: {job.title}
Company: {job.company}
Job description:
{job.description[:4000]}

Instruction: Powerfully and dynamically rewrite the Candidate Raw Resume into the tailored_resume (string) property. You must explicitly reshape bullet points, highlight relevant incident management frameworks, and weave in exact keywords from the Job Description into their historical impacts so they pass ATS screening flawlessly.
        """
        result = await self._chat_json(prompt)
        return ScoredJob(
            source=job.source,
            title=job.title,
            company=job.company,
            description=job.description,
            link=job.link,
            is_easy_apply=getattr(job, 'is_easy_apply', False),
            posted_time=getattr(job, 'posted_time', 'Unknown'),
            requirements=result.get("requirements", ""),
            match_score=float(result.get("match_score", 0)),
            rationale=result.get("rationale", ""),
            tailored_resume=result.get("tailored_resume", ""),
            recruiter_message=result.get("recruiter_message", ""),
            created_at=datetime.utcnow(),
        )
