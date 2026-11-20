"""Job Description Adapter — extracts technology evidence from existing JobPosting records."""

from __future__ import annotations

import logging
from typing import Any

from django.db.models import Q

from applications.models import JobPosting, JobTechnology, Technology
from ..base import CompanySourceAdapter, EvidenceRecord
from ..normalize import extract_technologies_from_text, normalize_domain, normalize_technology_name


logger = logging.getLogger(__name__)


class JobDescriptionAdapter(CompanySourceAdapter):
    source_name: str = "Job Descriptions"
    source_type: str = "job_description"

    def is_available(self) -> bool:
        return True

    def collect(self, company: Any) -> list[EvidenceRecord]:
        """Extract technologies from stored job postings associated with the company."""
        domain = company.domain.lower().strip()
        name = company.name.lower().strip()

        # Query postings matching company domain or name
        postings = JobPosting.objects.filter(
            Q(company_name__iexact=company.name)
            | Q(canonical_url__icontains=domain)
            | Q(original_url__icontains=domain)
        ).filter(is_active=True)[:50]

        evidence_records: list[EvidenceRecord] = []
        seen_tech_posting: set[tuple[str, int]] = set()

        # Pre-fetch existing technologies into an in-memory cache to avoid N+1 remote DB queries
        tech_cache = {t.name: t for t in Technology.objects.all()}
        existing_jt = set(
            JobTechnology.objects.filter(posting__in=postings).values_list("posting_id", "technology__name")
        )

        for posting in postings:
            full_text = f"{posting.title}\n{posting.description}".replace("\x00", "")
            extracted = extract_technologies_from_text(full_text)

            for canonical_name, category, excerpt in extracted:
                clean_name = canonical_name.replace("\x00", "").strip()
                key = (clean_name, posting.pk)
                if key in seen_tech_posting:
                    continue
                seen_tech_posting.add(key)

                # Check if requirement is explicitly marked required in description
                is_req = any(
                    phrase in full_text.lower()
                    for phrase in (
                        f"required: {clean_name.lower()}",
                        f"must have {clean_name.lower()}",
                        f"proficient in {clean_name.lower()}",
                    )
                )

                # Record or get canonical Technology model row using in-memory cache
                tech_obj = tech_cache.get(clean_name)
                if not tech_obj:
                    tech_obj, _ = Technology.objects.get_or_create(
                        name=clean_name,
                        defaults={"category": category},
                    )
                    tech_cache[clean_name] = tech_obj

                if (posting.pk, clean_name) not in existing_jt:
                    JobTechnology.objects.update_or_create(
                        posting=posting,
                        technology=tech_obj,
                        defaults={
                            "is_required": is_req,
                            "evidence_text": excerpt[:500].replace("\x00", ""),
                        },
                    )
                    existing_jt.add((posting.pk, clean_name))

                evidence_records.append(
                    EvidenceRecord(
                        source_url=(posting.original_url or posting.canonical_url or "").replace("\x00", ""),
                        evidence_text=f"Role: {posting.title}. Context: {excerpt}".replace("\x00", ""),
                        source_type="job_description",
                        evidence_label="job_derived",
                        raw_technology_name=clean_name,
                        canonical_technology_name=clean_name,
                        category=category,
                        team_context=f"Role: {posting.title}".replace("\x00", ""),
                        source_published_at=posting.posted_at,
                        extraction_method="job_posting_keyword_match",
                    )
                )

        return evidence_records
