"""Views and REST API endpoints for Global Company Intelligence."""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.core.validators import URLValidator
from django.db.models import Count, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views import View

from applications.models import (
    Company,
    CompanyFact,
    CompanyIntel,
    CompanySourceRecord,
    CompanyTechnology,
    DataSource,
    JobPosting,
    ResearchRun,
    SavedCompany,
    TechnologyEvidence,
    UserActivityLog,
    UserSearchHistory,
)
from applications.services.company_intelligence.adapters.wikidata import (
    DiscoveredCompanyRecord,
    WikidataAdapter,
)
from applications.services.company_intelligence.discovery import CompanyDiscoveryService
from applications.services.company_intelligence.identity import (
    CompanyIdentityResolver,
    link_company_source_record,
)
from applications.services.company_intelligence.normalize import normalize_domain
from applications.services.company_intelligence.pipeline import (
    get_or_create_company_from_job,
    is_company_stale,
    research_company,
)
from applications.tasks import research_company_technology_task
import logging
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie

logger = logging.getLogger(__name__)
_HTTP_URL_VALIDATOR = URLValidator(schemes=["http", "https"])


def _safe_str(value: Any, max_len: int = 255) -> str:
    return value.strip()[:max_len] if isinstance(value, str) else ""


def _safe_http_url(value: Any, max_len: int = 500) -> str:
    url = _safe_str(value, max_len)
    if not url:
        return ""
    try:
        _HTTP_URL_VALIDATOR(url)
    except ValidationError:
        return ""
    return url


# Curated Indian tech hubs and city aliases for search resolution
INDIAN_CITY_ALIASES: dict[str, list[str]] = {
    "bengaluru": ["bengaluru", "bangalore"],
    "bangalore": ["bengaluru", "bangalore"],
    "mumbai": ["mumbai", "bombay"],
    "bombay": ["mumbai", "bombay"],
    "delhi": ["delhi", "new delhi", "delhi ncr"],
    "new delhi": ["delhi", "new delhi", "delhi ncr"],
    "delhi ncr": ["delhi", "new delhi", "delhi ncr"],
    "gurugram": ["gurugram", "gurgaon"],
    "gurgaon": ["gurugram", "gurgaon"],
    "noida": ["noida", "greater noida"],
    "greater noida": ["noida", "greater noida"],
    "hyderabad": ["hyderabad", "secunderabad"],
    "secunderabad": ["hyderabad", "secunderabad"],
    "pune": ["pune", "poona"],
    "poona": ["pune", "poona"],
    "chennai": ["chennai", "madras"],
    "madras": ["chennai", "madras"],
    "kolkata": ["kolkata", "calcutta"],
    "calcutta": ["kolkata", "calcutta"],
    "ahmedabad": ["ahmedabad", "amdavad"],
    "amdavad": ["ahmedabad", "amdavad"],
    "jaipur": ["jaipur"],
    "indore": ["indore"],
    "kochi": ["kochi", "cochin", "ernakulam"],
    "cochin": ["kochi", "cochin", "ernakulam"],
    "ernakulam": ["kochi", "cochin", "ernakulam"],
    "chandigarh": ["chandigarh", "mohali", "panchkula"],
    "mohali": ["chandigarh", "mohali"],
    "thiruvananthapuram": ["thiruvananthapuram", "trivandrum"],
    "trivandrum": ["thiruvananthapuram", "trivandrum"],
    "coimbatore": ["coimbatore", "kovai"],
    "kovai": ["coimbatore", "kovai"],
    "nagpur": ["nagpur"],
    "bhubaneswar": ["bhubaneswar"],
    "visakhapatnam": ["visakhapatnam", "vizag"],
    "vizag": ["visakhapatnam", "vizag"],
}

POPULAR_INDIAN_CITIES: list[str] = [
    "Bengaluru",
    "Mumbai",
    "Hyderabad",
    "Pune",
    "Gurugram",
    "Noida",
    "Delhi NCR",
    "Chennai",
    "Ahmedabad",
    "Kolkata",
    "Jaipur",
    "Indore",
    "Kochi",
    "Chandigarh",
    "Thiruvananthapuram",
    "Coimbatore",
]


