"""Storage backend for profile and analysis resumes that are not public media."""

from pathlib import Path

from django.conf import settings
from django.core.files.storage import Storage
from django.utils.deconstruct import deconstructible
from django.utils.module_loading import import_string


@deconstructible
class PrivateAnalysisStorage(Storage):
    """Use a private local or durable backend without exposing public URLs."""

    def __init__(self, *args, **kwargs):
        backend_path = getattr(
            settings,
            "PRIVATE_RESUME_STORAGE_BACKEND",
            "django.core.files.storage.FileSystemStorage",
        )
        backend_class = import_string(backend_path)
        if backend_path == "django.core.files.storage.FileSystemStorage":
            kwargs.setdefault("location", Path(settings.BASE_DIR) / "private_media")
            kwargs.setdefault("base_url", None)
        self.backend = backend_class(*args, **kwargs)

    def _open(self, name, mode="rb"):
        return self.backend.open(name, mode)

    def _save(self, name, content):
        return self.backend.save(name, content)

    def delete(self, name):
        return self.backend.delete(name)

    def exists(self, name):
        return self.backend.exists(name)

    def size(self, name):
        return self.backend.size(name)

    def get_accessed_time(self, name):
        return self.backend.get_accessed_time(name)

    def get_created_time(self, name):
        return self.backend.get_created_time(name)

    def get_modified_time(self, name):
        return self.backend.get_modified_time(name)

    def get_valid_name(self, name):
        return self.backend.get_valid_name(name)

    def get_available_name(self, name, max_length=None):
        return self.backend.get_available_name(name, max_length=max_length)

    def listdir(self, path):
        return self.backend.listdir(path)

    def path(self, name):
        return self.backend.path(name)

    def url(self, name):
        raise ValueError("Private resumes do not have public URLs.")
