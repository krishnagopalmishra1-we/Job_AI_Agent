from __future__ import annotations

import hashlib
import logging
import random
import re
import urllib.parse

from playwright.async_api import async_playwright

from ..config import settings, load_runtime_search_config
from ..schemas import JobRecord
from ..session_manager import ensure_authenticated, prepare_platform_session
from ..stealth import apply_stealth, random_user_agent, random_viewport
from .base import JobScraper

logger = logging.getLogger(__name__)


class NaukriScraper(JobScraper):
    source = "naukri"

    async def scrape(self) -> list[JobRecord]:
        jobs: list[JobRecord] = []
        seen_fingerprints: set[str] = set()

        search_keywords, search_location = load_runtime_search_config()
        raw_keywords = [k.strip() for k in search_keywords.split(",") if k.strip()] or [search_keywords]
        keyword_batches = _build_keyword_batches(raw_keywords, batch_size=3)

        logger.info(
            "Naukri scraper starting. Keywords: %s | Batches: %s | Location: %s",
            raw_keywords,
            keyword_batches,
            search_location,
        )

        async with async_playwright() as p:
            profile_dir = prepare_platform_session(self.source)
            viewport = random_viewport()
            context = await p.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=settings.run_headless,
                user_agent=random_user_agent(),
                viewport=viewport,
                locale="en-US",
                timezone_id="Asia/Kolkata",
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                ],
            )
            await apply_stealth(context)

            # Bug 1: verify the Naukri session before scraping. On expiry, skip
            # this platform — do not crash and do not return misleading results.
            healthy, detail = await ensure_authenticated(context, self.source)
            if not healthy:
                logger.error("Skipping Naukri scrape — %s", detail)
                await context.close()
                return jobs

            page = context.pages[0] if context.pages else await context.new_page()
            detail_page = await context.new_page()

            for kw_batch in keyword_batches:
                batch_phrase = " ".join(kw_batch)
                keyword_slug = urllib.parse.quote(batch_phrase.replace(" ", "-").lower())
                keyword_query = urllib.parse.quote(batch_phrase)
                location_slug = urllib.parse.quote(search_location.replace(" ", "-").lower())
                location_query = urllib.parse.quote(search_location)

                # Multiple URL strategies – stop at first that returns cards
                search_urls: list[str] = []
                if location_slug:
                    search_urls.append(f"https://www.naukri.com/{keyword_slug}-jobs-in-{location_slug}")
                search_urls.append(f"https://www.naukri.com/{keyword_slug}-jobs")
                if location_query:
                    search_urls.append(
                        f"https://www.naukri.com/jobs-in-india?k={keyword_query}&l={location_query}"
                    )
                else:
                    search_urls.append(f"https://www.naukri.com/jobs-in-india?k={keyword_query}")

                found_for_kw = 0
                for search_url in list(dict.fromkeys(search_urls)):
                    logger.info("Naukri trying URL: %s", search_url)
                    try:
                        await page.goto(search_url, timeout=90000)
                        await page.wait_for_timeout(random.randint(2500, 4500))

                        # Dismiss chatbot / overlays
                        await _dismiss_naukri_overlays(page)

                        for _ in range(3):
                            await page.mouse.wheel(0, 800)
                            await page.wait_for_timeout(random.randint(800, 1600))

                        cards = page.locator(
                            "article.jobTuple, .jobTuple, .srp-jobtuple-wrapper, "
                            ".cust-job-tuple, .list > article, div.job-tuple-wrapper"
                        )
                        count = min(await cards.count(), 20)
                        logger.info("Naukri found %d cards for batch %s at %s", count, kw_batch, search_url)

                        if count == 0:
                            continue  # try next URL strategy

                        for idx in range(count):
                            card = cards.nth(idx)
                            try:
                                await card.scroll_into_view_if_needed()
                                await page.wait_for_timeout(random.randint(600, 1200))

                                link = await card.locator("a.title, a").first.get_attribute("href") or ""
                                if not link:
                                    continue
                                fp = _fingerprint(link)
                                if fp in seen_fingerprints:
                                    continue
                                seen_fingerprints.add(fp)

                                card_text = (await _safe_text(card)).lower()
                                title = await _safe_text(card.locator("a.title, .title, h2, .job-title"))
                                company = await _safe_text(card.locator("a.comp-name, .comp-name, .company-name"))
                                posted_time = await _extract_naukri_posted_time(card)
                                description = await _safe_text(card.locator(".job-desc, .ellipsis, .job-description"))
                                is_easy_apply = await _classify_naukri_apply_type(detail_page, card_text, link)

                                if title and company and link:
                                    jobs.append(JobRecord(
                                        self.source, title, company, description,
                                        link, is_easy_apply, posted_time,
                                    ))
                                    found_for_kw += 1
                                    logger.debug(
                                        "Naukri job: %s @ %s | DirectApply=%s | Posted=%s",
                                        title, company, is_easy_apply, posted_time,
                                    )
                            except Exception as exc:
                                logger.warning("Naukri card %d error: %s", idx, exc)
                                continue

                        if found_for_kw > 0:
                            break  # Got cards from this URL – no need to try fallbacks

                    except Exception as exc:
                        logger.error("Naukri URL %s failed: %s", search_url, exc)
                        continue

                # Human-like pause between keyword searches
                await page.wait_for_timeout(random.randint(5000, 12000))

                if found_for_kw == 0:
                    logger.warning("Naukri: zero jobs found for batch %s", kw_batch)

            await detail_page.close()
            await context.close()

        logger.info("Naukri scraper finished. Total jobs: %d", len(jobs))
        return jobs


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #
def _fingerprint(link: str) -> str:
    clean = re.sub(r"[?&](src|apply|applyRedirect)[^&]*", "", link).rstrip("&?")
    return hashlib.md5(clean.encode()).hexdigest()