def _build_city_filter_query(city_filter: str) -> Q:
    """Build a case-insensitive Q query for city with Indian city alias support."""
    norm_city = city_filter.lower().strip()
    aliases = INDIAN_CITY_ALIASES.get(norm_city, [city_filter])
    city_q = Q()
    for alias in aliases:
        city_q |= Q(headquarters__icontains=alias) | Q(
            facts__fact_type="headquarters", facts__fact_value__icontains=alias
        )
    return city_q


def _safe_queue_company_research(company_id: int, force: bool = False, user_id: int | None = None) -> str:
    """Queue research task asynchronously if broker is up, otherwise record offline status."""
    try:
        if user_id is not None:
            research_company_technology_task.delay(company_id, force=force, user_id=user_id)
        else:
            research_company_technology_task.delay(company_id, force=force)
        return "queued"
    except Exception as exc:
        logger.warning(
            "Could not enqueue background research for company %s (broker may be offline): %s",
            company_id,
            exc,
        )
        return "offline"


@method_decorator(ensure_csrf_cookie, name="dispatch")
class CompanyListView(LoginRequiredMixin, View):
    """HTML list view for exploring global companies and their technology intelligence."""

    def get(self, request, *args, **kwargs):
        query = request.GET.get("q", "").strip()
        country_filter = request.GET.get("country", "").strip()
        city_filter = request.GET.get("city", "").strip()
        industry_filter = request.GET.get("industry", "").strip()
        status_filter = request.GET.get("status", "").strip()
        source_filter = request.GET.get("source", "").strip()

        companies = (
            Company.objects.all()
            .prefetch_related("company_technologies__technology")
            .order_by("-updated_at")
        )

        if query:
            companies = companies.filter(
                Q(name__icontains=query)
                | Q(domain__icontains=query)
                | Q(description__icontains=query)
                | Q(headquarters__icontains=query)
                | Q(industry__icontains=query)
            ).distinct()
            if request.user.is_authenticated:
                UserSearchHistory.objects.create(
                    user=request.user,
                    search_type="company",
                    query=query,
                    filters={"country": country_filter, "city": city_filter, "industry": industry_filter},
                    results_count=companies.count(),
                )
                UserActivityLog.objects.create(
                    user=request.user,
                    activity_type="company_intel",
                    action="company_search",
                    description=f"Searched companies for '{query}'",
                    metadata={"query": query, "count": companies.count()},
                )
        if country_filter:
            companies = companies.filter(country__iexact=country_filter)
        if city_filter:
            companies = companies.filter(_build_city_filter_query(city_filter)).distinct()
        if industry_filter:
            companies = companies.filter(industry__icontains=industry_filter)
        if status_filter:
            companies = companies.filter(identity_status=status_filter)
        if source_filter:
            companies = companies.filter(provisional_source=source_filter)

        paginator = Paginator(companies, 25)
        page_number = request.GET.get("page")
        page_obj = paginator.get_page(page_number)

        saved_company_ids = (
            set(SavedCompany.objects.filter(user=request.user).values_list("company_id", flat=True))
            if request.user.is_authenticated
            else set()
        )

        data = []
        for c in page_obj:
            prefetched_techs = sorted(
                c.company_technologies.all(),
                key=lambda ct: ct.confidence,
                reverse=True,
            )
            data.append({
                "company": c,
                "tech_count": len(prefetched_techs),
                "top_techs": [ct.technology.name for ct in prefetched_techs[:5]],
                "is_stale": is_company_stale(c),
                "is_saved": c.pk in saved_company_ids,
            })

        # Distinct countries for filter dropdowns
        all_countries = [
            c for c in Company.objects.values_list("country", flat=True).distinct() if c
        ]

        # Distinct headquarters/cities from existing records
        db_cities = [
            hq.strip()
            for hq in Company.objects.exclude(headquarters="").values_list("headquarters", flat=True).distinct()
            if hq and hq.strip()
        ]
        combined_cities = list(dict.fromkeys(POPULAR_INDIAN_CITIES + sorted(db_cities)))

        # Industries found specifically within the selected city (or across all companies)
        if city_filter:
            city_scoped = Company.objects.filter(_build_city_filter_query(city_filter)).distinct()
            city_industries = [
                ind for ind in city_scoped.exclude(industry="").values_list("industry", flat=True).distinct() if ind
            ]
        else:
            city_industries = []

        all_industries = [
            ind for ind in Company.objects.values_list("industry", flat=True).distinct() if ind
        ]

        return render(
            request,
            "applications/company_list.html",
            {
                "companies_data": data,
                "page_obj": page_obj,
                "query": query,
                "country_filter": country_filter,
                "city_filter": city_filter,
                "industry_filter": industry_filter,
                "status_filter": status_filter,
                "source_filter": source_filter,
                "all_countries": sorted(all_countries)[:30],
                "all_cities": combined_cities[:40],
                "popular_indian_cities": POPULAR_INDIAN_CITIES,
                "all_industries": sorted(all_industries)[:30],
                "city_industries": sorted(city_industries),
            },
        )


