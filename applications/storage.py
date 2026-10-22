"""Storage backend for profile and analysis resumes that are not public media."""

from pathlib import Path

from django.conf import settings
from django.core.files.storage import FileSystemStorage


class PrivateAnalysisStorage(FileSystemStorage):
    """Keep private resumes outside MEDIA_ROOT and without a public URL."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("location", Path(settings.BASE_DIR) / "private_media")
        kwargs.setdefault("base_url", None)
        super().__init__(*args, **kwargs)

    def url(self, name):
        # FileSystemStorage otherwise falls back from None to MEDIA_URL.
        raise ValueError("Private resumes do not have public URLs.")
