from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth import get_user_model
from django.core.exceptions import SuspiciousFileOperation
from django.db.models import Count, Q
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import redirect, get_object_or_404
from django.urls import reverse_lazy
from django.views.generic import (
    TemplateView,
    FormView,
    ListView,
    DetailView,
    CreateView,
    UpdateView,
    DeleteView,
)
import os
import json

from .forms import JobApplicationForm, ResumeAnalysisForm, ResumeImportForm, StructuredResumeForm
from .models import JobApplication, Resume, ResumeAnalysis, UserActivityLog
from .services.resume_ai import ResumeAnalysisError, improve_resume_section, parse_resume
from .services.resume_extractor import ResumeExtractionError, extract_resume_text
from .services.resume_pipeline import run_resume_analysis
from .services.resume_ats import SCORING_VERSION as ATS_SCORING_VERSION, analyze_ats_resume


class ResumeBuilderView(LoginRequiredMixin, TemplateView):
    """Private structured resume list/editor; generation remains explicitly opt-in."""

    template_name = "applications/resume_builder.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        resume_id = self.kwargs.get("pk")
        instance = get_object_or_404(Resume, pk=resume_id, user=self.request.user) if resume_id else None
        context["form"] = kwargs.get("form") or StructuredResumeForm(instance=instance)
        context["resumes"] = Resume.objects.filter(user=self.request.user)
        context["editing"] = instance
        context["resume_content"] = instance.content if instance else self.profile_seed()
        context["show_editor"] = self.request.resolver_match.url_name != "resume_builder"
        return context

    def profile_seed(self):
        profile = getattr(self.request.user, "profile", None)
        user = self.request.user
        return {"personal": {"name": user.get_full_name() or user.username, "email": user.email,
                "phone": getattr(profile, "phone_number", ""), "location": getattr(profile, "address", ""),
                "linkedin": getattr(profile, "linkedin", ""), "github": getattr(profile, "github", ""),
                "portfolio": getattr(profile, "portfolio", "")},
                "summary": getattr(profile, "bio", ""), "education": [], "experiences": [],
                "internships": [], "skills": [], "projects": [], "certifications": [],
                "achievements": [], "coursework": [], "languages": []}

    def post(self, request, *args, **kwargs):
        resume_id = kwargs.get("pk")
        instance = get_object_or_404(Resume, pk=resume_id, user=request.user) if resume_id else None
        form = StructuredResumeForm(request.POST, instance=instance)
        if form.is_valid():
            raw_content = request.POST.get("resume_data") or request.POST.get("content", "")
            if len(raw_content) > 100000:
                form.add_error(None, "Resume details exceed the allowed size.")
                return self.render_to_response(self.get_context_data(form=form, **kwargs), status=400)
            try:
                content = json.loads(raw_content) if raw_content else (instance.content if instance else self.profile_seed())
            except (TypeError, json.JSONDecodeError):
                form.add_error(None, "Some resume details could not be saved. Please review the form and try again.")
                return self.render_to_response(self.get_context_data(form=form, **kwargs), status=400)
            if not isinstance(content, dict):
                form.add_error(None, "Resume details are invalid or exceed the allowed size.")
                return self.render_to_response(self.get_context_data(form=form, **kwargs), status=400)
            resume = form.save(commit=False)
            resume.user = request.user
            resume.content = content
            resume.save()
            messages.success(request, "Resume draft saved.")
            return redirect("resume_builder_edit", pk=resume.pk)
        return self.render_to_response(self.get_context_data(form=form, **kwargs), status=400)


class ResumeBuilderDeleteView(LoginRequiredMixin, DeleteView):
    model = Resume
    template_name = "applications/resume_builder_confirm_delete.html"
    success_url = reverse_lazy("resume_builder")

    def get_queryset(self):
        return Resume.objects.filter(user=self.request.user)


class ResumePreviewView(LoginRequiredMixin, DetailView):
    model = Resume
    template_name = "applications/resume_preview.html"
    context_object_name = "resume"

    def get_queryset(self):
        return Resume.objects.filter(user=self.request.user)