class CompanyDetailView(LoginRequiredMixin, View):
    """HTML detail view for a company profile, facts, technology stack, and research history."""

    def get(self, request, pk: int, *args, **kwargs):
        company = get_object_or_404(Company, pk=pk)

        # Trigger research asynchronously if never researched
        if not company.last_researched_at:
            _safe_queue_company_research(company.pk, user_id=request.user.pk)

        comp_techs = (
            CompanyTechnology.objects.filter(company=company)
            .select_related("technology")
            .prefetch_related("evidence")
            .order_by("technology__category", "-confidence")
        )

        grouped: dict[str, list[Any]] = {}
        for ct in comp_techs:
            grouped.setdefault(ct.technology.get_category_display(), []).append(ct)

        # General company facts
        facts = CompanyFact.objects.filter(company=company).order_by("fact_type", "-confidence")
        facts_by_type: dict[str, list[CompanyFact]] = {}
        for f in facts:
            facts_by_type.setdefault(f.get_fact_type_display(), []).append(f)

        # Research audit runs scoped strictly to the current user
        runs = ResearchRun.objects.filter(company=company, user=request.user).order_by("-started_at")[:5]

        # Check if user saved this company
        is_saved = SavedCompany.objects.filter(user=request.user, company=company).exists()

        # Check if user has personal intelligence / notes
        user_intel = CompanyIntel.objects.filter(user=request.user, company=company).first()

        # External source records
        sources = CompanySourceRecord.objects.filter(company=company).select_related("data_source")

        # Related open jobs
        jobs = JobPosting.objects.filter(
            company_name__iexact=company.name,
            is_active=True,
        ).order_by("-posted_at")[:10]

        return render(
            request,
            "applications/company_detail.html",
            {
                "company": company,
                "grouped_technologies": grouped,
                "total_technologies": comp_techs.count(),
                "facts_by_type": facts_by_type,
                "research_runs": runs,
                "is_saved": is_saved,
                "user_intel": user_intel,
                "source_records": sources,
                "jobs": jobs,
                "is_stale": is_company_stale(company),
            },
        )


class ApiCompanyListView(LoginRequiredMixin, View):
    """JSON API to list/filter companies with pagination."""

    def get(self, request, *args, **kwargs):
        q = request.GET.get("q", "").strip()
        country = request.GET.get("country", "").strip()
        city = request.GET.get("city", "").strip()
        industry = request.GET.get("industry", "").strip()
        status = request.GET.get("status", "").strip()

        qs = Company.objects.all().order_by("name")
        if q:
            qs = qs.filter(
                Q(name__icontains=q)
                | Q(domain__icontains=q)
                | Q(headquarters__icontains=q)
                | Q(industry__icontains=q)
            ).distinct()
        if country:
            qs = qs.filter(country__iexact=country)
        if city:
            qs = qs.filter(_build_city_filter_query(city)).distinct()
        if industry:
            qs = qs.filter(industry__icontains=industry)
        if status:
            qs = qs.filter(identity_status=status)

        paginator = Paginator(qs, 25)
        page_num = request.GET.get("page", 1)
        page_obj = paginator.get_page(page_num)

        results = []
        for c in page_obj:
            results.append({
                "id": c.pk,
                "name": c.name,
                "domain": c.domain,
                "website": c.website,
                "country": c.country,
                "headquarters": c.headquarters,
                "industry": c.industry,
                "identity_status": c.identity_status,
                "last_researched_at": c.last_researched_at.isoformat() if c.last_researched_at else None,
                "technologies_count": c.company_technologies.count(),
            })

        return JsonResponse({
            "results": results,
            "page": page_obj.number,
            "total_pages": paginator.num_pages,
            "total_count": paginator.count,
        })


