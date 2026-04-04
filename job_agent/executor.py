from __future__ import annotations

import logging
import random
import re
from pathlib import Path
from typing import Any

from playwright.async_api import BrowserContext, Page, async_playwright

from .config import load_runtime_search_config, settings
from .resume_export import build_upload_resume_files
from .stealth import apply_stealth, random_user_agent, random_viewport

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Max retries when an application step fails due to an overlay / transient err #
MAX_APPLY_RETRIES = 2
# --------------------------------------------------------------------------- #


class ApplicationExecutor:
    def __init__(self) -> None:
        self._playwright = None
        self._context: BrowserContext | None = None

    async def start(self) -> None:
        self._playwright = await async_playwright().start()
        settings.playwright_profile_dir.mkdir(parents=True, exist_ok=True)
        self._context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(settings.playwright_profile_dir),
            headless=settings.run_headless,
            user_agent=random_user_agent(),
            viewport=random_viewport(),
            locale="en-US",
            timezone_id="Asia/Kolkata",
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
            ],
        )
        await apply_stealth(self._context)
        logger.info("Executor browser context started (headless=%s)", settings.run_headless)

    async def stop(self) -> None:
        if self._context:
            await self._context.close()
        if self._playwright:
            await self._playwright.stop()
        logger.info("Executor browser context closed")

    # ---------------------------------------------------------------------- #
    # Public entry point – dispatches by platform with retry wrapper          #
    # ---------------------------------------------------------------------- #
    async def apply(
        self,
        link: str,
        recruiter_message: str,
        answer_book: dict[str, str] | None = None,
        tailored_resume: str = "",
    ) -> dict[str, Any]:
        if not self._context:
            raise RuntimeError("Executor not started.")
        answer_book = answer_book or {}

        if link.startswith("/"):
            link = "https://www.linkedin.com" + link

        # Generate recruiter-safe upload artifacts with fixed base name.
        # Order is important: prefer PDF, fallback to DOCX.
        resume_files: list[Path] = build_upload_resume_files(
            base_name="Krishna_Mishra_Resume",
            tailored_resume=tailored_resume,
        )

        logger.info("Applying to: %s", link)

        try:
            for attempt in range(1, MAX_APPLY_RETRIES + 1):
                page = await self._context.new_page()
                try:
                    await page.goto(link, timeout=90000, wait_until="domcontentloaded")
                except Exception as exc:
                    logger.warning("Goto warning (attempt %d): %s", attempt, exc)

                await page.wait_for_timeout(random.randint(2000, 4000))

                if "naukri.com" in link.lower():
                    result = await self._apply_naukri(page, link, answer_book, resume_files)
                else:
                    result = await self._apply_linkedin(page, link, recruiter_message, answer_book, resume_files)

                if result["ok"] or result["status"] in ("portal_redirect", "needs_answers"):
                    return result

                logger.warning(
                    "Attempt %d/%d failed – reason: %s. Retrying...",
                    attempt, MAX_APPLY_RETRIES, result["reason"],
                )

            logger.error("All %d attempts exhausted for %s", MAX_APPLY_RETRIES, link)
            return result  # return last failure dict
        finally:
            parents: set[Path] = set()
            for path in resume_files:
                try:
                    if path.exists():
                        parents.add(path.parent)
                        path.unlink()
                except Exception:
                    pass
            for parent in parents:
                try:
                    if parent.exists() and not any(parent.iterdir()):
                        parent.rmdir()
                except Exception:
                    pass

    # ---------------------------------------------------------------------- #
    # LinkedIn Easy Apply                                                     #
    # ---------------------------------------------------------------------- #
    async def _apply_linkedin(
        self, page: Page, link: str, recruiter_message: str,
        answer_book: dict[str, str], resume_files: list[Path] | None = None,
    ) -> dict[str, Any]:
        # Dismiss any modal/cookie banners first
        await self._dismiss_overlays(page)

        easy_apply_btn = page.locator(
            "button[aria-label*='Easy Apply'], "
            ".jobs-apply-button--top-card button, "
            "button.jobs-apply-button"
        )
        if await easy_apply_btn.count() == 0:
            # Check if it's a plain "Apply" rather than Easy Apply
            plain = page.locator("button:has-text('Apply')")
            if await plain.count() == 0:
                await page.close()
                logger.warning("No Apply button found on LinkedIn page: %s", link)
                return _fail("apply_button_missing", "Easy Apply button not found.", link)
            await plain.first.click()
            await page.wait_for_timeout(random.randint(2000, 3500))
            await page.close()
            return _fail("company_portal", "Redirected to company portal, not Easy Apply.", link)

        # Some LinkedIn pages render multiple apply buttons where the first is hidden.
        # Click the first visible candidate, then fallback to a JS click.
        clicked = False
        btn_count = min(await easy_apply_btn.count(), 6)
        for i in range(btn_count):
            btn = easy_apply_btn.nth(i)
            try:
                if await btn.is_visible():
                    await btn.scroll_into_view_if_needed()
                    await page.wait_for_timeout(random.randint(800, 1500))
                    try:
                        await btn.click(timeout=8000)
                    except Exception:
                        await btn.click(timeout=8000, force=True)
                    clicked = True
                    break
            except Exception:
                continue

        if not clicked:
            try:
                did_click = await page.evaluate("""
                    (() => {
                        const sel = "button[aria-label*='Easy Apply'], .jobs-apply-button--top-card button, button.jobs-apply-button";
                        const el = document.querySelector(sel);
                        if (!el) return false;
                        el.click();
                        return true;
                    })()
                """)
                clicked = bool(did_click)
            except Exception:
                clicked = False

        if not clicked:
            await page.close()
            return _fail("easy_apply_not_clickable", "Easy Apply button was present but not clickable.", link)

        await page.wait_for_timeout(random.randint(2000, 3500))

        # Walk multi-step Easy Apply dialog (up to 8 steps)
        unanswered: list[str] = []
        learned_answers: dict[str, str] = {}
        for step in range(8):
            await self._dismiss_overlays(page)
            await self._try_upload_resume(page, resume_files or [])
            step_unanswered, step_learned = await self._fill_visible_form_fields(page, answer_book)
            unanswered.extend(step_unanswered)
            learned_answers.update(step_learned)

            # Fill cover-note / message fields
            msg_box = page.locator(
                ".jobs-easy-apply-modal textarea, "
                "textarea[name*='message'], textarea[name*='cover']"
            )
            if await msg_box.count() > 0:
                current = (await msg_box.first.input_value()).strip()
                if not current:
                    await self._human_type(page, msg_box.first, recruiter_message[:1200])

            # Check for final submit
            submit_btn = page.locator(
                "button[aria-label='Submit application'], "
                "button:has-text('Submit application'), "
                "button:has-text('Submit')"
            )
            if await submit_btn.count() > 0:
                await self._dismiss_overlays(page)
                await submit_btn.first.scroll_into_view_if_needed()
                await page.wait_for_timeout(random.randint(3500, 6000))
                try:
                    await submit_btn.first.click()
                except Exception:
                    await self._dismiss_overlays(page)
                    await submit_btn.first.click(force=True)
                await page.wait_for_timeout(random.randint(2000, 3500))
                await page.close()
                logger.info("LinkedIn Easy Apply submitted: %s", link)
                return _ok("Application submitted via LinkedIn Easy Apply.", unanswered, learned_answers)

            # "Next" / "Review" button to advance step
            next_btn = page.locator(
                "button[aria-label='Continue to next step'], "
                "button:has-text('Next'), "
                "button:has-text('Review'), "
                "button:has-text('Continue')"
            )
            if await next_btn.count() > 0:
                await self._dismiss_overlays(page)
                await next_btn.first.scroll_into_view_if_needed()
                await page.wait_for_timeout(random.randint(800, 1500))
                try:
                    await next_btn.first.click()
                except Exception:
                    await self._dismiss_overlays(page)
                    await next_btn.first.click(force=True)
                await page.wait_for_timeout(random.randint(1200, 2000))
                continue

            break  # No next and no submit → bail

        # Got here without submitting – if unanswered questions blocked us, report them
        if unanswered:
            learned_answers.update(await self._manual_assist_capture(page, answer_book))
            if await self._application_success_detected(page):
                await page.close()
                logger.info("LinkedIn Easy Apply completed during manual assist: %s", link)
                return _ok("Application submitted via LinkedIn Easy Apply.", unanswered, learned_answers)
            await page.close()
            logger.warning("LinkedIn Easy Apply blocked by unanswered questions: %s", unanswered)
            return {
                "ok": False,
                "status": "needs_answers",
                "reason": "missing_answers",
                "message": "Additional questions need answers before submission.",
                "unanswered_questions": list(dict.fromkeys(unanswered)),
                "learned_answers": learned_answers,
                "redirect_url": link,
            }

        learned_answers.update(await self._manual_assist_capture(page, answer_book))
        if await self._application_success_detected(page):
            await page.close()
            logger.info("LinkedIn Easy Apply completed during manual assist: %s", link)
            return _ok("Application submitted via LinkedIn Easy Apply.", unanswered, learned_answers)

        missing_required = await self._find_missing_required_fields(page)
        if missing_required:
            await page.close()
            return {
                "ok": False,
                "status": "needs_answers",
                "reason": "missing_answers",
                "message": "Additional questions need answers before submission.",
                "unanswered_questions": list(dict.fromkeys(unanswered + missing_required)),
                "learned_answers": learned_answers,
                "redirect_url": link,
            }

        await page.close()
        return _fail("submit_button_missing", "Could not locate Submit after walking all steps.", link, learned_answers)

    # ---------------------------------------------------------------------- #
    # Naukri Direct Apply                                                     #
    # ---------------------------------------------------------------------- #
    async def _apply_naukri(
        self, page: Page, link: str,
        answer_book: dict[str, str], resume_files: list[Path] | None = None,
    ) -> dict[str, Any]:
        # Dismiss chatbot / cookie overlays first
        await self._dismiss_overlays(page)
        await page.wait_for_timeout(random.randint(1000, 1800))

        if await self._is_company_portal_flow(page):
            await page.close()
            logger.info("Naukri job is a company-portal flow: %s", link)
            return {
                "ok": False,
                "status": "portal_redirect",
                "reason": "company_portal",
                "message": "This role requires company portal application. Redirecting.",
                "unanswered_questions": [],
                "redirect_url": link,
            }

        # Click any apply button on the page
        apply_btn = page.locator(
            "button:has-text('Apply'), "
            "a:has-text('Apply'), "
            "button:has-text('Apply on Naukri'), "
            ".apply-button"
        )
        if await apply_btn.count() > 0:
            await apply_btn.first.scroll_into_view_if_needed()
            await page.wait_for_timeout(random.randint(600, 1000))
            await apply_btn.first.click()
            await page.wait_for_timeout(random.randint(2000, 3000))
            await self._dismiss_overlays(page)

        # Walk multi-step Naukri form (up to 6 steps)
        unanswered: list[str] = []
        learned_answers: dict[str, str] = {}
        for step in range(6):
            await self._try_upload_resume(page, resume_files or [])
            step_unanswered, step_learned = await self._fill_visible_form_fields(page, answer_book)
            unanswered.extend(step_unanswered)
            learned_answers.update(step_learned)

            submit_btn = page.locator(
                "button:has-text('Submit'), "
                "button:has-text('Apply'), "
                "button:has-text('Apply Now')"
            )
            if await submit_btn.count() > 0:
                await submit_btn.first.scroll_into_view_if_needed()
                await page.wait_for_timeout(random.randint(1200, 2000))
                await submit_btn.first.click()
                await page.wait_for_timeout(random.randint(1800, 2800))
                await page.close()
                logger.info("Naukri application submitted: %s", link)
                return _ok("Naukri application submitted.", unanswered, learned_answers)

            next_btn = page.locator(
                "button:has-text('Continue'), "
                "button:has-text('Next'), "
                "a:has-text('Continue')"
            )
            if await next_btn.count() > 0:
                await next_btn.first.scroll_into_view_if_needed()
                await page.wait_for_timeout(random.randint(600, 1000))
                await next_btn.first.click()
                await page.wait_for_timeout(random.randint(1500, 2500))
                await self._dismiss_overlays(page)
                continue

            break

        if unanswered:
            learned_answers.update(await self._manual_assist_capture(page, answer_book))
            if await self._application_success_detected(page):
                await page.close()
                logger.info("Naukri application completed during manual assist: %s", link)
                return _ok("Naukri application submitted.", unanswered, learned_answers)
            await page.close()
            logger.warning("Naukri blocked by unanswered questions: %s", unanswered)
            return {
                "ok": False,
                "status": "needs_answers",
                "reason": "missing_answers",
                "message": "Additional questions need answers.",
                "unanswered_questions": list(dict.fromkeys(unanswered)),
                "learned_answers": learned_answers,
                "redirect_url": link,
            }

        learned_answers.update(await self._manual_assist_capture(page, answer_book))
        if await self._application_success_detected(page):
            await page.close()
            logger.info("Naukri application completed during manual assist: %s", link)
            return _ok("Naukri application submitted.", unanswered, learned_answers)

        missing_required = await self._find_missing_required_fields(page)
        if missing_required:
            await page.close()
            return {
                "ok": False,
                "status": "needs_answers",
                "reason": "missing_answers",
                "message": "Additional questions need answers.",
                "unanswered_questions": list(dict.fromkeys(unanswered + missing_required)),
                "learned_answers": learned_answers,
                "redirect_url": link,
            }

        await page.close()
        return _fail("submit_button_missing", "Could not find Naukri submit button.", link, learned_answers)

    # ---------------------------------------------------------------------- #
    # Resume file upload                                                      #
    # ---------------------------------------------------------------------- #
    async def _try_upload_resume(self, page: Page, resume_files: list[Path]) -> None:
        """
        If the current page has a visible file input (resume upload), upload
        resume artifacts using fallback order (PDF first, then DOCX).
        Silently skips if no file input is found or no files are available.
        """
        available = [p for p in resume_files if p and p.exists()]
        if not available:
            return
        try:
            file_input = page.locator(
                "input[type='file'][accept*='pdf'], "
                "input[type='file'][accept*='doc'], "
                "input[type='file'][accept*='.txt'], "
                "input[type='file'][name*='resume'], "
                "input[type='file'][name*='cv'], "
                "input[type='file'][id*='resume'], "
                "input[type='file'][id*='cv'], "
                "input[type='file']"
            ).first
            if await file_input.count() > 0:
                for resume_path in available:
                    try:
                        await file_input.set_input_files(str(resume_path))
                        await page.wait_for_timeout(random.randint(800, 1500))
                        logger.info("Uploaded resume via file input: %s", resume_path.name)
                        break
                    except Exception as exc:
                        logger.debug("Upload attempt failed for %s: %s", resume_path.name, exc)
        except Exception as exc:
            logger.debug("File upload skipped: %s", exc)

    # ---------------------------------------------------------------------- #
    # Overlay / modal dismissal                                               #
    # ---------------------------------------------------------------------- #
    async def _dismiss_overlays(self, page: Page) -> None:
        """
        Tries to dismiss chatbot, cookie banners, and generic popup overlays
        that block click interactions on both LinkedIn and Naukri.
        """
        dismissers = [
            # Naukri chatbot close
            "#_c5g36rwi12",
            "._chatBotContainer",
            "[class*='chatbot'] [class*='close'], [class*='chatbot'] button[aria-label*='close']",
            "[id*='chatbot'] .close",
            # LinkedIn Easy Apply discard confirmation
            "button:has-text('Continue applying')",
            "button:has-text('Keep applying')",
            "button:has-text('Cancel')",
            # Generic close buttons
            "button[aria-label='Dismiss'], button[aria-label='Close'], button.close",
            # Cookie banners
            "button:has-text('Accept'), button:has-text('Got it'), button:has-text('OK')",
        ]
        for sel in dismissers:
            try:
                loc = page.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible():
                    await loc.click(timeout=2000)
                    await page.wait_for_timeout(300)
                    logger.debug("Dismissed overlay with selector: %s", sel)
            except Exception:
                pass

        # Naukri chatbot: hide via JS if click doesn't work
        try:
            await page.evaluate("""
                const chatbot = document.getElementById('_c5g36rwi12') ||
                                document.querySelector('[class*="chatBotContainer"]');
                if (chatbot) { chatbot.style.display = 'none'; }

                const confirmOverlay = document.querySelector('[data-test-modal-id="data-test-easy-apply-discard-confirmation"]');
                if (confirmOverlay) {
                    confirmOverlay.style.pointerEvents = 'none';
                    confirmOverlay.style.display = 'none';
                }
            """)
        except Exception:
            pass

    # ---------------------------------------------------------------------- #
    # Form filling helpers                                                    #
    # ---------------------------------------------------------------------- #
    async def _is_company_portal_flow(self, page: Page) -> bool:
        portal_hints = page.locator("text=/company site|company website|external site|apply externally/i")
        return await portal_hints.count() > 0

    async def _fill_visible_form_fields(
        self, page: Page, answer_book: dict[str, str]
    ) -> tuple[list[str], dict[str, str]]:
        unanswered: list[str] = []
        learned_answers: dict[str, str] = {}
        handled_choice_names: set[str] = set()
        fields = page.locator(
            "input:not([type='hidden']):not([type='submit']):not([type='file']), "
            "textarea, select"
        )
        count = await fields.count()
        for i in range(min(count, 30)):
            field = fields.nth(i)
            if not await field.is_visible():
                continue
            label = (await self._extract_field_label(page, field)).strip()
            if not label:
                continue

            tag = await field.evaluate("el => el.tagName.toLowerCase()")
            field_type = (await field.get_attribute("type") or "").lower()
            field_name = (await field.get_attribute("name") or "").strip()

            # For radio / checkbox groups, prefer existing selected answers and click matching options.
            if field_type in ("radio", "checkbox"):
                choice_key = field_name or f"{label}:{field_type}"
                if choice_key in handled_choice_names:
                    continue
                handled_choice_names.add(choice_key)
                handled, learned_value = await self._handle_choice_field(page, field, label, answer_book)
                if learned_value:
                    learned_answers[label] = learned_value
                    answer_book.setdefault(_normalize_question(label), learned_value)
                if not handled and not learned_value:
                    unanswered.append(label)
                continue

            answer = self._resolve_answer(label, answer_book)

            if tag == "select":
                try:
                    current_select = (await field.input_value()).strip()
                except Exception:
                    current_select = ""
                if current_select:
                    learned_answers[label] = current_select
                    answer_book.setdefault(_normalize_question(label), current_select)
                if answer:
                    try:
                        await field.select_option(label=answer)
                        learned_answers[label] = answer
                        answer_book.setdefault(_normalize_question(label), answer)
                    except Exception:
                        try:
                            await field.select_option(value=answer)
                            learned_answers[label] = answer
                            answer_book.setdefault(_normalize_question(label), answer)
                        except Exception:
                            try:
                                await field.click()
                                await page.keyboard.press("ArrowDown")
                                await page.keyboard.press("Enter")
                                chosen = (await field.input_value()).strip()
                                if chosen:
                                    learned_answers[label] = chosen
                                    answer_book.setdefault(_normalize_question(label), chosen)
                            except Exception:
                                pass
                continue

            # Some portals use searchable autocomplete inputs instead of native <select>.
            is_autocomplete = any([
                (await field.get_attribute("role") or "").lower() == "combobox",
                (await field.get_attribute("aria-autocomplete") or "").lower() in {"list", "both"},
                (await field.get_attribute("list") or "").strip() != "",
            ])

            # For text / textarea: skip if already filled
            try:
                current = (await field.input_value()).strip()
            except Exception:
                current = ""
            if current:
                learned_answers[label] = current
                answer_book.setdefault(_normalize_question(label), current)
                continue

            if not answer:
                if is_autocomplete:
                    try:
                        await field.click(timeout=3000)
                        await page.wait_for_timeout(random.randint(200, 400))
                        await self._choose_autocomplete_option(page, field, "")
                        auto_value = (await field.input_value()).strip()
                        if auto_value:
                            learned_answers[label] = auto_value
                            answer_book.setdefault(_normalize_question(label), auto_value)
                            continue
                    except Exception:
                        pass
                unanswered.append(label)
                continue

            try:
                await field.click(timeout=5000)
                await page.wait_for_timeout(random.randint(100, 300))
                await self._human_type(page, field, answer)
                if is_autocomplete:
                    await self._choose_autocomplete_option(page, field, answer)
                learned_answers[label] = answer
                answer_book.setdefault(_normalize_question(label), answer)
            except Exception as exc:
                logger.debug("Could not fill field '%s': %s", label, exc)

        return list(dict.fromkeys(unanswered)), learned_answers

    async def _handle_choice_field(
        self,
        page: Page,
        field,
        question_label: str,
        answer_book: dict[str, str],
    ) -> tuple[bool, str]:
        """Use existing selected radio/checkbox values or choose the best matching option."""
        try:
            field_type = (await field.get_attribute("type") or "").lower()
            name = (await field.get_attribute("name") or "").strip()
            selector = f"input[type='{field_type}'][name='{name}']" if name else None
            options = page.locator(selector) if selector else field.locator("xpath=.")
            count = await options.count()
            if count == 0:
                options = field.locator("xpath=.")
                count = 1

            # Prefer any existing selected answer from the portal session.
            for idx in range(count):
                option = options.nth(idx)
                try:
                    if await option.is_checked():
                        option_label = await self._extract_field_label(page, option) or (await option.get_attribute("value") or "")
                        return True, option_label.strip()
                except Exception:
                    continue

            target_answer = self._resolve_answer(question_label, answer_book)
            best_option = None
            best_label = ""
            for idx in range(count):
                option = options.nth(idx)
                try:
                    option_label = (await self._extract_field_label(page, option)).strip() or (await option.get_attribute("value") or "").strip()
                    if not option_label:
                        continue
                    if target_answer and (target_answer.lower() in option_label.lower() or option_label.lower() in target_answer.lower()):
                        best_option = option
                        best_label = option_label
                        break
                    if not best_option:
                        best_option = option
                        best_label = option_label
                except Exception:
                    continue

            if best_option is not None:
                await best_option.click(timeout=3000)
                await page.wait_for_timeout(random.randint(150, 350))
                return True, best_label
        except Exception:
            pass
        return False, ""

    async def _human_type(self, page: Page, field, text: str) -> None:
        """Type text with randomised per-character delays to mimic a real user."""
        # Clear existing content first via keyboard shortcut
        await field.click()
        await page.keyboard.press("Control+a")
        await page.keyboard.press("Delete")
        await page.wait_for_timeout(random.randint(80, 200))
        await page.keyboard.type(text, delay=random.randint(40, 110))
        await page.wait_for_timeout(random.randint(100, 300))

    async def _manual_assist_capture(self, page: Page, answer_book: dict[str, str], timeout_ms: int = 90000) -> dict[str, str]:
        """
        When running visible browser sessions, allow the user to complete extra
        steps manually, then capture the filled/selected values for future runs.
        """
        if settings.run_headless:
            return {}

        logger.info("Manual assist window active for up to %d seconds. User actions will be learned.", timeout_ms // 1000)
        elapsed = 0
        step = 2000
        while elapsed < timeout_ms:
            if page.is_closed():
                break
            try:
                if await self._application_success_detected(page):
                    break
            except Exception:
                pass
            await page.wait_for_timeout(step)
            elapsed += step

        captured = await self._capture_visible_answers(page)
        for label, value in captured.items():
            answer_book.setdefault(_normalize_question(label), value)
        if captured:
            logger.info("Manual assist learned %d answers from the current form state.", len(captured))
        return captured

    async def _capture_visible_answers(self, page: Page) -> dict[str, str]:
        learned: dict[str, str] = {}
        fields = page.locator("input:not([type='hidden']):not([type='submit']), textarea, select")
        count = await fields.count()
        for i in range(min(count, 40)):
            field = fields.nth(i)
            try:
                if not await field.is_visible():
                    continue
                label = (await self._extract_field_label(page, field)).strip()
                if not label:
                    continue
                field_type = (await field.get_attribute("type") or "").lower()
                if field_type in ("radio", "checkbox"):
                    try:
                        if await field.is_checked():
                            value = (await field.get_attribute("value") or label).strip()
                            if value:
                                learned[label] = value
                    except Exception:
                        pass
                    continue

                tag = await field.evaluate("el => el.tagName.toLowerCase()")
                value = ""
                if tag == "select":
                    value = (await field.input_value()).strip()
                else:
                    value = (await field.input_value()).strip()
                if value:
                    learned[label] = value
            except Exception:
                continue
        return learned

    async def _application_success_detected(self, page: Page) -> bool:
        success_markers = page.locator(
            "text=/application submitted|applied successfully|you applied|thank you for applying|your application has been submitted/i"
        )
        try:
            return await success_markers.count() > 0
        except Exception:
            return False

    async def _find_missing_required_fields(self, page: Page) -> list[str]:
        missing: list[str] = []
        fields = page.locator(
            "input[required]:not([type='hidden']):not([type='submit']):not([type='file']), "
            "textarea[required], select[required], "
            "input[aria-required='true']:not([type='hidden']):not([type='submit']):not([type='file']), "
            "textarea[aria-required='true'], select[aria-required='true']"
        )
        count = await fields.count()
        for i in range(min(count, 40)):
            field = fields.nth(i)
            try:
                if not await field.is_visible():
                    continue
                field_type = (await field.get_attribute("type") or "").lower()
                label = (await self._extract_field_label(page, field)).strip() or "Required field"
                if field_type in ("radio", "checkbox"):
                    try:
                        if not await field.is_checked():
                            missing.append(label)
                    except Exception:
                        missing.append(label)
                    continue
                value = (await field.input_value()).strip()
                if not value:
                    missing.append(label)
            except Exception:
                continue
        return list(dict.fromkeys(missing))

    async def _choose_autocomplete_option(self, page: Page, field, answer: str) -> None:
        """Select first matching suggestion for combobox/autocomplete inputs."""
        try:
            await page.wait_for_timeout(random.randint(400, 900))
            suggestion_selectors = [
                "[role='option']",
                "li[role='option']",
                ".suggestor-list li",
                ".autocomplete li",
                ".dropdown li",
            ]
            for selector in suggestion_selectors:
                suggestions = page.locator(selector)
                count = min(await suggestions.count(), 8)
                for idx in range(count):
                    option = suggestions.nth(idx)
                    try:
                        if not await option.is_visible():
                            continue
                        text = (await option.inner_text()).strip().lower()
                        if not text:
                            continue
                        if not answer or answer.lower() in text or text in answer.lower():
                            await option.click(timeout=3000)
                            await page.wait_for_timeout(random.randint(200, 500))
                            return
                    except Exception:
                        continue
            await page.keyboard.press("ArrowDown")
            await page.wait_for_timeout(random.randint(100, 250))
            await page.keyboard.press("Enter")
            await page.wait_for_timeout(random.randint(150, 300))
        except Exception:
            pass

    async def _extract_field_label(self, page: Page, field) -> str:
        try:
            for attr in ("aria-label", "placeholder", "title", "name"):
                val = await field.get_attribute(attr)
                if val and val.strip():
                    return val.strip()
            field_id = await field.get_attribute("id")
            if field_id:
                lbl = page.locator(f"label[for='{field_id}']")
                if await lbl.count() > 0:
                    return (await lbl.first.inner_text()).strip()
            # Fallbacks for portals that wrap the prompt near the field instead of using labels.
            nearby = await field.evaluate("""
                (el) => {
                    const candidates = [];
                    const parent = el.closest('div, form, section');
                    if (parent) {
                        const prompt = parent.querySelector('label, .label, .question, .formLabel, .text, span');
                        if (prompt && prompt.textContent) candidates.push(prompt.textContent.trim());
                    }
                    const prev = el.previousElementSibling;
                    if (prev && prev.textContent) candidates.push(prev.textContent.trim());
                    return candidates.find(Boolean) || '';
                }
            """)
            if nearby and str(nearby).strip():
                return str(nearby).strip()
        except Exception:
            pass
        return ""

    def _resolve_answer(self, question: str, answer_book: dict[str, str]) -> str:
        q_norm = _normalize_question(question)
        if q_norm in answer_book:
            return answer_book[q_norm]
        for key, value in answer_book.items():
            if key and key in q_norm:
                return value

        search_keywords, search_location = load_runtime_search_config()
        primary_keyword = next((k.strip() for k in search_keywords.split(",") if k.strip()), search_keywords.strip())
        if any(token in q_norm for token in ["designation", "keyword", "companies", "job title", "role"]):
            return primary_keyword
        if q_norm in {"search", "search keyword", "search role"}:
            return primary_keyword
        if any(token in q_norm for token in ["location", "city", "current location", "preferred location"]):
            return search_location or answer_book.get(_normalize_question("location"), "")
        return ""


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #
def _ok(message: str, unanswered: list[str], learned_answers: dict[str, str] | None = None) -> dict[str, Any]:
    return {
        "ok": True,
        "status": "submitted",
        "reason": "submitted",
        "message": message,
        "unanswered_questions": unanswered,
        "learned_answers": learned_answers or {},
        "redirect_url": None,
    }


def _fail(reason: str, message: str, redirect_url: str, learned_answers: dict[str, str] | None = None) -> dict[str, Any]:
    return {
        "ok": False,
        "status": "failed",
        "reason": reason,
        "message": message,
        "unanswered_questions": [],
        "learned_answers": learned_answers or {},
        "redirect_url": redirect_url,
    }


def _normalize_question(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", (text or "").lower())).strip()