class ResumeImportView(LoginRequiredMixin, FormView):
    template_name = "applications/resume_import.html"
    form_class = ResumeImportForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        profile = getattr(self.request.user, "profile", None)
        source = profile.resume if form.cleaned_data["source"] == "profile" else form.cleaned_data["resume_file"]
        try:
            text = extract_resume_text(source)
            parsed = parse_resume(text).model_dump(mode="json")
        except (ResumeAnalysisError, ResumeExtractionError) as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        except Exception:
            form.add_error(None, "The resume could not be imported. Check the file and AI configuration, then try again.")
            return self.form_invalid(form)
        finally:
            try:
                source.close()
            except Exception:
                pass
        content = {
            "personal": {k: parsed.get(k) or "" for k in ("name", "email", "phone")},
            "summary": "", "education": [{"degree": item} for item in parsed.get("education", [])],
            "experiences": [{"company": e.get("company") or "", "role": e.get("role") or "", "bullets": e.get("description") or ""} for e in parsed.get("experiences", [])],
            "internships": [], "skills": parsed.get("skills", []),
            "projects": [{"name": p.get("name") or "", "description": p.get("description") or "", "technologies": ", ".join(p.get("skills_used") or [])} for p in parsed.get("projects", [])],
            "certifications": parsed.get("certifications", []), "achievements": [], "coursework": [], "languages": [],
        }
        resume = Resume.objects.create(user=self.request.user, title="Imported Resume", content=content)
        messages.success(self.request, "Resume imported as a new draft. Review the extracted details before using it.")
        return redirect("resume_builder_edit", pk=resume.pk)