class ApiCompanyDetailView(LoginRequiredMixin, View):
    """JSON API to fetch full technology stack, facts, and evidence for a company."""

    def get(self, request, pk: int, *args, **kwargs):
        company = get_object_or_404(Company, pk=pk)
        comp_techs = (
            CompanyTechnology.objects.filter(company=company)
            .select_related("technology")
            .prefetch_related("evidence")
            .order_by("-confidence")
        )

        tech_list = []
        for ct in comp_techs:
            evidence_items = [
                {
                    "source_url": ev.source_url,
                    "evidence_text": ev.evidence_text,
                    "source_type": ev.source_type,
                    "evidence_label": ev.evidence_label,
                    "team_context": ev.team_context,
                    "collected_at": ev.collected_at.isoformat(),
                    "source_published_at": ev.source_published_at.isoformat() if ev.source_published_at else None,
                }
                for ev in ct.evidence.all()
            ]
            tech_list.append({
                "id": ct.technology.pk,
                "name": ct.technology.name,
                "category": ct.technology.category,
                "category_display": ct.technology.get_category_display(),
                "confidence": float(ct.confidence),
                "confidence_percentage": round(float(ct.confidence) * 100, 1),
                "evidence_label": ct.evidence_label,
                "evidence_label_display": ct.get_evidence_label_display(),
                "status": ct.status,
                "team_context": ct.team_context,
                "evidence_count": len(evidence_items),
                "evidence": evidence_items,
            })

        facts = [
            {
                "fact_type": f.fact_type,
                "fact_type_display": f.get_fact_type_display(),
                "fact_value": f.fact_value,
                "source_type": f.source_type,
                "source_url": f.source_url,
                "evidence_text": f.evidence_text,
                "confidence": float(f.confidence),
                "verification_status": f.verification_status,
                "verification_status_display": f.get_verification_status_display(),
            }
            for f in company.facts.all()
        ]

        sources = [
            {
                "source_name": s.data_source.name,
                "source_type": s.data_source.source_type,
                "external_record_id": s.external_record_id,
                "source_url": s.source_url,
                "last_seen_at": s.last_seen_at.isoformat(),
            }
            for s in company.source_records.select_related("data_source")
        ]

        return JsonResponse({
            "id": company.pk,
            "name": company.name,
            "domain": company.domain,
            "website": company.website,
            "country": company.country,
            "headquarters": company.headquarters,
            "industry": company.industry,
            "identity_status": company.identity_status,
            "github_org": company.github_org,
            "engineering_blog_url": company.engineering_blog_url,
            "description": company.description,
            "last_researched_at": company.last_researched_at.isoformat() if company.last_researched_at else None,
            "facts": facts,
            "sources": sources,
            "technologies": tech_list,
        })


