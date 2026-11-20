"""Engineering Blog Adapter — parses RSS/Atom feeds and technical publications."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup
from django.conf import settings

from ..base import CompanySourceAdapter, EvidenceRecord
from ..normalize import extract_technologies_from_text
from ..security import SSRFSecurityError, safe_fetch_url


logger = logging.getLogger(__name__)


class EngineeringBlogAdapter(CompanySourceAdapter):
    source_name: str = "Engineering Blog / Technical Publications"
    source_type: str = "engineering_blog"

    def is_available(self) -> bool:
        return True

    def collect(self, company: Any) -> list[EvidenceRecord]:
        blog_url = company.engineering_blog_url.strip() if company.engineering_blog_url else ""
        if not blog_url:
            return []

        headers = {
            "User-Agent": "JobTracker-CompanyIntelligence/1.0",
            "Accept": "application/rss+xml, application/atom+xml, text/xml, text/html, */*",
        }
        timeout = float(getattr(settings, "COMPANY_INTELLIGENCE_REQUEST_TIMEOUT", 10.0))

        try:
            safe_resp = safe_fetch_url(blog_url, headers=headers, timeout=timeout, max_bytes=1024 * 1024)
            if safe_resp.status_code != 200:
                return []
            content = safe_resp.text
        except SSRFSecurityError as exc:
            logger.warning("SSRF check blocked engineering blog fetch for %s: %s", blog_url, exc)
            return []
        except Exception as exc:
            logger.info("Engineering blog fetch failed for %s: %s", blog_url, exc)
            return []

        evidence_records: list[EvidenceRecord] = []

        # Try parsing as RSS / XML first
        try:
            root = ET.fromstring(content)
            # Find RSS items or Atom entries
            items = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
            for item in items[:15]:
                title = item.findtext("title") or item.findtext("{http://www.w3.org/2005/Atom}title") or ""
                desc = (
                    item.findtext("description")
                    or item.findtext("{http://www.w3.org/2005/Atom}summary")
                    or item.findtext("{http://www.w3.org/2005/Atom}content")
                    or ""
                )
                link = item.findtext("link") or item.findtext("{http://www.w3.org/2005/Atom}link") or blog_url

                pub_date = None
                pub_date_str = item.findtext("pubDate") or item.findtext("{http://www.w3.org/2005/Atom}updated")
                if pub_date_str:
                    try:
                        # Common ISO or RFC format fallback
                        pub_date = datetime.fromisoformat(pub_date_str.replace("Z", "+00:00"))
                    except Exception:
                        pass

                clean_text = f"{title}\n{desc}"
                extracted = extract_technologies_from_text(clean_text)
                for canonical_name, category, excerpt in extracted:
                    evidence_records.append(
                        EvidenceRecord(
                            source_url=link,
                            evidence_text=f"Engineering blog post '{title}': {excerpt}",
                            source_type="engineering_blog",
                            evidence_label="officially_stated",
                            raw_technology_name=canonical_name,
                            canonical_technology_name=canonical_name,
                            category=category,
                            team_context="Engineering Publication",
                            source_published_at=pub_date,
                            extraction_method="engineering_blog_feed",
                        )
                    )
            if evidence_records:
                return evidence_records
        except ET.ParseError:
            pass

        # Fallback: Parse HTML if not valid XML RSS
        soup = BeautifulSoup(content, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        page_text = soup.get_text(separator=" ", strip=True).replace("\x00", "")[:50000]
        extracted = extract_technologies_from_text(page_text)
        for canonical_name, category, excerpt in extracted:
            evidence_records.append(
                EvidenceRecord(
                    source_url=blog_url,
                    evidence_text=f"Engineering blog page excerpt: {excerpt}",
                    source_type="engineering_blog",
                    evidence_label="officially_stated",
                    raw_technology_name=canonical_name,
                    canonical_technology_name=canonical_name,
                    category=category,
                    team_context="Engineering Blog",
                    extraction_method="engineering_blog_html",
                )
            )

        return evidence_records
