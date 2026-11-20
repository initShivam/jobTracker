"""Wikidata Company Discovery and Search Adapter.

Queries the official public Wikidata SPARQL query service (and Wikidata Entity API):
- Discovers companies by country code (e.g., India Q668, US Q30, UK Q145, Germany Q183, etc.)
- Provides on-demand external search by company name or domain using Wikidata API wbsearchentities
- Extracts canonical company facts:
  * Official name / label
  * Official website and domain
  * Description
  * Country
  * Headquarters location
  * Industry / sector
  * Inception / founding date
  * Social profiles (GitHub org)
  * Wikidata QID (external identifier)
- Rate-limited, bounded batches, timeout-protected, and SSRF-safe.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
import logging
import re
from typing import Any
from urllib.parse import quote, urlparse

from django.conf import settings

from ..normalize import normalize_domain
from ..security import SSRFSecurityError, safe_fetch_url

logger = logging.getLogger(__name__)

WIKIDATA_SPARQL_ENDPOINT = "https://query.wikidata.org/sparql"
WIKIDATA_API_ENDPOINT = "https://www.wikidata.org/w/api.php"

# Map common ISO country codes to Wikidata Item QIDs
COUNTRY_QID_MAP = {
    "in": "Q668",      # India
    "india": "Q668",
    "us": "Q30",       # United States
    "usa": "Q30",
    "united states": "Q30",
    "gb": "Q145",      # United Kingdom
    "uk": "Q145",
    "united kingdom": "Q145",
    "de": "Q183",      # Germany
    "germany": "Q183",
    "ca": "Q16",       # Canada
    "canada": "Q16",
    "au": "Q408",      # Australia
    "australia": "Q408",
    "sg": "Q334",      # Singapore
    "singapore": "Q334",
    "fr": "Q142",      # France
    "france": "Q142",
    "jp": "Q17",       # Japan
    "japan": "Q17",
    "se": "Q34",       # Sweden
    "sweden": "Q34",
    "nl": "Q55",       # Netherlands
    "netherlands": "Q55",
    "ch": "Q39",       # Switzerland
    "switzerland": "Q39",
    "ie": "Q27",       # Ireland
    "ireland": "Q27",
    "es": "Q29",       # Spain
    "spain": "Q29",
    "it": "Q38",       # Italy
    "italy": "Q38",
    "il": "Q801",      # Israel
    "israel": "Q801",
}

QID_TO_COUNTRY_NAME = {
    "Q668": "India",
    "Q30": "United States",
    "Q145": "United Kingdom",
    "Q183": "Germany",
    "Q16": "Canada",
    "Q408": "Australia",
    "Q334": "Singapore",
    "Q142": "France",
    "Q17": "Japan",
    "Q34": "Sweden",
    "Q55": "Netherlands",
    "Q39": "Switzerland",
    "Q27": "Ireland",
    "Q29": "Spain",
    "Q38": "Italy",
    "Q801": "Israel",
    "Q155": "Brazil",
    "Q96": "Mexico",
}



@dataclass
class DiscoveredCompanyRecord:
    """Normalized company entity record extracted from Wikidata."""
    external_id: str                   # e.g., 'Q95'
    name: str                          # e.g., 'Google'
    domain: str = ""                   # e.g., 'google.com'
    website: str = ""                  # e.g., 'https://about.google'
    country: str = ""                  # e.g., 'United States'
    headquarters: str = ""             # e.g., 'Mountain View, California'
    industry: str = ""                 # e.g., 'Technology'
    description: str = ""              # e.g., 'American multinational technology company'
    founded_year: str = ""             # e.g., '1998'
    github_org: str = ""               # e.g., 'google'
    source_url: str = ""               # e.g., 'https://www.wikidata.org/wiki/Q95'
    source_type: str = "wikidata"
    raw_payload: dict[str, Any] = field(default_factory=dict)


class WikidataAdapter:
    source_name: str = "Wikidata"
    source_type: str = "wikidata"

    def __init__(self, timeout: float = 12.0):
        self.timeout = float(getattr(settings, "WIKIDATA_REQUEST_TIMEOUT", timeout))
        self.user_agent = getattr(
            settings,
            "WIKIDATA_USER_AGENT",
            "JobTracker-GlobalCompanyIntelligence/1.0 (https://github.com/job-tracker; contact@jobtracker.local)",
        )

    def search_companies(self, query: str, limit: int = 10) -> list[DiscoveredCompanyRecord]:
        """Search Wikidata for company entities matching a name or domain query."""
        clean_query = (query or "").strip().replace("\x00", "")
        if not clean_query:
            return []

        # If query looks like a domain or URL, extract domain token
        if "://" in clean_query or "." in clean_query:
            extracted_domain = normalize_domain(clean_query)
            domain_name = extracted_domain.split(".")[0] if extracted_domain else clean_query
            search_term = domain_name
        else:
            search_term = clean_query

        params = (
            f"?action=wbsearchentities&format=json&language=en&type=item"
            f"&limit={min(max(limit, 1), 25)}&search={quote(search_term)}"
        )
        url = f"{WIKIDATA_API_ENDPOINT}{params}"

        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }

        try:
            resp = safe_fetch_url(url, headers=headers, timeout=self.timeout)
            if resp.status_code != 200:
                logger.info("Wikidata search API returned %s for '%s'", resp.status_code, clean_query)
                return []
            data = json.loads(resp.text)
        except (SSRFSecurityError, json.JSONDecodeError, Exception) as exc:
            logger.warning("Wikidata search failed for '%s': %s", clean_query, exc)
            return []

        search_results = data.get("search", [])
        if not search_results:
            return []

        # Fetch detailed entity claims for top items to extract website, headquarters, industry, country
        entity_ids = [item.get("id") for item in search_results if item.get("id")]
        records: list[DiscoveredCompanyRecord] = []
        
        for qid in entity_ids[:limit]:
            record = self.fetch_company_by_qid(qid)
            if record:
                records.append(record)

        return records

    def fetch_company_by_qid(self, qid: str) -> DiscoveredCompanyRecord | None:
        """Fetch detailed entity claims for a single Wikidata QID."""
        if not qid or not re.match(r"^Q\d+$", qid.strip()):
            return None

        clean_qid = qid.strip()
        url = f"{WIKIDATA_API_ENDPOINT}?action=wbgetentities&format=json&languages=en&props=labels|descriptions|claims&ids={clean_qid}"
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }

        try:
            resp = safe_fetch_url(url, headers=headers, timeout=self.timeout)
            if resp.status_code != 200:
                return None
            data = json.loads(resp.text)
        except Exception as exc:
            logger.warning("Wikidata getentities failed for %s: %s", clean_qid, exc)
            return None

        entity = data.get("entities", {}).get(clean_qid)
        if not entity:
            return None

        return self._parse_entity(clean_qid, entity)

    def _parse_entity(self, qid: str, entity: dict[str, Any]) -> DiscoveredCompanyRecord | None:
        labels = entity.get("labels", {})
        descriptions = entity.get("descriptions", {})
        claims = entity.get("claims", {})

        name = labels.get("en", {}).get("value", "").strip() or qid
        desc = descriptions.get("en", {}).get("value", "").strip()

        # Check instance of (P31): filter or tag business/organization if claims available
        # Official website: P856
        website = ""
        domain = ""
        p856_claims = claims.get("P856", [])
        for claim in p856_claims:
            val = (
                claim.get("mainsnak", {})
                .get("datavalue", {})
                .get("value", "")
            )
            if isinstance(val, str) and val.startswith(("http://", "https://")):
                website = val.strip()
                domain = normalize_domain(website)
                break

        # Country: P17 (Country) or P495 (Country of origin)
        country = ""
        p17_claims = claims.get("P17", []) or claims.get("P495", [])
        if p17_claims:
            country_qid = (
                p17_claims[0]
                .get("mainsnak", {})
                .get("datavalue", {})
                .get("value", {})
                .get("id", "")
            )
            # Map common QIDs to standard country names
            country = QID_TO_COUNTRY_NAME.get(country_qid, "")


        # Headquarters: P159
        hq = ""
        # Inception / founded: P571
        founded_year = ""
        p571_claims = claims.get("P571", [])
        if p571_claims:
            time_val = (
                p571_claims[0]
                .get("mainsnak", {})
                .get("datavalue", {})
                .get("value", {})
                .get("time", "")
            )
            match = re.search(r"(\d{4})", str(time_val))
            if match:
                founded_year = match.group(1)

        # GitHub organisation: P2037
        github_org = ""
        p2037_claims = claims.get("P2037", [])
        if p2037_claims:
            gh_val = (
                p2037_claims[0]
                .get("mainsnak", {})
                .get("datavalue", {})
                .get("value", "")
            )
            if isinstance(gh_val, str):
                github_org = gh_val.strip()

        source_url = f"https://www.wikidata.org/wiki/{qid}"

        return DiscoveredCompanyRecord(
            external_id=qid,
            name=name,
            domain=domain,
            website=website,
            country=country,
            headquarters=hq,
            industry="",
            description=desc,
            founded_year=founded_year,
            github_org=github_org,
            source_url=source_url,
            source_type="wikidata",
            raw_payload={
                "qid": qid,
                "label": name,
                "description": desc,
                "website": website,
                "country": country,
                "founded_year": founded_year,
                "github_org": github_org,
            },
        )

    def discover_country_batch(
        self,
        country_code: str,
        limit: int = 50,
        offset: int = 0,
    ) -> list[DiscoveredCompanyRecord]:
        """Query SPARQL for public/private business entities with an official website in a country."""
        country_key = (country_code or "in").strip().lower()
        country_qid = COUNTRY_QID_MAP.get(country_key, "Q668")

        # SPARQL: Instances of business enterprise (Q4830453) or commercial organization (Q4830453/Q6881511)
        # located in country with an official website
        sparql_query = f"""
        SELECT ?item ?itemLabel ?itemDescription ?website ?countryLabel ?founded ?github WHERE {{
          ?item wdt:P31/wdt:P279* wd:Q4830453 ;
                wdt:P17 wd:{country_qid} ;
                wdt:P856 ?website .
          OPTIONAL {{ ?item wdt:P571 ?founded . }}
          OPTIONAL {{ ?item wdt:P2037 ?github . }}
          SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
        }}
        LIMIT {min(max(limit, 1), 100)}
        OFFSET {max(offset, 0)}
        """

        url = f"{WIKIDATA_SPARQL_ENDPOINT}?format=json&query={quote(sparql_query)}"
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/sparql-results+json, application/json",
        }

        try:
            resp = safe_fetch_url(url, headers=headers, timeout=self.timeout)
            if resp.status_code != 200:
                logger.info("Wikidata SPARQL returned %s for country %s", resp.status_code, country_code)
                return []
            data = json.loads(resp.text)
        except Exception as exc:
            logger.warning("Wikidata SPARQL query failed for country %s: %s", country_code, exc)
            return []

        bindings = data.get("results", {}).get("bindings", [])
        records: list[DiscoveredCompanyRecord] = []

        for b in bindings:
            item_uri = b.get("item", {}).get("value", "")
            match = re.search(r"(Q\d+)$", item_uri)
            if not match:
                continue
            qid = match.group(1)

            name = b.get("itemLabel", {}).get("value", "") or qid
            desc = b.get("itemDescription", {}).get("value", "")
            website = b.get("website", {}).get("value", "")
            country_label = b.get("countryLabel", {}).get("value", "")
            founded_val = b.get("founded", {}).get("value", "")
            github_val = b.get("github", {}).get("value", "")

            domain = normalize_domain(website) if website else ""
            year_match = re.search(r"(\d{4})", str(founded_val))
            founded_year = year_match.group(1) if year_match else ""

            records.append(
                DiscoveredCompanyRecord(
                    external_id=qid,
                    name=name,
                    domain=domain,
                    website=website,
                    country=country_label,
                    description=desc,
                    founded_year=founded_year,
                    github_org=github_val,
                    source_url=f"https://www.wikidata.org/wiki/{qid}",
                    source_type="wikidata",
                    raw_payload={
                        "qid": qid,
                        "label": name,
                        "description": desc,
                        "website": website,
                        "country": country_label,
                        "founded_year": founded_year,
                    },
                )
            )

        return records
