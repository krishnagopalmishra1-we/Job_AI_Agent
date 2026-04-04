from __future__ import annotations

import asyncio

from .orchestrator import run_pipeline


def main() -> None:
    asyncio.run(run_pipeline())


if __name__ == "__main__":
    main()
