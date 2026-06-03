from __future__ import annotations
import json
import logging
import re
from datetime import datetime
from openai import AsyncOpenAI
from tenacity import retry, stop_after_attempt, wait_exponential
from .config import settings
from .schemas import JobRecord, ScoredJob

logger = logging.getLogger(__name__)

# Bug 2: a complete 2-page resume is ~900-1200 words (~1200-1600 tokens); 4000
# gives the model room to emit the full document without being truncated.
RESUME_MAX_TOKENS = 4000

# Minimum acceptable output length relative to the original resume before we
# treat the generation as truncated/incomplete and retry.
RESUME_MIN_RATIO = 0.60

RESUME_SYSTEM_PROMPT = """You are a professional resume writer specializing in ATS optimization.
You will receive a complete resume and a job description.
Your task is to produce a COMPLETE tailored resume by rewriting only the bullet points under each work experience entry to emphasize responsibilities and achievements directly relevant to the job description. Naturally incorporate keywords from the job description.

STRICT PRESERVATION RULES - do not change any of these under any circumstances:
- Candidate full name
- All contact information (email, phone, LinkedIn URL, location)
- All company names
- All job titles
- All employment start and end dates
- All education institution names, degrees, and years
- All certification names, issuing bodies, and years
- The overall structure, section order, and approximate length of the resume

STRICT CONTENT RULES:
- Do not add any skill, tool, technology, responsibility, or achievement that does not appear in the original resume. Do not fabricate. Rewrite what exists; do not invent.
- Do not remove sections. Do not collapse multiple roles into one.
- Your output must be the COMPLETE tailored resume - not a summary, not a list of suggested changes, not notes. The full resume, every section, ready to use."""


def _count_words(text: str) -> int:
    return len([w for w in re.split(r"\s+", (text or "").strip()) if w])


def _strip_code_fences(text: str) -> str:
    """Remove a surrounding Markdown code fence (```lang ... ```) the model may add."""
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[A-Za-z0-9_-]*\s*\n?", "", s)
        s = re.sub(r"\n?```\s*$", "", s)
    return s.strip()


def _safe_score(value) -> float:
    """Parse the model's match_score defensively (audit #4): tolerate strings,
    '85%', missing/garbage values, and clamp to 0-100."""
    try:
        num = float(re.sub(r"[^0-9.\-]", "", str(value)) or 0)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(100.0, num))


