from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count, Q
from django.http import FileResponse, Http404
from django.shortcuts import redirect, get_object_or_404
from django.urls import reverse_lazy
from django.views.generic import (
    TemplateView,
    ListView,
    DetailView,
    CreateView,
    UpdateView,
    DeleteView,
)
import os

from .forms import JobApplicationForm
from .models import JobApplication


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

    def form_valid(self, form):
        form.instance.user = self.request.user

        messages.success(
            self.request,
            "Application added successfully."
        )

        return super().form_valid(form)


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

        messages.success(
            self.request,
            "Application updated successfully."
        )

        return super().form_valid(form)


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

        messages.success(
            self.request,
            "Application deleted successfully."
        )

        return super().form_valid(form)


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
    response = FileResponse(
        application.resume.open("rb"),
        as_attachment=True,
        content_type="application/octet-stream",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response