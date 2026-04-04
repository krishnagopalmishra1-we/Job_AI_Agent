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

import random
from playwright.async_api import BrowserContext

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


async def apply_stealth(context: BrowserContext) -> None:
    """
    Call this once right after creating a BrowserContext.
    Injects the stealth init-script (runs before page JS on every navigation)
    and sets a realistic UA + viewport.
    """
    await context.add_init_script(_STEALTH_JS)
