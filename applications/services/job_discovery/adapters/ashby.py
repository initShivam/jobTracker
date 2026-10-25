"""Ashby public job-board adapter for explicitly configured boards.

Ashby's public Job Postings API returns currently published board postings.  A
board name is still deployment configuration: this adapter never tries to
discover company board names or infer them from a company name.
"""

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
from ._common import (
    board_entries,
    country_code_from_location,
    html_to_text,
    location_matches_country,
    location_text,
    decimal,
    parse_datetime,
    query_matches,
)


def parse_ashby_payload(
    board_name: str,
    company_name: str,
    payload: Any,
    *,
    country: str,
) -> list[JobRecord]:
    """Parse a decoded Ashby response without performing HTTP."""

    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        return []

    records: list[JobRecord] = []
    for item in payload["jobs"]:
        if not isinstance(item, dict) or item.get("isListed") is False:
            continue
        title = item.get("title")
        url = item.get("jobUrl") or item.get("applyUrl")
        description = item.get("descriptionPlain") or html_to_text(item.get("descriptionHtml"))
        location = location_text(item.get("location"))
        if not all(
            isinstance(value, str) and value.strip()
            for value in (title, url, description, company_name)
        ):
            continue
        assert isinstance(title, str)
        assert isinstance(url, str)
        assert isinstance(description, str)

        workplace_type = str(item.get("workplaceType") or "").casefold()
        if "hybrid" in workplace_type:
            work_mode = "hybrid"
        elif item.get("isRemote") is True or "remote" in workplace_type:
            work_mode = "remote"
        elif workplace_type:
            work_mode = "onsite"
        else:
            work_mode = "unknown"

        compensation = item.get("compensation") or {}
        salary_currency = ""
        salary_min = salary_max = None
        if isinstance(compensation, dict):
            for component in compensation.get("summaryComponents") or []:
                if not isinstance(component, dict):
                    continue
                if str(component.get("compensationType") or "").casefold() != "salary":
                    continue
                if component.get("currencyCode"):
                    salary_currency = str(component["currencyCode"]).upper()
                salary_min = decimal(component.get("minValue"))
                salary_max = decimal(component.get("maxValue"))
                break

        records.append(
            JobRecord(
                source_name="Ashby",
                source_job_id=f"{board_name}:{item.get('id')}" if item.get("id") else "",
                title=title.strip(),
                company_name=company_name.strip(),
                description=description.strip(),
                original_url=url.strip(),
                location=location,
                country=country_code_from_location(location, country),
                work_mode=work_mode,
                employment_type=str(item.get("employmentType") or ""),
                experience_level=str(item.get("jobLevel") or ""),
                salary_min=salary_min,
                salary_max=salary_max,
                salary_currency=salary_currency,
                posted_at=parse_datetime(item.get("publishedAt")),
                raw=item,
            )
        )
    return records


class AshbyAdapter:
    source_name = "Ashby"
    documentation_url = "https://developers.ashbyhq.com/docs/public-job-posting-api"
    attribution_url = "https://www.ashbyhq.com/"
    is_demo = False

    def __init__(self, *, board_names: str | list[str] | None = None):
        configured = (
            board_names
            if board_names is not None
            else getattr(settings, "ASHBY_JOB_BOARD_NAMES", "")
        )
        self.boards = board_entries(configured)
        if not self.boards:
            raise JobProviderConfigurationError(
                "Ashby is not configured. Add ASHBY_JOB_BOARD_NAMES=board_name:Employer name entries."
            )
        self.base_url = str(
            getattr(
                settings,
                "ASHBY_API_BASE_URL",
                "https://api.ashbyhq.com/posting-api/job-board",
            )
        ).rstrip("/")
        self.timeout = float(getattr(settings, "JOB_PROVIDER_TIMEOUT_SECONDS", 15))
        # Cache successful board payloads for the lifetime of one adapter/sync
        # cycle; country and role filtering is still applied per search call.
        self._board_payloads: dict[str, dict[str, Any]] = {}

    def search(
        self,
        query: str,
        *,
        country: str,
        page: int = 1,
        page_size: int = 25,
    ) -> ProviderPage:
        page = max(1, min(int(page), 100))
        page_size = max(1, min(int(page_size), 50))
        records: list[JobRecord] = []
        for board_name, company_name in self.boards:
            payload = self._board_payloads.get(board_name)
            if payload is None:
                try:
                    response = requests.get(
                        f"{self.base_url}/{board_name}",
                        params={"includeCompensation": "true"},
                        timeout=self.timeout,
                    )
                except requests.Timeout as exc:
                    raise JobProviderTemporaryError("Ashby did not respond before the timeout.") from exc
                except requests.RequestException as exc:
                    raise JobProviderTemporaryError("Ashby could not be reached.") from exc
                if response.status_code in {401, 403}:
                    raise JobProviderPermanentError("Ashby rejected the configured board or permissions.")
                if response.status_code == 429 or response.status_code >= 500:
                    raise JobProviderTemporaryError("Ashby is temporarily unavailable or rate-limited.")
                if response.status_code >= 400:
                    raise JobProviderPermanentError("Ashby rejected the job board request.")
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise JobProviderPermanentError("Ashby returned an invalid response.") from exc
                if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
                    raise JobProviderPermanentError("Ashby returned an unexpected response.")
                self._board_payloads[board_name] = payload
            board_records = parse_ashby_payload(
                board_name,
                company_name,
                payload,
                country=country,
            )
            records.extend(
                record
                for record in board_records
                if query_matches(query, record.title, record.description, record.location)
                and location_matches_country(record.location, country)
            )

        unique: dict[str, JobRecord] = {
            record.source_job_id: record for record in records
        }
        ordered = list(unique.values())
        start = (page - 1) * page_size
        selected = tuple(ordered[start : start + page_size])
        return ProviderPage(
            jobs=selected,
            page=page,
            has_more=start + len(selected) < len(ordered),
        )
