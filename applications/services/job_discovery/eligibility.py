"""Shared eligibility checks for job listings shown as live opportunities."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from django.db.models import Exists, OuterRef

from applications.models import JobPosting, JobPostingSource

from .normalize import canonicalize_url


LIVE_PROVIDER_SOURCE_NAMES = ("Adzuna", "Greenhouse", "Jooble", "Lever", "Ashby")
SAFE_HTTP_URL_REGEX = (
    r"^https?://(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+"
    r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?::[0-9]{1,5})?(?:[/?#]|$)"
)
PLACEHOLDER_URL_REGEX = (
    r"^https?://(?:[a-z0-9-]+\.)*example\.(?:com|net|org|test|invalid)"
    r"(?::[0-9]{1,5})?(?:[/?#]|$)"
)
NONPUBLIC_URL_REGEX = (
    r"^https?://(?:[a-z0-9-]+\.)*(?:localhost|local|test|invalid|example)"
    r"(?::[0-9]{1,5})?(?:[/?#]|$)|"
    r"^https?://(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?::[0-9]{1,5})?(?:[/?#]|$)"
)


def safe_external_job_url(value: object) -> str | None:
    """Return the provider URL unchanged only when it is a safe real destination."""

    if (
        not isinstance(value, str)
        or not value.strip()
        or any(char.isspace() for char in value)
    ):
        return None
    value = value.strip()
    try:
        canonicalize_url(value)
        parsed = urlsplit(value)
    except (TypeError, ValueError):
        return None
    hostname = (parsed.hostname or "").casefold().rstrip(".")
    if not hostname:
        return None
    if (
        hostname == "localhost"
        or hostname.endswith((".localhost", ".local", ".test", ".example"))
        or hostname == "invalid"
        or hostname.endswith(
            (".invalid", ".example.com", ".example.net", ".example.org", ".example.test")
        )
    ):
        return None
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if not address.is_global:
            return None
    if hostname in {"example.com", "example.net", "example.org", "example.test"}:
        return None
    return value


def _safe_url_queryset(queryset, field_name: str):
    return (
        queryset.filter(**{f"{field_name}__iregex": SAFE_HTTP_URL_REGEX})
        .exclude(**{f"{field_name}__iregex": PLACEHOLDER_URL_REGEX})
        .exclude(**{f"{field_name}__iregex": NONPUBLIC_URL_REGEX})
    )


def eligible_job_postings():
    """Return active postings backed by a supported provider source and safe URL."""

    source_provenance = JobPostingSource.objects.filter(
        posting_id=OuterRef("pk"),
        source_name=OuterRef("source_name"),
        source_name__in=LIVE_PROVIDER_SOURCE_NAMES,
        source_url=OuterRef("canonical_url"),
    )
    postings = JobPosting.objects.filter(
        is_active=True,
        source_name__in=LIVE_PROVIDER_SOURCE_NAMES,
    ).annotate(
        has_live_source=Exists(source_provenance),
    ).filter(has_live_source=True)
    return _safe_url_queryset(postings, "original_url")
