from __future__ import annotations

"""
Session management for platform logins (Bug 1).

Responsibilities:
  * Per-platform persistent Chromium profiles under ./sessions/<platform>/ so
    cookies + localStorage survive between runs (login once, manually).
  * One-time migration of the legacy single shared profile so the developer's
    existing login is preserved and they do NOT have to re-login after upgrade.
  * A fast (<= 5s) per-platform session health check before scraping/applying.
  * Optional automatic headless re-login when credentials exist in .env.
  * A clear, actionable alert (console + DB event + dashboard) when a session is
    expired and cannot be auto-recovered.

The health check and any re-login reuse the *same* BrowserContext the caller
already opened on the platform profile, because two Chromium contexts cannot
share one user_data_dir simultaneously.
"""

import logging
import shutil
import tempfile
from pathlib import Path

from playwright.async_api import BrowserContext

from .config import platform_credentials, platform_profile_dir, settings

logger = logging.getLogger(__name__)

# URLs that redirect to a login wall when the session is not authenticated.
HEALTH_CHECK_URLS = {
    "linkedin": "https://www.linkedin.com/feed/",
    "naukri": "https://www.naukri.com/mnjuser/homepage",
}

# Substrings in the *final* URL that indicate we were bounced to a login wall.
_LOGIN_WALL_MARKERS = {
    "linkedin": ("/login", "/authwall", "/uas/login", "/checkpoint", "signup"),
    "naukri": ("/nlogin/login", "/login", "/registration"),
}

# DOM markers that indicate an authenticated page (fallback if URL is ambiguous).
_AUTHED_SELECTORS = {
    "linkedin": "#global-nav, .global-nav, .feed-identity-module, .scaffold-layout__main",
    "naukri": ".nI-gNb-menu, .view-profile-wrapper, .nI-gNb-drawer__bars, .mnj-name",
}

# DOM markers that indicate a login form is being shown.
_LOGIN_SELECTORS = {
    "linkedin": "input#username, input[name='session_key'], .sign-in-form",
    "naukri": "input#usernameField, input[name='email'], #login_Layer",
}

HEALTH_CHECK_TIMEOUT_MS = 5000

# Names skipped when migrating a Chromium profile: process locks plus the large,
# regenerable cache directories (we only need cookies/localStorage/login data).
_PROFILE_COPY_IGNORE = (
    "SingletonLock", "SingletonCookie", "SingletonSocket", "lockfile",
    "Crashpad", "Safe Browsing", "segmentation_platform",
    "GraphiteDawnCache", "GrShaderCache", "ShaderCache", "DawnCache", "DawnGraphiteCache",
    "GPUCache", "Cache", "Code Cache", "component_crx_cache", "extensions_crx_cache",
)


# --------------------------------------------------------------------------- #
# Session directory preparation + one-time legacy migration                    #
# --------------------------------------------------------------------------- #
def _dir_has_content(path: Path) -> bool:
    try:
        return path.exists() and any(path.iterdir())
    except Exception:
        return False


def prepare_platform_session(platform: str) -> Path:
    """
    Ensure the per-platform persistent profile dir exists and return it.

    On first use, if the new per-platform dir is empty but a legacy shared
    Playwright profile exists with content, copy it in so the developer's
    existing LinkedIn/Naukri login carries over (login-once requirement).
    """
    profile_dir = platform_profile_dir(platform)
    profile_dir.mkdir(parents=True, exist_ok=True)

    marker = profile_dir / ".migrated"
    if marker.exists() or _dir_has_content(profile_dir.parent / platform / "Default"):
        return profile_dir

    legacy = settings.playwright_profile_dir
    if _dir_has_content(legacy) and not _dir_has_content(profile_dir):
        try:
            shutil.copytree(
                legacy,
                profile_dir,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns(*_PROFILE_COPY_IGNORE),
            )
            logger.info(
                "Migrated legacy session profile into per-platform dir for %s (%s -> %s)",
                platform, legacy, profile_dir,
            )
        except Exception as exc:  # pragma: no cover - best effort
            logger.warning("Legacy profile migration for %s failed: %s", platform, exc)

    try:
        marker.write_text("ok", encoding="utf-8")
    except Exception:
        pass
    return profile_dir


def clone_session_to_temp(platform: str) -> Path | None:
    """Copy the platform's logged-in profile into a throwaway temp dir.

    The application executor launches on this COPY so it never locks (or is
    blocked by) the canonical ./sessions/<platform> profile that scrapers/login
    use — fixing the recurring 'Target page, context or browser has been closed'
    (locked user_data_dir) failures. Cookies/localStorage are copied, so the temp
    profile is still logged in. Caches + lock files are skipped. Returns the temp
    path, or None if the copy failed (caller falls back to the canonical dir).
    """
    canonical = prepare_platform_session(platform)
    try:
        temp_dir = Path(tempfile.mkdtemp(prefix=f"apply_{platform}_"))
        shutil.copytree(
            canonical, temp_dir,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(*_PROFILE_COPY_IGNORE),
        )
        return temp_dir
    except Exception as exc:
        logger.warning("Could not clone %s session to temp (%s); using canonical dir.", platform, exc)
        return None


# --------------------------------------------------------------------------- #
# DB event recording + dashboard helpers                                       #
# --------------------------------------------------------------------------- #
def record_session_event(platform: str, status: str, detail: str = "") -> None:
    """Persist a timestamped session event for the dashboard + audit trail."""
    try:
        from .db import get_session
        from .models import SessionEvent

        with get_session() as session:
            session.add(SessionEvent(platform=platform, status=status, detail=detail[:2000]))
    except Exception as exc:  # pragma: no cover - never let logging break a run
        logger.debug("Could not record session event (%s/%s): %s", platform, status, exc)


