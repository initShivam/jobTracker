"""Authenticated Job Matches pages and JSON endpoints."""

from __future__ import annotations

import json
import logging
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.views import View
from django.views.generic import FormView, TemplateView
from django.utils.http import url_has_allowed_host_and_scheme

from .forms import JobMatchesFilterForm, JobPreferenceForm
from .models import (
    JobPosting,
    JobPreference,
    JobRecommendation,
    SavedJob,
    UserActivityLog,
    UserSearchHistory,
)


logger = logging.getLogger(__name__)


def _queue_user_recommendation_refresh(user):
    """Queue a non-blocking refresh without failing a successful preference save."""

    from .tasks import rebuild_user_recommendations

    try:
        rebuild_user_recommendations.delay(user.pk)
    except Exception as exc:
        logger.warning(
            "recommendation refresh could not be queued (broker offline): %s",
            exc,
            extra={"user_id": user.pk},
        )
from .services.job_discovery.base import JobProviderError
from .services.job_discovery.profile_evidence import (
    CandidateEvidenceError,
    get_candidate_snapshot,
    refresh_candidate_snapshot,
)
from .services.job_discovery.sync import (
    get_configured_adapters,
    get_job_preference,
    refresh_for_user,
)
from .services.job_discovery.eligibility import (
    LIVE_PROVIDER_SOURCE_NAMES,
    eligible_job_postings,
    safe_external_job_url,
)


def _recommendation_queryset(user):
    recommendations = JobRecommendation.objects.filter(
        user=user,
        posting__in=eligible_job_postings(),
    ).select_related("posting")
    return recommendations


def _apply_recommendation_filters(queryset, request):
    form = JobMatchesFilterForm(request.GET or None)
    if not form.is_valid():
        return queryset, form
    query = form.cleaned_data.get("query", "").strip()
    if query:
        queryset = queryset.filter(
            Q(posting__title__icontains=query)
            | Q(posting__company_name__icontains=query)
            | Q(posting__location__icontains=query)
            | Q(posting__description__icontains=query)
        )
    if form.cleaned_data.get("work_mode"):
        queryset = queryset.filter(posting__work_mode=form.cleaned_data["work_mode"])
    if form.cleaned_data.get("country"):
        queryset = queryset.filter(posting__country__icontains=form.cleaned_data["country"])
    if form.cleaned_data.get("source"):
        queryset = queryset.filter(posting__source_name__iexact=form.cleaned_data["source"])
    if form.cleaned_data.get("saved"):
        queryset = queryset.filter(posting__saved_by__user=request.user)
    if form.cleaned_data.get("minimum_score") is not None:
        queryset = queryset.filter(score__gte=form.cleaned_data["minimum_score"])
    return queryset, form


class JobMatchesView(LoginRequiredMixin, TemplateView):
    template_name = "applications/job_matches.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        has_profile_resume = bool(getattr(getattr(self.request.user, "profile", None), "resume", None))
        snapshot = get_candidate_snapshot(self.request.user)
        if has_profile_resume and snapshot is None:
            try:
                snapshot = refresh_candidate_snapshot(self.request.user)
            except Exception as exc:
                logger.info("Auto snapshot refresh skipped: %s", exc)

        if snapshot is not None and not _recommendation_queryset(self.request.user).exists():
            try:
                from .services.job_discovery.sync import rebuild_recommendations
                rebuild_recommendations(self.request.user)
            except Exception as exc:
                logger.info("Auto recommendation build skipped: %s", exc)

        queryset, filter_form = _apply_recommendation_filters(
            _recommendation_queryset(self.request.user),
            self.request,
        )
        queryset = queryset.order_by(
            "hard_disqualified",
            F("score").desc(nulls_last=True),
            "-calculated_at",
        )
        # Keep the results page compact enough to scan without turning each
        # page into a wall of cards. The provider can still return more jobs;
        # pagination is deliberately capped at ten visible recommendations.
        paginator = Paginator(queryset, 10)
        page = paginator.get_page(self.request.GET.get("page"))
        for recommendation in page.object_list:
            recommendation.application_url = safe_external_job_url(
                recommendation.posting.original_url
            )
        saved_posting_ids = set(
            SavedJob.objects.filter(
                user=self.request.user,
                posting_id__in=[item.posting_id for item in page.object_list],
            ).values_list("posting_id", flat=True)
        )
        adapters, provider_errors = get_configured_adapters()
        if adapters:
            provider_name = ", ".join(adapter.source_name for adapter in adapters)
            provider_configured = True
            provider_is_demo = any(adapter.is_demo for adapter in adapters)
            provider_attribution_url = next(
                (adapter.attribution_url for adapter in adapters if adapter.attribution_url),
                "",
            )
            provider_documentation_url = next(
                (adapter.documentation_url for adapter in adapters if adapter.documentation_url),
                "",
            )
        else:
            provider_name = getattr(settings, "JOB_DISCOVERY_PROVIDER", "disabled")
            provider_configured = False
            provider_is_demo = False
            provider_attribution_url = ""
            provider_documentation_url = ""
        filter_query = self.request.GET.copy()
        filter_query.pop("page", None)
        context.update(
            {
                "recommendations": page,
                "page_obj": page,
                "paginator": paginator,
                "filter_form": filter_form,
                "preferences": get_job_preference(self.request.user),
                "snapshot": snapshot or get_candidate_snapshot(self.request.user),
                "provider_name": provider_name,
                "provider_configured": provider_configured,
                "provider_is_demo": provider_is_demo,
                "provider_attribution_url": provider_attribution_url,
                "provider_documentation_url": provider_documentation_url,
                "provider_errors": provider_errors,
                "has_profile_resume": has_profile_resume,
                "saved_posting_ids": saved_posting_ids,
                "result_count": paginator.count,
                "filter_query": filter_query.urlencode(),
            }
        )
        return context


