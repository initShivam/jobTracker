"""Deployment checks for automatic job matching and private resume storage."""

from django.conf import settings
from django.core.checks import Warning, register, Tags


@register(Tags.security)
def private_resume_storage_check(app_configs, **kwargs):
    backend = getattr(
        settings,
        "PRIVATE_RESUME_STORAGE_BACKEND",
        "django.core.files.storage.FileSystemStorage",
    )
    if (
        not settings.DEBUG
        and getattr(settings, "JOB_DISCOVERY_ENABLED", False)
        and backend == "django.core.files.storage.FileSystemStorage"
    ):
        return [
            Warning(
                "Private resumes use local filesystem storage in production.",
                hint=(
                    "Configure PRIVATE_RESUME_STORAGE_BACKEND with a durable backend "
                    "such as storages.backends.s3.S3Storage before enabling background matching."
                ),
                id="job_tracker.W001",
            )
        ]
    return []


@register(Tags.security)
def background_job_cache_check(app_configs, **kwargs):
    if not getattr(settings, "JOB_DISCOVERY_ENABLED", False) or settings.DEBUG:
        return []
    backend = settings.CACHES.get("default", {}).get("BACKEND", "")
    if backend == "django.core.cache.backends.locmem.LocMemCache":
        return [
            Warning(
                "Automatic job discovery uses a process-local cache in production.",
                hint=(
                    "Configure CACHE_BACKEND=django.core.cache.backends.redis.RedisCache "
                    "and CACHE_LOCATION so worker/web locks are shared."
                ),
                id="job_tracker.W002",
            )
        ]
    return []