def alert_message(platform: str) -> str:
    """The exact actionable message surfaced to console + dashboard."""
    name = "LinkedIn" if platform == "linkedin" else "Naukri" if platform == "naukri" else platform
    return f"{name} session expired — run python login_setup.py --platform {platform} to refresh"


def get_latest_session_status() -> dict:
    """Return the most recent event per platform for the dashboard alert banner."""
    out: dict = {}
    try:
        from sqlalchemy import select

        from .db import get_session
        from .models import SessionEvent

        with get_session() as session:
            for platform in ("linkedin", "naukri"):
                row = session.scalars(
                    select(SessionEvent)
                    .where(SessionEvent.platform == platform)
                    .order_by(SessionEvent.created_at.desc())
                ).first()
                if row:
                    out[platform] = {
                        "status": row.status,
                        "detail": row.detail,
                        "at": row.created_at.isoformat() if row.created_at else None,
                    }
    except Exception as exc:  # pragma: no cover
        logger.debug("get_latest_session_status failed: %s", exc)
    return out


# --------------------------------------------------------------------------- #
# Health check                                                                 #
# --------------------------------------------------------------------------- #
async def check_session_health(context: BrowserContext, platform: str) -> bool:
    """
    Navigate to the platform's authenticated landing page and decide whether we
    are logged in. Completes within ~5 seconds. Returns True when authenticated.
    """
    url = HEALTH_CHECK_URLS.get(platform)
    if not url:
        return True  # unknown platform: don't block

    page = context.pages[0] if context.pages else await context.new_page()
    try:
        try:
            await page.goto(url, timeout=HEALTH_CHECK_TIMEOUT_MS, wait_until="domcontentloaded")
        except Exception as exc:
            # Timed out / network blip — treat as inconclusive but log; fall through
            # to DOM/URL inspection of whatever rendered.
            logger.debug("Health check goto for %s slow/failed: %s", platform, exc)

        final_url = (page.url or "").lower()

        # 1) Bounced to a login wall → expired.
        if any(marker in final_url for marker in _LOGIN_WALL_MARKERS.get(platform, ())):
            return False

        # 2) Explicit login form visible → expired.
        try:
            login_loc = page.locator(_LOGIN_SELECTORS.get(platform, "input#username")).first
            if await login_loc.count() > 0 and await login_loc.is_visible():
                return False
        except Exception:
            pass

        # 3) Authenticated DOM markers present → healthy.
        try:
            authed_loc = page.locator(_AUTHED_SELECTORS.get(platform, "body")).first
            if await authed_loc.count() > 0:
                return True
        except Exception:
            pass

        # 4) Stayed on the target URL without a login wall → assume healthy.
        target_path = url.split("//", 1)[-1].split("/", 1)[-1].lower()
        return target_path in final_url
    except Exception as exc:  # pragma: no cover
        logger.warning("Health check error for %s: %s", platform, exc)
        return False


# --------------------------------------------------------------------------- #
# Headless re-login (best effort, used only when credentials are configured)   #
# --------------------------------------------------------------------------- #
async def attempt_headless_relogin(context: BrowserContext, platform: str) -> bool:
    """
    Attempt an automatic credential login using .env values. Returns True only
    if a follow-up health check confirms an authenticated session. Best-effort:
    CAPTCHA / 2FA / wrong credentials simply yield False.
    """
    email, password = platform_credentials(platform)
    if not email or not password:
        logger.info("No %s credentials in .env; skipping automatic re-login.", platform)
        return False

    page = context.pages[0] if context.pages else await context.new_page()
    try:
        if platform == "linkedin":
            await page.goto("https://www.linkedin.com/login", timeout=20000, wait_until="domcontentloaded")
            await page.fill("input#username", email, timeout=8000)
            await page.fill("input#password", password, timeout=8000)
            await page.click("button[type='submit']", timeout=8000)
        elif platform == "naukri":
            await page.goto("https://www.naukri.com/nlogin/login", timeout=20000, wait_until="domcontentloaded")
            await page.fill("input#usernameField", email, timeout=8000)
            await page.fill("input#passwordField", password, timeout=8000)
            await page.click("button[type='submit']", timeout=8000)
        else:
            return False

        await page.wait_for_timeout(4000)
    except Exception as exc:
        logger.warning("Headless re-login for %s failed during form submission: %s", platform, exc)
        return False

    healthy = await check_session_health(context, platform)
    if healthy:
        logger.info("Automatic headless re-login for %s succeeded.", platform)
    else:
        logger.warning("Automatic headless re-login for %s did not establish a session (CAPTCHA/2FA?).", platform)
    return healthy


# --------------------------------------------------------------------------- #
# Public orchestration entry point                                             #
# --------------------------------------------------------------------------- #
async def ensure_authenticated(context: BrowserContext, platform: str) -> tuple[bool, str]:
    """
    Verify the platform session is healthy; if not, try a headless re-login when
    credentials exist. Records the outcome and returns (is_healthy, detail).

    The returned detail is the actionable alert string when the session could
    not be recovered, otherwise a short status note.
    """
    healthy = await check_session_health(context, platform)
    if healthy:
        record_session_event(platform, "HEALTHY", "Session valid at scrape/apply time.")
        return True, "session healthy"

    logger.warning("%s session appears EXPIRED.", platform)

    # Try automatic recovery only when credentials are present.
    email, _ = platform_credentials(platform)
    if email:
        recovered = await attempt_headless_relogin(context, platform)
        if recovered:
            record_session_event(platform, "REAUTHENTICATED", "Automatic headless re-login succeeded.")
            return True, "session re-authenticated"

    msg = alert_message(platform)
    record_session_event(platform, "EXPIRED", msg)
    logger.error("%s", msg)
    return False, msg
