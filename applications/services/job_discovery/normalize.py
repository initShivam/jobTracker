"""Validation and canonicalization for external job records."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .base import JobRecord


TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "referrer",
    "source",
    "utm_campaign",
    "utm_content",
    "utm_medium",
    "utm_source",
    "utm_term",
}


def _clean_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit].strip()


def canonicalize_url(value: str) -> str:
    """Return a safe, stable HTTP(S) URL suitable for persistence."""

    if not isinstance(value, str) or not value.strip():
        raise ValueError("A job listing must include an original application URL.")
    parts = urlsplit(value.strip())
    if parts.scheme.casefold() not in {"http", "https"} or not parts.netloc:
        raise ValueError("The job listing URL must use http or https.")
    hostname = (parts.hostname or "").casefold()
    if not hostname:
        raise ValueError("The job listing URL must include a hostname.")
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("The job listing URL has an invalid port.") from exc
    netloc = hostname
    if parts.username or parts.password:
        raise ValueError("The job listing URL must not include credentials.")
    if port and not ((parts.scheme.casefold() == "http" and port == 80) or (parts.scheme.casefold() == "https" and port == 443)):
        netloc = f"{netloc}:{port}"
    query = urlencode(
        sorted(
            (key, val)
            for key, val in parse_qsl(parts.query, keep_blank_values=True)
            if key.casefold() not in TRACKING_QUERY_KEYS
        )
    )
    path = parts.path or "/"
    if path != "/":
        path = path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.casefold(), netloc, path, query, ""))


def infer_work_mode(record: JobRecord) -> str:
    existing = (record.work_mode or "").casefold().strip()
    if existing in {"remote", "hybrid", "onsite", "unknown"} and existing != "unknown":
        return existing
    haystack = " ".join(
        (record.title, record.description, record.location)
    ).casefold()
    if re.search(r"\b(remote|work from home|wfh|distributed)\b", haystack):
        return "remote"
    if re.search(r"\b(hybrid)\b", haystack):
        return "hybrid"
    if re.search(r"\b(on[- ]?site|office[- ]based)\b", haystack):
        return "onsite"
    return "unknown"


def description_fingerprint(record: JobRecord) -> str:
    value = "\n".join(
        [
            _clean_text(record.company_name, 200).casefold(),
            _clean_text(record.title, 300).casefold(),
            _clean_text(record.location, 200).casefold(),
            _clean_text(record.description, 100000).casefold(),
        ]
    )
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_record(record: JobRecord) -> dict[str, object]:
    """Validate a provider record before it reaches the database."""

    title = _clean_text(record.title, 300)
    company = _clean_text(record.company_name, 200)
    description = _clean_text(record.description, 100000)
    if not title or not company or not description:
        raise ValueError("The provider returned an incomplete job listing.")
    original_url = record.original_url.strip()
    canonical_url = canonicalize_url(original_url)
    normalized = JobRecord(
        source_name=_clean_text(record.source_name, 50),
        source_job_id=_clean_text(record.source_job_id, 200),
        title=title,
        company_name=company,
        description=description,
        # Keep the provider's application URL for the user-facing redirect;
        # canonical_url is used only for conservative duplicate detection.
        original_url=original_url,
        location=_clean_text(record.location, 200),
        country=_clean_text(record.country, 100),
        work_mode=infer_work_mode(record),
        employment_type=_clean_text(record.employment_type, 80),
        experience_level=_clean_text(record.experience_level, 80),
        salary_min=record.salary_min,
        salary_max=record.salary_max,
        salary_currency=_clean_text(record.salary_currency, 10).upper(),
        posted_at=record.posted_at,
        expires_at=record.expires_at,
        raw=record.raw or {},
    )
    if not normalized.source_name:
        raise ValueError("The provider returned no source name.")
    return {
        **asdict(normalized),
        "canonical_url": canonical_url,
        "description_fingerprint": description_fingerprint(normalized),
    }
