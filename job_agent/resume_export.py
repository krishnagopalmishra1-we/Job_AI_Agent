from __future__ import annotations

import html
import logging
import re
import tempfile
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer

from .config import settings

logger = logging.getLogger(__name__)

_ACCENT = colors.HexColor("#1a3e6e")
_GREY = colors.HexColor("#555555")

# Known resume section headings (case-insensitive) used to detect headings even
# when the model doesn't emit Markdown '##'.
_SECTION_HEADINGS = {
    "professional summary", "summary", "profile", "objective", "career summary",
    "core competencies", "competencies", "skills", "technical skills", "key skills",
    "areas of expertise", "key strengths", "strengths",
    "professional experience", "experience", "work experience", "employment history",
    "employment", "certifications", "certification", "licenses & certifications",
    "education", "academic qualifications", "qualifications",
    "projects", "key projects", "achievements", "key achievements", "awards",
}

_YEAR_RE = re.compile(r"(?:19|20)\d{2}|present", re.IGNORECASE)
_BULLET_RE = re.compile(r"^[-*•▪◦]\s+")


# --------------------------------------------------------------------------- #
# Resume text -> structured items                                             #
# --------------------------------------------------------------------------- #
def _is_heading(line: str) -> bool:
    low = line.lower().strip(" :")
    if low in _SECTION_HEADINGS:
        return True
    letters = [c for c in line if c.isalpha()]
    # short, ALL-CAPS line (no lowercase) → section heading
    return bool(2 <= len(line) <= 45 and letters and line == line.upper()
                and not _BULLET_RE.match(line))


def _parse_resume(text: str) -> list[tuple[str, str]]:
    """Classify each resume line into (kind, value).

    kinds: name | contact | heading | role_title | role_meta | bullet | para
    Tolerant of both Markdown (#, ##, ###, -) and the plain structured resume
    format (ALL-CAPS headings, 'Company | Location | Dates' lines, '-' bullets).
    """
    lines = [ln.rstrip() for ln in (text or "").replace("\r", "").split("\n")]
    n = len(lines)
    items: list[tuple[str, str]] = []
    seen_heading = False
    name_done = False

    for i, raw in enumerate(lines):
        s = raw.strip()
        if not s:
            continue
        if s.startswith("```"):  # stray Markdown code fence
            continue

        # The first non-blank line is always the candidate's name (even if it is
        # ALL CAPS — must be checked before the heading detector).
        if not name_done:
            items.append(("name", s[2:].strip() if s.startswith("# ") else s))
            name_done = True
            continue

        if s.startswith("### "):
            items.append(("role_title", s[4:].strip())); continue
        if s.startswith("## ") or s.startswith("# "):
            items.append(("heading", s.lstrip("# ").strip())); seen_heading = True; continue
        if _BULLET_RE.match(s):
            items.append(("bullet", _BULLET_RE.sub("", s).strip())); continue
        if _is_heading(s):
            items.append(("heading", s.strip(" :"))); seen_heading = True; continue

        # Before the first section heading → contact / subtitle lines.
        if not seen_heading:
            items.append(("contact", s)); continue

        # 'Company | Location | Month Year - Month Year' style line.
        if "|" in s and _YEAR_RE.search(s):
            items.append(("role_meta", s)); continue

        # A line whose next non-blank line is role_meta is a role/job title.
        nxt = ""
        for j in range(i + 1, n):
            if lines[j].strip():
                nxt = lines[j].strip(); break
        if "|" in nxt and _YEAR_RE.search(nxt):
            items.append(("role_title", s)); continue

        items.append(("para", s))
    return items


def _inline_pdf(s: str) -> str:
    """Escape for reportlab + convert **bold** to <b>."""
    out = html.escape(s, quote=False)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)


def _add_docx_runs(paragraph, text: str) -> None:
    """Add text to a docx paragraph, honoring **bold** spans."""
    for part in re.split(r"(\*\*.+?\*\*)", text):
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            paragraph.add_run(part[2:-2]).bold = True
        elif part:
            paragraph.add_run(part)


