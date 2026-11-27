"""Shared upload checks for profile resumes and the Resume Analyzer."""

import os

from django import forms
from django.core.exceptions import SuspiciousFileOperation


def validate_resume_upload(resume):
    if not resume:
        return resume

    raw_name = getattr(resume, "name", "")
    if not raw_name or "\x00" in raw_name:
        raise forms.ValidationError("Filename contains invalid or unsafe characters.")

    # Guard against directory traversal in uploaded filename
    sanitized = raw_name.replace("\\", "/")
    base_name = os.path.basename(sanitized)
    if not base_name or ".." in sanitized:
        raise forms.ValidationError("Filename attempts unsafe path traversal.")

    extension = os.path.splitext(base_name)[1].lower()
    if extension not in {".pdf", ".docx"}:
        raise forms.ValidationError("Only PDF and DOCX resumes are supported.")

    content_type = getattr(resume, "content_type", None)
    if content_type:
        ct = content_type.lower().split(";")[0].strip()
        disallowed = {
            "text/html",
            "text/javascript",
            "application/javascript",
            "application/x-javascript",
            "application/x-sh",
            "application/x-executable",
            "application/x-msdos-program",
            "application/x-bat",
        }
        if ct in disallowed:
            raise forms.ValidationError("The selected file format is not permitted.")

    try:
        if resume.size == 0:
            raise forms.ValidationError("The uploaded file is empty.")

        if resume.size > 5 * 1024 * 1024:
            raise forms.ValidationError("Resume size cannot exceed 5 MB.")

        # Cheap content checks catch renamed files before they reach a parser.
        initial_bytes = resume.read(8)
        resume.seek(0)
    except forms.ValidationError:
        raise
    except (OSError, ValueError, SuspiciousFileOperation):
        raise forms.ValidationError("The resume file could not be opened.") from None

    if extension == ".pdf" and not initial_bytes.lstrip().startswith(b"%PDF"):
        raise forms.ValidationError("The selected file is not a valid PDF.")
    if extension == ".docx" and not initial_bytes.startswith(b"PK"):
        raise forms.ValidationError("The selected file is not a valid DOCX file.")
    return resume
