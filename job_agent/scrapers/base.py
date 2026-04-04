from __future__ import annotations

from abc import ABC, abstractmethod

from ..schemas import JobRecord


class JobScraper(ABC):
    source: str

    @abstractmethod
    async def scrape(self) -> list[JobRecord]:
        raise NotImplementedError