# --------------------------------------------------------------------------- #
# Renderers                                                                   #
# --------------------------------------------------------------------------- #
def _render_formatted_pdf(path: Path, text: str) -> None:
    doc = SimpleDocTemplate(
        str(path), pagesize=A4,
        leftMargin=16 * mm, rightMargin=16 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
        title="Resume",
    )
    name_s = ParagraphStyle("name", fontName="Helvetica-Bold", fontSize=18,
                            alignment=TA_CENTER, spaceAfter=2, textColor=colors.HexColor("#1a1a1a"))
    contact_s = ParagraphStyle("contact", fontName="Helvetica", fontSize=9.5,
                               alignment=TA_CENTER, textColor=_GREY, leading=13, spaceAfter=1)
    heading_s = ParagraphStyle("heading", fontName="Helvetica-Bold", fontSize=11.5,
                               textColor=_ACCENT, spaceBefore=11, spaceAfter=2)
    role_s = ParagraphStyle("role", fontName="Helvetica-Bold", fontSize=10.5, spaceBefore=6, spaceAfter=0)
    meta_s = ParagraphStyle("meta", fontName="Helvetica-Oblique", fontSize=9.5,
                            textColor=_GREY, spaceAfter=2)
    bullet_s = ParagraphStyle("bullet", fontName="Helvetica", fontSize=10, leading=13,
                              leftIndent=14, bulletIndent=3, spaceAfter=2)
    para_s = ParagraphStyle("para", fontName="Helvetica", fontSize=10, leading=13, spaceAfter=3)

    flow = []
    for kind, val in _parse_resume(text):
        v = _inline_pdf(val)
        if kind == "name":
            flow.append(Paragraph(v, name_s))
        elif kind == "contact":
            flow.append(Paragraph(v, contact_s))
        elif kind == "heading":
            flow.append(Paragraph(v.upper(), heading_s))
            flow.append(HRFlowable(width="100%", thickness=0.6, color=_ACCENT, spaceBefore=1, spaceAfter=4))
        elif kind == "role_title":
            flow.append(Paragraph(v, role_s))
        elif kind == "role_meta":
            flow.append(Paragraph(v, meta_s))
        elif kind == "bullet":
            flow.append(Paragraph(v, bullet_s, bulletText="•"))
        else:
            flow.append(Paragraph(v, para_s))
    if not flow:
        flow.append(Spacer(1, 1))
    doc.build(flow)


def _render_formatted_docx(path: Path, text: str) -> None:
    doc = Document()
    for section in doc.sections:
        section.top_margin = section.bottom_margin = Inches(0.55)
        section.left_margin = section.right_margin = Inches(0.7)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)

    for kind, val in _parse_resume(text):
        if kind == "name":
            p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(val); r.bold = True; r.font.size = Pt(18)
        elif kind == "contact":
            p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_after = Pt(2)
            r = p.add_run(val); r.font.size = Pt(9.5); r.font.color.rgb = RGBColor(0x55, 0x55, 0x55)
        elif kind == "heading":
            p = doc.add_paragraph(); p.paragraph_format.space_before = Pt(10); p.paragraph_format.space_after = Pt(2)
            r = p.add_run(val.upper()); r.bold = True; r.font.size = Pt(12); r.font.color.rgb = RGBColor(0x1a, 0x3e, 0x6e)
        elif kind == "role_title":
            p = doc.add_paragraph(); p.paragraph_format.space_before = Pt(6)
            r = p.add_run(val); r.bold = True; r.font.size = Pt(10.5)
        elif kind == "role_meta":
            p = doc.add_paragraph(); r = p.add_run(val); r.italic = True
            r.font.size = Pt(9.5); r.font.color.rgb = RGBColor(0x55, 0x55, 0x55)
        elif kind == "bullet":
            p = doc.add_paragraph(style="List Bullet"); _add_docx_runs(p, val)
        else:
            p = doc.add_paragraph(); _add_docx_runs(p, val)
    doc.save(str(path))


# --------------------------------------------------------------------------- #
# Public API (unchanged signatures)                                           #
# --------------------------------------------------------------------------- #
def _company_slug(company: str) -> str:
    base = "".join(ch if ch.isalnum() else "_" for ch in (company or "").strip().lower())
    base = "_".join(part for part in base.split("_") if part)
    return (base or "company")[:60]


def _safe_base_name(base_name: str) -> str:
    stem = (base_name or "Candidate_Resume").strip().rsplit(".", 1)[0]
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in stem)
    return safe or "Candidate_Resume"


def save_tailored_resume_files(
    job_id: int,
    company: str,
    tailored_resume: str,
    original_resume: str = "",
    low_confidence: bool = False,
) -> dict:
    """Persist a job-specific tailored resume to ./resumes/ (Bug 2)."""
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
        _render_formatted_docx(docx_path, text)
        out["docx"] = str(docx_path)
    except Exception as exc:
        logger.warning("Failed to write tailored resume docx for job %s: %s", job_id, exc)

    if low_confidence and (original_resume or "").strip():
        try:
            original_path = settings.resumes_dir / f"{base}_ORIGINAL.txt"
            original_path.write_text(original_resume.strip(), encoding="utf-8")
            out["original"] = str(original_path)
            logger.warning("Saved ORIGINAL resume alongside low-confidence output: %s", original_path.name)
        except Exception as exc:
            logger.warning("Failed to write ORIGINAL resume copy for job %s: %s", job_id, exc)

    return out


def build_upload_resume_files(base_name: str, tailored_resume: str) -> list[Path]:
    """Build formatted PDF + DOCX resume artifacts for upload/download."""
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
        _render_formatted_pdf(pdf_path, text)
        out.append(pdf_path)
    except Exception as exc:
        logger.error("PDF generation failed: %s", exc)
    try:
        _render_formatted_docx(docx_path, text)
        out.append(docx_path)
    except Exception as exc:
        logger.error("DOCX generation failed: %s", exc)

    if out:
        logger.info("Generated upload artifacts: %s", ", ".join(p.name for p in out))
    return out