class AIService:
    def __init__(self) -> None:
        if not settings.openai_api_key:
            raise ValueError("OPENAI_API_KEY is required.")
        self.client = AsyncOpenAI(api_key=settings.openai_api_key)

    @retry(wait=wait_exponential(multiplier=1, min=1, max=20), stop=stop_after_attempt(3))
    async def _chat_json(self, prompt: str) -> dict:
        response = await self.client.chat.completions.create(
            model=settings.openai_model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=2000,
            response_format={"type": "json_object"},
        )
        text = response.choices[0].message.content
        return json.loads(text)

    @retry(wait=wait_exponential(multiplier=1, min=1, max=20), stop=stop_after_attempt(3))
    async def _chat_text(self, messages: list[dict], max_tokens: int) -> str:
        response = await self.client.chat.completions.create(
            model=settings.openai_model,
            messages=messages,
            max_tokens=max_tokens,
        )
        return response.choices[0].message.content or ""

    async def analyze_job(
        self, job: JobRecord, profile_text: str, resume_text: str, learning_context: str = ""
    ) -> ScoredJob:
        """Score + summarise a job. The tailored resume is generated separately
        (see generate_tailored_resume) so it never competes for tokens here.

        audit #4: the score is justified by an explicit matched/missing-skills
        breakdown. audit #3: prior positive outcomes are passed as context so the
        model can weight similar roles.
        """
        learning_block = (
            f"\nCandidate's historical positive outcomes (weight similar roles higher):\n{learning_context}\n"
            if learning_context else ""
        )
        prompt = f"""
You are a top-tier job application intelligence engine. Compare the candidate's
ACTUAL experience to the job's requirements. Base match_score on how many
must-have requirements the candidate genuinely meets — not on keyword overlap.

Return ONLY strict JSON with keys:
requirements (string: the role's key requirements),
matched_skills (array of strings the candidate genuinely has),
missing_skills (array of strings the role wants but the candidate lacks),
match_score (number 0-100), rationale (string), cover_note (string),
is_relevant (boolean).

Candidate Profile Highlights:
{profile_text}

Candidate Raw Resume:
{resume_text}
{learning_block}
Job title: {job.title}
Company: {job.company}
Job description:
{job.description[:6000]}

cover_note: write it in the FIRST PERSON AS THE CANDIDATE applying for THIS role
(use "I" / "my"), addressed to the hiring team / recruiter. It is the candidate's
short application/outreach note (<= 1200 chars) expressing genuine interest in this
specific role and briefly why their real experience fits. Do NOT write it as a
recruiter addressing or evaluating the candidate (no "I see that you have...",
no "your experience positions you well"). Reference only the candidate's genuine,
existing experience — do not fabricate. End with a brief sign-off using the
candidate's name from the resume.
        """
        result = await self._chat_json(prompt)
        matched = result.get("matched_skills") or []
        missing = result.get("missing_skills") or []
        rationale = result.get("rationale", "")
        if isinstance(matched, list) and matched:
            rationale += "\n\nMatched: " + ", ".join(str(m) for m in matched[:15])
        if isinstance(missing, list) and missing:
            rationale += "\nMissing: " + ", ".join(str(m) for m in missing[:15])
        return ScoredJob(
            source=job.source,
            title=job.title,
            company=job.company,
            location=getattr(job, 'location', '') or '',
            description=job.description,
            link=job.link,
            is_easy_apply=getattr(job, 'is_easy_apply', False),
            posted_time=getattr(job, 'posted_time', 'Unknown'),
            requirements=result.get("requirements", ""),
            match_score=_safe_score(result.get("match_score", 0)),
            rationale=rationale,
            # cover_note is the new, unambiguous key; fall back to the old name.
            tailored_resume="",  # filled later by generate_tailored_resume
            recruiter_message=(result.get("cover_note") or result.get("recruiter_message") or ""),
            created_at=datetime.utcnow(),
        )

    async def generate_tailored_resume(
        self, resume_text: str, job_description: str
    ) -> tuple[str, bool]:
        """
        Produce a COMPLETE tailored resume (Bug 2).

        Loads the full original resume (no truncation), uses a high token ceiling,
        and validates the output length. If the model cut itself short (< 60% of
        the original word count) it retries once asking it to continue. Returns
        (tailored_resume_text, low_confidence) where low_confidence is True when
        the output is still suspiciously short after the retry.
        """
        original = (resume_text or "").strip()
        if not original:
            logger.warning("generate_tailored_resume called with empty resume text.")
            return "", True

        user_prompt = (
            "ORIGINAL RESUME:\n"
            f"{original}\n\n"
            "JOB DESCRIPTION:\n"
            f"{(job_description or '').strip()}\n\n"
            "Produce the complete tailored resume now."
        )
        messages = [
            {"role": "system", "content": RESUME_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        try:
            output = (await self._chat_text(messages, RESUME_MAX_TOKENS)).strip()
        except Exception as exc:
            logger.error("Resume generation API call failed: %s", exc)
            return "", True

        original_words = _count_words(original)
        threshold = max(int(original_words * RESUME_MIN_RATIO), 1)

        # Retry once with a continuation instruction if the output looks truncated.
        if _count_words(output) < threshold:
            logger.warning(
                "Tailored resume looked truncated (%d words < %d threshold); retrying once.",
                _count_words(output), threshold,
            )
            try:
                continuation = await self._chat_text(
                    messages
                    + [
                        {"role": "assistant", "content": output},
                        {
                            "role": "user",
                            "content": (
                                "Your output was incomplete. Continue from the last section "
                                "you wrote and complete the full resume."
                            ),
                        },
                    ],
                    RESUME_MAX_TOKENS,
                )
                combined = (output + "\n" + (continuation or "")).strip()
                if _count_words(combined) > _count_words(output):
                    output = combined
            except Exception as exc:
                logger.warning("Resume continuation retry failed: %s", exc)

        output = _strip_code_fences(output)
        low_confidence = _count_words(output) < threshold
        if low_confidence:
            logger.warning(
                "Tailored resume still short after retry (%d words < %d). Saving for review.",
                _count_words(output), threshold,
            )
        return output, low_confidence
