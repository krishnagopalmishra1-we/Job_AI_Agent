from __future__ import annotations

import hashlib
import logging
import random
import re
import urllib.parse

from playwright.async_api import async_playwright

from ..config import settings, load_runtime_search_config
from ..schemas import JobRecord
from ..selectors import NAUKRI as SEL, looks_like_challenge
from ..session_manager import ensure_authenticated, prepare_platform_session, record_session_event
from ..stealth import apply_stealth, stable_fingerprint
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

            # Bug 1: verify the Naukri session before scraping. On expiry, skip
            # this platform — do not crash and do not return misleading results.
            healthy, detail = await ensure_authenticated(context, self.source)
            if not healthy:
                logger.error("Skipping Naukri scrape — %s", detail)
                await context.close()
                return jobs

            page = context.pages[0] if context.pages else await context.new_page()

            for kw_batch in keyword_batches:
                batch_phrase = " ".join(kw_batch)
                keyword_slug = urllib.parse.quote(batch_phrase.replace(" ", "-").lower())
                keyword_query = urllib.parse.quote(batch_phrase)
                location_slug = urllib.parse.quote(search_location.replace(" ", "-").lower())
                location_query = urllib.parse.quote(search_location)

                # Multiple URL strategies – stop at first that returns cards
                base_urls: list[str] = []
                if location_slug:
                    base_urls.append(f"https://www.naukri.com/{keyword_slug}-jobs-in-{location_slug}")
                base_urls.append(f"https://www.naukri.com/{keyword_slug}-jobs")
                if location_query:
                    base_urls.append(
                        f"https://www.naukri.com/jobs-in-india?k={keyword_query}&l={location_query}"
                    )
                else:
                    base_urls.append(f"https://www.naukri.com/jobs-in-india?k={keyword_query}")

                found_for_kw = 0
                for base_url in list(dict.fromkeys(base_urls)):
                    is_slug = "?" not in base_url  # only slug URLs paginate via -<n>
                    pages_to_try = max(settings.scrape_max_pages, 1) if is_slug else 1
                    got_cards_here = False
                    for page_idx in range(pages_to_try):
                        search_url = f"{base_url}-{page_idx + 1}" if (is_slug and page_idx > 0) else base_url
                        logger.info("Naukri batch %s page %d → %s", kw_batch, page_idx + 1, search_url)
                        try:
                            await page.goto(search_url, timeout=90000)
                            await page.wait_for_timeout(random.randint(2500, 4500))
                            await _dismiss_naukri_overlays(page)

                            # audit #10: stop on CAPTCHA / challenge / rate-limit page.
                            if await _challenge_detected(page):
                                logger.error("Naukri CAPTCHA/challenge detected — backing off, ending scrape.")
                                record_session_event(
                                    "naukri", "EXPIRED",
                                    "CAPTCHA/challenge during scrape — run login_setup.py --platform naukri and solve it.",
                                )
                                await context.close()
                                return jobs

                            for _ in range(3):
                                await page.mouse.wheel(0, 800)
                                await page.wait_for_timeout(random.randint(800, 1600))

                            cards = page.locator(SEL["cards"])
                            count = min(await cards.count(), settings.scrape_max_cards)
                            logger.info("Naukri found %d cards (batch %s, page %d)", count, kw_batch, page_idx + 1)
                            if count == 0:
                                break  # nothing here → stop paging this strategy

                            got_cards_here = True
                            new_this_page = 0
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
                                    title = await _safe_text(card.locator(SEL["title"]))
                                    company = await _safe_text(card.locator(SEL["company"]))
                                    location = await _safe_text(card.locator(SEL["location"]))  # audit #7
                                    posted_time = await _extract_naukri_posted_time(card)
                                    description = await _safe_text(card.locator(SEL["description"]))
                                    # audit #9: classify from the card only — no per-card detail
                                    # navigation. The executor re-detects portals authoritatively
                                    # at apply time (is_external_portal + _is_company_portal_flow).
                                    is_easy_apply = _is_naukri_direct_apply(card_text, link)

                                    if title and company and link:
                                        jobs.append(JobRecord(
                                            self.source, title, company, description,
                                            link, is_easy_apply, posted_time, location=location,
                                        ))
                                        found_for_kw += 1
                                        new_this_page += 1
                                        logger.debug(
                                            "Naukri job: %s @ %s | %s | DirectApply=%s | Posted=%s",
                                            title, company, location, is_easy_apply, posted_time,
                                        )
                                except Exception as exc:
                                    logger.warning("Naukri card %d error: %s", idx, exc)
                                    continue

                            if new_this_page == 0:
                                break  # all duplicates → stop paging
                        except Exception as exc:
                            logger.error("Naukri URL %s failed: %s", search_url, exc)
                            break

                        await page.wait_for_timeout(random.randint(3000, 7000))  # between pages

                    if got_cards_here:
                        break  # this strategy worked → skip fallback strategies

                # Human-like pause between keyword searches
                await page.wait_for_timeout(random.randint(5000, 12000))

                if found_for_kw == 0:
                    logger.warning("Naukri: zero jobs found for batch %s", kw_batch)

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


async def _challenge_detected(page) -> bool:
    """audit #10: detect a CAPTCHA / challenge / rate-limit interstitial."""
    try:
        body = await _safe_text(page.locator("body"))
    except Exception:
        body = ""
    return looks_like_challenge(page.url, body)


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
