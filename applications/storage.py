"""Storage backend for analysis uploads that must never be public media."""

from pathlib import Path

from django.conf import settings
from django.core.files.storage import FileSystemStorage


class PrivateAnalysisStorage(FileSystemStorage):
    """Keep temporary analysis copies outside MEDIA_ROOT and without a URL."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("location", Path(settings.BASE_DIR) / "private_media")
        kwargs.setdefault("base_url", None)
        super().__init__(*args, **kwargs)
