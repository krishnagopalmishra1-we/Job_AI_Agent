from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from typing import Iterable

from .schemas import JobRecord


def clean_description(text: str) -> str:
    # audit #19: keep Unicode (₹, accents, non-English); only collapse whitespace
    # and strip control characters, so the AI scores the real description.
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", cleaned)
    return cleaned[:8000]


def deduplicate_jobs(jobs: Iterable[JobRecord]) -> list[JobRecord]:
    seen: set[tuple[str, str, str]] = set()
    unique_jobs: list[JobRecord] = []
    for job in jobs:
        canonical_link = canonicalize_job_link(job.link)
        key = (job.title.lower().strip(), job.company.lower().strip(), canonical_link)
        if key in seen:
            continue
        seen.add(key)
        unique_jobs.append(
            JobRecord(
                source=job.source,
                title=job.title.strip(),
                company=job.company.strip(),
                description=clean_description(job.description),
                link=canonical_link,
                is_easy_apply=job.is_easy_apply,
                posted_time=job.posted_time,
                location=getattr(job, "location", "") or "",
            )
        )
    return unique_jobs


def canonicalize_job_link(link: str) -> str:
    raw = (link or "").strip()
    if not raw:
        return ""

    parts = urlsplit(raw)
    filtered_params = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        lowered = key.lower()
        if lowered in {
            "trk", "refid", "trackingid", "midtoken", "midsig", "sessionid",
            "src", "apply", "applyredirect", "utm_source", "utm_medium", "utm_campaign",
        }:
            continue
        filtered_params.append((key, value))

    normalized_query = urlencode(filtered_params, doseq=True)
    normalized_path = re.sub(r"/+", "/", parts.path or "")
    canonical = urlunsplit((parts.scheme, parts.netloc.lower(), normalized_path.rstrip("/"), normalized_query, ""))
    return canonical.rstrip("?")