@login_required
def resume_duplicate_view(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    source = get_object_or_404(Resume, pk=pk, user=request.user)
    duplicate = Resume.objects.create(user=request.user, title=f"{source.title} (Copy)",
        content=source.content, target_role=source.target_role, template=source.template,
        status="draft", parent=source)
    messages.success(request, "Resume copied as a new draft.")
    return redirect("resume_builder_edit", pk=duplicate.pk)


@login_required
def resume_ai_suggest_view(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    resume = get_object_or_404(Resume, pk=pk, user=request.user)
    try:
        if len(request.body or b"") > 120000:
            return JsonResponse({"error": "The resume details are invalid or too large."}, status=400)
        payload = json.loads(request.body or "{}")
        if not isinstance(payload, dict):
            return JsonResponse({"error": "Send a valid JSON object."}, status=400)
        section = payload.get("section", "summary")
        if not isinstance(section, str):
            return JsonResponse({"error": "Choose a supported resume section to improve."}, status=400)
        facts = payload.get("facts", resume.content)
        if not isinstance(facts, dict) or len(json.dumps(facts)) > 100000:
            return JsonResponse({"error": "The resume details are invalid or too large."}, status=400)
        result = improve_resume_section(section, facts, resume.target_role)
    except (json.JSONDecodeError, TypeError):
        return JsonResponse({"error": "Could not read the resume details. Please try again."}, status=400)
    except ResumeAnalysisError as exc:
        return JsonResponse({"error": str(exc)}, status=503)
    except Exception:
        return JsonResponse({"error": "AI suggestions are temporarily unavailable. Your resume has not been changed."}, status=503)
    return JsonResponse({"suggestion": result.revised_content, "notes": result.notes, "questions": result.questions})


# Landing Page
class LandingPageView(TemplateView):
    template_name = "applications/landing.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect("dashboard")

        return super().dispatch(request, *args, **kwargs)


# Dashboard

class DashboardView(LoginRequiredMixin, TemplateView):
    template_name = "applications/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        applications = JobApplication.objects.filter(
            user=self.request.user
        )

        # Single query for all status counts via conditional aggregation
        STATUS_LIST = [
            "Applied", "Viewed", "Shortlisted", "Assessment",
            "Interview", "HR Round", "Technical Round",
            "Offer", "Accepted", "Rejected", "Withdrawn",
        ]
        counts = applications.aggregate(
            total=Count("id"),
            **{
                f"{status.lower().replace(' ', '_')}_count": Count(
                    "id", filter=Q(status=status)
                )
                for status in STATUS_LIST
            }
        )

        context["total_applications"] = counts["total"]
        context["applied_count"] = counts["applied_count"]
        context["interview_count"] = counts["interview_count"]
        context["offer_count"] = counts["offer_count"]
        context["accepted_count"] = counts["accepted_count"]
        context["rejected_count"] = counts["rejected_count"]

        context["recent_applications"] = applications.order_by(
            "-created_at"
        )[:5]

        context["recent_activity"] = applications.order_by(
            "-updated_at"
        )[:5]

        context["upcoming_interviews"] = applications.filter(
            status="Interview",
            interview_date__isnull=False,
        ).order_by("interview_date")[:5]

        chart_data = (
            applications
            .values("status")
            .annotate(total=Count("id"))
            .order_by("status")
        )

        context["chart_labels"] = [
            item["status"] for item in chart_data
        ]

        context["chart_values"] = [
            item["total"] for item in chart_data
        ]

        return context


# ==========================================
# Application List

class ApplicationListView(LoginRequiredMixin, ListView):
    model = JobApplication
    template_name = "applications/application_list.html"
    context_object_name = "applications"
    paginate_by = 10

    def get_queryset(self):

        queryset = JobApplication.objects.filter(
            user=self.request.user
        ).order_by("-applied_date")

        # Search
        query = self.request.GET.get("q", "")

        if query:
            queryset = queryset.filter(
                Q(company__icontains=query) |
                Q(role__icontains=query) |
                Q(location__icontains=query)
            )

        # Status Filter
        status = self.request.GET.get("status", "")

        if status:
            queryset = queryset.filter(status=status)

        # Employment Type Filter
        employment_type = self.request.GET.get(
            "employment_type",
            ""
        )

        if employment_type:
            queryset = queryset.filter(
                employment_type=employment_type
            )

        # Source Filter
        source = self.request.GET.get("source", "")

        if source:
            queryset = queryset.filter(
                application_source=source
            )

        return queryset

    def get_context_data(self, **kwargs):

        context = super().get_context_data(**kwargs)

        context["query"] = self.request.GET.get("q", "")
        context["status"] = self.request.GET.get("status", "")
        context["employment_type"] = self.request.GET.get(
            "employment_type",
            ""
        )
        context["source"] = self.request.GET.get("source", "")

        return context


# Application Detail

class ApplicationDetailView(LoginRequiredMixin, DetailView):
    model = JobApplication
    template_name = "applications/application_detail.html"
    context_object_name = "application"

    def get_queryset(self):
        return JobApplication.objects.filter(
            user=self.request.user
        )


# Create Application

class ApplicationCreateView(LoginRequiredMixin, CreateView):
    model = JobApplication
    form_class = JobApplicationForm
    template_name = "applications/application_form.html"
    success_url = reverse_lazy("application_list")

    def get_initial(self):
        initial = super().get_initial()
        # Job Matches can hand off a real posting to the existing application
        # tracker. Whitelist and bound these values; the model form still
        # validates every field before it is saved.
        for field, limit in (
            ("company", 200),
            ("role", 200),
            ("location", 150),
            ("job_link", 200),
        ):
            value = self.request.GET.get(field, "").strip()
            if value:
                initial[field] = value[:limit]
        return initial

    def form_valid(self, form):
        form.instance.user = self.request.user
        response = super().form_valid(form)
        UserActivityLog.objects.create(
            user=self.request.user,
            activity_type="application",
            action="application_created",
            description=f"Created application for {form.instance.role} at {form.instance.company}",
            metadata={"application_id": self.object.pk},
        )
        messages.success(
            self.request,
            "Application added successfully."
        )
        return response


# ==========================================
# Update Application
# ==========================================

class ApplicationUpdateView(LoginRequiredMixin, UpdateView):
    model = JobApplication
    form_class = JobApplicationForm
    template_name = "applications/application_form.html"
    success_url = reverse_lazy("application_list")

    def get_queryset(self):
        return JobApplication.objects.filter(
            user=self.request.user
        )

    def form_valid(self, form):
        response = super().form_valid(form)
        UserActivityLog.objects.create(
            user=self.request.user,
            activity_type="application",
            action="application_updated",
            description=f"Updated application for {form.instance.role} at {form.instance.company}",
            metadata={"application_id": self.object.pk},
        )
        messages.success(
            self.request,
            "Application updated successfully."
        )
        return response


# Delete Application


class ApplicationDeleteView(LoginRequiredMixin, DeleteView):
    model = JobApplication
    template_name = "applications/application_confirm_delete.html"
    context_object_name = "object"
    success_url = reverse_lazy("application_list")

    def get_queryset(self):
        return JobApplication.objects.filter(
            user=self.request.user
        )

    def form_valid(self, form):
        company_name = self.object.company
        obj_pk = self.object.pk
        response = super().form_valid(form)
        UserActivityLog.objects.create(
            user=self.request.user,
            activity_type="application",
            action="application_deleted",
            description=f"Deleted application for {company_name}",
            metadata={"application_id": obj_pk},
        )
        messages.success(
            self.request,
            "Application deleted successfully."
        )
        return response


# Resume Download View

@login_required
def resume_download_view(request, pk):
    """Serve a user's resume file securely, only to the authenticated owner."""
    application = get_object_or_404(JobApplication, pk=pk, user=request.user)
    if not application.resume:
        raise Http404("No resume uploaded for this application.")
    # Stream the file; basename prevents path info leakage in Content-Disposition.
    filename = os.path.basename(application.resume.name)
    # Force a safe, browser-neutral Content-Type regardless of file extension so
    # that a maliciously renamed file (e.g. .html → .pdf) is never rendered inline.
    try:
        resume_file = application.resume.open("rb")
    except (OSError, ValueError, SuspiciousFileOperation):
        raise Http404("Resume not found or could not be accessed.") from None

    response = FileResponse(
        resume_file,
        as_attachment=True,
        filename=filename,
        content_type="application/octet-stream",
    )
    return response


class ResumeAnalysisView(LoginRequiredMixin, TemplateView):
    """Show the private Resume Analysis form and the current user's history."""

    template_name = "applications/resume_analysis.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["form"] = kwargs.get("form") or ResumeAnalysisForm(user=self.request.user)
        context["analyses"] = ResumeAnalysis.objects.filter(
            user=self.request.user
        ).select_related("source_application")
        return context


class ResumeAnalysisSubmitView(LoginRequiredMixin, FormView):
    """Validate, persist, and synchronously run one analysis."""

    form_class = ResumeAnalysisForm
    template_name = "applications/resume_analysis.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["form"] = kwargs.get("form") or self.get_form()
        context["analyses"] = ResumeAnalysis.objects.filter(
            user=self.request.user
        ).select_related("source_application")
        return context

    def form_valid(self, form):
        uploaded = form.cleaned_data.get("resume_file")
        existing_application = form.cleaned_data.get("existing_application")
        source_profile = (
            form.profile if form.cleaned_data["resume_source"] == "profile" else None
        )
        # Lock the owner row for the short creation transaction so two browser
        # submissions cannot both pass the processing check concurrently.
        with transaction.atomic():
            user_model = get_user_model()
            owner = user_model.objects.select_for_update().get(
                pk=self.request.user.pk
            )
            if ResumeAnalysis.objects.filter(
                user=owner,
                status="processing",
            ).exists():
                messages.warning(
                    self.request,
                    "Another resume analysis is already processing. Please wait and try again.",
                )
                return redirect("resume_analysis")

            analysis = form.save(commit=False)
            analysis.user = owner
            analysis.source_application = existing_application
            analysis.source_profile = source_profile
            analysis.source_job = form.cleaned_data.get("job_posting") if analysis.analysis_type == "job_match" else None
            analysis.resume = uploaded
            analysis.scoring_model_version = ATS_SCORING_VERSION if analysis.analysis_type == "ats" else "job_match_v1"
            analysis.status = "processing"
            analysis.save()

        if source_profile is not None:
            resume_source = source_profile.resume
        else:
            resume_source = analysis.resume if uploaded else existing_application.resume
        try:
            if analysis.analysis_type == "ats":
                result = analyze_ats_resume(resume_source)
            else:
                if not analysis.job_description.strip():
                    raise ResumeAnalysisError("Provide a job description or choose a saved job listing.")
                result = run_resume_analysis(resume_source, analysis.job_description)
        except (ResumeAnalysisError, ResumeExtractionError) as exc:
            analysis.status = "failed"
            analysis.error_message = str(exc)
            analysis.save(update_fields=["status", "error_message", "updated_at"])
            messages.error(self.request, str(exc))
            return redirect("resume_analysis_detail", pk=analysis.pk)
        except Exception:
            # Do not expose provider/library internals or resume content.
            analysis.status = "failed"
            analysis.error_message = (
                "The analysis could not be completed because of an unexpected server error."
            )
            analysis.save(update_fields=["status", "error_message", "updated_at"])
            messages.error(self.request, analysis.error_message)
            return redirect("resume_analysis_detail", pk=analysis.pk)
        finally:
            try:
                resume_source.close()
            except Exception:
                # A cleanup failure must not replace the user-safe analysis
                # result or leave the record looking like it is still running.
                pass

        try:
            for field, default in (
                ("parsed_resume", {}),
                ("parsed_job", {}),
                ("matching_skills", []),
                ("missing_skills", []),
                ("experience_analysis", {}),
                ("education_analysis", {}),
                ("project_analysis", []),
                ("score_factors", []),
                ("improvement_suggestions", []),
                ("final_verdict", ""),
            ):
                setattr(analysis, field, result.get(field, default))
            analysis.match_score = result.get("match_score", result.get("score"))
            analysis.score_confidence = result.get("score_confidence")
            analysis.score_status = result.get("score_status", "evaluated")
            analysis.status = "completed"
            analysis.error_message = ""
            analysis.save()
            UserActivityLog.objects.create(
                user=owner,
                activity_type="resume_analysis",
                action="analysis_completed",
                description=f"Generated ATS analysis (score: {analysis.match_score}%)",
                metadata={
                    "analysis_id": analysis.pk,
                    "score": float(analysis.match_score) if analysis.match_score is not None else None,
                },
            )
        except Exception:
            # Result materialization is part of the analysis operation.  If a
            # schema change or database error occurs here, persist a safe
            # failed state instead of leaving a permanent "processing" row.
            analysis.status = "failed"
            analysis.error_message = (
                "The analysis could not be saved because of an unexpected server error."
            )
            analysis.save(update_fields=["status", "error_message", "updated_at"])
            messages.error(self.request, analysis.error_message)
            return redirect("resume_analysis_detail", pk=analysis.pk)
        messages.success(self.request, "Resume analysis completed successfully.")
        return redirect("resume_analysis_detail", pk=analysis.pk)


class ResumeAnalysisDetailView(LoginRequiredMixin, DetailView):
    model = ResumeAnalysis
    template_name = "applications/resume_analysis_detail.html"
    context_object_name = "analysis"

    def get_template_names(self):
        if self.object and self.object.analysis_type == "ats":
            return ["applications/resume_ats_detail.html"]
        return super().get_template_names()

    def get_queryset(self):
        return ResumeAnalysis.objects.filter(user=self.request.user).select_related(
            "source_application", "source_job"
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        analysis = context["analysis"]
        # Older completed rows predate the explainability fields.  Normalize
        # their stored factor JSON at render time so history remains readable
        # without rewriting or re-scoring past analyses silently.
        factors = []
        for factor in analysis.score_factors or []:
            factor = dict(factor)
            if factor.get("weight_percent") is None and factor.get("weight") is not None:
                factor["weight_percent"] = round(float(factor["weight"]) * 100, 2)
            if not factor.get("status"):
                factor["status"] = "evaluated" if factor.get("score") is not None else "insufficient_information"
            factor.setdefault("matched", [])
            factor.setdefault("missing", [])
            factor.setdefault("explanation", "")
            factors.append(factor)
        analysis.score_factors = factors
        if (
            analysis.status == "completed"
            and analysis.match_score is not None
            and analysis.score_status == "insufficient_information"
            and any(factor.get("score") is not None for factor in factors)
        ):
            analysis.score_status = "evaluated"
        context["analysis"] = analysis
        return context


class ResumeAnalysisDeleteView(LoginRequiredMixin, DeleteView):
    model = ResumeAnalysis
    template_name = "applications/resume_analysis_confirm_delete.html"
    context_object_name = "analysis"
    success_url = reverse_lazy("resume_analysis")

    def get_queryset(self):
        return ResumeAnalysis.objects.filter(user=self.request.user)

    def form_valid(self, form):
        messages.success(self.request, "Resume analysis deleted successfully.")
        return super().form_valid(form)
