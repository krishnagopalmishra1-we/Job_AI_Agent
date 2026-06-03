from __future__ import annotations

import hashlib
import logging
import random
import re
import urllib.parse
from datetime import datetime

from playwright.async_api import async_playwright

from ..config import settings, load_runtime_search_config
from ..schemas import JobRecord
from ..selectors import LINKEDIN as SEL, looks_like_challenge
from ..session_manager import ensure_authenticated, prepare_platform_session, record_session_event
from ..stealth import apply_stealth, stable_fingerprint
from .base import JobScraper

logger = logging.getLogger(__name__)


class LinkedInScraper(JobScraper):
    source = "linkedin"

    async def scrape(self) -> list[JobRecord]:
        jobs: list[JobRecord] = []
        seen_fingerprints: set[str] = set()

        search_keywords, search_location = load_runtime_search_config()
        raw_keywords = [k.strip() for k in search_keywords.split(",") if k.strip()] or [search_keywords]
        keyword_batches = _build_keyword_batches(raw_keywords, batch_size=3)
        location_enc = urllib.parse.quote(search_location)

        logger.info(
            "LinkedIn scraper starting. Keywords: %s | Batches: %s | Location: %s",
            raw_keywords,
            keyword_batches,
            search_location,
        )

        async with async_playwright() as p:
            profile_dir = prepare_platform_session(self.source)
            fp = stable_fingerprint(self.source)  # stable device per session (anti-logout)
            context = await p.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=settings.run_headless,
                user_agent=fp["user_agent"],
                viewport=fp["viewport"],
                locale="en-US",
                timezone_id="Asia/Kolkata",
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                ],
            )
            await apply_stealth(context)

            # Bug 1: verify the LinkedIn session before scraping. On expiry, skip
            # this platform — do not crash and do not return misleading results.
            healthy, detail = await ensure_authenticated(context, self.source)
            if not healthy:
                logger.error("Skipping LinkedIn scrape — %s", detail)
                await context.close()
                return jobs

            page = context.pages[0] if context.pages else await context.new_page()

            for kw_batch in keyword_batches:
                batch_query = " OR ".join(f'"{kw}"' for kw in kw_batch)
                kw_enc = urllib.parse.quote(batch_query)
                base_url = (
                    f"https://www.linkedin.com/jobs/search/?keywords={kw_enc}&location={location_enc}"
                    if location_enc
                    else f"https://www.linkedin.com/jobs/search/?keywords={kw_enc}"
                )

                # audit #8: paginate (LinkedIn uses &start=25,50,…) up to a cap.
                for page_idx in range(max(settings.scrape_max_pages, 1)):
                    start = page_idx * 25
                    url = base_url + (f"&start={start}" if start else "")
                    logger.info("LinkedIn batch %s page %d → %s", kw_batch, page_idx + 1, url)
                    try:
                        await page.goto(url, timeout=90000)
                        await page.wait_for_timeout(random.randint(2000, 4000))

                        # audit #10: stop on CAPTCHA / challenge / rate-limit page.
                        if await _challenge_detected(page):
                            logger.error("LinkedIn CAPTCHA/challenge detected — backing off, ending scrape.")
                            record_session_event(
                                "linkedin", "EXPIRED",
                                "CAPTCHA/challenge during scrape — run login_setup.py --platform linkedin and solve it.",
                            )
                            await context.close()
                            return jobs

                        for _ in range(3):
                            await page.mouse.wheel(0, 800)
                            await page.wait_for_timeout(random.randint(800, 1800))

                        cards = page.locator(SEL["cards"])
                        count = min(await cards.count(), settings.scrape_max_cards)
                        logger.info("LinkedIn found %d cards (batch %s, page %d)", count, kw_batch, page_idx + 1)
                        if count == 0:
                            break  # no results here → no point paging further

                        new_this_page = 0
                        for idx in range(count):
                            card = cards.nth(idx)
                            try:
                                await card.scroll_into_view_if_needed()
                                await page.wait_for_timeout(random.randint(800, 1800))

                                link = await card.locator("a").first.get_attribute("href") or ""
                                if link.startswith("/"):
                                    link = "https://www.linkedin.com" + link
                                fp = _fingerprint(link)
                                if fp in seen_fingerprints:
                                    continue
                                seen_fingerprints.add(fp)
                                new_this_page += 1

                                title = await _safe_text(card.locator(SEL["title"]))
                                company = await _safe_text(card.locator(SEL["company"]))
                                location = await _safe_text(card.locator(SEL["location"]))  # audit #7
                                posted_time = await _extract_posted_time(card)

                                # Click to load detail pane
                                await card.click()
                                await page.wait_for_timeout(random.randint(2500, 4500))

                                is_easy_apply = await _detect_easy_apply(page)
                                description = await _safe_text(page.locator(SEL["description"]))

                                if title and company and link:
                                    jobs.append(JobRecord(
                                        self.source, title, company, description,
                                        link, is_easy_apply, posted_time, location=location,
                                    ))
                                    logger.debug(
                                        "LinkedIn job: %s @ %s | %s | EasyApply=%s | Posted=%s",
                                        title, company, location, is_easy_apply, posted_time,
                                    )
                            except Exception as exc:
                                logger.warning("LinkedIn card %d error: %s", idx, exc)
                                continue

                        if new_this_page == 0:
                            break  # entire page was duplicates → stop paging
                    except Exception as exc:
                        logger.error("LinkedIn batch %s page %d failed: %s", kw_batch, page_idx + 1, exc)
                        break

                    await page.wait_for_timeout(random.randint(3000, 7000))  # between pages

                # Human-like pause between keyword searches
                await page.wait_for_timeout(random.randint(5000, 12000))

            await context.close()

        logger.info("LinkedIn scraper finished. Total jobs: %d", len(jobs))
        return jobs


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #
def _fingerprint(link: str) -> str:
    """Stable ID derived from the canonical job URL (strips tracking params)."""
    clean = re.sub(r"[?&](trk|refId|trackingId|midToken|midSig|sessionId|trkInfo)[^&]*", "", link)
    clean = clean.rstrip("&?")
    return hashlib.md5(clean.encode()).hexdigest()


async def _challenge_detected(page) -> bool:
    """audit #10: detect a CAPTCHA / challenge / rate-limit interstitial."""
    try:
        body = await _safe_text(page.locator("body"))
    except Exception:
        body = ""
    return looks_like_challenge(page.url, body)


async def _detect_easy_apply(page) -> bool:
    btn = page.locator(SEL["easy_apply_button"]).first
    if await btn.count() == 0:
        return False
    try:
        text = (await btn.inner_text()).lower()
        return "easy apply" in text
    except Exception:
        return False


async def _extract_posted_time(card) -> str:
    text = await _safe_text(card.locator(SEL["posted_time"]))
    if text:
        return text
    try:
        time_el = card.locator("time").first
        if await time_el.count() > 0:
            dt = await time_el.get_attribute("datetime")
            if dt:
                return datetime.fromisoformat(dt.replace("Z", "+00:00")).strftime("%Y-%m-%d")
    except Exception:
        pass
    return "Unknown"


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
