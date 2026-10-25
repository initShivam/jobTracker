"""Jooble documented API adapter."""

from __future__ import annotations

from typing import Any

import requests
from django.conf import settings

from ..base import (
    JobProviderConfigurationError,
    JobProviderPermanentError,
    JobProviderTemporaryError,
    JobRecord,
    ProviderPage,
)
from ._common import location_text, parse_datetime, salary_bounds


class JoobleAdapter:
    source_name = "Jooble"
    documentation_url = "https://jooble.org/api/about"
    attribution_url = "https://jooble.org/"
    is_demo = False

    def __init__(self, *, api_key: str | None = None):
        self.api_key = api_key or getattr(settings, "JOOBLE_API_KEY", "")
        self.api_keys = self._parse_api_keys(getattr(settings, "JOOBLE_API_KEYS", ""))
        self.base_urls = self._parse_base_urls(getattr(settings, "JOOBLE_API_BASE_URLS", ""))
        if self.api_key:
            self.api_keys.setdefault(
                str(getattr(settings, "JOOBLE_API_COUNTRY", "us")).casefold().strip(),
                self.api_key,
            )
        if not self.api_keys:
            raise JobProviderConfigurationError(
                "Jooble is not configured. Add JOOBLE_API_KEY or JOOBLE_API_KEYS on the server."
            )
        self.base_url = str(getattr(settings, "JOOBLE_API_BASE_URL", "https://jooble.org/api")).rstrip("/")
        self.timeout = float(getattr(settings, "JOB_PROVIDER_TIMEOUT_SECONDS", 15))

    def search(
        self,
        query: str,
        *,
        country: str,
        page: int = 1,
        page_size: int = 25,
    ) -> ProviderPage:
        query = str(query or "").strip()
        if not query:
            raise JobProviderConfigurationError(
                "Jooble requires a non-empty keyword query. Configure JOB_DISCOVERY_SYNC_ROLES."
            )
        page = max(1, min(int(page), 100))
        page_size = max(1, min(int(page_size), 50))
        country_code = str(country or "").casefold().strip()
        api_key = self.api_keys.get(country_code)
        if not api_key:
            raise JobProviderConfigurationError(
                "Jooble requires a country-specific API key; configure a key for the requested country."
            )
        try:
            response = requests.post(
                f"{self.base_urls.get(country_code, self.base_url).rstrip('/')}/{api_key}",
                json={
                    "keywords": query[:200],
                    "location": country[:100],
                    "page": page,
                    "ResultOnPage": page_size,
                },
                timeout=self.timeout,
            )
        except requests.Timeout as exc:
            raise JobProviderTemporaryError("Jooble did not respond before the timeout.") from exc
        except requests.RequestException as exc:
            raise JobProviderTemporaryError("Jooble could not be reached.") from exc
        if response.status_code in {401, 403}:
            raise JobProviderPermanentError("Jooble rejected the configured API key or permissions.")
        if response.status_code == 429 or response.status_code >= 500:
            raise JobProviderTemporaryError("Jooble is temporarily unavailable or rate-limited.")
        if response.status_code >= 400:
            raise JobProviderPermanentError("Jooble rejected the job search request.")
        try:
            payload = response.json()
        except ValueError as exc:
            raise JobProviderPermanentError("Jooble returned an invalid response.") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise JobProviderPermanentError("Jooble returned an unexpected response.")
        jobs = tuple(
            record
            for item in payload["jobs"]
            if isinstance(item, dict)
            for record in [self._record(item, country)]
            if record is not None
        )
        total = payload.get("totalCount")
        try:
            has_more = bool(total and page * page_size < int(total)) or len(jobs) >= page_size
        except (TypeError, ValueError):
            has_more = len(jobs) >= page_size
        return ProviderPage(jobs=jobs, page=page, has_more=has_more)

    @staticmethod
    def _parse_api_keys(value: str | dict[str, str]) -> dict[str, str]:
        if isinstance(value, dict):
            return {
                str(country).casefold().strip(): str(key).strip()
                for country, key in value.items()
                if str(country).strip() and str(key).strip()
            }
        result: dict[str, str] = {}
        for entry in str(value or "").split(","):
            country, separator, key = entry.strip().partition(":")
            if separator and country.strip() and key.strip():
                result[country.casefold().strip()] = key.strip()
        return result

    @staticmethod
    def _parse_base_urls(value: str | dict[str, str]) -> dict[str, str]:
        if isinstance(value, dict):
            return {
                str(country).casefold().strip(): str(url).strip().rstrip("/")
                for country, url in value.items()
                if str(country).strip() and str(url).strip()
            }
        result: dict[str, str] = {}
        for entry in str(value or "").split(","):
            country, separator, url = entry.strip().partition(":")
            if separator and country.strip() and url.strip():
                # Split once above so https:// remains intact in the value.
                result[country.casefold().strip()] = f"{separator}{url}" if url.startswith("//") else url.strip().rstrip("/")
        return result

    def _record(self, item: dict[str, Any], country: str) -> JobRecord | None:
        title = item.get("title")
        company = item.get("company") or item.get("companyName")
        description = item.get("snippet") or item.get("description")
        url = item.get("link") or item.get("url")
        location = location_text(item.get("location"))
        if not all(isinstance(value, str) and value.strip() for value in (title, company, description, url)):
            return None
        assert isinstance(title, str)
        assert isinstance(company, str)
        assert isinstance(description, str)
        assert isinstance(url, str)
        salary_min, salary_max = salary_bounds(item.get("salary"))
        return JobRecord(
            source_name=self.source_name,
            source_job_id=str(item.get("id") or url),
            title=title,
            company_name=company,
            description=description,
            original_url=url,
            location=location,
            country=country,
            employment_type=str(item.get("type") or ""),
            salary_min=salary_min,
            salary_max=salary_max,
            salary_currency=str(item.get("currency") or "").upper(),
            posted_at=parse_datetime(item.get("updated") or item.get("updatedAt")),
            raw=item,
        )
