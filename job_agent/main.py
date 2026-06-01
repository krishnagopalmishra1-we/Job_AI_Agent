from __future__ import annotations

import asyncio
import logging

from .log_config import configure_logging
from .orchestrator import discover_jobs


def main() -> None:
    """`job-agent` console entrypoint: run one discovery (scrape + score) pass.

    Fixes a broken import of the non-existent `run_pipeline`. Application
    submission stays behind the human approval gate in the web dashboard
    (run `python web.py`).
    """
    configure_logging()
    count = asyncio.run(discover_jobs())
    logging.getLogger("job_agent").info("Discovery finished. %d new jobs queued for review.", count)


if __name__ == "__main__":
    main()
