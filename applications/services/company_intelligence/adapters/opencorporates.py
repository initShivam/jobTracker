"""OpenCorporates Adapter for Company Legal Entity Information.

OpenCorporates provides company registry and legal entity records.
This adapter is OPTIONAL and disabled by default:
- Requires OPENCORPORATES_API_KEY setting / env var for production API access.
- If disabled or missing an API key, it returns empty results gracefully without failing.
- Respects rate limits, attribution, and terms of service.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
from typing import Any
from urllib.parse import quote

from django.conf import settings

from ..normalize import normalize_domain
from ..security import SSRFSecurityError, safe_fetch_url
from .wikidata import DiscoveredCompanyRecord

logger = logging.getLogger(__name__)

OPENCORPORATES_API_ENDPOINT = "https://api.opencorporates.com/v0.4/companies"


class OpenCorporatesAdapter:
    source_name: str = "OpenCorporates"
    source_type: str = "opencorporates"

    def __init__(self, timeout: float = 10.0):
        self.api_key = getattr(settings, "OPENCORPORATES_API_KEY", "") or ""
        self.enabled = getattr(settings, "OPENCORPORATES_ENABLED", False) and bool(self.api_key)
        self.timeout = float(getattr(settings, "OPENCORPORATES_REQUEST_TIMEOUT", timeout))

    def is_available(self) -> bool:
        return self.enabled

    def search_companies(self, query: str, limit: int = 10) -> list[DiscoveredCompanyRecord]:
        """Search OpenCorporates for company entities. Disabled by default without API key."""
        if not self.is_available():
            logger.info("OpenCorporates search skipped: adapter disabled or no API key configured.")
            return []

        clean_query = (query or "").strip().replace("\x00", "")
        if not clean_query:
            return []

        url = f"{OPENCORPORATES_API_ENDPOINT}/search?q={quote(clean_query)}&api_token={quote(self.api_key)}&per_page={min(limit, 20)}"
        headers = {
            "Accept": "application/json",
            "User-Agent": "JobTracker-GlobalCompanyIntelligence/1.0",
        }

        try:
            resp = safe_fetch_url(url, headers=headers, timeout=self.timeout)
            if resp.status_code != 200:
                logger.info("OpenCorporates API returned status %s for query %s", resp.status_code, clean_query)
                return []
            data = json.loads(resp.text)
        except Exception as exc:
            logger.warning("OpenCorporates search failed for %s: %s", clean_query, exc)
            return []

        companies_data = data.get("results", {}).get("companies", [])
        records: list[DiscoveredCompanyRecord] = []

        for item in companies_data:
            c = item.get("company", {})
            name = c.get("name", "")
            jurisdiction = c.get("jurisdiction_code", "")
            company_number = c.get("company_number", "")
            ext_id = f"{jurisdiction}/{company_number}" if jurisdiction and company_number else c.get("opencorporates_url", "")
            source_url = c.get("opencorporates_url", "")
            hq = c.get("registered_address_in_full", "")
            inc_date = c.get("incorporation_date", "")
            founded_year = inc_date[:4] if inc_date and len(inc_date) >= 4 else ""

            records.append(
                DiscoveredCompanyRecord(
                    external_id=ext_id,
                    name=name,
                    domain="",
                    website="",
                    country=jurisdiction.upper() if jurisdiction else "",
                    headquarters=hq,
                    industry=c.get("industry_codes_formatted", "") or "",
                    description=f"Registered corporate entity ({c.get('company_type', '')})",
                    founded_year=founded_year,
                    source_url=source_url,
                    source_type="opencorporates",
                    raw_payload=c,
                )
            )

        return records