class ApiCompanyExternalSearchView(LoginRequiredMixin, View):
    """POST /api/companies/search-external/
    
    Searches local database and external sources (Wikidata), returning unified candidate list
    with match status, confidence, and source attribution.
    """

    def post(self, request, *args, **kwargs):
        try:
            payload = json.loads(request.body.decode("utf-8")) if request.body else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({"error": "Invalid JSON body"}, status=400)

        if not isinstance(payload, dict):
            return JsonResponse({"error": "JSON body must be an object."}, status=400)

        query = _safe_str(payload.get("query"), 200)
        if not query:
            return JsonResponse({"error": "Query string is required."}, status=400)

        candidates = []
        seen_keys = set()

        # 1. Search Local Database
        local_matches = Company.objects.filter(
            Q(name__icontains=query) | Q(domain__icontains=query)
        )[:5]

        for comp in local_matches:
            key = f"local:{comp.pk}"
            seen_keys.add(key)
            candidates.append({
                "name": comp.name,
                "domain": comp.domain,
                "website": comp.website,
                "country": comp.country,
                "industry": comp.industry,
                "description": comp.description,
                "source": "local_database",
                "external_id": str(comp.pk),
                "is_local": True,
                "local_company_id": comp.pk,
                "match_reason": "Existing record in local database",
                "confidence": 1.0,
            })

        # 2. Search External Provider (Wikidata)
        wiki_adapter = WikidataAdapter()
        external_results = wiki_adapter.search_companies(query, limit=10)

        for rec in external_results:
            # Check if this external record already exists locally
            existing_src = CompanySourceRecord.objects.filter(
                data_source__source_type="wikidata",
                external_record_id=rec.external_id,
            ).select_related("company").first()

            local_id = existing_src.company.pk if existing_src else None
            is_local = bool(local_id)

            # Check domain match if not matched by QID
            if not local_id and rec.domain:
                comp_by_domain = Company.objects.filter(domain__iexact=rec.domain).first()
                if comp_by_domain:
                    local_id = comp_by_domain.pk
                    is_local = True

            candidates.append({
                "name": rec.name,
                "domain": rec.domain,
                "website": rec.website,
                "country": rec.country,
                "industry": rec.industry,
                "description": rec.description,
                "source": "wikidata",
                "external_id": rec.external_id,
                "is_local": is_local,
                "local_company_id": local_id,
                "match_reason": f"Discovered on Wikidata ({rec.external_id})",
                "confidence": 0.85 if is_local else 0.75,
                "raw_payload": rec.raw_payload,
            })

        if request.user.is_authenticated:
            UserSearchHistory.objects.create(
                user=request.user,
                search_type="company",
                query=query,
                results_count=len(candidates),
            )
            UserActivityLog.objects.create(
                user=request.user,
                activity_type="company_intel",
                action="company_search_external",
                description=f"Searched external company directory for '{query}'",
                metadata={"query": query, "candidates_count": len(candidates)},
            )

        return JsonResponse({"query": query, "candidates": candidates, "total": len(candidates)})


class ApiCompanyImportView(LoginRequiredMixin, View):
    """POST /api/companies/import/
    
    Imports a user-selected candidate, resolves identity, creates provisional Company
    and CompanySourceRecord, stores facts, and enqueues asynchronous research.
    """

    def post(self, request, *args, **kwargs):
        try:
            payload = json.loads(request.body.decode("utf-8")) if request.body else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({"error": "Invalid JSON body"}, status=400)

        if not isinstance(payload, dict):
            return JsonResponse({"error": "JSON body must be an object."}, status=400)

        name = _safe_str(payload.get("name"), 255)
        domain = _safe_str(payload.get("domain"), 255)
        external_id = _safe_str(payload.get("external_id"), 255)
        source = _safe_str(payload.get("source"), 50) or "wikidata"
        if source not in {"wikidata", "opencorporates", "manual", "job_description"}:
            source = "wikidata"
        country = _safe_str(payload.get("country"), 100)
        website = _safe_http_url(payload.get("website"), 500)
        description = _safe_str(payload.get("description"), 5000)
        headquarters = _safe_str(payload.get("headquarters"), 255)
        industry = _safe_str(payload.get("industry"), 150)
        raw_payload = payload.get("raw_payload", {})
        if not isinstance(raw_payload, dict) or len(json.dumps(raw_payload)) > 50000:
            raw_payload = {}

        if not name:
            return JsonResponse({"error": "Company name is required."}, status=400)

        rec = DiscoveredCompanyRecord(
            external_id=external_id or name.lower().replace(" ", "-"),
            name=name,
            domain=normalize_domain(domain or website),
            website=website,
            country=country,
            headquarters=headquarters,
            industry=industry,
            description=description,
            source_url=f"https://www.wikidata.org/wiki/{external_id}" if external_id and source == "wikidata" else "",
            source_type=source,
            raw_payload=raw_payload,
        )

        result = CompanyDiscoveryService.process_discovered_record(rec)
        if result.get("action") == "ambiguous":
            return JsonResponse({
                "status": "ambiguous",
                "message": "Company identity is ambiguous with existing records. Please review candidates.",
            }, status=409)

        company_id = result.get("company_id")
        # Enqueue background technology and facts research safely
        research_status = (
            _safe_queue_company_research(company_id, user_id=request.user.pk)
            if company_id
            else "skipped"
        )
        if request.user.is_authenticated and company_id:
            intel, _ = CompanyIntel.objects.get_or_create(
                user=request.user,
                company_id=company_id,
                defaults={"company_name": result.get("name") or name},
            )
            intel.research_data = {"status": research_status, "imported": True}
            intel.save(update_fields=["research_data", "updated_at"])
            UserActivityLog.objects.create(
                user=request.user,
                activity_type="company_intel",
                action="company_imported",
                description=f"Imported company {result.get('name') or name}",
                metadata={"company_id": company_id},
            )

        return JsonResponse({
            "status": "imported",
            "action": result.get("action"),
            "company_id": company_id,
            "company_name": result.get("name"),
            "research_status": research_status,
        }, status=201 if result.get("action") == "created" else 200)