class JobPreferenceView(LoginRequiredMixin, FormView):
    template_name = "applications/job_preferences.html"
    form_class = JobPreferenceForm
    success_url = reverse_lazy("job_matches")

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = get_job_preference(self.request.user)
        return kwargs

    def form_valid(self, form):
        preference = form.save(commit=False)
        preference.user = self.request.user
        preference.save()
        _queue_user_recommendation_refresh(self.request.user)
        UserActivityLog.objects.create(
            user=self.request.user,
            activity_type="job_preferences",
            action="updated_preferences",
            description="Job matching preferences saved.",
            metadata={"target_roles": preference.target_roles, "locations": preference.locations},
        )
        messages.success(self.request, "Job matching preferences saved.")
        return super().form_valid(form)


class JobMatchDetailView(LoginRequiredMixin, TemplateView):
    template_name = "applications/job_match_detail.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        recommendation = get_object_or_404(
            _recommendation_queryset(self.request.user),
            posting_id=self.kwargs["pk"],
        )
        posting = recommendation.posting
        sources = [
            source
            for source in posting.sources.all()
            if source.source_name in LIVE_PROVIDER_SOURCE_NAMES
            and safe_external_job_url(source.source_url)
        ]
        from applications.services.company_intelligence.pipeline import get_or_create_company_from_job
        company = get_or_create_company_from_job(posting)
        context.update(
            {
                "posting": posting,
                "company": company,
                "recommendation": recommendation,
                "application_url": safe_external_job_url(posting.original_url),
                "saved": SavedJob.objects.filter(
                    user=self.request.user,
                    posting=posting,
                ).exists(),
                "sources": sources,
                "provider_is_demo": False,
                "track_application_url": _track_application_url(posting),
            }
        )
        return context


def _track_application_url(posting: JobPosting) -> str:
    values = {
        "company": posting.company_name,
        "role": posting.title,
        "location": posting.location,
    }
    # JobApplication.job_link has a 200 character limit. Avoid passing a URL
    # that cannot fit its existing field; the original job remains linked on
    # this page for longer provider URLs.
    application_url = safe_external_job_url(posting.original_url)
    if application_url and len(application_url) <= 200:
        values["job_link"] = application_url
    return f"{reverse('application_create')}?{urlencode(values)}"


class JobMatchesRefreshView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        try:
            if get_candidate_snapshot(request.user) is None:
                refresh_candidate_snapshot(request.user)
            result = refresh_for_user(request.user)
        except (CandidateEvidenceError, JobProviderError) as exc:
            messages.error(request, str(exc))
            return redirect("job_matches")
        except Exception:
            logger.exception("Job matches refresh failed")
            messages.error(request, "Unable to refresh job matches right now. Please try again later.")
            return redirect("job_matches")
        if result.is_demo:
            messages.info(
                request,
                f"Loaded {result.fetched} clearly labelled demo listings. Configure a permitted provider for live jobs.",
            )
        else:
            messages.success(
                request,
                f"Refreshed {result.fetched} listings and calculated {result.recommendations} recommendations.",
            )
        if result.errors:
            messages.warning(
                request,
                "Partial provider failure: some searches did not complete. Previously stored listings were kept; review the source status before relying on freshness.",
            )
        for error in result.errors[:3]:
            messages.warning(request, error)
        return redirect("job_matches")