def _is_naukri_direct_apply(card_text: str, link: str) -> bool:
    text = (card_text or "").lower()
    href = (link or "").lower()
    portal_markers = ["company site", "company website", "external", "apply on company"]
    if any(m in text for m in portal_markers):
        return False
    if "naukri.com" not in href:
        return False
    return True


async def _classify_naukri_apply_type(page, card_text: str, link: str) -> bool:
    """Use card hints first, then validate on the detail page for accuracy."""
    if not _is_naukri_direct_apply(card_text, link):
        return False

    try:
        await page.goto(link, timeout=45000, wait_until="domcontentloaded")
        await page.wait_for_timeout(random.randint(1200, 2200))
        await _dismiss_naukri_overlays(page)
    except Exception as exc:
        logger.warning("Naukri detail validation failed for %s: %s", link, exc)
        return False

    body_text = (await _safe_text(page.locator("body"))).lower()
    portal_markers = [
        "apply on company site",
        "company website",
        "external site",
        "apply externally",
        "company site",
    ]
    direct_markers = [
        "apply on naukri",
        "continue to apply",
        "already have a naukri profile",
        "upload resume to apply",
    ]

    if any(marker in body_text for marker in portal_markers):
        return False
    if any(marker in body_text for marker in direct_markers):
        return True

    try:
        direct_button = page.locator(
            "button:has-text('Apply on Naukri'), "
            "button:has-text('Apply'), "
            "a:has-text('Apply on Naukri'), "
            ".apply-button"
        ).first
        if await direct_button.count() > 0:
            button_text = (await direct_button.inner_text()).strip().lower()
            if "company" in button_text or "external" in button_text:
                return False
            return True
    except Exception:
        pass

    return False


async def _extract_naukri_posted_time(card) -> str:
    posted = await _safe_text(card.locator(
        "span.job-post-day, .job-post-day, .post-date, .job-post-date, "
        ".type.br2.fleft, .jobTupleFooter span, "
        "span[class*='post'], span[class*='date']"
    ))
    if posted:
        return posted
    data_posted = await card.get_attribute("data-posted")
    if data_posted:
        return data_posted
    return "Unknown"


async def _dismiss_naukri_overlays(page) -> None:
    selectors = [
        "#_c5g36rwi12",
        "._chatBotContainer button[aria-label*='close']",
        "[id*='chatbot'] .close",
        "button[aria-label='Dismiss'], button[aria-label='Close']",
        "button:has-text('Accept'), button:has-text('Got it')",
    ]
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if await loc.count() > 0 and await loc.is_visible():
                await loc.click(timeout=2000)
                await page.wait_for_timeout(200)
        except Exception:
            pass
    try:
        await page.evaluate("""
            const el = document.getElementById('_c5g36rwi12') ||
                       document.querySelector('[class*="chatBotContainer"]');
            if (el) el.style.display = 'none';
        """)
    except Exception:
        pass


async def _safe_text(locator) -> str:
    try:
        return (await locator.first.inner_text()).strip()
    except Exception:
        return ""


def _build_keyword_batches(keywords: list[str], batch_size: int = 3) -> list[list[str]]:
    out: list[list[str]] = []
    clean = [k.strip() for k in keywords if k and k.strip()]
    for i in range(0, len(clean), batch_size):
        out.append(clean[i:i + batch_size])
    return out or [["ITSM Manager"]]