class ApiCompanyResearchView(LoginRequiredMixin, View):
    """POST /api/companies/<pk>/research/
    
    Queue or trigger asynchronous research for a company.
    """

    def post(self, request, pk: int, *args, **kwargs):
        company = get_object_or_404(Company, pk=pk)
        force = request.POST.get("force", "false").lower() in ("true", "1")
        research_status = _safe_queue_company_research(company.pk, force=force, user_id=request.user.pk)
        intel, _ = CompanyIntel.objects.get_or_create(
            user=request.user,
            company=company,
            defaults={"company_name": company.name},
        )
        intel.research_data = {
            "status": research_status,
            "technologies_count": company.company_technologies.count(),
        }
        intel.save(update_fields=["research_data", "updated_at"])
        UserActivityLog.objects.create(
            user=request.user,
            activity_type="company_intel",
            action="research_requested",
            description=f"Requested research for {company.name}",
            metadata={"company_id": company.pk},
        )
        return JsonResponse({
            "status": research_status,
            "company_id": company.pk,
            "message": f"Background research queued for {company.name}" if research_status == "queued" else f"Research could not be queued immediately for {company.name}. You can trigger a direct refresh.",
        })


class ApiCompanyResearchStatusView(LoginRequiredMixin, View):
    """GET /api/companies/<pk>/research-status/
    
    Returns the current status of the most recent ResearchRun for the authenticated user or system.
    """

    def get(self, request, pk: int, *args, **kwargs):
        company = get_object_or_404(Company, pk=pk)
        latest_run = (
            ResearchRun.objects.filter(company=company, user=request.user).order_by("-started_at").first()
            or ResearchRun.objects.filter(company=company, user__isnull=True).order_by("-started_at").first()
        )

        if not latest_run:
            status = "not_researched" if not company.last_researched_at else "completed"
            return JsonResponse({
                "company_id": company.pk,
                "status": status,
                "technologies_found": company.company_technologies.count(),
                "last_researched_at": company.last_researched_at.isoformat() if company.last_researched_at else None,
            })

        return JsonResponse({
            "company_id": company.pk,
            "run_id": latest_run.pk,
            "status": latest_run.status,
            "sources_attempted": latest_run.sources_attempted,
            "sources_succeeded": latest_run.sources_succeeded,
            "technologies_found": latest_run.technologies_found,
            "evidence_added": latest_run.evidence_added,
            "errors": latest_run.errors,
            "started_at": latest_run.started_at.isoformat(),
            "completed_at": latest_run.completed_at.isoformat() if latest_run.completed_at else None,
        })


class ApiCompanyEvidenceView(LoginRequiredMixin, View):
    """GET /api/companies/<pk>/evidence/
    
    Paginated evidence list backing company facts and technologies.
    """

    def get(self, request, pk: int, *args, **kwargs):
        company = get_object_or_404(Company, pk=pk)
        ev_qs = TechnologyEvidence.objects.filter(
            company_technology__company=company
        ).select_related("company_technology__technology").order_by("-collected_at")

        paginator = Paginator(ev_qs, 20)
        page_num = request.GET.get("page", 1)
        page_obj = paginator.get_page(page_num)

        items = [
            {
                "id": ev.pk,
                "technology": ev.company_technology.technology.name,
                "source_url": ev.source_url,
                "source_type": ev.source_type,
                "evidence_label": ev.evidence_label,
                "evidence_text": ev.evidence_text,
                "team_context": ev.team_context,
                "collected_at": ev.collected_at.isoformat(),
            }
            for ev in page_obj
        ]

        return JsonResponse({
            "company_id": company.pk,
            "evidence": items,
            "page": page_obj.number,
            "total_pages": paginator.num_pages,
            "total_count": paginator.count,
        })


