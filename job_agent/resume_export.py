from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from docx import Document
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from .config import settings

logger = logging.getLogger(__name__)


def _company_slug(company: str) -> str:
    base = "".join(ch if ch.isalnum() else "_" for ch in (company or "").strip().lower())
    base = "_".join(part for part in base.split("_") if part)
    return (base or "company")[:60]


def save_tailored_resume_files(
    job_id: int,
    company: str,
    tailored_resume: str,
    original_resume: str = "",
    low_confidence: bool = False,
) -> dict:
    """
    Persist a job-specific tailored resume to ./resumes/ (Bug 2).

    Writes ``tailored_{job_id}_{company_slug}.txt`` (always) and a ``.docx``
    sibling when python-docx is available. When the AI output was flagged
    low-confidence, also writes ``..._ORIGINAL.txt`` so the developer can
    compare. Returns a dict with the written paths (as strings).
    """
    text = (tailored_resume or "").strip()
    out: dict = {"txt": "", "docx": "", "original": ""}
    if not text:
        logger.warning("save_tailored_resume_files: no tailored text for job %s", job_id)
        return out

    settings.resumes_dir.mkdir(parents=True, exist_ok=True)
    base = f"tailored_{job_id}_{_company_slug(company)}"
    txt_path = settings.resumes_dir / f"{base}.txt"
    docx_path = settings.resumes_dir / f"{base}.docx"

    try:
        txt_path.write_text(text, encoding="utf-8")
        out["txt"] = str(txt_path)
    except Exception as exc:
        logger.error("Failed to write tailored resume txt for job %s: %s", job_id, exc)

    try:
        _render_text_docx(docx_path, text)
        out["docx"] = str(docx_path)
    except Exception as exc:
        logger.warning("Failed to write tailored resume docx for job %s: %s", job_id, exc)

    if low_confidence and (original_resume or "").strip():
        try:
            original_path = settings.resumes_dir / f"{base}_ORIGINAL.txt"
            original_path.write_text(original_resume.strip(), encoding="utf-8")
            out["original"] = str(original_path)
            logger.warning(
                "Saved ORIGINAL resume alongside low-confidence tailored output: %s",
                original_path.name,
            )
        except Exception as exc:
            logger.warning("Failed to write ORIGINAL resume copy for job %s: %s", job_id, exc)

    return out


def build_upload_resume_files(base_name: str, tailored_resume: str) -> list[Path]:
    """Build both PDF and DOCX resume artifacts for upload fallback."""
    text = (tailored_resume or "").strip()
    if not text:
        logger.warning("No tailored resume text available; cannot build upload files")
        return []

    safe_base = _safe_base_name(base_name)
    temp_dir = Path(tempfile.mkdtemp(prefix="job_agent_resume_"))
    pdf_path = temp_dir / f"{safe_base}.pdf"
    docx_path = temp_dir / f"{safe_base}.docx"

    out: list[Path] = []
    try:
        _render_text_pdf(pdf_path, text)
        out.append(pdf_path)
    except Exception as exc:
        logger.error("PDF generation failed: %s", exc)

    try:
        _render_text_docx(docx_path, text)
        out.append(docx_path)
    except Exception as exc:
        logger.error("DOCX generation failed: %s", exc)

    if out:
        logger.info("Generated upload artifacts: %s", ", ".join(p.name for p in out))
    return out

def _safe_base_name(base_name: str) -> str:
    stem = (base_name or "Krishna_Mishra_Resume").strip()
    stem = stem.rsplit(".", 1)[0]
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in stem)
    return safe or "Krishna_Mishra_Resume"


def _render_text_pdf(path: Path, text: str) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    width, height = A4

    left = 48
    right = width - 48
    top = height - 54
    bottom = 54
    line_height = 14

    y = top
    for raw_line in text.splitlines():
        chunks = _wrap_line(raw_line, max_chars=95)
        if not chunks:
            chunks = [""]
        for line in chunks:
            if y < bottom:
                c.showPage()
                y = top
            c.drawString(left, y, line)
            y -= line_height

    c.save()


def _render_text_docx(path: Path, text: str) -> None:
    doc = Document()
    for line in text.splitlines():
        doc.add_paragraph(line)
    doc.save(str(path))


def _wrap_line(line: str, max_chars: int) -> list[str]:
    words = line.split()
    if not words:
        return [""]

    wrapped: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if len(candidate) <= max_chars:
            current = candidate
        else:
            wrapped.append(current)
            current = word
    wrapped.append(current)
    return wrapped
