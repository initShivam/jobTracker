"""Shared upload checks for profile resumes and the Resume Analyzer."""

import os

from django import forms
from django.core.exceptions import SuspiciousFileOperation


def validate_resume_upload(resume):
    if not resume:
        return resume

    extension = os.path.splitext(resume.name)[1].lower()
    if extension not in {".pdf", ".docx"}:
        raise forms.ValidationError("Only PDF and DOCX resumes are supported.")

    try:
        if resume.size > 5 * 1024 * 1024:
            raise forms.ValidationError("Resume size cannot exceed 5 MB.")

        # Cheap content checks catch renamed files before they reach a parser.
        initial_bytes = resume.read(8)
        resume.seek(0)
    except (OSError, ValueError, SuspiciousFileOperation):
        raise forms.ValidationError("The resume file could not be opened.") from None

    if extension == ".pdf" and not initial_bytes.lstrip().startswith(b"%PDF"):
        raise forms.ValidationError("The selected file is not a valid PDF.")
    if extension == ".docx" and not initial_bytes.startswith(b"PK"):
        raise forms.ValidationError("The selected file is not a valid DOCX file.")
    return resume
