"""End-to-end pipeline orchestrator for Company Technology Intelligence."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from django.contrib.auth import get_user_model
from django.core.cache import cache

from applications.models import (
    Company,
    CompanyFact,
    CompanyIntel,
    CompanyTechnology,
    ResearchRun,
    Technology,
    TechnologyEvidence,
)
from .adapters.engineering_blog import EngineeringBlogAdapter
from .adapters.github import GitHubAdapter
from .adapters.job_description import JobDescriptionAdapter
from .adapters.website import WebsiteAdapter
from .adapters.wikidata import WikidataAdapter
from .base import CompanySourceAdapter, EvidenceRecord
from .deduplicate import aggregate_and_deduplicate
from .normalize import normalize_domain


logger = logging.getLogger(__name__)

JOB_AGGREGATOR_DOMAINS: set[str] = {
    "adzuna.com",
    "adzuna.in",
    "adzuna.co.uk",
    "adzuna.fr",
    "adzuna.de",
    "adzuna.ca",
    "adzuna.com.au",
    "indeed.com",
    "indeed.co.in",
    "linkedin.com",
    "glassdoor.com",
    "glassdoor.co.in",
    "ziprecruiter.com",
    "jooble.org",
    "monster.com",
    "dice.com",
    "simplyhired.com",
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "workday.com",
    "smartrecruiters.com",
    "bamboohr.com",
    "workable.com",
}


def get_default_adapters() -> list[CompanySourceAdapter]:
    """Instantiate standard intelligence adapters."""
    return [
        JobDescriptionAdapter(),
        GitHubAdapter(),
        WebsiteAdapter(),
        EngineeringBlogAdapter(),
    ]


def is_company_stale(company: Company) -> bool:
    """Return True if company technology research is missing or older than the configured refresh window."""
    if not company.last_researched_at:
        return True
    refresh_hours = float(getattr(settings, "COMPANY_INTELLIGENCE_REFRESH_HOURS", 168.0))
    cutoff = timezone.now() - timedelta(hours=refresh_hours)
    return company.last_researched_at < cutoff


def _enrich_company_facts(company: Company) -> None:
    """Ensure CompanyFact records exist for core properties (country, headquarters, description, website)."""
    facts_to_sync = []
    if company.country:
        facts_to_sync.append(("country", company.country, company.country))
    if company.headquarters:
        facts_to_sync.append(("headquarters", company.headquarters, company.headquarters))
    if company.industry:
        facts_to_sync.append(("industry", company.industry, company.industry))
    if company.description:
        facts_to_sync.append(("description", company.description[:1000], company.description))

    for fact_type, norm_val, orig_val in facts_to_sync:
        CompanyFact.objects.get_or_create(
            company=company,
            fact_type=fact_type,
            defaults={
                "fact_value": norm_val,
                "original_value": orig_val,
                "source_url": company.website or f"https://{company.domain}",
                "source_type": "website",
                "evidence_text": f"Direct company profile attribute: {fact_type}",
                "confidence": 0.850,
                "verification_status": "verified_source",
            },
        )

    """Identify or create a canonical Company record from a JobPosting."""
    raw_name = (posting.company_name or "").strip()
    if raw_name:
        existing = Company.objects.filter(name__iexact=raw_name).first()
        if existing:
            return existing

    domain = normalize_domain(posting.canonical_url or posting.original_url or "")
    is_aggregator = any(
        domain == agg or domain.endswith("." + agg)
        for agg in JOB_AGGREGATOR_DOMAINS
    )

def get_or_create_company_from_job(posting: Any) -> Company:
    """Identify or create a canonical Company record from a JobPosting."""
    raw_name = (posting.company_name or "").strip()
    if raw_name:
        existing = Company.objects.filter(name__iexact=raw_name).first()
        if existing:
            return existing

    domain = normalize_domain(posting.canonical_url or posting.original_url or "")
    is_aggregator = any(
        domain == agg or domain.endswith("." + agg)
        for agg in JOB_AGGREGATOR_DOMAINS
    )

    clean_name = "".join(c for c in raw_name.lower() if c.isalnum() or c in "-_") or "company"
    if not domain or is_aggregator:
        domain = f"{clean_name}.internal"
        website = ""
    else:
        website = f"https://{domain}" if "." in domain and not domain.endswith(".internal") else ""

    company, _ = Company.objects.get_or_create(
        domain=domain,
        defaults={
            "name": raw_name or "Unknown Company",
            "website": website,
            "identity_status": "provisional",
            "provisional_source": "job_description",
        },
    )
    return company


def research_company(
    company: Company,
    adapters: list[CompanySourceAdapter] | None = None,
    *,
    force: bool = False,
    user_id: int | None = None,
    user: Any | None = None,
) -> dict[str, Any]:
    """Execute collection, normalization, confidence scoring, and persistence for one company."""
    if not getattr(settings, "COMPANY_INTELLIGENCE_ENABLED", True) and not force:
        return {"status": "disabled", "company": company.name}

    if user is None and user_id is not None:
        user_model = get_user_model()
        user = user_model.objects.filter(pk=user_id).first()

    adapters = adapters or get_default_adapters()
    started_at = timezone.now()

    audit = ResearchRun.objects.create(
        company=company,
        user=user,
        status="running",
        started_at=started_at,
    )

    all_evidence: list[EvidenceRecord] = []
    sources_attempted: list[str] = []
    sources_succeeded: list[str] = []
    errors: list[str] = []

    for adapter in adapters:
        sources_attempted.append(adapter.source_name)
        try:
            records = adapter.collect(company)
            all_evidence.extend(records)
            sources_succeeded.append(adapter.source_name)
        except Exception as exc:
            logger.exception("Adapter %s failed for %s", adapter.source_name, company.name)
            errors.append(f"{adapter.source_name}: {str(exc)}")

    aggregated = aggregate_and_deduplicate(all_evidence)

    evidence_created_count = 0
    with transaction.atomic():
        # Pre-fetch existing technologies to eliminate N+1 round-trips
        tech_names = [
            (item.technology_name or "").replace("\x00", "").strip()
            for item in aggregated
            if (item.technology_name or "").replace("\x00", "").strip()
        ]
        tech_cache = {t.name: t for t in Technology.objects.filter(name__in=tech_names)}

        # Pre-fetch existing company technologies
        comp_tech_cache = {
            ct.technology_id: ct
            for ct in CompanyTechnology.objects.filter(company=company)
        }

        for item in aggregated:
            tech_name = (item.technology_name or "").replace("\x00", "").strip()
            if not tech_name:
                continue

            tech_obj = tech_cache.get(tech_name)
            if not tech_obj:
                tech_obj, _ = Technology.objects.get_or_create(
                    name=tech_name,
                    defaults={"category": item.category},
                )
                tech_cache[tech_name] = tech_obj

            comp_tech = comp_tech_cache.get(tech_obj.pk)
            if comp_tech:
                comp_tech.evidence_label = item.evidence_label
                comp_tech.confidence = item.confidence
                comp_tech.status = item.status
                comp_tech.team_context = (item.team_context or "").replace("\x00", "")[:200]
                comp_tech.save(update_fields=["evidence_label", "confidence", "status", "team_context", "last_verified_at"])
            else:
                comp_tech = CompanyTechnology.objects.create(
                    company=company,
                    technology=tech_obj,
                    evidence_label=item.evidence_label,
                    confidence=item.confidence,
                    status=item.status,
                    team_context=(item.team_context or "").replace("\x00", "")[:200],
                )
                comp_tech_cache[tech_obj.pk] = comp_tech

            for ev in item.evidence_list:
                clean_source_url = (ev.source_url or "").replace("\x00", "")[:1000]
                clean_evidence_text = (ev.evidence_text or "").replace("\x00", "")
                clean_team_ctx = (ev.team_context or "").replace("\x00", "")[:200]
                clean_method = (ev.extraction_method or "").replace("\x00", "")[:50]

                _, created = TechnologyEvidence.objects.get_or_create(
                    company_technology=comp_tech,
                    source_url=clean_source_url,
                    evidence_text=clean_evidence_text,
                    defaults={
                        "source_type": ev.source_type,
                        "evidence_label": ev.evidence_label,
                        "team_context": clean_team_ctx,
                        "source_published_at": ev.source_published_at,
                        "extraction_method": clean_method,
                    },
                )
                if created:
                    evidence_created_count += 1

        # Enrich and sync general company facts if missing
        try:
            _enrich_company_facts(company)
        except Exception as exc:
            logger.info("Fact enrichment error for %s: %s", company.name, exc)

        company.last_researched_at = timezone.now()
        company.save(update_fields=["last_researched_at", "updated_at"])

    final_status = "succeeded" if not errors else ("partial" if sources_succeeded else "failed")
    audit.status = final_status
    audit.sources_attempted = sources_attempted
    audit.sources_succeeded = sources_succeeded
    audit.technologies_found = len(aggregated)
    audit.evidence_added = evidence_created_count
    audit.errors = [str(err).replace("\x00", "")[:500] for err in errors[:10]]
    audit.completed_at = timezone.now()
    audit.save(
        update_fields=[
            "status",
            "sources_attempted",
            "sources_succeeded",
            "technologies_found",
            "evidence_added",
            "errors",
            "completed_at",
        ]
    )

    result_payload = {
        "status": final_status,
        "company_id": company.pk,
        "company_name": company.name,
        "technologies_found": len(aggregated),
        "evidence_added": evidence_created_count,
        "sources_succeeded": sources_succeeded,
        "errors": errors,
    }

    if user:
        cache_key = f"user:{user.pk}:company_intel:{company.name.lower().replace(' ', '_')}"
        try:
            cache.set(cache_key, result_payload, timeout=3600)
        except Exception as cache_exc:
            logger.debug("Could not cache user company intel: %s", cache_exc)

        try:
            CompanyIntel.objects.update_or_create(
                user=user,
                company=company,
                defaults={
                    "company_name": company.name,
                    "research_data": result_payload,
                },
            )
        except Exception as db_exc:
            logger.warning("Could not persist CompanyIntel for user %s: %s", user.pk, db_exc)

    return result_payload
