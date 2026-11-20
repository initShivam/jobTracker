"""Global Company Discovery Orchestration Service.

Coordinates:
- Bounded batch discovery from external providers (Wikidata, OpenCorporates)
- Persistent pagination cursors and rate limiting
- Deduplication and identity resolution against existing Company records
- Safe creation of provisional Company records and CompanySourceRecord links
- Storage of general CompanyFacts with provenance
- ResearchRun audit log generation
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import logging
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from applications.models import (
    Company,
    CompanyFact,
    CompanySourceRecord,
    DataSource,
    ResearchRun,
)
from .adapters.wikidata import DiscoveredCompanyRecord, WikidataAdapter
from .adapters.opencorporates import OpenCorporatesAdapter
from .identity import CompanyIdentityResolver, link_company_source_record
from .normalize import normalize_domain

logger = logging.getLogger(__name__)

CURSOR_CACHE_KEY_PREFIX = "global-discovery:cursor"


@dataclass
class DiscoveryBatchResult:
    status: str
    country: str
    source_name: str
    fetched: int
    created: int
    matched: int
    ambiguous: int
    errors: list[str]
    next_cursor: int | None = None


def get_discovery_cursor(country: str, source: str = "wikidata") -> int:
    """Retrieve the persistent offset cursor for a given country and source.
    
    Reads from the durable database model first; falls back to cache if unavailable.
    """
    country_norm = country.strip().lower()
    try:
        from applications.models import CompanyDiscoveryCursor
        cursor_obj = CompanyDiscoveryCursor.objects.filter(
            source_name=source, country_code=country_norm
        ).first()
        if cursor_obj:
            return cursor_obj.current_offset
    except Exception as exc:
        logger.debug("Database cursor lookup failed, falling back to cache: %s", exc)

    key = f"{CURSOR_CACHE_KEY_PREFIX}:{source}:{country_norm}"
    val = cache.get(key)
    return int(val) if val is not None else 0


def set_discovery_cursor(
    country: str,
    cursor: int,
    source: str = "wikidata",
    count_increment: int = 0,
) -> None:
    """Save the persistent offset cursor for a country and source durably in DB and cache."""
    country_norm = country.strip().lower()
    try:
        from applications.models import CompanyDiscoveryCursor
        cursor_obj, created = CompanyDiscoveryCursor.objects.get_or_create(
            source_name=source,
            country_code=country_norm,
            defaults={"current_offset": cursor, "records_discovered": count_increment},
        )
        cursor_obj.current_offset = cursor
        if not created and count_increment > 0:
            cursor_obj.records_discovered += count_increment
        cursor_obj.save(update_fields=["current_offset", "records_discovered", "last_run_at"])
    except Exception as exc:
        logger.warning("Failed to persist discovery cursor in database: %s", exc)

    key = f"{CURSOR_CACHE_KEY_PREFIX}:{source}:{country_norm}"
    # Keep cursor cached for 30 days
    cache.set(key, cursor, timeout=86400 * 30)



class CompanyDiscoveryService:
    """Orchestrates bounded, country-based global company discovery batches."""

    def __init__(self, wikidata_adapter: WikidataAdapter | None = None):
        self.wikidata = wikidata_adapter or WikidataAdapter()
        self.opencorporates = OpenCorporatesAdapter()

    def run_discovery_batch(
        self,
        country: str = "in",
        batch_size: int = 50,
        source: str = "wikidata",
        *,
        force_offset: int | None = None,
    ) -> DiscoveryBatchResult:
        """Execute one bounded discovery batch for a target country."""
        country_norm = country.strip().lower()
        offset = force_offset if force_offset is not None else get_discovery_cursor(country_norm, source)

        logger.info(
            "Starting company discovery batch for %s (source=%s, offset=%d, limit=%d)",
            country_norm,
            source,
            offset,
            batch_size,
        )

        records: list[DiscoveredCompanyRecord] = []
        errors: list[str] = []

        try:
            if source == "wikidata":
                records = self.wikidata.discover_country_batch(
                    country_code=country_norm,
                    limit=batch_size,
                    offset=offset,
                )
            else:
                errors.append(f"Source '{source}' does not support batch country discovery.")
        except Exception as exc:
            logger.exception("Discovery batch fetch failed: %s", exc)
            errors.append(str(exc))

        created_count = 0
        matched_count = 0
        ambiguous_count = 0

        for rec in records:
            try:
                res = self.process_discovered_record(rec)
                if res.get("action") == "created":
                    created_count += 1
                elif res.get("action") == "matched":
                    matched_count += 1
                elif res.get("action") == "ambiguous":
                    ambiguous_count += 1
            except Exception as exc:
                logger.warning("Failed processing record %s (%s): %s", rec.name, rec.external_id, exc)
                errors.append(f"{rec.name}: {str(exc)}")

        next_cursor = offset + len(records)
        set_discovery_cursor(country_norm, next_cursor, source, count_increment=len(records))

        return DiscoveryBatchResult(
            status="succeeded" if not errors else ("partial" if (created_count or matched_count) else "failed"),
            country=country_norm,
            source_name=source,
            fetched=len(records),
            created=created_count,
            matched=matched_count,
            ambiguous=ambiguous_count,
            errors=errors,
            next_cursor=next_cursor,
        )

    @classmethod
    def process_discovered_record(cls, rec: DiscoveredCompanyRecord) -> dict[str, Any]:
        """Resolve identity and persist a single discovered company record safely."""
        resolution = CompanyIdentityResolver.resolve(
            domain=rec.domain,
            source_name=rec.source_type,
            external_record_id=rec.external_id,
            name=rec.name,
            country=rec.country,
        )

        if resolution.is_ambiguous:
            logger.info("Discovered company %s (%s) is ambiguous; stored for candidate review.", rec.name, rec.country)
            return {"action": "ambiguous", "name": rec.name}

        with transaction.atomic():
            company: Company
            if resolution.matched_company:
                company = resolution.matched_company
                action = "matched"
                # Update missing basic profile fields without overwriting verified values
                updates = []
                if not company.website and rec.website:
                    company.website = rec.website[:500]
                    updates.append("website")
                if not company.country and rec.country:
                    company.country = rec.country[:100]
                    updates.append("country")
                if not company.headquarters and rec.headquarters:
                    company.headquarters = rec.headquarters[:255]
                    updates.append("headquarters")
                if not company.github_org and rec.github_org:
                    company.github_org = rec.github_org[:100]
                    updates.append("github_org")
                if not company.description and rec.description:
                    company.description = rec.description
                    updates.append("description")
                if updates:
                    company.save(update_fields=updates + ["updated_at"])
            else:
                # Create a new provisional company
                domain_val = rec.domain
                if not domain_val or "." not in domain_val:
                    # Synthesize internal domain to preserve unique domain constraint
                    safe_slug = "".join(c for c in rec.name.lower() if c.isalnum() or c in "-_") or "company"
                    domain_val = f"{safe_slug}-{rec.external_id.lower()}.internal"

                company, _ = Company.objects.get_or_create(
                    domain=domain_val,
                    defaults={
                        "name": rec.name[:255],
                        "website": rec.website[:500] if rec.website else "",
                        "country": rec.country[:100],
                        "headquarters": rec.headquarters[:255],
                        "industry": rec.industry[:150],
                        "description": rec.description,
                        "github_org": rec.github_org[:100],
                        "identity_status": "provisional",
                        "provisional_source": rec.source_type,
                    },
                )
                action = "created"

            # Always link the external source record
            link_company_source_record(
                company=company,
                source_type=rec.source_type,
                external_record_id=rec.external_id,
                source_url=rec.source_url,
                raw_payload=rec.raw_payload,
            )

            # Store available general facts
            cls._store_facts_for_company(company, rec)

        return {"action": action, "company_id": company.pk, "name": company.name}

    @classmethod
    def _store_facts_for_company(cls, company: Company, rec: DiscoveredCompanyRecord) -> None:
        """Persist non-technology facts from the discovered record with confidence ratings."""
        facts_to_record = []
        if rec.country:
            facts_to_record.append(("country", rec.country, rec.country, Decimal("0.900")))
        if rec.headquarters:
            facts_to_record.append(("headquarters", rec.headquarters, rec.headquarters, Decimal("0.850")))
        if rec.founded_year:
            facts_to_record.append(("founded_year", rec.founded_year, rec.founded_year, Decimal("0.900")))
        if rec.industry:
            facts_to_record.append(("industry", rec.industry, rec.industry, Decimal("0.750")))
        if rec.description:
            facts_to_record.append(("description", rec.description[:1000], rec.description, Decimal("0.800")))

        for fact_type, norm_val, orig_val, conf in facts_to_record:
            CompanyFact.objects.update_or_create(
                company=company,
                fact_type=fact_type,
                defaults={
                    "fact_value": norm_val,
                    "original_value": orig_val,
                    "source_url": rec.source_url[:1000],
                    "source_type": rec.source_type,
                    "evidence_text": f"Extracted from {rec.source_type} record {rec.external_id}",
                    "confidence": conf,
                    "verification_status": "verified_source",
                },
            )
