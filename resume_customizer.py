from dataclasses import dataclass
from pathlib import Path
import re
from typing import Dict, List, Optional

from docx import Document
from docx.document import Document as DocxDocument
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pdf2docx import Converter

SCRATCH_DIR = Path("scratch")

SECTION_PATTERNS = {
    "summary": [
        r"^(professional\s+)?summary$",
        r"^executive\s+summary$",
        r"^career\s+summary$",
        r"^profile$",
        r"^about(\s+me)?$",
        r"^objective$",
    ],
    "experience": [
        r"^(work|professional|project)?\s*experience$",
        r"^(key\s+|academic\s+|personal\s+)?projects?$",
        r"^project\s+experience$",
        r"^employment(\s+history)?$",
        r"^internships?$",
    ],
    "skills": [
        r"^(technical\s+|core\s+|key\s+)?skills(\s*&\s*technologies)?$",
        r"^core\s+competencies$",
        r"^technologies$",
        r"^tech\s+stack$",
    ],
    "other": [
        r"^education$",
        r"^certifications?$",
        r"^awards?(\s*&\s*honors?)?$",
        r"^achievements?$",
        r"^publications?$",
        r"^languages?$",
        r"^interests?$",
        r"^references?$",
        r"^volunteer(ing)?$",
        r"^activities$",
        r"^extracurriculars?$",
    ],
}


@dataclass
class TextSlot:
    section: str
    kind: str  # "paragraph" or "table"
    p_index: int
    text: str
    table_index: Optional[int] = None
    row_index: Optional[int] = None
    col_index: Optional[int] = None


def convert_pdf_to_docx(pdf_path: Path, output_dir: Path = SCRATCH_DIR) -> Path:
    """Convert a PDF resume to a temporary DOCX inside scratch/ using pdf2docx."""
    output_dir.mkdir(parents=True, exist_ok=True)
    docx_path = output_dir / f"{pdf_path.stem}_converted.docx"

    converter = Converter(str(pdf_path))
    try:
        converter.convert(str(docx_path), start=0, end=None)
    finally:
        converter.close()

    return docx_path


def ensure_docx(resume_path: Path, scratch_dir: Path = SCRATCH_DIR) -> Path:
    """Return a DOCX path, converting from PDF if needed."""
    resume_path = Path(resume_path)
    if not resume_path.is_file():
        raise FileNotFoundError(f"Resume not found: {resume_path}")

    suffix = resume_path.suffix.lower()
    if suffix == ".docx":
        return resume_path
    if suffix == ".pdf":
        return convert_pdf_to_docx(resume_path, scratch_dir)
    raise ValueError(f"Unsupported resume format: {suffix} (expected .docx or .pdf)")


def _detect_section_heading(text: str) -> Optional[str]:
    """Return section key ('summary', 'experience', 'skills', 'other') if text is a heading."""
    cleaned = re.sub(r"[:|\-–—•]+$", "", text.strip()).strip()
    if not cleaned or len(cleaned) > 45:
        return None

    lowered = cleaned.lower()
    for section, patterns in SECTION_PATTERNS.items():
        for pattern in patterns:
            if re.match(pattern, lowered):
                return section
    return None


def _iter_document_slots(doc: DocxDocument):
    """Yield (kind, p_index, table_index, row_index, col_index, text) in document order."""
    p_counter = 0
    t_counter = 0

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            yield ("paragraph", p_counter, None, None, None, para.text.strip())
            p_counter += 1
        elif isinstance(child, CT_Tbl):
            table = Table(child, doc)
            seen_cells = set()
            for r_idx, row in enumerate(table.rows):
                for c_idx, cell in enumerate(row.cells):
                    # Skip merged cells that point to the same underlying XML element
                    if id(cell._tc) in seen_cells:
                        continue
                    seen_cells.add(id(cell._tc))
                    for cp_idx, para in enumerate(cell.paragraphs):
                        yield ("table", cp_idx, t_counter, r_idx, c_idx, para.text.strip())
            t_counter += 1


def extract_resume_sections(docx_path: Path) -> Dict[str, List[TextSlot]]:
    """Extract summary, experience/project paragraphs, and skills from a DOCX."""
    doc = Document(str(docx_path))
    sections: Dict[str, List[TextSlot]] = {
        "summary": [],
        "experience": [],
        "skills": [],
    }

    current_section: Optional[str] = None

    for kind, p_idx, t_idx, r_idx, c_idx, text in _iter_document_slots(doc):
        if not text:
            continue

        heading = _detect_section_heading(text)
        if heading is not None:
            current_section = heading if heading in sections else None
            continue

        if current_section in sections:
            sections[current_section].append(
                TextSlot(
                    section=current_section,
                    kind=kind,
                    p_index=p_idx,
                    table_index=t_idx,
                    row_index=r_idx,
                    col_index=c_idx,
                    text=text,
                )
            )

    return sections


def parse_resume(resume_path: Path) -> tuple[Path, Dict[str, List[TextSlot]]]:
    """Convert PDF->DOCX if needed and extract the three target resume sections."""
    docx_path = ensure_docx(resume_path)
    sections = extract_resume_sections(docx_path)
    return docx_path, sections