def _posting_payload(posting, recommendation=None, saved=False):
    application_url = safe_external_job_url(posting.original_url)
    payload = {
        "id": posting.pk,
        "title": posting.title,
        "company": posting.company_name,
        "description": posting.description,
        "location": posting.location,
        "country": posting.country,
        "work_mode": posting.work_mode,
        "employment_type": posting.employment_type,
        "experience_level": posting.experience_level,
        "salary_min": str(posting.salary_min) if posting.salary_min is not None else None,
        "salary_max": str(posting.salary_max) if posting.salary_max is not None else None,
        "salary_currency": posting.salary_currency,
        "original_url": application_url,
        "source": posting.source_name,
        "sources": [
            {"name": source.source_name, "url": safe_url}
            for source in posting.sources.all()
            if source.source_name in LIVE_PROVIDER_SOURCE_NAMES
            and (safe_url := safe_external_job_url(source.source_url))
        ],
        "posted_at": posting.posted_at.isoformat() if posting.posted_at else None,
        "last_seen_at": posting.last_seen_at.isoformat() if posting.last_seen_at else None,
        "expires_at": posting.expires_at.isoformat() if posting.expires_at else None,
        "freshness": {
            "is_active": posting.is_active,
            "last_seen_at": posting.last_seen_at.isoformat() if posting.last_seen_at else None,
            "expires_at": posting.expires_at.isoformat() if posting.expires_at else None,
            "employer_status_verified": False,
        },
        "is_demo": False,
        "saved": saved,
    }
    if recommendation is not None:
        payload["recommendation"] = {
            "score": float(recommendation.score) if recommendation.score is not None else None,
            "score_version": recommendation.score_version,
            "hard_disqualified": recommendation.hard_disqualified,
            "breakdown": recommendation.score_breakdown,
            "matched_skills": recommendation.matched_skills,
            "missing_skills": recommendation.missing_skills,
            "unverified_requirements": recommendation.unverified_requirements,
            "explanation": recommendation.explanation,
        }
    return payload


class ApiJobListView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        recommended = kwargs.get("recommended", False)
        if recommended:
            queryset = _recommendation_queryset(request.user).order_by(
                "hard_disqualified",
                F("score").desc(nulls_last=True),
                "-calculated_at",
            )
            queryset, _ = _apply_recommendation_filters(queryset, request)
            items = list(queryset[:200])
            page = _bounded_page(request.GET.get("page"))
            paginator = Paginator(items, _bounded_page_size(request.GET.get("page_size")))
            page_obj = paginator.get_page(page)
            page_posting_ids = [item.posting_id for item in page_obj.object_list]
            saved_ids = set(
                SavedJob.objects.filter(
                    user=request.user,
                    posting_id__in=page_posting_ids,
                ).values_list("posting_id", flat=True)
            )
            data = [
                _posting_payload(
                    item.posting,
                    item,
                    item.posting_id in saved_ids,
                )
                for item in page_obj.object_list
            ]
        else:
            queryset = eligible_job_postings().order_by("-posted_at", "-last_seen_at")
            query = request.GET.get("q", "").strip()
            if query:
                queryset = queryset.filter(
                    Q(title__icontains=query)
                    | Q(company_name__icontains=query)
                    | Q(location__icontains=query)
                )
            if request.GET.get("work_mode"):
                queryset = queryset.filter(work_mode=request.GET["work_mode"])
            if request.GET.get("country"):
                queryset = queryset.filter(country__icontains=request.GET["country"])
            if request.GET.get("source"):
                queryset = queryset.filter(source_name__iexact=request.GET["source"])
            if request.GET.get("saved"):
                queryset = queryset.filter(saved_by__user=request.user)
            page_obj = Paginator(queryset, _bounded_page_size(request.GET.get("page_size"))).get_page(
                _bounded_page(request.GET.get("page"))
            )
            page_posting_ids = [item.pk for item in page_obj.object_list]
            saved_ids = set(
                SavedJob.objects.filter(
                    user=request.user,
                    posting_id__in=page_posting_ids,
                ).values_list("posting_id", flat=True)
            )
            recs_by_posting = {
                rec.posting_id: rec
                for rec in JobRecommendation.objects.filter(
                    user=request.user,
                    posting_id__in=page_posting_ids,
                )
            }
            data = [
                _posting_payload(
                    item,
                    recs_by_posting.get(item.pk),
                    item.pk in saved_ids,
                )
                for item in page_obj.object_list
            ]
        return JsonResponse(
            {
                "results": data,
                "page": page_obj.number,
                "page_size": page_obj.paginator.per_page,
                "pages": page_obj.paginator.num_pages,
                "count": page_obj.paginator.count,
            }
        )


def _bounded_page(value):
    try:
        return max(1, min(int(value or 1), 10000))
    except (TypeError, ValueError):
        return 1


