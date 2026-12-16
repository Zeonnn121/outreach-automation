from dataclasses import dataclass
from pathlib import Path
import re
from typing import Dict, List, Optional
import json
import os
import requests
from dotenv import load_dotenv
import time
import subprocess
from docx2pdf import convert as docx2pdf_convert
from lock_util import word_com_lock
load_dotenv()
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

def _find_soffice() -> Optional[str]:
    from_path = shutil.which("soffice")
    if from_path:
        return from_path
    for path in (
        Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
        Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
    ):
        if path.is_file():
            return str(path)
    return None


def _convert_with_libreoffice(docx_path: Path, pdf_path: Path) -> Path:
    soffice = _find_soffice()
    if not soffice:
        raise RuntimeError("LibreOffice (soffice.exe) not found.")

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_docx = Path(tmp_dir) / "input.docx"
        tmp_pdf = Path(tmp_dir) / "input.pdf"
        shutil.copy2(docx_path, tmp_docx)

        result = subprocess.run(
            [
                soffice,
                "--headless",
                "--nologo",
                "--nofirststartwizard",
                "--convert-to",
                "pdf",
                "--outdir",
                tmp_dir,
                str(tmp_docx),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if result.returncode != 0 or not tmp_pdf.is_file() or tmp_pdf.stat().st_size == 0:
            raise RuntimeError(
                f"LibreOffice failed (code {result.returncode}): "
                f"{result.stderr.strip() or result.stdout.strip()}"
            )
        shutil.copy2(tmp_pdf, pdf_path)
        return pdf_path


def convert_docx_to_pdf(
    docx_path: Path,
    pdf_path: Optional[Path] = None,
    max_retries: int = 2,
) -> Path:
    docx_path = Path(docx_path).resolve()
    if not docx_path.is_file():
        raise FileNotFoundError(f"DOCX not found: {docx_path}")

    pdf_path = docx_path.with_suffix(".pdf") if pdf_path is None else Path(pdf_path).resolve()
    pdf_path.parent.mkdir(parents=True, exist_ok=True)

    preferred = os.getenv("PDF_CONVERTER", "auto").strip().lower()
    last_error: Optional[Exception] = None

    with word_com_lock():
        if preferred != "libreoffice":
            for attempt in range(1, max_retries + 1):
                co_initialized = False
                try:
                    try:
                        import pythoncom
                        pythoncom.CoInitialize()
                        co_initialized = True
                    except ImportError:
                        pass

                    with tempfile.TemporaryDirectory() as tmp_dir:
                        tmp_docx = Path(tmp_dir) / "input.docx"
                        tmp_pdf = Path(tmp_dir) / "output.pdf"
                        shutil.copy2(docx_path, tmp_docx)
                        docx2pdf_convert(str(tmp_docx), str(tmp_pdf))
                        if tmp_pdf.is_file() and tmp_pdf.stat().st_size > 0:
                            shutil.copy2(tmp_pdf, pdf_path)
                            return pdf_path
                    raise RuntimeError("docx2pdf completed but output PDF is missing or empty.")
                except Exception as exc:
                    last_error = exc
                    print(f"[WARN] Word COM attempt {attempt}/{max_retries} failed ({exc}).")
                    kill_hung_word_processes()
                    time.sleep(1.0)
                finally:
                    if co_initialized:
                        try:
                            import pythoncom
                            pythoncom.CoUninitialize()
                        except Exception:
                            pass

        return _convert_with_libreoffice(docx_path, pdf_path)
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

def convert_pdf_to_docx(pdf_path: Path, output_dir: Path = SCRATCH_DIR) -> Path:
    """Convert a PDF resume to a temporary DOCX inside scratch/ using pdf2docx."""
    output_dir.mkdir(parents=True, exist_ok=True)
    docx_path = output_dir / f"{pdf_path.stem}_converted_{int(time.time())}.docx"

    converter = Converter(str(pdf_path))
    try:
        converter.convert(str(docx_path), start=0, end=None)
    finally:
        converter.close()

    return docx_path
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

SYSTEM_PROMPT = (
    "You are an expert technical resume editor. Rewrite the candidate's existing "
    "resume content to align naturally with the provided job description.\n\n"
    "STRICT RULES:\n"
    "1. REWORD ONLY. Never invent new jobs, companies, degrees, dates, projects, "
    "metrics, or technologies the candidate does not already have or plausibly use "
    "in their existing work.\n"
    "2. Weave relevant job description keywords naturally (2 to 3 times across "
    "matching project/experience items) while preserving historical context.\n"
    "3. Keep the EXACT same number of items in every output array as in the input "
    "arrays, in the exact same order, because each item maps 1-to-1 back to a "
    "styled paragraph in the original Word document.\n"
    "4. Keep each rewritten item roughly similar in length to its original text.\n"
    "5. Return ONLY valid JSON with exact keys: "
    '"rewritten_summary", "rewritten_paragraphs", "rewritten_skills".'
)


def _strip_json_fences(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _call_gemini(prompt: str, system_prompt: str, expect_json: bool = True) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    model = os.getenv("GEMINI_MODEL", "gemini-flash-latest").strip()
    if not api_key or "YourGeminiApiKey" in api_key:
        raise ValueError("GEMINI_API_KEY is not configured")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }
    gen_config: Dict[str, object] = {"temperature": 0.3}
    if expect_json:
        gen_config["responseMimeType"] = "application/json"

    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": gen_config,
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=(15, 120))
    if not resp.ok:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
    data = resp.json()
    return data["candidates"][0]["content"]["parts"][0]["text"]
def _call_openai_compatible(
    url: str,
    api_key: str,
    model: str,
    prompt: str,
    system_prompt: str,
    expect_json: bool = True,
    extra_headers: Optional[Dict[str, str]] = None,
) -> str:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if extra_headers:
        headers.update(extra_headers)

    payload: Dict[str, object] = {
        "model": model,
        "temperature": 0.3,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
    }
    if expect_json:
        payload["response_format"] = {"type": "json_object"}

    resp = requests.post(url, headers=headers, json=payload, timeout=45)
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"]


def _call_groq(prompt: str, system_prompt: str, expect_json: bool = True) -> str:
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    model = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip()
    if not api_key or "yourGroqApiKey" in api_key:
        raise ValueError("GROQ_API_KEY is not configured")

    return _call_openai_compatible(
        url="[https://api.groq.com/openai/v1/chat/completions](https://api.groq.com/openai/v1/chat/completions)",
        api_key=api_key,
        model=model,
        prompt=prompt,
        system_prompt=system_prompt,
        expect_json=expect_json,
    )


def _call_openrouter(prompt: str, system_prompt: str, expect_json: bool = True) -> str:
    api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    model = os.getenv(
        "OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"
    ).strip()
    if not api_key or "yourOpenRouterApiKey" in api_key:
        raise ValueError("OPENROUTER_API_KEY is not configured")

    return _call_openai_compatible(
        url="[https://openrouter.ai/api/v1/chat/completions](https://openrouter.ai/api/v1/chat/completions)",
        api_key=api_key,
        model=model,
        prompt=prompt,
        system_prompt=system_prompt,
        expect_json=expect_json,
        extra_headers={
            "HTTP-Referer": "http://localhost",
            "X-Title": "C2C Outreach Automation",
        },
    )


def call_llm_with_fallback(
    prompt: str,
    system_prompt: str,
    expect_json: bool = True,
    provider_order: tuple[str, ...] = ("gemini", "groq", "openrouter"),
) -> tuple[str, str]:
    """Try configured LLM providers in order and return (provider_name, raw_response)."""
    dispatch = {
        "gemini": _call_gemini,
        "groq": _call_groq,
        "openrouter": _call_openrouter,
    }
    errors: List[str] = []

    for name in provider_order:
        fn = dispatch[name]
        try:
            text = fn(prompt, system_prompt, expect_json=expect_json)
            if text and text.strip():
                return name, text.strip()
            errors.append(f"{name}: empty response")
        except Exception as exc:
            errors.append(f"{name}: {exc}")

    raise RuntimeError("All LLM providers failed -> " + " | ".join(errors))


def _validate_tailored_json(
    raw_text: str,
    expected_counts: Dict[str, int],
) -> Dict[str, List[str]]:
    parsed = json.loads(_strip_json_fences(raw_text))
    required_keys = (
        ("rewritten_summary", "summary"),
        ("rewritten_paragraphs", "experience"),
        ("rewritten_skills", "skills"),
    )

    result: Dict[str, List[str]] = {}
    for out_key, section_key in required_keys:
        val = parsed.get(out_key)
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            raise ValueError(f"Field '{out_key}' must be a list of strings")

        expected_len = expected_counts[section_key]
        if len(val) != expected_len:
            raise ValueError(
                f"Length mismatch for '{out_key}': expected {expected_len}, got {len(val)}"
            )
        result[out_key] = val

    return result


def tailor_resume_sections(
    sections: Dict[str, List[TextSlot]],
    job_description: str,
    role: str = "",
) -> Dict[str, List[str]]:
    """Call Gemini (falling back to Groq/OpenRouter) and return validated tailored JSON."""
    payload = {
        "target_role": role,
        "job_description": job_description,
        "resume_sections": {
            "summary": [s.text for s in sections.get("summary", [])],
            "experience_paragraphs": [s.text for s in sections.get("experience", [])],
            "skills": [s.text for s in sections.get("skills", [])],
        },
        "expected_output_schema": {
            "rewritten_summary": f"list of exactly {len(sections.get('summary', []))} strings",
            "rewritten_paragraphs": f"list of exactly {len(sections.get('experience', []))} strings",
            "rewritten_skills": f"list of exactly {len(sections.get('skills', []))} strings",
        },
    }

    prompt = (
        "Tailor the resume_sections below to the job_description following all rules.\n\n"
        + json.dumps(payload, indent=2)
    )

    expected_counts = {
        "summary": len(sections.get("summary", [])),
        "experience": len(sections.get("experience", [])),
        "skills": len(sections.get("skills", [])),
    }

    errors: List[str] = []
    for provider in ("gemini", "groq", "openrouter"):
        try:
            used_provider, raw = call_llm_with_fallback(
                prompt=prompt,
                system_prompt=SYSTEM_PROMPT,
                expect_json=True,
                provider_order=(provider,),
            )
            validated = _validate_tailored_json(raw, expected_counts)
            print(f"[AI] Tailoring succeeded via {used_provider}.")
            return validated
        except Exception as exc:
            print(f"[WARN] Provider '{provider}' failed: {exc}")
            errors.append(f"{provider}: {exc}")

    raise RuntimeError("Resume tailoring failed on all providers -> " + " | ".join(errors))

def _get_paragraph_for_slot(doc: DocxDocument, slot: TextSlot) -> Paragraph:
    """Resolve a TextSlot back to its exact python-docx Paragraph object."""
    if slot.kind == "paragraph":
        return doc.paragraphs[slot.p_index]
    table = doc.tables[slot.table_index]
    cell = table.rows[slot.row_index].cells[slot.col_index]
    return cell.paragraphs[slot.p_index]


def _run_style_signature(run) -> tuple:
    """Return a hashable tuple representing a run's visual styling."""
    color_rgb = None
    if run.font.color and run.font.color.rgb:
        color_rgb = str(run.font.color.rgb)
    return (
        run.bold,
        run.italic,
        run.underline,
        run.font.name,
        run.font.size,
        color_rgb,
    )


def overwrite_paragraph_preserving_style(paragraph: Paragraph, new_text: str) -> None:
    """
    Overwrite a paragraph's text run-by-run while preserving original run formatting
    (font, size, bold/italic, underline, color) and paragraph styles.
    """
    runs = paragraph.runs
    if not runs:
        paragraph.add_run(new_text)
        return

    non_empty = [r for r in runs if r.text]
    if not non_empty:
        runs[0].text = new_text
        for r in runs[1:]:
            r.text = ""
        return

    # Case 1: All non-empty runs share the same styling -> put text in the first run
    signatures = {_run_style_signature(r) for r in non_empty}
    if len(signatures) == 1:
        non_empty[0].text = new_text
        for r in runs:
            if r is not non_empty[0]:
                r.text = ""
        return

    # Case 2: Mixed styling with a "Label: value" prefix (common in skills/project headers)
    orig_full = "".join(r.text for r in runs)
    if ":" in orig_full and ":" in new_text:
        orig_prefix_len = orig_full.index(":") + 1
        new_prefix, new_rest = new_text.split(":", 1)
        new_prefix += ":"

        # Find the first run that starts after the colon to preserve body styling
        cum_len = 0
        body_run = None
        for r in non_empty:
            if cum_len >= orig_prefix_len:
                body_run = r
                break
            cum_len += len(r.text)

        if body_run is not None and body_run is not non_empty[0]:
            non_empty[0].text = new_prefix
            body_run.text = new_rest
            for r in runs:
                if r not in (non_empty[0], body_run):
                    r.text = ""
            return

    # Case 3: General mixed-style runs -> distribute words proportionally across runs
    orig_lengths = [len(r.text) for r in non_empty]
    total_orig = sum(orig_lengths) or 1
    words = new_text.split(" ")
    total_words = len(words)

    word_cursor = 0
    for idx, r in enumerate(non_empty):
        if idx == len(non_empty) - 1:
            chunk = " ".join(words[word_cursor:])
        else:
            share = max(1, round((orig_lengths[idx] / total_orig) * total_words))
            chunk = " ".join(words[word_cursor : word_cursor + share])
            word_cursor += share
            if chunk and word_cursor < total_words:
                chunk += " "
        r.text = chunk

    for r in runs:
        if r not in non_empty:
            r.text = ""


def _clean_consecutive_blank_paragraphs(doc: DocxDocument) -> None:
    """Remove redundant consecutive blank body paragraphs to keep layout tight."""
    prev_blank = False
    for para in list(doc.paragraphs):
        is_blank = not para.text.strip()
        if is_blank and prev_blank:
            parent = para._element.getparent()
            if parent is not None:
                parent.remove(para._element)
        else:
            prev_blank = is_blank


def write_tailored_docx(
    source_docx: Path,
    sections: Dict[str, List[TextSlot]],
    tailored: Dict[str, List[str]],
    output_path: Optional[Path] = None,
) -> Path:
    """Apply tailored text back into a copy of source_docx preserving all styles."""
    doc = Document(str(source_docx))

    section_mapping = [
        ("summary", "rewritten_summary"),
        ("experience", "rewritten_paragraphs"),
        ("skills", "rewritten_skills"),
    ]

    for section_key, tailored_key in section_mapping:
        slots = sections.get(section_key, [])
        rewrites = tailored.get(tailored_key, [])
        for slot, new_text in zip(slots, rewrites):
            if new_text.strip():
                para = _get_paragraph_for_slot(doc, slot)
                overwrite_paragraph_preserving_style(para, new_text.strip())

    _clean_consecutive_blank_paragraphs(doc)

    if output_path is None:
        SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
        output_path = SCRATCH_DIR / f"{source_docx.stem}_tailored_{int(time.time())}.docx"

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path

def kill_hung_word_processes() -> None:
    """Force-close any hung Microsoft Word COM processes on Windows."""
    subprocess.run(
        ["taskkill", "/f", "/im", "winword.exe"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


def convert_docx_to_pdf(
    docx_path: Path,
    pdf_path: Optional[Path] = None,
    max_retries: int = 2,
) -> Path:
    """Convert a DOCX file to PDF via Word COM under a file mutex with retry + cleanup."""
    docx_path = Path(docx_path).resolve()
    if not docx_path.is_file():
        raise FileNotFoundError(f"DOCX not found for PDF conversion: {docx_path}")

    if pdf_path is None:
        pdf_path = docx_path.with_suffix(".pdf")
    else:
        pdf_path = Path(pdf_path).resolve()
    pdf_path.parent.mkdir(parents=True, exist_ok=True)

    last_error: Optional[Exception] = None

    with word_com_lock():
        for attempt in range(1, max_retries + 1):
            co_initialized = False
            try:
                try:
                    import pythoncom

                    pythoncom.CoInitialize()
                    co_initialized = True
                except ImportError:
                    pass

                if pdf_path.exists():
                    pdf_path.unlink(missing_ok=True)

                docx2pdf_convert(str(docx_path), str(pdf_path))

                if pdf_path.is_file() and pdf_path.stat().st_size > 0:
                    return pdf_path
                raise RuntimeError("docx2pdf completed but output PDF is missing or empty.")

            except Exception as exc:
                last_error = exc
                print(
                    f"[WARN] PDF conversion attempt {attempt}/{max_retries} failed ({exc}). "
                    "Cleaning up hung winword.exe..."
                )
                kill_hung_word_processes()
                time.sleep(1.5)
            finally:
                if co_initialized:
                    try:
                        import pythoncom

                        pythoncom.CoUninitialize()
                    except Exception:
                        pass

    raise RuntimeError(
        f"Failed to convert {docx_path.name} to PDF after {max_retries} attempts: {last_error}"
    )


def customize_resume(
    resume_path: Path,
    job_description: str,
    role: str = "",
) -> Path:
    """End-to-end resume tailoring: parse -> AI rewrite -> styled DOCX -> locked PDF."""
    docx_path, sections = parse_resume(Path(resume_path))
    tailored = tailor_resume_sections(
        sections=sections,
        job_description=job_description,
        role=role,
    )
    tailored_docx = write_tailored_docx(docx_path, sections, tailored)
    return convert_docx_to_pdf(tailored_docx)