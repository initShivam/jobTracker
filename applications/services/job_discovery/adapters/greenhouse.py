"""Greenhouse Job Board API adapter for explicitly configured boards.

`GREENHOUSE_BOARD_TOKENS` uses ``board_token:Employer name`` entries. The
employer board and its permitted use must be selected by the deployment owner;
the adapter never guesses or discovers boards.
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
    parse_datetime,
    query_matches,
)


class GreenhouseAdapter:
    source_name = "Greenhouse"
    documentation_url = "https://developers.greenhouse.io/job-board.html"
    attribution_url = "https://www.greenhouse.com/"
    is_demo = False

    def __init__(self, *, board_tokens: str | list[str] | None = None):
        configured = board_tokens if board_tokens is not None else getattr(settings, "GREENHOUSE_BOARD_TOKENS", "")
        self.boards = board_entries(configured)
        if not self.boards:
            raise JobProviderConfigurationError(
                "Greenhouse is not configured. Add GREENHOUSE_BOARD_TOKENS=board_token:Employer name entries."
            )
        self.base_url = str(
            getattr(settings, "GREENHOUSE_API_BASE_URL", "https://boards-api.greenhouse.io/v1")
        ).rstrip("/")
        self.timeout = float(getattr(settings, "JOB_PROVIDER_TIMEOUT_SECONDS", 15))
        # An adapter instance is scoped to one sync cycle. Reuse the successful
        # public-board response for each country and role query in that cycle.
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
        for board_token, company_name in self.boards:
            payload = self._board_payloads.get(board_token)
            if payload is None:
                url = f"{self.base_url}/boards/{board_token}/jobs"
                try:
                    response = requests.get(
                        url,
                        params={"content": "true"},
                        timeout=self.timeout,
                    )
                except requests.Timeout as exc:
                    raise JobProviderTemporaryError("Greenhouse did not respond before the timeout.") from exc
                except requests.RequestException as exc:
                    raise JobProviderTemporaryError("Greenhouse could not be reached.") from exc
                if response.status_code in {401, 403}:
                    raise JobProviderPermanentError("Greenhouse rejected the configured board or permissions.")
                if response.status_code == 429 or response.status_code >= 500:
                    raise JobProviderTemporaryError("Greenhouse is temporarily unavailable or rate-limited.")
                if response.status_code >= 400:
                    raise JobProviderPermanentError("Greenhouse rejected the job board request.")
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise JobProviderPermanentError("Greenhouse returned an invalid response.") from exc
                if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
                    raise JobProviderPermanentError("Greenhouse returned an unexpected response.")
                self._board_payloads[board_token] = payload
            for item in payload["jobs"]:
                if not isinstance(item, dict):
                    continue
                record = self._record(item, board_token, company_name, country)
                if record and query_matches(query, record.title, record.description, record.location):
                    if location_matches_country(record.location, country):
                        records.append(record)
        unique: dict[str, JobRecord] = {record.source_job_id: record for record in records}
        ordered = list(unique.values())
        start = (page - 1) * page_size
        selected = tuple(ordered[start : start + page_size])
        return ProviderPage(
            jobs=selected,
            page=page,
            has_more=start + len(selected) < len(ordered),
        )

    def _record(
        self,
        item: dict[str, Any],
        board_token: str,
        company_name: str,
        country: str,
    ) -> JobRecord | None:
        title = item.get("title")
        url = item.get("absolute_url") or item.get("url")
        description = html_to_text(item.get("content") or item.get("description"))
        location = location_text(item.get("location"))
        provider_id = item.get("id") or item.get("internal_job_id")
        if not all(isinstance(value, str) and value.strip() for value in (title, url, description, company_name)):
            return None
        assert isinstance(title, str)
        assert isinstance(url, str)
        assert isinstance(description, str)
        return JobRecord(
            source_name=self.source_name,
            source_job_id=f"{board_token}:{provider_id}" if provider_id is not None else "",
            title=title,
            company_name=company_name,
            description=description,
            original_url=url,
            location=location,
            country=country_code_from_location(location, country),
            employment_type=str(item.get("employment_type") or ""),
            posted_at=parse_datetime(item.get("updated_at")),
            raw=item,
        )
