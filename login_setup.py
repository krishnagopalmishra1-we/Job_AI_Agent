import asyncio
from playwright.async_api import async_playwright
from job_agent.config import settings

async def main():
    print("---------------------------------------------------------")
    print("🤖 JOB AGENT LOGIN SETUP")
    print("Opening a browser window for you...")
    print("Please log in to LinkedIn AND Naukri.")
    print("When you are done, close the browser window.")
    print("---------------------------------------------------------")
    
    settings.playwright_profile_dir.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            user_data_dir=str(settings.playwright_profile_dir),
            headless=False, # We explicitly want you to see this
        )
        
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto("https://www.linkedin.com/login")
        
        page2 = await context.new_page()
        await page2.goto("https://www.naukri.com/nlogin/login")
        
        # Keep process alive until all pages are closed by the user
        while context.pages:
            await asyncio.sleep(1)
            
    print("Session saved! You can now run the job agent normally.")

if __name__ == "__main__":
    asyncio.run(main())
