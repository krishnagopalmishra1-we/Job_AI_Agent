from __future__ import annotations

"""
Browser stealth utilities.

Patches the Playwright browser context so that automation-detection heuristics
used by LinkedIn, Naukri, and most modern JS fingerprinters cannot distinguish
the session from a real Chrome user:

  - navigator.webdriver      → undefined
  - window.chrome            → plausible Chrome runtime object
  - Permissions API          → mirrors real notification permission state
  - navigator.plugins        → non-empty PluginArray (5 entries)
  - navigator.languages      → ['en-US', 'en']
  - User-Agent               → current-ish real Chrome string
  - Viewport                 → randomised from common desktop sizes
"""

import json
import logging
import random
from pathlib import Path

from playwright.async_api import BrowserContext

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Stealth init script – injected into EVERY page before any JS runs
# ---------------------------------------------------------------------------
_STEALTH_JS = """
// 1. Mask navigator.webdriver
Object.defineProperty(navigator, 'webdriver', {
    get: () => undefined,
    configurable: true,
});

// 2. Inject window.chrome (absent in headless / Playwright by default)
if (!window.chrome) {
    window.chrome = {
        app: { isInstalled: false, InstallState: {}, RunningState: {} },
        csi: function() {},
        loadTimes: function() {},
        runtime: {
            OnInstalledReason: {},
            OnRestartRequiredReason: {},
            PlatformArch: {},
            PlatformOs: {},
            RequestUpdateCheckStatus: {},
        },
    };
}

// 3. Fix Permissions API so it doesn't reveal automation
(function() {
    const originalQuery = window.navigator.permissions.query.bind(navigator.permissions);
    window.navigator.permissions.__proto__.query = function(parameters) {
        if (parameters.name === 'notifications') {
            return Promise.resolve({ state: Notification.permission || 'default', onchange: null });
        }
        return originalQuery(parameters);
    };
})();

// 4. Make navigator.plugins non-empty (headless Chrome has 0 plugins)
Object.defineProperty(navigator, 'plugins', {
    get: function() {
        const fakePlugins = [
            { name: 'Chrome PDF Plugin',         filename: 'internal-pdf-viewer', description: 'Portable Document Format' },
            { name: 'Chrome PDF Viewer',          filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai', description: '' },
            { name: 'Native Client',              filename: 'internal-nacl-plugin', description: '' },
            { name: 'Widevine Content Decryption Module', filename: 'widevinecdmadapter.dll', description: 'Enables Widevine licenses for playback of HTML audio/video content.' },
            { name: 'Microsoft Edge PDF Viewer', filename: 'pdf.dll', description: '' },
        ];
        fakePlugins.__proto__ = PluginArray.prototype;
        return fakePlugins;
    },
    configurable: true,
});

// 5. Set realistic languages
Object.defineProperty(navigator, 'languages', {
    get: () => ['en-US', 'en'],
    configurable: true,
});

// 6. Prevent iframe contentWindow.navigator.webdriver leak
const origIframe = HTMLIFrameElement.prototype.__lookupGetter__('contentWindow');
if (origIframe) {
    Object.defineProperty(HTMLIFrameElement.prototype, 'contentWindow', {
        get: function() {
            const win = origIframe.call(this);
            if (!win) return win;
            try {
                Object.defineProperty(win.navigator, 'webdriver', { get: () => undefined, configurable: true });
            } catch(_) {}
            return win;
        },
    });
}
"""

# ---------------------------------------------------------------------------
# Realistic Chrome user-agents (rotate per session)
# ---------------------------------------------------------------------------
_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
]

# ---------------------------------------------------------------------------
# Common desktop viewport sizes
# ---------------------------------------------------------------------------
_VIEWPORTS = [
    {"width": 1366, "height": 768},
    {"width": 1440, "height": 900},
    {"width": 1536, "height": 864},
    {"width": 1920, "height": 1080},
    {"width": 1280, "height": 800},
]


def random_user_agent() -> str:
    return random.choice(_USER_AGENTS)


def random_viewport() -> dict:
    return random.choice(_VIEWPORTS)


def stable_fingerprint(platform: str) -> dict:
    """Return a STABLE {user_agent, viewport} for this platform's login session.

    The saved login cookie must always travel with the same "device", otherwise
    LinkedIn/Naukri see the session token jumping between browsers/screen sizes
    and trigger a "new sign-in, verify it's you" checkpoint that logs us out.

    The fingerprint is generated once and persisted in the session profile dir,
    then reused by login_setup, the scrapers, and the executor — so login and
    every subsequent run present an identical, consistent device.
    """
    from .config import platform_profile_dir  # local import avoids any import cycle

    profile_dir = platform_profile_dir(platform)
    try:
        profile_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    fp_path = profile_dir / "fingerprint.json"

    if fp_path.exists():
        try:
            data = json.loads(fp_path.read_text(encoding="utf-8"))
            if data.get("user_agent") and isinstance(data.get("viewport"), dict):
                return data
        except Exception as exc:
            logger.debug("Could not read fingerprint for %s: %s", platform, exc)

    data = {"user_agent": random.choice(_USER_AGENTS), "viewport": random.choice(_VIEWPORTS)}
    try:
        fp_path.write_text(json.dumps(data), encoding="utf-8")
        logger.info("Generated stable browser fingerprint for %s session.", platform)
    except Exception as exc:
        logger.debug("Could not persist fingerprint for %s: %s", platform, exc)
    return data


async def apply_stealth(context: BrowserContext) -> None:
    """
    Call this once right after creating a BrowserContext.
    Injects the stealth init-script (runs before page JS on every navigation)
    and sets a realistic UA + viewport.
    """
    await context.add_init_script(_STEALTH_JS)
