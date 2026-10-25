"""Lever public postings API adapter for explicitly configured sites."""

from __future__ import annotations

import xml.etree.ElementTree as ET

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


class LeverAdapter:
    source_name = "Lever"
    documentation_url = "https://hire.lever.co/developer/usecases#lever-api-jobboards"
    attribution_url = "https://www.lever.co/"
    is_demo = False

    def __init__(self, *, site_names: str | list[str] | None = None):
        configured = site_names if site_names is not None else getattr(settings, "LEVER_SITE_NAMES", "")
        self.sites = board_entries(configured)
        if not self.sites:
            raise JobProviderConfigurationError(
                "Lever is not configured. Add LEVER_SITE_NAMES=site_name:Employer name entries."
            )
        self.base_url = str(
            getattr(settings, "LEVER_API_BASE_URL", "https://api.lever.co/v0/postings")
        ).rstrip("/")
        self.timeout = float(getattr(settings, "JOB_PROVIDER_TIMEOUT_SECONDS", 15))
        # Adapter instances live for one sync cycle; cache each public XML
        # feed so each configured site is fetched at most once per cycle.
        self._site_roots: dict[str, ET.Element] = {}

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
        for site_name, company_name in self.sites:
            root = self._site_roots.get(site_name)
            if root is None:
                url = f"{self.base_url}/{site_name}"
                try:
                    response = requests.get(
                        url,
                        params={"mode": "xml"},
                        timeout=self.timeout,
                    )
                except requests.Timeout as exc:
                    raise JobProviderTemporaryError("Lever did not respond before the timeout.") from exc
                except requests.RequestException as exc:
                    raise JobProviderTemporaryError("Lever could not be reached.") from exc
                if response.status_code in {401, 403}:
                    raise JobProviderPermanentError("Lever rejected the configured site or permissions.")
                if response.status_code == 429 or response.status_code >= 500:
                    raise JobProviderTemporaryError("Lever is temporarily unavailable or rate-limited.")
                if response.status_code >= 400:
                    raise JobProviderPermanentError("Lever rejected the postings request.")
                try:
                    root = ET.fromstring(response.content)
                except (AttributeError, ET.ParseError) as exc:
                    raise JobProviderPermanentError("Lever returned an invalid XML response.") from exc
                self._site_roots[site_name] = root
            for item in root.findall(".//job"):
                record = self._record(item, site_name, company_name, country)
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
        item: ET.Element,
        site_name: str,
        company_name: str,
        country: str,
    ) -> JobRecord | None:
        def text(name: str) -> str:
            node = item.find(name)
            return (node.text or "").strip() if node is not None else ""

        title = text("position")
        url = text("apply_url")
        description = html_to_text(text("description"))
        location = location_text(text("location"))
        provider_id = text("id") or url
        employer = text("employer") or company_name
        if not all(isinstance(value, str) and value.strip() for value in (title, url, description, company_name)):
            return None
        return JobRecord(
            source_name=self.source_name,
            source_job_id=f"{site_name}:{provider_id}" if provider_id is not None else "",
            title=title,
            company_name=employer,
            description=description,
            original_url=url,
            location=location,
            country=country_code_from_location(location, country),
            employment_type=text("commitment"),
            posted_at=parse_datetime(text("post_date")),
            raw={child.tag: child.text for child in item},
        )
