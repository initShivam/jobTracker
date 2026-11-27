"""Storage backend for profile and analysis resumes that are not public media."""

import logging
from pathlib import Path

from django.conf import settings
from django.core.files.storage import Storage
from django.utils.deconstruct import deconstructible
from django.utils.module_loading import import_string

logger = logging.getLogger(__name__)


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
            kwargs.setdefault("location", getattr(settings, "PRIVATE_MEDIA_ROOT", Path(settings.BASE_DIR) / "private_media"))
            kwargs.setdefault("base_url", None)
        elif "s3" in backend_path.lower():
            # Configure durable S3-compatible private object storage
            bucket_name = getattr(settings, "AWS_STORAGE_BUCKET_NAME", None)
            if bucket_name:
                kwargs.setdefault("bucket_name", bucket_name)
            access_key = getattr(settings, "AWS_ACCESS_KEY_ID", None)
            if access_key:
                kwargs.setdefault("access_key", access_key)
            secret_key = getattr(settings, "AWS_SECRET_ACCESS_KEY", None)
            if secret_key:
                kwargs.setdefault("secret_key", secret_key)
            region_name = getattr(settings, "AWS_S3_REGION_NAME", None)
            if region_name:
                kwargs.setdefault("region_name", region_name)
            endpoint_url = getattr(settings, "AWS_S3_ENDPOINT_URL", None)
            if endpoint_url:
                kwargs.setdefault("endpoint_url", endpoint_url)
            signature_version = getattr(settings, "AWS_S3_SIGNATURE_VERSION", None)
            if signature_version:
                kwargs.setdefault("signature_version", signature_version)

            # Security: Resumes must be strictly private and non-overwriting
            default_acl = getattr(settings, "AWS_DEFAULT_ACL", None)
            kwargs.setdefault("default_acl", default_acl)
            kwargs.setdefault("file_overwrite", False)
            kwargs.setdefault("querystring_auth", True)
            kwargs.setdefault("custom_domain", False)
            signed_expiry = int(getattr(settings, "PRIVATE_RESUME_SIGNED_URL_EXPIRY_SECONDS", 300))
            kwargs.setdefault("querystring_expire", signed_expiry)

        self.backend = backend_class(*args, **kwargs)

    def _open(self, name, mode="rb"):
        return self.backend.open(name, mode)

    def _save(self, name, content):
        return self.backend.save(name, content)

    def delete(self, name):
        try:
            return self.backend.delete(name)
        except Exception as exc:
            logger.warning("Failed to delete private file '%s' from storage backend: %s", name, exc)
            return False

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

    def generate_presigned_url(self, name: str, expire: int = 300) -> str:
        """Generate a short-lived presigned URL if supported by the storage backend."""
        if hasattr(self.backend, "url") and callable(self.backend.url):
            try:
                return self.backend.url(name, expire=expire)
            except TypeError:
                return self.backend.url(name)
        raise NotImplementedError("Presigned URLs are not supported by the configured storage backend.")
