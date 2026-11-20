"""Identity resolution service for Global Company Intelligence.

Implements staged resolution:
1. Exact normalized domain match.
2. Exact external source identifier match (via CompanySourceRecord).
3. Exact normalized name + country match.
4. Ambiguous candidate suggestions (never auto-merge solely on similar names).
5. Safeguards to preserve parent companies, subsidiaries, and distinct entities.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Iterable

from django.db.models import Q

from applications.models import Company, CompanySourceRecord, DataSource
from .normalize import normalize_domain

# Common company suffixes across jurisdictions to strip during name normalization
LEGAL_SUFFIXES = {
    "inc", "incorporated",
    "corp", "corporation",
    "llc", "l.l.c.",
    "ltd", "limited",
    "pvt ltd", "private limited", "pvt. ltd.", "pvt. ltd",
    "gmbh",
    "ag",
    "sa", "s.a.",
    "bv", "b.v.",
    "plc", "p.l.c.",
    "co", "company",
}

# Domain prefixes that do not differentiate companies
GENERIC_SUBDOMAINS = {"www", "m", "mobile", "app", "api", "web", "careers", "jobs", "about"}


def normalize_company_name(name: str) -> str:
    """Normalize company name for comparison:
    - Lowercase, strip accents/whitespace
    - Remove punctuation
    - Strip common legal suffixes (Inc, LLC, Ltd, Pvt Ltd, etc.)
    """
    if not name:
        return ""
    
    cleaned = name.lower().strip().replace("\x00", "")
    # Remove characters other than alphanumeric and whitespace
    cleaned = re.sub(r"[^\w\s]", " ", cleaned)
    tokens = [t for t in cleaned.split() if t]
    
    # Check if trailing tokens form a legal suffix
    if len(tokens) >= 2 and f"{tokens[-2]} {tokens[-1]}" in LEGAL_SUFFIXES:
        tokens = tokens[:-2]
    elif tokens and tokens[-1] in LEGAL_SUFFIXES:
        tokens = tokens[:-1]
        
    return " ".join(tokens)


@dataclass
class IdentityCandidate:
    """Candidate match when identity resolution is ambiguous."""
    company_id: int
    name: str
    domain: str
    country: str
    match_reason: str
    confidence: float


@dataclass
class ResolutionResult:
    """Outcome of company identity resolution."""
    matched_company: Company | None = None
    is_new: bool = False
    is_ambiguous: bool = False
    match_type: str = "none"  # "exact_domain", "source_record", "name_country", "candidate_review", "none"
    candidates: list[IdentityCandidate] = field(default_factory=list)
    confidence: float = 0.0


class CompanyIdentityResolver:
    """Staged resolution engine for matching external/user records to canonical Company models."""

    @staticmethod
    def resolve(
        *,
        domain: str | None = None,
        source_name: str | None = None,
        external_record_id: str | None = None,
        name: str | None = None,
        country: str | None = None,
    ) -> ResolutionResult:
        """Resolve a company identity through deterministic stages:
        Stage 1: Exact normalized primary domain.
        Stage 2: External data source and unique record ID.
        Stage 3: Exact normalized name + country.
        Stage 4: Ambiguity detection and candidate generation (no silent merge).
        """
        norm_domain = normalize_domain(domain or "") if domain else ""
        norm_name = normalize_company_name(name or "")
        norm_country = (country or "").strip().lower()

        # Ignore internal or pseudo-domains like "foo.internal" for external matching
        is_real_domain = norm_domain and not norm_domain.endswith(".internal") and "." in norm_domain

        # Stage 1: Exact Domain Match
        if is_real_domain:
            company = Company.objects.filter(domain__iexact=norm_domain).first()
            if company:
                return ResolutionResult(
                    matched_company=company,
                    is_new=False,
                    is_ambiguous=False,
                    match_type="exact_domain",
                    confidence=1.0,
                )

        # Stage 2: External Source Record Match (e.g. Wikidata QID or OpenCorporates ID)
        if source_name and external_record_id:
            src_rec = CompanySourceRecord.objects.filter(
                data_source__source_type=source_name,
                external_record_id=str(external_record_id).strip(),
            ).select_related("company").first()
            if src_rec:
                return ResolutionResult(
                    matched_company=src_rec.company,
                    is_new=False,
                    is_ambiguous=False,
                    match_type="source_record",
                    confidence=1.0,
                )

        # Stage 3: Exact Normalized Name + Country Match
        if norm_name and norm_country:
            # Query candidate companies with same country
            same_country_companies = Company.objects.filter(
                country__iexact=norm_country
            )
            for c in same_country_companies:
                if normalize_company_name(c.name) == norm_name:
                    # Verified match within the same national jurisdiction
                    return ResolutionResult(
                        matched_company=c,
                        is_new=False,
                        is_ambiguous=False,
                        match_type="name_country",
                        confidence=0.90,
                    )

        # Stage 4: Ambiguity and Candidate Detection (Rule: NEVER silently auto-merge solely on similar names)
        # Note: If a verified distinct domain was checked in Stage 1 and did not match any company,
        # but a company in a DIFFERENT country shares a similar/identical name, that company is an
        # entity in another country or brand. If the search did NOT have a domain, or if the name
        # is ambiguous, we return candidates. If both distinct domain AND country are explicitly specified,
        # it is a clearly distinct entity.
        candidates: list[IdentityCandidate] = []
        if norm_name:
            # If a verified real domain was provided and not found in Stage 1,
            # and country is provided, check if existing companies with similar names are in different countries.
            # If so and distinct domain is proven, it's a new distinct entity rather than an ambiguous conflict.
            if is_real_domain and norm_country:
                # Distinct domain and explicit country proven; not an ambiguous collision
                return ResolutionResult(
                    matched_company=None,
                    is_new=True,
                    is_ambiguous=False,
                    match_type="none",
                    confidence=0.0,
                )

            # Look for exact or prefix name matches across any country or without country
            possible_companies = Company.objects.filter(
                Q(name__icontains=norm_name) | Q(domain__icontains=norm_name)
            )[:10]

            for comp in possible_companies:
                comp_norm_name = normalize_company_name(comp.name)
                # If exact name match across DIFFERENT countries, must be flagged ambiguous
                if comp_norm_name == norm_name:
                    diff_country = (comp.country or "").lower() != norm_country if (comp.country and norm_country) else False
                    reason = f"Identical normalized name but different/unspecified country ('{comp.country or 'unknown'}' vs '{norm_country or 'unknown'}')" if diff_country else "Identical name with missing domain/country proof"
                    candidates.append(
                        IdentityCandidate(
                            company_id=comp.pk,
                            name=comp.name,
                            domain=comp.domain,
                            country=comp.country,
                            match_reason=reason,
                            confidence=0.50,
                        )
                    )
                elif norm_name in comp_norm_name or comp_norm_name in norm_name:
                    candidates.append(
                        IdentityCandidate(
                            company_id=comp.pk,
                            name=comp.name,
                            domain=comp.domain,
                            country=comp.country,
                            match_reason=f"Partial/similar name match ('{comp.name}')",
                            confidence=0.35,
                        )
                    )

        if candidates:
            return ResolutionResult(
                matched_company=None,
                is_new=False,
                is_ambiguous=True,
                match_type="candidate_review",
                candidates=candidates,
                confidence=0.0,
            )

        # No match found — suitable for creating a new provisional company record
        return ResolutionResult(
            matched_company=None,
            is_new=True,
            is_ambiguous=False,
            match_type="none",
            confidence=0.0,
        )


def link_company_source_record(
    company: Company,
    source_type: str,
    external_record_id: str,
    source_url: str = "",
    raw_payload: dict[str, Any] | None = None,
    source_name: str | None = None,
) -> CompanySourceRecord:
    """Link an external source record to a Company idempotently."""
    source_obj, _ = DataSource.objects.get_or_create(
        source_type=source_type,
        defaults={
            "name": source_name or source_type.replace("_", " ").title(),
            "enabled": True,
        },
    )
    rec, created = CompanySourceRecord.objects.update_or_create(
        data_source=source_obj,
        external_record_id=str(external_record_id).strip(),
        defaults={
            "company": company,
            "source_url": (source_url or "")[:1000],
            "raw_payload": raw_payload or {},
        },
    )
    return rec
