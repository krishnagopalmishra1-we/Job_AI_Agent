from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from docx import Document
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

logger = logging.getLogger(__name__)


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