class ApiCompanyRefreshView(LoginRequiredMixin, View):
    """POST /api/companies/<pk>/refresh/"""

    def post(self, request, pk: int, *args, **kwargs):
        company = get_object_or_404(Company, pk=pk)
        result = research_company(company, force=True, user=request.user)
        return JsonResponse(result)


class ApiCompanyFromJobView(LoginRequiredMixin, View):
    """GET /api/companies/from-job/<job_id>/"""

    def get(self, request, job_id: int, *args, **kwargs):
        posting = get_object_or_404(JobPosting, pk=job_id)
        company = get_or_create_company_from_job(posting)

        if not company.last_researched_at:
            _safe_queue_company_research(company.pk, user_id=request.user.pk)

        comp_techs = (
            CompanyTechnology.objects.filter(company=company)
            .select_related("technology")
            .order_by("-confidence")
        )

        return JsonResponse({
            "company_id": company.pk,
            "company_name": company.name,
            "company_domain": company.domain,
            "technologies": [
                {
                    "name": ct.technology.name,
                    "category": ct.technology.category,
                    "confidence": float(ct.confidence),
                    "evidence_label": ct.evidence_label,
                }
                for ct in comp_techs
            ],
        })


class ApiCompanySaveView(LoginRequiredMixin, View):
    """POST /api/companies/<pk>/save/ to bookmark or remove bookmark for current user."""

    def post(self, request, pk: int, *args, **kwargs):
        company = get_object_or_404(Company, pk=pk)
        saved, created = SavedCompany.objects.get_or_create(user=request.user, company=company)
        if not created:
            saved.delete()
            is_saved = False
            action_desc = f"Removed bookmark for {company.name}"
        else:
            is_saved = True
            action_desc = f"Bookmarked company {company.name}"

        UserActivityLog.objects.create(
            user=request.user,
            activity_type="company_intel",
            action="save_company" if is_saved else "unsave_company",
            description=action_desc,
            metadata={"company_id": company.pk, "company_name": company.name},
        )
        return JsonResponse({"saved": is_saved, "company_id": company.pk})


class ApiUserCompanyIntelListView(LoginRequiredMixin, View):
    """GET /api/company-intel/ to list current user's research records.
    POST /api/company-intel/ to save notes or research report.
    """

    def get(self, request, *args, **kwargs):
        intels = CompanyIntel.objects.filter(user=request.user).order_by("-updated_at")
        results = [
            {
                "id": item.pk,
                "company_id": item.company_id,
                "company_name": item.company_name,
                "research_data": item.research_data,
                "notes": item.notes,
                "created_at": item.created_at.isoformat(),
                "updated_at": item.updated_at.isoformat(),
            }
            for item in intels
        ]
        return JsonResponse({"results": results, "total": len(results)})

    def post(self, request, *args, **kwargs):
        try:
            payload = json.loads(request.body.decode("utf-8")) if request.body else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({"error": "Invalid JSON body"}, status=400)

        if not isinstance(payload, dict):
            return JsonResponse({"error": "JSON body must be an object."}, status=400)

        company_id = payload.get("company_id")
        company_name = _safe_str(payload.get("company_name"), 255)
        notes = _safe_str(payload.get("notes"), 20000)
        research_data = payload.get("research_data", {})
        if not isinstance(research_data, dict):
            return JsonResponse({"error": "research_data must be a JSON object."}, status=400)

        if not company_name and not company_id:
            return JsonResponse({"error": "Company name or company_id required"}, status=400)

        if company_id is not None:
            try:
                company_id = int(company_id)
            except (TypeError, ValueError):
                return JsonResponse({"error": "company_id must be a valid integer."}, status=400)

        company = get_object_or_404(Company, pk=company_id) if company_id is not None else None
        if company and not company_name:
            company_name = company.name

        intel = CompanyIntel.objects.create(
            user=request.user,
            company=company,
            company_name=company_name,
            notes=notes,
            research_data=research_data,
        )

        UserActivityLog.objects.create(
            user=request.user,
            activity_type="company_intel",
            action="company_intel_created",
            description=f"Saved company intelligence for {company_name}",
            metadata={"intel_id": intel.pk, "company_name": company_name},
        )

        return JsonResponse({
            "id": intel.pk,
            "company_name": intel.company_name,
            "created_at": intel.created_at.isoformat(),
        }, status=201)


