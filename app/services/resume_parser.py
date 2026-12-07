import re
from pathlib import Path
from zipfile import BadZipFile

import pymupdf
from docx import Document
from docx.opc.exceptions import PackageNotFoundError

SKILLS = {
    "python", "java", "javascript", "typescript", "sql", "mysql", "flask", "django",
    "react", "html", "css", "node.js", "machine learning", "scikit-learn", "tensorflow",
    "keras", "nlp", "aws", "docker", "git", "c++", "c#", "pandas", "data analysis",
}


def extract_text(path):
    suffix = Path(path).suffix.lower()
    if suffix == ".pdf":
        try:
            with pymupdf.open(path) as document:
                return "\n".join(page.get_text() for page in document)
        except (pymupdf.FileDataError, RuntimeError) as exc:
            raise ValueError("The PDF file is invalid or could not be opened.") from exc
    if suffix == ".docx":
        try:
            document = Document(path)
            return "\n".join(paragraph.text for paragraph in document.paragraphs)
        except (PackageNotFoundError, BadZipFile) as exc:
            raise ValueError("The DOCX file is invalid or could not be opened.") from exc
    raise ValueError("Only PDF and DOCX resumes are supported.")


def parse_resume(path):
    text = extract_text(path)
    if not text.strip():
        raise ValueError("No readable text was found. Scanned PDFs need OCR before upload.")
    email = re.search(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", text, re.I)
    phone = re.search(r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?(?:\(?\d{2,4}\)?[\s.-]?)?\d{3,5}[\s.-]?\d{4}(?!\w)", text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    found_skills = sorted(skill for skill in SKILLS if re.search(rf"(?<!\w){re.escape(skill)}(?!\w)", text, re.I))
    return {
        "text": text[:50000],
        "name": lines[0][:120] if lines else "",
        "email": email.group(0) if email else "",
        "phone": phone.group(0) if phone else "",
        "skills": ", ".join(found_skills),
        "education": _section(text, "education"),
        "projects": _section(text, "projects"),
        "experience": _section(text, "experience"),
    }


def _section(text, header):
    pattern = re.compile(
        rf"(?im)^\s*{header}\s*:?\s*$([\s\S]*?)(?=^\s*(?:education|experience|work experience|projects|skills|certifications|summary)\s*:?\s*$|\Z)"
    )
    match = pattern.search(text)
    return match.group(1).strip()[:4000] if match else ""
