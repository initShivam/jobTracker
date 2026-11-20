"""Company Website Adapter — parses official company web pages for technology mentions."""

from __future__ import annotations

import logging
from typing import Any

import requests
from bs4 import BeautifulSoup
from django.conf import settings

from ..base import CompanySourceAdapter, EvidenceRecord
from ..normalize import extract_technologies_from_text
from ..security import SSRFSecurityError, safe_fetch_url


logger = logging.getLogger(__name__)


class WebsiteAdapter(CompanySourceAdapter):
    source_name: str = "Company Official Website"
    source_type: str = "website"

    def is_available(self) -> bool:
        return True

    def _get_target_url(self, company: Any) -> str:
        if company.website and company.website.startswith(("http://", "https://")):
            return company.website.strip()
        if company.domain:
            return f"https://{company.domain.strip()}"
        return ""

    def collect(self, company: Any) -> list[EvidenceRecord]:
        target_url = self._get_target_url(company)
        if not target_url:
            return []

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        timeout = float(getattr(settings, "COMPANY_INTELLIGENCE_REQUEST_TIMEOUT", 10.0))

        try:
            safe_resp = safe_fetch_url(target_url, headers=headers, timeout=timeout, max_bytes=1024 * 1024)
            if safe_resp.status_code != 200:
                logger.info("Website fetch returned %s for %s", safe_resp.status_code, target_url)
                return []
            html = safe_resp.text
        except SSRFSecurityError as exc:
            logger.warning("SSRF check blocked website fetch for %s: %s", target_url, exc)
            return []
        except Exception as exc:
            logger.warning("Unexpected error fetching website %s: %s", target_url, exc)
            return []

        soup = BeautifulSoup(html, "html.parser")
        # Remove script and style tags
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()

        page_text = soup.get_text(separator=" ", strip=True).replace("\x00", "")
        # Limit text length
        page_text = page_text[:100000]

        extracted = extract_technologies_from_text(page_text)
        evidence_records: list[EvidenceRecord] = []

        for canonical_name, category, excerpt in extracted:
            clean_excerpt = excerpt.replace("\x00", "").strip()
            evidence_records.append(
                EvidenceRecord(
                    source_url=target_url,
                    evidence_text=f"Official website context: {clean_excerpt}",
                    source_type="website",
                    evidence_label="officially_stated",
                    raw_technology_name=canonical_name,
                    canonical_technology_name=canonical_name,
                    category=category,
                    team_context="Company Web Property",
                    extraction_method="website_text_keyword_match",
                )
            )

        return evidence_records