def _bounded_page_size(value):
    try:
        return max(1, min(int(value or 20), 50))
    except (TypeError, ValueError):
        return 20


class ApiJobMatchDetailView(LoginRequiredMixin, View):
    def get(self, request, pk, *args, **kwargs):
        recommendation = get_object_or_404(
            _recommendation_queryset(request.user),
            posting_id=pk,
        )
        saved = SavedJob.objects.filter(user=request.user, posting_id=pk).exists()
        return JsonResponse(_posting_payload(recommendation.posting, recommendation, saved))


class ApiJobSaveView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        posting = get_object_or_404(JobPosting, pk=pk, is_active=True)
        saved, created = SavedJob.objects.get_or_create(user=request.user, posting=posting)
        if not created:
            saved.delete()
            payload = {"saved": False, "job_id": posting.pk}
            UserActivityLog.objects.create(
                user=request.user,
                activity_type="job_save",
                action="unsaved_job",
                description=f"Removed saved job: {posting.title} at {posting.company_name}",
                metadata={"job_id": posting.pk},
            )
        else:
            payload = {"saved": True, "job_id": posting.pk}
            UserActivityLog.objects.create(
                user=request.user,
                activity_type="job_save",
                action="saved_job",
                description=f"Saved job: {posting.title} at {posting.company_name}",
                metadata={"job_id": posting.pk},
            )
        if "text/html" in request.headers.get("Accept", ""):
            referer = request.META.get("HTTP_REFERER")
            if referer and url_has_allowed_host_and_scheme(
                referer,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            ):
                return redirect(referer)
            return redirect("job_matches")
        return JsonResponse(payload)


class ApiJobPreferenceView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        preference = get_job_preference(request.user)
        return JsonResponse(
            {
                "target_roles": preference.target_roles,
                "locations": preference.locations,
                "countries": preference.countries,
                "remote_scope": preference.remote_scope,
                "work_mode": preference.work_mode,
                "experience_level": preference.experience_level,
                "employment_types": preference.employment_types,
                "salary_min": str(preference.salary_min) if preference.salary_min is not None else None,
                "salary_currency": preference.salary_currency,
                "excluded_terms": preference.excluded_terms,
            }
        )

    def patch(self, request, *args, **kwargs):
        return self._save(request)

    def post(self, request, *args, **kwargs):
        return self._save(request)

    def _save(self, request):
        try:
            payload = json.loads(request.body.decode("utf-8")) if request.body else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JsonResponse({"error": "Send a valid JSON object."}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({"error": "Send a valid JSON object."}, status=400)
        preference = get_job_preference(request.user)
        for key in (
            "target_roles",
            "locations",
            "countries",
            "employment_types",
            "excluded_terms",
        ):
            if key not in payload:
                payload[key] = ", ".join(str(item) for item in (getattr(preference, key) or []))
            elif isinstance(payload.get(key), list):
                payload[key] = ", ".join(str(item) for item in payload[key])
            elif payload.get(key) is None:
                payload[key] = ""
            elif not isinstance(payload.get(key), str):
                return JsonResponse({"error": f"'{key}' must be a string or list of strings."}, status=400)
        for key in ("remote_scope", "work_mode", "experience_level", "salary_currency"):
            payload.setdefault(key, getattr(preference, key))
        payload.setdefault(
            "salary_min",
            str(preference.salary_min) if preference.salary_min is not None else "",
        )
        form = JobPreferenceForm(data=payload, instance=preference)
        if not form.is_valid():
            return JsonResponse({"errors": form.errors.get_json_data()}, status=400)
        preference = form.save()
        _queue_user_recommendation_refresh(request.user)
        UserActivityLog.objects.create(
            user=request.user,
            activity_type="job_preferences",
            action="updated_preferences",
            description="Updated job matching preferences via API",
            metadata={"target_roles": preference.target_roles, "locations": preference.locations},
        )
        return JsonResponse({"saved": True, "remote_scope": preference.remote_scope})


class ApiJobRefreshView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        try:
            if get_candidate_snapshot(request.user) is None:
                refresh_candidate_snapshot(request.user)
            result = refresh_for_user(request.user)
        except (CandidateEvidenceError, JobProviderError) as exc:
            return JsonResponse({"error": str(exc)}, status=503)
        except Exception:
            logger.exception("Job matches API refresh failed")
            return JsonResponse({"error": "Unable to refresh job matches right now."}, status=500)
        return JsonResponse(
            {
                "provider": result.provider,
                "demo": result.is_demo,
                "fetched": result.fetched,
                "created": result.created,
                "updated": result.updated,
                "recommendations": result.recommendations,
                "errors": result.errors[:5],
            }
        )
