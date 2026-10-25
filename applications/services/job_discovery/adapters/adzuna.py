"""Adzuna API adapter.

The adapter is opt-in and keeps credentials server-side. It only retains the
provider's original redirect URL so the UI can link applicants to Adzuna or the
employer's application page as permitted by the account terms.
"""

from __future__ import annotations

import re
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
from ._common import decimal, location_text, parse_datetime


class AdzunaAdapter:
    source_name = "Adzuna"
    documentation_url = "https://developer.adzuna.com/docs/search"
    attribution_url = "https://www.adzuna.co.uk/"
    is_demo = False

    def __init__(self, *, app_id: str | None = None, app_key: str | None = None):
        self.app_id = app_id or getattr(settings, "ADZUNA_APP_ID", "")
        self.app_key = app_key or getattr(settings, "ADZUNA_APP_KEY", "")
        if not self.app_id or not self.app_key:
            raise JobProviderConfigurationError(
                "Adzuna is not configured. Add ADZUNA_APP_ID and ADZUNA_APP_KEY."
            )
        self.base_url = str(
            getattr(settings, "ADZUNA_API_BASE_URL", "https://api.adzuna.com/v1/api")
        ).rstrip("/")
        self.timeout = float(getattr(settings, "JOB_PROVIDER_TIMEOUT_SECONDS", 15))

    def search(
        self,
        query: str,
        *,
        country: str,
        page: int = 1,
        page_size: int = 25,
    ) -> ProviderPage:
        country_code = country.casefold().strip()
        if not re.fullmatch(r"[a-z]{2}", country_code):
            raise JobProviderPermanentError("The selected provider country is invalid.")
        page = max(1, min(int(page), 100))
        page_size = max(1, min(int(page_size), 50))
        url = f"{self.base_url}/jobs/{country_code}/search/{page}"
        params = {
            "app_id": self.app_id,
            "app_key": self.app_key,
            "results_per_page": page_size,
            "content-type": "application/json",
            "what": query[:200],
        }
        try:
            response = requests.get(url, params=params, timeout=self.timeout)
        except requests.Timeout as exc:
            raise JobProviderTemporaryError(
                "Adzuna did not respond before the timeout."
            ) from exc
        except requests.RequestException as exc:
            raise JobProviderTemporaryError(
                "Adzuna could not be reached."
            ) from exc
        if response.status_code in {401, 403}:
            raise JobProviderPermanentError(
                "Adzuna rejected the configured credentials or permissions."
            )
        if response.status_code == 429 or response.status_code >= 500:
            raise JobProviderTemporaryError(
                "Adzuna is temporarily unavailable or rate-limited."
            )
        if response.status_code >= 400:
            raise JobProviderPermanentError(
                "Adzuna rejected the job search request."
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise JobProviderPermanentError(
                "Adzuna returned an invalid response."
            ) from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise JobProviderPermanentError("Adzuna returned an unexpected response.")

        jobs = tuple(
            record
            for item in payload["results"]
            if isinstance(item, dict)
            for record in [self._record(item, country_code)]
            if record is not None
        )
        total = payload.get("count")
        try:
            total_count = int(total) if total is not None else 0
        except (TypeError, ValueError):
            total_count = 0
        has_more = bool(total_count and page * page_size < total_count) or len(jobs) >= page_size
        return ProviderPage(jobs=jobs, page=page, has_more=has_more)

    def _record(self, item: dict[str, Any], country: str) -> JobRecord | None:
        url = item.get("redirect_url") or item.get("url")
        title = item.get("title")
        company = item.get("company") or {}
        company_name = company.get("display_name") if isinstance(company, dict) else company
        description = item.get("description") or item.get("snippet")
        if not all(
            isinstance(value, str) and value.strip()
            for value in (url, title, company_name, description)
        ):
            return None
        # Keep the normalized provider contract explicit for static analysis;
        # the runtime guard above also drops malformed records safely.
        assert isinstance(url, str)
        assert isinstance(title, str)
        assert isinstance(company_name, str)
        assert isinstance(description, str)

        location = item.get("location") or {}
        location_name = location_text(location)
        # Adzuna's category label (for example, "IT Jobs") is not an
        # experience level. Keep experience blank unless the provider supplies
        # an explicit experience field rather than presenting a category as a
        # candidate requirement.
        experience = item.get("experience_level") or item.get("experience") or ""
        if not isinstance(experience, str):
            experience = ""
        return JobRecord(
            source_name=self.source_name,
            source_job_id=str(item.get("id") or ""),
            title=title,
            company_name=company_name,
            description=description,
            original_url=url,
            location=location_name,
            country=country,
            employment_type=str(item.get("contract_time") or item.get("contract_type") or ""),
            experience_level=experience if isinstance(experience, str) else "",
            salary_min=decimal(item.get("salary_min")),
            salary_max=decimal(item.get("salary_max")),
            salary_currency=str(item.get("salary_currency") or "").upper(),
            posted_at=parse_datetime(item.get("created")),
            expires_at=parse_datetime(item.get("expiration_date") or item.get("expires_at")),
            raw=item,
        )
