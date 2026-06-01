from __future__ import annotations

"""
External applicant-tracking-system (ATS) / company career portal detection.

When a LinkedIn or Naukri "Apply" action leads to one of these external portals
(Workday, Greenhouse, Lever, Taleo, etc.) the agent cannot reliably auto-submit
the application. Such jobs must be routed to the human Manual Application Queue
(status REQUIRES_MANUAL_APPLICATION) instead of being auto-submitted or silently
failed. See Bug 3.
"""

from urllib.parse import urlsplit

# Substrings matched anywhere in the apply URL host (case-insensitive).
EXTERNAL_PORTAL_DOMAINS: tuple[str, ...] = (
    "workday.com",
    "myworkdayjobs.com",
    "greenhouse.io",
    "lever.co",
    "icims.com",
    "taleo.net",
    "successfactors.com",
    "brassring.com",
    "smartrecruiters.com",
    "kenexa.com",
    "bamboohr.com",
    "jobvite.com",
    "recruiting.ultipro.com",
)


def is_external_portal(url: str | None) -> bool:
    """
    Return True if the given apply URL/href points at a known external company
    career portal that requires manual application.

    Matching is performed against the URL host when parseable, and falls back to
    a substring scan of the whole URL so that relative/oddly-formed hrefs that
    still embed a portal domain are caught.
    """
    if not url:
        return False
    raw = url.strip().lower()
    if not raw:
        return False

    host = ""
    try:
        host = (urlsplit(raw).netloc or "").lower()
    except Exception:
        host = ""

    haystack = host or raw
    return any(domain in haystack or domain in raw for domain in EXTERNAL_PORTAL_DOMAINS)


def matched_portal(url: str | None) -> str | None:
    """Return the first matching portal domain (for logging), or None."""
    if not url:
        return None
    raw = url.strip().lower()
    for domain in EXTERNAL_PORTAL_DOMAINS:
        if domain in raw:
            return domain
    return None
