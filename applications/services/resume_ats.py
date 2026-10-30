"""Transparent, deterministic general ATS compatibility checks."""

from __future__ import annotations

import re
import os
from typing import Any
from docx import Document

from .resume_extractor import extract_resume_text


SCORING_VERSION = "ats_structure_v1"
SECTION_ALIASES = {
    "summary": ("summary", "professional summary", "profile", "career objective", "objective"),
    "experience": ("experience", "work experience", "professional experience", "employment history", "work history"),
    "education": ("education", "academic background", "education and training"),
    "skills": ("skills", "technical skills", "core competencies", "competencies", "tools and technologies"),
    "projects": ("projects", "personal projects", "selected projects"),
    "certifications": ("certifications", "certificates", "licenses"),
}
WEIGHTS = {"parsing": 25, "structure": 35, "contact": 20, "readability": 20}


def _normalise(line: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", line.casefold()).strip()


def _has_heading(lines: list[str], aliases: tuple[str, ...]) -> bool:
    for line in lines:
        normal = _normalise(line)
        if normal in aliases:
            return True
        if len(normal) < 45 and any(normal.startswith(alias + " ") for alias in aliases):
            return True
    return False


def analyze_ats_resume(resume_file: Any) -> dict[str, Any]:
    text = extract_resume_text(resume_file)
    table_count = 0
    if os.path.splitext(str(getattr(resume_file, "name", "")))[1].lower() == ".docx":
        try:
            if hasattr(resume_file, "open"):
                resume_file.open("rb")
            if hasattr(resume_file, "seek"):
                resume_file.seek(0)
            table_count = len(Document(resume_file).tables)
            if hasattr(resume_file, "seek"):
                resume_file.seek(0)
        except Exception:
            # Text extraction above has already validated the file; do not
            # let optional layout metadata prevent a usable ATS review.
            table_count = 0
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    clean_lines = [_normalise(line) for line in lines]
    email = bool(re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", text))
    phone = bool(re.search(r"(?:\+?\d[\d ().-]{7,}\d)", text))
    name_line = next((line for line in lines[:8] if "@" not in line and not re.search(r"\d{3}", line) and len(line.split()) <= 6), "")
    has_name = bool(name_line and not any(_normalise(name_line) == heading for aliases in SECTION_ALIASES.values() for heading in aliases))

    found_sections = {key: _has_heading(clean_lines, aliases) for key, aliases in SECTION_ALIASES.items()}
    core = ("experience", "education", "skills")
    structure_points = sum(found_sections[key] for key in core) * 25
    structure_points += int(found_sections["summary"]) * 12.5
    structure_points += int(found_sections["projects"]) * 7.5
    structure_points += int(found_sections["certifications"]) * 5
    structure_score = min(100.0, structure_points)

    alpha = sum(char.isalpha() for char in text)
    alnum_ratio = alpha / max(len(text), 1)
    parsing_score = min(100.0, len(text) / 1200 * 100)
    if alnum_ratio < 0.35:
        parsing_score *= max(0.3, alnum_ratio / 0.35)
    if "\ufffd" in text:
        parsing_score *= 0.8

    contact_checks = [has_name, email, phone]
    contact_score = sum(contact_checks) / len(contact_checks) * 100

    issues: list[str] = []
    if len(text) < 1200:
        issues.append("Very little selectable text was extracted; verify that the resume is complete and text-based.")
    if "\ufffd" in text or alnum_ratio < 0.35:
        issues.append("Some extracted text appears corrupted or difficult for parsers to read.")
    if any("\t" in line or re.search(r" {4,}", line) for line in lines):
        issues.append("Tabular spacing or aligned columns may cause reading order problems in some ATS parsers.")
    if table_count:
        issues.append("The DOCX contains tables; some ATS parsers may read table content in an unexpected order.")
    long_lines = sum(len(line) > 350 for line in lines)
    if long_lines:
        issues.append("One or more very long lines may be harder for parsing software and readers to interpret.")
    if len(lines) < 8:
        issues.append("The document contains few distinct text lines; use clear headings and separate entries.")
    readability_score = max(0.0, 100 - (25 if "\ufffd" in text or alnum_ratio < 0.35 else 0)
                            - (15 if any("\t" in line or re.search(r" {4,}", line) for line in lines) else 0)
                            - (15 if table_count else 0)
                            - (10 if long_lines else 0) - (15 if len(lines) < 8 else 0))

    if not email:
        issues.append("Add a clearly labeled email address.")
    if not phone:
        issues.append("Add a contact phone number if you want employers to reach you by phone.")
    if not has_name:
        issues.append("Place your name near the top of the resume.")
    missing = [key.replace("_", " ").title() for key in ("experience", "education", "skills") if not found_sections[key]]
    for section in missing:
        issues.append(f"Add a clearly labeled {section} section if it is relevant to your background.")
    if not found_sections["summary"]:
        issues.append("Consider adding a concise professional summary tailored to the roles you seek.")

    factors = [
        {"key": "parsing", "name": "Text parsing quality", "score": round(parsing_score, 2), "weight_percent": WEIGHTS["parsing"], "explanation": f"Extracted {len(text)} characters across {len(lines)} readable lines."},
        {"key": "structure", "name": "Standard sections", "score": round(structure_score, 2), "weight_percent": WEIGHTS["structure"], "matched": [k.replace("_", " ").title() for k,v in found_sections.items() if v], "missing": missing, "explanation": "Checks recognizable standard section headings; job-specific keywords are excluded."},
        {"key": "contact", "name": "Contact details", "score": round(contact_score, 2), "weight_percent": WEIGHTS["contact"], "matched": [label for label,ok in (("Name",has_name),("Email",email),("Phone",phone)) if ok], "missing": [label for label,ok in (("Name",has_name),("Email",email),("Phone",phone)) if not ok], "explanation": "Checks for a name near the top, an email address, and a phone number."},
        {"key": "readability", "name": "Readability and layout", "score": round(readability_score, 2), "weight_percent": WEIGHTS["readability"], "issues": issues[:5], "explanation": "Checks extracted text quality, line readability, and simple layout patterns."},
    ]
    score = round(sum(factor["score"] * factor["weight_percent"] / 100 for factor in factors), 2)
    return {
        "parsed_resume": {"name": name_line, "email": email, "phone": phone, "detected_sections": found_sections, "text_characters": len(text), "readable_lines": len(lines)},
        "score": score,
        "score_confidence": 100.0,
        "score_status": "evaluated",
        "score_factors": factors,
        "improvement_suggestions": list(dict.fromkeys(issues)),
        "final_verdict": "General resume structure and text-readability review. This compatibility estimate is not a prediction of any employer's ATS result.",
    }
