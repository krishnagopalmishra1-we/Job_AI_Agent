import argparse
import asyncio
import sys

from playwright.async_api import async_playwright

from job_agent.config import settings
from job_agent.session_manager import prepare_platform_session
from job_agent.stealth import apply_stealth, stable_fingerprint

LOGIN_URLS = {
    "linkedin": "https://www.linkedin.com/login",
    "naukri": "https://www.naukri.com/nlogin/login",
}


async def login_platform(platform: str) -> None:
    """Open a visible browser on the platform's dedicated session profile so the
    developer can log in once. Cookies persist in ./sessions/<platform>/."""
    url = LOGIN_URLS[platform]
    profile_dir = prepare_platform_session(platform)

    print("---------------------------------------------------------")
    print(f"🤖 JOB AGENT LOGIN SETUP — {platform.upper()}")
    print(f"Opening a browser window for {platform}...")
    print(f"Session profile: {profile_dir}")
    print("Log in, then CLOSE the browser window when you're done.")
    print("---------------------------------------------------------")

    # Use the SAME stable fingerprint the scrapers/executor will use, so the
    # login cookie is bound to a consistent device (prevents re-verification).
    fp = stable_fingerprint(platform)
    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=False,  # explicitly visible so the user can log in
            user_agent=fp["user_agent"],
            viewport=fp["viewport"],
            locale="en-US",
            timezone_id="Asia/Kolkata",
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        await apply_stealth(context)
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(url)

        # Keep process alive until the user closes the window.
        while context.pages:
            await asyncio.sleep(1)

    print(f"✅ {platform.capitalize()} session saved to {profile_dir}")


async def main(platforms: list[str]) -> None:
    for platform in platforms:
        await login_platform(platform)
    print("All requested sessions saved. You can now run the job agent normally.")


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

    parser = argparse.ArgumentParser(description="Set up persistent login sessions for the job agent.")
    parser.add_argument(
        "--platform",
        choices=["linkedin", "naukri", "all"],
        default="all",
        help="Which platform session to refresh (default: all).",
    )
    args = parser.parse_args()

    selected = ["linkedin", "naukri"] if args.platform == "all" else [args.platform]
    asyncio.run(main(selected))
