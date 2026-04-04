from __future__ import annotations

from dataclasses import dataclass

from .schemas import ScoredJob


@dataclass
class ResumeModule:
    heading: str
    content: str


class ResumeEngine:
    def __init__(self, base_modules: list[ResumeModule]) -> None:
        self.base_modules = base_modules

    def render_tailored_resume(self, job: ScoredJob) -> str:
        parts: list[str] = []
        for module in self.base_modules:
            parts.append(f"{module.heading}\n{module.content.strip()}\n")
        parts.append("Target Role Alignment")
        parts.append(job.requirements[:1200])
        parts.append("\nATS Keywords")
        parts.append(", ".join(_top_keywords(job.description)))
        return "\n".join(parts)


def _top_keywords(description: str) -> list[str]:
    words = [w.lower().strip(".,:;()[]") for w in description.split() if len(w) > 4]
    freq: dict[str, int] = {}
    for word in words:
        if word.isalpha():
            freq[word] = freq.get(word, 0) + 1
    sorted_words = sorted(freq.items(), key=lambda item: item[1], reverse=True)
    return [word for word, _ in sorted_words[:20]]