class ApiUserCompanyIntelDetailView(LoginRequiredMixin, View):
    """GET, PUT, PATCH, DELETE /api/company-intel/<pk>/
    Enforces strict object-level user ownership: get_object_or_404(CompanyIntel, pk=pk, user=request.user).
    """

    def get(self, request, pk: int, *args, **kwargs):
        intel = get_object_or_404(CompanyIntel, pk=pk, user=request.user)
        return JsonResponse({
            "id": intel.pk,
            "company_id": intel.company_id,
            "company_name": intel.company_name,
            "research_data": intel.research_data,
            "notes": intel.notes,
            "created_at": intel.created_at.isoformat(),
            "updated_at": intel.updated_at.isoformat(),
        })

    def put(self, request, pk: int, *args, **kwargs):
        intel = get_object_or_404(CompanyIntel, pk=pk, user=request.user)
        try:
            payload = json.loads(request.body.decode("utf-8")) if request.body else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({"error": "Invalid JSON body"}, status=400)

        if not isinstance(payload, dict):
            return JsonResponse({"error": "JSON body must be an object."}, status=400)

        if "notes" in payload:
            if not isinstance(payload["notes"], str):
                return JsonResponse({"error": "notes must be a string."}, status=400)
            intel.notes = payload["notes"][:20000]
        if "research_data" in payload:
            if not isinstance(payload["research_data"], dict):
                return JsonResponse({"error": "research_data must be a JSON object."}, status=400)
            intel.research_data = payload["research_data"]
        intel.save()

        UserActivityLog.objects.create(
            user=request.user,
            activity_type="company_intel",
            action="company_intel_updated",
            description=f"Updated company intelligence for {intel.company_name}",
            metadata={"intel_id": intel.pk},
        )
        return JsonResponse({"id": intel.pk, "updated": True})

    def patch(self, request, pk: int, *args, **kwargs):
        return self.put(request, pk, *args, **kwargs)

    def delete(self, request, pk: int, *args, **kwargs):
        intel = get_object_or_404(CompanyIntel, pk=pk, user=request.user)
        company_name = intel.company_name
        intel.delete()

        UserActivityLog.objects.create(
            user=request.user,
            activity_type="company_intel",
            action="company_intel_deleted",
            description=f"Deleted company intelligence for {company_name}",
            metadata={"deleted_id": pk},
        )
        return JsonResponse({"deleted": True, "id": pk})


class ApiUserActivityLogView(LoginRequiredMixin, View):
    """GET /api/activities/ - list current user's activity logs."""

    def get(self, request, *args, **kwargs):
        logs = UserActivityLog.objects.filter(user=request.user).order_by("-created_at")[:50]
        return JsonResponse({
            "results": [
                {
                    "id": l.pk,
                    "activity_type": l.activity_type,
                    "action": l.action,
                    "description": l.description,
                    "metadata": l.metadata,
                    "created_at": l.created_at.isoformat(),
                }
                for l in logs
            ],
            "total": logs.count(),
        })


class ApiUserSearchHistoryView(LoginRequiredMixin, View):
    """GET /api/search-history/ - list current user's search history."""

    def get(self, request, *args, **kwargs):
        history = UserSearchHistory.objects.filter(user=request.user).order_by("-created_at")[:50]
        return JsonResponse({
            "results": [
                {
                    "id": h.pk,
                    "search_type": h.search_type,
                    "query": h.query,
                    "filters": h.filters,
                    "results_count": h.results_count,
                    "created_at": h.created_at.isoformat(),
                }
                for h in history
            ],
            "total": history.count(),
        })
