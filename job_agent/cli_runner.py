import sys
import asyncio

if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

if __name__ == "__main__":
    if len(sys.argv) > 1:
        if sys.argv[1] == "discover":
            from job_agent.orchestrator import discover_jobs
            asyncio.run(discover_jobs())
        elif sys.argv[1] == "execute":
            from job_agent.orchestrator import execute_application
            job_id = int(sys.argv[2])
            message = sys.argv[3] if len(sys.argv) > 3 else ""
            result = asyncio.run(execute_application(job_id, message))
            sys.exit(0 if result.get("ok") else 1)
