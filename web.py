import sys
import asyncio
import uvicorn

if __name__ == "__main__":
    if sys.platform == 'win32':
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    from job_agent.log_config import configure_logging
    configure_logging()    
    print("Starting Job Agent Web Server with native Windows Playwright threading on Port 8001...")
    uvicorn.run("job_agent.server:app", host="127.0.0.1", port=8001)
