"""Safe PDF/DOCX text extraction for Resume Analysis."""

from __future__ import annotations

from io import BytesIO
import os
from typing import BinaryIO
import zipfile

from django.conf import settings
from docx import Document
from pypdf import PdfReader


class ResumeExtractionError(ValueError):
    """A user-safe error raised when a resume cannot be read."""


def _file_name(file_obj: BinaryIO) -> str:
    return str(getattr(file_obj, "name", ""))


def _read_bytes(file_obj: BinaryIO) -> bytes:
    try:
        size = getattr(file_obj, "size", None)
        if size is not None and size > 5 * 1024 * 1024:
            raise ResumeExtractionError("Resume size cannot exceed 5 MB.")

        if hasattr(file_obj, "open") and not isinstance(file_obj, (bytes, bytearray)):
            try:
                file_obj.open("rb")
            except TypeError:
                try:
                    file_obj.open()
                except Exception:
                    pass
            except Exception:
                pass
        if hasattr(file_obj, "seek"):
            try:
                file_obj.seek(0)
            except Exception:
                pass
        content = file_obj.read(5 * 1024 * 1024 + 1)
        if hasattr(file_obj, "seek"):
            try:
                file_obj.seek(0)
            except Exception:
                pass
    except ResumeExtractionError:
        raise
    except Exception as exc:
        raise ResumeExtractionError("The resume file could not be opened.") from exc

    if len(content) > 5 * 1024 * 1024:
        raise ResumeExtractionError("Resume size cannot exceed 5 MB.")
    if not content:
        raise ResumeExtractionError("The resume file is empty.")
    return content


def _validate_file_content(extension: str, content: bytes) -> None:
    if extension == ".pdf":
        if not content.lstrip().startswith(b"%PDF"):
            raise ResumeExtractionError("The selected file is not a valid PDF.")
        return

    if extension == ".docx":
        if not content.startswith(b"PK"):
            raise ResumeExtractionError("The selected file is not a valid DOCX file.")
        try:
            with zipfile.ZipFile(BytesIO(content)) as archive:
                names = set(archive.namelist())
                if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                    raise ResumeExtractionError("The selected file is not a valid DOCX file.")
                if sum(item.file_size for item in archive.infolist()) > 20 * 1024 * 1024:
                    raise ResumeExtractionError("The DOCX file contains too much expanded data.")
        except ResumeExtractionError:
            raise
        except (OSError, zipfile.BadZipFile) as exc:
            raise ResumeExtractionError("The DOCX file is corrupt or unreadable.") from exc
        return

    raise ResumeExtractionError("Only PDF and DOCX resumes are supported.")


def _limit_text(text: str) -> str:
    max_chars = int(getattr(settings, "RESUME_ANALYSIS_MAX_TEXT_CHARS", 30000))
    text = text.strip()
    if len(text) > max_chars:
        return text[:max_chars].rstrip()
    return text


def _read_pdf(content: bytes) -> str:
    try:
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted:
            raise ResumeExtractionError(
                "This PDF is encrypted. Upload an unlocked PDF to continue."
            )

        text_parts = []
        for page in reader.pages:
            page_text = page.extract_text() or ""
            if page_text.strip():
                text_parts.append(page_text.strip())
            if len("\n".join(text_parts)) >= int(
                getattr(settings, "RESUME_ANALYSIS_MAX_TEXT_CHARS", 30000)
            ):
                break
        return _limit_text("\n\n".join(text_parts))
    except ResumeExtractionError:
        raise
    except Exception as exc:
        raise ResumeExtractionError(
            "The PDF is corrupt or could not be read."
        ) from exc


def _read_docx(content: bytes) -> str:
    try:
        document = Document(BytesIO(content))
        text_parts = [
            paragraph.text.strip()
            for paragraph in document.paragraphs
            if paragraph.text.strip()
        ]
        for table in document.tables:
            for row in table.rows:
                for cell in row.cells:
                    if cell.text.strip():
                        text_parts.append(cell.text.strip())
        return _limit_text("\n".join(text_parts))
    except Exception as exc:
        raise ResumeExtractionError(
            "The DOCX file is corrupt or could not be read."
        ) from exc


def extract_resume_text(file_obj: BinaryIO) -> str:
    """Extract bounded text without making the uploaded file public or executable."""

    raw_name = _file_name(file_obj).split("?")[0]
    extension = os.path.splitext(raw_name)[1].lower()
    content = _read_bytes(file_obj)
    if not extension:
        if content.lstrip().startswith(b"%PDF"):
            extension = ".pdf"
        elif content.startswith(b"PK"):
            extension = ".docx"
    _validate_file_content(extension, content)

    text = _read_pdf(content) if extension == ".pdf" else _read_docx(content)
    if not text:
        raise ResumeExtractionError(
            "No readable text was found. The PDF may be scanned or image-based."
        )
    return text
