from __future__ import annotations

"""
Centralized DOM selectors for LinkedIn & Naukri (audit #11).

LinkedIn/Naukri change their markup often. Keeping selectors here (with
fallbacks) means a UI change is a one-file edit, not a hunt across scraper +
executor. Stability legend per selector group:

  STABLE   — data-* attribute or ARIA role; survives most redesigns.
  SEMI     — long-lived semantic class names; occasionally change.
  BRITTLE  — generated/CSS-module/hashed class names; change every deploy
             (kept only as last-resort fallbacks).

Each value is a comma-joined selector list: Playwright tries them left→right,
so put the most stable first and brittle ones last.
"""

LINKEDIN = {
    # STABLE [data-occludable-job-id] + SEMI card classes
    "cards": (
        "[data-occludable-job-id], "
        ".job-search-card, .base-card, "
        ".jobs-search-results__list-item, .job-card-container"
    ),
    "title": ".base-search-card__title, .job-card-list__title, .artdeco-entity-lockup__title, h3",
    "company": ".base-search-card__subtitle, .job-card-container__company-name, .artdeco-entity-lockup__subtitle, h4",
    "location": ".job-search-card__location, .job-card-container__metadata-item, .artdeco-entity-lockup__caption",
    "posted_time": "time, .job-search-card__listdate, .job-card-container__listed-time, .tvm__text--low-emphasis",
    "description": "#job-details, .jobs-description, .show-more-less-html__markup, .description__text",
    # ARIA label is the most stable apply-button signal
    "easy_apply_button": (
        "button[aria-label*='Easy Apply'], "
        ".jobs-apply-button--top-card button, button.jobs-apply-button"
    ),
    "submit_button": (
        "button[aria-label='Submit application'], "
        "button:has-text('Submit application'), button:has-text('Submit')"
    ),
    "next_button": (
        "button[aria-label='Continue to next step'], "
        "button:has-text('Next'), button:has-text('Review'), button:has-text('Continue')"
    ),
    # Content-based; locale-sensitive (SEMI)
    "already_applied": (
        "text=/applied|application submitted/i, "
        ".jobs-s-apply--applied, .artdeco-inline-feedback--success"
    ),
}

NAUKRI = {
    "cards": (
        "article.jobTuple, .jobTuple, .srp-jobtuple-wrapper, "
        ".cust-job-tuple, .list > article, div.job-tuple-wrapper"
    ),
    "title": "a.title, .title, h2, .job-title",
    "company": "a.comp-name, .comp-name, .company-name",
    "location": ".locWdth, .loc, .location, span[class*='loc']",
    "posted_time": (
        "span.job-post-day, .job-post-day, .post-date, .job-post-date, "
        "span[class*='post'], span[class*='date']"
    ),
    "description": ".job-desc, .ellipsis, .job-description",
    "apply_button": (
        "button:has-text('Apply on Naukri'), button:has-text('Apply'), "
        "a:has-text('Apply'), .apply-button"
    ),
}

# Markers that indicate a bot-check / challenge / rate-limit page (audit #10).
CAPTCHA_URL_MARKERS = ("/checkpoint", "/challenge", "captcha", "/authwall", "unusual-activity")
CAPTCHA_TEXT_MARKERS = (
    "captcha",
    "verify you are human",
    "verify you're human",
    "unusual activity",
    "are you a robot",
    "security check",
    "please verify",
    "too many requests",
    "rate limit",
)


def looks_like_challenge(url: str, body_text: str) -> bool:
    """True if the current page looks like a CAPTCHA / challenge / 429 wall."""
    u = (url or "").lower()
    if any(m in u for m in CAPTCHA_URL_MARKERS):
        return True
    t = (body_text or "").lower()[:5000]
    return any(m in t for m in CAPTCHA_TEXT_MARKERS)
